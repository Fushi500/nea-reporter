"""Standalone SEFAM Nea Auto / Reve Auto / S.Box SD card binary parser & SQLite importer.

Faithfully ported from oscar-sql (sefamDataParsing.cpp + sefam_loader.cpp).
See docs/sefam-format.md for the full binary specification.
"""

from __future__ import annotations

import configparser
import hashlib
import json
import math
import os
import re
import sqlite3
import struct
import zlib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np

from .schema import (
    DEFAULT_DB_PATH,
    DEFAULT_RAW_DIR,
    get_connection,
    init_db,
    rebuild_daily_summaries,
)

# Container constants (from oscar-sql sefamDataParsing.h)
OBFUSCATION_KEY = 0xBF
CHANNEL_HEADER_LEN = 71
LOG_HEADER_LEN = 38
RECORD_SECONDS = 10
RECORD_TRAILER_BYTES = 3
INVALID_SAMPLE = 0xFF
LOG_RECORD_LEN = 49

# Therapy settings constants
MASK_LEAK_MIN_LPM = 18
MASK_LEAK_MAX_LPM = 60
MODE_FIXED_PRESSURE = 0
MODE_AUTO_PRESSURE = 60
NO_PRESCRIBED_PRESSURE = 80
RAMP_MODE_INTELLIGENT = 0x04

# Log event codes
LOG_SETTINGS_CHANGE = 2
LOG_OBSTRUCTIVE_APNEA = 3
LOG_CENTRAL_APNEA = 4
LOG_OBSTRUCTIVE_HYPOP = 5
LOG_CENTRAL_HYPOPNEA = 6
LOG_SNORE = 7
LOG_FLOW_LIMITATION = 8
LOG_THERAPY_STOP = 9
LOG_DEVICE_LIMITS = 13

EVENT_CODE_MAP: dict[int, tuple[str, bool]] = {
    LOG_OBSTRUCTIVE_APNEA: ("OA", True),
    LOG_CENTRAL_APNEA: ("CA", True),
    LOG_OBSTRUCTIVE_HYPOP: ("OH", True),
    LOG_CENTRAL_HYPOPNEA: ("CH", True),
    LOG_SNORE: ("SNORE", False),
    LOG_FLOW_LIMITATION: ("FL", False),
}

# Signal processing constants
PRESSURE_SMOOTHING_SECONDS = 10
BLOWER_OFF_PRESSURE_CMH2O = 2.0
BLOWER_OFF_MIN_SECONDS = 10
LARGE_LEAK_THRESHOLD_LPM = 24.0

# Waveform blob storage constants
CHUNK_SECONDS = 600  # 10-minute chunks for instant zoomed reads
INT16_INVALID = -32768
WAVEFORM_GAIN = 0.1  # 0.1 cmH2O or 0.1 L/min resolution
ZLIB_LEVEL = 1  # ~3.5x faster than level 6 with near-identical ratio on smooth int16 waveforms
_XOR_TABLE = bytes(i ^ OBFUSCATION_KEY for i in range(256))
_LOG_UNPACK = struct.Struct("<IxxxxBBB38s")
_SHARED_POOL: ThreadPoolExecutor | None = None


def _get_worker_pool() -> ThreadPoolExecutor:
    global _SHARED_POOL
    if _SHARED_POOL is None:
        _SHARED_POOL = ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 4))
    return _SHARED_POOL


def fast_quantiles(arr: np.ndarray) -> tuple[float, float, float, float, float]:
    """Compute (min, median, mean, p95, max) in a single O(N log N) sort (exact linear p95)."""
    s = np.sort(arr)
    n = s.size
    mn = float(s[0])
    mx = float(s[n - 1])
    mid = n >> 1
    med = float(s[mid]) if (n & 1) else 0.5 * (float(s[mid - 1]) + float(s[mid]))
    pos95 = 0.95 * (n - 1)
    lo = int(pos95)
    frac = pos95 - lo
    p95 = float(s[lo]) + frac * (float(s[lo + 1]) - float(s[lo])) if lo + 1 < n else mx
    avg = float(s.mean(dtype=np.float64))
    return mn, med, avg, p95, mx

# S.Box unencrypted memory image archive constants
ARCHIVE_OFFSET = 0x1009B
ARCHIVE_RING_LENGTH = 0x160000
ARCHIVE_HEADER_LENGTH = 88
ARCHIVE_MINUTE_LENGTH = 6
ARCHIVE_MARKER = 0xFEA1

MODEL_RE = re.compile(r"^\d+[A-Za-z]$")
SERIAL_RE = re.compile(r"^\d+$")
HEX32_RE = re.compile(rb"^[0-9A-Fa-f]{32}$")


@dataclass
class FileHeader:
    serial: str
    local_start: datetime
    utc_epoch: int = 0
    length: int = LOG_HEADER_LEN
    format_version: int = 3


@dataclass
class ChannelSpec:
    name: str
    freq: int
    bits: int = 8
    min_val: int = 0
    max_val: int = 0
    unit: str = ""

    @property
    def record_bytes(self) -> int:
        return self.freq * RECORD_SECONDS * (self.bits // 8) + RECORD_TRAILER_BYTES


@dataclass
class LogRecord:
    utc_seconds: int
    code: int
    arg: int
    payload: bytes


@dataclass
class TherapySettings:
    valid: bool = False
    fixed_pressure: bool = False
    prescribed_pressure: float | None = None
    min_pressure: float | None = None
    max_pressure: float | None = None
    ramp_pressure: float | None = None
    ramp_minutes: int | None = None
    ramp_mode: str | None = None
    humidifier_level: int | None = None
    mask_leak: int | None = None
    comfort_level: int | None = None
    patient_circuit: int | None = None
    apnea_response_pressure: float | None = None
    candidate_heated_tube: int | None = None

    @property
    def mode_str(self) -> str:
        return "CPAP" if self.fixed_pressure else "APAP"


@dataclass
class ParsedSession:
    dir_name: str
    dir_path: Path
    header: FileHeader
    ini_start: datetime
    created_by: str
    firmware: str
    record_count: int
    channels: dict[str, ChannelSpec] = field(default_factory=dict)
    samples: dict[str, np.ndarray] = field(default_factory=dict)
    log_records: list[LogRecord] = field(default_factory=list)
    has_ahi: bool = True
    settings: TherapySettings = field(default_factory=TherapySettings)
    content_checksum: str = ""
    warnings: list[str] = field(default_factory=list)

    def channel_coverage(self) -> dict[str, dict[str, int]]:
        return {
            name: {
                "samples": arr.size,
                "seconds": arr.size // self.channels[name].freq,
                "valid": int(np.count_nonzero(arr != INVALID_SAMPLE)),
            }
            for name, arr in self.samples.items()
        }


@dataclass
class ImportSummary:
    device_serial: str
    model: str
    model_code: str
    firmware: str
    sessions_added: int = 0
    sessions_updated: int = 0
    sessions_skipped: int = 0
    warnings: list[str] = field(default_factory=list)
    sleep_dates: list[str] = field(default_factory=list)
    verified_dirs: set[str] = field(default_factory=set)


def xor_header(data: bytes) -> bytes:
    """XOR bytes with 0xBF (self-inverse). Apply to HEADER ONLY."""
    return data.translate(_XOR_TABLE)


def parse_header(decoded: bytes) -> FileHeader | None:
    """Parse a descrambled SEFAM file header (71-byte channel or 38-byte log variant)."""
    if len(decoded) < LOG_HEADER_LEN:
        return None
    if decoded[0:1] != b"#" or decoded[3:4] != b"/":
        return None
    ver_bytes = decoded[1:3]
    if not (ver_bytes[0:1].isdigit() and ver_bytes[1:2].isdigit()):
        return None
    fmt_ver = int(ver_bytes.decode("ascii"))

    serial_start = 4
    serial_len = 20
    stamp_start = serial_start + serial_len + 1
    stamp_len = 12

    if decoded[serial_start + serial_len : serial_start + serial_len + 1] != b"/":
        return None
    if len(decoded) < stamp_start + stamp_len + 1:
        return None
    if decoded[stamp_start + stamp_len : stamp_start + stamp_len + 1] != b"/":
        return None

    serial = decoded[serial_start : serial_start + serial_len].decode("latin1").strip()
    stamp_str = decoded[stamp_start : stamp_start + stamp_len].decode("latin1")
    try:
        local_start = datetime.strptime(stamp_str, "%y%m%d%H%M%S")
        if local_start.year < 2000:
            local_start = local_start.replace(year=local_start.year + 100)
    except ValueError:
        return None

    hex_start = stamp_start + stamp_len + 1
    hex_len = 32
    utc_epoch = 0
    hdr_len = LOG_HEADER_LEN

    if len(decoded) >= hex_start + hex_len + 1 and decoded[hex_start + hex_len : hex_start + hex_len + 1] == b"/":
        hex_part = decoded[hex_start : hex_start + hex_len]
        if HEX32_RE.match(hex_part):
            utc_epoch = int(hex_part[:16].decode("ascii"), 16)
            hdr_len = CHANNEL_HEADER_LEN

    return FileHeader(
        serial=serial,
        local_start=local_start,
        utc_epoch=utc_epoch,
        length=hdr_len,
        format_version=fmt_ver,
    )


def parse_ini(path: Path) -> tuple[dict[str, ChannelSpec], datetime | None, str, str]:
    """Parse plaintext DATA_nnn.INI manifest.

    Returns (channel_specs, start_datetime, created_by, firmware).
    """
    if not path.is_file():
        return {}, None, "", ""

    cp = configparser.ConfigParser(interpolation=None)
    cp.optionxform = str  # preserve case
    try:
        text = path.read_text(encoding="latin1", errors="replace")
        cp.read_string(text)
    except configparser.Error:
        return {}, None, "", ""

    created_by = cp.get("Create Info", "Created By", fallback="").strip()
    firmware = cp.get("Create Info", "Version", fallback="").strip()

    start_dt: datetime | None = None
    if cp.has_section("Start Record"):
        try:
            start_dt = datetime(
                cp.getint("Start Record", "Year"),
                cp.getint("Start Record", "Month"),
                cp.getint("Start Record", "Day"),
                cp.getint("Start Record", "Hour"),
                cp.getint("Start Record", "Min"),
                cp.getint("Start Record", "Sec"),
            )
        except (ValueError, configparser.NoOptionError):
            start_dt = None

    specs: dict[str, ChannelSpec] = {}
    i = 0
    while True:
        sec = f"Chan{i}"
        if not cp.has_section(sec):
            break
        name = cp.get(sec, "Name", fallback="").strip()
        if not name:
            break
        try:
            freq = cp.getint(sec, "Freq", fallback=0)
            bits = cp.getint(sec, "Bit", fallback=8)
            min_v = cp.getint(sec, "Min", fallback=0)
            max_v = cp.getint(sec, "Max", fallback=0)
            unit = cp.get(sec, "Unit", fallback="").strip()
        except ValueError:
            i += 1
            continue
        if freq > 0 and bits in (8, 16):
            specs[name] = ChannelSpec(name=name, freq=freq, bits=bits, min_val=min_v, max_val=max_v, unit=unit)
        i += 1

    return specs, start_dt, created_by, firmware


def read_channel(path: Path, spec: ChannelSpec) -> tuple[FileHeader | None, np.ndarray, int, list[str]]:
    """Read one SEFAM channel file, validating 10-second record checksums & sequence numbers.

    - Header is XORed with 0xBF; body is plaintext.
    - Checksum mismatch truncates cleanly at last good record.
    - Skipped sequence numbers are gap-filled with INVALID_SAMPLE (0xFF).
    """
    warnings: list[str] = []
    raw = path.read_bytes()
    head = xor_header(raw[:CHANNEL_HEADER_LEN])
    hdr = parse_header(head)
    if hdr is None:
        return None, np.empty(0, dtype=np.uint8), 0, [f"{path.name}: bad or missing #NN/ header"]

    payload = raw[hdr.length :]
    if len(payload) == 0:
        return hdr, np.empty(0, dtype=np.uint8), 0, warnings

    rec_len = spec.record_bytes
    if rec_len <= RECORD_TRAILER_BYTES:
        return hdr, np.empty(0, dtype=np.uint8), 0, [f"{path.name}: invalid record length {rec_len}"]

    if len(payload) % rec_len != 0:
        return (
            hdr,
            np.empty(0, dtype=np.uint8),
            0,
            [f"{path.name}: payload {len(payload)} is not a multiple of record size {rec_len}"],
        )

    total = len(payload) // rec_len
    sample_bytes = rec_len - RECORD_TRAILER_BYTES
    if spec.bits != 8:
        return hdr, np.empty(0, dtype=np.uint8), total, warnings

    # Vectorized checksum & sequence extraction for speed on 8-hour 10 Hz files (~3000 records)
    mat = np.frombuffer(payload, dtype=np.uint8).reshape(total, rec_len)
    data_part = mat[:, :sample_bytes]
    checksums = mat[:, sample_bytes]
    computed = (data_part.sum(axis=1, dtype=np.uint32) & 0xFF).astype(np.uint8)
    seqs = (mat[:, sample_bytes + 1].astype(np.uint16) << 8) | mat[:, sample_bytes + 2].astype(np.uint16)

    # Fast path: all checksums valid and sequences strictly 1..total (mod 65536)
    expected_seqs = ((np.arange(total, dtype=np.uint32) + 1) & 0xFFFF).astype(np.uint16)
    if np.array_equal(checksums, computed) and np.array_equal(seqs, expected_seqs):
        return hdr, data_part.reshape(-1).copy(), total, warnings

    # Slow path: handle checksum truncation and skipped-sequence gap fills exactly like oscar-sql
    chunks: list[np.ndarray] = []
    expected = 1
    records = 0
    for i in range(total):
        if checksums[i] != computed[i]:
            warnings.append(f"{path.name}: truncated at record {i}/{total} (checksum mismatch)")
            break
        seq = int(seqs[i])
        missing = (seq - expected) & 0xFFFF
        if missing > 0:
            if missing > (total - i):
                warnings.append(
                    f"{path.name}: truncated at record {i}/{total} (implausible sequence jump {expected}->{seq})"
                )
                break
            warnings.append(f"{path.name}: filled {missing} skipped record(s) before record {i}")
            chunks.append(np.full(missing * sample_bytes, INVALID_SAMPLE, dtype=np.uint8))
            records += missing
        chunks.append(data_part[i])
        records += 1
        expected = (seq + 1) & 0xFFFF

    if not chunks:
        return hdr, np.empty(0, dtype=np.uint8), 0, warnings
    return hdr, np.concatenate(chunks), records, warnings


def read_log(path: Path) -> tuple[FileHeader | None, list[LogRecord]]:
    """Read a DATA_nnn.LOG file (38-byte XOR-0xBF header + plaintext 49-byte records)."""
    if not path.is_file():
        return None, []
    return _decode_log(path.read_bytes())


def _decode_log(raw: bytes) -> tuple[FileHeader | None, list[LogRecord]]:
    hdr = parse_header(xor_header(raw[:CHANNEL_HEADER_LEN]))
    # A partial final record may be the only event in a recording still being written.
    if hdr is None or len(raw) == hdr.length or (len(raw) - hdr.length) % LOG_RECORD_LEN:
        return None, []
    mv = memoryview(raw)[hdr.length:]
    if mv[0] in (0, 0xFF) and raw.count(mv[0], hdr.length) == len(mv):
        return None, []
    records = [
        LogRecord(utc_seconds=utc_sec, code=code, arg=(arg_hi << 8) | arg_lo, payload=payload)
        for utc_sec, code, arg_hi, arg_lo, payload in _LOG_UNPACK.iter_unpack(mv)
    ]
    return hdr, records


def _same_recording(first: FileHeader, other: FileHeader) -> bool:
    # Compare device wall clock fields directly. Short LOG headers have no UTC field.
    return (
        first.serial == other.serial
        and first.local_start == other.local_start
        and (not first.utc_epoch or not other.utc_epoch or first.utc_epoch == other.utc_epoch)
    )


def decode_comfort_and_circuit(raw_byte: int) -> tuple[int, int]:
    """Decode packed byte 21: Comfort Control Plus (0..3+) and patient circuit (15 or 22 mm)."""
    level = (((raw_byte >> 6) & 0x03) + 1) if (raw_byte & 0x38) else 0
    circuit = 15 if (raw_byte & 0x01) else 22
    return level, circuit


def parse_settings(rec: LogRecord) -> TherapySettings | None:
    """Decode therapy settings from a .LOG code 2 record (never code 13)."""
    if rec.code != LOG_SETTINGS_CHANGE or len(rec.payload) < 6:
        return None

    p = rec.payload
    ramp_pressure = round(p[0] / 10.0, 1)
    patient_ramp = p[1]
    practitioner_ramp = p[2]
    ramp_mode_byte = p[3]
    is_iramp = bool(ramp_mode_byte & RAMP_MODE_INTELLIGENT)
    ramp_minutes = practitioner_ramp if is_iramp else patient_ramp
    max_pressure = round(p[4] / 10.0, 1)
    min_pressure = round(p[5] / 10.0, 1)

    fixed_pressure = False
    prescribed_pressure: float | None = None
    if len(p) > 6:
        mode = p[6]
        if mode == MODE_FIXED_PRESSURE:
            prescribed_raw = (rec.arg >> 8) & 0xFF
            if prescribed_raw != NO_PRESCRIBED_PRESSURE and prescribed_raw > 0:
                fixed_pressure = True
                prescribed_pressure = round(prescribed_raw / 10.0, 1)

    apnea_resp = round(p[8] / 10.0, 1) if len(p) > 8 and p[8] > 0 else None
    comfort_level: int | None = None
    patient_circuit: int | None = None
    if len(p) > 10:
        comfort_level, patient_circuit = decode_comfort_and_circuit(p[10])

    humidifier_level = int(p[11]) if len(p) > 11 else None
    candidate_heated_tube = int(p[12]) if len(p) > 12 else None

    mask_leak_raw = rec.arg & 0x7F
    mask_leak = mask_leak_raw if MASK_LEAK_MIN_LPM <= mask_leak_raw <= MASK_LEAK_MAX_LPM else None

    return TherapySettings(
        valid=True,
        fixed_pressure=fixed_pressure,
        prescribed_pressure=prescribed_pressure,
        min_pressure=min_pressure,
        max_pressure=max_pressure,
        ramp_pressure=ramp_pressure,
        ramp_minutes=ramp_minutes,
        ramp_mode="I.Ramp" if is_iramp else "T.Ramp",
        humidifier_level=humidifier_level,
        mask_leak=mask_leak,
        comfort_level=comfort_level,
        patient_circuit=patient_circuit,
        apnea_response_pressure=apnea_resp,
        candidate_heated_tube=candidate_heated_tube,
    )


def detect_model(created_by: str, model_code: str) -> tuple[str, str]:
    """Return (brand, display_model_name)."""
    key = re.sub(r"[._\s]+", "", created_by.strip().upper())
    if key == "NEAAUTO" or model_code == "1265R":
        return "Sefam", "Néa Auto"
    if key == "REVEAUTO" or model_code == "1279R":
        return "Sanrai", "Rêve Auto"
    if key == "SBOXAUTO" or model_code in ("1200R", "1263R"):
        return "Sefam", "S.Box Auto"
    return "Sefam", created_by.strip() or model_code or "SEFAM CPAP"


def find_serial_dir(root: Path) -> Path | None:
    """Locate <modelcode>/<serial> containing DATA_* folders from root, model, or serial path."""
    if not root.is_dir():
        return None

    def has_data_dirs(p: Path) -> bool:
        return any(c.is_dir() and c.name.upper().startswith("DATA_") for c in p.iterdir())

    if has_data_dirs(root):
        return root.resolve()

    for level1 in sorted(root.iterdir()):
        if not level1.is_dir():
            continue
        if MODEL_RE.match(level1.name):
            for level2 in sorted(level1.iterdir()):
                if level2.is_dir() and SERIAL_RE.match(level2.name) and has_data_dirs(level2):
                    return level2.resolve()
        if SERIAL_RE.match(level1.name) and has_data_dirs(level1):
            return level1.resolve()

    # Fallback recursive search up to depth 3 (helpful for dropped zip/folders)
    for ini_file in root.rglob("DATA_*.INI"):
        if ini_file.parent.name.upper().startswith("DATA_"):
            return ini_file.parent.parent.resolve()
    return None


def compute_sleep_date(local_start: datetime) -> str:
    """OSCAR sleep-day convention: clinical night boundary is 12:00 noon local time."""
    if local_start.hour < 12:
        return (local_start - timedelta(days=1)).strftime("%Y-%m-%d")
    return local_start.strftime("%Y-%m-%d")


def moving_average_valid(values: np.ndarray, valid: np.ndarray, window: int) -> np.ndarray:
    """Centered moving average over valid samples only (preserves NaN at invalid positions)."""
    n = len(values)
    if n == 0:
        return np.empty(0, dtype=np.float32)
    window = max(1, window)
    if window % 2 == 0:
        window += 1
    half = window // 2

    clean = np.where(valid, values.astype(np.float64), 0.0)
    mask = valid.astype(np.float64)

    csum = np.concatenate(([0.0], np.cumsum(clean)))
    ccnt = np.concatenate(([0.0], np.cumsum(mask)))

    idx = np.arange(n)
    lo = np.maximum(0, idx - half)
    hi = np.minimum(n, idx + half + 1)

    sums = csum[hi] - csum[lo]
    cnts = ccnt[hi] - ccnt[lo]
    out = np.full(n, np.nan, dtype=np.float32)
    ok = valid & (cnts > 0)
    out[ok] = (sums[ok] / cnts[ok]).astype(np.float32)
    return out


def find_blower_off_spans(pre_raw: np.ndarray, freq: int) -> list[tuple[int, int]]:
    """Find [start_ms, end_ms) spans where blower is stopped (PRE < 2.0 cmH2O or 0xFF for >= 10s)."""
    if freq <= 0 or pre_raw.size == 0:
        return []
    threshold_raw = int(round(BLOWER_OFF_PRESSURE_CMH2O * 10.0))
    min_samples = BLOWER_OFF_MIN_SECONDS * freq
    ms_per_sample = 1000 // freq

    stopped = (pre_raw == INVALID_SAMPLE) | (pre_raw < threshold_raw)
    if not np.any(stopped):
        return []

    padded = np.concatenate(([False], stopped, [False]))
    diff = np.diff(padded.astype(np.int8))
    starts = np.where(diff == 1)[0]
    ends = np.where(diff == -1)[0]

    spans: list[tuple[int, int]] = []
    for s, e in zip(starts, ends):
        if (e - s) >= min_samples:
            spans.append((int(s) * ms_per_sample, int(e) * ms_per_sample))
    return spans


def apply_blower_off_mask(valid: np.ndarray, spans_ms: list[tuple[int, int]], rate_ms: int) -> np.ndarray:
    """Clear validity flags inside blower-off spans."""
    if rate_ms <= 0 or not spans_ms:
        return valid
    out = valid.copy()
    n = len(out)
    for start_ms, end_ms in spans_ms:
        lo = max(0, start_ms // rate_ms)
        hi = min(n, (end_ms + rate_ms - 1) // rate_ms)
        if lo < hi:
            out[lo:hi] = False
    return out


def build_mask_slices(start_ms: int, end_ms: int, off_spans: list[tuple[int, int]]) -> list[tuple[int, int, int]]:
    """Build list of (slice_start_ms, slice_end_ms, status) where 1=MaskOn, 0=MaskOff."""
    if not off_spans:
        return [(start_ms, end_ms, 1)]
    slices: list[tuple[int, int, int]] = []
    cursor = start_ms
    for off_s, off_e in off_spans:
        s = max(start_ms, min(end_ms, start_ms + off_s))
        e = max(start_ms, min(end_ms, start_ms + off_e))
        if s > cursor:
            slices.append((cursor, s, 1))
        if e > s:
            slices.append((s, e, 0))
        cursor = max(cursor, e)
    if cursor < end_ms:
        slices.append((cursor, end_ms, 1))
    return slices


def compute_breath_metrics(
    patient_flow: np.ndarray,
    flow_freq: int,
    det_raw: np.ndarray | None,
) -> tuple[float | None, float | None, float | None]:
    """Vectorized O(N) estimation of median Respiratory Rate (bpm), Tidal Volume (mL), and Minute Vent (L/min)."""
    n = patient_flow.size
    if flow_freq <= 0 or n < flow_freq * 10:
        return None, None, None

    valid = np.isfinite(patient_flow)
    all_valid = bool(valid.all())
    if det_raw is not None and det_raw.size == n:
        insp = ((det_raw & 0x20) != 0) & (det_raw != INVALID_SAMPLE)
        if not all_valid:
            insp &= valid
    else:
        insp = patient_flow > 2.5
        if not all_valid:
            insp &= valid

    # Fast transition edge detection without allocating a padded copy + diff array
    transitions = insp[1:] != insp[:-1]
    edges = np.flatnonzero(transitions) + 1
    if insp[0]:
        edges = np.concatenate(([0], edges))
    if insp[-1]:
        edges = np.concatenate((edges, [n]))
    if edges.size < 10:
        return None, None, None

    starts = edges[0::2]
    ends = edges[1::2]
    if starts.size < 5:
        return None, None, None

    dt = 1.0 / flow_freq
    s0 = starts[:-1]
    e0 = ends[:-1]
    s1 = starts[1:]

    breath_dur = (s1 - s0) * dt
    insp_dur = (e0 - s0) * dt

    # Prefix sums for O(1) per-breath integration across all ~6,000 breaths at once
    if all_valid:
        pos_flow = np.maximum(patient_flow, 0.0)
    else:
        pos_flow = np.where(valid & (patient_flow > 0.0), patient_flow, np.float32(0.0))

    csum_pos = np.empty(n + 1, dtype=np.float64)
    csum_pos[0] = 0.0
    np.cumsum(pos_flow, dtype=np.float64, out=csum_pos[1:])
    tv_ml = (csum_pos[e0] - csum_pos[s0]) * (dt * (1000.0 / 60.0))

    keep = (
        (breath_dur >= 1.5)
        & (breath_dur <= 12.0)
        & (insp_dur >= 0.3)
        & (tv_ml >= 80.0)
        & (tv_ml <= 2500.0)
    )
    if not all_valid:
        csum_bad = np.empty(n + 1, dtype=np.int32)
        csum_bad[0] = 0
        np.cumsum(~valid, dtype=np.int32, out=csum_bad[1:])
        keep &= (csum_bad[e0] - csum_bad[s0]) == 0

    if int(np.count_nonzero(keep)) < 5:
        return None, None, None

    rr_valid = 60.0 / breath_dur[keep]
    tv_valid = tv_ml[keep]
    mv_valid = (tv_valid * 0.001) * rr_valid
    return (
        round(float(np.median(rr_valid)), 1),
        round(float(np.median(tv_valid)), 0),
        round(float(np.median(mv_valid)), 2),
    )


def pack_float_to_int16(arr: np.ndarray, gain: float = WAVEFORM_GAIN) -> np.ndarray:
    """Quantize float array into int16 with INT16_INVALID sentinel for NaN."""
    inv_gain = 1.0 / gain
    finite = np.isfinite(arr)
    if np.all(finite):
        return np.clip(np.rint(arr * inv_gain), INT16_INVALID + 1, 32767).astype(np.int16)
    out = np.full(arr.shape, INT16_INVALID, dtype=np.int16)
    if np.any(finite):
        scaled = np.clip(np.rint(arr[finite] * inv_gain), INT16_INVALID + 1, 32767)
        out[finite] = scaled.astype(np.int16)
    return out


def build_overview_1s_from_int16(quantized: np.ndarray, freq_hz: int) -> tuple[bytes, int]:
    """Compute 1-second [min, max, avg] int16 triplets directly from quantized int16 samples."""
    if freq_hz <= 0 or quantized.size == 0:
        return b"", 0
    n_secs = math.ceil(quantized.size / freq_hz)
    pad = n_secs * freq_hz - quantized.size
    if pad > 0:
        padded = np.empty(n_secs * freq_hz, dtype=np.int16)
        padded[: quantized.size] = quantized
        padded[quantized.size :] = INT16_INVALID
    else:
        padded = quantized

    if freq_hz == 1:
        triplets = np.repeat(padded[:, np.newaxis], 3, axis=1)
        return zlib.compress(triplets.astype("<i2", copy=False).tobytes(), level=ZLIB_LEVEL), n_secs

    reshaped = padded.reshape(n_secs, freq_hz)
    valid = reshaped != INT16_INVALID
    counts = valid.sum(axis=1, dtype=np.int32)
    has_any = counts > 0

    triplets = np.full((n_secs, 3), INT16_INVALID, dtype=np.int16)
    if np.all(counts == freq_hz):
        # Fast path: zero NaNs in entire night — pure int16 C reductions
        triplets[:, 0] = reshaped.min(axis=1)
        triplets[:, 1] = reshaped.max(axis=1)
        triplets[:, 2] = np.rint(reshaped.sum(axis=1, dtype=np.int32) / freq_hz).astype(np.int16)
    elif np.any(has_any):
        r_ok = reshaped[has_any]
        v_ok = valid[has_any]
        c_ok = counts[has_any]
        triplets[has_any, 0] = np.where(v_ok, r_ok, np.int16(32767)).min(axis=1)
        triplets[has_any, 1] = np.where(v_ok, r_ok, np.int16(-32767)).max(axis=1)
        sums = np.where(v_ok, r_ok, np.int16(0)).sum(axis=1, dtype=np.int32)
        triplets[has_any, 2] = np.rint(sums / c_ok).astype(np.int16)

    return zlib.compress(triplets.astype("<i2", copy=False).tobytes(), level=ZLIB_LEVEL), n_secs


def build_overview_1s(arr: np.ndarray, freq_hz: int, gain: float = WAVEFORM_GAIN) -> tuple[bytes, int]:
    """Compute 1-second [min, max, avg] int16 triplets, zlib-compressed."""
    if freq_hz <= 0 or arr.size == 0:
        return b"", 0
    quantized = pack_float_to_int16(arr, gain)
    return build_overview_1s_from_int16(quantized, freq_hz)


def prepare_channel_waveform_rows(
    channel: str,
    values: np.ndarray,
    freq_hz: int,
    start_ms: int,
    gain: float = WAVEFORM_GAIN,
) -> list[tuple[str, str, int, int, int, float, int, float, str, bytes]]:
    """Quantize and zlib-compress raw 10-min chunks + 1 Hz overview off the SQLite thread."""
    if values.size == 0 or freq_hz <= 0:
        return []

    quantized = pack_float_to_int16(values, gain)
    samples_per_chunk = CHUNK_SECONDS * freq_hz
    ms_per_sample = 1000.0 / freq_hz

    rows: list[tuple[str, str, int, int, int, float, int, float, str, bytes]] = []
    chunk_idx = 0
    q_le = quantized.astype("<i2", copy=False)
    for offset in range(0, q_le.size, samples_per_chunk):
        seg = q_le[offset : offset + samples_per_chunk]
        c_start = int(round(start_ms + offset * ms_per_sample))
        c_end = int(round(start_ms + (offset + seg.size) * ms_per_sample))
        blob = zlib.compress(seg.tobytes(), level=ZLIB_LEVEL)
        rows.append(
            (
                channel,
                "raw",
                chunk_idx,
                c_start,
                c_end,
                float(freq_hz),
                int(seg.size),
                gain,
                "zlib_i16le",
                blob,
            )
        )
        chunk_idx += 1

    ov_blob, n_secs = build_overview_1s_from_int16(quantized, freq_hz)
    if n_secs > 0:
        rows.append(
            (
                channel,
                "overview_1s",
                0,
                start_ms,
                start_ms + n_secs * 1000,
                1.0,
                n_secs,
                gain,
                "zlib_i16le_minmaxavg",
                ov_blob,
            )
        )
    return rows


def store_channel_waveforms(
    conn: sqlite3.Connection,
    session_db_id: int,
    channel: str,
    values: np.ndarray,
    freq_hz: int,
    start_ms: int,
    gain: float = WAVEFORM_GAIN,
) -> None:
    """Write chunked raw int16 blobs (10-min chunks) + 1 Hz min/max/avg overview blob."""
    rows = prepare_channel_waveform_rows(channel, values, freq_hz, start_ms, gain)
    if rows:
        conn.executemany(
            """
            INSERT INTO waveform_chunks (
                session_id, channel, resolution, chunk_index,
                start_ms, end_ms, sample_rate_hz, sample_count, gain, encoding, data_blob
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [(session_db_id, *r) for r in rows],
        )


def parse_session_dir(dir_path: Path) -> tuple[ParsedSession | None, str | None]:
    """Decode a single DATA_nnn directory."""
    dir_name = dir_path.name
    # Handle case-insensitive filenames on macOS/Linux
    files_by_upper = {p.name.upper(): p for p in dir_path.iterdir() if p.is_file()}
    ini_path = files_by_upper.get(f"{dir_name.upper()}.INI")
    if ini_path is None:
        return None, f"{dir_name}: missing .INI"

    specs, ini_start, created_by, firmware = parse_ini(ini_path)
    if not specs:
        return None, f"{dir_name}: empty or invalid .INI"

    header: FileHeader | None = None
    samples: dict[str, np.ndarray] = {}
    record_count = 0
    warnings: list[str] = []
    hasher = hashlib.sha256()
    hasher.update(ini_path.read_bytes())

    for chan_name in sorted(specs.keys()):
        spec = specs[chan_name]
        chan_path = files_by_upper.get(f"{dir_name.upper()}.{chan_name.upper()}")
        if chan_path is None:
            continue
        hasher.update(chan_path.name.upper().encode("ascii"))
        hasher.update(str(chan_path.stat().st_size).encode("ascii"))
        hdr, arr, recs, chan_warnings = read_channel(chan_path, spec)
        warnings.extend(chan_warnings)
        if hdr is not None and arr.size > 0:
            if header is not None and not _same_recording(header, hdr):
                return None, f"{dir_name}: mismatched recording headers in {chan_path.name}. Skipped."
            if header is None or not header.utc_epoch:
                header = hdr
            samples[chan_name] = arr
            record_count = max(record_count, recs)
            hasher.update(arr[:256].tobytes())
            hasher.update(arr[-256:].tobytes())

    if header is None:
        return None, f"{dir_name}: no populated channels (stub directory)"
    if ini_start is not None and ini_start != header.local_start:
        return None, f"{dir_name}: .INI and channel start times differ. Skipped."

    log_records: list[LogRecord] = []
    log_path = files_by_upper.get(f"{dir_name.upper()}.LOG")
    log_issue = "missing .LOG"
    if log_path is not None:
        raw_log = log_path.read_bytes()
        hasher.update(raw_log)
        log_header, records = _decode_log(raw_log)
        if log_header is None:
            log_issue = "empty, truncated or invalid .LOG"
        elif not _same_recording(header, log_header):
            log_issue = ".LOG header belongs to another device or recording"
        else:
            log_records = records
            log_issue = "missing session UTC timestamp"
    has_ahi = bool(header.utc_epoch and log_records)
    if not has_ahi:
        warnings.append(f"{dir_name}: {log_issue}. AHI unavailable.")

    settings = TherapySettings()
    for rec in log_records:
        if rec.code == LOG_SETTINGS_CHANGE:
            parsed = parse_settings(rec)
            if parsed is not None:
                settings = parsed
                break

    return (
        ParsedSession(
            dir_name=dir_name,
            dir_path=dir_path,
            header=header,
            ini_start=ini_start or header.local_start,
            created_by=created_by,
            firmware=firmware,
            record_count=record_count,
            channels=specs,
            samples=samples,
            log_records=log_records,
            has_ahi=has_ahi,
            settings=settings,
            content_checksum=hasher.hexdigest(),
            warnings=warnings,
        ),
        None,
    )


def archive_raw_tree(
    serial_dir: Path,
    model_code: str,
    raw_root: Path,
    conn: sqlite3.Connection,
    serial: str,
    accepted_dirs: set[Path] | None = None,
) -> None:
    """Archive accepted recordings, preserving each revision of a reused card slot."""
    suffix = serial.removeprefix(model_code)
    # Loose files selected in a browser arrive under a temporary directory.
    folder = suffix if suffix.isdigit() else serial_dir.name
    dst_serial = raw_root / (model_code or "1265R") / folder
    if serial_dir.resolve() == dst_serial.resolve():
        return

    groups: list[list[Path]] = []
    for path in serial_dir.iterdir():
        if path.is_file():
            groups.append([path])  # Include device-level RAM and BKP files.
        elif path.is_dir() and path.name.upper().startswith("DATA_"):
            if accepted_dirs is None or path in accepted_dirs:
                groups.append(sorted(p for p in path.rglob("*") if p.is_file()))

    def _archive_group(paths: list[Path]) -> list[tuple[str, str, str, int, str]]:
        # Keep each DATA_nnn snapshot independently replayable, including unchanged siblings.
        files = []
        changed = False
        for path in paths:
            rel = path.relative_to(serial_dir)
            data = path.read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            files.append((rel, data, digest))
            original = dst_serial / rel
            if not changed and original.exists() and original.read_bytes() != data:
                changed = True

        base = dst_serial
        if changed:
            manifest = json.dumps([(str(rel), digest) for rel, _, digest in files])
            base = dst_serial / ".versions" / hashlib.sha256(manifest.encode()).hexdigest()

        rows = []
        for rel, data, digest in files:
            dst = base / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            if not dst.exists():
                with dst.open("xb") as out:
                    out.write(data)
            elif changed and dst.read_bytes() != data:
                raise ValueError(f"Archive conflict for {rel}. Existing files were kept.")
            rows.append((serial, str(rel), digest, len(data), str(dst)))
        return rows

    file_rows = [row for group in _get_worker_pool().map(_archive_group, groups) for row in group]

    conn.executemany(
        """
        INSERT OR IGNORE INTO imported_files (
            device_serial, relative_path, sha256, file_size, archived_path
        ) VALUES (?, ?, ?, ?, ?)
        """,
        file_rows,
    )


def _compute_session_payload(
    sess: ParsedSession,
    effective_settings: TherapySettings,
    device_id: int,
    source_type: str,
    session_key: str,
    start_ms: int,
    end_ms: int,
    span_sec: float,
    sleep_date: str,
) -> dict[str, Any]:
    """Run all NumPy signal processing and zlib waveform compression (GIL-free, thread-safe)."""
    pre_spec = sess.channels.get("PRE")
    lk_spec = sess.channels.get("LK")
    flw_spec = sess.channels.get("FLW")
    pre_raw = sess.samples.get("PRE")
    lk_raw = sess.samples.get("LK")
    flw_raw = sess.samples.get("FLW")
    det_raw = sess.samples.get("DET")

    off_spans = (
        find_blower_off_spans(pre_raw, pre_spec.freq)
        if (pre_raw is not None and pre_spec is not None)
        else []
    )
    slices = build_mask_slices(start_ms, end_ms, off_spans)
    usage_ms = sum((e - s) for s, e, st in slices if st == 1)
    usage_sec = usage_ms / 1000.0
    usage_hours = usage_sec / 3600.0

    # Pressure
    mask_pressure = np.empty(0, dtype=np.float32)
    therapy_pressure = np.empty(0, dtype=np.float32)
    p_min = p_med = p_avg = p_p95 = p_max = None
    epap_med = epap_p95 = ipap_med = ipap_p95 = None

    if pre_raw is not None and pre_spec is not None and pre_spec.freq > 0:
        p_valid = pre_raw != INVALID_SAMPLE
        p_valid = apply_blower_off_mask(p_valid, off_spans, 1000 // pre_spec.freq)
        mask_pressure = np.where(p_valid, pre_raw.astype(np.float32) * 0.1, np.nan)
        therapy_pressure = moving_average_valid(
            mask_pressure, p_valid, pre_spec.freq * PRESSURE_SMOOTHING_SECONDS
        )
        valid_tp = therapy_pressure[np.isfinite(therapy_pressure)]
        if valid_tp.size > 0:
            _mn, _md, _av, _p95, _mx = fast_quantiles(valid_tp)
            p_min, p_med, p_avg, p_p95, p_max = (
                round(_mn, 2),
                round(_md, 2),
                round(_av, 2),
                round(_p95, 2),
                round(_mx, 2),
            )

        if det_raw is not None and flw_spec is not None and flw_spec.freq > 0:
            det_idx = (np.arange(pre_raw.size, dtype=np.int64) * flw_spec.freq) // pre_spec.freq
            det_idx = np.clip(det_idx, 0, det_raw.size - 1)
            det_at_pre = det_raw[det_idx]
            insp_mask = p_valid & (det_at_pre != INVALID_SAMPLE) & ((det_at_pre & 0x20) != 0)
            exp_mask = p_valid & (det_at_pre != INVALID_SAMPLE) & ((det_at_pre & 0x20) == 0)
            if np.count_nonzero(insp_mask) > 10:
                _, _imd, _, _ip95, _ = fast_quantiles(mask_pressure[insp_mask])
                ipap_med, ipap_p95 = round(_imd, 2), round(_ip95, 2)
            if np.count_nonzero(exp_mask) > 10:
                _, _emd, _, _ep95, _ = fast_quantiles(mask_pressure[exp_mask])
                epap_med, epap_p95 = round(_emd, 2), round(_ep95, 2)

    # Leak (total & unintentional)
    leak_total = np.empty(0, dtype=np.float32)
    leak_unint = np.empty(0, dtype=np.float32)
    lt_med = lt_p95 = lt_max = None
    lu_med = lu_p95 = lu_max = None
    large_leak_sec = 0.0
    large_leak_pct = 0.0

    if lk_raw is not None and lk_spec is not None and lk_spec.freq > 0:
        lk_valid = lk_raw != INVALID_SAMPLE
        lk_valid = apply_blower_off_mask(lk_valid, off_spans, 1000 // lk_spec.freq)
        leak_total = np.where(lk_valid, lk_raw.astype(np.float32) * 0.6, np.nan)
        valid_lt = leak_total[np.isfinite(leak_total)]
        if valid_lt.size > 0:
            _, _ltmd, _, _ltp95, _ltmx = fast_quantiles(valid_lt)
            lt_med, lt_p95, lt_max = round(_ltmd, 2), round(_ltp95, 2), round(_ltmx, 2)

        if therapy_pressure.size > 0 and pre_spec is not None:
            p_idx = (np.arange(lk_raw.size, dtype=np.int64) * pre_spec.freq) // lk_spec.freq
            p_idx = np.clip(p_idx, 0, therapy_pressure.size - 1)
            p_at_lk = therapy_pressure[p_idx]
            both_ok = np.isfinite(leak_total) & np.isfinite(p_at_lk) & (p_at_lk > 0.5)
            if effective_settings.mask_leak is not None:
                l12 = float(effective_settings.mask_leak)
            elif np.count_nonzero(both_ok) > 30:
                ratios = leak_total[both_ok] / np.sqrt(p_at_lk[both_ok] / 12.0)
                l12 = float(np.percentile(ratios, 5))
            else:
                l12 = 34.0
            vent_est = l12 * np.sqrt(np.maximum(p_at_lk, 0.0) / 12.0)
            leak_unint = np.where(both_ok, np.maximum(0.0, leak_total - vent_est), np.nan).astype(
                np.float32
            )
            valid_lu = leak_unint[np.isfinite(leak_unint)]
            if valid_lu.size > 0:
                _, _lumd, _, _lup95, _lumx = fast_quantiles(valid_lu)
                lu_med, lu_p95, lu_max = round(_lumd, 2), round(_lup95, 2), round(_lumx, 2)
                large_leak_sec = float(np.count_nonzero(valid_lu > LARGE_LEAK_THRESHOLD_LPM)) / lk_spec.freq
                large_leak_pct = (large_leak_sec / usage_sec * 100.0) if usage_sec > 0 else 0.0

    # Flow
    patient_flow = np.empty(0, dtype=np.float32)
    rr_med = tv_med = mv_med = None
    if (
        flw_raw is not None
        and flw_spec is not None
        and flw_spec.freq > 0
        and lk_raw is not None
        and lk_spec is not None
        and lk_spec.freq > 0
    ):
        flw_gain = (flw_spec.max_val - flw_spec.min_val) / 255.0
        flw_zero = -flw_spec.min_val / flw_gain
        lk_idx = (np.arange(flw_raw.size, dtype=np.int64) * lk_spec.freq) // flw_spec.freq
        in_bounds = lk_idx < lk_raw.size
        lk_idx_clipped = np.clip(lk_idx, 0, max(lk_raw.size - 1, 0))
        lk_at_flw = lk_raw[lk_idx_clipped]

        flw_valid = (flw_raw != INVALID_SAMPLE) & in_bounds & (lk_at_flw != INVALID_SAMPLE)
        flw_valid = apply_blower_off_mask(flw_valid, off_spans, 1000 // flw_spec.freq)

        total_flow = (flw_raw.astype(np.float32) - flw_zero) * flw_gain
        leak_flow = lk_at_flw.astype(np.float32) * 0.6
        patient_flow = np.where(flw_valid, total_flow - leak_flow, np.nan).astype(np.float32)

        rr_med, tv_med, mv_med = compute_breath_metrics(patient_flow, flw_spec.freq, det_raw)

    # .LOG events
    events_to_insert: list[tuple[int, str, int, int, float, int]] = []
    counts = {"OA": 0, "CA": 0, "OH": 0, "CH": 0, "SNORE": 0, "FL": 0}
    if sess.log_records and sess.header.utc_epoch:
        max_off_ms = end_ms - start_ms
        for rec in sess.log_records:
            ev_meta = EVENT_CODE_MAP.get(rec.code)
            if ev_meta is None:
                continue
            offset_ms = (rec.utc_seconds - sess.header.utc_epoch) * 1000
            if offset_ms < 0 or offset_ms > max_off_ms:
                continue
            ev_type, counts_ahi = ev_meta
            dur_sec = (rec.arg / 10.0) if rec.code in (LOG_OBSTRUCTIVE_APNEA, LOG_CENTRAL_APNEA) else 0.0
            ev_end = start_ms + offset_ms
            ev_start = ev_end - int(round(dur_sec * 1000))
            counts[ev_type] += 1
            events_to_insert.append(
                (rec.code, ev_type, ev_start, ev_end, round(dur_sec, 1), 1 if counts_ahi else 0)
            )

    oa, ca, oh, ch = counts["OA"], counts["CA"], counts["OH"], counts["CH"]
    snore, fl = counts["SNORE"], counts["FL"]
    hyp = oh + ch
    if usage_hours > 0:
        ahi = (oa + ca + oh + ch) / usage_hours
        ahi_no_ch = (oa + ca + oh) / usage_hours
        oahi = (oa + oh) / usage_hours
        cahi = (ca + ch) / usage_hours
        oa_idx = oa / usage_hours
        ca_idx = ca / usage_hours
        h_idx = hyp / usage_hours
        snore_idx = snore / usage_hours
        fl_idx = fl / usage_hours
    else:
        ahi = ahi_no_ch = oahi = cahi = oa_idx = ca_idx = h_idx = snore_idx = fl_idx = 0.0

    # Pre-compress all waveform chunks & 1 Hz overviews in parallel worker thread
    wf_rows: list[tuple[str, str, int, int, int, float, int, float, str, bytes]] = []
    if patient_flow.size > 0 and flw_spec is not None:
        wf_rows.extend(prepare_channel_waveform_rows("flow", patient_flow, flw_spec.freq, start_ms))
    if mask_pressure.size > 0 and pre_spec is not None:
        wf_rows.extend(prepare_channel_waveform_rows("mask_pressure", mask_pressure, pre_spec.freq, start_ms))
        wf_rows.extend(
            prepare_channel_waveform_rows("therapy_pressure", therapy_pressure, pre_spec.freq, start_ms)
        )
    if leak_total.size > 0 and lk_spec is not None:
        wf_rows.extend(prepare_channel_waveform_rows("leak_total", leak_total, lk_spec.freq, start_ms))
    if leak_unint.size > 0 and lk_spec is not None:
        wf_rows.extend(prepare_channel_waveform_rows("leak_unintentional", leak_unint, lk_spec.freq, start_ms))

    session_params = (
        device_id,
        session_key,
        source_type,
        sess.dir_name,
        sleep_date,
        start_ms,
        end_ms,
        sess.header.utc_epoch or None,
        span_sec,
        usage_sec,
        1 if (patient_flow.size > 0 or mask_pressure.size > 0) else 0,
        sess.content_checksum,
        oa,
        ca,
        oh,
        ch,
        hyp,
        snore,
        fl,
        round(ahi, 3),
        round(ahi_no_ch, 3),
        round(oahi, 3),
        round(cahi, 3),
        round(oa_idx, 3),
        round(ca_idx, 3),
        round(h_idx, 3),
        round(snore_idx, 3),
        round(fl_idx, 3),
        p_min,
        p_med,
        p_avg,
        p_p95,
        p_max,
        epap_med,
        epap_p95,
        ipap_med,
        ipap_p95,
        lt_med,
        lt_p95,
        lt_max,
        lu_med,
        lu_p95,
        lu_max,
        round(large_leak_sec, 1),
        round(large_leak_pct, 2),
        rr_med,
        tv_med,
        mv_med,
        effective_settings.mode_str if effective_settings.valid else None,
        effective_settings.prescribed_pressure,
        effective_settings.min_pressure,
        effective_settings.max_pressure,
        effective_settings.ramp_minutes,
        effective_settings.ramp_pressure,
        effective_settings.ramp_mode,
        effective_settings.comfort_level,
        effective_settings.humidifier_level,
        effective_settings.mask_leak,
        effective_settings.patient_circuit,
        json.dumps(
            {
                "format_version": sess.header.format_version,
                "created_by": sess.created_by,
                "firmware": sess.firmware,
                "record_count": sess.record_count,
                "channel_coverage": sess.channel_coverage(),
                "log_record_count": len(sess.log_records),
                "has_ahi": sess.has_ahi,
                "apnea_response_pressure": effective_settings.apnea_response_pressure,
                "candidate_heated_tube": effective_settings.candidate_heated_tube,
            }
        ),
    )
    return {
        "sleep_date": sleep_date,
        "session_params": session_params,
        "slices": slices,
        "events": events_to_insert,
        "wf_rows": wf_rows,
    }


def _downgrade_reason(
    conn: sqlite3.Connection, previous: sqlite3.Row, metadata: dict, session: ParsedSession
) -> str | None:
    """A later copy of a recording can still be partial, especially on a mounted card."""
    span = session.record_count * RECORD_SECONDS
    if span < previous["span_seconds"]:
        return "shorter recording"
    if not session.has_ahi and metadata.get("has_ahi", True):
        return "missing or invalid event log"
    if len(session.log_records) < metadata.get("log_record_count", 0):
        return "shorter event log"
    if previous["event_count"] > sum(
        rec.code in EVENT_CODE_MAP and 0 <= rec.utc_seconds - session.header.utc_epoch <= span
        for rec in session.log_records
    ):
        return "fewer recorded events"

    prior = metadata.get("channel_coverage")
    if prior is None:
        # Older databases have no source inventory. Recover it from stored raw signal chunks.
        prior = {}
        channels = {"flow": "FLW", "mask_pressure": "PRE", "leak_total": "LK"}
        for row in conn.execute(
            """
            SELECT channel, SUM(sample_count) AS samples,
                   (MAX(end_ms) - MIN(start_ms)) / 1000 AS seconds
            FROM waveform_chunks WHERE session_id = ? AND resolution = 'raw'
            GROUP BY channel
            """,
            (previous["id"],),
        ):
            if row["channel"] in channels:
                prior[channels[row["channel"]]] = row
        if previous["epap_median"] is not None and "DET" not in session.samples:
            return "missing DET channel"
    current = session.channel_coverage()
    for channel, old in prior.items():
        if channel not in current:
            return f"missing {channel} channel"
        if any(current[channel][key] < old[key] for key in ("samples", "seconds")):
            return f"shorter {channel} channel"
        if "valid" in old.keys() and current[channel]["valid"] < old["valid"]:
            return f"fewer valid {channel} samples"
    return None


def import_sefam_directory(
    source_path: Path | str,
    db_path: Path | str = DEFAULT_DB_PATH,
    raw_dir: Path | str = DEFAULT_RAW_DIR,
    source_type: str = "sd_card",
    archive_raw: bool = True,
) -> ImportSummary:
    """Import an entire SEFAM SD card / folder dump into nea.sqlite."""
    init_db(db_path)
    src = Path(source_path)
    serial_dir = find_serial_dir(src)
    if serial_dir is None:
        raise FileNotFoundError(
            f"No SEFAM SD card layout (<model>/<serial>/DATA_nnn/) found beneath {src}"
        )

    parent_name = serial_dir.parent.name
    model_code = parent_name if MODEL_RE.match(parent_name) else "1265R"

    # Discover and chronologically sort DATA_* directories by .INI start time
    data_dirs = [p for p in serial_dir.iterdir() if p.is_dir() and p.name.upper().startswith("DATA_")]
    sort_keys: list[tuple[float, int, str, Path]] = []
    for d in data_dirs:
        files_upper = {p.name.upper(): p for p in d.iterdir() if p.is_file()}
        ini_p = files_upper.get(f"{d.name.upper()}.INI")
        start_dt: datetime | None = None
        if ini_p:
            _, start_dt, _, _ = parse_ini(ini_p)
        try:
            num = int(d.name.split("_")[-1])
        except ValueError:
            num = -1
        sort_keys.append((start_dt.timestamp() if start_dt else 0.0, num, d.name, d))
    sort_keys.sort(key=lambda x: (x[0], x[1], x[2]))

    ordered_dirs = [d_path for _, _, _, d_path in sort_keys]
    if len(ordered_dirs) > 1:
        dir_results = list(_get_worker_pool().map(parse_session_dir, ordered_dirs))
    else:
        dir_results = [parse_session_dir(d_path) for d_path in ordered_dirs]

    parsed_sessions: list[ParsedSession] = []
    warnings: list[str] = []
    for sess, err in dir_results:
        if err:
            warnings.append(err)
            continue
        assert sess is not None
        parsed_sessions.append(sess)
        warnings.extend(sess.warnings)

    if not parsed_sessions:
        raise ValueError("No readable SEFAM sessions were present. " + " ".join(warnings[:3]))

    first_sess = parsed_sessions[0]
    brand, model_name = detect_model(first_sess.created_by, model_code)
    device_serial = first_sess.header.serial or f"{model_code}{serial_dir.name}"
    firmware = first_sess.firmware

    summary = ImportSummary(
        device_serial=device_serial,
        model=model_name,
        model_code=model_code,
        firmware=firmware,
        warnings=warnings,
    )

    conn = get_connection(db_path)
    affected_dates: set[str] = set()
    try:
        conn.execute(
            """
            INSERT INTO devices (serial, brand, model, model_code, firmware, last_imported_at)
            VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(serial) DO UPDATE SET
                brand = excluded.brand,
                model = excluded.model,
                model_code = excluded.model_code,
                firmware = COALESCE(NULLIF(excluded.firmware, ''), devices.firmware),
                last_imported_at = CURRENT_TIMESTAMP
            """,
            (device_serial, brand, model_name, model_code, firmware),
        )
        device_id = int(
            conn.execute("SELECT id FROM devices WHERE serial = ?", (device_serial,)).fetchone()["id"]
        )

        # Prefetch existing session checksums in one query to avoid per-session lookups
        existing_map = {
            row["session_key"]: row
            for row in conn.execute(
                """
                SELECT id, session_key, content_checksum, raw_metadata_json, span_seconds,
                       sleep_date, epap_median,
                       oa_count + ca_count + hypopnea_count + snore_count + fl_count AS event_count
                FROM sessions WHERE device_id = ?
                """,
                (device_id,),
            ).fetchall()
        }

        last_settings = TherapySettings()
        accepted_dirs: set[Path] = set()
        to_process: list[tuple[ParsedSession, TherapySettings, str, int, int, float, str, bool, int | None]] = []
        for sess in parsed_sessions:
            if sess.header.serial and sess.header.serial != device_serial:
                warnings.append(f"{sess.dir_name}: skipped a recording from another device.")
                summary.sessions_skipped += 1
                continue

            start_ms = int(sess.header.local_start.timestamp() * 1000)
            span_sec = float(sess.record_count * RECORD_SECONDS)
            end_ms = start_ms + int(span_sec * 1000)
            sleep_date = compute_sleep_date(sess.header.local_start)
            session_key = str(sess.header.utc_epoch) if sess.header.utc_epoch else str(start_ms)

            ex_entry = existing_map.get(session_key)
            if ex_entry is not None:
                prior = json.loads(ex_entry["raw_metadata_json"] or "{}")
                if ex_entry["content_checksum"] == sess.content_checksum:
                    if prior.get("has_ahi") != sess.has_ahi:
                        # Same files, imported before event availability was recorded.
                        prior["has_ahi"] = sess.has_ahi
                        conn.execute(
                            "UPDATE sessions SET raw_metadata_json = ? WHERE id = ?",
                            (json.dumps(prior), ex_entry["id"]),
                        )
                        affected_dates.add(sleep_date)
                else:
                    problem = _downgrade_reason(conn, ex_entry, prior, sess)
                    if problem:
                        warnings.insert(0, f"{sess.dir_name}: {problem}. Kept the existing session.")
                        summary.sessions_skipped += 1
                        continue

            accepted_dirs.add(sess.dir_path)
            if not sess.warnings:
                summary.verified_dirs.add(sess.dir_name)
            if sess.settings.valid:
                last_settings = sess.settings
            if ex_entry is not None and ex_entry["content_checksum"] == sess.content_checksum:
                summary.sessions_skipped += 1
                continue
            if ex_entry is not None:
                affected_dates.add(ex_entry["sleep_date"])
            to_process.append((
                sess, last_settings, session_key, start_ms, end_ms, span_sec, sleep_date,
                ex_entry is not None, ex_entry["id"] if ex_entry is not None else None,
            ))

        # Compute all NumPy metrics & zlib waveform compression across CPU cores (GIL-free)
        def _worker(
            item: tuple[ParsedSession, TherapySettings, str, int, int, float, str, bool, int | None],
        ) -> tuple[dict[str, Any], bool, int | None]:
            sess, eff, skey, s_ms, e_ms, sp_sec, s_date, is_upd, ex_id = item
            payload = _compute_session_payload(
                sess, eff, device_id, source_type, skey, s_ms, e_ms, sp_sec, s_date
            )
            return payload, is_upd, ex_id

        if len(to_process) > 1:
            computed = list(_get_worker_pool().map(_worker, to_process))
        else:
            computed = [_worker(item) for item in to_process]

        if archive_raw and accepted_dirs:
            archive_raw_tree(serial_dir, model_code, Path(raw_dir), conn, device_serial, accepted_dirs)

        # Single fast SQLite write pass with batched executemany
        all_slices: list[tuple[int, int, int, int]] = []
        all_events: list[tuple[int, int, str, int, int, float, int]] = []
        all_wf_rows: list[tuple[int, str, str, int, int, int, float, int, float, str, bytes]] = []

        for payload, is_update, ex_id in computed:
            if is_update and ex_id is not None:
                conn.execute("DELETE FROM sessions WHERE id = ?", (ex_id,))

            cur = conn.execute(
                """
                INSERT INTO sessions (
                    device_id, session_key, source_type, dir_name, sleep_date,
                    start_time_ms, end_time_ms, utc_epoch, span_seconds, usage_seconds,
                    has_waveforms, content_checksum,
                    oa_count, ca_count, oh_count, ch_count, hypopnea_count, rera_count, snore_count, fl_count,
                    ahi, ahi_no_ch, oahi, cahi, oa_index, ca_index, h_index, rera_index, snore_index, fl_index,
                    pressure_min, pressure_median, pressure_avg, pressure_p95, pressure_max,
                    epap_median, epap_p95, ipap_median, ipap_p95,
                    leak_total_median, leak_total_p95, leak_total_max,
                    leak_unintentional_median, leak_unintentional_p95, leak_unintentional_max,
                    large_leak_seconds, large_leak_pct,
                    resp_rate_median, tidal_volume_median, minute_vent_median,
                    therapy_mode, prescribed_pressure, min_pressure, max_pressure,
                    ramp_minutes, ramp_pressure, ramp_mode,
                    comfort_level, humidifier_level, mask_leak_setting, patient_circuit_mm,
                    raw_metadata_json
                ) VALUES (
                    ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?,
                    ?, ?,
                    ?, ?, ?, ?, ?, 0, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?, 0.0, ?, ?,
                    ?, ?, ?, ?, ?,
                    ?, ?, ?, ?,
                    ?, ?, ?,
                    ?, ?, ?,
                    ?, ?,
                    ?, ?, ?,
                    ?, ?, ?, ?,
                    ?, ?, ?,
                    ?, ?, ?, ?,
                    ?
                )
                """,
                payload["session_params"],
            )
            session_db_id = int(cur.lastrowid)
            all_slices.extend((session_db_id, s, e, st) for s, e, st in payload["slices"])
            all_events.extend((session_db_id, *ev) for ev in payload["events"])
            all_wf_rows.extend((session_db_id, *wf) for wf in payload["wf_rows"])

            affected_dates.add(payload["sleep_date"])
            if is_update:
                summary.sessions_updated += 1
            else:
                summary.sessions_added += 1

        if all_slices:
            conn.executemany(
                "INSERT INTO session_slices (session_id, start_ms, end_ms, status) VALUES (?, ?, ?, ?)",
                all_slices,
            )
        if all_events:
            conn.executemany(
                """
                INSERT INTO respiratory_events (
                    session_id, event_code, event_type, start_ms, end_ms, duration_sec, counts_for_ahi
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                all_events,
            )
        if all_wf_rows:
            conn.executemany(
                """
                INSERT INTO waveform_chunks (
                    session_id, channel, resolution, chunk_index,
                    start_ms, end_ms, sample_rate_hz, sample_count, gain, encoding, data_blob
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                all_wf_rows,
            )

        if affected_dates:
            rebuild_daily_summaries(conn, list(affected_dates))
            summary.sleep_dates = sorted(affected_dates)

        conn.execute(
            """
            INSERT INTO import_runs (
                source_type, source_path, sessions_added, sessions_updated, sessions_skipped, status, notes
            ) VALUES (?, ?, ?, ?, ?, 'ok', ?)
            """,
            (
                source_type,
                str(serial_dir),
                summary.sessions_added,
                summary.sessions_updated,
                summary.sessions_skipped,
                "; ".join(warnings[:10]) if warnings else None,
            ),
        )
        conn.commit()
    finally:
        conn.close()

    return summary
