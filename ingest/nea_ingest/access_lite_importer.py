"""Importer for Sefam Access Lite & Sefam Analyze exported patient reports (PDF, CSV, TXT).

Allows immediate historical trend reporting and clinical dashboards before an SD card dump
is read, while gracefully deferring to higher-resolution SD card imports whenever both exist
for the same night.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from pypdf import PdfReader

from .schema import (
    DEFAULT_DB_PATH,
    DEFAULT_RAW_DIR,
    get_connection,
    init_db,
    rebuild_daily_summaries,
)


@dataclass
class ReportRow:
    sleep_date: str
    usage_hours: float
    ahi: float
    oa_index: float = 0.0
    ca_index: float = 0.0
    h_index: float = 0.0
    rera_index: float = 0.0
    snore_index: float = 0.0
    fl_index: float = 0.0
    pressure_min: float | None = None
    pressure_median: float | None = None
    pressure_p95: float | None = None
    pressure_max: float | None = None
    leak_median: float | None = None
    leak_p95: float | None = None
    large_leak_pct: float = 0.0
    therapy_mode: str | None = None
    humidifier_level: int | None = None
    comfort_level: int | None = None
    notes: str | None = None


@dataclass
class ReportImportResult:
    source_file: str
    format_detected: str
    rows_imported: int = 0
    rows_updated: int = 0
    sleep_dates: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _parse_date(raw: str) -> str | None:
    s = raw.strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%Y/%m/%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def _parse_float(raw: str | None) -> float | None:
    if raw is None:
        return None
    cleaned = raw.strip().replace(",", ".")
    m = re.search(r"-?\d+(?:\.\d+)?", cleaned)
    if not m:
        return None
    try:
        return float(m.group(0))
    except ValueError:
        return None


def _parse_duration_hours(raw: str | None) -> float | None:
    """Parse durations like '7h 24m', '07:24', '7h24', '444 min', or '7.4'."""
    if not raw:
        return None
    s = raw.strip().lower().replace(",", ".")
    m_hm = re.match(r"^(\d+)\s*h\s*(\d{1,2})?\s*m?$", s)
    if m_hm:
        h = int(m_hm.group(1))
        mins = int(m_hm.group(2) or 0)
        return round(h + mins / 60.0, 4)
    m_colon = re.match(r"^(\d{1,2}):(\d{2})(?::(\d{2}))?$", s)
    if m_colon:
        h = int(m_colon.group(1))
        mins = int(m_colon.group(2))
        secs = int(m_colon.group(3) or 0)
        return round(h + mins / 60.0 + secs / 3600.0, 4)
    if "min" in s:
        val = _parse_float(s)
        return round(val / 60.0, 4) if val is not None else None
    val = _parse_float(s)
    if val is None:
        return None
    # Heuristic: values > 24 are likely minutes
    return round(val / 60.0, 4) if val > 24.0 else round(val, 4)


def _normalize_col(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_")


def parse_csv_report(text: str) -> tuple[list[ReportRow], list[str]]:
    """Parse Sefam Access Lite / Sefam Analyze CSV (supports ',' and ';' delimiters)."""
    warnings: list[str] = []
    sample = text[:2048]
    delimiter = ";" if sample.count(";") > sample.count(",") else ","
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    if not reader.fieldnames:
        return [], ["CSV file has no header row"]

    norm_map = {_normalize_col(h): h for h in reader.fieldnames if h}

    def pick(row: dict[str, str], candidates: tuple[str, ...]) -> str | None:
        for cand in candidates:
            for norm_k, orig_k in norm_map.items():
                if norm_k == cand or cand in norm_k:
                    val = row.get(orig_k)
                    if val is not None and str(val).strip() != "":
                        return str(val).strip()
        return None

    # Detect whether leak header specifies L/s (Sefam Analyze exports unintentional leak in L/s!)
    leak_in_lps = any("l_s" in k or "l/s" in orig.lower() for k, orig in norm_map.items() if "leak" in k or "fuite" in k)

    rows: list[ReportRow] = []
    for raw_row in reader:
        date_str = pick(raw_row, ("date", "sleep_date", "night", "session_date", "jour"))
        sleep_date = _parse_date(date_str) if date_str else None
        if not sleep_date:
            continue

        usage_raw = pick(raw_row, ("usage", "duration", "observance", "hours", "operating_time", "duree", "temps"))
        usage_h = _parse_duration_hours(usage_raw) or 0.0

        ahi = _parse_float(pick(raw_row, ("ahi", "iah", "total_ahi"))) or 0.0
        oa = _parse_float(pick(raw_row, ("oa_index", "oai", "obstructive_apnea", "oa"))) or 0.0
        ca = _parse_float(pick(raw_row, ("ca_index", "cai", "central_apnea", "ca"))) or 0.0
        hyp = _parse_float(pick(raw_row, ("h_index", "hi", "hypopnea", "hypopnees"))) or 0.0
        rera = _parse_float(pick(raw_row, ("rera_index", "rera"))) or 0.0
        snore = _parse_float(pick(raw_row, ("snore_index", "snore", "ronflement"))) or 0.0
        fl = _parse_float(pick(raw_row, ("fl_index", "flow_limitation", "fl_runs"))) or 0.0

        p_min = _parse_float(pick(raw_row, ("pressure_min", "min_pressure", "pression_min")))
        p_med = _parse_float(pick(raw_row, ("pressure_median", "avg_pressure", "average_pressure", "mean_pressure", "pression_moy", "pressure")))
        p_p95 = _parse_float(pick(raw_row, ("pressure_95", "p95_pressure", "pression_95", "95th_pressure")))
        p_max = _parse_float(pick(raw_row, ("pressure_max", "max_pressure", "pression_max")))

        leak_med = _parse_float(pick(raw_row, ("leak_median", "average_leaks", "avg_leak", "fuites_moy", "leak", "fuites")))
        leak_p95 = _parse_float(pick(raw_row, ("leak_95", "leak_p95", "fuites_95")))
        if leak_in_lps:
            if leak_med is not None:
                leak_med = round(leak_med * 60.0, 2)
            if leak_p95 is not None:
                leak_p95 = round(leak_p95 * 60.0, 2)

        large_leak_pct = _parse_float(pick(raw_row, ("large_leak", "leak_pct", "fuites_importantes"))) or 0.0
        mode = pick(raw_row, ("mode", "therapy_mode"))
        humid = _parse_float(pick(raw_row, ("humidifier", "humid")))
        cc = _parse_float(pick(raw_row, ("comfort", "cc_plus", "cc")))

        rows.append(
            ReportRow(
                sleep_date=sleep_date,
                usage_hours=usage_h,
                ahi=ahi,
                oa_index=oa,
                ca_index=ca,
                h_index=hyp,
                rera_index=rera,
                snore_index=snore,
                fl_index=fl,
                pressure_min=p_min,
                pressure_median=p_med,
                pressure_p95=p_p95,
                pressure_max=p_max,
                leak_median=leak_med,
                leak_p95=leak_p95,
                large_leak_pct=large_leak_pct,
                therapy_mode=mode,
                humidifier_level=int(humid) if humid is not None else None,
                comfort_level=int(cc) if cc is not None else None,
            )
        )

    if not rows:
        warnings.append("No parseable date rows found in CSV")
    return rows, warnings


def parse_text_or_pdf_report(text: str) -> tuple[list[ReportRow], list[str]]:
    """Extract per-night rows or summary metrics from Sefam Access Lite PDF/TXT text."""
    warnings: list[str] = []
    rows: list[ReportRow] = []

    # 1. Try per-night tabular lines: e.g. "2026-12-01  7h 15m  2.4  5.1  8.6" or "01/12/2026 07:15 2.4 4.2"
    line_re = re.compile(
        r"(?P<date>\b(?:\d{4}[-/]\d{2}[-/]\d{2}|\d{2}[/-]\d{2}[/-]\d{4})\b)"
        r"[^\n]{0,30}?"
        r"(?P<dur>\b\d{1,2}\s*h\s*\d{1,2}\s*m?\b|\b\d{1,2}:\d{2}\b)"
        r"[^\n]{0,20}?"
        r"(?P<ahi>\d+(?:[.,]\d+)?)"
        r"(?:[^\n]{0,20}?(?P<leak>\d+(?:[.,]\d+)?))?"
        r"(?:[^\n]{0,20}?(?P<press>\d+(?:[.,]\d+)?))?",
        re.IGNORECASE,
    )
    seen_dates: set[str] = set()
    for line in text.splitlines():
        m = line_re.search(line)
        if not m:
            continue
        sleep_date = _parse_date(m.group("date"))
        usage_h = _parse_duration_hours(m.group("dur"))
        ahi = _parse_float(m.group("ahi"))
        if not sleep_date or sleep_date in seen_dates or usage_h is None or ahi is None:
            continue
        seen_dates.add(sleep_date)
        rows.append(
            ReportRow(
                sleep_date=sleep_date,
                usage_hours=usage_h,
                ahi=ahi,
                leak_median=_parse_float(m.group("leak")),
                pressure_median=_parse_float(m.group("press")),
            )
        )

    if rows:
        return rows, warnings

    # 2. Fall back to single period-summary extraction (typical 1-page Sefam Access Lite PDF)
    def find_metric(patterns: list[str]) -> str | None:
        for pat in patterns:
            m = re.search(pat, text, re.IGNORECASE)
            if m:
                return m.group(1)
        return None

    ahi_s = find_metric(
        [
            r"(?:total\s+)?(?:ahi|iah)(?:\s*\([^)]*\))?\s*[:=\-]?\s*(\d+(?:[.,]\d+)?)",
            r"apnea[- ]hypopnea\s+index\s*[:=\-]?\s*(\d+(?:[.,]\d+)?)",
        ]
    )
    usage_s = find_metric(
        [
            r"(?:average|mean|daily)?\s*(?:usage|observance|dur[ée]e\s+moyenne)\s*[:=\-]?\s*(\d{1,2}\s*h\s*\d{1,2}\s*m?|\d{1,2}:\d{2}|\d+(?:[.,]\d+)?\s*h)",
        ]
    )
    oa_s = find_metric([r"(?:obstructive\s+apn(?:ea|o?e)s?|oai|\boa\b)\s*[:=\-]?\s*(\d+(?:[.,]\d+)?)"])
    ca_s = find_metric([r"(?:central\s+apn(?:ea|o?e)s?|cai|\bca\b)\s*[:=\-]?\s*(\d+(?:[.,]\d+)?)"])
    h_s = find_metric([r"(?:hypopn(?:ea|o?e)s?|hi)\s*[:=\-]?\s*(\d+(?:[.,]\d+)?)"])
    rera_s = find_metric([r"\brera\b\s*[:=\-]?\s*(\d+(?:[.,]\d+)?)"])
    leak_s = find_metric([r"(?:median|average|mean)?\s*(?:unintentional\s+)?(?:leaks?|fuites?)\s*[:=\-]?\s*(\d+(?:[.,]\d+)?)"])
    leak95_s = find_metric([r"(?:95(?:th|e)?\s*(?:percentile)?\s*(?:leaks?|fuites?)|(?:leaks?|fuites?)\s*95(?:th|e|%))\s*[:=\-]?\s*(\d+(?:[.,]\d+)?)"])
    p_med_s = find_metric([r"(?:median|average|mean)?\s*(?:pressure|pression)\s*[:=\-]?\s*(\d+(?:[.,]\d+)?)"])
    p95_s = find_metric([r"(?:95(?:th|e)?\s*(?:percentile)?\s*(?:pressure|pression)|(?:pressure|pression)\s*95(?:th|e|%))\s*[:=\-]?\s*(\d+(?:[.,]\d+)?)"])

    # Try to find end date of report period
    all_dates = re.findall(r"\b(?:\d{4}[-/]\d{2}[-/]\d{2}|\d{2}[/-]\d{2}[/-]\d{4})\b", text)
    parsed_dates = [d for raw in all_dates if (d := _parse_date(raw)) is not None]
    report_date = sorted(parsed_dates)[-1] if parsed_dates else datetime.now().strftime("%Y-%m-%d")

    if ahi_s is not None or usage_s is not None:
        rows.append(
            ReportRow(
                sleep_date=report_date,
                usage_hours=_parse_duration_hours(usage_s) or 0.0,
                ahi=_parse_float(ahi_s) or 0.0,
                oa_index=_parse_float(oa_s) or 0.0,
                ca_index=_parse_float(ca_s) or 0.0,
                h_index=_parse_float(h_s) or 0.0,
                rera_index=_parse_float(rera_s) or 0.0,
                leak_median=_parse_float(leak_s),
                leak_p95=_parse_float(leak95_s),
                pressure_median=_parse_float(p_med_s),
                pressure_p95=_parse_float(p95_s),
                notes="Period summary imported from Sefam Access Lite report",
            )
        )
    else:
        warnings.append("Could not locate AHI or usage duration in text/PDF report.")
    return rows, warnings


def import_access_lite_report(
    file_path: Path | str,
    db_path: Path | str = DEFAULT_DB_PATH,
    raw_dir: Path | str = DEFAULT_RAW_DIR,
    device_serial: str = "1265R-ACCESS-LITE",
) -> ReportImportResult:
    """Import a Sefam Access Lite (or Sefam Analyze) PDF, CSV, or TXT report into nea.sqlite."""
    init_db(db_path)
    src = Path(file_path)
    if not src.is_file():
        raise FileNotFoundError(f"Report file not found: {src}")

    raw_bytes = src.read_bytes()
    digest = hashlib.sha256(raw_bytes).hexdigest()

    # Archive original report into ./data/raw/reports/
    archive_dir = Path(raw_dir) / "reports"
    archive_dir.mkdir(parents=True, exist_ok=True)
    archive_path = archive_dir / f"{digest[:10]}_{src.name}"
    if not archive_path.exists():
        archive_path.write_bytes(raw_bytes)

    suffix = src.suffix.lower()
    if suffix == ".pdf":
        reader = PdfReader(io.BytesIO(raw_bytes))
        extracted = "\n".join((page.extract_text() or "") for page in reader.pages)
        rows, warnings = parse_text_or_pdf_report(extracted)
        fmt = "pdf"
    elif suffix == ".csv":
        text = raw_bytes.decode("utf-8-sig", errors="replace")
        rows, warnings = parse_csv_report(text)
        fmt = "csv"
    else:
        text = raw_bytes.decode("utf-8-sig", errors="replace")
        # Auto-detect CSV inside .txt if first line looks comma/semicolon separated
        first_line = text.splitlines()[0] if text.splitlines() else ""
        if (first_line.count(",") >= 2 or first_line.count(";") >= 2) and "date" in first_line.lower():
            rows, warnings = parse_csv_report(text)
            fmt = "csv"
        else:
            rows, warnings = parse_text_or_pdf_report(text)
            fmt = "txt"

    result = ReportImportResult(source_file=src.name, format_detected=fmt, warnings=warnings)
    if not rows:
        return result

    conn = get_connection(db_path)
    affected_dates: list[str] = []
    try:
        # Prefer an existing real device serial if one is already registered
        existing_dev = conn.execute(
            "SELECT id, serial FROM devices WHERE serial NOT LIKE '%ACCESS-LITE%' ORDER BY id ASC LIMIT 1"
        ).fetchone()
        if existing_dev is not None:
            device_id = int(existing_dev["id"])
            serial_used = str(existing_dev["serial"])
        else:
            conn.execute(
                """
                INSERT INTO devices (serial, brand, model, model_code, last_imported_at)
                VALUES (?, 'Sefam', 'Néa Auto', '1265R', CURRENT_TIMESTAMP)
                ON CONFLICT(serial) DO UPDATE SET last_imported_at = CURRENT_TIMESTAMP
                """,
                (device_serial,),
            )
            device_id = int(
                conn.execute("SELECT id FROM devices WHERE serial = ?", (device_serial,)).fetchone()["id"]
            )
            serial_used = device_serial

        conn.execute(
            """
            INSERT OR IGNORE INTO imported_files (device_serial, relative_path, sha256, file_size, archived_path)
            VALUES (?, ?, ?, ?, ?)
            """,
            (serial_used, f"reports/{src.name}", digest, len(raw_bytes), str(archive_path)),
        )

        for r in rows:
            dt = datetime.strptime(r.sleep_date, "%Y-%m-%d").replace(hour=22, minute=0, second=0)
            usage_sec = round(r.usage_hours * 3600.0, 1)
            start_ms = int(dt.timestamp() * 1000)
            end_ms = start_ms + int(usage_sec * 1000)
            session_key = f"access_lite:{r.sleep_date}"

            oa_cnt = int(round(r.oa_index * r.usage_hours))
            ca_cnt = int(round(r.ca_index * r.usage_hours))
            h_cnt = int(round(r.h_index * r.usage_hours))
            rera_cnt = int(round(r.rera_index * r.usage_hours))
            snore_cnt = int(round(r.snore_index * r.usage_hours))
            fl_cnt = int(round(r.fl_index * r.usage_hours))

            # If only total AHI was reported with no sub-indices, keep counts 0 and store AHI directly
            existing = conn.execute(
                "SELECT id FROM sessions WHERE device_id = ? AND session_key = ?",
                (device_id, session_key),
            ).fetchone()

            meta = {"report_file": src.name, "format": fmt, "notes": r.notes}
            if existing is not None:
                conn.execute(
                    """
                    UPDATE sessions SET
                        usage_seconds = ?, span_seconds = ?, end_time_ms = ?,
                        oa_count = ?, ca_count = ?, hypopnea_count = ?, rera_count = ?,
                        snore_count = ?, fl_count = ?,
                        ahi = ?, ahi_no_ch = ?, oa_index = ?, ca_index = ?, h_index = ?,
                        rera_index = ?, snore_index = ?, fl_index = ?,
                        pressure_min = ?, pressure_median = ?, pressure_p95 = ?, pressure_max = ?,
                        leak_unintentional_median = ?, leak_unintentional_p95 = ?, large_leak_pct = ?,
                        therapy_mode = COALESCE(?, therapy_mode),
                        humidifier_level = COALESCE(?, humidifier_level),
                        comfort_level = COALESCE(?, comfort_level),
                        content_checksum = ?, raw_metadata_json = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                    """,
                    (
                        usage_sec,
                        usage_sec,
                        end_ms,
                        oa_cnt,
                        ca_cnt,
                        h_cnt,
                        rera_cnt,
                        snore_cnt,
                        fl_cnt,
                        round(r.ahi, 3),
                        round(r.ahi, 3),
                        round(r.oa_index, 3),
                        round(r.ca_index, 3),
                        round(r.h_index, 3),
                        round(r.rera_index, 3),
                        round(r.snore_index, 3),
                        round(r.fl_index, 3),
                        r.pressure_min,
                        r.pressure_median,
                        r.pressure_p95,
                        r.pressure_max,
                        r.leak_median,
                        r.leak_p95,
                        round(r.large_leak_pct, 2),
                        r.therapy_mode,
                        r.humidifier_level,
                        r.comfort_level,
                        digest,
                        json.dumps(meta),
                        existing["id"],
                    ),
                )
                result.rows_updated += 1
            else:
                conn.execute(
                    """
                    INSERT INTO sessions (
                        device_id, session_key, source_type, sleep_date,
                        start_time_ms, end_time_ms, span_seconds, usage_seconds,
                        has_waveforms, content_checksum,
                        oa_count, ca_count, hypopnea_count, rera_count, snore_count, fl_count,
                        ahi, ahi_no_ch, oa_index, ca_index, h_index, rera_index, snore_index, fl_index,
                        pressure_min, pressure_median, pressure_p95, pressure_max,
                        leak_unintentional_median, leak_unintentional_p95, large_leak_pct,
                        therapy_mode, humidifier_level, comfort_level, raw_metadata_json
                    ) VALUES (
                        ?, ?, 'access_lite', ?,
                        ?, ?, ?, ?,
                        0, ?,
                        ?, ?, ?, ?, ?, ?,
                        ?, ?, ?, ?, ?, ?, ?, ?,
                        ?, ?, ?, ?,
                        ?, ?, ?,
                        ?, ?, ?, ?
                    )
                    """,
                    (
                        device_id,
                        session_key,
                        r.sleep_date,
                        start_ms,
                        end_ms,
                        usage_sec,
                        usage_sec,
                        digest,
                        oa_cnt,
                        ca_cnt,
                        h_cnt,
                        rera_cnt,
                        snore_cnt,
                        fl_cnt,
                        round(r.ahi, 3),
                        round(r.ahi, 3),
                        round(r.oa_index, 3),
                        round(r.ca_index, 3),
                        round(r.h_index, 3),
                        round(r.rera_index, 3),
                        round(r.snore_index, 3),
                        round(r.fl_index, 3),
                        r.pressure_min,
                        r.pressure_median,
                        r.pressure_p95,
                        r.pressure_max,
                        r.leak_median,
                        r.leak_p95,
                        round(r.large_leak_pct, 2),
                        r.therapy_mode,
                        r.humidifier_level,
                        r.comfort_level,
                        json.dumps(meta),
                    ),
                )
                result.rows_imported += 1
            affected_dates.append(r.sleep_date)

        rebuild_daily_summaries(conn, affected_dates)
        result.sleep_dates = sorted(set(affected_dates))
        conn.execute(
            """
            INSERT INTO import_runs (
                source_type, source_path, sessions_added, sessions_updated, status, notes
            ) VALUES ('access_lite', ?, ?, ?, 'ok', ?)
            """,
            (str(src), result.rows_imported, result.rows_updated, f"Imported {fmt.upper()} report"),
        )
        conn.commit()
    finally:
        conn.close()

    return result
