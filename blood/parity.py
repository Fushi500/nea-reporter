#!/usr/bin/env python3
"""Runs the Python version and the Blood version on the same generated input and compares every
stored value and every answer. Python, because it has to call the Python version itself.

    ../ingest/.venv/bin/python parity.py [opcodes] [ble] [sync] [card] [api] [reports] [upload] [ezshare] [csv]
"""

import http.server
import io
import json
import os
import re
import sqlite3
import struct
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import zipfile
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "ingest"))

import httpx  # noqa: E402
import numpy as np  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
import parity_reports  # noqa: E402

from nea_ingest.api import create_app  # noqa: E402
from nea_ingest import access_lite_importer, fixture_generator, schema, sefam_ble, sefam_parser  # noqa: E402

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


def import_card(tmp, card, what):
    """One card through both versions, into the databases the previous call left."""
    said = []
    try:
        got = sefam_parser.import_sefam_directory(card, db_path=tmp / "py.sqlite", raw_dir=tmp / "pyraw")
        said = [f"{got.sessions_added} added, {got.sessions_updated} updated, {got.sessions_skipped} skipped", *("  " + w for w in got.warnings)]
    except (ValueError, FileNotFoundError) as e:
        said = [str(e)]
    done = subprocess.run([str(NEA), "import", str(card), "--db", str(tmp / "bl.sqlite"), "--raw-dir", str(tmp / "blraw")], capture_output=True, text=True, timeout=60)
    same(said, (done.stdout + done.stderr).splitlines(), f"{what}: messages")
    compare_databases(tmp / "py.sqlite", tmp / "bl.sqlite", what)
    a, b = ({str(f.relative_to(tmp / d)): f.read_bytes() for f in (tmp / d).rglob("*") if f.is_file()} for d in ("pyraw", "blraw"))
    if a != b:
        problems.append(f"{what}: copies differ: {[k for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k)][:5]}")


def rewrite(path, change):
    b = bytearray(path.read_bytes())
    path.write_bytes(bytes(change(b) or b))


def check_card(tmp):
    card = tmp / "card"
    fixture_generator.generate_synthetic_nea_card(card, nights=8, duration_scale=0.12)
    device = card / "1265R" / "00482917"
    f = lambda n, ext: device / f"DATA_{n:03d}" / f"DATA_{n:03d}.{ext}"  # noqa: E731
    whole = tmp / "whole"
    shutil.copytree(card, whole)
    # First a card with everything that can be wrong on it, then the good one over it.
    f(0, "LOG").unlink()  # No settings, no events: the vent is estimated.
    rewrite(f(1, "PRE"), lambda b: b.__setitem__(71 + 53 * 200 + 3, b[71 + 53 * 200 + 3] ^ 1))  # Bad checksum.
    rewrite(f(2, "LOG"), lambda b: b[:-10])
    rewrite(f(3, "FLW"), lambda b: b[:-7])
    f(4, "INI").write_text("not a manifest")
    f(5, "DET").unlink()
    rewrite(f(6, "LK"), lambda b: b[: 71 + 13 * 90])
    import_card(tmp, card, "Damaged card")
    import_card(tmp, card, "Same card again")
    import_card(tmp, whole, "Whole card after it")
    import_card(tmp, card, "Damaged copy of a good card")
    # Hours a clock change skips or repeats, another pressure mode, and a missing signal.
    third = tmp / "third"
    fixture_generator.generate_synthetic_nea_card(third, nights=3, duration_scale=0.1, seed=9, serial_digits="00482918", base_end_date=fixture_generator.datetime(2026, 10, 26, 7))
    import_card(tmp, third, "Second device")
    (tmp / "empty").mkdir()
    import_card(tmp, tmp / "empty", "Empty folder")


class Server:
    """The Blood version answering on a port of its own."""

    def __init__(self, db, raw):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.run = subprocess.Popen([str(NEA), "serve", "--db", str(db), "--raw-dir", str(raw), "--port", str(self.port)], stdout=subprocess.PIPE, text=True)
        self.run.stdout.readline()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.run.terminate()
        if self.run.wait(10):
            problems.append(f"the server ended with {self.run.returncode}")

    def ask(self, method, path, body=None, headers=None):
        r = httpx.request(method, self.base + path, content=body, headers=headers, timeout=20)
        return r.status_code, r.json() if r.headers.get("content-type", "").startswith("application/json") else r.text


def check_api(tmp):
    db = tmp / "py.sqlite"
    fixture_generator.generate_synthetic_nea_card(tmp / "card", nights=12, duration_scale=0.08)
    fixture_generator.generate_synthetic_nea_card(tmp / "long", nights=2, seed=5, base_end_date=fixture_generator.datetime(2026, 12, 11, 7))
    for card in ("card", "long"):
        sefam_parser.import_sefam_directory(tmp / card, db_path=db, archive_raw=False)
    ble_archive(tmp / "ble.json", 40, 300, 3)
    sefam_ble.import_ble_dump(tmp / "ble.json", db_path=db, raw_dir=tmp / "raw")
    conn = schema.get_connection(db)  # What older versions left behind.
    conn.execute("UPDATE sessions SET raw_metadata_json = '{}' WHERE source_type = 'ble' AND id % 5 = 0")
    conn.execute("UPDATE sessions SET raw_metadata_json = json_remove(raw_metadata_json, '$.has_ahi'), ahi = 0, oa_count = 0, ca_count = 0, hypopnea_count = 0 WHERE dir_name = 'DATA_004'")
    ids = [r[0] for r in conn.execute("SELECT id FROM sessions ORDER BY id")]
    long, ble = (conn.execute(f"SELECT id, start_time_ms, end_time_ms FROM sessions WHERE {w} ORDER BY span_seconds DESC").fetchone() for w in ("source_type = 'sd_card'", "source_type = 'ble'"))
    schema.rebuild_daily_summaries(conn)
    conn.commit()
    conn.close()
    empty = tmp / "empty.sqlite"
    schema.init_db(empty)

    paths = ["/api/report" + q for q in ("", "?days=7", "?days=30", "?start=2026-12-01", "?end=2026-11-20", "?start=2026-12-02&end=2026-12-09", "?days=10&end=2026-12-05",
             "?start=2030-01-01", "?end=2001-01-01", "?start=2026-12-09&end=2026-12-02", "?start=2026-02-30", "?days=0", "?days=3651", "?days=90&end=0001-01-20")]
    paths += ["/api/sessions" + q for q in ("", "?limit=5&offset=3", "?primary_only=true", "?start=2026-12-01&end=2026-12-05", "?limit=0")]
    paths += [f"/api/sessions/{i}" for i in (*ids[::4], long[0], ble[0], 999999)]
    for i, start, end in (long, ble):
        paths += [f"/api/sessions/{i}/waveforms" + q for q in ("", "?max_points=200", "?max_points=12000", f"?start_ms={start + 600123}&end_ms={start + 660777}",
                  f"?channels=flow,nothing&start_ms={start - 5000}&end_ms={start + 90000}", f"?start_ms={start + 1000}&end_ms={end - 7777}&max_points=700",
                  f"?start_ms={end + 100000}&end_ms={end + 200000}", f"?start_ms={end}&end_ms={start}", "?max_points=5")]
    paths += ["/api/health", "/api/notes?start=2026-01-01&end=2027-01-01"]
    for which, asked in ((db, paths), (empty, ["/api/report", "/api/sessions", "/api/health"])):
        client = TestClient(create_app(which, tmp / "raw"), base_url="http://127.0.0.1")
        with Server(which, tmp / "raw") as ours:
            if which == db:
                for date, note in (("2026-12-05", "  a „note” <b>\n2 "), ("2026-12-06", "x" * 2001), ("2001-01-01", "no night"), ("2026-13-01", "no date")):
                    a = client.put(f"/api/notes/{date}", json={"note": note})
                    code, b = ours.ask("PUT", f"/api/notes/{date}", json.dumps({"note": note}))
                    same(a.status_code, code, f"note {date}: status")
                    if code == 200:
                        same(a.json(), b, f"note {date}")
            for path in asked:
                a = client.get(path)
                code, b = ours.ask("GET", path)
                same(a.status_code, code, f"{path}: status")
                if a.status_code == code and (code == 200 or isinstance(a.json()["detail"], str)):
                    same(a.json(), b, path)
            # Another website, or another name for this machine, gets nothing.
            for headers in ({"host": "nea.example"}, {"origin": "http://evil.example"}, {"sec-fetch-site": "cross-site"}, {"origin": ours.base}):
                a = client.get("/api/health", headers={k: v.replace(ours.base, "http://127.0.0.1") for k, v in headers.items()})
                code, _ = ours.ask("GET", "/api/health", headers=headers)
                same(a.status_code, code, f"{headers}: status")
    print(f"answers: {len(paths)} addresses compared")



def check_reports(tmp):
    parity_reports.check(tmp, NEA, same, compare_databases)


def check_sync(tmp):
    import pretend_nea

    def compare(py, bl, what):
        compare_databases(py, bl, what, False)
        same(*([json.loads(x.read_text()) for x in sorted((db.with_suffix("") / "ble").glob("*.json"))] for db in (py, bl)), f"{what}: archive")

    pretend_nea.check(HERE / "build" / "nea-sync-check", tmp, problems, compare)


def bring(ours, files):
    """The page's way of sending files."""
    code, started = ours.ask("POST", "/api/import/start")
    for name, body in files:
        code, b = ours.ask("POST", "/api/import/file?" + urllib.parse.urlencode({"batch": started["batch"], "path": name}), body)
        if code != 200:
            return code, b
    ours.ask("POST", "/api/import/finish?batch=" + started["batch"])
    return follow(ours)


def follow(ours):
    while True:
        code, b = ours.ask("GET", "/api/import/status")
        if "state" not in b:
            return (422 if "detail" in b else 200), b
        if b["state"] != "running":
            return 500, b
        time.sleep(0.02)


def in_zip(files, **how):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, body in files:
            z.writestr(name, body)
    return out.getvalue()


def check_upload(tmp):
    fixture_generator.generate_synthetic_nea_card(tmp / "card", nights=3, duration_scale=0.1)
    fixture_generator.generate_synthetic_nea_card(tmp / "other", nights=2, duration_scale=0.1, serial_digits="00482918")
    ble_archive(tmp / "ble.json", 4, 300, 3)
    under = lambda d: [(str(f.relative_to(tmp / d)), f.read_bytes()) for f in sorted((tmp / d).rglob("*")) if f.is_file()]  # noqa: E731
    card, other = under("card"), under("other")
    ble = (tmp / "ble.json").read_bytes()
    report = "Date;Usage;AHI\n01/12/2026;07:10;2,5\n02/12/2026;06:00;3,1\n".encode()
    locked = bytearray(in_zip(card[:2]))
    for sign, at in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):  # The encrypted mark, on every entry.
        i = locked.find(sign)
        while i >= 0:
            locked[i + at] |= 1
            i = locked.find(sign, i + 4)
    cases = {
        "card folder": [("CARD/" + n, b) for n, b in card] + [("CARD/.Spotlight/x", b"1"), ("CARD/.DS_Store", b"2")],
        "same card again": card,
        "one night flat": [(n.rsplit("/", 1)[-1], b) for n, b in card if "DATA_001" in n],
        "card in a ZIP": [("other.zip", in_zip(other + [("__MACOSX/x", b"")]))],
        "two cards": card + [("b/" + n, b) for n, b in other],
        "same name twice": [("a.csv", report), ("a.csv", report)],
        "outside": [("../a.csv", report)],
        "report": [("report.csv", report)],
        "report and archive": [("report.csv", report), ("ble.json", ble)],
        "archives, one bad": [("a.json", b"{"), ("ble.json", ble)],
        "a bad archive": [("a.json", b"[]")],
        "nothing known": [("photo.jpg", b"1")],
        "hidden only": [(".DS_Store", b"1")],
        "not a ZIP": [("a.zip", b"PK nothing")],
        "locked ZIP": [("a.zip", bytes(locked))],
        "ZIP in a ZIP": [("a.zip", in_zip([("b.zip", in_zip([("r.csv", report)]))]))],
        "report in a ZIP": [("a.zip", in_zip([("in/r2.csv", report.replace(b"2026", b"2025"))]))],
    }
    client = TestClient(create_app(tmp / "py.sqlite", tmp / "pyraw"), base_url="http://127.0.0.1")
    schema.init_db(tmp / "bl.sqlite")
    with Server(tmp / "bl.sqlite", tmp / "blraw") as ours:
        for what, files in cases.items():
            a = client.post("/api/import/upload", files=[("files", (n.rsplit("/", 1)[-1], b)) for n, b in files], data={"relative_paths": [n for n, _ in files]})
            code, b = bring(ours, files)
            same(a.status_code, code, f"{what}: status")
            mine = a.json()
            mine.pop("files_processed", None)
            if "Could not read a.json" in str(mine):  # Python quotes its JSON reader, Blood its own.
                mine, b = (json.loads(re.sub(r"(Could not read a.json\.)[^\"]*", r"\1", json.dumps(x, ensure_ascii=False))) for x in (mine, b))
            same(mine, b, what)
            compare_databases(tmp / "py.sqlite", tmp / "bl.sqlite", what, False)
        # A page that lost its turn, and an import while another runs.
        _, first = ours.ask("POST", "/api/import/start")
        _, second = ours.ask("POST", "/api/import/start")
        same(ours.ask("POST", f"/api/import/file?batch={first['batch']}&path=a.csv", report)[0], 409, "older batch")
        for n, body in card + [("again/" + n, b) for n, b in card[:0]]:
            ours.ask("POST", "/api/import/file?" + urllib.parse.urlencode({"batch": second["batch"], "path": n}), body)
        ours.ask("POST", "/api/import/finish?batch=" + second["batch"])
        same(ours.ask("POST", "/api/import/start")[0], 409, "a second import")
        follow(ours)
    print(f"uploads: {len(cases)} compared")


class WifiCard(http.server.BaseHTTPRequestHandler):
    """An ez Share card: folders as pages, files as downloads."""

    root = None
    seen = []

    def log_message(self, *_):
        pass

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        q = urllib.parse.parse_qs(url.query)
        self.seen.append((self.command, urllib.parse.unquote(self.path)))
        if url.path == "/dir":
            at = q["dir"][0][2:].replace("\\", "/").strip("/")
            page = '<a href="dir?dir=A:">up</a><a href="dir?dir=A:%5Csecret">x</a><a href="http://elsewhere.example/download?file=DATA_001.INI">y</a>'
            for f in sorted((self.root / at).iterdir()):
                name = f"{at}/{f.name}".strip("/").replace("/", "\\")
                kind = f"dir?dir=A:{urllib.parse.quote(chr(92) + name)}" if f.is_dir() else f"/download?file={urllib.parse.quote(name)}"
                page += f'<a HREF="{kind}">{f.name}</a>'
            body = page.encode()
        else:
            body = (self.root / q["file"][0].replace("\\", "/")).read_bytes()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command == "GET":
            self.wfile.write(body)


def check_ezshare(tmp):
    fixture_generator.generate_synthetic_nea_card(tmp / "card", nights=3, duration_scale=0.1)
    device = tmp / "card/1265R/00482917"
    WifiCard.root = tmp / "card"
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), WifiCard)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    at = f"http://127.0.0.1:{server.server_address[1]}"
    client = TestClient(create_app(tmp / "py.sqlite", tmp / "pyraw"), base_url="http://127.0.0.1")
    schema.init_db(tmp / "bl.sqlite")

    def compare(ours, what, url=at):
        WifiCard.seen.clear()
        a = client.post("/api/import/ezshare", params={"url": url})
        python = sorted(WifiCard.seen)
        WifiCard.seen.clear()
        ours.ask("POST", "/api/import/ezshare?" + urllib.parse.urlencode({"url": url}))
        code, b = follow(ours)
        same([a.status_code == 200, a.json().get("detail")], [code == 200, b.get("detail")], f"{what}: status")
        same(python, sorted(WifiCard.seen), f"{what}: what was asked of the card")
        mine = a.json()
        same(mine, {k: v for k, v in b.items() if k in mine} | {k: mine[k] for k in ("files_downloaded", "files_skipped") if k in mine}, what)
        compare_databases(tmp / "py.sqlite", tmp / "bl.sqlite", what, False)

    with Server(tmp / "bl.sqlite", tmp / "blraw") as ours:
        compare(ours, "first sync")
        compare(ours, "nothing new")
        rewrite(device / "DATA_001/DATA_001.PRE", lambda b: b[:-9])  # Damaged on the card, then whole again.
        compare(ours, "damaged signal")
        fixture_generator.generate_synthetic_nea_card(tmp / "new", nights=3, duration_scale=0.1, seed=11, base_end_date=fixture_generator.datetime(2026, 12, 20, 7))
        shutil.rmtree(device / "DATA_002")
        shutil.copytree(tmp / "new/1265R/00482917/DATA_002", device / "DATA_002")  # The slot, used for another night.
        compare(ours, "slot used again")
        shutil.copytree(device / "DATA_000", tmp / "card/1265R/00482918/DATA_000")
        compare(ours, "two devices")
        compare(ours, "no address", "ftp://card")
        compare(ours, "nobody there", "http://127.0.0.1:9")
    server.shutdown()


def check_csv(tmp):
    db, raw = tmp / "py.sqlite", tmp / "raw"

    def compare(what):
        python = sefam_ble.export_csv_bundle(tmp / "a", db_path=db, raw_dir=raw)
        said = blood("csv", tmp / "b", "--db", db, "--raw-dir", raw)
        same("{sessions_exported} recordings, {minutes_exported} minutes, {events_exported} events".format(**python), said.split(" in ")[0], f"{what}: counts")
        for f in sorted((tmp / "a").iterdir()):
            a, b = f.read_bytes().split(b"\n"), (tmp / "b" / f.name).read_bytes().split(b"\n")
            same([x.decode() for x in a], [x.decode() for x in b], f"{what}: {f.name}")
        # The page's own table, against the answer the Python page makes it from.
        client = TestClient(create_app(db, raw), base_url="http://127.0.0.1")
        with Server(db, raw) as ours:
            for days, asked in (("0", {}), ("7", {"days": 7})):
                daily = client.get("/api/report", params=asked).json()["daily"]
                rows = [line.split(",") for line in ours.ask("GET", f"/nights.csv?days={days}")[1].split("\r\n")[1:-1]]
                wanted = []
                for d in daily:
                    detailed = d["has_ahi"] and d["has_waveforms"]
                    wanted.append([d["sleep_date"], {"sd_card": "SD card", "ble": "Bluetooth", "access_lite": "Access Lite"}[d["primary_source"]], d["session_count"], d["usage_hours"],
                        d["ahi"] if d["has_ahi"] else None, *(d[k] if detailed else None for k in ("ahi_no_ch", "oa_count", "ca_count", "oh_count", "ch_count")),
                        *(d[k] for k in ("pressure_median", "pressure_p95", "leak_unintentional_median", "leak_unintentional_p95")), d["large_leak_pct"] if d["has_large_leak"] else None])
                same([[x if x is None or isinstance(x, str) else float(x) for x in w] for w in wanted],
                     [[*r[:2], *(float(x) if x else None for x in r[2:])] for r in rows], f"{what}: nights of {days} days")
        print(f"{what}: {said.strip().split(' in ')[0]}")

    schema.init_db(db)
    fixture_generator.generate_synthetic_nea_card(tmp / "card", nights=9, duration_scale=0.1)
    (tmp / "card/1265R/00482917/DATA_002/DATA_002.LOG").unlink()
    sefam_parser.import_sefam_directory(tmp / "card", db_path=db, archive_raw=False)
    for seed, minutes in ((3, 300), (4, 320)):  # The second replaces the first; both archives stay.
        ble_archive(tmp / f"{seed}.json", 40, minutes, seed)
        sefam_ble.import_ble_dump(tmp / f"{seed}.json", db_path=db, raw_dir=raw)
    (raw / "ble/ble_sync_zz_bad.json").write_text("{")
    (tmp / "r.csv").write_text("Date,Usage,AHI,Large Leak %\n2026-01-01,3,7,0\n2026-01-02,6.5,,2.5\n")
    access_lite_importer.import_access_lite_report(tmp / "r.csv", db, raw)
    conn = schema.get_connection(db)
    conn.execute("UPDATE sessions SET raw_metadata_json = '{}' WHERE source_type = 'ble' AND id % 5 = 0")
    schema.rebuild_daily_summaries(conn)
    conn.commit()
    conn.close()
    compare("all sources")
    shutil.rmtree(raw / "ble")
    compare("without the archives")


CHECKS = {"csv": check_csv, "upload": check_upload, "ezshare": check_ezshare, "opcodes": check_opcodes, "ble": check_ble, "sync": check_sync, "card": check_card, "api": check_api, "reports": check_reports}

if __name__ == "__main__":
    base = HERE.parent / "data" / "bench"
    base.mkdir(parents=True, exist_ok=True)
    names = sys.argv[1:] or list(CHECKS)
    if len(names) > 1:  # Each check has its own files, so they run side by side.
        runs = [subprocess.Popen([sys.executable, __file__, n]) for n in names]
        sys.exit(max(r.wait() for r in runs))
    with tempfile.TemporaryDirectory(dir=base) as folder:
        CHECKS[names[0]](Path(folder))
    for p in problems[:40]:
        print("DIFFERENT", p)
    print(f"{names[0]}: {len(problems)} differences")
    sys.exit(bool(problems))
