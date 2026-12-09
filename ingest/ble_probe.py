#!/usr/bin/env python3
"""macOS BLE discovery, GATT enumeration, and telemetry probe for SEFAM Nea Auto (REF M-117012).

Hardware ground truth:
- SEFAM Nea Auto BLE transmits nightly summary telemetry (usage, AHI, leak summary) and
  comfort/humidifier state for Sefam Access Lite (iOS id1407168346). It does NOT stream
  breath-by-breath raw waveforms (those live exclusively on the SD card).

Usage examples:
  python3 ble_probe.py --scan-only --duration 10
  python3 ble_probe.py --duration 12 --listen 25
  python3 ble_probe.py --address <MAC-OR-CORELUETOOTH-UUID> --listen 30
  python3 ble_probe.py --replay ../data/raw/ble/ble_capture_20261209.jsonl
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Allow running directly as `./ingest/ble_probe.py` without installing package first
sys.path.insert(0, str(Path(__file__).resolve().parent))

from nea_ingest.schema import (
    DEFAULT_DB_PATH,
    DEFAULT_RAW_DIR,
    get_connection,
    init_db,
    rebuild_daily_summaries,
)

SEFAM_NAME_PATTERNS = (
    "sefam",
    "nea",
    "néa",
    "sbox",
    "s.box",
    "reve",
    "rêve",
    "1265",
    "m-117012",
    "cpap",
)

# Standard Bluetooth SIG Device Information & Time UUIDs (short 16-bit prefixes)
STANDARD_CHAR_LABELS: dict[str, str] = {
    "00002a00": "Device Name",
    "00002a19": "Battery Level",
    "00002a24": "Model Number String",
    "00002a25": "Serial Number String",
    "00002a26": "Firmware Revision String",
    "00002a27": "Hardware Revision String",
    "00002a28": "Software Revision String",
    "00002a29": "Manufacturer Name String",
    "00002a2b": "Current Time",
}


def is_sefam_candidate(name: str | None, service_uuids: list[str], extra_filter: str | None = None) -> bool:
    hay = (name or "").lower()
    if extra_filter and extra_filter.lower() in hay:
        return True
    if any(tok in hay for tok in SEFAM_NAME_PATTERNS):
        return True
    # Match Nordic UART (6e400001) or Microchip/HM-10 transparent UART often used by medical BLE modules
    for uuid in service_uuids:
        u = uuid.lower()
        if u.startswith("6e400001") or u.startswith("0000ffe0") or u.startswith("49535343"):
            if hay:
                return True
    return False


def safe_ascii_preview(payload: bytes) -> str:
    return "".join(chr(b) if 32 <= b <= 126 else "." for b in payload)


def decode_ble_summary_payload(char_uuid: str, payload: bytes) -> dict[str, Any] | None:
    """Attempt to decode accessible summary telemetry or Device Info from a BLE GATT frame.

    Supports:
    1. Standard BLE Device Information Service ASCII strings (Serial, Model, Firmware, Manufacturer).
    2. Key-value / JSON / CSV text telemetry payloads (e.g. `AHI=2.4;USAGE=432;LEAK=3.5;HUMID=4`).
    3. Structured summary frames when labeled keys are detected.
    Raw bytes are always logged separately so unknown proprietary binary frames can be analyzed later.
    """
    if not payload:
        return None

    prefix = char_uuid.lower()[:8]
    if prefix in STANDARD_CHAR_LABELS:
        if prefix == "00002a19" and len(payload) >= 1:
            return {"field": "battery_pct", "value": int(payload[0])}
        text = payload.decode("utf-8", errors="ignore").strip("\x00 \r\n\t")
        if text:
            return {"field": STANDARD_CHAR_LABELS[prefix], "value": text}

    # Attempt UTF-8 / ASCII structured text decode (some BLE UART telemetry frames use JSON or KV)
    try:
        text = payload.decode("utf-8").strip("\x00 \r\n\t")
    except UnicodeDecodeError:
        return None

    if not text:
        return None

    # JSON object payload
    if text.startswith("{") and text.endswith("}"):
        try:
            obj = json.loads(text)
            if isinstance(obj, dict):
                return {"format": "json", "metrics": obj}
        except json.JSONDecodeError:
            pass

    # Key=Value or Key:Value text summary heuristics
    metrics: dict[str, Any] = {}
    patterns: list[tuple[str, str]] = [
        ("ahi", r"\b(?:ahi|iah)\s*[:=]\s*([0-9]+(?:\.[0-9]+)?)\b"),
        ("oa_index", r"\b(?:oa|oai)\s*[:=]\s*([0-9]+(?:\.[0-9]+)?)\b"),
        ("ca_index", r"\b(?:ca|cai)\s*[:=]\s*([0-9]+(?:\.[0-9]+)?)\b"),
        ("h_index", r"\b(?:hi|hyp)\s*[:=]\s*([0-9]+(?:\.[0-9]+)?)\b"),
        ("usage_hours", r"\b(?:usage|hours|dur(?:ation)?)\s*[:=]\s*([0-9]+(?:\.[0-9]+)?)\s*h?\b"),
        ("usage_minutes", r"\b(?:usage_min|mins|minutes)\s*[:=]\s*([0-9]+)\b"),
        ("leak_median", r"\b(?:leak|fuites?)\s*[:=]\s*([0-9]+(?:\.[0-9]+)?)\b"),
        ("pressure_p95", r"\b(?:p95|press(?:ure)?)\s*[:=]\s*([0-9]+(?:\.[0-9]+)?)\b"),
        ("humidifier_level", r"\b(?:humid(?:ifier)?|h2o)\s*[:=]\s*([0-9]+)\b"),
        ("sleep_date", r"\b(20\d{2}-\d{2}-\d{2})\b"),
    ]
    for key, pat in patterns:
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            val = m.group(1)
            metrics[key] = val if key == "sleep_date" else float(val)

    if metrics:
        return {"format": "kv_text", "metrics": metrics, "raw_text": text}
    return None


def log_ble_event(
    db_path: Path,
    jsonl_path: Path,
    *,
    event_type: str,
    device_name: str | None = None,
    device_address: str | None = None,
    rssi: int | None = None,
    service_uuid: str | None = None,
    char_uuid: str | None = None,
    payload_hex: str | None = None,
    decoded: dict[str, Any] | None = None,
) -> None:
    record = {
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "event_type": event_type,
        "device_name": device_name,
        "device_address": device_address,
        "rssi": rssi,
        "service_uuid": service_uuid,
        "char_uuid": char_uuid,
        "payload_hex": payload_hex,
        "decoded": decoded,
    }
    jsonl_path.parent.mkdir(parents=True, exist_ok=True)
    with jsonl_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")

    conn = get_connection(db_path)
    try:
        conn.execute(
            """
            INSERT INTO ble_probe_logs (
                device_name, device_address, rssi, event_type,
                service_uuid, char_uuid, payload_hex, decoded_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                device_name,
                device_address,
                rssi,
                event_type,
                service_uuid,
                char_uuid,
                payload_hex,
                json.dumps(decoded) if decoded is not None else None,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def ingest_decoded_ble_summary(
    db_path: Path,
    device_serial: str,
    metrics: dict[str, Any],
    firmware: str | None = None,
) -> bool:
    """Persist decoded BLE nightly summary metrics into nea.sqlite (source_type='ble')."""
    usage_hours = metrics.get("usage_hours")
    if usage_hours is None and metrics.get("usage_minutes") is not None:
        usage_hours = float(metrics["usage_minutes"]) / 60.0
    ahi = metrics.get("ahi")
    if usage_hours is None and ahi is None:
        return False

    sleep_date = str(metrics.get("sleep_date") or datetime.now().strftime("%Y-%m-%d"))
    try:
        dt = datetime.strptime(sleep_date, "%Y-%m-%d").replace(hour=22, minute=0, second=0)
    except ValueError:
        dt = datetime.now().replace(hour=22, minute=0, second=0, microsecond=0)
        sleep_date = dt.strftime("%Y-%m-%d")

    usage_sec = float(usage_hours or 0.0) * 3600.0
    start_ms = int(dt.timestamp() * 1000)
    end_ms = start_ms + int(usage_sec * 1000)
    session_key = f"ble:{sleep_date}"

    conn = get_connection(db_path)
    try:
        conn.execute(
            """
            INSERT INTO devices (serial, brand, model, model_code, firmware, last_imported_at)
            VALUES (?, 'Sefam', 'Néa Auto', '1265R', ?, CURRENT_TIMESTAMP)
            ON CONFLICT(serial) DO UPDATE SET
                firmware = COALESCE(excluded.firmware, devices.firmware),
                last_imported_at = CURRENT_TIMESTAMP
            """,
            (device_serial, firmware),
        )
        device_id = int(
            conn.execute("SELECT id FROM devices WHERE serial = ?", (device_serial,)).fetchone()["id"]
        )

        ahi_val = float(ahi or 0.0)
        oa_idx = float(metrics.get("oa_index") or 0.0)
        ca_idx = float(metrics.get("ca_index") or 0.0)
        h_idx = float(metrics.get("h_index") or 0.0)
        hours = usage_sec / 3600.0
        oa_cnt = int(round(oa_idx * hours)) if hours > 0 else 0
        ca_cnt = int(round(ca_idx * hours)) if hours > 0 else 0
        h_cnt = int(round(h_idx * hours)) if hours > 0 else 0

        conn.execute(
            """
            INSERT INTO sessions (
                device_id, session_key, source_type, sleep_date,
                start_time_ms, end_time_ms, span_seconds, usage_seconds, has_waveforms,
                oa_count, ca_count, hypopnea_count,
                ahi, ahi_no_ch, oa_index, ca_index, h_index,
                pressure_p95, leak_unintentional_median, humidifier_level,
                raw_metadata_json
            ) VALUES (?, ?, 'ble', ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(device_id, session_key) DO UPDATE SET
                usage_seconds = excluded.usage_seconds,
                ahi = excluded.ahi,
                ahi_no_ch = excluded.ahi_no_ch,
                pressure_p95 = COALESCE(excluded.pressure_p95, sessions.pressure_p95),
                leak_unintentional_median = COALESCE(excluded.leak_unintentional_median, sessions.leak_unintentional_median),
                humidifier_level = COALESCE(excluded.humidifier_level, sessions.humidifier_level),
                raw_metadata_json = excluded.raw_metadata_json,
                updated_at = CURRENT_TIMESTAMP
            """,
            (
                device_id,
                session_key,
                sleep_date,
                start_ms,
                end_ms,
                usage_sec,
                usage_sec,
                oa_cnt,
                ca_cnt,
                h_cnt,
                round(ahi_val, 3),
                round(ahi_val, 3),
                round(oa_idx, 3),
                round(ca_idx, 3),
                round(h_idx, 3),
                metrics.get("pressure_p95"),
                metrics.get("leak_median"),
                int(metrics["humidifier_level"]) if metrics.get("humidifier_level") is not None else None,
                json.dumps(metrics),
            ),
        )
        rebuild_daily_summaries(conn, [sleep_date])
        conn.execute(
            """
            INSERT INTO import_runs (source_type, source_path, sessions_added, status, notes)
            VALUES ('ble', ?, 1, 'ok', ?)
            """,
            (device_serial, f"BLE summary decoded for {sleep_date}"),
        )
        conn.commit()
    finally:
        conn.close()
    return True


def replay_ble_log(jsonl_path: Path, db_path: Path) -> int:
    """Replay a captured JSONL BLE log offline and ingest any decodable telemetry."""
    init_db(db_path)
    decoded_count = 0
    serial = "1265R-BLE-UNKNOWN"
    firmware: str | None = None

    for line in jsonl_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        char_uuid = rec.get("char_uuid") or ""
        hex_str = rec.get("payload_hex") or ""
        if not hex_str:
            continue
        payload = bytes.fromhex(hex_str)
        decoded = decode_ble_summary_payload(char_uuid, payload)
        if not decoded:
            continue
        if decoded.get("field") == "Serial Number String":
            serial = str(decoded["value"])
        elif decoded.get("field") == "Firmware Revision String":
            firmware = str(decoded["value"])
        elif "metrics" in decoded:
            if ingest_decoded_ble_summary(db_path, serial, decoded["metrics"], firmware):
                decoded_count += 1
    return decoded_count


async def run_ble_probe(args: argparse.Namespace) -> int:
    try:
        from bleak import BleakClient, BleakScanner
    except ImportError:
        print("ERROR: 'bleak' is not installed. Run: uv pip install bleak", file=sys.stderr)
        return 2

    db_path = Path(args.db)
    init_db(db_path)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    jsonl_path = Path(args.raw_dir) / "ble" / f"ble_capture_{ts}.jsonl"

    target_address: str | None = args.address
    target_name: str | None = None

    if not target_address:
        print(f"[BLE] Scanning for nearby BLE devices ({args.duration}s)...")
        print("[BLE] Tip: Wake your SEFAM Néa Auto display and ensure Bluetooth is enabled on the unit.")
        try:
            discovered = await BleakScanner.discover(timeout=args.duration, return_adv=True)
        except Exception as exc:  # noqa: BLE001
            print(f"[BLE] Scan failed: {exc}", file=sys.stderr)
            print(
                "[BLE] On macOS, grant Bluetooth access to Terminal/iTerm in:\n"
                "      System Settings -> Privacy & Security -> Bluetooth",
                file=sys.stderr,
            )
            return 1

        candidates: list[tuple[Any, Any]] = []
        print(f"\n[BLE] Found {len(discovered)} BLE device(s):")
        for addr, (dev, adv) in sorted(
            discovered.items(), key=lambda kv: getattr(kv[1][1], "rssi", -999), reverse=True
        ):
            name = dev.name or adv.local_name or "(unnamed)"
            rssi = getattr(adv, "rssi", None)
            uuids = list(getattr(adv, "service_uuids", []) or [])
            mfg = {f"0x{k:04X}": v.hex() for k, v in (getattr(adv, "manufacturer_data", {}) or {}).items()}
            svc_data = {k: v.hex() for k, v in (getattr(adv, "service_data", {}) or {}).items()}
            matched = is_sefam_candidate(name, uuids, args.name_filter)
            marker = "  <-- SEFAM CANDIDATE" if matched else ""
            if matched or args.show_all:
                print(f"  {addr} | RSSI={rssi} | Name={name!r} | UUIDs={uuids} | Mfg={mfg}{marker}")

            if matched or args.log_all:
                log_ble_event(
                    db_path,
                    jsonl_path,
                    event_type="advertisement",
                    device_name=name,
                    device_address=addr,
                    rssi=rssi,
                    decoded={"service_uuids": uuids, "manufacturer_data": mfg, "service_data": svc_data},
                )
            if matched:
                candidates.append((dev, adv))

        if args.scan_only:
            print(f"\n[BLE] Scan complete. Raw log saved to: {jsonl_path}")
            return 0

        if not candidates:
            print(
                "\n[BLE] No SEFAM Néa Auto peripheral matched automatically.\n"
                "      Re-run with `--scan-only --show-all` to list every nearby BLE device,\n"
                "      then pass `--address <UUID>` to inspect the Néa directly."
            )
            return 0

        dev, _ = candidates[0]
        target_address = dev.address
        target_name = dev.name

    print(f"\n[BLE] Connecting to {target_name or target_address} ({target_address})...")
    device_serial = f"1265R-BLE-{target_address[-6:].replace(':', '').replace('-', '')}"
    firmware: str | None = None
    notify_count = 0

    try:
        async with BleakClient(target_address, timeout=15.0) as client:
            print(f"[BLE] Connected: {client.is_connected}")
            services = client.services
            gatt_summary: list[dict[str, Any]] = []
            notify_chars: list[tuple[str, str]] = []

            for svc in services:
                svc_entry: dict[str, Any] = {
                    "service_uuid": svc.uuid,
                    "description": svc.description,
                    "characteristics": [],
                }
                print(f"\n  Service {svc.uuid} ({svc.description})")
                for ch in svc.characteristics:
                    props = list(ch.properties)
                    label = STANDARD_CHAR_LABELS.get(ch.uuid.lower()[:8], ch.description)
                    ch_entry: dict[str, Any] = {
                        "uuid": ch.uuid,
                        "properties": props,
                        "label": label,
                        "descriptors": [d.uuid for d in ch.descriptors],
                    }
                    print(f"    Char {ch.uuid} [{', '.join(props)}] — {label}")

                    if "read" in props:
                        try:
                            val = bytes(await client.read_gatt_char(ch.uuid))
                            ch_entry["read_hex"] = val.hex()
                            ch_entry["ascii"] = safe_ascii_preview(val)
                            decoded = decode_ble_summary_payload(ch.uuid, val)
                            ch_entry["decoded"] = decoded
                            print(f"      READ ({len(val)}B): hex={val.hex()} ascii={ch_entry['ascii']!r}")
                            if decoded:
                                print(f"      DECODED: {decoded}")
                                if decoded.get("field") == "Serial Number String":
                                    device_serial = str(decoded["value"])
                                elif decoded.get("field") == "Firmware Revision String":
                                    firmware = str(decoded["value"])
                                elif "metrics" in decoded:
                                    ingest_decoded_ble_summary(db_path, device_serial, decoded["metrics"], firmware)
                            log_ble_event(
                                db_path,
                                jsonl_path,
                                event_type="gatt_read",
                                device_name=target_name,
                                device_address=target_address,
                                service_uuid=svc.uuid,
                                char_uuid=ch.uuid,
                                payload_hex=val.hex(),
                                decoded=decoded,
                            )
                        except Exception as exc:  # noqa: BLE001
                            ch_entry["read_error"] = str(exc)
                            print(f"      READ ERROR: {exc}")

                    if "notify" in props or "indicate" in props:
                        notify_chars.append((svc.uuid, ch.uuid))

                    svc_entry["characteristics"].append(ch_entry)
                gatt_summary.append(svc_entry)

            log_ble_event(
                db_path,
                jsonl_path,
                event_type="gatt_dump",
                device_name=target_name,
                device_address=target_address,
                decoded={"services": gatt_summary},
            )

            if notify_chars and args.listen > 0:
                print(f"\n[BLE] Subscribing to {len(notify_chars)} notify/indicate characteristic(s) for {args.listen}s...")

                def make_handler(s_uuid: str, c_uuid: str):
                    def _on_notify(_sender: Any, data: bytearray) -> None:
                        nonlocal notify_count
                        notify_count += 1
                        raw = bytes(data)
                        decoded = decode_ble_summary_payload(c_uuid, raw)
                        print(
                            f"  [NOTIFY #{notify_count}] {c_uuid} ({len(raw)}B): "
                            f"hex={raw.hex()} ascii={safe_ascii_preview(raw)!r}"
                        )
                        if decoded and "metrics" in decoded:
                            print(f"    -> Decoded telemetry: {decoded['metrics']}")
                            ingest_decoded_ble_summary(db_path, device_serial, decoded["metrics"], firmware)
                        log_ble_event(
                            db_path,
                            jsonl_path,
                            event_type="notification",
                            device_name=target_name,
                            device_address=target_address,
                            service_uuid=s_uuid,
                            char_uuid=c_uuid,
                            payload_hex=raw.hex(),
                            decoded=decoded,
                        )

                    return _on_notify

                subscribed: list[str] = []
                for s_uuid, c_uuid in notify_chars:
                    try:
                        await client.start_notify(c_uuid, make_handler(s_uuid, c_uuid))
                        subscribed.append(c_uuid)
                    except Exception as exc:  # noqa: BLE001
                        print(f"  [WARN] Could not subscribe to {c_uuid}: {exc}")

                await asyncio.sleep(args.listen)
                for c_uuid in subscribed:
                    try:
                        await client.stop_notify(c_uuid)
                    except Exception:  # noqa: BLE001
                        pass

    except Exception as exc:  # noqa: BLE001
        print(f"[BLE] Connection/GATT error: {exc}", file=sys.stderr)
        return 1

    print(f"\n[BLE] Done. Captured {notify_count} notification frame(s).")
    print(f"[BLE] Raw JSONL log: {jsonl_path}")
    print(f"[BLE] SQLite logs:   {db_path} (table: ble_probe_logs)")
    return 0


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Discover and probe a SEFAM Néa Auto CPAP over Bluetooth Low Energy (macOS CoreBluetooth)."
    )
    p.add_argument("--scan-only", action="store_true", help="Only scan advertisements without connecting.")
    p.add_argument("--show-all", action="store_true", help="Print all discovered BLE devices, not just SEFAM matches.")
    p.add_argument("--log-all", action="store_true", help="Log all discovered BLE advertisements to SQLite/JSONL.")
    p.add_argument("--duration", type=float, default=10.0, help="BLE scan duration in seconds (default: 10).")
    p.add_argument("--listen", type=float, default=20.0, help="Seconds to listen for GATT notifications (default: 20).")
    p.add_argument("--address", type=str, default=None, help="Connect directly to a CoreBluetooth UUID / MAC address.")
    p.add_argument("--name-filter", type=str, default=None, help="Additional substring filter for device name.")
    p.add_argument("--replay", type=Path, default=None, help="Replay an offline BLE JSONL capture into nea.sqlite.")
    p.add_argument("--db", type=Path, default=DEFAULT_DB_PATH, help=f"SQLite path (default: {DEFAULT_DB_PATH}).")
    p.add_argument("--raw-dir", type=Path, default=DEFAULT_RAW_DIR, help=f"Raw capture folder (default: {DEFAULT_RAW_DIR}).")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    if args.replay:
        count = replay_ble_log(args.replay, Path(args.db))
        print(f"[BLE] Replayed {args.replay} -> ingested {count} decoded summary record(s).")
        return 0
    return asyncio.run(run_ble_probe(args))


if __name__ == "__main__":
    raise SystemExit(main())
