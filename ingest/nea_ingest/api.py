"""Fast local FastAPI server reading nea.sqlite and serving the web reporting dashboard."""

from __future__ import annotations

import os
import shutil
import sqlite3
import tempfile
import zipfile
import zlib
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

try:
    import orjson as _orjson

    class _FastJSONResponse(Response):
        media_type = "application/json"

        def render(self, content: Any) -> bytes:
            return _orjson.dumps(content, option=_orjson.OPT_SERIALIZE_NUMPY)
except ImportError:  # pragma: no cover
    _orjson = None  # type: ignore[assignment]
    _FastJSONResponse = JSONResponse  # type: ignore[assignment,misc]

from .access_lite_importer import import_access_lite_report
from .ezshare_sync import DEFAULT_EZSHARE_URL, sync_ezshare
from .fixture_generator import generate_synthetic_nea_card
from .schema import DEFAULT_DB_PATH, DEFAULT_RAW_DIR, get_read_connection, init_db
from .sefam_ble import NEA_SERVICE_UUID, BleSyncError, import_ble_dump, sync_nea_ble
from .sefam_parser import INT16_INVALID, import_sefam_directory

WEB_DIST_DIR = Path(__file__).resolve().parents[2] / "web" / "dist"


def _row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def _weighted_stat(rows: list[sqlite3.Row], col: str) -> float | None:
    vals = [(float(r[col]), max(float(r["usage_hours"] or 0.0), 0.1)) for r in rows if r[col] is not None]
    if not vals:
        return None
    wsum = sum(w for _, w in vals)
    return round(sum(v * w for v, w in vals) / wsum, 2)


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


def create_app(
    db_path: Path | str | None = None,
    raw_dir: Path | str | None = None,
) -> FastAPI:
    resolved_db = Path(db_path or os.environ.get("NEA_DB_PATH") or DEFAULT_DB_PATH).resolve()
    resolved_raw = Path(raw_dir or os.environ.get("NEA_RAW_DIR") or DEFAULT_RAW_DIR)
    init_db(resolved_db)
    db_key = str(resolved_db)

    def _db_ino() -> int:
        try:
            return resolved_db.stat().st_ino
        except FileNotFoundError:
            return -1

    app = FastAPI(
        title="SEFAM Néa Auto Local Reporter API",
        version="0.2.0",
        default_response_class=_FastJSONResponse,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        conn = get_read_connection(resolved_db)
        dev = _row_to_dict(conn.execute("SELECT * FROM devices ORDER BY id ASC LIMIT 1").fetchone())
        counts = conn.execute(
            """
            SELECT
                COUNT(*) AS session_count,
                SUM(CASE WHEN has_waveforms = 1 THEN 1 ELSE 0 END) AS waveform_session_count,
                MIN(sleep_date) AS first_date,
                MAX(sleep_date) AS last_date
            FROM sessions
            """
        ).fetchone()
        last_run = _row_to_dict(
            conn.execute("SELECT * FROM import_runs ORDER BY id DESC LIMIT 1").fetchone()
        )
        return {
            "status": "ok",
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

    @app.get("/api/report")
    def get_report(
        days: int | None = Query(default=None, ge=1, le=3650),
        start: str | None = Query(default=None),
        end: str | None = Query(default=None),
    ) -> Response:
        conn = get_read_connection(resolved_db)
        dev = _row_to_dict(conn.execute("SELECT * FROM devices ORDER BY id ASC LIMIT 1").fetchone())
        bounds = conn.execute(
            "SELECT MIN(sleep_date) AS min_d, MAX(sleep_date) AS max_d FROM daily_summaries"
        ).fetchone()
        max_date_str = bounds["max_d"]

        if not max_date_str:
            return _FastJSONResponse(
                {
                    "device": dev,
                    "empty": True,
                    "range": {"start_date": start, "end_date": end, "calendar_days": 0, "nights_with_data": 0},
                    "daily": [],
                }
            )

        end_date = end or max_date_str
        if start:
            start_date = start
        elif days:
            end_dt = datetime.strptime(end_date, "%Y-%m-%d")
            start_date = (end_dt - timedelta(days=days - 1)).strftime("%Y-%m-%d")
        else:
            start_date = bounds["min_d"]

        daily_rows = conn.execute(
            """
            SELECT * FROM daily_summaries
            WHERE sleep_date >= ? AND sleep_date <= ?
            ORDER BY sleep_date ASC
            """,
            (start_date, end_date),
        ).fetchall()

        cal_days = max(
            1,
            (datetime.strptime(end_date, "%Y-%m-%d") - datetime.strptime(start_date, "%Y-%m-%d")).days + 1,
        )
        nights_used = len(daily_rows)
        usage_list = [float(r["usage_hours"] or 0.0) for r in daily_rows]
        total_usage_h = sum(usage_list)
        nights_ge_4h = sum(1 for h in usage_list if h >= 4.0)

        oa_total = sum(int(r["oa_count"] or 0) for r in daily_rows)
        ca_total = sum(int(r["ca_count"] or 0) for r in daily_rows)
        oh_total = sum(int(r["oh_count"] or 0) for r in daily_rows)
        ch_total = sum(int(r["ch_count"] or 0) for r in daily_rows)
        hyp_total = sum(int(r["hypopnea_count"] or 0) for r in daily_rows)
        rera_total = sum(int(r["rera_count"] or 0) for r in daily_rows)
        snore_total = sum(int(r["snore_count"] or 0) for r in daily_rows)
        fl_total = sum(int(r["fl_count"] or 0) for r in daily_rows)

        if total_usage_h > 0:
            has_detailed_day = any(int(r["has_waveforms"] or 0) for r in daily_rows)
            if (oa_total + ca_total + hyp_total) > 0 or has_detailed_day:
                total_ahi = (oa_total + ca_total + max(hyp_total, oh_total + ch_total)) / total_usage_h
                ahi_no_ch = (oa_total + ca_total + (oh_total if (oh_total + ch_total) > 0 else hyp_total)) / total_usage_h
                oahi = (oa_total + oh_total) / total_usage_h
                cahi = (ca_total + ch_total) / total_usage_h
                oa_idx = oa_total / total_usage_h
                ca_idx = ca_total / total_usage_h
                oh_idx = oh_total / total_usage_h
                ch_idx = ch_total / total_usage_h
                h_idx = max(hyp_total, oh_total + ch_total) / total_usage_h
                rera_idx = rera_total / total_usage_h
                snore_idx = snore_total / total_usage_h
                fl_idx = fl_total / total_usage_h
            else:
                total_ahi = _weighted_stat(daily_rows, "ahi") or 0.0
                ahi_no_ch = _weighted_stat(daily_rows, "ahi_no_ch") or total_ahi
                oahi = _weighted_stat(daily_rows, "oahi") or 0.0
                cahi = _weighted_stat(daily_rows, "cahi") or 0.0
                oa_idx = _weighted_stat(daily_rows, "oa_index") or 0.0
                ca_idx = _weighted_stat(daily_rows, "ca_index") or 0.0
                oh_idx = 0.0
                ch_idx = 0.0
                h_idx = _weighted_stat(daily_rows, "h_index") or 0.0
                rera_idx = _weighted_stat(daily_rows, "rera_index") or 0.0
                snore_idx = 0.0
                fl_idx = 0.0
        else:
            total_ahi = ahi_no_ch = oahi = cahi = oa_idx = ca_idx = oh_idx = ch_idx = h_idx = rera_idx = snore_idx = fl_idx = 0.0

        p_mins = [float(r["pressure_min"]) for r in daily_rows if r["pressure_min"] is not None]
        p_maxs = [float(r["pressure_max"]) for r in daily_rows if r["pressure_max"] is not None]

        latest_sess = _row_to_dict(
            conn.execute(
                """
                SELECT therapy_mode, prescribed_pressure, min_pressure, max_pressure,
                       ramp_minutes, ramp_pressure, ramp_mode,
                       comfort_level, humidifier_level, mask_leak_setting, patient_circuit_mm,
                       resp_rate_median, tidal_volume_median, minute_vent_median,
                       epap_p95, ipap_p95
                FROM sessions
                WHERE sleep_date <= ?
                ORDER BY start_time_ms DESC
                LIMIT 1
                """,
                (end_date,),
            ).fetchone()
        )

        return _FastJSONResponse(
            {
                "empty": False,
                "device": dev,
                "range": {
                    "start_date": start_date,
                    "end_date": end_date,
                    "calendar_days": cal_days,
                    "nights_with_data": nights_used,
                    "data_min_date": bounds["min_d"],
                    "data_max_date": bounds["max_d"],
                },
                "compliance": {
                    "total_usage_hours": round(total_usage_h, 2),
                    "avg_usage_hours": round(total_usage_h / nights_used, 2) if nights_used else 0.0,
                    "avg_usage_all_days": round(total_usage_h / cal_days, 2),
                    "median_usage_hours": round(float(np.median(usage_list)), 2) if usage_list else 0.0,
                    "nights_ge_4h": nights_ge_4h,
                    "compliance_pct_used_nights": round(nights_ge_4h / nights_used * 100.0, 1) if nights_used else 0.0,
                    "compliance_pct_period": round(nights_ge_4h / cal_days * 100.0, 1),
                },
                "ahi_breakdown": {
                    "total_ahi": round(total_ahi, 2),
                    "ahi_no_ch": round(ahi_no_ch, 2),
                    "oahi": round(oahi, 2),
                    "cahi": round(cahi, 2),
                    "oa_index": round(oa_idx, 2),
                    "ca_index": round(ca_idx, 2),
                    "oh_index": round(oh_idx, 2),
                    "ch_index": round(ch_idx, 2),
                    "h_index": round(h_idx, 2),
                    "rera_index": round(rera_idx, 2),
                    "snore_index": round(snore_idx, 2),
                    "fl_index": round(fl_idx, 2),
                    "counts": {
                        "oa": oa_total,
                        "ca": ca_total,
                        "oh": oh_total,
                        "ch": ch_total,
                        "hypopnea": max(hyp_total, oh_total + ch_total),
                        "rera": rera_total,
                        "snore": snore_total,
                        "fl": fl_total,
                    },
                },
                "pressure": {
                    "min": round(min(p_mins), 2) if p_mins else None,
                    "median": _weighted_stat(daily_rows, "pressure_median"),
                    "p95": _weighted_stat(daily_rows, "pressure_p95"),
                    "max": round(max(p_maxs), 2) if p_maxs else None,
                    "epap_median": _weighted_stat(daily_rows, "epap_median"),
                    "ipap_median": _weighted_stat(daily_rows, "ipap_median"),
                    "epap_p95": latest_sess["epap_p95"] if latest_sess else None,
                    "ipap_p95": latest_sess["ipap_p95"] if latest_sess else None,
                },
                "leak": {
                    "total_median": _weighted_stat(daily_rows, "leak_total_median"),
                    "total_p95": _weighted_stat(daily_rows, "leak_total_p95"),
                    "unintentional_median": _weighted_stat(daily_rows, "leak_unintentional_median"),
                    "unintentional_p95": _weighted_stat(daily_rows, "leak_unintentional_p95"),
                    "large_leak_pct": _weighted_stat(daily_rows, "large_leak_pct") or 0.0,
                },
                "latest_settings": latest_sess,
                "daily": [dict(r) for r in daily_rows],
            }
        )

    @app.get("/api/sessions")
    def list_sessions(
        start: str | None = None,
        end: str | None = None,
        limit: int = Query(default=120, ge=1, le=1000),
    ) -> dict[str, Any]:
        conn = get_read_connection(resolved_db)
        clauses: list[str] = []
        params: list[Any] = []
        if start:
            clauses.append("s.sleep_date >= ?")
            params.append(start)
        if end:
            clauses.append("s.sleep_date <= ?")
            params.append(end)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        params.append(limit)
        rows = conn.execute(
            f"""
            SELECT s.*, d.serial AS device_serial, d.model AS device_model
            FROM sessions s
            JOIN devices d ON d.id = s.device_id
            {where}
            ORDER BY s.start_time_ms DESC
            LIMIT ?
            """,
            params,
        ).fetchall()
        return {"sessions": [dict(r) for r in rows]}

    @app.get("/api/sessions/{session_id}")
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
        events = [
            dict(r)
            for r in conn.execute(
                """
                SELECT id, event_code, event_type, start_ms, end_ms, duration_sec, counts_for_ahi
                FROM respiratory_events
                WHERE session_id = ?
                ORDER BY end_ms ASC
                """,
                (session_id,),
            ).fetchall()
        ]
        chans = [
            r["channel"]
            for r in conn.execute(
                "SELECT DISTINCT channel FROM waveform_chunks WHERE session_id = ?",
                (session_id,),
            ).fetchall()
        ]
        return {
            "session": dict(row),
            "slices": slices,
            "events": events,
            "available_channels": chans,
        }

    @app.get("/api/sessions/{session_id}/waveforms")
    def get_waveforms(
        session_id: int,
        channels: str = Query(default="flow,mask_pressure,therapy_pressure,leak_total,leak_unintentional"),
        start_ms: int | None = Query(default=None),
        end_ms: int | None = Query(default=None),
        max_points: int = Query(default=2000, ge=200, le=12000),
    ) -> Response:
        conn = get_read_connection(resolved_db)
        sess = conn.execute(
            "SELECT start_time_ms, end_time_ms FROM sessions WHERE id = ?", (session_id,)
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
        events = [
            dict(r)
            for r in conn.execute(
                """
                SELECT id, event_code, event_type, start_ms, end_ms, duration_sec, counts_for_ahi
                FROM respiratory_events
                WHERE session_id = ? AND end_ms >= ? AND start_ms <= ?
                ORDER BY end_ms ASC
                """,
                (session_id, s_ms, e_ms),
            ).fetchall()
        ]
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

    @app.post("/api/import/upload")
    async def upload_import(
        files: list[UploadFile] = File(...),
        relative_paths: list[str] | None = Form(default=None),
    ) -> dict[str, Any]:
        """Accept dragged-and-dropped SD card folders, raw SEFAM files, ZIP archives, or Access Lite PDF/CSV/TXT."""
        if not files:
            raise HTTPException(status_code=400, detail="No files uploaded")

        with tempfile.TemporaryDirectory(prefix="nea_upload_") as tmp:
            tmp_root = Path(tmp)
            saved_paths: list[Path] = []
            for idx, up in enumerate(files):
                rel_raw = (
                    relative_paths[idx]
                    if (relative_paths and idx < len(relative_paths) and relative_paths[idx])
                    else (up.filename or f"file_{idx}")
                )
                # Prevent path traversal
                clean_parts = [p for p in rel_raw.replace("\\", "/").split("/") if p not in ("", ".", "..")]
                if not clean_parts:
                    clean_parts = [f"file_{idx}"]
                dst = tmp_root.joinpath(*clean_parts)
                dst.parent.mkdir(parents=True, exist_ok=True)
                content = await up.read()
                dst.write_bytes(content)
                saved_paths.append(dst)

            # Extract any uploaded ZIP archive
            for sp in list(saved_paths):
                if sp.suffix.lower() == ".zip":
                    extract_dir = tmp_root / f"_unzip_{sp.stem}"
                    extract_dir.mkdir(parents=True, exist_ok=True)
                    with zipfile.ZipFile(sp, "r") as zf:
                        for member in zf.infolist():
                            if member.is_dir():
                                continue
                            m_parts = [p for p in member.filename.replace("\\", "/").split("/") if p not in ("", ".", "..")]
                            if not m_parts:
                                continue
                            m_dst = extract_dir.joinpath(*m_parts)
                            m_dst.parent.mkdir(parents=True, exist_ok=True)
                            with zf.open(member) as src_f, m_dst.open("wb") as out_f:
                                shutil.copyfileobj(src_f, out_f)

            # Check if upload contains raw SEFAM DATA_*.INI files (even if flattened without DATA_nnn folder)
            ini_files = list(tmp_root.rglob("DATA_*.INI")) + list(tmp_root.rglob("data_*.ini"))
            if ini_files:
                # If user dropped loose DATA_000.* files flat into root, group them under 1265R/00000000/DATA_000/
                needs_grouping = any(not p.parent.name.upper().startswith("DATA_") for p in ini_files)
                if needs_grouping:
                    grouped = tmp_root / "_grouped" / "1265R" / "00000000"
                    for f in tmp_root.rglob("DATA_*.*"):
                        if f.is_file() and "_grouped" not in f.parts:
                            stem = f.stem.upper()
                            target_dir = grouped / stem
                            target_dir.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(f, target_dir / f.name.upper())
                    import_root = tmp_root / "_grouped"
                else:
                    import_root = tmp_root

                try:
                    imp = import_sefam_directory(
                        import_root, db_path=resolved_db, raw_dir=resolved_raw, source_type="sd_card"
                    )
                    return {
                        "kind": "sd_card",
                        "device_serial": imp.device_serial,
                        "model": imp.model,
                        "sessions_added": imp.sessions_added,
                        "sessions_updated": imp.sessions_updated,
                        "sessions_skipped": imp.sessions_skipped,
                        "sleep_dates": imp.sleep_dates,
                        "warnings": imp.warnings[:10],
                    }
                except Exception as exc:  # noqa: BLE001
                    raise HTTPException(status_code=422, detail=f"SEFAM SD parse error: {exc}") from exc

            # Check for archived BLE JSON sync dump(s)
            json_files = [p for p in saved_paths if p.suffix.lower() == ".json"]
            if json_files:
                total_added = 0
                total_updated = 0
                total_skipped = 0
                all_dates: set[str] = set()
                all_warnings: list[str] = []
                last_serial = ""
                for jf in json_files:
                    try:
                        res = import_ble_dump(jf, db_path=resolved_db, raw_dir=resolved_raw)
                        total_added += res.sessions_added
                        total_updated += res.sessions_updated
                        total_skipped += res.sessions_skipped
                        all_dates.update(res.sleep_dates)
                        all_warnings.extend(res.warnings)
                        if res.device.serial:
                            last_serial = res.device.serial
                    except Exception as exc:  # noqa: BLE001
                        raise HTTPException(
                            status_code=422, detail=f"BLE dump parse error ({jf.name}): {exc}"
                        ) from exc
                return {
                    "kind": "ble_dump",
                    "device_serial": last_serial,
                    "model": "Néa Auto",
                    "sessions_added": total_added,
                    "sessions_updated": total_updated,
                    "sessions_skipped": total_skipped,
                    "sleep_dates": sorted(all_dates),
                    "warnings": all_warnings[:10],
                }

            # Otherwise treat as Sefam Access Lite / Analyze report(s) (PDF / CSV / TXT)
            report_files = [
                p for p in saved_paths if p.suffix.lower() in (".pdf", ".csv", ".txt")
            ]
            if not report_files:
                raise HTTPException(
                    status_code=400,
                    detail="Unrecognized upload. Drop a SEFAM SD card folder (containing DATA_nnn.INI/.FLW/.PRE/.LK/.LOG), a .zip archive, or a Sefam Access Lite .pdf/.csv/.txt report.",
                )

            total_added = 0
            total_updated = 0
            all_dates: set[str] = set()
            all_warnings: list[str] = []
            for rf in report_files:
                res = import_access_lite_report(rf, db_path=resolved_db, raw_dir=resolved_raw)
                total_added += res.rows_imported
                total_updated += res.rows_updated
                all_dates.update(res.sleep_dates)
                all_warnings.extend(res.warnings)

            return {
                "kind": "access_lite",
                "files_processed": len(report_files),
                "sessions_added": total_added,
                "sessions_updated": total_updated,
                "sessions_skipped": 0,
                "sleep_dates": sorted(all_dates),
                "warnings": all_warnings[:10],
            }

    @app.post("/api/import/fixtures")
    def load_synthetic_fixtures(nights: int = Query(default=14, ge=1, le=90)) -> dict[str, Any]:
        """Generate and import synthetic SEFAM Nea Auto SD card sessions for immediate testing."""
        fixture_dir = resolved_db.parent / "fixtures" / "synthetic_nea_card"
        generate_synthetic_nea_card(fixture_dir, nights=nights)
        imp = import_sefam_directory(
            fixture_dir, db_path=resolved_db, raw_dir=resolved_raw, source_type="sd_card"
        )
        return {
            "kind": "synthetic_fixture",
            "fixture_dir": str(fixture_dir),
            "device_serial": imp.device_serial,
            "model": imp.model,
            "sessions_added": imp.sessions_added,
            "sessions_updated": imp.sessions_updated,
            "sessions_skipped": imp.sessions_skipped,
            "sleep_dates": imp.sleep_dates,
        }

    @app.post("/api/import/ezshare")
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

    @app.post("/api/import/ble")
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
            if full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="API route not found")
            candidate = WEB_DIST_DIR / full_path
            if full_path and candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(WEB_DIST_DIR / "index.html")

    return app
