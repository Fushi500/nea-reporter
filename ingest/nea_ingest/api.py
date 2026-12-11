"""Fast local FastAPI server reading nea.sqlite and serving the web reporting dashboard."""

from __future__ import annotations

import os
import sqlite3
import tempfile
import threading
import zlib
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
from fastapi import APIRouter, Body, Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

try:
    import orjson as _orjson

    class _FastJSONResponse(Response):
        media_type = "application/json"

        def render(self, content: Any) -> bytes:
            return _orjson.dumps(content, option=_orjson.OPT_SERIALIZE_NUMPY)
except ImportError:  # pragma: no cover
    _orjson = None  # type: ignore[assignment]
    _FastJSONResponse = JSONResponse  # type: ignore[assignment,misc]

from .ezshare_sync import DEFAULT_EZSHARE_URL, sync_ezshare
from .fixture_generator import generate_synthetic_nea_card
from .schema import (
    DEFAULT_DB_PATH,
    DEFAULT_RAW_DIR,
    get_connection,
    get_read_connection,
    init_db,
    reporting_session,
)
from .sefam_ble import NEA_SERVICE_UUID, BleSyncError, sync_nea_ble
from .sefam_parser import INT16_INVALID, import_sefam_directory
from .uploads import MAX_FILES, import_upload

WEB_DIST_DIR = Path(__file__).resolve().parents[2] / "web" / "dist"


def _row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def _weighted_stat(rows: list[dict], col: str) -> float | None:
    """Usage-weighted mean over nights with a measurement, including measured zeroes."""
    vals = [(r[col], r["usage_hours"]) for r in rows if r[col] is not None and r["usage_hours"] > 0]
    if not vals:
        return None
    return round(sum(v * w for v, w in vals) / sum(w for _, w in vals), 2)


def _validate_dates(start: str | None, end: str | None) -> None:
    for key, raw in (("start", start), ("end", end)):
        if raw is not None:
            try:
                if datetime.strptime(raw, "%Y-%m-%d").date().isoformat() != raw:
                    raise ValueError
            except ValueError as exc:
                raise HTTPException(422, f"{key} must be a valid YYYY-MM-DD date.") from exc
    if start and end and start > end:
        raise HTTPException(422, "Start date must be on or before end date.")


def _event_summary(daily: list[sqlite3.Row]) -> dict[str, Any]:
    """Use exact counts for detailed nights and reported totals for summary nights."""
    detail = [r for r in daily if r["has_ahi"] and r["has_waveforms"]]
    summaries = [r for r in daily if r["has_ahi"] and not r["has_waveforms"]]
    detail_hours = sum(r["usage_hours"] for r in detail)
    ahi_hours = detail_hours + sum(r["usage_hours"] for r in summaries)
    counts = {
        event: sum(r[event + "_count"] for r in detail)
        for event in ("oa", "ca", "oh", "ch", "hypopnea", "rera", "snore", "fl")
    }
    # Summary exports often omit subtype counts or supply independently rounded rates.
    # Do not let them dilute or inflate the measured event breakdown.
    events = counts["oa"] + counts["ca"] + counts["hypopnea"]
    weighted = events + sum(r["ahi"] * r["usage_hours"] for r in summaries)

    def rate(n: int) -> float:
        return round(n / detail_hours, 2) if detail_hours else 0.0

    return {
        "total_ahi": round(weighted / ahi_hours, 2) if ahi_hours else 0.0,
        "detailed_usage_hours": round(detail_hours, 2),
        "ahi_no_ch": rate(events - counts["ch"]),
        "oahi": rate(counts["oa"] + counts["oh"]),
        "cahi": rate(counts["ca"] + counts["ch"]),
        "oa_index": rate(counts["oa"]),
        "ca_index": rate(counts["ca"]),
        "oh_index": rate(counts["oh"]),
        "ch_index": rate(counts["ch"]),
        "h_index": rate(counts["hypopnea"]),
        "rera_index": rate(counts["rera"]),
        "snore_index": rate(counts["snore"]),
        "fl_index": rate(counts["fl"]),
        "counts": counts,
    }


@lru_cache(maxsize=512)
def _decompress_i16_blob(blob: bytes) -> np.ndarray:
    """Cached zlib decompression of immutable int16 waveform chunk blobs."""
    return np.frombuffer(zlib.decompress(blob), dtype="<i2")


@lru_cache(maxsize=512)
def _load_channel_meta_cached(
    db_key: str, db_ino: int, session_id: int, channel: str
) -> tuple[float, float] | None:
    """Cache immutable raw channel sample_rate_hz and gain per (db_inode, session_id, channel)."""
    conn = get_read_connection(db_key)
    meta = conn.execute(
        """
        SELECT sample_rate_hz, gain FROM waveform_chunks
        WHERE session_id = ? AND channel = ? AND resolution = 'raw'
        LIMIT 1
        """,
        (session_id, channel),
    ).fetchone()
    if meta is None:
        return None
    return float(meta["sample_rate_hz"]), float(meta["gain"])


@lru_cache(maxsize=256)
def _load_overview_cached(
    db_key: str, db_ino: int, session_id: int, channel: str
) -> tuple[int, float, np.ndarray] | None:
    """Cache decompressed 1 Hz overview_1s int16 triplets across pan/zoom frames."""
    conn = get_read_connection(db_key)
    ov = conn.execute(
        """
        SELECT start_ms, gain, data_blob
        FROM waveform_chunks
        WHERE session_id = ? AND channel = ? AND resolution = 'overview_1s'
        LIMIT 1
        """,
        (session_id, channel),
    ).fetchone()
    if ov is None:
        return None
    triplets = np.frombuffer(zlib.decompress(ov["data_blob"]), dtype="<i2").reshape(-1, 3)
    return int(ov["start_ms"]), float(ov["gain"]), triplets


def _decode_waveform_range(
    conn: sqlite3.Connection,
    db_key: str,
    db_ino: int,
    session_id: int,
    channel: str,
    req_start_ms: int,
    req_end_ms: int,
    max_points: int,
) -> dict[str, Any]:
    """Read either exact raw samples or vectorized min/max/avg envelope from SQLite waveform_chunks."""
    span_sec = max(1.0, (req_end_ms - req_start_ms) / 1000.0)

    meta = _load_channel_meta_cached(db_key, db_ino, session_id, channel)
    if meta is None:
        return {"channel": channel, "mode": "empty", "values": []}

    raw_rate, _ = meta
    est_raw_samples = span_sec * raw_rate

    # Use exact raw samples when zoomed in enough (<= max_points * 1.5 samples)
    if est_raw_samples <= max_points * 1.5:
        chunks = conn.execute(
            """
            SELECT start_ms, end_ms, sample_rate_hz, sample_count, gain, data_blob
            FROM waveform_chunks
            WHERE session_id = ? AND channel = ? AND resolution = 'raw'
              AND end_ms > ? AND start_ms < ?
            ORDER BY chunk_index ASC
            """,
            (session_id, channel, req_start_ms, req_end_ms),
        ).fetchall()
        if not chunks:
            return {"channel": channel, "mode": "empty", "values": []}

        step_ms = 1000.0 / raw_rate
        first_start = int(chunks[0]["start_ms"])
        slices: list[np.ndarray] = []
        actual_start_ms: int | None = None
        gain = float(chunks[0]["gain"])

        for ch in chunks:
            raw_i16 = _decompress_i16_blob(ch["data_blob"])
            c_start = int(ch["start_ms"])
            lo = max(0, int((req_start_ms - c_start) // step_ms))
            hi = min(raw_i16.size, int((req_end_ms - c_start) // step_ms) + 1)
            if hi <= lo:
                continue
            if actual_start_ms is None:
                actual_start_ms = int(round(c_start + lo * step_ms))
            slices.append(raw_i16[lo:hi])

        if not slices:
            return {"channel": channel, "mode": "empty", "values": []}

        merged = slices[0] if len(slices) == 1 else np.concatenate(slices)
        invalid_idx = np.flatnonzero(merged == INT16_INVALID)
        scaled = np.round(merged.astype(np.float64) * gain, 2)
        if invalid_idx.size:
            vals: Any = scaled.tolist()
            for idx in invalid_idx.tolist():
                vals[idx] = None
        else:
            vals = scaled if _orjson is not None else scaled.tolist()
        return {
            "channel": channel,
            "mode": "raw",
            "sample_rate_hz": raw_rate,
            "step_ms": step_ms,
            "start_ms": actual_start_ms if actual_start_ms is not None else first_start,
            "count": int(merged.size),
            "values": vals,
        }

    # Vectorized C-speed bucket reduction over cached 1 Hz overview_1s int16 triplets
    cached_ov = _load_overview_cached(db_key, db_ino, session_id, channel)
    if cached_ov is None:
        return {"channel": channel, "mode": "empty", "values": []}

    ov_start, gain, triplets = cached_ov
    lo_s = max(0, (req_start_ms - ov_start) // 1000)
    hi_s = min(triplets.shape[0], ((req_end_ms - ov_start) // 1000) + 1)
    if hi_s <= lo_s:
        return {"channel": channel, "mode": "empty", "values": []}

    sub = triplets[lo_s:hi_s]
    n_secs = sub.shape[0]
    bucket_secs = max(1, int(np.ceil(n_secs / max(100, max_points))))
    n_buckets = int(np.ceil(n_secs / bucket_secs))

    if bucket_secs == 1:
        valid = sub[:, 0] != INT16_INVALID
        mins_a = np.round(sub[:, 0].astype(np.float64) * gain, 2)
        maxs_a = np.round(sub[:, 1].astype(np.float64) * gain, 2)
        avgs_a = np.round(sub[:, 2].astype(np.float64) * gain, 2)
        if np.all(valid):
            mins_out: Any = mins_a if _orjson is not None else mins_a.tolist()
            maxs_out: Any = maxs_a if _orjson is not None else maxs_a.tolist()
            avgs_out: Any = avgs_a if _orjson is not None else avgs_a.tolist()
        else:
            mins_out = mins_a.tolist()
            maxs_out = maxs_a.tolist()
            avgs_out = avgs_a.tolist()
            for b in np.flatnonzero(~valid).tolist():
                mins_out[b] = None
                maxs_out[b] = None
                avgs_out[b] = None
    else:
        pad = n_buckets * bucket_secs - n_secs
        if pad > 0:
            padded = np.empty((n_buckets * bucket_secs, 3), dtype="<i2")
            padded[:n_secs] = sub
            padded[n_secs:] = INT16_INVALID
            grouped = padded.reshape(n_buckets, bucket_secs, 3)
        else:
            grouped = sub.reshape(n_buckets, bucket_secs, 3)

        valid = grouped[:, :, 0] != INT16_INVALID
        counts = valid.sum(axis=1, dtype=np.int32)
        has_any = counts > 0

        if np.all(counts == bucket_secs):
            mins_a = np.round(grouped[:, :, 0].min(axis=1).astype(np.float64) * gain, 2)
            maxs_a = np.round(grouped[:, :, 1].max(axis=1).astype(np.float64) * gain, 2)
            avgs_a = np.round(grouped[:, :, 2].mean(axis=1) * gain, 2)
            mins_out = mins_a if _orjson is not None else mins_a.tolist()
            maxs_out = maxs_a if _orjson is not None else maxs_a.tolist()
            avgs_out = avgs_a if _orjson is not None else avgs_a.tolist()
        else:
            mins_i = np.where(valid, grouped[:, :, 0], np.int16(32767)).min(axis=1)
            maxs_i = np.where(valid, grouped[:, :, 1], np.int16(-32767)).max(axis=1)
            sums_i = np.where(valid, grouped[:, :, 2], np.int16(0)).sum(axis=1, dtype=np.int64)
            safe_cnt = np.where(has_any, counts, 1)
            mins_a = np.round(mins_i.astype(np.float64) * gain, 2)
            maxs_a = np.round(maxs_i.astype(np.float64) * gain, 2)
            avgs_a = np.round((sums_i / safe_cnt) * gain, 2)
            if np.all(has_any):
                mins_out = mins_a if _orjson is not None else mins_a.tolist()
                maxs_out = maxs_a if _orjson is not None else maxs_a.tolist()
                avgs_out = avgs_a if _orjson is not None else avgs_a.tolist()
            else:
                mins_out = mins_a.tolist()
                maxs_out = maxs_a.tolist()
                avgs_out = avgs_a.tolist()
                for b in np.flatnonzero(~has_any).tolist():
                    mins_out[b] = None
                    maxs_out[b] = None
                    avgs_out[b] = None

    return {
        "channel": channel,
        "mode": "envelope",
        "step_ms": bucket_secs * 1000.0,
        "start_ms": ov_start + lo_s * 1000,
        "count": n_buckets,
        "min": mins_out,
        "max": maxs_out,
        "avg": avgs_out,
    }


def _read_events(
    conn: sqlite3.Connection, session_id: int, session: sqlite3.Row,
    start: int | None = None, end: int | None = None,
) -> list[dict[str, Any]]:
    """Also normalize legacy BLE imports that assigned guessed 15-second durations."""
    ble = session["source_type"] == "ble"
    params = [session_id]
    window = ""
    if not ble and start is not None and end is not None:
        window = "AND end_ms >= ? AND start_ms <= ?"
        params.extend([start, end])
    events = []
    for row in conn.execute(
        f"""SELECT id, event_code, event_type, start_ms, end_ms, duration_sec, counts_for_ahi
            FROM respiratory_events WHERE session_id = ? {window} ORDER BY end_ms, id""",
        params,
    ):
        event = dict(row)
        if ble:
            base = session["start_time_ms"]
            minute = base + (row["start_ms"] - base) // 60_000 * 60_000
            if (start is not None and minute + 60_000 <= start) or (end is not None and minute >= end):
                continue
            event.update(start_ms=minute, end_ms=minute + 60_000, duration_sec=0.0, precision="minute")
        events.append(event)
    return events


def _report_routes(resolved_db: Path) -> APIRouter:
    """The same read-only report API serves personal data and a separate demo database."""
    app = APIRouter(default_response_class=_FastJSONResponse)
    db_key = str(resolved_db)

    def _db_ino() -> int:
        try:
            return resolved_db.stat().st_ino
        except FileNotFoundError:
            return -1

    @app.get("/report")
    def get_report(
        days: int | None = Query(default=None, ge=1, le=3650),
        start: str | None = Query(default=None),
        end: str | None = Query(default=None),
    ) -> Response:
        _validate_dates(start, end)
        conn = get_read_connection(resolved_db)
        bounds = conn.execute(
            "SELECT MIN(sleep_date) AS min_d, MAX(sleep_date) AS max_d FROM daily_summaries"
        ).fetchone()
        periods = conn.execute(
            """
            SELECT start_date, end_date, usage_hours, ahi, pressure_median, pressure_p95,
                   leak_unintentional_median, leak_unintentional_p95
            FROM period_summaries ORDER BY end_date DESC, start_date DESC, rowid DESC
            """
        ).fetchall()
        # Presets are relative to the most recent imported night. A one-sided filter
        # outside the data bounds is still a valid (empty) interval.
        end_date = end or bounds["max_d"]
        if start and not end and end_date:
            end_date = max(start, end_date)
        start_date = start or bounds["min_d"]
        if days and end_date and not start:
            try:
                first = datetime.fromisoformat(end_date) - timedelta(days=days - 1)
            except OverflowError as exc:
                raise HTTPException(422, "Date range starts before year 1.") from exc
            start_date = first.date().isoformat()
        elif not start and end and start_date:
            start_date = min(start_date, end)
        cal_days = (
            (datetime.fromisoformat(end_date) - datetime.fromisoformat(start_date)).days + 1
            if end_date and start_date else 0
        )
        daily_rows = conn.execute(
            """
            SELECT d.*, MIN(l.has_ahi) AS has_ahi, MIN(l.has_large_leak) AS has_large_leak
            FROM daily_summaries d JOIN daily_session_links l USING (sleep_date)
            WHERE d.sleep_date BETWEEN ? AND ?
            GROUP BY d.sleep_date ORDER BY d.sleep_date
            """,
            (start_date, end_date),
        ).fetchall()
        nights_used = len(daily_rows)
        common = {
            "empty": not daily_rows,
            "range": {
                "start_date": start_date, "end_date": end_date,
                "calendar_days": cal_days, "nights_with_data": nights_used,
                "data_min_date": bounds["min_d"], "data_max_date": bounds["max_d"],
                "ahi_nights": sum(bool(r["has_ahi"]) for r in daily_rows),
                "detailed_nights": sum(bool(r["has_ahi"] and r["has_waveforms"]) for r in daily_rows),
            },
            "period_summaries": [dict(p) for p in periods],
            "daily": [
                {
                    **dict(r), "usage_hours": round(r["usage_hours"], 4),
                    "has_ahi": bool(r["has_ahi"]), "has_large_leak": bool(r["has_large_leak"]),
                }
                for r in daily_rows
            ],
        }
        if not daily_rows:
            return _FastJSONResponse({**common, "device": None})

        usage_list = [r["usage_hours"] for r in daily_rows]
        total_usage_h = sum(usage_list)
        nights_ge_4h = sum(r["is_compliant"] for r in daily_rows)
        p_mins = [r["pressure_min"] for r in daily_rows if r["pressure_min"] is not None]
        p_maxs = [r["pressure_max"] for r in daily_rows if r["pressure_max"] is not None]

        # A split night can have a reading in only one of its sessions. Weight that
        # measurement by the hours it covers, not by the duration of the entire night.
        measurements = [reporting_session(row) for row in conn.execute(
            """
            SELECT s.*, s.usage_seconds / 3600.0 AS usage_hours
            FROM daily_session_links l JOIN sessions s ON s.id = l.session_id
            WHERE l.sleep_date BETWEEN ? AND ?
            """,
            (start_date, end_date),
        )]
        for m in measurements:
            if not m["has_large_leak"]:
                m["large_leak_pct"] = None
        latest_sess = _row_to_dict(
            conn.execute(
                """
                SELECT s.device_id, s.therapy_mode, s.prescribed_pressure, s.min_pressure, s.max_pressure,
                       s.ramp_minutes, s.ramp_pressure, s.ramp_mode,
                       s.comfort_level, s.humidifier_level, s.mask_leak_setting, s.patient_circuit_mm,
                       s.resp_rate_median, s.tidal_volume_median, s.minute_vent_median,
                       s.epap_p95, s.ipap_p95
                FROM daily_session_links l JOIN sessions s ON s.id = l.session_id
                WHERE l.sleep_date BETWEEN ? AND ?
                ORDER BY s.source_type = 'access_lite', l.sleep_date DESC, s.start_time_ms DESC, s.id DESC
                LIMIT 1
                """,
                (start_date, end_date),
            ).fetchone()
        )
        dev = None
        if latest_sess:
            dev = _row_to_dict(conn.execute(
                "SELECT * FROM devices WHERE id = ?", (latest_sess.pop("device_id"),)
            ).fetchone())
            if not any(v is not None for v in latest_sess.values()):
                latest_sess = None

        warnings = []
        if any(m["needs_ble_refresh"] for m in measurements):
            warnings.append(
                "Older Bluetooth leak statistics are hidden. Import the original Bluetooth JSON "
                "or use Re-read older sessions in Sync options to recalculate them."
            )
        if any(m["needs_log_check"] for m in measurements):
            warnings.append(
                "Some older SD recordings have unverified event logs. Reimport the card to check "
                "the missing AHI readings."
            )
        devices = conn.execute(
            """SELECT COUNT(DISTINCT device_id) FROM nightly_sessions
               WHERE sleep_date BETWEEN ? AND ? AND source_type != 'access_lite'""",
            (start_date, end_date),
        ).fetchone()[0]
        if devices > 1:
            dev = None
            warnings.append(
                "Multiple devices in this period. Each night uses one device, preferring SD data "
                "and then the latest import. Keep separate databases for different people."
            )
        if conn.execute(
            "SELECT 1 FROM import_runs WHERE source_path LIKE '%/fixtures/synthetic_nea_card/%' LIMIT 1"
        ).fetchone():
            warnings.append("Sample recordings were imported into this database. Verify the dates before using this report.")
        return _FastJSONResponse(
            {
                **common,
                "warnings": warnings,
                "device": dev,
                "compliance": {
                    "total_usage_hours": round(total_usage_h, 2),
                    "avg_usage_hours": round(total_usage_h / nights_used, 2),
                    "avg_usage_all_days": round(total_usage_h / cal_days, 2),
                    "median_usage_hours": round(float(np.median(usage_list)), 2),
                    "nights_ge_4h": nights_ge_4h,
                    "compliance_pct_used_nights": round(nights_ge_4h / nights_used * 100.0, 1),
                    "compliance_pct_period": round(nights_ge_4h / cal_days * 100.0, 1),
                },
                "ahi_breakdown": _event_summary(daily_rows),
                "pressure": {
                    "min": round(min(p_mins), 2) if p_mins else None,
                    "median": _weighted_stat(measurements, "pressure_median"),
                    "p95": _weighted_stat(measurements, "pressure_p95"),
                    "max": round(max(p_maxs), 2) if p_maxs else None,
                    "epap_median": _weighted_stat(measurements, "epap_median"),
                    "ipap_median": _weighted_stat(measurements, "ipap_median"),
                    "epap_p95": _weighted_stat(measurements, "epap_p95"),
                    "ipap_p95": _weighted_stat(measurements, "ipap_p95"),
                },
                "leak": {
                    "total_median": _weighted_stat(measurements, "leak_total_median"),
                    "total_p95": _weighted_stat(measurements, "leak_total_p95"),
                    "unintentional_median": _weighted_stat(measurements, "leak_unintentional_median"),
                    "unintentional_p95": _weighted_stat(measurements, "leak_unintentional_p95"),
                    "large_leak_pct": _weighted_stat(measurements, "large_leak_pct"),
                },
                "latest_settings": latest_sess,
            }
        )

    @app.get("/sessions")
    def list_sessions(
        start: str | None = None,
        end: str | None = None,
        limit: int = Query(default=120, ge=1, le=1000),
        offset: int = Query(default=0, ge=0, le=2**63 - 1),
        primary_only: bool = False,
    ) -> dict[str, Any]:
        _validate_dates(start, end)
        conn = get_read_connection(resolved_db)
        clauses: list[str] = []
        params: list[Any] = []
        if start:
            clauses.append("s.sleep_date >= ?")
            params.append(start)
        if end:
            clauses.append("s.sleep_date <= ?")
            params.append(end)
        if primary_only:
            clauses.append("s.id IN (SELECT session_id FROM daily_session_links)")
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        total = conn.execute(f"SELECT COUNT(*) FROM nightly_sessions s {where}", params).fetchone()[0]
        rows = conn.execute(
            f"""
            SELECT s.*, d.serial AS device_serial, d.model AS device_model
            FROM nightly_sessions s JOIN devices d ON d.id = s.device_id
            {where}
            ORDER BY s.sleep_date DESC, s.start_time_ms DESC, s.id DESC
            LIMIT ? OFFSET ?
            """,
            (*params, limit, offset),
        ).fetchall()
        return {
            "total": total,
            "sessions": [reporting_session(r) for r in rows],
        }

    @app.get("/sessions/{session_id}")
    def get_session(session_id: int) -> dict[str, Any]:
        conn = get_read_connection(resolved_db)
        row = conn.execute(
            """
            SELECT s.*, d.serial AS device_serial, d.model AS device_model, d.firmware AS device_firmware
            FROM sessions s
            JOIN devices d ON d.id = s.device_id
            WHERE s.id = ?
            """,
            (session_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Session not found")

        slices = [
            dict(r)
            for r in conn.execute(
                "SELECT start_ms, end_ms, status FROM session_slices WHERE session_id = ? ORDER BY start_ms ASC",
                (session_id,),
            ).fetchall()
        ]
        events = _read_events(conn, session_id, row)
        chans = [
            r["channel"]
            for r in conn.execute(
                "SELECT DISTINCT channel FROM waveform_chunks WHERE session_id = ?",
                (session_id,),
            ).fetchall()
        ]
        return {
            "session": reporting_session(row),
            "slices": slices,
            "events": events,
            "available_channels": chans,
        }

    @app.get("/sessions/{session_id}/waveforms")
    def get_waveforms(
        session_id: int,
        channels: str = Query(default="flow,mask_pressure,therapy_pressure,leak_total,leak_unintentional"),
        start_ms: int | None = Query(default=None),
        end_ms: int | None = Query(default=None),
        max_points: int = Query(default=2000, ge=200, le=12000),
    ) -> Response:
        conn = get_read_connection(resolved_db)
        sess = conn.execute(
            "SELECT start_time_ms, end_time_ms, source_type FROM sessions WHERE id = ?", (session_id,)
        ).fetchone()
        if sess is None:
            raise HTTPException(status_code=404, detail="Session not found")

        s_ms = start_ms if start_ms is not None else int(sess["start_time_ms"])
        e_ms = end_ms if end_ms is not None else int(sess["end_time_ms"])
        if e_ms <= s_ms:
            raise HTTPException(status_code=400, detail="end_ms must be > start_ms")

        ino = _db_ino()
        chan_list = [c.strip() for c in channels.split(",") if c.strip()]
        tracks = {
            ch: _decode_waveform_range(conn, db_key, ino, session_id, ch, s_ms, e_ms, max_points)
            for ch in chan_list
        }
        events = _read_events(conn, session_id, sess, s_ms, e_ms)
        return _FastJSONResponse(
            {
                "session_id": session_id,
                "start_ms": s_ms,
                "end_ms": e_ms,
                "session_start_ms": int(sess["start_time_ms"]),
                "session_end_ms": int(sess["end_time_ms"]),
                "tracks": tracks,
                "events": events,
            }
        )

    return app


def _demo_routes() -> APIRouter:
    scratch = tempfile.TemporaryDirectory(prefix="nea_demo_")
    db = Path(scratch.name) / "sample.sqlite"
    lock = threading.Lock()
    ready = False

    def prepare() -> None:
        # Keep the temporary directory alive for as long as this instance is serving.
        nonlocal ready
        with lock:
            if not ready:
                with tempfile.TemporaryDirectory(dir=scratch.name) as folder:
                    generate_synthetic_nea_card(folder, nights=30, serial_digits="00000000")
                    import_sefam_directory(folder, db_path=db, archive_raw=False)
                ready = True

    router = APIRouter(dependencies=[Depends(prepare)])
    router.include_router(_report_routes(db))
    return router


def create_app(
    db_path: Path | str | None = None,
    raw_dir: Path | str | None = None,
) -> FastAPI:
    resolved_db = Path(db_path or os.environ.get("NEA_DB_PATH") or DEFAULT_DB_PATH).resolve()
    resolved_raw = Path(raw_dir or os.environ.get("NEA_RAW_DIR") or DEFAULT_RAW_DIR)
    init_db(resolved_db)
    app = FastAPI(
        title="SEFAM Néa Auto Local Reporter API",
        version="0.3.0",
        docs_url=None,
        redoc_url=None,
        default_response_class=_FastJSONResponse,
    )
    dev_origins = ("http://127.0.0.1:5173", "http://localhost:5173", "http://[::1]:5173")
    app.add_middleware(
        CORSMiddleware, allow_origins=dev_origins, allow_methods=["GET", "POST", "PUT"]
    )

    @app.middleware("http")
    async def local_browser(request: Request, call_next):
        # CORS alone doesn't stop a cross-site form POST from starting an import.
        origin = request.headers.get("origin")
        local = request.url.hostname in ("localhost", "127.0.0.1", "::1")
        if not local:
            return JSONResponse({"detail": "Open Néa Reporter on localhost."}, 403)
        if origin and origin not in dev_origins and origin != f"{request.url.scheme}://{request.url.netloc}":
            return JSONResponse({"detail": "Only the local dashboard may access this API."}, 403)
        if not origin and request.headers.get("sec-fetch-site") == "cross-site" and request.url.path.startswith("/api/"):
            return JSONResponse({"detail": "Cross-site access is disabled."}, 403)
        response = await call_next(request)
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    app.include_router(_report_routes(resolved_db), prefix="/api")
    app.include_router(_demo_routes(), prefix="/api/demo", include_in_schema=False)

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        conn = get_read_connection(resolved_db)
        dev = _row_to_dict(conn.execute(
            "SELECT d.* FROM devices d JOIN nightly_sessions s ON d.id = s.device_id "
            "ORDER BY s.start_time_ms DESC LIMIT 1"
        ).fetchone())
        counts = conn.execute(
            """
            SELECT
                COUNT(*) AS session_count,
                SUM(CASE WHEN has_waveforms = 1 THEN 1 ELSE 0 END) AS waveform_session_count,
                MIN(sleep_date) AS first_date,
                MAX(sleep_date) AS last_date
            FROM nightly_sessions
            """
        ).fetchone()
        last_run = _row_to_dict(
            conn.execute("SELECT * FROM import_runs ORDER BY id DESC LIMIT 1").fetchone()
        )
        return {
            "status": "ok",
            "app": "nea-reporter",
            "db_path": str(resolved_db),
            "device": dev
            or {
                "brand": "Sefam",
                "model": "Néa Auto",
                "model_code": "1265R",
                "ref_code": "M-117012",
                "humidifier_ref": "M-217030-01",
                "serial": "Not yet imported",
            },
            "session_count": int(counts["session_count"] or 0),
            "waveform_session_count": int(counts["waveform_session_count"] or 0),
            "first_date": counts["first_date"],
            "last_date": counts["last_date"],
            "last_import": last_run,
        }

    @app.get("/api/notes")
    def list_notes(start: date, end: date) -> dict[str, str]:
        conn = get_read_connection(resolved_db)
        return dict(conn.execute(
            "SELECT sleep_date, note FROM night_notes WHERE sleep_date BETWEEN ? AND ? AND note != ''",
            (start.isoformat(), end.isoformat()),
        ).fetchall())

    @app.put("/api/notes/{sleep_date}")
    def write_note(sleep_date: date, note: str = Body(embed=True, max_length=2000)) -> dict[str, str]:
        conn = get_connection(resolved_db)
        key = sleep_date.isoformat()
        try:
            if not conn.execute("SELECT 1 FROM daily_summaries WHERE sleep_date=?", (key,)).fetchone():
                raise HTTPException(404, "Night not found")
            conn.execute(
                """INSERT INTO night_notes (sleep_date, note) VALUES (?, ?)
                   ON CONFLICT(sleep_date) DO UPDATE SET note=excluded.note, updated_at=CURRENT_TIMESTAMP""",
                (key, note.strip()),
            )
            conn.commit()
        finally:
            conn.close()
        return {"note": note.strip()}

    import_lock = threading.Lock()

    def single_import():
        if not import_lock.acquire(blocking=False):
            raise HTTPException(409, "An import is already running. Wait for it to finish.")
        try:
            yield
        finally:
            import_lock.release()

    @app.post("/api/import/upload", dependencies=[Depends(single_import)])
    async def upload_import(request: Request) -> dict[str, Any]:
        """Accept SD folders, raw files, ZIPs, archived BLE dumps and Access Lite reports."""
        async with request.form(max_files=MAX_FILES, max_fields=MAX_FILES) as form:
            return await run_in_threadpool(import_upload, form, resolved_db, resolved_raw)

    @app.post("/api/import/ezshare", dependencies=[Depends(single_import)])
    def trigger_ezshare_sync(url: str = Query(default=DEFAULT_EZSHARE_URL)) -> dict[str, Any]:
        res = sync_ezshare(base_url=url, db_path=resolved_db, raw_dir=resolved_raw)
        if not res.reachable:
            raise HTTPException(status_code=503, detail=res.error or "ez Share not reachable")
        if res.error:
            raise HTTPException(status_code=500, detail=res.error)
        return {
            "kind": "ezshare",
            "files_downloaded": res.files_downloaded,
            "files_skipped": res.files_skipped,
            "sleep_dates": res.import_summary.sleep_dates if res.import_summary else [],
            "warnings": res.import_summary.warnings[:10] if res.import_summary else [],
            "sessions_added": res.import_summary.sessions_added if res.import_summary else 0,
            "sessions_updated": res.import_summary.sessions_updated if res.import_summary else 0,
            "sessions_skipped": res.import_summary.sessions_skipped if res.import_summary else 0,
        }

    @app.get("/api/ble/status")
    def ble_status() -> dict[str, Any]:
        conn = get_read_connection(resolved_db)
        last_ble = _row_to_dict(
            conn.execute(
                "SELECT * FROM import_runs WHERE source_type = 'ble' ORDER BY id DESC LIMIT 1"
            ).fetchone()
        )
        ble_cnt = conn.execute(
            "SELECT COUNT(*) AS cnt FROM sessions WHERE source_type = 'ble'"
        ).fetchone()
        return {
            "available": True,
            "service_uuid": NEA_SERVICE_UUID,
            "ble_session_count": int(ble_cnt["cnt"] or 0),
            "last_ble_sync": last_ble,
        }

    @app.post("/api/import/ble", dependencies=[Depends(single_import)])
    async def trigger_ble_sync(
        address: str | None = Query(default=None),
        max_sessions: int = Query(default=100, ge=1, le=500),
        scan_timeout: float = Query(default=10.0, ge=2.0, le=30.0),
        probe_qspi: bool = Query(default=False),
        full_resync: bool = Query(default=False),
    ) -> dict[str, Any]:
        """Connect directly to SEFAM Nea Auto over BLE and pull new QSPI 1-minute sessions."""
        try:
            res = await sync_nea_ble(
                address=address,
                db_path=resolved_db,
                raw_dir=resolved_raw,
                max_sessions=max_sessions,
                scan_timeout=scan_timeout,
                probe_qspi=probe_qspi,
                full_resync=full_resync,
            )
        except BleSyncError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=500, detail=f"BLE sync failed: {exc}") from exc

        return {
            "kind": "ble_sync",
            "device_serial": res.device.serial,
            "model": res.device.model,
            "firmware": res.device.firmware,
            "sessions_read": res.sessions_read,
            "sessions_added": res.sessions_added,
            "sessions_updated": res.sessions_updated,
            "sessions_skipped": res.sessions_skipped,
            "incremental_stopped": res.incremental_stopped,
            "sleep_dates": res.sleep_dates,
            "archive_path": res.archive_path,
            "warnings": res.warnings[:10],
        }

    @app.get("/api/ble-logs")
    def get_ble_logs(limit: int = Query(default=50, ge=1, le=500)) -> dict[str, Any]:
        conn = get_read_connection(resolved_db)
        rows = conn.execute(
            "SELECT * FROM ble_probe_logs ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return {"logs": [dict(r) for r in rows]}

    # Serve built Vite web dashboard if present
    if WEB_DIST_DIR.is_dir():
        assets_dir = WEB_DIST_DIR / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}")
        def spa_fallback(full_path: str) -> FileResponse:
            if full_path.startswith("api/") or full_path in {"docs", "redoc"}:
                raise HTTPException(status_code=404, detail="API route not found")
            return FileResponse(WEB_DIST_DIR / "index.html")

    return app
