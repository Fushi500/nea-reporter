"""SQLite schema and connection helpers for nea.sqlite."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections import defaultdict
from pathlib import Path

SCHEMA_VERSION = 2
BLE_STATS_VERSION = 2

DEFAULT_DB_PATH = Path(__file__).resolve().parents[2] / "data" / "nea.sqlite"
DEFAULT_RAW_DIR = Path(__file__).resolve().parents[2] / "data" / "raw"

DDL_STATEMENTS = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;
PRAGMA synchronous = NORMAL;

CREATE TABLE IF NOT EXISTS schema_version (
    version     INTEGER PRIMARY KEY,
    applied_at  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS devices (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    serial          TEXT UNIQUE NOT NULL,
    brand           TEXT NOT NULL DEFAULT 'Sefam',
    model           TEXT NOT NULL DEFAULT 'Néa Auto',
    model_code      TEXT NOT NULL DEFAULT '1265R',
    ref_code        TEXT NOT NULL DEFAULT 'M-117012',
    humidifier_ref  TEXT NOT NULL DEFAULT 'M-217030-01',
    firmware        TEXT,
    ble_address     TEXT,
    first_seen_at   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS import_runs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    source_type     TEXT NOT NULL,          -- 'sd_card', 'ezshare', 'access_lite', 'ble', 'upload'
    source_path     TEXT,
    sessions_added  INTEGER NOT NULL DEFAULT 0,
    sessions_updated INTEGER NOT NULL DEFAULT 0,
    sessions_skipped INTEGER NOT NULL DEFAULT 0,
    status          TEXT NOT NULL DEFAULT 'ok',
    notes           TEXT,
    created_at      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS imported_files (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    device_serial   TEXT,
    relative_path   TEXT NOT NULL,
    sha256          TEXT NOT NULL,
    file_size       INTEGER NOT NULL,
    archived_path   TEXT,
    imported_at     TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(device_serial, relative_path, sha256)
);

CREATE TABLE IF NOT EXISTS sessions (
    id                          INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id                   INTEGER NOT NULL,
    session_key                 TEXT NOT NULL,          -- UTC epoch str or local_start_ms or report key
    source_type                 TEXT NOT NULL,          -- 'sd_card', 'ezshare', 'access_lite', 'ble'
    dir_name                    TEXT,                   -- e.g. DATA_000
    sleep_date                  TEXT NOT NULL,          -- YYYY-MM-DD (noon-to-noon sleep day)
    start_time_ms               INTEGER NOT NULL,
    end_time_ms                 INTEGER NOT NULL,
    utc_epoch                   INTEGER,
    span_seconds                REAL NOT NULL DEFAULT 0,
    usage_seconds               REAL NOT NULL DEFAULT 0,
    has_waveforms               INTEGER NOT NULL DEFAULT 0,
    content_checksum            TEXT,

    -- Event counts
    oa_count                    INTEGER NOT NULL DEFAULT 0,
    ca_count                    INTEGER NOT NULL DEFAULT 0,
    oh_count                    INTEGER NOT NULL DEFAULT 0,
    ch_count                    INTEGER NOT NULL DEFAULT 0,
    hypopnea_count              INTEGER NOT NULL DEFAULT 0,
    rera_count                  INTEGER NOT NULL DEFAULT 0,
    snore_count                 INTEGER NOT NULL DEFAULT 0,
    fl_count                    INTEGER NOT NULL DEFAULT 0,

    -- Indices (events / hour of usage_seconds)
    ahi                         REAL NOT NULL DEFAULT 0,
    ahi_no_ch                   REAL NOT NULL DEFAULT 0,
    oahi                        REAL NOT NULL DEFAULT 0,
    cahi                        REAL NOT NULL DEFAULT 0,
    oa_index                    REAL NOT NULL DEFAULT 0,
    ca_index                    REAL NOT NULL DEFAULT 0,
    h_index                     REAL NOT NULL DEFAULT 0,
    rera_index                  REAL NOT NULL DEFAULT 0,
    snore_index                 REAL NOT NULL DEFAULT 0,
    fl_index                    REAL NOT NULL DEFAULT 0,

    -- Pressure statistics (cmH2O)
    pressure_min                REAL,
    pressure_median             REAL,
    pressure_avg                REAL,
    pressure_p95                REAL,
    pressure_max                REAL,
    epap_median                 REAL,
    epap_p95                    REAL,
    ipap_median                 REAL,
    ipap_p95                    REAL,

    -- Leak statistics (L/min)
    leak_total_median           REAL,
    leak_total_p95              REAL,
    leak_total_max              REAL,
    leak_unintentional_median   REAL,
    leak_unintentional_p95      REAL,
    leak_unintentional_max      REAL,
    large_leak_seconds          REAL NOT NULL DEFAULT 0,
    large_leak_pct              REAL NOT NULL DEFAULT 0,

    -- Derived breath metrics
    resp_rate_median            REAL,
    tidal_volume_median         REAL,
    minute_vent_median          REAL,

    -- Therapy settings in force for this session
    therapy_mode                TEXT,                   -- 'APAP' or 'CPAP'
    prescribed_pressure         REAL,
    min_pressure                REAL,
    max_pressure                REAL,
    ramp_minutes                INTEGER,
    ramp_pressure               REAL,
    ramp_mode                   TEXT,                   -- 'I.Ramp' or 'T.Ramp'
    comfort_level               INTEGER,                -- CC+ 0..3
    humidifier_level            INTEGER,                -- Nea H2O 0..10
    mask_leak_setting           INTEGER,                -- theoretical leak at 12 cmH2O (L/min)
    patient_circuit_mm          INTEGER,                -- 15 or 22

    raw_metadata_json           TEXT,
    created_at                  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at                  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

    FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE CASCADE,
    UNIQUE(device_id, session_key)
);

CREATE INDEX IF NOT EXISTS idx_sessions_sleep_date ON sessions(sleep_date);
CREATE INDEX IF NOT EXISTS idx_sessions_start_time ON sessions(start_time_ms);

CREATE TABLE IF NOT EXISTS session_slices (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  INTEGER NOT NULL,
    start_ms    INTEGER NOT NULL,
    end_ms      INTEGER NOT NULL,
    status      INTEGER NOT NULL,   -- 1 = MaskOn / BlowerOn, 0 = MaskOff / BlowerOff
    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_session_slices_session ON session_slices(session_id);

CREATE TABLE IF NOT EXISTS respiratory_events (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id      INTEGER NOT NULL,
    event_code      INTEGER NOT NULL,   -- 3=OA, 4=CA, 5=OH, 6=CH, 7=Snore, 8=FL, 99=RERA
    event_type      TEXT NOT NULL,      -- 'OA', 'CA', 'OH', 'CH', 'SNORE', 'FL', 'RERA'
    start_ms        INTEGER NOT NULL,
    end_ms          INTEGER NOT NULL,
    duration_sec    REAL NOT NULL DEFAULT 0,
    counts_for_ahi  INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_resp_events_session_time ON respiratory_events(session_id, end_ms);

CREATE TABLE IF NOT EXISTS waveform_chunks (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id      INTEGER NOT NULL,
    channel         TEXT NOT NULL,      -- 'flow', 'mask_pressure', 'therapy_pressure', 'leak_total', 'leak_unintentional'
    resolution      TEXT NOT NULL,      -- 'raw' (full sample rate int16) or 'overview_1s' (1 Hz min/max/avg int16 triplets)
    chunk_index     INTEGER NOT NULL,
    start_ms        INTEGER NOT NULL,
    end_ms          INTEGER NOT NULL,
    sample_rate_hz  REAL NOT NULL,
    sample_count    INTEGER NOT NULL,
    gain            REAL NOT NULL,      -- physical = int16_val * gain (sentinel -32768 = invalid/NaN)
    encoding        TEXT NOT NULL DEFAULT 'zlib_i16le',
    data_blob       BLOB NOT NULL,
    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE,
    UNIQUE(session_id, channel, resolution, chunk_index)
);

CREATE INDEX IF NOT EXISTS idx_waveform_lookup
    ON waveform_chunks(session_id, channel, resolution, start_ms, end_ms);

CREATE TABLE IF NOT EXISTS daily_summaries (
    sleep_date                  TEXT PRIMARY KEY,
    session_count               INTEGER NOT NULL DEFAULT 0,
    has_waveforms               INTEGER NOT NULL DEFAULT 0,
    primary_source              TEXT NOT NULL DEFAULT 'sd_card',
    usage_hours                 REAL NOT NULL DEFAULT 0,
    span_hours                  REAL NOT NULL DEFAULT 0,
    is_compliant                INTEGER NOT NULL DEFAULT 0,  -- usage_hours >= 4.0

    oa_count                    INTEGER NOT NULL DEFAULT 0,
    ca_count                    INTEGER NOT NULL DEFAULT 0,
    oh_count                    INTEGER NOT NULL DEFAULT 0,
    ch_count                    INTEGER NOT NULL DEFAULT 0,
    hypopnea_count              INTEGER NOT NULL DEFAULT 0,
    rera_count                  INTEGER NOT NULL DEFAULT 0,
    snore_count                 INTEGER NOT NULL DEFAULT 0,
    fl_count                    INTEGER NOT NULL DEFAULT 0,

    ahi                         REAL NOT NULL DEFAULT 0,
    ahi_no_ch                   REAL NOT NULL DEFAULT 0,
    oahi                        REAL NOT NULL DEFAULT 0,
    cahi                        REAL NOT NULL DEFAULT 0,
    oa_index                    REAL NOT NULL DEFAULT 0,
    ca_index                    REAL NOT NULL DEFAULT 0,
    h_index                     REAL NOT NULL DEFAULT 0,
    rera_index                  REAL NOT NULL DEFAULT 0,

    pressure_min                REAL,
    pressure_median             REAL,
    pressure_p95                REAL,
    pressure_max                REAL,
    epap_median                 REAL,
    ipap_median                 REAL,

    leak_total_median           REAL,
    leak_total_p95              REAL,
    leak_unintentional_median   REAL,
    leak_unintentional_p95      REAL,
    large_leak_pct              REAL NOT NULL DEFAULT 0,

    therapy_mode                TEXT,
    min_pressure_setting        REAL,
    max_pressure_setting        REAL,
    humidifier_level            INTEGER,
    comfort_level               INTEGER,

    updated_at                  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- A report can give averages for a period without any individual night records.
CREATE TABLE IF NOT EXISTS period_summaries (
    checksum                    TEXT PRIMARY KEY NOT NULL,
    start_date                  TEXT,
    end_date                    TEXT,
    usage_hours                 REAL,
    ahi                         REAL,
    pressure_median             REAL,
    pressure_p95                REAL,
    leak_unintentional_median   REAL,
    leak_unintentional_p95      REAL,
    legacy_session_id           INTEGER UNIQUE
);

CREATE VIEW IF NOT EXISTS nightly_sessions AS
SELECT s.* FROM sessions s
WHERE s.source_type != 'access_lite' OR NOT EXISTS (
    -- V1 could import one PDF once against a placeholder device and again
    -- against the physical device. Both rows describe the same report.
    SELECT 1 FROM period_summaries p
    WHERE p.legacy_session_id = s.id OR p.checksum = s.content_checksum
);

-- Keep the source selection made during rollup available to every read path.
CREATE TABLE IF NOT EXISTS daily_session_links (
    session_id      INTEGER PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
    sleep_date      TEXT NOT NULL REFERENCES daily_summaries(sleep_date) ON DELETE CASCADE,
    has_large_leak  INTEGER NOT NULL,
    has_ahi         INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_links_sleep_date ON daily_session_links(sleep_date);

CREATE TABLE IF NOT EXISTS night_notes (
    sleep_date  TEXT PRIMARY KEY,
    note        TEXT NOT NULL,
    updated_at  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS ble_probe_logs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    captured_at     TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    device_name     TEXT,
    device_address  TEXT,
    rssi            INTEGER,
    event_type      TEXT NOT NULL,      -- 'advertisement', 'gatt_dump', 'notification', 'decoded_summary'
    service_uuid    TEXT,
    char_uuid       TEXT,
    payload_hex     TEXT,
    decoded_json    TEXT
);
"""


_READ_POOL = threading.local()
_INIT_LOCK = threading.Lock()
_INITIALIZED_DBS: dict[str, int] = {}


def get_connection(db_path: Path | str = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Open SQLite connection with row factory, WAL mode, mmap, and large page cache."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    conn.execute("PRAGMA temp_store = MEMORY;")
    conn.execute("PRAGMA cache_size = -65536;")
    conn.execute("PRAGMA mmap_size = 268435456;")
    return conn


def get_read_connection(db_path: Path | str = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Return a thread-local persistent read-only SQLite connection (sub-ms API queries).

    Automatically reopens if the underlying database file inode changes (e.g., DB recreated in tests).
    WAL mode ensures newly committed writes are immediately visible to pooled readers.
    """
    path = Path(db_path).resolve()
    key = str(path)
    try:
        inode = path.stat().st_ino
    except FileNotFoundError:
        inode = -1

    cache: dict[str, tuple[int, sqlite3.Connection]] = getattr(_READ_POOL, "conns", None)
    if cache is None:
        cache = {}
        _READ_POOL.conns = cache

    entry = cache.get(key)
    if entry is not None:
        cached_inode, conn = entry
        if cached_inode == inode and inode != -1:
            return conn
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass

    conn = get_connection(path)
    conn.execute("PRAGMA query_only = ON;")
    cache[key] = (inode, conn)
    return conn


def init_db(db_path: Path | str = DEFAULT_DB_PATH) -> Path:
    """Initialize SQLite schema idempotently (cached per file inode) and apply column migrations."""
    path = Path(db_path).resolve()
    key = str(path)
    try:
        ino = path.stat().st_ino
        if _INITIALIZED_DBS.get(key) == ino:
            return path
    except FileNotFoundError:
        ino = -1

    with _INIT_LOCK:
        try:
            cur_ino = path.stat().st_ino
            if _INITIALIZED_DBS.get(key) == cur_ino:
                return path
        except FileNotFoundError:
            pass

        conn = get_connection(path)
        try:
            conn.executescript(DDL_STATEMENTS)
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(devices)").fetchall()}
            if "ble_address" not in cols:
                conn.execute("ALTER TABLE devices ADD COLUMN ble_address TEXT")
            inserted = conn.execute(
                "INSERT OR IGNORE INTO schema_version (version) VALUES (?)",
                (SCHEMA_VERSION,),
            )
            if inserted.rowcount:
                # V1 wrote period averages as a fictitious night. Preserve those source
                # records and mark them separately. Only the derived rollups are rebuilt.
                conn.execute(
                    """
                    INSERT OR IGNORE INTO period_summaries (
                        checksum, end_date, usage_hours, ahi, pressure_median, pressure_p95,
                        leak_unintentional_median, leak_unintentional_p95, legacy_session_id
                    )
                    SELECT COALESCE(content_checksum, 'legacy:' || id), sleep_date,
                           usage_seconds / 3600.0, ahi, pressure_median, pressure_p95,
                           leak_unintentional_median, leak_unintentional_p95, id
                    FROM sessions WHERE source_type = 'access_lite'
                      AND instr(raw_metadata_json, '"notes": "Period summary imported from Sefam Access Lite report"') > 0
                    """
                )
                rebuild_daily_summaries(conn)
            conn.commit()
        finally:
            conn.close()

        _INITIALIZED_DBS[key] = path.stat().st_ino
    return path


def session_metadata(session: sqlite3.Row) -> dict:
    try:
        meta = json.loads(session["raw_metadata_json"] or "{}")
    except ValueError:
        meta = {}
    return meta if isinstance(meta, dict) else {}


def reporting_session(row: sqlite3.Row) -> dict:
    """Mask unreliable legacy measurements consistently in rollups, the API and CSVs."""
    session = dict(row)
    meta = session_metadata(row)
    # V1 included disconnected minutes in BLE leak stats. Keep the original data
    # intact, but omit these statistics until the archive or device is read again.
    legacy_ble = (session["source_type"] == "ble" and bool(session["has_waveforms"])
                  and meta.get("stats_version") != BLE_STATS_VERSION)
    if legacy_ble:
        for kind in ("total", "unintentional"):
            for stat in ("median", "p95", "max"):
                session[f"leak_{kind}_{stat}"] = None
        session["large_leak_pct"] = session["large_leak_seconds"] = 0.0

    # Without a log-presence marker, a v1 zero could mean an absent event log.
    unverified_log = (session["source_type"] in ("sd_card", "ezshare")
                      and "has_ahi" not in meta and not session["ahi"]
                      and not (session["oa_count"] or session["ca_count"] or session["hypopnea_count"]))
    has_ahi = session["usage_seconds"] > 0 and bool(meta.get("has_ahi", True))
    if session["source_type"] == "ble" and not session["has_waveforms"] and meta:
        has_ahi = has_ahi and meta.get("ahi") is not None
    return {
        **session,
        "needs_ble_refresh": legacy_ble,
        "needs_log_check": unverified_log,
        "has_ahi": has_ahi and not unverified_log,
        "has_large_leak": not legacy_ble and 0 <= session["large_leak_pct"] <= 100 and bool(
            session["large_leak_pct"] > 0
            or meta.get("has_large_leak")
            or (session["has_waveforms"] and session["leak_unintentional_p95"] is not None)
        ),
    }


def rebuild_daily_summaries(conn: sqlite3.Connection, sleep_dates: list[str] | None = None) -> None:
    """Recompute daily_summaries rows from sessions table in a single batched pass.

    Precedence per sleep_date:
      1. High-resolution SD card / ez Share sessions with signals
      2. BLE 1-minute QSPI sessions with signals
      3. One summary-only import (the most recent version of the night)
    """
    if sleep_dates is None:
        all_rows = conn.execute(
            "SELECT * FROM nightly_sessions ORDER BY sleep_date, start_time_ms, id"
        ).fetchall()
        conn.execute("DELETE FROM daily_summaries")
    else:
        dates = sorted(set(sleep_dates))
        if not dates:
            return
        placeholders = ",".join("?" for _ in dates)
        conn.execute(f"DELETE FROM daily_summaries WHERE sleep_date IN ({placeholders})", dates)
        all_rows = conn.execute(
            f"SELECT * FROM nightly_sessions WHERE sleep_date IN ({placeholders}) ORDER BY sleep_date, start_time_ms, id",
            dates,
        ).fetchall()

    by_date: dict[str, list[dict]] = defaultdict(list)
    for row in all_rows:
        by_date[row["sleep_date"]].append(reporting_session(row))

    batch_params: list[tuple] = []
    links: list[tuple] = []
    for d, sessions in by_date.items():
        sd_sessions = [
            s for s in sessions if s["source_type"] in ("sd_card", "ezshare") and s["has_waveforms"]
        ]
        ble_wf_sessions = [
            s for s in sessions if s["source_type"] == "ble" and int(s["has_waveforms"] or 0) == 1
        ]
        if sd_sessions:
            active = sd_sessions
        elif ble_wf_sessions:
            active = ble_wf_sessions
        else:
            active = [max(sessions, key=lambda s: (s["updated_at"], s["id"]))]

        # A second card may contain a copy of the same night under another serial.
        # Keep every session from one device, never add two devices' usage together.
        if len({s["device_id"] for s in active}) > 1:
            newest = max(active, key=lambda s: (s["updated_at"], s["id"]))
            active = [s for s in active if s["device_id"] == newest["device_id"]]

        usage_sec = sum(float(s["usage_seconds"] or 0.0) for s in active)
        span_sec = sum(float(s["span_seconds"] or 0.0) for s in active)
        usage_hours = usage_sec / 3600.0
        span_hours = span_sec / 3600.0

        oa = sum(int(s["oa_count"] or 0) for s in active)
        ca = sum(int(s["ca_count"] or 0) for s in active)
        oh = sum(int(s["oh_count"] or 0) for s in active)
        ch = sum(int(s["ch_count"] or 0) for s in active)
        hyp = sum(int(s["hypopnea_count"] or 0) for s in active)
        rera = sum(int(s["rera_count"] or 0) for s in active)
        snore = sum(int(s["snore_count"] or 0) for s in active)
        fl = sum(int(s["fl_count"] or 0) for s in active)

        total_ahi_events = oa + ca + max(hyp, oh + ch)
        no_ch_events = oa + ca + (oh if (oh + ch) > 0 else hyp)
        is_summary_only_day = not any(int(s["has_waveforms"] or 0) for s in active)

        if usage_hours > 0 and not is_summary_only_day:
            ahi = total_ahi_events / usage_hours
            ahi_no_ch = no_ch_events / usage_hours
            oahi = (oa + oh) / usage_hours
            cahi = (ca + ch) / usage_hours
            oa_idx = oa / usage_hours
            ca_idx = ca / usage_hours
            h_idx = max(hyp, oh + ch) / usage_hours
            rera_idx = rera / usage_hours
        else:
            # Imported rates are authoritative. Rounded or partial subtype counts
            # cannot reconstruct the total AHI of a summary-only night.
            ahi = float(active[-1]["ahi"])
            ahi_no_ch = float(active[-1]["ahi_no_ch"])
            oahi = float(active[-1]["oahi"] or 0.0)
            cahi = float(active[-1]["cahi"] or 0.0)
            oa_idx = float(active[-1]["oa_index"] or 0.0)
            ca_idx = float(active[-1]["ca_index"] or 0.0)
            h_idx = float(active[-1]["h_index"] or 0.0)
            rera_idx = float(active[-1]["rera_index"] or 0.0)

        def _weighted_avg(col: str, _active: list[dict] = active) -> float | None:
            num = 0.0
            den = 0.0
            for s in _active:
                v = s[col]
                if v is not None and s["usage_seconds"] > 0:
                    w = float(s["usage_seconds"])
                    num += float(v) * w
                    den += w
            return (num / den) if den > 0.0 else None

        def _min_col(col: str, _active: list[dict] = active) -> float | None:
            vals = [float(s[col]) for s in _active if s[col] is not None]
            return min(vals) if vals else None

        def _max_col(col: str, _active: list[dict] = active) -> float | None:
            vals = [float(s[col]) for s in _active if s[col] is not None]
            return max(vals) if vals else None

        measured = []
        for s in active:
            links.append((s["id"], d, s["has_large_leak"], s["has_ahi"]))
            if s["has_large_leak"]:
                measured.append(s)
        measured_sec = sum(s["usage_seconds"] for s in measured)
        large_leak_pct = (
            sum(s["large_leak_pct"] * s["usage_seconds"] for s in measured) / measured_sec
            if measured_sec else 0.0
        )
        longest = max(active, key=lambda s: float(s["usage_seconds"] or 0.0))

        batch_params.append(
            (
                d,
                len(active),
                1 if any(s["has_waveforms"] for s in active) else 0,
                active[-1]["source_type"],
                # Preserve the exact duration for later rate calculations.
                usage_hours,
                round(span_hours, 4),
                1 if usage_hours >= 4.0 else 0,
                oa,
                ca,
                oh,
                ch,
                max(hyp, oh + ch),
                rera,
                snore,
                fl,
                round(ahi, 3),
                round(ahi_no_ch, 3),
                round(oahi, 3),
                round(cahi, 3),
                round(oa_idx, 3),
                round(ca_idx, 3),
                round(h_idx, 3),
                round(rera_idx, 3),
                _min_col("pressure_min"),
                _weighted_avg("pressure_median"),
                _weighted_avg("pressure_p95"),
                _max_col("pressure_max"),
                _weighted_avg("epap_median"),
                _weighted_avg("ipap_median"),
                _weighted_avg("leak_total_median"),
                _weighted_avg("leak_total_p95"),
                _weighted_avg("leak_unintentional_median"),
                _weighted_avg("leak_unintentional_p95"),
                round(large_leak_pct, 2),
                longest["therapy_mode"],
                longest["min_pressure"],
                longest["max_pressure"],
                longest["humidifier_level"],
                longest["comfort_level"],
            )
        )

    if batch_params:
        conn.executemany(
            """
            INSERT OR REPLACE INTO daily_summaries (
                sleep_date, session_count, has_waveforms, primary_source,
                usage_hours, span_hours, is_compliant,
                oa_count, ca_count, oh_count, ch_count, hypopnea_count,
                rera_count, snore_count, fl_count,
                ahi, ahi_no_ch, oahi, cahi, oa_index, ca_index, h_index, rera_index,
                pressure_min, pressure_median, pressure_p95, pressure_max,
                epap_median, ipap_median,
                leak_total_median, leak_total_p95,
                leak_unintentional_median, leak_unintentional_p95, large_leak_pct,
                therapy_mode, min_pressure_setting, max_pressure_setting,
                humidifier_level, comfort_level, updated_at
            ) VALUES (
                ?, ?, ?, ?,
                ?, ?, ?,
                ?, ?, ?, ?, ?,
                ?, ?, ?,
                ?, ?, ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?,
                ?, ?,
                ?, ?, ?,
                ?, ?, ?,
                ?, ?, CURRENT_TIMESTAMP
            )
            """,
            batch_params,
        )
        conn.executemany(
            "INSERT INTO daily_session_links (session_id, sleep_date, has_large_leak, has_ahi) VALUES (?, ?, ?, ?)",
            links,
        )
