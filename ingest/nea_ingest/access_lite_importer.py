"""Read Access Lite / Analyze CSV, PDF and text exports without inventing nightly data."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import sqlite3
import unicodedata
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
    large_leak_pct: float | None = None
    therapy_mode: str | None = None
    humidifier_level: int | None = None
    comfort_level: int | None = None
    ahi_no_ch: float | None = None
    event_counts: dict[str, int] = field(default_factory=dict)
    original_source: str | None = None
    original_sessions: int | None = None


@dataclass
class PeriodSummary:
    start_date: str | None
    end_date: str | None
    usage_hours: float | None
    ahi: float | None
    pressure_median: float | None
    pressure_p95: float | None
    leak_unintentional_median: float | None
    leak_unintentional_p95: float | None


@dataclass
class ReportImportResult:
    source_file: str
    format_detected: str
    rows_imported: int = 0
    rows_updated: int = 0
    rows_skipped: int = 0
    sleep_dates: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _parse_date(raw: str) -> str | None:
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%Y/%m/%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(raw.strip(), fmt).date().isoformat()
        except ValueError:
            continue
    return None


_SAMPLE_WARNING = "Sample data cannot be imported into your personal history."
_NUMBER = r"(?:\d{1,7}(?:[.,]\d+)?|[.,]\d+)"
_DATE = r"\b(?:\d{4}[-/]\d{2}[-/]\d{2}|\d{2}[./-]\d{2}[./-]\d{4})\b"
_DURATION = (
    r"(?:\d{1,2}\s*h\s*\d{1,2}\s*(?:min|m)?|\d{1,2}:\d{2}(?::\d{2})?|\d{1,2}(?:[.,]\d+)?\s*h)"
)


def _parse_float(raw: str | None) -> float | None:
    if not raw:
        return None
    m = re.fullmatch(
        rf"({_NUMBER})\s*(?:%|(?:events?\s*)?/\s*h|cmh[2₂]o|l\s*/\s*(?:s|min))?",
        raw.strip(),
        re.I,
    )
    return float(m[1].replace(",", ".")) if m else None


def _parse_duration_hours(raw: str | None, unit: str = "") -> float | None:
    """Parse 7h 24m, 07:24:30, 444 min and decimal hours. Reject broken clocks."""
    if not raw:
        return None
    s = raw.strip().lower().replace(",", ".")
    hm = re.fullmatch(r"(\d{1,2})\s*h\s*(\d{1,2})\s*(?:min|m)?", s)
    clock = re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", s)
    if m := hm or clock:
        minutes, seconds = int(m[2]), int(m[3] or 0) if clock else 0
        if minutes >= 60 or seconds >= 60:
            return None
        hours = int(m[1]) + minutes / 60 + seconds / 3600
    elif m := re.fullmatch(
        r"(\d{1,6}(?:\.\d+)?)\s*(hours?|hrs?|h|minutes?|min|m|seconds?|sec|s)?", s
    ):
        value = float(m[1])
        unit = m[2] or unit
        if unit.startswith("s"):
            hours = value / 3600
        elif unit.startswith("m") or (not unit and value > 24):
            hours = value / 60
        else:
            hours = value
    else:
        return None
    return round(hours, 6) if 0 <= hours <= 24 else None


def _normalize_col(name: str) -> str:
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    normalized = re.sub(r"[^a-z0-9]+", "_", ascii_name.lower()).strip("_")
    return re.sub(
        r"_(?:cmh2o|cm_h2o|l_s|l_min|lpm|events_h|per_hour|h|hh_mm(?:_ss)?)$", "", normalized
    )


def parse_csv_report(text: str) -> tuple[list[ReportRow], list[str]]:
    """Match complete metric headers. HI is not AHI and pressure P95 is not a median."""
    text = text.lstrip("\ufeff \r\n")
    header = text.partition("\n")[0]
    delimiter = max((";", ",", "\t"), key=header.count)
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    if not reader.fieldnames:
        return [], ["CSV file has no header row."]
    columns = {_normalize_col(h): h for h in reader.fieldnames if h}
    if any("nea_sample_data" in name for name in columns):
        return [], [_SAMPLE_WARNING]
    rows: dict[str, ReportRow] = {}
    warnings: list[str] = []

    for row in reader:

        def field_value(*names: str) -> tuple[str | None, str]:
            for key in names:
                header = columns.get(key)
                if header and (value := row.get(header)):
                    return value.strip(), header
            return None, ""

        def metric(*names: str) -> float | None:
            value, header = field_value(*names)
            number = _parse_float(value)
            if number is not None and re.search(
                r"\bl\s*/\s*s\b|_l_s\b", header + " " + (value or ""), re.I
            ):
                return round(number * 60, 3)
            return number

        def count(name: str) -> int | None:
            number = metric(name)
            return int(number) if number is not None and number.is_integer() else None

        date_raw, _ = field_value("sleep_date", "session_date", "date", "night", "jour", "nuit")
        sleep_date = _parse_date(date_raw or "")
        usage, label = field_value(
            "usage_hours",
            "usage",
            "usage_min",
            "usage_minutes",
            "usage_seconds",
            "duration",
            "duration_min",
            "duration_minutes",
            "observance",
            "hours",
            "operating_time",
            "duree",
            "duree_d_utilisation",
            "duree_utilisation",
            "temps",
        )
        units = re.search(r"(?:\b|_)(min(?:utes?)?|seconds?|hours?|h)\b", label, re.I)
        usage_h = _parse_duration_hours(usage, units[1].lower() if units else "")
        ahi = metric("ahi", "iah", "total_ahi", "ahi_total", "apnea_hypopnea_index")
        if not sleep_date or not usage_h or ahi is None or None in row:
            warnings.append(f"Skipped CSV line {reader.line_num}. Check the date, usage and AHI.")
            continue

        large_leak = metric("large_leak_pct", "large_leak", "leak_pct", "fuites_importantes")
        if large_leak is not None and large_leak > 100:
            warnings.append(f"Ignored an invalid large leak percentage on line {reader.line_num}.")
            large_leak = None
        humid = metric("humidifier_level", "humidifier", "humid")
        cc = metric("comfort_level_ccplus", "comfort", "cc_plus", "cc")
        if sleep_date in rows:
            warnings.append(f"Duplicate CSV date {sleep_date}. Kept the last valid row.")
        rows[sleep_date] = ReportRow(
            sleep_date=sleep_date,
            usage_hours=usage_h,
            ahi=ahi,
            oa_index=metric("oa_index", "oai", "obstructive_apnea", "oa") or 0.0,
            ca_index=metric("ca_index", "cai", "central_apnea", "ca") or 0.0,
            h_index=metric("h_index", "hi", "hypopnea", "hypopnees") or 0.0,
            rera_index=metric("rera_index", "rera") or 0.0,
            snore_index=metric("snore_index", "snore", "ronflement") or 0.0,
            fl_index=metric("fl_index", "flow_limitation", "fl_runs") or 0.0,
            pressure_min=metric("pressure_min", "min_pressure", "pression_min"),
            pressure_median=metric(
                "pressure_median",
                "median_pressure",
                "avg_pressure",
                "average_pressure",
                "mean_pressure",
                "pression_moy",
                "pressure",
            ),
            pressure_p95=metric(
                "pressure_95", "pressure_p95", "p95_pressure", "pression_95", "95th_pressure"
            ),
            pressure_max=metric("pressure_max", "max_pressure", "pression_max"),
            leak_median=metric(
                "leak_unintentional_median",
                "unintentional_leak_median",
                "leak_median",
                "median_leak",
                "average_leaks",
                "avg_leak",
                "fuites_moy",
                "leak",
                "fuites",
            ),
            leak_p95=metric(
                "leak_unintentional_p95",
                "unintentional_leak_95",
                "unintentional_leak_p95",
                "leak_95",
                "leak_p95",
                "fuites_95",
            ),
            large_leak_pct=large_leak,
            therapy_mode=field_value("mode", "therapy_mode")[0],
            humidifier_level=int(humid) if humid is not None else None,
            comfort_level=int(cc) if cc is not None else None,
            ahi_no_ch=metric("ahi_excluding_ch", "ahi_no_ch"),
            event_counts={
                key: n
                for key in ("oa", "ca", "oh", "ch")
                if (n := count(key + "_count")) is not None
            },
            original_source=field_value("source", "source_type")[0],
            original_sessions=count("sessions"),
        )

    if not rows and not warnings:
        warnings.append("No dated nights found in CSV.")
    return list(rows.values()), warnings


def parse_text_or_pdf_report(text: str) -> tuple[list[ReportRow | PeriodSummary], list[str]]:
    """Extract tabular nights or a separate period summary, never a synthetic night."""
    if re.search(r"sample\s+data\W+synthetic\s+recordings|nightly\s+log\W+sample\s+data", text, re.I):
        return [], [_SAMPLE_WARNING]
    line_re = re.compile(
        rf"^\s*({_DATE})\s+({_DURATION})\s+({_NUMBER})(?:\s+({_NUMBER}))?(?:\s+({_NUMBER}))?(?:\s|$)",
        re.I,
    )
    rows: dict[str, ReportRow] = {}
    for line in text.splitlines():
        if not (m := line_re.search(line)):
            continue
        sleep_date, usage, ahi = _parse_date(m[1]), _parse_duration_hours(m[2]), _parse_float(m[3])
        if sleep_date and usage and ahi is not None:
            rows[sleep_date] = ReportRow(
                sleep_date=sleep_date,
                usage_hours=usage,
                ahi=ahi,
                leak_median=_parse_float(m[4]),
                pressure_median=_parse_float(m[5]),
            )
    if rows:
        return list(rows.values()), []

    def metric(label: str) -> float | None:
        match = re.search(
            rf"^\s*(?:{label})(?:\s*\((?P<unit>[^)\n]*)\))?\s*[:=]?\s*"
            rf"(?P<value>{_NUMBER})(?:[ \t]*(?P<suffix>l\s*/\s*(?:s|min))\b)?(?=\s|/|$)",
            text,
            re.I | re.M,
        )
        if not match:
            return None
        val = _parse_float(match["value"])
        unit = match["suffix"] or match["unit"] or ""
        if val is not None and re.search(r"\bl\s*/\s*s\b", unit, re.I):
            return round(val * 60, 3)
        return val

    ahi = metric(r"(?:total\s+)?(?:ahi|iah)|apnea[- ]hypopnea\s+index")
    usage_match = re.search(
        rf"^\s*(?:(?:average|mean|daily)\s+)?(?:usage|observance|dur[ée]e\s+moyenne)\s*[:=]?\s*({_DURATION})",
        text,
        re.I | re.M,
    )
    usage_hours = _parse_duration_hours(usage_match[1]) if usage_match else None
    if ahi is None and usage_hours is None:
        return [], ["Could not find a nightly table or labelled AHI or usage in this report."]

    # A print date or a patient's birth date elsewhere in the PDF is not the period end.
    period = re.search(rf"({_DATE})\s*(?:to|au|–|—|-)\s*({_DATE})", text, re.I)
    start_date = _parse_date(period[1]) if period else None
    end_date = _parse_date(period[2]) if period else None
    if start_date and end_date and start_date > end_date:
        start_date = end_date = None
    leak = r"(?:unintentional\s+)?(?:leaks?|fuites?)"
    pressure = r"(?:pressure|pression)"
    p95 = r"(?:p\s*)?95(?:th|e|%)?\s*(?:percentile)?"
    result = PeriodSummary(
        start_date=start_date,
        end_date=end_date,
        usage_hours=usage_hours,
        ahi=ahi,
        pressure_median=metric(rf"(?:(?:median|average|mean)\s+)?{pressure}(?!\s*95)"),
        pressure_p95=metric(rf"{p95}\s*{pressure}|{pressure}\s*{p95}"),
        leak_unintentional_median=metric(rf"(?:(?:median|average|mean)\s+)?{leak}(?!\s*95)"),
        leak_unintentional_p95=metric(rf"{p95}\s*{leak}|{leak}\s*{p95}"),
    )
    return [result], ["Saved the period summary separately from individual nights."]


def _store_period(conn: sqlite3.Connection, summary: PeriodSummary, digest: str) -> str:
    values = vars(summary)
    previous = conn.execute(
        "SELECT * FROM period_summaries WHERE checksum = ?", (digest,)
    ).fetchone()
    if previous and all(previous[k] == v for k, v in values.items()):
        return "skipped"
    conn.execute(
        """
        INSERT INTO period_summaries (
            checksum, start_date, end_date, usage_hours, ahi, pressure_median,
            pressure_p95, leak_unintentional_median, leak_unintentional_p95
        ) VALUES (
            :checksum, :start_date, :end_date, :usage_hours, :ahi, :pressure_median,
            :pressure_p95, :leak_unintentional_median, :leak_unintentional_p95
        )
        ON CONFLICT(checksum) DO UPDATE SET
            start_date = excluded.start_date, end_date = excluded.end_date,
            usage_hours = excluded.usage_hours, ahi = excluded.ahi,
            pressure_median = excluded.pressure_median, pressure_p95 = excluded.pressure_p95,
            leak_unintentional_median = excluded.leak_unintentional_median,
            leak_unintentional_p95 = excluded.leak_unintentional_p95
        """,
        {"checksum": digest, **values},
    )
    return "updated" if previous else "imported"


def _store_night(
    conn: sqlite3.Connection,
    r: ReportRow,
    device_id: int,
    digest: str,
    filename: str,
    fmt: str,
) -> str:
    existing = conn.execute(
        """SELECT id, session_key, content_checksum, raw_metadata_json
           FROM nightly_sessions
           WHERE device_id = ? AND sleep_date = ? AND source_type = 'access_lite'""",
        (device_id, r.sleep_date),
    ).fetchone()
    metadata = json.dumps(
        {
            "report_file": filename,
            "format": fmt,
            "has_large_leak": r.large_leak_pct is not None,
            "original_source": r.original_source,
            "original_sessions": r.original_sessions,
        }
    )
    if (
        existing
        and existing["content_checksum"] == digest
        and '"has_large_leak"' in (existing["raw_metadata_json"] or "")
    ):
        return "skipped"

    # Summary reports have no clock time. These placeholders only order the session
    # internally and must not be used to attribute events to a particular time.
    start_ms = int(datetime.strptime(r.sleep_date, "%Y-%m-%d").replace(hour=22).timestamp() * 1000)
    usage_sec = round(r.usage_hours * 3600.0, 1)
    values = {
        "device_id": device_id,
        "session_key": existing["session_key"] if existing else f"access_lite:night:{r.sleep_date}",
        "source_type": "access_lite",
        "sleep_date": r.sleep_date,
        "start_time_ms": start_ms,
        "end_time_ms": start_ms + round(usage_sec * 1000),
        "span_seconds": usage_sec,
        "usage_seconds": usage_sec,
        "content_checksum": digest,
        "ahi": round(r.ahi, 3),
        "ahi_no_ch": round(r.ahi_no_ch if r.ahi_no_ch is not None else r.ahi, 3),
        "oh_count": 0,
        "ch_count": 0,
        "oahi": 0.0,
        "cahi": 0.0,
        "pressure_min": r.pressure_min,
        "pressure_median": r.pressure_median,
        "pressure_p95": r.pressure_p95,
        "pressure_max": r.pressure_max,
        "leak_unintentional_median": r.leak_median,
        "leak_unintentional_p95": r.leak_p95,
        "large_leak_pct": round(r.large_leak_pct or 0.0, 2),
        "large_leak_seconds": round((r.large_leak_pct or 0.0) * usage_sec / 100, 1),
        "therapy_mode": r.therapy_mode,
        "humidifier_level": r.humidifier_level,
        "comfort_level": r.comfort_level,
        "raw_metadata_json": metadata,
    }
    for key in ("oa", "ca", "h", "rera", "snore", "fl"):
        index = getattr(r, key + "_index")
        values[key + "_index"] = round(index, 3)
        count_key = "hypopnea" if key == "h" else key
        values[count_key + "_count"] = round(index * r.usage_hours)
    # Preserve the measured counts in a dashboard CSV without promoting a summary
    # to a detailed recording. Its independently rounded total AHI stays authoritative.
    for key in ("oa", "ca", "oh", "ch"):
        if key not in r.event_counts:
            continue
        count = r.event_counts[key]
        values[key + "_count"] = count
        if key in ("oa", "ca"):
            values[key + "_index"] = round(count / r.usage_hours, 3)
    if "ch" in r.event_counts and "oh" in r.event_counts:
        hyp = r.event_counts["oh"] + r.event_counts["ch"]
        values["hypopnea_count"] = hyp
        values["h_index"] = round(hyp / r.usage_hours, 3)
        if len(r.event_counts) == 4:
            values["oahi"] = round((r.event_counts["oa"] + r.event_counts["oh"]) / r.usage_hours, 3)
            values["cahi"] = round((r.event_counts["ca"] + r.event_counts["ch"]) / r.usage_hours, 3)
    # Column names only come from the constants above. Bind every imported value.
    columns = ", ".join(values)
    placeholders = ", ".join("?" for _ in values)
    updates = ", ".join(f"{key} = excluded.{key}" for key in values)
    conn.execute(
        f"""INSERT INTO sessions ({columns}) VALUES ({placeholders})
            ON CONFLICT(device_id, session_key) DO UPDATE SET
                {updates}, updated_at = CURRENT_TIMESTAMP""",
        tuple(values.values()),
    )
    return "updated" if existing else "imported"


def import_access_lite_report(
    file_path: Path | str,
    db_path: Path | str = DEFAULT_DB_PATH,
    raw_dir: Path | str = DEFAULT_RAW_DIR,
    device_serial: str = "1265R-ACCESS-LITE",
) -> ReportImportResult:
    """Import a Sefam Access Lite (or Sefam Analyze) PDF, CSV, or TXT report into nea.sqlite."""
    init_db(db_path)
    src = Path(file_path)
    raw_bytes = src.read_bytes()
    digest = hashlib.sha256(raw_bytes).hexdigest()

    fmt = src.suffix.lower().lstrip(".")
    if fmt == "pdf":
        reader = PdfReader(io.BytesIO(raw_bytes))
        text = "\n".join((page.extract_text() or "") for page in reader.pages)
        rows, warnings = parse_text_or_pdf_report(text)
    else:
        text = raw_bytes.decode("utf-8-sig", errors="replace")
        header = text.lstrip().partition("\n")[0]
        if fmt == "csv" or (
            re.search(r"date|night|jour|nuit", header, re.I)
            and any(header.count(d) >= 2 for d in (",", ";", "\t"))
        ):
            rows, warnings = parse_csv_report(text)
            fmt = "csv"
        else:
            rows, warnings = parse_text_or_pdf_report(text)
            fmt = "txt"

    result = ReportImportResult(source_file=src.name, format_detected=fmt, warnings=warnings)
    if not rows:
        return result

    archive_dir = Path(raw_dir) / "reports"
    archive_dir.mkdir(parents=True, exist_ok=True)
    archive_path = archive_dir / f"{digest[:10]}_{src.name}"
    if not archive_path.exists():
        archive_path.write_bytes(raw_bytes)

    conn = get_connection(db_path)
    affected_dates: list[str] = []
    try:
        # A report without a serial number cannot be attributed to an arbitrary
        # physical device, even when that device has been imported previously.
        conn.execute(
            """INSERT INTO devices (serial) VALUES (?)
               ON CONFLICT(serial) DO UPDATE SET last_imported_at = CURRENT_TIMESTAMP""",
            (device_serial,),
        )
        device_id = conn.execute(
            "SELECT id FROM devices WHERE serial = ?", (device_serial,)
        ).fetchone()[0]
        conn.execute(
            """
            INSERT OR IGNORE INTO imported_files (device_serial, relative_path, sha256, file_size, archived_path)
            VALUES (?, ?, ?, ?, ?)
            """,
            (device_serial, f"reports/{src.name}", digest, len(raw_bytes), str(archive_path)),
        )

        for row in rows:
            if isinstance(row, PeriodSummary):
                action = _store_period(conn, row, digest)
                if row.end_date:
                    result.sleep_dates.append(row.end_date)
            else:
                action = _store_night(conn, row, device_id, digest, src.name, fmt)
                if action != "skipped":
                    affected_dates.append(row.sleep_date)
                result.sleep_dates.append(row.sleep_date)
            if action == "imported":
                result.rows_imported += 1
            elif action == "updated":
                result.rows_updated += 1
            else:
                result.rows_skipped += 1

        rebuild_daily_summaries(conn, affected_dates)
        result.sleep_dates = sorted(set(result.sleep_dates))
        conn.execute(
            """
            INSERT INTO import_runs (
                source_type, source_path, sessions_added, sessions_updated, sessions_skipped, status, notes
            ) VALUES ('access_lite', ?, ?, ?, ?, 'ok', ?)
            """,
            (
                str(src),
                result.rows_imported,
                result.rows_updated,
                result.rows_skipped,
                f"Imported {fmt.upper()} report",
            ),
        )
        conn.commit()
    finally:
        conn.close()
    return result
