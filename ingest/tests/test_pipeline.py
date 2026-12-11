"""End-to-end tests for SEFAM Nea Auto binary parser, SQLite pipeline, BLE probe, Access Lite importer, and API."""

from __future__ import annotations

import json
import struct
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, patch

import numpy as np
import pytest
from fastapi.testclient import TestClient

from ble_probe import decode_ble_summary_payload, replay_ble_log
from nea_ingest.access_lite_importer import import_access_lite_report
from nea_ingest.api import create_app
from nea_ingest.fixture_generator import (
    build_device_limits_log_record,
    build_settings_log_record,
    encode_channel_header,
    encode_channel_records,
    encode_log_header,
    generate_synthetic_nea_card,
)
from nea_ingest.schema import get_connection, init_db
from nea_ingest.sefam_ble import (
    BleDeviceInfo,
    BleFrameReassembler,
    BleSyncSummary,
    ble_chunk_command,
    compute_intentional_leak_raw,
    export_csv_bundle,
    import_ble_dump,
    import_ble_sessions_to_db,
    is_valid_nea_session,
    nea_compute_command,
    parse_device_settings,
    parse_device_type,
    parse_firmware,
    parse_hour_meter,
    parse_live_snapshot,
    parse_nea_ble_session,
    parse_ram_size_adr,
    parse_serial,
    parse_session_table_info,
    parse_struct_data,
    verify_nea_frame,
)
from nea_ingest.sefam_parser import (
    INVALID_SAMPLE,
    ChannelSpec,
    import_sefam_directory,
    parse_header,
    parse_settings,
    read_channel,
    read_log,
    xor_header,
)


def test_header_xor_variants() -> None:
    dt = datetime(2026, 12, 8, 22, 30, 15)
    utc = 1796769015

    ch_raw = encode_channel_header("1265R00482917", dt, utc, fmt_ver=3)
    assert len(ch_raw) == 71
    ch_hdr = parse_header(xor_header(ch_raw))
    assert ch_hdr is not None
    assert ch_hdr.length == 71
    assert ch_hdr.format_version == 3
    assert ch_hdr.serial == "1265R00482917"
    assert ch_hdr.local_start == dt
    assert ch_hdr.utc_epoch == utc

    log_raw = encode_log_header("1265R00482917", dt, fmt_ver=3)
    assert len(log_raw) == 38
    log_hdr = parse_header(xor_header(log_raw))
    assert log_hdr is not None
    assert log_hdr.length == 38
    assert log_hdr.utc_epoch == 0


def test_channel_skipped_sequence_and_checksum_truncation(tmp_path: Path) -> None:
    dt = datetime(2026, 12, 8, 22, 0, 0)
    hdr = encode_channel_header("1265R00001", dt, 1796767200)
    spec = ChannelSpec(name="LK", freq=1, bits=8, min_val=0, max_val=153)

    # 5 records (50 samples at 1 Hz), skip record index 2 (sequence 3 missing -> 1, 2, 4, 5)
    samples = np.arange(50, dtype=np.uint8) + 10
    body = encode_channel_records(samples, freq_hz=1, skip_record_index=2)

    p = tmp_path / "DATA_000.LK"
    p.write_bytes(hdr + body)
    _, decoded, recs, warns = read_channel(p, spec)
    assert recs == 5
    assert len(decoded) == 50
    assert np.all(decoded[20:30] == INVALID_SAMPLE)
    assert np.array_equal(decoded[30:40], samples[30:40])
    assert any("skipped" in w for w in warns)

    # Corrupt checksum of the last record -> cleanly truncated
    bad = bytearray(hdr + body)
    bad[-3] ^= 0x55
    p_bad = tmp_path / "DATA_001.LK"
    p_bad.write_bytes(bytes(bad))
    _, decoded_bad, recs_bad, warns_bad = read_channel(p_bad, spec)
    assert recs_bad == 4
    assert len(decoded_bad) == 40
    assert any("checksum" in w for w in warns_bad)


def test_settings_code2_and_ignore_code13(tmp_path: Path) -> None:
    dt = datetime(2026, 12, 8, 22, 0, 0)
    log_path = tmp_path / "DATA_000.LOG"
    rec2 = build_settings_log_record(
        1796767205,
        min_p=6.5,
        max_p=14.0,
        ramp_p=5.0,
        patient_ramp_min=15,
        practitioner_ramp_min=30,
        i_ramp=False,
        cc_level=3,
        circuit_mm=15,
        humidifier_level=5,
        mask_leak_lpm=34,
    )
    rec13 = build_device_limits_log_record(1796767210)
    log_path.write_bytes(encode_log_header("1265R00001", dt) + rec2 + rec13)

    _, records = read_log(log_path)
    assert len(records) == 2

    s2 = parse_settings(records[0])
    assert s2 is not None and s2.valid
    assert not s2.fixed_pressure
    assert s2.min_pressure == 6.5
    assert s2.max_pressure == 14.0
    assert s2.ramp_pressure == 5.0
    assert s2.ramp_minutes == 15
    assert s2.ramp_mode == "T.Ramp"
    assert s2.comfort_level == 3
    assert s2.patient_circuit == 15
    assert s2.humidifier_level == 5
    assert s2.mask_leak == 34

    # Code 13 must return None
    assert parse_settings(records[1]) is None


def test_full_sd_pipeline_dedup_and_api(tmp_path: Path) -> None:
    card_dir = tmp_path / "sd_card"
    db_path = tmp_path / "nea.sqlite"
    raw_dir = tmp_path / "raw"

    # Use duration_scale=0.05 (~20 min nights) so tests run in < 1 second
    generate_synthetic_nea_card(card_dir, nights=5, duration_scale=0.05)

    imp1 = import_sefam_directory(card_dir, db_path=db_path, raw_dir=raw_dir)
    assert imp1.model == "Néa Auto"
    assert imp1.model_code == "1265R"
    assert imp1.sessions_added == 5
    assert imp1.sessions_skipped == 0
    assert (raw_dir / "1265R" / "00482917" / "DATA_000" / "DATA_000.INI").is_file()

    # Re-importing identical card must deduplicate completely
    imp2 = import_sefam_directory(card_dir, db_path=db_path, raw_dir=raw_dir)
    assert imp2.sessions_added == 0
    assert imp2.sessions_skipped == 5

    # Test FastAPI endpoints
    app = create_app(db_path=db_path, raw_dir=raw_dir)
    client = TestClient(app, base_url="http://127.0.0.1")

    health = client.get("/api/health").json()
    assert health["status"] == "ok"
    assert health["session_count"] == 5
    assert health["waveform_session_count"] == 5

    report = client.get("/api/report?days=30").json()
    assert not report["empty"]
    assert report["range"]["nights_with_data"] == 5
    assert report["ahi_breakdown"]["total_ahi"] >= 0
    assert report["pressure"]["p95"] is not None
    assert report["leak"]["total_median"] is not None
    assert report["latest_settings"]["humidifier_level"] == 5
    assert report["latest_settings"]["comfort_level"] == 3

    sessions = client.get("/api/sessions").json()["sessions"]
    assert len(sessions) == 5
    sid = sessions[0]["id"]
    detail = client.get(f"/api/sessions/{sid}").json()
    assert detail["session"]["has_waveforms"] == 1
    assert "flow" in detail["available_channels"]

    # Zoomed-out overview request
    s_ms = detail["session"]["start_time_ms"]
    e_ms = detail["session"]["end_time_ms"]
    wf_full = client.get(f"/api/sessions/{sid}/waveforms?start_ms={s_ms}&end_ms={e_ms}&max_points=400").json()
    assert wf_full["tracks"]["flow"]["mode"] in ("envelope", "raw")

    # Zoomed-in 15-second breathing cycle request must return exact 10 Hz raw samples
    wf_zoom = client.get(
        f"/api/sessions/{sid}/waveforms?channels=flow,mask_pressure&start_ms={s_ms + 30000}&end_ms={s_ms + 45000}"
    ).json()
    assert wf_zoom["tracks"]["flow"]["mode"] == "raw"
    assert wf_zoom["tracks"]["flow"]["sample_rate_hz"] == 10.0
    assert wf_zoom["tracks"]["flow"]["count"] >= 140


def test_access_lite_csv_and_pdf_and_sd_precedence(tmp_path: Path) -> None:
    db_path = tmp_path / "nea.sqlite"
    raw_dir = tmp_path / "raw"
    init_db(db_path)

    csv_file = tmp_path / "access_lite_export.csv"
    csv_file.write_text(
        "Date;Usage;AHI;OA;CA;Hypopnea;RERA;Pressure 95;Average Leaks (L/s)\n"
        "2026-11-28;7h 15m;2.4;1.1;0.4;0.9;0.2;9.6;0.06\n"
        "2026-11-29;6h 40m;1.8;0.7;0.3;0.8;0.1;9.1;0.05\n",
        encoding="utf-8",
    )
    res_csv = import_access_lite_report(csv_file, db_path=db_path, raw_dir=raw_dir)
    assert res_csv.rows_imported == 2
    assert res_csv.format_detected == "csv"

    conn = get_connection(db_path)
    row = conn.execute("SELECT * FROM daily_summaries WHERE sleep_date = '2026-11-28'").fetchone()
    conn.close()
    assert row is not None
    assert abs(row["usage_hours"] - 7.25) < 0.01
    # 0.06 L/s converted to 3.6 L/min
    assert abs(row["leak_unintentional_median"] - 3.6) < 0.05

    # Generate a real minimal PDF via reportlab and test PDF ingestion
    from reportlab.pdfgen import canvas

    pdf_file = tmp_path / "sefam_access_lite_report.pdf"
    c = canvas.Canvas(str(pdf_file))
    c.drawString(72, 750, "SEFAM Access Lite Patient Summary Report")
    c.drawString(72, 730, "Period: 2026-11-01 to 2026-11-27")
    c.drawString(72, 710, "Average Usage: 6h 54m")
    c.drawString(72, 690, "Total AHI: 2.9 /h")
    c.drawString(72, 670, "Obstructive Apnea: 1.2")
    c.drawString(72, 650, "Central Apnea: 0.5")
    c.drawString(72, 630, "Hypopnea: 1.2")
    c.drawString(72, 610, "95th Pressure: 10.2 cmH2O")
    c.drawString(72, 590, "Median Leak: 4.8 L/min")
    c.save()

    res_pdf = import_access_lite_report(pdf_file, db_path=db_path, raw_dir=raw_dir)
    assert res_pdf.format_detected == "pdf"
    assert res_pdf.rows_imported == 1
    assert res_pdf.sleep_dates == ["2026-11-27"]


def test_ble_decoder_and_replay(tmp_path: Path) -> None:
    db_path = tmp_path / "nea.sqlite"
    init_db(db_path)

    decoded = decode_ble_summary_payload("6e400003-b5a3-f393-e0a9-e50e24dcca9e", b"DATE=2026-12-08;USAGE=7.3;AHI=2.1;LEAK=3.4;HUMID=4")
    assert decoded is not None
    assert decoded["metrics"]["ahi"] == 2.1

    jsonl = tmp_path / "ble.jsonl"
    entries = [
        {
            "char_uuid": "00002a25-0000-1000-8000-00805f9b34fb",
            "payload_hex": b"1265R00482917".hex(),
        },
        {
            "char_uuid": "6e400003-b5a3-f393-e0a9-e50e24dcca9e",
            "payload_hex": json.dumps(
                {"sleep_date": "2026-12-08", "usage_hours": 7.5, "ahi": 1.9, "leak_median": 3.1, "humidifier_level": 5}
            ).encode("utf-8").hex(),
        },
    ]
    jsonl.write_text("\n".join(json.dumps(e) for e in entries), encoding="utf-8")
    count = replay_ble_log(jsonl, db_path)
    assert count == 1

    conn = get_connection(db_path)
    row = conn.execute("SELECT * FROM daily_summaries WHERE sleep_date = '2026-12-08'").fetchone()
    conn.close()
    assert row is not None
    assert row["primary_source"] == "ble"
    assert abs(row["ahi"] - 1.9) < 0.01


def test_upload_endpoint_drag_and_drop(tmp_path: Path) -> None:
    card_dir = tmp_path / "card"
    db_path = tmp_path / "nea.sqlite"
    raw_dir = tmp_path / "raw"
    generate_synthetic_nea_card(card_dir, nights=2, duration_scale=0.03)

    app = create_app(db_path=db_path, raw_dir=raw_dir)
    client = TestClient(app, base_url="http://127.0.0.1")

    # Simulate browser folder drag-and-drop with relative_paths
    files_payload = []
    rel_paths = []
    for p in sorted(card_dir.rglob("*")):
        if p.is_file():
            rel = str(p.relative_to(card_dir))
            files_payload.append(("files", (p.name, p.read_bytes(), "application/octet-stream")))
            rel_paths.append(rel)

    resp = client.post("/api/import/upload", files=files_payload, data={"relative_paths": rel_paths})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["kind"] == "sd_card"
    assert body["sessions_added"] == 2


def _make_frame(opcode: bytes, payload: bytes) -> bytes:
    """Build a valid checksummed SEFAM Nea response frame."""
    body = bytearray([0x40, 0x00, len(payload) & 0xFF, 0x02, opcode[0]])
    body.extend(payload)
    body.append(0xFD)
    body.append(sum(body) & 0xFF)
    return bytes(body)


def _make_synthetic_qspi_session(
    *,
    start_epoch: int = 1796680444,
    prev_ptr: int = 0x60013BCD,
    total_sec: int = 25672,
    excl2_sec: int = 300,
    minute_tuples: list[tuple[int, int, int, int, int, int, int]] | None = None,
) -> bytes:
    """Build a valid checksummed 79-byte header + N*7-byte SEFAM Nea Auto QSPI session."""
    hdr = bytearray(79)
    hdr[0] = 0xA1
    hdr[1] = 0xFE
    hdr[3] = 0x04
    struct.pack_into("<I", hdr, 4, prev_ptr)
    struct.pack_into("<I", hdr, 10, start_epoch)
    struct.pack_into("<H", hdr, 18, 490)
    hdr[20] = 0x35  # UTC+1 + DST = UTC+2
    struct.pack_into("<III", hdr, 26, total_sec, 0, excl2_sec)
    # 16-byte settings block: PAP=8.0, maskLeak=30 (cat 1), comfort=4.0, ramp=0/0,
    # flags=0x0B (CC+ L1), max=14.0, min=7.0, auto=60 (APAP), humid=0, tube=6
    hdr[63:79] = bytes([80, 0x5E, 40, 0, 0, 0x0B, 140, 70, 60, 60, 60, 120, 0x79, 0, 6, 3])

    rows = minute_tuples or [
        (65, 39, 0x00, 0x00, 0x00, 207, 0x00),  # min 0: P=6.5, L=23.4 (intent 36 -> unint 1.8)
        (69, 53, 0x40, 0x00, 0x00, 218, 0x00),  # min 1: P=6.9, L=31.8 (intent 37 -> unint 9.6), CH=1
        (85, 42, 0x01, 0x00, 0x02, 180, 0x00),  # min 2: P=8.5, L=25.2, OA=1, snore=2
        (92, 95, 0x04, 0x00, 0x00, 175, 0x00),  # min 3: P=9.2, L=57.0, CA=1, large leak (>24 unint)
    ]
    raw = bytearray(hdr)
    for row in rows:
        raw.extend(bytes(row))
    raw[2] = sum(raw[3:]) & 0xFF
    return bytes(raw)


def test_sefam_ble_protocol_framing_readonly_guard_and_responses() -> None:
    # Exact wire framing verified against SEFAM Nea Auto protocol
    assert nea_compute_command(b"@g").hex() == "4000000267fda6"
    assert nea_compute_command(b"@Y").hex() == "4000000259fd98"
    assert nea_compute_command(b"@U" + struct.pack(">IH", 0x6001445E, 96)).hex() == (
        "40000602556001445e0060fdfd"
    )

    # Strict read-only safety guard must reject every write/config/erase/button opcode
    for forbidden in (b"@#", b"@c", b"@H", b"@a", b"@L", b"@o", b"@["):
        with pytest.raises(ValueError, match="non-read-only"):
            nea_compute_command(forbidden)

    # Multi-packet TX chunking & RX reassembly round-trip
    long_frame = nea_compute_command(b"@U" + struct.pack(">IH", 0x60000000, 98))
    assert len(long_frame) == 13
    assert ble_chunk_command(long_frame, send_mtu=16) == [long_frame]

    settings_payload = bytes(
        [
            80, 0x5E, 70, 140, 40, 0, 0, 60, 120, 0x08, 0x79, 60, 60, 0, 6, 3,
            46, 0, 0x3F, 0, 0, 0, 0, 0, *b"17:16:58\x00\x00\x00",
        ]
    )
    sample_resp = _make_frame(b"!", settings_payload)
    chunks = ble_chunk_command(sample_resp, send_mtu=16)
    assert len(chunks) == 3
    reasm = BleFrameReassembler()
    emitted: list[bytes] = []
    for c in chunks:
        emitted.extend(reasm.feed(c))
    assert emitted == [sample_resp]
    assert verify_nea_frame(sample_resp) == (True, False)

    assert parse_device_type(_make_frame(b"g", b"\x38")) == 0x38
    assert parse_serial(_make_frame(b"&", b"1265R00482917       \xa0")) == "1265R00482917"
    assert parse_firmware(_make_frame(b"i", b"VER :A010600")) == "VER :A010600"
    assert parse_hour_meter(_make_frame(b"+", struct.pack(">I", 744183))) == 744183

    st = parse_device_settings(sample_resp)
    assert st["pap_pressure"] == 8.0
    assert st["min_pressure"] == 7.0
    assert st["max_pressure"] == 14.0
    assert st["mask_leak_setting"] == 30
    assert st["therapy_mode"] == "APAP"
    assert st["session_count"] == 46
    assert st["clock_display"] == "17:16:58"

    ram = parse_ram_size_adr(
        _make_frame(b"Y", struct.pack(">HIIII", 0x1000, 0x60000000, 0x00180000, 0x60015061, 0x60000000))
    )
    assert ram.session_buffer_addr == 0x60000000
    assert ram.session_buffer_size == 0x00180000
    assert ram.last_session_pointer == 0x60015061

    structs_payload = b"\x00\x00" + b"".join(
        struct.pack(">HI", sz, addr)
        for sz, addr in (
            (17, 0x40100240),
            (512, 0x40100440),
            (79, 0x00000000),
            (9, 0x20002498),
            (22, 0x40100200),
            (8448, 0x401002C0),
        )
    )
    structs = parse_struct_data(_make_frame(b"w", structs_payload))
    assert structs["currentSession"]["size"] == 79
    assert structs["globalObservance"]["addr"] == 0x20002498

    tbl = parse_session_table_info(
        _make_frame(b"N", struct.pack(">IIIB", 0x40100640, 0xE400, 0x40100BE0, 0x20))
    )
    assert tbl["entry_count"] == 45

    snap = parse_live_snapshot(
        _make_frame(b"k", b"\x00\x00\x00\x00\x07\x28\x64\xc8\x00\x0a\x01" + b"123456")
    )
    assert snap["variant"] == "nea_auto_machine_characteristics"
    assert snap["live_telemetry_supported"] is False
    assert snap["min_pressure_limit_cmh2o"] == 4.0
    assert snap["max_pressure_limit_cmh2o"] == 20.0
    assert snap["tail_ascii"] == "123456"


def test_sefam_ble_session_parse_import_waveforms_and_api(tmp_path: Path) -> None:
    raw_bytes = _make_synthetic_qspi_session()
    assert is_valid_nea_session(raw_bytes)
    assert compute_intentional_leak_raw(30, 65) == 36

    parsed = parse_nea_ble_session(raw_bytes, start_ptr=0x6001445E, end_ptr=0x6001445E + len(raw_bytes))
    assert parsed.sleep_date == "2026-12-07"
    assert parsed.prev_ptr == 0x60013BCD
    assert parsed.total_duration_sec == 25672
    assert parsed.useful_duration_sec == 25372
    assert parsed.settings["therapy_mode"] == "APAP"
    assert parsed.settings["min_pressure"] == 7.0
    assert parsed.settings["max_pressure"] == 14.0
    assert parsed.settings["mask_leak_setting"] == 30
    assert parsed.minute_count == 4
    assert parsed.minutes[0].pressure_cmh2o == 6.5
    assert parsed.minutes[0].leak_unintentional_lpm == 1.8
    assert parsed.minutes[1].ch == 1
    assert parsed.minutes[2].oa == 1 and parsed.minutes[2].snore == 2
    assert parsed.minutes[3].ca == 1

    db_path = tmp_path / "nea.sqlite"
    raw_dir = tmp_path / "raw"
    device = BleDeviceInfo(
        ble_name="1265R00482917BLE",
        ble_address="00000000-0000-0000-0000-000000000001",
        serial="1265R00482917",
        firmware="VER :A010600",
        hour_meter_seconds=744183,
    )

    imp1 = import_ble_sessions_to_db(device, [parsed], db_path=db_path, raw_dir=raw_dir)
    assert imp1.sessions_added == 1
    assert imp1.sessions_skipped == 0
    assert imp1.archive_path is not None and Path(imp1.archive_path).is_file()

    # Re-importing same session must deduplicate
    imp2 = import_ble_sessions_to_db(device, [parsed], db_path=db_path, raw_dir=raw_dir, archive_raw=False)
    assert imp2.sessions_added == 0
    assert imp2.sessions_skipped == 1

    # Offline dump replay into a fresh DB must succeed identically
    db_replay = tmp_path / "replay.sqlite"
    imp_replay = import_ble_dump(imp1.archive_path, db_path=db_replay, raw_dir=raw_dir)
    assert imp_replay.sessions_added == 1
    assert imp_replay.sleep_dates == ["2026-12-07"]

    # CSV export bundle
    csv_dir = tmp_path / "csv_out"
    exp = export_csv_bundle(csv_dir, db_path=db_path, raw_dir=raw_dir)
    assert exp["sessions_exported"] == 1
    assert exp["minutes_exported"] == 4
    assert exp["events_exported"] == 3
    assert (csv_dir / "nea_nightly_summary.csv").is_file()
    assert (csv_dir / "nea_minute_by_minute.csv").is_file()
    assert (csv_dir / "nea_events.csv").is_file()

    # Verify REST API serves BLE 1-min waveforms, events, report, and /api/ble/status
    app = create_app(db_path=db_path, raw_dir=raw_dir)
    client = TestClient(app, base_url="http://127.0.0.1")

    ble_st = client.get("/api/ble/status").json()
    assert ble_st["available"] is True
    assert ble_st["ble_session_count"] == 1

    rep = client.get("/api/report?days=30").json()
    assert not rep["empty"]
    assert rep["device"]["serial"] == "1265R00482917"
    assert rep["ahi_breakdown"]["counts"]["oa"] == 1
    assert rep["ahi_breakdown"]["counts"]["ca"] == 1
    assert rep["ahi_breakdown"]["counts"]["ch"] == 1
    assert rep["pressure"]["max"] == 9.2

    sess_list = client.get("/api/sessions").json()["sessions"]
    assert len(sess_list) == 1
    assert sess_list[0]["source_type"] == "ble"
    assert sess_list[0]["has_waveforms"] == 1
    sid = sess_list[0]["id"]

    wf = client.get(f"/api/sessions/{sid}/waveforms").json()
    assert wf["tracks"]["flow"]["mode"] == "empty"
    assert wf["tracks"]["therapy_pressure"]["mode"] == "raw"
    assert wf["tracks"]["therapy_pressure"]["values"] == [6.5, 6.9, 8.5, 9.2]
    assert wf["tracks"]["leak_unintentional"]["mode"] == "raw"
    assert len(wf["events"]) == 4  # OA, CA, CH, SNORE

    # Mocked POST /api/import/ble endpoint smoke test
    fake_res = BleSyncSummary(
        device=device,
        sessions_read=1,
        sessions_added=0,
        sessions_updated=0,
        sessions_skipped=1,
        incremental_stopped=True,
        sleep_dates=["2026-12-07"],
    )
    with patch("nea_ingest.api.sync_nea_ble", new=AsyncMock(return_value=fake_res)):
        r_ble = client.post("/api/import/ble")
        assert r_ble.status_code == 200, r_ble.text
        body = r_ble.json()
        assert body["kind"] == "ble_sync"
        assert body["device_serial"] == "1265R00482917"
        assert body["sessions_skipped"] == 1
        assert body["incremental_stopped"] is True


def test_ble_incremental_ring_stop_and_header_reuse() -> None:
    """Verify incremental BLE sync stops on already-known session and never re-reads headers."""
    import asyncio

    from nea_ingest.sefam_ble import RamLayout, SefamNeaBleClient

    # Build a 5-session QSPI ring buffer in memory
    base = 0x60000000
    mem = bytearray(0x4000)
    ptrs: list[tuple[int, int, int]] = []
    cur = base
    for i in range(5):
        prev = ptrs[-1][0] if ptrs else base
        epoch = 1796000000 + i * 86400
        blob = _make_synthetic_qspi_session(
            start_epoch=epoch,
            prev_ptr=prev,
            minute_tuples=[(80, 40, 0, 0, 0, 200, 0)] * 20,
        )
        end = cur + len(blob)
        mem[cur - base : end - base] = blob
        ptrs.append((cur, end, epoch))
        cur = end

    last_ptr = cur
    newest_start = ptrs[-1][0]
    cur_hdr = bytearray(79)
    cur_hdr[0:2] = b"\xa1\xfe"
    struct.pack_into("<I", cur_hdr, 4, newest_start)

    ram = RamLayout(
        qspi_size=0x1000,
        session_buffer_addr=base,
        session_buffer_size=len(mem),
        last_session_pointer=last_ptr,
        qspi_start_pointer=base,
    )
    info = BleDeviceInfo(
        ble_name="1265R00482917BLE",
        ble_address="00000000-0000-0000-0000-000000000001",
        serial="1265R00482917",
        firmware="VER :A010600",
        ram_layout=ram,
    )

    class _FakeClient(SefamNeaBleClient):
        def __init__(self) -> None:
            super().__init__("fake", name=info.ble_name, address=info.ble_address)
            self.reads: list[tuple[int, int]] = []

        async def read_device_info(self) -> tuple[BleDeviceInfo, bytes]:
            return info, bytes(cur_hdr)

        async def read_block(self, addr: int, size: int, *, timeout: float = 6.0, retries: int = 2) -> bytes:
            self.reads.append((addr, size))
            off = addr - base
            return bytes(mem[off : off + size])

    # Suppose sessions 0..3 are already in DB; only session 4 (newest) is new
    existing = {f"ble_qspi:{ep}" for _, _, ep in ptrs[:4]}
    fc = _FakeClient()
    _, got, warns, inc_stopped = asyncio.run(
        fc.read_all_sessions(existing_keys=existing, full_resync=False)
    )
    assert not warns
    assert inc_stopped is True
    assert len(got) == 1
    assert got[0].start_epoch == ptrs[4][2]
    # Header of session 4 was read ONCE (79B), body read WITHOUT re-reading 79B,
    # and session 3 stopped after reading ONLY its 79B header!
    total_bytes_read = sum(sz for _, sz in fc.reads)
    expected_bytes = (ptrs[4][1] - ptrs[4][0]) + 79  # 1 full new session + 1 header check
    assert total_bytes_read == expected_bytes
