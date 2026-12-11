"""Unified CLI for SEFAM Nea Auto ingestion, fixture generation, ez Share sync, and local API."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

import uvicorn

from .access_lite_importer import import_access_lite_report
from .ezshare_sync import DEFAULT_EZSHARE_URL, sync_ezshare
from .fixture_generator import generate_synthetic_nea_card
from .schema import DEFAULT_DB_PATH, DEFAULT_RAW_DIR, init_db
from .sefam_ble import (
    BleSyncError,
    export_csv_bundle,
    import_ble_dump,
    record_ble_live,
    sync_nea_ble,
)
from .sefam_parser import import_sefam_directory


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="nea-ingest", description="SEFAM Néa Auto local CPAP data pipeline")
    p.add_argument("--db", type=Path, default=DEFAULT_DB_PATH, help="Path to nea.sqlite")
    p.add_argument("--raw-dir", type=Path, default=DEFAULT_RAW_DIR, help="Path to raw file archive directory")

    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init-db", help="Initialize ./data/nea.sqlite schema")

    p_sd = sub.add_parser("import-sd", help="Import a SEFAM Néa Auto SD card or raw folder dump")
    p_sd.add_argument("path", type=Path, help="SD volume root, model dir (1265R), or serial dir")
    p_sd.add_argument("--no-archive", action="store_true", help="Skip copying raw files into ./data/raw/")

    p_rep = sub.add_parser("import-report", help="Import a Sefam Access Lite or Sefam Analyze PDF/CSV/TXT report")
    p_rep.add_argument("file", type=Path, help="Path to .pdf, .csv, or .txt report")

    p_ez = sub.add_parser("sync-ezshare", help="Sync SEFAM files over Wi-Fi from an ez Share SD card")
    p_ez.add_argument("--url", default=DEFAULT_EZSHARE_URL, help=f"ez Share base URL (default: {DEFAULT_EZSHARE_URL})")

    p_ble = sub.add_parser(
        "sync-ble",
        help="Connect directly to SEFAM Néa Auto over Bluetooth (read-only) and import all stored 1-min sessions",
    )
    p_ble.add_argument("--address", default=None, help="Optional BLE address / macOS CoreBluetooth UUID")
    p_ble.add_argument("--max-sessions", type=int, default=100, help="Maximum sessions to read from QSPI ring buffer (default: 100)")
    p_ble.add_argument("--timeout", type=float, default=10.0, help="BLE scan timeout in seconds (default: 10)")
    p_ble.add_argument("--probe-qspi", action="store_true", help="Also run read-only QSPI/struct probe beyond 0x60180000")
    p_ble.add_argument("--full-resync", action="store_true", help="Re-read all stored QSPI sessions instead of stopping at already-imported nights")
    p_ble.add_argument("--no-archive", action="store_true", help="Skip archiving raw BLE JSON dump into ./data/raw/ble/")

    p_live = sub.add_parser(
        "ble-live",
        help="Stream live real-time @k telemetry snapshots from SEFAM Néa Auto over Bluetooth",
    )
    p_live.add_argument("--address", default=None, help="Optional BLE address / macOS CoreBluetooth UUID")
    p_live.add_argument("--duration", type=float, default=30.0, help="Recording duration in seconds (default: 30)")
    p_live.add_argument("--hz", type=float, default=5.0, help="Polling rate in Hz (default: 5.0)")
    p_live.add_argument("--timeout", type=float, default=10.0, help="BLE scan timeout in seconds (default: 10)")

    p_dump = sub.add_parser("import-ble-dump", help="Replay and import an archived ble_sync_*.json dump offline")
    p_dump.add_argument("file", type=Path, help="Path to ble_sync_*.json")

    p_csv = sub.add_parser("export-csv", help="Export nightly summary, minute-by-minute, and event CSVs")
    p_csv.add_argument("--out", type=Path, required=True, help="Output directory for CSV files")

    p_fix = sub.add_parser("generate-fixtures", help="Generate synthetic SEFAM Néa Auto SD card & optionally import")
    p_fix.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_DB_PATH.parent / "fixtures" / "synthetic_nea_card",
        help="Output folder for synthetic SD card tree",
    )
    p_fix.add_argument("--nights", type=int, default=14, help="Number of nights to generate (default: 14)")
    p_fix.add_argument("--import", dest="do_import", action="store_true", help="Import into fixtures/sample.sqlite, or an explicit non-default --db")

    p_srv = sub.add_parser("serve", help="Run the local FastAPI backend & web reporting dashboard")
    p_srv.add_argument("--host", default="127.0.0.1", help="Bind address (default: 127.0.0.1)")
    p_srv.add_argument("--port", type=int, default=8765, help="Port (default: 8765)")
    p_srv.add_argument("--reload", action="store_true", help="Enable dev auto-reload")

    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.cmd == "init-db":
        path = init_db(args.db)
        print(f"Initialized SQLite database: {path}")
        return 0

    if args.cmd == "import-sd":
        imp = import_sefam_directory(
            args.path,
            db_path=args.db,
            raw_dir=args.raw_dir,
            archive_raw=not args.no_archive,
        )
        print(
            f"[SEFAM] {imp.model} ({imp.device_serial}, fw={imp.firmware or 'n/a'}): "
            f"+{imp.sessions_added} added, ~{imp.sessions_updated} updated, ={imp.sessions_skipped} skipped"
        )
        for w in imp.warnings[:10]:
            print(f"  [WARN] {w}")
        return 0

    if args.cmd == "import-report":
        res = import_access_lite_report(args.file, db_path=args.db, raw_dir=args.raw_dir)
        print(
            f"[Access Lite] {res.source_file} ({res.format_detected.upper()}): "
            f"+{res.rows_imported} added, ~{res.rows_updated} updated, ={res.rows_skipped} skipped"
        )
        for w in res.warnings:
            print(f"  [WARN] {w}")
        return 0

    if args.cmd == "sync-ezshare":
        res = sync_ezshare(base_url=args.url, db_path=args.db, raw_dir=args.raw_dir)
        if not res.reachable:
            print(f"[ez Share] Not reachable at {args.url}")
            return 3
        if res.error:
            print(f"[ez Share] Error: {res.error}", file=sys.stderr)
            return 1
        imp = res.import_summary
        print(
            f"[ez Share] Downloaded {res.files_downloaded} file(s), skipped {res.files_skipped}; "
            f"sessions +{imp.sessions_added if imp else 0}, ~{imp.sessions_updated if imp else 0}"
        )
        return 0

    if args.cmd == "sync-ble":
        try:
            res = asyncio.run(
                sync_nea_ble(
                    address=args.address,
                    db_path=args.db,
                    raw_dir=args.raw_dir,
                    max_sessions=args.max_sessions,
                    scan_timeout=args.timeout,
                    probe_qspi=args.probe_qspi,
                    full_resync=args.full_resync,
                    archive_raw=not args.no_archive,
                    progress_cb=lambda msg: print(f"[BLE] {msg}", flush=True),
                )
            )
        except BleSyncError as exc:
            print(f"[BLE] {exc}", file=sys.stderr)
            return 2

        dev = res.device
        print(
            f"[BLE] {dev.model} ({dev.serial}, fw={dev.firmware or 'n/a'}, "
            f"hours={dev.hour_meter_seconds / 3600:.1f}h): "
            f"read {res.sessions_read}, +{res.sessions_added} added, "
            f"~{res.sessions_updated} updated, ={res.sessions_skipped} skipped"
        )
        if res.sleep_dates:
            print(f"[BLE] Sleep dates: {res.sleep_dates[0]} .. {res.sleep_dates[-1]} ({len(res.sleep_dates)} night(s))")
        if res.archive_path:
            print(f"[BLE] Raw archive saved: {res.archive_path}")
        if res.qspi_probe:
            print("[BLE] Read-only QSPI extra-region probe:")
            print(json.dumps(res.qspi_probe, indent=2))
        for w in res.warnings[:10]:
            print(f"  [WARN] {w}")
        return 0

    if args.cmd == "ble-live":
        def _on_sample(snap: dict) -> None:
            if snap.get("live_telemetry_supported") is False:
                print(
                    f"[LIVE] {snap['ts_utc']} | NeaAuto @k returns static machineCharacteristics "
                    f"(limits {snap.get('min_pressure_limit_cmh2o')}–{snap.get('max_pressure_limit_cmh2o')} cmH2O) | "
                    f"payload={snap.get('payload_hex', '')}",
                    flush=True,
                )
                return
            p = snap.get("pressure_cmh2o", "—")
            fl = snap.get("flow_lpm", "—")
            st = snap.get("state_byte", "—")
            print(
                f"[LIVE] {snap['ts_utc']} | state={st} | P={p} cmH2O | Flow={fl} L/min | "
                f"payload={snap.get('payload_hex', '')}",
                flush=True,
            )

        try:
            out_path, cnt = asyncio.run(
                record_ble_live(
                    address=args.address,
                    raw_dir=args.raw_dir,
                    duration_sec=args.duration,
                    hz=args.hz,
                    scan_timeout=args.timeout,
                    sample_cb=_on_sample,
                )
            )
        except BleSyncError as exc:
            print(f"[BLE] {exc}", file=sys.stderr)
            return 2
        print(f"[LIVE] Recorded {cnt} snapshot(s) to {out_path}")
        return 0

    if args.cmd == "import-ble-dump":
        res = import_ble_dump(args.file, db_path=args.db, raw_dir=args.raw_dir)
        print(
            f"[BLE Dump] {res.device.serial}: read {res.sessions_read}, "
            f"+{res.sessions_added} added, ~{res.sessions_updated} updated, ={res.sessions_skipped} skipped"
        )
        for w in res.warnings[:10]:
            print(f"  [WARN] {w}")
        return 0

    if args.cmd == "export-csv":
        exp = export_csv_bundle(args.out, db_path=args.db, raw_dir=args.raw_dir)
        print(
            f"[CSV] Exported {exp['sessions_exported']} session(s), "
            f"{exp['minutes_exported']} minute row(s), {exp['events_exported']} event(s) -> {exp['out_dir']}"
        )
        return 0

    if args.cmd == "generate-fixtures":
        out = generate_synthetic_nea_card(args.out, nights=args.nights)
        print(f"[Fixture] Generated {args.nights}-night synthetic SEFAM Néa Auto card at: {out}")
        if args.do_import:
            if args.db.resolve() == DEFAULT_DB_PATH.resolve():
                args.db = DEFAULT_DB_PATH.parent / "fixtures" / "sample.sqlite"
            imp = import_sefam_directory(out, db_path=args.db, archive_raw=False)
            print(
                f"[Fixture] Imported into {args.db}: +{imp.sessions_added} added, "
                f"~{imp.sessions_updated} updated, ={imp.sessions_skipped} skipped"
            )
        return 0

    if args.cmd == "serve":
        os.environ["NEA_DB_PATH"] = str(args.db.resolve())
        os.environ["NEA_RAW_DIR"] = str(args.raw_dir.resolve())
        uvicorn.run("nea_ingest.api:create_app", factory=True, host=args.host, port=args.port, reload=args.reload)
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
