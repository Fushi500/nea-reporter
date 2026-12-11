"""Privacy, replay and browser-import behavior using temporary databases only."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from benchmarks.bench_pipeline import make_synthetic_ble_sessions
from nea_ingest.api import create_app
from nea_ingest.fixture_generator import generate_synthetic_nea_card
from nea_ingest.schema import get_connection
from nea_ingest.sefam_ble import export_csv_bundle
from nea_ingest.sefam_parser import import_sefam_directory


@pytest.fixture
def client(tmp_path: Path):
    with TestClient(create_app(tmp_path / "nea.sqlite", tmp_path / "raw"),
                    base_url="http://127.0.0.1:8765") as test_client:
        yield test_client


def upload(client, name: str, data: bytes):
    return client.post("/api/import/upload", files={"files": (name, data)})


def test_same_origin_and_dev_only(client):
    for origin in ("https://example.com", "null", "http://localhost:4132"):
        headers = {"origin": origin}
        assert client.get("/api/report", headers=headers).status_code == 403
        assert client.post("/api/import/ble", headers=headers).status_code == 403
        assert client.post("/api/import/upload", headers=headers).status_code == 403
    assert client.get("/api/report", headers={"host": "example.com"}).status_code == 403
    assert client.get("/api/health", headers={"sec-fetch-site": "cross-site"}).status_code == 403
    dev = "http://localhost:5173"
    assert client.get("/api/health", headers={"origin": dev}).headers["access-control-allow-origin"] == dev
    assert client.get("/api/report", headers={"origin": "http://127.0.0.1:8765"}).status_code == 200
    assert client.get("/api/health").headers["cache-control"] == "no-store"
    assert client.get("/docs").status_code == client.get("/redoc").status_code == 404


def test_demo_is_separate_and_read_only(client, tmp_path):
    with patch("nea_ingest.api.generate_synthetic_nea_card", side_effect=lambda path, **_:
               generate_synthetic_nea_card(path, nights=2, duration_scale=0.01)) as generate:
        demo = client.get("/api/demo/report").json()
        session = client.get("/api/demo/sessions").json()["sessions"][0]
        sid = session["id"]
        assert not demo["empty"] and len(demo["daily"]) == 2
        assert client.get(f"/api/demo/sessions/{sid}/waveforms").json()["tracks"]["flow"]["count"]
        assert generate.call_count == 1
        assert client.get(f"/api/sessions/{sid}").status_code == 404
        assert client.get("/api/report").json()["empty"]
        assert client.get("/api/health").json()["last_import"] is None
        assert not (tmp_path / "raw").exists()
        for url in ("/api/demo/import/ble", "/api/import/fixtures"):
            assert client.post(url).status_code in {404, 405}
        assert upload(client, "sample.csv", b"nea_sample_data,Date,Usage,AHI\nsynthetic,2026-01-02,8,2").status_code == 422
        assert client.get("/api/report").json()["empty"]


def test_zip_report_duplicates_and_note_survival(client):
    csv = b"Date,Usage,AHI\n2026-02-01,7,5\n2026-02-02,8,3"
    with io.BytesIO() as data:
        with zipfile.ZipFile(data, "w") as archive:
            archive.writestr("reports/sleep.csv", csv)
        result = upload(client, "reports.zip", data.getvalue())
    assert result.json()["sessions_added"] == 2
    assert upload(client, "sleep.csv", csv).json()["sessions_skipped"] == 2
    assert client.put("/api/notes/2026-02-03", json={"note": "nonexistent"}).status_code == 404
    assert client.put("/api/notes/2026-02-01", json={"note": " " + "x" * 2001}).status_code == 422
    assert client.put("/api/notes/2026-02-01", json={"note": " test "}).json() == {"note": "test"}
    assert upload(client, "sleep.csv", csv.replace(b",7,5", b",7,1")).status_code == 200
    assert client.get("/api/notes?start=2026-02-01&end=2026-02-02").json() == {"2026-02-01": "test"}
    assert client.get("/api/notes?start=2026-02-02&end=2026-02-02").json() == {}
    assert client.put("/api/notes/2026-02-01", json={"note": ""}).status_code == 200
    assert client.get("/api/notes?start=2026-02-01&end=2026-02-02").json() == {}


def test_upload_failures_are_actionable_and_do_not_create_records(client):
    for name, data in [("bad.zip", b"broken"), ("bad.pdf", b"no pdf"), ("bad.csv", b"head\n0"),
                       ("log.json", b"{}"), ("log.json", b'{"device":{"serial":"1265R"},"sessions":[]}')]:
        result = upload(client, name, data)
        assert result.status_code == 422 and result.json()["detail"]
    assert client.get("/api/health").json()["last_import"] is None
    assert client.get("/api/ble-logs").json()["logs"] == []
    with io.BytesIO() as data:
        with zipfile.ZipFile(data, "w") as archive:
            archive.writestr("../outside.csv", b"Date,Usage,AHI\n2026-12-07,7,1")
        assert upload(client, "bad.zip", data.getvalue()).status_code == 422
    assert client.get("/api/report").json()["empty"]


def bluetooth_archive(raw: bytes) -> bytes:
    return json.dumps({
        "device": {"serial": "1265R00000001", "ble_address": "from-file"},
        "sessions": [{"raw_hex": raw.hex(), "checksum_valid": False}],
    }).encode()


def test_replay_preserves_good_session_and_does_not_cache_address(client, tmp_path):
    raw = make_synthetic_ble_sessions(1, 4)[0][2]
    assert upload(client, "good.json", bluetooth_archive(raw)).json()["sessions_added"] == 1
    before = client.get("/api/report").json()
    assert not before["device"]["ble_address"]
    bad = bytearray(raw)
    bad[-1] ^= 0x40
    assert upload(client, "bad.json", bluetooth_archive(bad)).status_code == 422
    short = bytearray(raw[:-7])
    short[2] = sum(short[3:]) & 255
    assert upload(client, "short.json", bluetooth_archive(short)).json()["sessions_skipped"] == 1
    assert client.get("/api/report").json()["daily"] == before["daily"]
    export = export_csv_bundle(tmp_path / "export", db_path=tmp_path / "nea.sqlite", raw_dir=tmp_path / "raw")
    assert export["minutes_exported"] == 4


def test_ble_event_precision_and_leak_denominator(client, tmp_path):
    raw = bytearray(make_synthetic_ble_sessions(1, 4)[0][2])
    for i in range(4):
        raw[79 + i * 7 + 1] = 170
    raw[79 + 3 * 7 + 3] = 0x40  # Last minute excluded.
    raw[2] = sum(raw[3:]) & 255
    assert upload(client, "sync.json", bluetooth_archive(raw)).status_code == 200
    session = client.get("/api/sessions").json()["sessions"][0]
    assert session["large_leak_pct"] == 100
    assert client.get("/api/report").json()["leak"]["large_leak_pct"] == 100
    sid = session["id"]
    # Recreate the fictitious offsets written by the original importer.
    with get_connection(tmp_path / "nea.sqlite") as db:
        db.execute("UPDATE respiratory_events SET start_ms=start_ms+12000, duration_sec=15")
    for route in (f"/api/sessions/{sid}", f"/api/sessions/{sid}/waveforms"):
        events = client.get(route).json()["events"]
        assert events and all(e["precision"] == "minute" and e["duration_sec"] == 0 for e in events)
        assert all((e["start_ms"] - session["start_time_ms"]) % 60_000 == 0 for e in events)


def test_two_serials_do_not_double_a_night(client, tmp_path):
    for serial in ("00000001", "00000002"):
        card = tmp_path / serial
        generate_synthetic_nea_card(card, nights=1, serial_digits=serial, duration_scale=0.01)
        import_sefam_directory(card, db_path=tmp_path / "nea.sqlite", raw_dir=tmp_path / "raw")
    report = client.get("/api/report").json()
    assert report["warnings"] and report["device"] is None
    assert report["daily"][0]["session_count"] == 1
    assert client.get("/api/sessions?primary_only=true").json()["total"] == 1
    assert client.get("/api/sessions").json()["total"] == 2


def test_legacy_ble_replay_recalculates_stats_once(client, tmp_path):
    from nea_ingest.schema import rebuild_daily_summaries
    from nea_ingest.sefam_ble import _load_ble_sync_state

    raw = bytearray(make_synthetic_ble_sessions(1, 4)[0][2])
    for i in range(4):
        raw[79 + i * 7 + 1] = 170 if i == 3 else 40
    raw[79 + 3 * 7 + 3] = 0x40
    raw[2] = sum(raw[3:]) & 255
    data = bluetooth_archive(raw)
    assert upload(client, "ble.json", data).json()["sessions_added"] == 1
    db = tmp_path / "nea.sqlite"
    current = client.get("/api/report").json()
    assert current["leak"]["large_leak_pct"] == 0
    assert current["leak"]["unintentional_p95"] == 0.54

    # V1 included a disconnected minute. Keep the same checksum and original bytes.
    with get_connection(db) as conn:
        conn.execute("""UPDATE sessions SET raw_metadata_json = '{"source":"ble_qspi"}',
                     large_leak_pct = 50, leak_unintentional_p95 = 67.41""")
        rebuild_daily_summaries(conn)
    assert not _load_ble_sync_state(db)[1]
    stale = client.get("/api/report").json()
    assert stale["warnings"] and stale["leak"]["large_leak_pct"] is None
    assert stale["leak"]["unintentional_p95"] is None
    assert stale["daily"][0]["leak_unintentional_p95"] is None
    assert client.get("/api/sessions").json()["sessions"][0]["leak_unintentional_p95"] is None
    assert upload(client, "ble.json", data).json()["sessions_updated"] == 1
    assert _load_ble_sync_state(db)[1]
    assert client.get("/api/report").json()["leak"] == current["leak"]
    assert client.get("/api/report").json()["warnings"] == []
    assert upload(client, "ble.json", data).json()["sessions_skipped"] == 1
