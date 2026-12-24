#!/usr/bin/env python3
"""Runs the Python version and the Blood version on the same generated input and compares every
stored value and every answer. Python, because it has to call the Python version itself.

    ../ingest/.venv/bin/python parity.py [opcodes] [ble] [sync] [card] [api] [csv]
"""

import json
import os
import re
import sqlite3
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "ingest"))

import numpy as np  # noqa: E402

from nea_ingest import fixture_generator, schema, sefam_ble  # noqa: E402

NEA = HERE / "build" / "nea"
VOLATILE = {"created_at", "updated_at", "imported_at", "last_imported_at", "first_seen_at", "applied_at", "captured_at", "archived_path", "archive_path", "source_path"}
TABLES = {
    "devices": "serial", "sessions": "session_key", "session_slices": "session_id, start_ms", "daily_summaries": "sleep_date",
    "respiratory_events": "session_id, end_ms, event_code, start_ms, id", "waveform_chunks": "session_id, channel, resolution, chunk_index",
    "daily_session_links": "session_id", "period_summaries": "checksum", "import_runs": "id", "ble_probe_logs": "id", "imported_files": "relative_path, sha256",
}
problems = []


def same(a, b, where):
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            if k in VOLATILE:
                continue
            if k not in a or k not in b:
                problems.append(f"{where}.{k}: only in {'Python' if k in a else 'Blood'}")
            else:
                same(a[k], b[k], f"{where}.{k}")
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            problems.append(f"{where}: {len(a)} items in Python, {len(b)} in Blood")
        for i, (x, y) in enumerate(zip(a, b)):
            same(x, y, f"{where}[{i}]")
    elif isinstance(a, bool) or isinstance(b, bool) or a is None or b is None or isinstance(a, str) or isinstance(b, str):
        if a != b:
            problems.append(f"{where}: {a!r} in Python, {b!r} in Blood")
    elif a != b and not (abs(a - b) <= 1e-12 * max(abs(a), abs(b))):
        problems.append(f"{where}: {a!r} in Python, {b!r} in Blood")


def tables(path):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok", path
    assert not conn.execute("PRAGMA foreign_key_check").fetchall(), path
    keys = {r["id"]: r["session_key"] for r in conn.execute("SELECT id, session_key FROM sessions")}
    out = {}
    for name, order in TABLES.items():
        rows = []
        for row in conn.execute(f"SELECT * FROM {name} ORDER BY {order}"):
            d = dict(row)
            if name not in ("sessions", "devices"):
                d.pop("id", None)
            if "session_id" in d:
                d["session_id"] = keys[d["session_id"]]
            if "data_blob" in d:
                d["data_blob"] = zlib.decompress(d["data_blob"]).hex()
            for j in ("raw_metadata_json", "decoded_json"):
                if d.get(j):
                    d[j] = json.loads(d[j])
            rows.append(d)
        rows.sort(key=lambda d: (str(d.get("session_id", "")),)) if "session_id" in (rows[0] if rows else {}) else None
        out[name] = rows
    return out


def blood(*args):
    done = subprocess.run([str(NEA), *map(str, args)], capture_output=True, text=True, timeout=60)
    if done.returncode:
        problems.append(f"nea {args[0]} failed: {done.stderr.strip()}")
    return done.stdout


def compare_databases(py, bl, what, aloud=True):
    a, b = tables(py), tables(bl)
    for name in TABLES:
        same(a[name], b[name], f"{what}: {name}")
    if aloud:
        print(f"{what}: " + ", ".join(f"{len(a[n])} {n}" for n in ("sessions", "daily_summaries", "respiratory_events", "waveform_chunks")))


def ble_archive(path, count, minutes, seed):
    """Recordings with every flag the format has, including minutes nothing useful was measured in."""
    rng = np.random.default_rng(seed)
    clock = np.random.default_rng(seed)
    items = []
    for i, (start, end, raw) in enumerate(fixture_generator.make_synthetic_ble_sessions(count, minutes)):
        b = bytearray(raw)
        if i % 3:
            b[64] = [0x5E, 0x10, 60, 19][i % 4]
        b[20] = [0x35, 0x34, 0x30, 0x2B][i % 4]
        struct.pack_into("<I", b, 10, struct.unpack_from("<I", b, 10)[0] + int(clock.integers(0, 50000)))
        if i in (5, 6, 7):  # The hours a clock change skips or repeats.
            struct.pack_into("<I", b, 10, [1792888200, 1774747800, 1792891800][i - 5] - 10800)
        for m in range(minutes):
            at = 79 + m * 7
            if rng.random() < 0.05:
                b[at + 1] = 255
            if rng.random() < 0.1:
                b[at + 1] = int(rng.integers(100, 250))
            b[at + 3] = int(rng.integers(0, 256)) if rng.random() < 0.1 else 3
            b[at + 4] |= 0x80 if m < 10 else 0
            b[at + 2] |= 0x40 if rng.random() < 0.02 else 0
        if i == 4:
            struct.pack_into("<III", b, 26, 0, 0, 0)
        b[2] = sum(b[3:]) & 0xFF
        items.append({"raw_hex": bytes(b).hex(), "start_ptr": f"0x{start:08x}", "end_ptr": f"0x{end:08x}"})
    path.write_text(json.dumps({"device": {"ble_name": "1265R00000001BLE", "serial": "1265R00000001", "firmware": "VER :A010600", "settings": {"status": 1, "clock_display": "22:00", "ramp_minutes": 99}}, "sessions": items}))


def check_opcodes(tmp):
    """The device is medical: Blood may send exactly the read commands Python may, no others."""
    found = re.findall(r'READ_OPCODES: str = "(.*)"', (HERE / "app/src/protocol.blood").read_text())
    python = "".join(sorted(map(chr, sefam_ble.ALLOWED_READ_OPCODES)))
    if [sorted(x) for x in found] != [sorted(python)]:
        problems.append(f"allowed device commands: {python!r} in Python, {found} in Blood")
    print(f"Allowed device commands: {len(python)}")


def check_ble(tmp):
    first, second = tmp / "a.json", tmp / "b.json"
    ble_archive(first, 12, 400, 1)
    ble_archive(second, 12, 380, 1)
    for f in (first, second, first):
        sefam_ble.import_ble_dump(f, db_path=tmp / "py.sqlite", raw_dir=tmp / "pyraw")
        blood("import", f, "--db", tmp / "bl.sqlite", "--raw-dir", tmp / "blraw")
    compare_databases(tmp / "py.sqlite", tmp / "bl.sqlite", "Bluetooth import")
    a, b = (sorted((tmp / d / "ble").glob("*.json")) for d in ("pyraw", "blraw"))
    same([json.loads(x.read_text()) for x in a], [json.loads(x.read_text()) for x in b], "Bluetooth archive")


def check_sync(tmp):
    import pretend_nea

    def compare(py, bl, what):
        compare_databases(py, bl, what, False)
        same(*([json.loads(x.read_text()) for x in sorted((db.with_suffix("") / "ble").glob("*.json"))] for db in (py, bl)), f"{what}: archive")

    pretend_nea.check(HERE / "build" / "nea-sync-check", tmp, problems, compare)


CHECKS = {"opcodes": check_opcodes, "ble": check_ble, "sync": check_sync}

if __name__ == "__main__":
    base = HERE.parent / "data" / "bench"
    base.mkdir(parents=True, exist_ok=True)
    for name in sys.argv[1:] or CHECKS:
        with tempfile.TemporaryDirectory(dir=base) as folder:
            CHECKS[name](Path(folder))
    for p in problems[:40]:
        print("DIFFERENT", p)
    print(f"{len(problems)} differences")
    sys.exit(bool(problems))
