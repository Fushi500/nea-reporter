"""A partial SD copy must never replace a more complete session or its raw files."""

import hashlib
import json
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nea_ingest.api import create_app
from nea_ingest.fixture_generator import encode_log_header, generate_synthetic_nea_card
from nea_ingest.schema import get_connection
from nea_ingest.sefam_parser import (
    LOG_HEADER_LEN,
    LOG_RECORD_LEN,
    import_sefam_directory,
    parse_header,
    xor_header,
)


def _files(folder: Path) -> dict[Path, bytes]:
    return {f.relative_to(folder): f.read_bytes() for f in folder.rglob("*") if f.is_file()}


def _card(folder: Path, day: int = 9) -> Path:
    generate_synthetic_nea_card(
        folder, nights=1, duration_scale=0.05, base_end_date=datetime(2026, 12, day, 7)
    )
    return folder / "1265R" / "00482917" / "DATA_000"


@pytest.mark.parametrize("legacy", [False, True])
def test_partial_browser_upload_keeps_complete_recording(tmp_path: Path, legacy: bool) -> None:
    db, raw = tmp_path / "nea.sqlite", tmp_path / "raw"
    folder = _card(tmp_path / "card")
    import_sefam_directory(folder.parent, db, raw)
    if legacy:
        with get_connection(db) as conn:
            conn.execute("UPDATE sessions SET raw_metadata_json = '{}'")
    client = TestClient(create_app(db, raw), base_url="http://127.0.0.1")
    session = client.get("/api/sessions").json()["sessions"][0]
    endpoint = f"/api/sessions/{session['id']}"
    original = client.get(endpoint).json()
    assert len(original["available_channels"]) == 5
    assert session["ahi"] > 0
    archive = _files(raw)
    for partial in (True, False):
        files = []
        for path in sorted(folder.iterdir()):
            if partial and path.suffix not in (".INI", ".PRE", ".LOG"):
                continue
            data = path.read_bytes()
            if not partial and path.suffix == ".LOG":
                data = data[:39]
            files.append(("files", (path.name, data, "application/octet-stream")))
        response = client.post("/api/import/upload", files=files)
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["sessions_skipped"] == 1 and result["sessions_updated"] == 0
        assert any("Kept the existing session" in w for w in result["warnings"])
        assert client.get(endpoint).json() == original
        assert _files(raw) == archive


@pytest.mark.parametrize("damage", ["empty", "zeroed", "erased", "partial", "trailing", "wrong_serial", "wrong_start"])
def test_untrustworthy_log_never_reports_zero_ahi(tmp_path: Path, damage: str) -> None:
    db, raw = tmp_path / "nea.sqlite", tmp_path / "raw"
    folder = _card(tmp_path / "card")
    log = folder / "DATA_000.LOG"
    original = log.read_bytes()
    header = parse_header(xor_header(original[:LOG_HEADER_LEN]))
    assert header is not None
    broken = {
        "empty": original[:LOG_HEADER_LEN],
        "zeroed": original[:LOG_HEADER_LEN] + bytes(len(original) - LOG_HEADER_LEN),
        "erased": original[:LOG_HEADER_LEN] + bytes([255]) * (len(original) - LOG_HEADER_LEN),
        "partial": original[:39],
        "trailing": original[:-1],
        "wrong_serial": encode_log_header("1265R00999999", header.local_start) + original[LOG_HEADER_LEN:],
        "wrong_start": encode_log_header(header.serial, datetime(2026, 12, 1)) + original[LOG_HEADER_LEN:],
    }[damage]
    log.write_bytes(broken)
    first = import_sefam_directory(folder.parent, db, raw)
    assert any("AHI unavailable" in w for w in first.warnings)
    client = TestClient(create_app(db, raw), base_url="http://127.0.0.1")
    session = client.get("/api/sessions").json()["sessions"][0]
    assert session["has_waveforms"] and not session["has_ahi"]
    assert session["therapy_mode"] is None
    log.write_bytes(original)
    assert import_sefam_directory(folder.parent, db, raw).sessions_updated == 1
    recovered = client.get("/api/report").json()
    assert recovered["ahi_breakdown"]["total_ahi"] > 0
    archive = _files(raw)
    log.write_bytes(broken)
    assert import_sefam_directory(folder.parent, db, raw).sessions_skipped == 1
    assert _files(raw) == archive
    after = client.get("/api/report").json()
    # The attempt itself updates the device timestamp, even if all files were skipped.
    for report in (after, recovered):
        report["device"].pop("last_imported_at")
    assert after == recovered


@pytest.mark.parametrize("shorten", ["one_signal", "all_signals", "event_log"])
def test_aligned_truncation_cannot_downgrade_session(tmp_path: Path, shorten: str) -> None:
    db, raw = tmp_path / "nea.sqlite", tmp_path / "raw"
    folder = _card(tmp_path / "card")
    import_sefam_directory(folder.parent, db, raw)
    archive = _files(raw)
    if shorten == "event_log":
        log = folder / "DATA_000.LOG"
        log.write_bytes(log.read_bytes()[: LOG_HEADER_LEN + LOG_RECORD_LEN])
    else:
        _trim_signals(folder, only_pressure=shorten == "one_signal")
    result = import_sefam_directory(folder.parent, db, raw)
    assert result.sessions_skipped == 1 and result.sessions_updated == 0
    assert any("shorter" in w for w in result.warnings)
    assert _files(raw) == archive


def _trim_signals(folder: Path, only_pressure: bool = False) -> None:
    for channel, size in {"PRE": 53, "FLW": 103, "DET": 103, "NSD": 103, "LK": 13}.items():
        if only_pressure and channel != "PRE":
            continue
        path = folder / f"DATA_000.{channel}"
        path.write_bytes(path.read_bytes()[:-size])


def test_growing_session_and_reused_slot_keep_all_copies(tmp_path: Path) -> None:
    db, raw = tmp_path / "nea.sqlite", tmp_path / "raw"
    folder = _card(tmp_path / "card")
    _trim_signals(folder)
    first_copy = _files(folder)
    assert import_sefam_directory(folder.parent, db, raw).sessions_added == 1
    full = _card(tmp_path / "longer")
    assert import_sefam_directory(full.parent, db, raw).sessions_updated == 1
    rotated = _card(tmp_path / "rotated", day=10)
    assert import_sefam_directory(rotated.parent, db, raw).sessions_added == 1
    assert import_sefam_directory(rotated.parent, db, raw).sessions_skipped == 1
    root = raw / "1265R" / "00482917"
    assert _files(root / "DATA_000") == first_copy
    copies = [_files(path) for path in (root / ".versions").glob("*/DATA_000")]
    assert len(copies) == 2 and _files(full) in copies and _files(rotated) in copies
    with get_connection(db) as conn:
        for row in conn.execute("SELECT archived_path, sha256 FROM imported_files"):
            assert hashlib.sha256(Path(row["archived_path"]).read_bytes()).hexdigest() == row["sha256"]
        rows = conn.execute("SELECT raw_metadata_json FROM sessions").fetchall()
        assert len(rows) == 2
        assert all(json.loads(row[0])["has_ahi"] for row in rows)


def test_gap_filled_channel_cannot_replace_complete_signal(tmp_path: Path) -> None:
    db, raw = tmp_path / "nea.sqlite", tmp_path / "raw"
    folder = _card(tmp_path / "card")
    import_sefam_directory(folder.parent, db, raw)
    archive = _files(raw)
    pressure = folder / "DATA_000.PRE"
    data = pressure.read_bytes()
    # Removing a middle record leaves the same decoded length through sequence-gap filling.
    pressure.write_bytes(data[: 71 + 53 * 10] + data[71 + 53 * 11 :])
    result = import_sefam_directory(folder.parent, db, raw)
    assert result.sessions_skipped == 1 and result.sessions_updated == 0
    assert "fewer valid PRE samples" in result.warnings[0]
    assert _files(raw) == archive


def test_legacy_zero_without_log_is_unverified_until_replay(tmp_path: Path) -> None:
    from nea_ingest.schema import rebuild_daily_summaries

    db, raw = tmp_path / "nea.sqlite", tmp_path / "raw"
    folder = _card(tmp_path / "card")
    log = folder / "DATA_000.LOG"
    original = log.read_bytes()
    log.unlink()
    import_sefam_directory(folder.parent, db, raw)
    with get_connection(db) as conn:
        conn.execute("UPDATE sessions SET raw_metadata_json = '{}'")
        rebuild_daily_summaries(conn)
    client = TestClient(create_app(db, raw), base_url="http://127.0.0.1")
    report = client.get("/api/report").json()
    assert report["warnings"] and not report["daily"][0]["has_ahi"]
    import_sefam_directory(folder.parent, db, raw)
    report = client.get("/api/report").json()
    assert not report["warnings"] and not report["daily"][0]["has_ahi"]
    log.write_bytes(original)
    assert import_sefam_directory(folder.parent, db, raw).sessions_updated == 1
    assert client.get("/api/report").json()["daily"][0]["has_ahi"]
