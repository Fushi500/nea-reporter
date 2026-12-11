"""Reporting regressions using synthetic sessions and generated Access Lite exports."""

from __future__ import annotations

import csv
import json
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas

from benchmarks.bench_pipeline import make_synthetic_ble_sessions
from nea_ingest.access_lite_importer import (
    import_access_lite_report,
    parse_csv_report,
    parse_text_or_pdf_report,
)
from nea_ingest.api import create_app
from nea_ingest.cli import main
from nea_ingest.fixture_generator import generate_synthetic_nea_card
from nea_ingest.schema import DDL_STATEMENTS, get_connection, rebuild_daily_summaries
from nea_ingest.sefam_ble import (
    BleDeviceInfo,
    export_csv_bundle,
    import_ble_sessions_to_db,
    parse_nea_ble_session,
)
from nea_ingest.sefam_parser import import_sefam_directory


def test_csv_preserves_units_columns_and_unknowns() -> None:
    rows, warnings = parse_csv_report(
        "\ufeffJour;Durée;IAH/h;Pression 95 (cmH₂O);Fuites moy (L/s);Fuites 95 (L/min)\n"
        "27.11.2026;6h 15m;1,8;11,5;0,2;15,3\n"
        "28.11.2026;06:10:30;0;11,7;0,04;6,8\n"
    )
    assert not warnings
    first, second = rows
    assert (first.usage_hours, first.ahi, first.h_index) == (6.25, 1.8, 0)
    assert (first.pressure_median, first.pressure_p95) == (None, 11.5)
    assert (first.leak_median, first.leak_p95) == (12, 15.3)
    assert second.usage_hours == pytest.approx(6.175)
    assert second.ahi == 0
    assert second.large_leak_pct is None

    rows, warnings = parse_csv_report(
        "Date;Usage (min);AHI;Large Leak %\n"
        "2026-11-13;12;1,5;0\n"
        "2026-11-14;25;;0\n"
        "2026-11-15;05:99;5;0\n"
        "2026-02-29;300;5;0\n"
        "2026-11-16;0;2;0\n"
        "2026-11-17;300;-3;0\n"
    )
    assert len(rows) == 1 and len(warnings) == 5
    assert rows[0].usage_hours == 0.2
    assert rows[0].large_leak_pct == 0
    assert not parse_csv_report("Date,Usage,OAHI,CAHI\n2026-01-03,6,2.1,0.5")[0]


def test_nightly_text_does_not_confuse_seconds_with_ahi() -> None:
    rows, warnings = parse_text_or_pdf_report(
        "2026-11-25 7h 15m 4.5 0.7 12.1\n2026-11-26 07:10:30 3,5 4 5\n"
    )
    assert not warnings
    assert [(r.usage_hours, r.ahi) for r in rows] == [(7.25, 4.5), (7.175, 3.5)]
    for label in ("Sample data · Synthetic recordings", "Nightly log · Sample data"):
        sample, warnings = parse_text_or_pdf_report(label + "\n2026-11-25 7h 15m 4.5\n")
        assert not sample and "Sample data" in warnings[0]


def test_period_pdf_never_enters_nightly_data(tmp_path: Path) -> None:
    db, raw = tmp_path / "db.sqlite", tmp_path / "raw"
    pdf = tmp_path / "summary.pdf"
    c = canvas.Canvas(str(pdf))
    for i, line in enumerate(
        [
            "Period: 01/11/2026 to 27/11/2026",
            "Average Usage: 6h 54m",
            "Total AHI: 2.9 /h",
            "95th Pressure: 10.2 cmH2O",
            "Median Leak: 0.08 L/s",
            "Leak 95th: 8.6 L/min",
            "Printed: 12/12/2026",
        ]
    ):
        c.drawString(72, 750 - 20 * i, line)
    c.save()

    client = TestClient(create_app(db, raw), base_url="http://127.0.0.1")
    assert import_access_lite_report(pdf, db, raw).rows_imported == 1
    assert import_access_lite_report(pdf, db, raw).rows_skipped == 1
    period = {
        "start_date": "2026-11-01",
        "end_date": "2026-11-27",
        "usage_hours": 6.9,
        "ahi": 2.9,
        "pressure_median": None,
        "pressure_p95": 10.2,
        "leak_unintentional_median": 4.8,
        "leak_unintentional_p95": 8.6,
    }
    report = client.get("/api/report").json()
    assert report["empty"] and report["period_summaries"] == [period]
    assert report["range"]["nights_with_data"] == 0
    assert client.get("/api/sessions").json()["total"] == 0
    assert client.get("/api/health").json()["session_count"] == 0

    csv = tmp_path / "nights.csv"
    csv.write_text("Date,Usage,AHI\n2026-12-10,6,1.5\n")
    import_access_lite_report(csv, db, raw)
    report = client.get("/api/report?days=1").json()
    assert report["range"]["nights_with_data"] == 1
    assert report["period_summaries"] == [period]
    assert report["ahi_breakdown"]["total_ahi"] == 1.5
    txt = tmp_path / "undated.txt"
    txt.write_text("Total AHI: 0 /h\n")
    import_access_lite_report(txt, db, raw)
    undated = client.get("/api/report").json()["period_summaries"][1]
    assert undated["ahi"] == 0 and undated["usage_hours"] is None
    assert undated["start_date"] is None and undated["end_date"] is None


def test_legacy_period_migration_keeps_original_and_allows_correct_night(tmp_path: Path) -> None:
    db, raw = tmp_path / "db.sqlite", tmp_path / "raw"
    conn = get_connection(db)
    try:
        # Simulate the old format before the first call to init_db().
        conn.executescript(DDL_STATEMENTS)
        conn.execute("INSERT INTO schema_version (version) VALUES (1)")
        conn.execute("INSERT INTO devices (serial) VALUES ('1265R-ACCESS-LITE')")
        conn.execute(
            """INSERT INTO sessions (
                 device_id, session_key, source_type, sleep_date, start_time_ms, end_time_ms,
                 usage_seconds, ahi, content_checksum, raw_metadata_json
               ) VALUES (1, 'access_lite:2026-11-27', 'access_lite', '2026-11-27', 0, 0,
                         25200, 2.9, 'prior-report', ?)""",
            (json.dumps({"notes": "Period summary imported from Sefam Access Lite report"}),),
        )
        conn.execute("INSERT INTO devices (serial) VALUES ('PHYSICAL-DEVICE')")
        conn.execute(
            """INSERT INTO sessions (
                 device_id, session_key, source_type, sleep_date, start_time_ms, end_time_ms,
                 usage_seconds, ahi, content_checksum, raw_metadata_json
               ) SELECT 2, session_key, source_type, sleep_date, start_time_ms, end_time_ms,
                        usage_seconds, ahi, content_checksum, raw_metadata_json
                 FROM sessions WHERE id = 1"""
        )
        conn.execute("INSERT INTO daily_summaries (sleep_date) VALUES ('2026-11-27')")
        conn.commit()
        original = dict(conn.execute("SELECT * FROM sessions WHERE id = 1").fetchone())

        client = TestClient(create_app(db, raw), base_url="http://127.0.0.1")
        report = client.get("/api/report").json()
        assert report["empty"] and report["period_summaries"][0]["ahi"] == 2.9
        assert client.get("/api/sessions").json()["total"] == 0

        csv = tmp_path / "night.csv"
        csv.write_text("Date,Usage,AHI\n2026-11-27,6.1,1.4\n")
        assert import_access_lite_report(csv, db, raw).rows_imported == 1
        assert client.get("/api/report").json()["ahi_breakdown"]["total_ahi"] == 1.4
        assert client.get("/api/sessions").json()["total"] == 1
        assert dict(conn.execute("SELECT * FROM sessions WHERE id = 1").fetchone()) == original
    finally:
        conn.close()


def test_mixed_ahi_uses_measured_counts_and_reported_rates(tmp_path: Path) -> None:
    db, raw = tmp_path / "db.sqlite", tmp_path / "raw"
    csv = tmp_path / "reports.csv"
    csv.write_text(
        "Date,Usage,AHI,OA,Pressure 95,Large Leak %,Pressure median\n"
        "2026-11-27,4,4.2,0.6,12,,10\n"
        "2026-11-28,8,7.3,1.5,18,98,15\n"
    )
    assert import_access_lite_report(csv, db, raw).rows_imported == 2
    assert import_access_lite_report(csv, db, raw).rows_skipped == 2

    conn = get_connection(db)
    try:
        conn.execute("INSERT INTO devices (serial) VALUES ('NEA-TEST')")
        device_id = conn.execute("SELECT id FROM devices WHERE serial = 'NEA-TEST'").fetchone()[0]
        # Two SD sessions for one night, plus a competing BLE session and a CSV row.
        conn.executemany(
            """INSERT INTO sessions (
                 device_id, session_key, source_type, sleep_date, start_time_ms, end_time_ms,
                 usage_seconds, has_waveforms, oa_count, ch_count, hypopnea_count,
                 pressure_p95, leak_unintentional_p95, large_leak_pct, humidifier_level
               ) VALUES (?, ?, ?, '2026-11-28', ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?)""",
            [
                (device_id, "sd1", "sd_card", 100, 200, 7200, 3, 0, 0, 9, 3, 0, 2),
                (device_id, "sd2", "sd_card", 300, 400, 14400, 1, 2, 2, 10.5, 6, 3, 5),
                (device_id, "ble", "ble", 500, 600, 21600, 88, 8, 8, 19, 39, 78, 9),
            ],
        )
        # Only the shorter SD session supplied its pressure median.
        conn.execute("UPDATE sessions SET pressure_median = 7 WHERE session_key = 'sd1'")
        rebuild_daily_summaries(conn)
        conn.commit()
    finally:
        conn.close()

    client = TestClient(create_app(db, raw), base_url="http://127.0.0.1")
    report = client.get("/api/report").json()
    assert report["range"]["detailed_nights"] == 1
    assert report["range"]["ahi_nights"] == 2
    assert report["compliance"]["total_usage_hours"] == 10
    assert report["device"]["serial"] == "NEA-TEST"
    assert report["latest_settings"]["humidifier_level"] == 5
    assert report["pressure"]["p95"] == 10.8
    assert report["pressure"]["median"] == 9.0
    assert report["leak"]["large_leak_pct"] == 2
    assert report["daily"][0]["ahi"] == 4.2
    assert report["daily"][1]["session_count"] == 2
    assert report["daily"][1]["primary_source"] == "sd_card"
    ahi = report["ahi_breakdown"]
    assert ahi["total_ahi"] == 2.28  # (4.2 * 4 + 6) / 10 hours
    assert ahi["counts"]["oa"] == 4 and ahi["counts"]["hypopnea"] == 2
    assert ahi["detailed_usage_hours"] == 6 and ahi["ch_index"] == 0.33
    page = client.get("/api/sessions?primary_only=true").json()
    assert page["total"] == 3 and [s["source_type"] for s in page["sessions"]] == [
        "sd_card",
        "sd_card",
        "access_lite",
    ]
    assert client.get("/api/sessions").json()["total"] == 5

    summary = client.get("/api/report?end=2026-11-27").json()
    assert summary["range"]["detailed_nights"] == 0
    assert summary["leak"]["large_leak_pct"] is None
    assert summary["latest_settings"] is None
    assert summary["ahi_breakdown"]["total_ahi"] == 4.2
    assert summary["ahi_breakdown"]["counts"]["oa"] == 0
    assert summary["daily"][0]["has_large_leak"] is False
    assert summary["daily"][0]["has_ahi"] is True


def test_log_missing_is_not_a_zero_and_cannot_replace_full_data(tmp_path: Path) -> None:
    db, raw = tmp_path / "db.sqlite", tmp_path / "raw"
    card = tmp_path / "card"
    generate_synthetic_nea_card(card, nights=1, duration_scale=0.05)
    log = next(card.rglob("DATA_000.LOG"))
    held_log = tmp_path / "held.LOG"
    log.rename(held_log)
    result = import_sefam_directory(card, db, raw)
    assert any("AHI unavailable" in msg for msg in result.warnings)
    client = TestClient(create_app(db, raw), base_url="http://127.0.0.1")
    report = client.get("/api/report").json()
    assert not report["empty"] and report["range"]["ahi_nights"] == 0
    assert report["daily"][0]["has_ahi"] is False
    session = client.get("/api/sessions").json()["sessions"][0]
    assert session["has_ahi"] is False and session["has_waveforms"] == 1
    assert client.get(f"/api/sessions/{session['id']}").json()["session"]["has_ahi"] is False

    held_log.rename(log)
    assert import_sefam_directory(card, db, raw).sessions_updated == 1
    full = client.get("/api/report").json()
    assert full["range"]["ahi_nights"] == 1 and full["ahi_breakdown"]["total_ahi"] > 0
    log.rename(held_log)
    assert import_sefam_directory(card, db, raw).sessions_skipped == 1
    assert client.get("/api/report").json()["ahi_breakdown"] == full["ahi_breakdown"]


def test_one_nightly_summary_per_date_and_stable_pages(tmp_path: Path) -> None:
    db, raw = tmp_path / "db.sqlite", tmp_path / "raw"
    csv = tmp_path / "access.csv"
    first = date(2026, 1, 1)
    csv.write_text(
        "Date,Usage,AHI\n" + "".join(f"{first + timedelta(days=i)},6,2.5\n" for i in range(203))
    )
    import_access_lite_report(csv, db, raw)
    csv.write_text("Date,Usage,AHI,Large Leak %\n2026-01-01,3,7,0\n")
    import_access_lite_report(csv, db, raw, device_serial="another-export")
    client = TestClient(create_app(db, raw), base_url="http://127.0.0.1")
    report = client.get("/api/report?start=2026-01-01&end=2026-01-01").json()
    assert report["compliance"]["total_usage_hours"] == 3
    assert report["ahi_breakdown"]["total_ahi"] == 7
    assert report["leak"]["large_leak_pct"] == 0
    page1 = client.get("/api/sessions?primary_only=true&limit=180").json()
    page2 = client.get("/api/sessions?primary_only=true&limit=180&offset=180").json()
    assert page1["total"] == page2["total"] == 203
    dates = [s["sleep_date"] for s in page1["sessions"] + page2["sessions"]]
    assert dates == [str(first + timedelta(days=i)) for i in reversed(range(203))]
    assert client.get("/api/sessions?primary_only=true&offset=203").json() == {
        "total": 203,
        "sessions": [],
    }
    assert client.get("/api/sessions?start=2026-01-01&end=2026-01-01").json()["total"] == 2
    for query in ("start=2026-08-01", "end=2025-12-30", "start=2023-02-01&end=2023-02-03"):
        missing = client.get("/api/report?" + query).json()
        assert missing["empty"] and missing["daily"] == []
        assert missing["range"]["data_min_date"] == "2026-01-01"
        assert missing["device"] is None and "latest_settings" not in missing
        assert missing["range"]["nights_with_data"] == 0


@pytest.mark.parametrize("endpoint", ["report", "sessions"])
def test_dates_validated_before_import(tmp_path: Path, endpoint: str) -> None:
    client = TestClient(create_app(tmp_path / "db.sqlite", tmp_path / "raw"), base_url="http://127.0.0.1")
    for query in (
        "start=invalid",
        "end=2026-02-29",
        "start=2026-1-02",
        "start=2027-01-01&end=2026-12-31",
    ):
        assert client.get(f"/api/{endpoint}?{query}").status_code == 422
    assert client.get("/api/report?end=0001-01-01&days=30").status_code == 422
    assert client.get("/api/sessions?offset=-1").status_code == 422


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="") as stream:
        return list(csv.DictReader(stream))


def test_exports_match_selected_database_and_keep_mixed_events(tmp_path: Path) -> None:
    db, raw, out = tmp_path / "db.sqlite", tmp_path / "raw", tmp_path / "out"
    device = BleDeviceInfo(ble_name="sample", ble_address="sample", serial="1265R00000001")
    blobs = make_synthetic_ble_sessions(count=2, minutes_each=4)
    first, other = (parse_nea_ble_session(blob) for _, _, blob in blobs)
    sync = import_ble_sessions_to_db(device, [first], db_path=db, raw_dir=raw)
    assert sync.archive_path
    rate = TestClient(create_app(db, raw), base_url="http://127.0.0.1").get("/api/report").json()["ahi_breakdown"]["total_ahi"]
    events_in_minutes = sum(m.oa + m.ca + m.oh + m.ch for m in first.minutes)
    assert rate == round(events_in_minutes * 3600 / first.useful_duration_sec, 2)
    archive = json.loads(Path(sync.archive_path).read_text())
    stale = bytearray(first.raw_bytes)
    stale[79] += 1
    stale[2] = sum(stale[3:]) & 0xFF
    # Same key with changed samples, then a different night outside the DB.
    archive["sessions"] = [{"raw_hex": stale.hex()}, {"raw_hex": other.raw_bytes.hex()}]
    (raw / "ble" / "ble_sync_zz_unrelated.json").write_text(json.dumps(archive))

    card = tmp_path / "card"
    generate_synthetic_nea_card(card, nights=1, duration_scale=0.05)
    sd = import_sefam_directory(card, db, raw)
    report = tmp_path / "nights.csv"
    report.write_text(f"Date,Usage,AHI\n{sd.sleep_dates[0]},7,25\n2026-03-01,5,1.5\n")
    import_access_lite_report(report, db, raw)

    exported = export_csv_bundle(out, db_path=db, raw_dir=raw)
    assert exported["sessions_exported"] == 3
    assert exported["minutes_exported"] == first.minute_count
    by_source = {r["source_type"]: r for r in _read_csv(out / "nea_nightly_summary.csv")}
    assert set(by_source) == {"sd_card", "ble", "access_lite"}
    summary = by_source["access_lite"]
    assert summary["sleep_date"] == "2026-03-01" and summary["ahi"] == "1.5"
    assert not any(summary[k] for k in ("start_time", "end_time", "large_leak_pct", "oa_count"))
    minutes = _read_csv(out / "nea_minute_by_minute.csv")
    assert {row["sleep_date"] for row in minutes} == {first.sleep_date}
    assert float(minutes[0]["pressure_cmh2o"]) == first.minutes[0].pressure_cmh2o
    events = _read_csv(out / "nea_events.csv")
    assert {row["source_type"] for row in events} == {"sd_card", "ble"}
    assert exported["events_exported"] == sum(int(r["count_in_minute"] or "1") for r in events)
    for row in events:
        if row["source_type"] == "ble":
            assert row["minute_local"] and row["count_in_minute"]
            assert not row["start_local"] and not row["duration_sec"]
        else:
            assert row["start_local"] and row["end_local"] and not row["minute_local"]

    # Without raw archives the database still provides the minute-level event counts.
    fallback = export_csv_bundle(out, db_path=db, raw_dir=tmp_path / "missing")
    assert fallback["minutes_exported"] == 0
    assert fallback["events_exported"] == exported["events_exported"]
    assert {r["source_type"] for r in _read_csv(out / "nea_events.csv")} == {"sd_card", "ble"}

    # The same archive directory must never inject sessions into an empty export.
    empty = export_csv_bundle(out, db_path=tmp_path / "empty.sqlite", raw_dir=raw)
    assert empty["sessions_exported"] == empty["minutes_exported"] == empty["events_exported"] == 0


def test_cli_identical_report_is_skipped(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    report = tmp_path / "night.txt"
    report.write_text("2026-10-10 07:10:30 3,5 4,2 5,1\n")
    args = [
        "--db",
        str(tmp_path / "db.sqlite"),
        "--raw-dir",
        str(tmp_path / "raw"),
        "import-report",
    ]
    assert main([*args, str(report)]) == 0
    assert "+1 added" in capsys.readouterr().out
    renamed = tmp_path / "renamed.txt"
    report.rename(renamed)
    assert main([*args, str(renamed)]) == 0
    assert "=1 skipped" in capsys.readouterr().out


def test_dashboard_csv_roundtrip_and_sample_guard(tmp_path: Path) -> None:
    db, raw = tmp_path / "db.sqlite", tmp_path / "raw"
    source = tmp_path / "dashboard.csv"
    header = (
        "Date,Source,Sessions,Usage hours,AHI,AHI excluding CH,OA count,CA count,OH count,CH count,"
        "Pressure median (cmH2O),Pressure 95 (cmH2O),Unintentional leak median (L/min),"
        "Unintentional leak 95 (L/min),Large leak (%)"
    )
    row = "2026-03-04,SD card,2,4,3.5,2.25,4,3,2,5,7.8,11.4,2.2,9.3,1.8"
    source.write_text(f"{header}\r\n{row}\r\n")
    assert import_access_lite_report(source, db, raw).rows_imported == 1
    client = TestClient(create_app(db, raw), base_url="http://127.0.0.1")
    report = client.get("/api/report").json()
    day = report["daily"][0]
    assert day["usage_hours"] == 4 and day["ahi"] == 3.5 and day["ahi_no_ch"] == 2.25
    assert [day[k + "_count"] for k in ("oa", "ca", "oh", "ch", "hypopnea")] == [4, 3, 2, 5, 7]
    assert day["pressure_median"] == 7.8 and day["pressure_p95"] == 11.4
    assert day["leak_unintentional_median"] == 2.2 and day["leak_unintentional_p95"] == 9.3
    assert day["has_large_leak"] and day["large_leak_pct"] == 1.8
    assert report["range"]["detailed_nights"] == 0
    session = client.get("/api/sessions").json()["sessions"][0]
    assert session["has_waveforms"] == 0 and session["source_type"] == "access_lite"
    meta = json.loads(session["raw_metadata_json"])
    assert meta["original_source"] == "SD card" and meta["original_sessions"] == 2

    for offset in (0, 3, len(header.split(","))):
        names = header.split(",")
        values = row.split(",")
        names.insert(offset, "nea_sample_data")
        values.insert(offset, "true")
        marked = (",".join(names) + "\n" + ",".join(values) + "\n").encode()
        response = client.post(
            "/api/import/upload", files={"files": ("sample.csv", marked, "text/csv")}
        )
        assert response.status_code == 422 and "sample data" in response.json()["detail"].lower()
    assert client.get("/api/report").json() == report

    # Replacing a full summary with a reduced one must not retain old counts.
    source.write_text("Date,Usage,AHI\n2026-03-04,7,1.2\n")
    assert import_access_lite_report(source, db, raw).rows_updated == 1
    current = client.get("/api/report").json()["daily"][0]
    assert current["oh_count"] == current["ch_count"] == current["hypopnea_count"] == 0
    assert current["has_large_leak"] is False


def test_pdf_units_in_labels_do_not_affect_other_fields(tmp_path: Path) -> None:
    db, raw = tmp_path / "db.sqlite", tmp_path / "raw"
    pdf = tmp_path / "mixed_units.pdf"
    c = canvas.Canvas(str(pdf))
    for i, line in enumerate(
        [
            "Average Usage: 5h 20m",
            "AHI (/h): 2.3",
            "Median Leak (L/s): 0.08",
            "Leak P95 (L/min): 10.1",
            "Median Pressure (cmH2O): 9.0",
        ]
    ):
        c.drawString(72, 750 - 20 * i, line)
    c.save()
    assert import_access_lite_report(pdf, db, raw).rows_imported == 1
    summary = TestClient(create_app(db, raw), base_url="http://127.0.0.1").get("/api/report").json()["period_summaries"][0]
    assert summary["leak_unintentional_median"] == 4.8
    assert summary["leak_unintentional_p95"] == 10.1
    assert summary["pressure_median"] == 9 and summary["ahi"] == 2.3
