#!/usr/bin/env python3
"""Reproducible end-to-end performance benchmark suite for nea-reporter.

Measures real wall-clock throughput across every backend domain:
  1. SD card full-night (8h @ 10 Hz Flow, 5 Hz Pressure, 1 Hz Leak) binary parsing,
     breath metrics, 1s overview generation, and multi-night SQLite ingestion.
  2. BLE QSPI 45-night (18,000 minute blocks) binary parsing + SQLite ingestion.
  3. BLE incremental sync protocol simulation (round-trips for daily morning sync vs full).
  4. FastAPI waveform envelope & raw slice serving (pan/zoom hot path) + clinical report API.
  5. SQLite daily summary rollup (`rebuild_daily_summaries`).
  6. CSV bundle export (45 nights / 18,000 minutes).

Run:
  cd ingest && .venv/bin/python benchmarks/bench_pipeline.py
"""

from __future__ import annotations

import json
import struct
import tempfile
import time
from pathlib import Path
from typing import Any

import numpy as np
from fastapi.testclient import TestClient

from nea_ingest.api import create_app
from nea_ingest.fixture_generator import generate_synthetic_nea_card
from nea_ingest.schema import get_connection, rebuild_daily_summaries
from nea_ingest.sefam_ble import (
    BleDeviceInfo,
    RamLayout,
    SefamNeaBleClient,
    export_csv_bundle,
    import_ble_sessions_to_db,
    parse_nea_ble_session,
)
from nea_ingest.sefam_parser import (
    build_overview_1s,
    compute_breath_metrics,
    import_sefam_directory,
)


def make_synthetic_ble_sessions(count: int = 45, minutes_each: int = 400) -> list[tuple[int, int, bytes]]:
    """Generate realistic synthetic 79B + N*7B SEFAM Nea Auto QSPI binary sessions."""
    rng = np.random.default_rng(42)
    base_epoch = 1793052000  # 2026-10-26 22:00 UTC
    out: list[tuple[int, int, bytes]] = []
    ptr = 0x60000000

    for idx in range(count):
        prev_ptr = ptr - (79 + minutes_each * 7) if idx > 0 else 0
        hdr = bytearray(79)
        hdr[0] = 0xA1
        hdr[1] = 0xFE
        hdr[3] = 0x04
        struct.pack_into("<I", hdr, 4, max(0, prev_ptr))
        ts_sec = base_epoch + idx * 86400
        struct.pack_into("<I", hdr, 10, ts_sec)
        struct.pack_into("<H", hdr, 18, 0)
        hdr[20] = 0x35
        total_sec = minutes_each * 60
        struct.pack_into("<III", hdr, 26, total_sec, 0, 120)
        # 16B settings block at [63:79]
        hdr[63:79] = bytes([80, 0x5E, 40, 10, 30, 0x0B, 140, 70, 60, 60, 60, 120, 0x79, 4, 3, 1])

        p = rng.integers(68, 125, size=minutes_each, dtype=np.uint8)
        lk = rng.integers(38, 72, size=minutes_each, dtype=np.uint8)
        ev = np.zeros(minutes_each, dtype=np.uint8)
        ev[rng.choice(minutes_each, size=max(1, minutes_each // 35), replace=False)] = 0x01
        ev[rng.choice(minutes_each, size=max(1, minutes_each // 80), replace=False)] |= 0x04
        ev[rng.choice(minutes_each, size=max(1, minutes_each // 40), replace=False)] |= 0x10
        flags = np.zeros(minutes_each, dtype=np.uint8)
        sn = rng.integers(0, 4, size=minutes_each, dtype=np.uint8)
        uaw = rng.integers(150, 230, size=minutes_each, dtype=np.uint8)
        rcs = np.zeros(minutes_each, dtype=np.uint8)

        body = np.column_stack((p, lk, ev, flags, sn, uaw, rcs)).tobytes()
        blob = bytearray(hdr) + body
        blob[2] = sum(blob[3:]) & 0xFF
        raw = bytes(blob)
        end_ptr = ptr + len(raw)
        out.append((ptr, end_ptr, raw))
        ptr = end_ptr

    return out


def bench_once(label: str, fn: Any, iterations: int = 1) -> float:
    t0 = time.perf_counter()
    for _ in range(iterations):
        fn()
    dt = (time.perf_counter() - t0) / iterations
    return dt


def run_benchmarks() -> dict[str, Any]:
    results: dict[str, Any] = {}
    with tempfile.TemporaryDirectory(prefix="nea_bench_") as tmp:
        tmp_path = Path(tmp)

        # --- 1. Full 8-hour night signal kernels (288,000 samples @ 10 Hz) ---
        rng = np.random.default_rng(7)
        n_10hz = 8 * 3600 * 10  # 288,000 samples (full 8h night)
        t = np.arange(n_10hz, dtype=np.float32) * 0.1
        flow = (30.0 * np.sin(2.0 * np.pi * t / 4.0) + rng.normal(0, 1.5, n_10hz)).astype(np.float32)
        det = np.where(flow > 0, 0x20, 0x00).astype(np.uint8)

        results["breath_metrics_8h_ms"] = round(
            bench_once("breath_metrics", lambda: compute_breath_metrics(flow, 10, det), iterations=5) * 1000, 3
        )
        results["overview_1s_8h_ms"] = round(
            bench_once("overview_1s", lambda: build_overview_1s(flow, 10), iterations=5) * 1000, 3
        )

        # --- 2. Multi-night SD card ingestion (8 nights x ~1.6h @ 10Hz) ---
        card_dir = tmp_path / "sd_card"
        generate_synthetic_nea_card(card_dir, nights=8, duration_scale=0.25)
        sd_db = tmp_path / "sd.sqlite"
        sd_raw = tmp_path / "sd_raw"
        t0 = time.perf_counter()
        imp_sd = import_sefam_directory(card_dir, db_path=sd_db, raw_dir=sd_raw, archive_raw=True)
        results["sd_import_8nights_ms"] = round((time.perf_counter() - t0) * 1000, 2)
        results["sd_sessions_added"] = imp_sd.sessions_added

        # --- 3. API waveform envelope + raw zoom + clinical report on 8h-scale SD DB ---
        app = create_app(db_path=sd_db, raw_dir=sd_raw)
        client = TestClient(app, base_url="http://127.0.0.1")
        sess_list = client.get("/api/sessions").json()["sessions"]
        sid = sess_list[0]["id"]
        s_ms = sess_list[0]["start_time_ms"]
        e_ms = sess_list[0]["end_time_ms"]

        # Warm one request, then time 30 pan/zoom envelope requests and 30 raw 30s zoom requests
        client.get(f"/api/sessions/{sid}/waveforms?start_ms={s_ms}&end_ms={e_ms}&max_points=1800")
        results["api_waveforms_envelope_ms"] = round(
            bench_once(
                "api_wf_env",
                lambda: client.get(
                    f"/api/sessions/{sid}/waveforms?start_ms={s_ms}&end_ms={e_ms}&max_points=1800"
                ),
                iterations=20,
            )
            * 1000,
            3,
        )
        results["api_waveforms_raw30s_ms"] = round(
            bench_once(
                "api_wf_raw",
                lambda: client.get(
                    f"/api/sessions/{sid}/waveforms?start_ms={s_ms + 60000}&end_ms={s_ms + 90000}&max_points=1800"
                ),
                iterations=20,
            )
            * 1000,
            3,
        )
        results["api_report_ms"] = round(
            bench_once("api_report", lambda: client.get("/api/report?days=30"), iterations=30) * 1000, 3
        )

        # --- 4. BLE QSPI 45-night (18,000 minute blocks) parse + SQLite import + rollup + CSV ---
        raw_sessions = make_synthetic_ble_sessions(count=45, minutes_each=400)
        t0 = time.perf_counter()
        parsed_ble = [
            parse_nea_ble_session(raw, start_ptr=sp, end_ptr=ep, verify_checksum=True)
            for sp, ep, raw in raw_sessions
        ]
        results["ble_parse_45nights_ms"] = round((time.perf_counter() - t0) * 1000, 3)

        ble_db = tmp_path / "ble.sqlite"
        ble_raw = tmp_path / "ble_raw"
        dev = BleDeviceInfo(
            ble_name="1265R00000001BLE",
            ble_address="00000000-0000-0000-0000-000000000001",
            serial="1265R00000001",
            firmware="VER :A010600",
            hour_meter_seconds=500000,
        )
        t0 = time.perf_counter()
        import_ble_sessions_to_db(dev, parsed_ble, db_path=ble_db, raw_dir=ble_raw, archive_raw=True)
        results["ble_import_45nights_ms"] = round((time.perf_counter() - t0) * 1000, 2)

        # Daily summary rebuild on 45 nights
        conn = get_connection(ble_db)
        try:
            results["rebuild_daily_45nights_ms"] = round(
                bench_once("rebuild_daily", lambda: rebuild_daily_summaries(conn), iterations=10) * 1000, 3
            )
        finally:
            conn.close()

        # CSV export of 45 nights / 18,000 minutes
        csv_dir = tmp_path / "csv_out"
        results["csv_export_45nights_ms"] = round(
            bench_once(
                "csv_export",
                lambda: export_csv_bundle(csv_dir, db_path=ble_db, raw_dir=ble_raw),
                iterations=5,
            )
            * 1000,
            2,
        )

        # --- 5. BLE incremental sync protocol round-trip comparison (45 nights, 1 new night) ---
        import asyncio

        base = 0x60000000
        total_mem = sum(len(raw) for _, _, raw in raw_sessions) + 1024
        mem = bytearray(total_mem)
        for sp, ep, raw in raw_sessions:
            mem[sp - base : ep - base] = raw
        last_ptr = raw_sessions[-1][1]
        newest_start = raw_sessions[-1][0]
        cur_hdr = bytearray(79)
        cur_hdr[0:2] = b"\xa1\xfe"
        struct.pack_into("<I", cur_hdr, 4, newest_start)
        ram = RamLayout(
            qspi_size=0x1000,
            session_buffer_addr=base,
            session_buffer_size=total_mem,
            last_session_pointer=last_ptr,
            qspi_start_pointer=base,
        )
        sim_info = BleDeviceInfo(
            ble_name="1265R00000001BLE",
            ble_address="00000000-0000-0000-0000-000000000001",
            serial="1265R00000001",
            firmware="VER :A010600",
            ram_layout=ram,
        )

        class _SimClient(SefamNeaBleClient):
            def __init__(self) -> None:
                super().__init__("sim", name=sim_info.ble_name, address=sim_info.ble_address)
                self.block_reads = 0
                self.bytes_read = 0

            async def read_device_info(self) -> tuple[BleDeviceInfo, bytes]:
                return sim_info, bytes(cur_hdr)

            async def read_block(self, addr: int, size: int, *, timeout: float = 6.0, retries: int = 2) -> bytes:
                self.block_reads += 1
                self.bytes_read += size
                off = addr - base
                return bytes(mem[off : off + size])

        c_full = _SimClient()
        asyncio.run(c_full.read_all_sessions(full_resync=True))
        existing_44 = {
            f"ble_qspi:{struct.unpack_from('<I', raw, 10)[0]}" for _, _, raw in raw_sessions[:-1]
        }
        c_inc = _SimClient()
        asyncio.run(c_inc.read_all_sessions(existing_keys=existing_44, full_resync=False))
        results["ble_full_45nights_blocks"] = c_full.block_reads
        results["ble_incremental_1new_blocks"] = c_inc.block_reads
        results["ble_incremental_speedup_x"] = round(c_full.block_reads / max(1, c_inc.block_reads), 1)

    return results


if __name__ == "__main__":
    res = run_benchmarks()
    print(json.dumps(res, indent=2))
