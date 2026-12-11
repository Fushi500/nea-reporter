"""SEFAM Nea Auto (1265R / REF M-117012) BLE protocol client, vectorized QSPI parser, and SQLite sync engine.

Reverse-engineered from Sefam Access Lite (v2.9.0) & Sefam Access Pro (v2.5.0) and verified live
against SEFAM Nea Auto hardware (firmware VER :A010600).

SAFETY INVARIANT:
This module is strictly READ-ONLY. `nea_compute_command()` enforces an explicit read-only opcode
allowlist (`ALLOWED_READ_OPCODES`) and refuses to construct any write, configuration, RTC, Wi-Fi,
remote button, or erase command.
"""

from __future__ import annotations

import asyncio
import csv
import hashlib
import json
import math
import re
import sqlite3
import struct
import time
import zlib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np

try:
    import orjson as _orjson
except ImportError:  # pragma: no cover
    _orjson = None  # type: ignore[assignment]

from .schema import (
    BLE_STATS_VERSION,
    DEFAULT_DB_PATH,
    DEFAULT_RAW_DIR,
    get_connection,
    init_db,
    rebuild_daily_summaries,
    reporting_session,
    session_metadata,
)
from .sefam_parser import (
    INT16_INVALID,
    LARGE_LEAK_THRESHOLD_LPM,
    LOG_CENTRAL_APNEA,
    LOG_CENTRAL_HYPOPNEA,
    LOG_OBSTRUCTIVE_APNEA,
    LOG_OBSTRUCTIVE_HYPOP,
    LOG_SNORE,
    WAVEFORM_GAIN,
    ZLIB_LEVEL,
    compute_sleep_date,
    fast_quantiles,
)

# GATT UUIDs & advertisement matching
NEA_SERVICE_UUID = "0000abf0-0000-1000-8000-00805f9b34fb"
NEA_WRITE_UUID = "0000abf1-0000-1000-8000-00805f9b34fb"
NEA_NOTIFY_UUID = "0000abf2-0000-1000-8000-00805f9b34fb"
NEA_NAME_RE = re.compile(r"(1265R|1266R|1277R|1278R|1279R|1280R|1281R|1282R).{8}BLE", re.IGNORECASE)

SEND_MTU = 16
DEFAULT_RECV_MTU = 200
MAX_READ_BLOCK_SIZE = 98  # Matches official app: (200 - 4) // 2

# Session binary format constants (NeaAutoDeviceProtocol)
SESSION_MAGIC_LE = b"\xa1\xfe"
SESSION_HEADER_SIZE = 79
MINUTE_BLOCK_SIZE = 7
MAX_SESSION_BYTES = 128 * 1024  # >18,000 minutes (~12 days continuous) safety bound

# Strictly read-only SEFAM '@' opcodes; write/config/erase opcodes are forbidden.
ALLOWED_READ_OPCODES = frozenset(
    {
        ord("Z"),  # Echo
        ord("g"),  # ReadNeaDeviceTypeCommand
        ord("&"),  # ReadDeviceSNCommand
        ord("i"),  # ReadNeaDeviceSoftwareVersionCommand
        ord("!"),  # ReadDeviceSettingsCommand
        ord("d"),  # ReadDeviceUserParamsCommand
        ord("M"),  # ReadDeviceAccessoryCommand
        ord("+"),  # ReadDeviceHourMeterCommand
        ord("b"),  # ReadDeviceDateTimeCommand
        ord("G"),  # ReadBtAndAccessoryStateCommand
        ord("K"),  # ReadBtAndAccessoryStateCommand (alt)
        ord("n"),  # ReadDeviceErrorAndInfoCommand
        ord("e"),  # ReadDeviceErrorHHAndSDCommand
        ord("Y"),  # ReadDeviceRamSizeAdrCommand
        ord("w"),  # ReadDeviceStructDataCommand
        ord("N"),  # ReadSessionTableInfo
        ord("W"),  # ReadSessionInTable
        ord("C"),  # ReadCurrentSessionStruct
        ord("U"),  # ReadDeviceBlockCommand (QSPI/XRAM read)
        ord("k"),  # ReadDeviceSnapshotCommand (DuoS) / machineCharacteristics (NeaAuto)
    }
)

DEVICE_TYPE_NAMES: dict[int, str] = {
    0x38: "Néa Auto",  # '8'
    0x39: "Néa Info",
}

_SQRT_120 = math.sqrt(120.0)
_HHMM_TABLE = tuple(f"{m // 60:02d}:{m % 60:02d}" for m in range(1440))


def _json_loads(raw_bytes: bytes | str) -> Any:
    if _orjson is not None:
        return _orjson.loads(raw_bytes)
    return json.loads(raw_bytes)


def _json_dumps_bytes(obj: Any) -> bytes:
    if _orjson is not None:
        return _orjson.dumps(obj)
    return json.dumps(obj, separators=(",", ":")).encode("utf-8")


class BleSyncError(RuntimeError):
    """Actionable error raised during SEFAM BLE discovery, pairing, or session transfer."""


@dataclass
class RamLayout:
    qspi_size: int
    session_buffer_addr: int
    session_buffer_size: int
    last_session_pointer: int
    qspi_start_pointer: int

    @property
    def buffer_end(self) -> int:
        return self.session_buffer_addr + self.session_buffer_size

    def contains(self, addr: int) -> bool:
        return self.session_buffer_addr <= addr < self.buffer_end

    def advance(self, addr: int, offset: int) -> int:
        """Advance a ring-buffer address modulo session_buffer_size."""
        rel = (addr - self.session_buffer_addr + offset) % self.session_buffer_size
        return self.session_buffer_addr + rel

    def to_dict(self) -> dict[str, Any]:
        return {
            "qspi_size": self.qspi_size,
            "session_buffer_addr": f"0x{self.session_buffer_addr:08x}",
            "session_buffer_size": self.session_buffer_size,
            "last_session_pointer": f"0x{self.last_session_pointer:08x}",
            "qspi_start_pointer": f"0x{self.qspi_start_pointer:08x}",
        }


@dataclass
class BleDeviceInfo:
    ble_name: str
    ble_address: str
    serial: str = ""
    model: str = "Néa Auto"
    model_code: str = "1265R"
    device_type_byte: int | None = None
    firmware: str = ""
    hour_meter_seconds: int = 0
    settings: dict[str, Any] = field(default_factory=dict)
    ram_layout: RamLayout | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ble_name": self.ble_name,
            "ble_address": self.ble_address,
            "serial": self.serial,
            "model": self.model,
            "model_code": self.model_code,
            "device_type_byte": self.device_type_byte,
            "firmware": self.firmware,
            "hour_meter_seconds": self.hour_meter_seconds,
            "hour_meter_hours": round(self.hour_meter_seconds / 3600.0, 2),
            "settings": self.settings,
            "ram_layout": self.ram_layout.to_dict() if self.ram_layout else None,
        }


@dataclass
class BleMinuteRecord:
    minute_index: int
    pressure_tenths: int
    pressure_cmh2o: float
    leak_raw: int
    leak_total_lpm: float | None
    leak_unintentional_lpm: float | None
    oa: int
    ca: int
    oh: int
    ch: int
    run_number: int
    mask_disconnected: bool
    no_breathing: bool
    settings_changed: bool
    snore: int
    ramp_state: bool
    uaw_tendency: int
    rcs_number: int
    useful: bool


@dataclass
class ParsedBleSession:
    start_ptr: int
    end_ptr: int
    prev_ptr: int
    checksum_byte: int
    checksum_valid: bool
    format_version: int
    start_epoch: int
    start_ms_part: int
    tz_offset_min: int
    local_start: datetime
    sleep_date: str
    start_time_ms: int
    end_time_ms: int
    total_duration_sec: int
    excluded1_sec: int
    excluded2_sec: int
    useful_duration_sec: int
    apnea_duration_sec: int
    hypopnea_duration_sec: int
    apnea_ramp_duration_sec: int
    hypopnea_ramp_duration_sec: int
    settings: dict[str, Any]
    raw_bytes: bytes
    content_checksum: str
    # Vectorized contiguous arrays (0 Python object overhead during bulk parse/import/export)
    minute_count: int
    pressure_tenths: np.ndarray
    leak_raw_arr: np.ndarray
    pressure_arr: np.ndarray
    leak_total_arr: np.ndarray
    leak_unint_arr: np.ndarray
    oa_arr: np.ndarray
    ca_arr: np.ndarray
    oh_arr: np.ndarray
    ch_arr: np.ndarray
    run_arr: np.ndarray
    mask_disc_arr: np.ndarray
    no_breath_arr: np.ndarray
    settings_chg_arr: np.ndarray
    snore_arr: np.ndarray
    ramp_arr: np.ndarray
    uaw_arr: np.ndarray
    rcs_arr: np.ndarray
    useful_arr: np.ndarray
    _minutes_cache: list[BleMinuteRecord] | None = field(default=None, repr=False)

    @property
    def session_key(self) -> str:
        return f"ble_qspi:{self.start_epoch}"

    @property
    def minutes(self) -> list[BleMinuteRecord]:
        """Lazy materialization of per-minute Python dataclasses when explicitly inspected."""
        if self._minutes_cache is None:
            p_t = self.pressure_tenths.tolist()
            l_r = self.leak_raw_arr.tolist()
            l_t = self.leak_total_arr.tolist()
            l_u = self.leak_unint_arr.tolist()
            oa = self.oa_arr.tolist()
            ca = self.ca_arr.tolist()
            oh = self.oh_arr.tolist()
            ch = self.ch_arr.tolist()
            rn = self.run_arr.tolist()
            md = self.mask_disc_arr.tolist()
            nb = self.no_breath_arr.tolist()
            sc = self.settings_chg_arr.tolist()
            sn = self.snore_arr.tolist()
            rm = self.ramp_arr.tolist()
            uaw = self.uaw_arr.tolist()
            rcs = self.rcs_arr.tolist()
            usf = self.useful_arr.tolist()
            self._minutes_cache = [
                BleMinuteRecord(
                    minute_index=i,
                    pressure_tenths=p_t[i],
                    pressure_cmh2o=round(p_t[i] * 0.1, 1),
                    leak_raw=l_r[i],
                    leak_total_lpm=None if l_r[i] >= 255 else round(l_t[i], 2),
                    leak_unintentional_lpm=None if l_r[i] >= 255 else round(l_u[i], 2),
                    oa=oa[i],
                    ca=ca[i],
                    oh=oh[i],
                    ch=ch[i],
                    run_number=rn[i],
                    mask_disconnected=bool(md[i]),
                    no_breathing=bool(nb[i]),
                    settings_changed=bool(sc[i]),
                    snore=sn[i],
                    ramp_state=bool(rm[i]),
                    uaw_tendency=uaw[i],
                    rcs_number=rcs[i],
                    useful=bool(usf[i]),
                )
                for i in range(self.minute_count)
            ]
        return self._minutes_cache


@dataclass
class BleSyncSummary:
    device: BleDeviceInfo
    sessions_read: int = 0
    sessions_added: int = 0
    sessions_updated: int = 0
    sessions_skipped: int = 0
    incremental_stopped: bool = False
    sleep_dates: list[str] = field(default_factory=list)
    archive_path: str | None = None
    qspi_probe: dict[str, Any] | None = None
    warnings: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Wire protocol framing, chunking, and response decoders (pure Python)
# ---------------------------------------------------------------------------


def nea_compute_command(raw_cmd: bytes, cmd_id: int = 2) -> bytes:
    """Wrap a read-only SEFAM '@' command in NeaCommand wire framing."""
    if len(raw_cmd) < 2 or raw_cmd[0] != 0x40:
        raise ValueError("SEFAM command must start with '@' (0x40) and an opcode byte")
    opcode = raw_cmd[1]
    if opcode not in ALLOWED_READ_OPCODES:
        raise ValueError(
            f"Refusing to build non-read-only SEFAM opcode 0x{opcode:02x} ({chr(opcode)!r})"
        )
    payload_len = len(raw_cmd) - 2
    frame = bytearray([0x40, 0x00, payload_len & 0xFF, cmd_id & 0xFF])
    frame.extend(raw_cmd[1:])
    frame.append((cmd_id ^ 0xFF) & 0xFF)
    frame.append(sum(frame) & 0xFF)
    return bytes(frame)


def ble_chunk_command(frame: bytes, send_mtu: int = SEND_MTU) -> list[bytes]:
    """Split a wire command frame into 16-byte BLE chunks prefixed with '##<total><idx>'."""
    if len(frame) <= send_mtu:
        return [frame]
    parts = [frame[i : i + send_mtu] for i in range(0, len(frame), send_mtu)]
    total = len(parts)
    return [b"##" + bytes([total, idx + 1]) + part for idx, part in enumerate(parts)]


def verify_nea_frame(frame: bytes) -> tuple[bool, bool]:
    """Return (checksum_ok, is_error) for a reassembled SEFAM response frame."""
    if len(frame) < 7 or frame[0] != 0x40:
        return False, True
    chk_ok = (sum(frame[:-1]) & 0xFF) == frame[-1]
    is_err = frame[4] > 250
    return chk_ok, is_err


class BleFrameReassembler:
    """Reassembles single-packet ('@...') and multi-packet ('##<total><idx>...') BLE notifications."""

    def __init__(self) -> None:
        self._buf = bytearray()

    def reset(self) -> None:
        self._buf.clear()

    def feed(self, packet: bytes) -> list[bytes]:
        if not packet:
            return []
        if packet[0] == 0x40:
            full = bytes(self._buf) + packet
            self._buf.clear()
            return [full]
        if len(packet) >= 4 and packet[:2] == b"##":
            total, idx = packet[2], packet[3]
            if idx == 1:
                self._buf.clear()
            self._buf.extend(packet[4:])
            if total > 0 and idx >= total:
                full = bytes(self._buf)
                self._buf.clear()
                return [full]
            return []
        if self._buf:
            self._buf.extend(packet)
        return []


def parse_device_type(frame: bytes) -> int | None:
    if len(frame) >= 8 and frame[4] == ord("g"):
        return int(frame[5])
    return None


def parse_serial(frame: bytes) -> str:
    if len(frame) < 8 or frame[4] != ord("&"):
        return ""
    end = min(25, len(frame) - 2)
    return frame[5:end].decode("ascii", errors="ignore").strip("\x00 \r\n\t")


def parse_firmware(frame: bytes) -> str:
    if len(frame) < 8 or frame[4] != ord("i"):
        return ""
    end = min(17, len(frame) - 2)
    return frame[5:end].decode("ascii", errors="ignore").strip("\x00 \r\n\t")


def parse_hour_meter(frame: bytes) -> int:
    if len(frame) >= 11 and frame[4] == ord("+"):
        return struct.unpack(">I", frame[5:9])[0]
    return 0


def parse_ram_size_adr(frame: bytes) -> RamLayout:
    if len(frame) < 25 or frame[4] != ord("Y"):
        raise ValueError(f"Invalid @Y RamSizeAdr response (len={len(frame)})")
    qspi_size, buf_addr, buf_size, last_ptr, qspi_start = struct.unpack(">HIIII", frame[5:23])
    return RamLayout(
        qspi_size=qspi_size,
        session_buffer_addr=buf_addr,
        session_buffer_size=buf_size,
        last_session_pointer=last_ptr,
        qspi_start_pointer=qspi_start,
    )


def parse_struct_data(frame: bytes) -> dict[str, dict[str, Any]]:
    """Decode @w ReadDeviceStructDataCommand response (6 struct size+addr descriptors)."""
    if len(frame) < 45 or frame[4] != ord("w"):
        return {}
    names = [
        "machineCharacteristics",
        "patientInfo",
        "currentSession",
        "globalObservance",
        "config",
        "infoDisplay",
    ]
    payload = frame[7:-2]
    out: dict[str, dict[str, Any]] = {}
    for idx, name in enumerate(names):
        off = idx * 6
        if off + 6 <= len(payload):
            size, addr = struct.unpack(">HI", payload[off : off + 6])
            out[name] = {"size": size, "addr": addr, "addr_hex": f"0x{addr:08x}"}
    return out


def parse_session_table_info(frame: bytes) -> dict[str, Any]:
    """Decode @N ReadSessionTableInfo response."""
    if len(frame) < 20 or frame[4] != ord("N"):
        return {}
    addr, size, ptr, elem = struct.unpack(">IIIB", frame[5:18])
    entry_count = max(0, (ptr - addr) // elem) if elem > 0 and ptr >= addr else 0
    return {
        "session_table_addr": addr,
        "session_table_addr_hex": f"0x{addr:08x}",
        "session_table_size": size,
        "table_pointer": ptr,
        "table_pointer_hex": f"0x{ptr:08x}",
        "element_size": elem,
        "entry_count": entry_count,
    }


def _decode_cc_plus_level(enable_disable_flag: int) -> int:
    """Decode NeaAuto Comfort Control+ level (0=off, 1..3) from enableDisableFlag."""
    if (enable_disable_flag & 0x08) == 0:
        return 0
    bits = enable_disable_flag & 0xC0
    if bits == 0x80:
        return 3
    if bits == 0x40:
        return 2
    return 1


def parse_device_settings(frame: bytes) -> dict[str, Any]:
    """Decode @! ReadDeviceSettingsCommand response (42 bytes on NeaAuto)."""
    if len(frame) < 25 or frame[4] != ord("!"):
        return {}
    mask_byte = frame[6]
    enable_flag = frame[14]
    auto_type = frame[17]
    session_count = frame[21] | (frame[22] << 8)
    clock_str = ""
    if len(frame) >= 40:
        clock_str = frame[29:40].decode("ascii", errors="ignore").strip("\x00 ")
    return {
        "pap_pressure": round(frame[5] * 0.1, 1),
        "mask_leak_setting": mask_byte & 0x3F,
        "mask_category": (mask_byte >> 6) & 0x03,
        "min_pressure": round(frame[7] * 0.1, 1),
        "max_pressure": round(frame[8] * 0.1, 1),
        "comfort_pressure": round(frame[9] * 0.1, 1),
        "ramp_minutes": int(frame[10]),
        "max_ramp_minutes": int(frame[11]),
        "max_press_on_apnea": round(frame[12] * 0.1, 1),
        "max_press_on_run_lid": round(frame[13] * 0.1, 1),
        "enable_disable_flag": int(enable_flag),
        "comfort_level": _decode_cc_plus_level(enable_flag),
        "calibration_flag": int(frame[15]),
        "status": int(frame[16]),
        "auto_cpap_type": int(auto_type),
        "therapy_mode": "APAP" if auto_type > 0 else "CPAP",
        "humidifier_level": int(frame[18]),
        "heated_tube_level": int(frame[19]),
        "setting_source": int(frame[20]),
        "session_count": int(session_count),
        "clock_display": clock_str,
    }


def parse_live_snapshot(frame: bytes) -> dict[str, Any]:
    """Decode @k ReadDeviceSnapshotCommand frame.

    Live verification on NeaAuto (1265R, fw VER :A010600) + decompilation of both
    Sefam Access Lite v2.9.0 and Sefam Access Pro v2.5.0 confirmed:
    - On NeaAuto (1265R), @k returns the static 17-byte `machineCharacteristics` struct
      (identical to @U at 0x40100240) both in standby and during active therapy; live
      breath-by-breath @k snapshots are only implemented on bi-level DuoS/DuoST models.
    - On DuoS/DuoST (22+B payload), @k returns live mask pressure, flow, leak, RR, and Vt.
    """
    payload = frame[5:-2] if len(frame) >= 7 else b""
    base: dict[str, Any] = {
        "raw_hex": frame.hex(),
        "payload_hex": payload.hex(),
        "payload_len": len(payload),
    }
    if len(payload) == 17:
        base.update(
            {
                "variant": "nea_auto_machine_characteristics",
                "live_telemetry_supported": False,
                "capability_byte": payload[4],
                "min_pressure_limit_cmh2o": round(payload[5] * 0.1, 1),
                "default_flow_ref": payload[6],
                "max_pressure_limit_cmh2o": round(payload[7] * 0.1, 1),
                "step_u16_be": struct.unpack(">H", payload[8:10])[0],
                "flag_byte": payload[10],
                "tail_ascii": payload[11:17].decode("ascii", errors="ignore"),
            }
        )
    elif len(frame) >= 24:
        state = frame[2]
        flow_lpm = round(((frame[19] * 3 - 300) / 100.0) * 60.0, 2)
        leak_lpm = round((frame[20] / 100.0) * 60.0, 2)
        base.update(
            {
                "variant": "nea_duo_22b",
                "live_telemetry_supported": True,
                "state_byte": state,
                "working": bool(state & 0x20),
                "measured_frequency_bpm": frame[3],
                "measured_ratio_ie": frame[4],
                "session_hours": frame[5],
                "session_minutes": frame[6],
                "inspiratory_ms": ((frame[7] << 8) + frame[8]) * 10,
                "expiratory_ms": ((frame[9] << 8) + frame[10]) * 10,
                "respiratory_ms": ((frame[11] << 8) + frame[12]) * 10,
                "total_cycles": (frame[13] << 8) + frame[14],
                "spontaneous_cycles": (frame[15] << 8) + frame[16],
                "directive_pressure_cmh2o": round(frame[17] * 0.2, 1),
                "pressure_cmh2o": round(frame[18] * 0.2, 1),
                "flow_lpm": flow_lpm,
                "leak_lpm": leak_lpm,
                "tidal_volume_raw": frame[21],
            }
        )
    return base


# ---------------------------------------------------------------------------
# Vectorized historical QSPI session binary parser (pure NumPy, offline-testable)
# ---------------------------------------------------------------------------


def is_valid_nea_session_header(raw: bytes) -> bool:
    return len(raw) >= 10 and raw[0] == 0xA1 and raw[1] == 0xFE


def is_valid_nea_session(raw: bytes) -> bool:
    if not is_valid_nea_session_header(raw) or len(raw) < SESSION_HEADER_SIZE:
        return False
    expected = int(np.frombuffer(raw, dtype=np.uint8, offset=3).sum(dtype=np.uint64)) & 0xFF
    return raw[2] == expected


def compute_intentional_leak_raw(mask_leak_lpm: int | None, pressure_tenths: int) -> int:
    """Exact SEFAM `getLeakIntentionnal` formula returning floor(intentional_leak_raw)."""
    if mask_leak_lpm is None or mask_leak_lpm < 20 or mask_leak_lpm > 60 or pressure_tenths <= 0:
        return 0
    val = (mask_leak_lpm * 100.0 / 60.0 / _SQRT_120) * math.sqrt(pressure_tenths)
    return int(math.floor(val))


def parse_session_machine_settings(st: bytes) -> dict[str, Any]:
    """Decode the 16-byte therapy machine settings block at header bytes [63:79]."""
    if len(st) < 15:
        return {}
    mask_byte = st[1]
    enable_flag = st[5]
    auto_cpap = st[8] > 0
    return {
        "pap_pressure": round(st[0] * 0.1, 1),
        "mask_leak_setting": mask_byte & 0x3F,
        "mask_category": (mask_byte >> 6) & 0x03,
        "comfort_pressure": round(st[2] * 0.1, 1),
        "ramp_minutes": int(st[3]),
        "max_ramp_minutes": int(st[4]),
        "enable_disable_flag": int(enable_flag),
        "comfort_level": _decode_cc_plus_level(enable_flag),
        "max_pressure": round(st[6] * 0.1, 1),
        "min_pressure": round(st[7] * 0.1, 1),
        "auto_cpap_function": 1 if auto_cpap else 0,
        "therapy_mode": "APAP" if auto_cpap else "CPAP",
        "mem_auto_cpap": int(st[9]),
        "max_press_on_apnea": round(st[10] * 0.1, 1),
        "max_press_on_run_lid": round(st[11] * 0.1, 1),
        "calibration_flag": int(st[12]),
        "humidifier_level": int(st[13]),
        "heated_tube_level": int(st[14]),
        "setting_source": int(st[15]) if len(st) > 15 else 0,
    }


def parse_nea_ble_session(
    raw: bytes,
    *,
    start_ptr: int = 0,
    end_ptr: int = 0,
    verify_checksum: bool = True,
    device_settings: dict[str, Any] | None = None,
) -> ParsedBleSession:
    """Vectorized NumPy parser for a raw SEFAM Nea Auto QSPI session blob (79B header + N*7B)."""
    if not is_valid_nea_session_header(raw) or len(raw) < SESSION_HEADER_SIZE:
        raise ValueError(f"Invalid SEFAM Nea session header (len={len(raw)}, magic={raw[:2].hex()})")

    checksum_byte = raw[2]
    computed_chk = int(np.frombuffer(raw, dtype=np.uint8, offset=3).sum(dtype=np.uint64)) & 0xFF
    checksum_valid = checksum_byte == computed_chk
    if verify_checksum and not checksum_valid:
        raise ValueError(
            f"SEFAM Nea session checksum mismatch: header=0x{checksum_byte:02x}, "
            f"computed=0x{computed_chk:02x}"
        )

    format_version = raw[3]
    prev_ptr = struct.unpack_from("<I", raw, 4)[0]

    ts_sec = struct.unpack_from("<I", raw, 10)[0]
    ts_ms = struct.unpack_from("<H", raw, 18)[0]
    tz_byte = raw[20]
    tz_offset_min = ((tz_byte >> 1) - 24) * 30 + (60 if (tz_byte & 1) else 0)
    local_start = datetime.fromtimestamp(ts_sec + tz_offset_min * 60, tz=timezone.utc).replace(
        tzinfo=None
    )
    sleep_date = compute_sleep_date(local_start)

    total_sec, excl1_sec, excl2_sec = struct.unpack_from("<III", raw, 26)
    useful_sec = max(0, total_sec - excl1_sec - excl2_sec)

    obs = struct.unpack_from("<8H", raw, 43)
    apnea_ramp_sec = obs[5] + obs[4]
    hyp_ramp_sec = obs[7] + obs[6]
    apnea_sec = obs[1] + obs[0] + apnea_ramp_sec
    hyp_sec = obs[3] + obs[2] + hyp_ramp_sec

    settings = parse_session_machine_settings(raw[63:79])
    if device_settings:
        for k, v in device_settings.items():
            settings.setdefault(k, v)

    mask_leak_setting = settings.get("mask_leak_setting")

    n_minutes = (len(raw) - SESSION_HEADER_SIZE) // MINUTE_BLOCK_SIZE
    if n_minutes > 0:
        mat = np.frombuffer(
            raw,
            dtype=np.uint8,
            count=n_minutes * MINUTE_BLOCK_SIZE,
            offset=SESSION_HEADER_SIZE,
        ).reshape(n_minutes, MINUTE_BLOCK_SIZE)

        p_tenths = mat[:, 0]
        l_raw = mat[:, 1]
        b2 = mat[:, 2]
        b3 = mat[:, 3]
        b4 = mat[:, 4]
        uaw_arr = mat[:, 5]
        rcs_arr = mat[:, 6]

        oa_arr = b2 & 0x03
        ca_arr = (b2 >> 2) & 0x03
        oh_arr = (b2 >> 4) & 0x03
        ch_arr = (b2 >> 6) & 0x03

        run_arr = b3 & 0x1F
        mask_disc_arr = ((b3 >> 5) & 1).astype(np.bool_)
        no_breath_arr = ((b3 >> 6) & 1).astype(np.bool_)
        settings_chg_arr = ((b3 >> 7) & 1).astype(np.bool_)

        snore_arr = b4 & 0x7F
        ramp_arr = ((b4 >> 7) & 1).astype(np.bool_)

        prev_no_breath = np.empty(n_minutes, dtype=np.bool_)
        prev_no_breath[0] = False
        if n_minutes > 1:
            prev_no_breath[1:] = no_breath_arr[:-1]

        leak_valid = l_raw < 255
        useful_arr = leak_valid & (~no_breath_arr) & (~prev_no_breath) & (~mask_disc_arr)

        pressure_arr = np.where(useful_arr, p_tenths.astype(np.float32) * 0.1, np.nan).astype(
            np.float32
        )

        # Vectorized SEFAM `getLeakIntentionnal` formula
        if mask_leak_setting is not None and 20 <= mask_leak_setting <= 60:
            factor = (mask_leak_setting * 100.0 / 60.0) / _SQRT_120
            intent_raw = np.floor(factor * np.sqrt(p_tenths.astype(np.float64))).astype(np.int32)
            intent_raw = np.where(p_tenths > 0, intent_raw, 0)
        else:
            intent_raw = np.zeros(n_minutes, dtype=np.int32)

        leak_ok_for_wave = leak_valid & (~mask_disc_arr)
        leak_total_arr = np.where(leak_ok_for_wave, l_raw.astype(np.float32) * 0.6, np.nan).astype(
            np.float32
        )
        leak_unint_raw = np.maximum(0, l_raw.astype(np.int32) - intent_raw)
        leak_unint_arr = np.where(
            leak_ok_for_wave, leak_unint_raw.astype(np.float32) * 0.6, np.nan
        ).astype(np.float32)
    else:
        empty_u8 = np.empty(0, dtype=np.uint8)
        empty_b = np.empty(0, dtype=np.bool_)
        empty_f = np.empty(0, dtype=np.float32)
        p_tenths = l_raw = oa_arr = ca_arr = oh_arr = ch_arr = run_arr = snore_arr = uaw_arr = rcs_arr = empty_u8
        mask_disc_arr = no_breath_arr = settings_chg_arr = ramp_arr = useful_arr = empty_b
        pressure_arr = leak_total_arr = leak_unint_arr = empty_f

    span_sec = max(total_sec, n_minutes * 60)
    start_time_ms = int(local_start.timestamp() * 1000) + ts_ms
    end_time_ms = start_time_ms + int(span_sec * 1000)

    return ParsedBleSession(
        start_ptr=start_ptr,
        end_ptr=end_ptr,
        prev_ptr=prev_ptr,
        checksum_byte=checksum_byte,
        checksum_valid=checksum_valid,
        format_version=format_version,
        start_epoch=ts_sec,
        start_ms_part=ts_ms,
        tz_offset_min=tz_offset_min,
        local_start=local_start,
        sleep_date=sleep_date,
        start_time_ms=start_time_ms,
        end_time_ms=end_time_ms,
        total_duration_sec=total_sec,
        excluded1_sec=excl1_sec,
        excluded2_sec=excl2_sec,
        useful_duration_sec=useful_sec,
        apnea_duration_sec=apnea_sec,
        hypopnea_duration_sec=hyp_sec,
        apnea_ramp_duration_sec=apnea_ramp_sec,
        hypopnea_ramp_duration_sec=hyp_ramp_sec,
        settings=settings,
        raw_bytes=raw,
        content_checksum=hashlib.sha256(raw).hexdigest()[:24],
        minute_count=n_minutes,
        pressure_tenths=p_tenths,
        leak_raw_arr=l_raw,
        pressure_arr=pressure_arr,
        leak_total_arr=leak_total_arr,
        leak_unint_arr=leak_unint_arr,
        oa_arr=oa_arr,
        ca_arr=ca_arr,
        oh_arr=oh_arr,
        ch_arr=ch_arr,
        run_arr=run_arr,
        mask_disc_arr=mask_disc_arr,
        no_breath_arr=no_breath_arr,
        settings_chg_arr=settings_chg_arr,
        snore_arr=snore_arr,
        ramp_arr=ramp_arr,
        uaw_arr=uaw_arr,
        rcs_arr=rcs_arr,
        useful_arr=useful_arr,
    )


# ---------------------------------------------------------------------------
# Fast batched SQLite storage & raw archival
# ---------------------------------------------------------------------------


def _encode_1min_waveform_row(
    session_id: int,
    channel: str,
    values: np.ndarray,
    start_ms: int,
    gain: float = WAVEFORM_GAIN,
) -> tuple[int, str, str, int, int, int, float, int, float, str, bytes]:
    """Encode a 1-minute resolution NumPy track into a waveform_chunks insert tuple."""
    finite = np.isfinite(values)
    scaled = np.full(values.size, INT16_INVALID, dtype="<i2")
    if np.any(finite):
        q = np.clip(np.rint(values[finite] * (1.0 / gain)), -32767, 32767).astype("<i2")
        scaled[finite] = q
    end_ms = start_ms + int(values.size * 60_000)
    return (
        session_id,
        channel,
        "raw",
        0,
        start_ms,
        end_ms,
        1.0 / 60.0,
        int(values.size),
        gain,
        "zlib_i16le",
        zlib.compress(scaled.tobytes(), level=ZLIB_LEVEL),
    )


def _build_ble_slices(sess: ParsedBleSession) -> list[tuple[int, int, int]]:
    """Vectorized extraction of contiguous mask-on (1) / mask-off (0) slices."""
    n = sess.minute_count
    if n == 0:
        return [(sess.start_time_ms, max(sess.end_time_ms, sess.start_time_ms + 60_000), 1)]
    on = (~sess.mask_disc_arr) & (sess.leak_raw_arr < 255)
    # Find run boundaries using numpy diff
    if n == 1:
        end_ms = max(sess.end_time_ms, sess.start_time_ms + 60_000)
        return [(sess.start_time_ms, end_ms, 1 if bool(on[0]) else 0)]

    changes = np.flatnonzero(on[1:] != on[:-1]) + 1
    boundaries = np.concatenate(([0], changes, [n]))
    slices: list[tuple[int, int, int]] = []
    end_ms = max(sess.end_time_ms, sess.start_time_ms + n * 60_000)
    for k in range(boundaries.size - 1):
        i0 = int(boundaries[k])
        i1 = int(boundaries[k + 1])
        s_ms = sess.start_time_ms + i0 * 60_000
        e_ms = end_ms if i1 == n else (sess.start_time_ms + i1 * 60_000)
        slices.append((s_ms, e_ms, 1 if bool(on[i0]) else 0))
    return slices


def import_ble_sessions_to_db(
    device: BleDeviceInfo,
    sessions: list[ParsedBleSession],
    *,
    db_path: Path | str = DEFAULT_DB_PATH,
    raw_dir: Path | str = DEFAULT_RAW_DIR,
    archive_raw: bool = True,
    qspi_probe: dict[str, Any] | None = None,
    warnings: list[str] | None = None,
    incremental_stopped: bool = False,
) -> BleSyncSummary:
    """Insert or update parsed BLE QSPI sessions into nea.sqlite using vectorized NumPy & batch SQL."""
    init_db(db_path)
    summary = BleSyncSummary(
        device=device,
        sessions_read=len(sessions),
        incremental_stopped=incremental_stopped,
        qspi_probe=qspi_probe,
        warnings=list(warnings or []),
    )

    serial = device.serial or device.ble_name.replace("BLE", "") or "1265R_BLE"
    model_code = serial[:5] if re.match(r"^\d{4}[A-Za-z]$", serial[:5]) else "1265R"

    if archive_raw:
        ble_dir = Path(raw_dir) / "ble"
        ble_dir.mkdir(parents=True, exist_ok=True)
        ts_tag = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        filename_serial = re.sub(r"[^a-zA-Z0-9_-]", "_", serial)[:64]
        arch_file = ble_dir / f"ble_sync_{filename_serial}_{ts_tag}.json"
        arch_payload = {
            "captured_at": datetime.now(timezone.utc).isoformat(),
            "device": device.to_dict(),
            "qspi_probe": qspi_probe,
            "sessions": [
                {
                    "session_key": s.session_key,
                    "sleep_date": s.sleep_date,
                    "start_ptr": f"0x{s.start_ptr:08x}",
                    "end_ptr": f"0x{s.end_ptr:08x}",
                    "prev_ptr": f"0x{s.prev_ptr:08x}",
                    "checksum_valid": s.checksum_valid,
                    "start_epoch": s.start_epoch,
                    "tz_offset_min": s.tz_offset_min,
                    "total_duration_sec": s.total_duration_sec,
                    "useful_duration_sec": s.useful_duration_sec,
                    "minute_count": s.minute_count,
                    "raw_hex": s.raw_bytes.hex(),
                }
                for s in sessions
            ],
            "warnings": summary.warnings,
        }
        arch_file.write_bytes(_json_dumps_bytes(arch_payload))
        summary.archive_path = str(arch_file)

    conn = get_connection(db_path)
    affected_dates: set[str] = set()
    try:
        conn.execute(
            """
            INSERT INTO devices (serial, brand, model, model_code, firmware, ble_address, last_imported_at)
            VALUES (?, 'Sefam', ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(serial) DO UPDATE SET
                model = excluded.model,
                model_code = excluded.model_code,
                firmware = COALESCE(NULLIF(excluded.firmware, ''), devices.firmware),
                ble_address = COALESCE(NULLIF(excluded.ble_address, ''), devices.ble_address),
                last_imported_at = CURRENT_TIMESTAMP
            """,
            (
                serial,
                device.model or "Néa Auto",
                model_code,
                device.firmware or None,
                device.ble_address or None,
            ),
        )
        device_id = int(
            conn.execute("SELECT id FROM devices WHERE serial = ?", (serial,)).fetchone()["id"]
        )

        conn.execute(
            """
            INSERT INTO ble_probe_logs (
                device_name, device_address, event_type, service_uuid, decoded_json
            ) VALUES (?, ?, 'ble_qspi_sync', ?, ?)
            """,
            (
                device.ble_name,
                device.ble_address,
                NEA_SERVICE_UUID,
                json.dumps(
                    {
                        "serial": serial,
                        "firmware": device.firmware,
                        "sessions_read": len(sessions),
                        "incremental_stopped": incremental_stopped,
                        "archive_path": summary.archive_path,
                    }
                ),
            ),
        )

        existing_map = {
            row["session_key"]: row
            for row in conn.execute(
                """SELECT s.id, s.session_key, s.sleep_date, s.content_checksum, s.span_seconds, s.raw_metadata_json,
                          (SELECT MAX(sample_count) FROM waveform_chunks w
                           WHERE w.session_id = s.id AND resolution = 'raw') AS minutes
                   FROM sessions s WHERE s.device_id = ? AND s.source_type = 'ble'""",
                (device_id,),
            ).fetchall()
        }

        all_slices: list[tuple[int, int, int, int]] = []
        all_events: list[tuple[int, int, str, int, int, float, int]] = []
        all_wf_rows: list[tuple[int, str, str, int, int, int, float, int, float, str, bytes]] = []

        for sess in sessions:
            ex_entry = existing_map.get(sess.session_key)
            if ex_entry is not None:
                if (ex_entry["content_checksum"] == sess.content_checksum
                        and session_metadata(ex_entry).get("stats_version") == BLE_STATS_VERSION):
                    summary.sessions_skipped += 1
                    continue
                if (sess.minute_count < (ex_entry["minutes"] or 0)
                        or max(sess.total_duration_sec, sess.minute_count * 60) < ex_entry["span_seconds"]):
                    summary.warnings.append(f"Kept longer Bluetooth recording for {sess.sleep_date}.")
                    summary.sessions_skipped += 1
                    continue
                affected_dates.add(ex_entry["sleep_date"])
                conn.execute("DELETE FROM sessions WHERE id = ?", (ex_entry["id"],))
                is_update = True
            else:
                is_update = False

            n_min = sess.minute_count
            useful_count = int(np.count_nonzero(sess.useful_arr))
            usage_sec = (
                float(sess.useful_duration_sec)
                if sess.useful_duration_sec > 0
                else float(useful_count * 60)
            )
            span_sec = float(max(sess.total_duration_sec, n_min * 60))
            usage_hours = usage_sec / 3600.0

            oa_cnt = int(sess.oa_arr.sum(dtype=np.int64))
            ca_cnt = int(sess.ca_arr.sum(dtype=np.int64))
            oh_cnt = int(sess.oh_arr.sum(dtype=np.int64))
            ch_cnt = int(sess.ch_arr.sum(dtype=np.int64))
            hyp_cnt = oh_cnt + ch_cnt
            snore_cnt = int(sess.snore_arr.sum(dtype=np.int64))
            rcs_cnt = int(np.count_nonzero(sess.rcs_arr))

            if usage_hours > 0:
                ahi = (oa_cnt + ca_cnt + hyp_cnt) / usage_hours
                ahi_no_ch = (oa_cnt + ca_cnt + oh_cnt) / usage_hours
                oahi = (oa_cnt + oh_cnt) / usage_hours
                cahi = (ca_cnt + ch_cnt) / usage_hours
                oa_idx = oa_cnt / usage_hours
                ca_idx = ca_cnt / usage_hours
                h_idx = hyp_cnt / usage_hours
                snore_idx = snore_cnt / usage_hours
            else:
                ahi = ahi_no_ch = oahi = cahi = oa_idx = ca_idx = h_idx = snore_idx = 0.0

            valid_p = sess.pressure_arr[np.isfinite(sess.pressure_arr)]
            if valid_p.size:
                _pmn, _pmd, _pav, _pp95, _pmx = fast_quantiles(valid_p)
                p_min, p_med, p_avg, p_p95, p_max = (
                    round(_pmn, 2),
                    round(_pmd, 2),
                    round(_pav, 2),
                    round(_pp95, 2),
                    round(_pmx, 2),
                )
            else:
                p_min = p_med = p_avg = p_p95 = p_max = None

            valid_lt = sess.leak_total_arr[sess.useful_arr & np.isfinite(sess.leak_total_arr)]
            if valid_lt.size:
                _, _ltmd, _, _ltp95, _ltmx = fast_quantiles(valid_lt)
                lt_med, lt_p95, lt_max = round(_ltmd, 2), round(_ltp95, 2), round(_ltmx, 2)
            else:
                lt_med = lt_p95 = lt_max = None

            valid_lu = sess.leak_unint_arr[sess.useful_arr & np.isfinite(sess.leak_unint_arr)]
            if valid_lu.size:
                _, _lumd, _, _lup95, _lumx = fast_quantiles(valid_lu)
                lu_med, lu_p95, lu_max = round(_lumd, 2), round(_lup95, 2), round(_lumx, 2)
                large_leak_mins = int(np.count_nonzero(valid_lu >= LARGE_LEAK_THRESHOLD_LPM))
            else:
                lu_med = lu_p95 = lu_max = None
                large_leak_mins = 0

            # Minute buckets and header-reported seconds have different precision.
            # Count only measured, useful minutes on both sides of the fraction.
            leak_fraction = large_leak_mins / valid_lu.size if valid_lu.size else 0.0
            large_leak_sec = usage_sec * leak_fraction
            large_leak_pct = round(leak_fraction * 100.0, 2)

            st = sess.settings
            has_waveforms = 1 if n_min > 0 else 0
            uaw_useful = sess.uaw_arr[sess.useful_arr]
            if uaw_useful.size:
                _, _uaw_med, _, _, _ = fast_quantiles(uaw_useful)
                uaw_med_val: float | None = round(_uaw_med, 1)
            else:
                uaw_med_val = None

            raw_meta = {
                "source": "ble_qspi",
                "stats_version": BLE_STATS_VERSION,
                "start_ptr": f"0x{sess.start_ptr:08x}",
                "end_ptr": f"0x{sess.end_ptr:08x}",
                "prev_ptr": f"0x{sess.prev_ptr:08x}",
                "checksum_valid": sess.checksum_valid,
                "tz_offset_min": sess.tz_offset_min,
                "minute_count": n_min,
                "useful_minutes": useful_count,
                "apnea_duration_sec": sess.apnea_duration_sec,
                "hypopnea_duration_sec": sess.hypopnea_duration_sec,
                "rcs_minutes": rcs_cnt,
                "uaw_tendency_median": uaw_med_val,
                "heated_tube_level": st.get("heated_tube_level"),
                "ble_settings": st,
            }

            cur = conn.execute(
                """
                INSERT INTO sessions (
                    device_id, session_key, source_type, dir_name, sleep_date,
                    start_time_ms, end_time_ms, utc_epoch, span_seconds, usage_seconds,
                    has_waveforms, content_checksum,
                    oa_count, ca_count, oh_count, ch_count, hypopnea_count,
                    rera_count, snore_count, fl_count,
                    ahi, ahi_no_ch, oahi, cahi, oa_index, ca_index, h_index,
                    rera_index, snore_index, fl_index,
                    pressure_min, pressure_median, pressure_avg, pressure_p95, pressure_max,
                    leak_total_median, leak_total_p95, leak_total_max,
                    leak_unintentional_median, leak_unintentional_p95, leak_unintentional_max,
                    large_leak_seconds, large_leak_pct,
                    therapy_mode, prescribed_pressure, min_pressure, max_pressure,
                    ramp_minutes, ramp_pressure, comfort_level, humidifier_level,
                    mask_leak_setting, raw_metadata_json
                ) VALUES (
                    ?, ?, 'ble', ?, ?,
                    ?, ?, ?, ?, ?,
                    ?, ?,
                    ?, ?, ?, ?, ?,
                    0, ?, 0,
                    ?, ?, ?, ?, ?, ?, ?,
                    0, ?, 0,
                    ?, ?, ?, ?, ?,
                    ?, ?, ?,
                    ?, ?, ?,
                    ?, ?,
                    ?, ?, ?, ?,
                    ?, ?, ?, ?,
                    ?, ?
                )
                """,
                (
                    device_id,
                    sess.session_key,
                    f"BLE_{sess.start_ptr:08X}" if sess.start_ptr else "BLE_QSPI",
                    sess.sleep_date,
                    sess.start_time_ms,
                    sess.end_time_ms,
                    sess.start_epoch,
                    span_sec,
                    usage_sec,
                    has_waveforms,
                    sess.content_checksum,
                    oa_cnt,
                    ca_cnt,
                    oh_cnt,
                    ch_cnt,
                    hyp_cnt,
                    snore_cnt,
                    round(ahi, 3),
                    round(ahi_no_ch, 3),
                    round(oahi, 3),
                    round(cahi, 3),
                    round(oa_idx, 3),
                    round(ca_idx, 3),
                    round(h_idx, 3),
                    round(snore_idx, 3),
                    p_min,
                    p_med,
                    p_avg,
                    p_p95,
                    p_max,
                    lt_med,
                    lt_p95,
                    lt_max,
                    lu_med,
                    lu_p95,
                    lu_max,
                    large_leak_sec,
                    large_leak_pct,
                    st.get("therapy_mode"),
                    st.get("pap_pressure"),
                    st.get("min_pressure"),
                    st.get("max_pressure"),
                    st.get("ramp_minutes"),
                    st.get("comfort_pressure"),
                    st.get("comfort_level"),
                    st.get("humidifier_level"),
                    st.get("mask_leak_setting"),
                    json.dumps(raw_meta, separators=(",", ":")),
                ),
            )
            session_id = int(cur.lastrowid)

            for s_ms, e_ms, status in _build_ble_slices(sess):
                all_slices.append((session_id, s_ms, e_ms, status))

            # Sparse vectorized scan: iterate ONLY minutes that actually have AHI or snore events!
            if n_min > 0:
                ahi_mask = (sess.oa_arr | sess.ca_arr | sess.oh_arr | sess.ch_arr) != 0
                for idx_np in np.flatnonzero(ahi_mask):
                    idx = int(idx_np)
                    base_ms = sess.start_time_ms + idx * 60_000
                    minute_ahi: list[tuple[int, str]] = (
                        [(LOG_OBSTRUCTIVE_APNEA, "OA")] * int(sess.oa_arr[idx])
                        + [(LOG_CENTRAL_APNEA, "CA")] * int(sess.ca_arr[idx])
                        + [(LOG_OBSTRUCTIVE_HYPOP, "OH")] * int(sess.oh_arr[idx])
                        + [(LOG_CENTRAL_HYPOPNEA, "CH")] * int(sess.ch_arr[idx])
                    )
                    # Only the containing minute is known. Zero means unknown duration.
                    for code, etype in minute_ahi:
                        all_events.append((session_id, code, etype, base_ms, base_ms + 60_000, 0.0, 1))

                for idx_np in np.flatnonzero(sess.snore_arr > 0):
                    base_ms = sess.start_time_ms + int(idx_np) * 60_000
                    all_events.append((session_id, LOG_SNORE, "SNORE", base_ms, base_ms + 60_000, 0.0, 0))

                all_wf_rows.append(
                    _encode_1min_waveform_row(session_id, "therapy_pressure", sess.pressure_arr, sess.start_time_ms)
                )
                all_wf_rows.append(
                    _encode_1min_waveform_row(session_id, "mask_pressure", sess.pressure_arr, sess.start_time_ms)
                )
                all_wf_rows.append(
                    _encode_1min_waveform_row(session_id, "leak_total", sess.leak_total_arr, sess.start_time_ms)
                )
                all_wf_rows.append(
                    _encode_1min_waveform_row(
                        session_id, "leak_unintentional", sess.leak_unint_arr, sess.start_time_ms
                    )
                )

            affected_dates.add(sess.sleep_date)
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
                INSERT OR REPLACE INTO waveform_chunks (
                    session_id, channel, resolution, chunk_index,
                    start_ms, end_ms, sample_rate_hz, sample_count, gain, encoding, data_blob
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                all_wf_rows,
            )

        if affected_dates:
            rebuild_daily_summaries(conn, sorted(affected_dates))

        conn.execute(
            """
            INSERT INTO import_runs (
                source_type, source_path, sessions_added, sessions_updated, sessions_skipped, status, notes
            ) VALUES ('ble', ?, ?, ?, ?, 'ok', ?)
            """,
            (
                summary.archive_path or device.ble_address,
                summary.sessions_added,
                summary.sessions_updated,
                summary.sessions_skipped,
                f"BLE QSPI sync from {serial} ({device.firmware or 'n/a'})",
            ),
        )
        conn.commit()
    finally:
        conn.close()

    summary.sleep_dates = sorted(affected_dates)
    return summary


def import_ble_dump(
    dump_path: Path | str,
    *,
    db_path: Path | str = DEFAULT_DB_PATH,
    raw_dir: Path | str = DEFAULT_RAW_DIR,
) -> BleSyncSummary:
    """Replay and import an archived `ble_sync_*.json` file into nea.sqlite offline."""
    path = Path(dump_path)
    payload = _json_loads(path.read_bytes())
    if not isinstance(payload, dict) or not isinstance(payload.get("device"), dict):
        raise ValueError("This file is not a Néa Bluetooth archive.")
    dev_raw = payload["device"]
    serial = dev_raw.get("serial") or str(dev_raw.get("ble_name", "")).removesuffix("BLE")
    if not isinstance(serial, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", serial):
        raise ValueError("Missing or invalid device serial in Bluetooth archive.")
    items = payload.get("sessions")
    if not isinstance(items, list) or not items:
        raise ValueError("This Bluetooth archive contains no sessions.")
    device = BleDeviceInfo(
        ble_name=str(dev_raw.get("ble_name", "")),
        # Never use an uploaded address to select a device for a future live sync.
        ble_address="",
        serial=serial,
        model=str(dev_raw.get("model") or "Néa Auto"),
        model_code=str(dev_raw.get("model_code") or "1265R"),
        firmware=str(dev_raw.get("firmware") or ""),
        settings=dev_raw.get("settings") if isinstance(dev_raw.get("settings"), dict) else {},
    )
    sessions: dict[str, ParsedBleSession] = {}
    warnings: list[str] = []
    for index, item in enumerate(items, start=1):
        try:
            if not isinstance(item, dict) or not isinstance(item.get("raw_hex"), str):
                raise ValueError("missing session bytes")
            if len(item["raw_hex"]) > MAX_SESSION_BYTES * 2:
                raise ValueError("session is too large")
            raw = bytes.fromhex(item["raw_hex"])
            if len(raw) <= SESSION_HEADER_SIZE or (len(raw) - SESSION_HEADER_SIZE) % MINUTE_BLOCK_SIZE:
                raise ValueError("incomplete minute data")
            # Validate the bytes, independently of any flags in the JSON file.
            parsed = parse_nea_ble_session(
                raw,
                start_ptr=int(str(item.get("start_ptr", 0)), 0),
                end_ptr=int(str(item.get("end_ptr", 0)), 0),
                device_settings=device.settings,
            )
            previous = sessions.get(parsed.session_key)
            if previous is None or parsed.minute_count > previous.minute_count:
                sessions[parsed.session_key] = parsed
        except (ValueError, TypeError, OverflowError) as exc:
            warnings.append(f"Skipped Bluetooth session {index}. {exc}")

    if not sessions:
        raise ValueError(warnings[0] if warnings else "No valid Bluetooth sessions.")
    archived = path.parent.resolve() == (Path(raw_dir) / "ble").resolve() and path.match("ble_sync_*.json")
    return import_ble_sessions_to_db(
        device, list(sessions.values()), db_path=db_path, raw_dir=raw_dir,
        archive_raw=not archived, warnings=warnings,
    )


# ---------------------------------------------------------------------------
# Async bleak BLE client with early-exit scanner & incremental QSPI sync
# ---------------------------------------------------------------------------


def _format_ble_error(exc: Exception) -> BleSyncError:
    msg = str(exc)
    low = msg.lower()
    if "denied" in low or "unauthorized" in low or "not authorized" in low:
        return BleSyncError(
            "macOS Bluetooth permission denied. Run `nea-ingest` directly from your Mac "
            "Terminal (not over SSH) and enable Terminal in System Settings → Privacy & Security → Bluetooth."
        )
    if "encryption is insufficient" in low or "code=15" in low:
        return BleSyncError(
            "BLE pairing required (Encryption is insufficient). Wake the SEFAM Néa Auto screen, "
            "retry sync, and accept the macOS Bluetooth pairing prompt."
        )
    if "powered off" in low or "bluetooth is turned off" in low:
        return BleSyncError("Bluetooth is turned off on this computer. Enable Bluetooth and retry.")
    return BleSyncError(msg)


async def scan_sefam_nea_devices(
    timeout: float = 10.0, *, stop_on_first: bool = False
) -> list[dict[str, Any]]:
    """Scan nearby BLE peripherals and return discovered SEFAM Nea devices.

    When `stop_on_first=True`, halts scanning immediately upon receiving the first matching
    advertisement (~0.2-0.8s instead of waiting out the full timeout).
    """
    from bleak import BleakScanner

    matches_by_addr: dict[str, dict[str, Any]] = {}
    found_ev = asyncio.Event()

    def _on_detect(dev: Any, adv: Any) -> None:
        name = dev.name or getattr(adv, "local_name", None) or ""
        uuids = [u.lower() for u in (getattr(adv, "service_uuids", None) or [])]
        if NEA_NAME_RE.search(name) or NEA_SERVICE_UUID in uuids:
            matches_by_addr[dev.address] = {
                "name": name,
                "address": dev.address,
                "rssi": getattr(adv, "rssi", None),
                "service_uuids": uuids,
                "device": dev,
            }
            if stop_on_first:
                found_ev.set()

    try:
        async with BleakScanner(detection_callback=_on_detect):
            try:
                await asyncio.wait_for(found_ev.wait(), timeout=timeout)
            except asyncio.TimeoutError:
                pass
    except Exception as exc:  # noqa: BLE001
        raise _format_ble_error(exc) from exc

    matches = list(matches_by_addr.values())
    matches.sort(key=lambda m: (m["rssi"] is None, -(m["rssi"] or -999)))
    return matches


class SefamNeaBleClient:
    """Async context-managed read-only BLE client for SEFAM Nea Auto (0xABF0/0xABF1/0xABF2)."""

    def __init__(self, target: Any, *, name: str = "", address: str = "") -> None:
        self._target = target
        self.ble_name = name
        self.ble_address = address or (
            target if isinstance(target, str) else getattr(target, "address", "")
        )
        self._client: Any = None
        self._reassembler = BleFrameReassembler()
        self._queue: asyncio.Queue[bytes] = asyncio.Queue()
        self.mtu: int = DEFAULT_RECV_MTU

    def _on_notify(self, _sender: Any, data: bytearray) -> None:
        for frame in self._reassembler.feed(bytes(data)):
            self._queue.put_nowait(frame)

    def _drain_queue(self) -> None:
        while not self._queue.empty():
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        self._reassembler.reset()

    async def __aenter__(self) -> SefamNeaBleClient:
        from bleak import BleakClient

        self._client = BleakClient(self._target, timeout=15.0)
        try:
            await self._client.__aenter__()
        except Exception as exc:  # noqa: BLE001
            raise _format_ble_error(exc) from exc

        self.mtu = int(getattr(self._client, "mtu_size", DEFAULT_RECV_MTU) or DEFAULT_RECV_MTU)

        try:
            await self._client.start_notify(NEA_NOTIFY_UUID, self._on_notify)
        except Exception as exc:  # noqa: BLE001
            if "encryption is insufficient" in str(exc).lower() or "code=15" in str(exc).lower():
                try:
                    await self._client.read_gatt_char(NEA_NOTIFY_UUID)
                except Exception:  # noqa: BLE001
                    pass
                await asyncio.sleep(2.5)
                try:
                    await self._client.start_notify(NEA_NOTIFY_UUID, self._on_notify)
                except Exception as exc2:  # noqa: BLE001
                    await self._client.__aexit__(None, None, None)
                    raise _format_ble_error(exc2) from exc2
            else:
                await self._client.__aexit__(None, None, None)
                raise _format_ble_error(exc) from exc

        await asyncio.sleep(0.05)
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self._client is not None:
            try:
                await self._client.stop_notify(NEA_NOTIFY_UUID)
            except Exception:  # noqa: BLE001
                pass
            await self._client.__aexit__(exc_type, exc, tb)
            self._client = None

    async def send_command(self, raw_cmd: bytes, *, timeout: float = 5.0, retries: int = 2) -> bytes:
        """Send a single read-only '@' command and await its validated response frame."""
        wire = nea_compute_command(raw_cmd)
        chunks = ble_chunk_command(wire)
        last_err: Exception | None = None

        for attempt in range(retries):
            self._drain_queue()
            for chunk in chunks:
                await self._client.write_gatt_char(NEA_WRITE_UUID, chunk, response=False)
                if len(chunks) > 1:
                    await asyncio.sleep(0.015)
            try:
                frame = await asyncio.wait_for(self._queue.get(), timeout=timeout)
                chk_ok, is_err = verify_nea_frame(frame)
                if chk_ok and not is_err:
                    return frame
                last_err = BleSyncError(
                    f"Device returned invalid/error frame for {raw_cmd[:2]!r} "
                    f"(chk_ok={chk_ok}, err={is_err}, hex={frame.hex()})"
                )
            except asyncio.TimeoutError:
                last_err = BleSyncError(f"Timeout waiting for {raw_cmd[:2]!r} (attempt {attempt + 1})")
            await asyncio.sleep(0.08)

        raise last_err or BleSyncError(f"Failed to execute {raw_cmd[:2]!r}")

    async def read_block(self, addr: int, size: int, *, timeout: float = 6.0, retries: int = 2) -> bytes:
        """Execute @U ReadDeviceBlockCommand(addr, size) and collect multi-frame response."""
        raw_cmd = b"@U" + struct.pack(">IH", addr, size)
        wire = nea_compute_command(raw_cmd)
        chunks = ble_chunk_command(wire)
        last_err: Exception | None = None

        for attempt in range(retries):
            self._drain_queue()
            for chunk in chunks:
                await self._client.write_gatt_char(NEA_WRITE_UUID, chunk, response=False)
                if len(chunks) > 1:
                    await asyncio.sleep(0.01)

            out = bytearray()
            first = True
            deadline = time.monotonic() + timeout
            bad_frame = False

            while time.monotonic() < deadline:
                wait_s = min(0.08 if len(out) >= size else 2.5, max(0.02, deadline - time.monotonic()))
                try:
                    frame = await asyncio.wait_for(self._queue.get(), timeout=wait_s)
                except asyncio.TimeoutError:
                    if len(out) >= size:
                        break
                    last_err = BleSyncError(
                        f"@U timeout at 0x{addr:08x} ({len(out)}/{size}B, attempt {attempt + 1})"
                    )
                    bad_frame = True
                    break

                chk_ok, is_err = verify_nea_frame(frame)
                if not chk_ok or is_err:
                    last_err = BleSyncError(
                        f"@U error/checksum fail at 0x{addr:08x} (chk_ok={chk_ok}, err={is_err})"
                    )
                    bad_frame = True
                    break

                if len(out) >= size and len(frame) <= 10:
                    break

                if first:
                    out.extend(frame[7:-2])
                    first = False
                else:
                    out.extend(frame[5:-2])

            if not bad_frame and len(out) >= size:
                return bytes(out[:size])
            await asyncio.sleep(0.08)

        raise last_err or BleSyncError(f"Failed to read {size}B at 0x{addr:08x}")

    async def read_memory_range(
        self,
        start_addr: int,
        end_addr: int,
        ram: RamLayout,
    ) -> bytes:
        """Read a contiguous or circularly wrapped QSPI range [start_addr .. end_addr)."""
        chunk_sz = min(MAX_READ_BLOCK_SIZE, max(32, (self.mtu - 4) // 2))

        async def _read_linear(s: int, e: int) -> bytes:
            total = e - s
            if total <= 0:
                return b""
            if total > MAX_SESSION_BYTES:
                raise BleSyncError(f"Refusing oversized QSPI read ({total} bytes at 0x{s:08x})")
            buf = bytearray()
            cur = s
            while cur < e:
                n = min(chunk_sz, e - cur)
                buf.extend(await self.read_block(cur, n))
                cur += n
            return bytes(buf)

        if end_addr >= start_addr:
            return await _read_linear(start_addr, end_addr)
        part1 = await _read_linear(start_addr, ram.buffer_end)
        part2 = await _read_linear(ram.session_buffer_addr, end_addr)
        return part1 + part2

    async def read_device_info(self) -> tuple[BleDeviceInfo, bytes]:
        """Read device identity, firmware, settings, RAM layout, and current session struct."""
        dev_type = parse_device_type(await self.send_command(b"@g"))
        serial = parse_serial(await self.send_command(b"@&"))
        firmware = parse_firmware(await self.send_command(b"@i"))
        hours = parse_hour_meter(await self.send_command(b"@+"))
        settings = parse_device_settings(await self.send_command(b"@!"))
        ram = parse_ram_size_adr(await self.send_command(b"@Y"))
        cur_sess_frame = await self.send_command(b"@C")
        cur_sess_header = cur_sess_frame[5:-2]

        model = DEVICE_TYPE_NAMES.get(dev_type or 0, "Néa Auto")
        model_code = serial[:5] if len(serial) >= 5 else "1265R"

        info = BleDeviceInfo(
            ble_name=self.ble_name,
            ble_address=self.ble_address,
            serial=serial,
            model=model,
            model_code=model_code,
            device_type_byte=dev_type,
            firmware=firmware,
            hour_meter_seconds=hours,
            settings=settings,
            ram_layout=ram,
        )
        return info, cur_sess_header

    async def read_all_sessions(
        self,
        *,
        max_sessions: int = 100,
        existing_keys: set[str] | None = None,
        full_resync: bool = False,
        progress_cb: Callable[[str], None] | None = None,
    ) -> tuple[BleDeviceInfo, list[ParsedBleSession], list[str], bool]:
        """Walk the QSPI ring buffer backwards, reusing headers and stopping on already-imported sessions."""
        info, cur_header = await self.read_device_info()
        ram = info.ram_layout
        assert ram is not None
        warnings: list[str] = []
        incremental_stopped = False

        if not is_valid_nea_session_header(cur_header):
            warnings.append("Current session struct (@C) did not contain a 0xFEA1 header")
            return info, [], warnings, False

        start_ptr = struct.unpack_from("<I", cur_header, 4)[0]
        end_ptr = ram.last_session_pointer
        buffer_turn = False
        visited: set[int] = set()
        sessions: list[ParsedBleSession] = []

        if progress_cb:
            mode_lbl = "full" if full_resync or not existing_keys else "incremental"
            progress_cb(
                f"Connected to {info.serial} ({info.firmware}), QSPI lastPtr=0x{end_ptr:08x}, "
                f"walking ({mode_lbl}) from 0x{start_ptr:08x}..."
            )

        while len(sessions) < max_sessions:
            if start_ptr == end_ptr:
                break
            if not ram.contains(start_ptr) or start_ptr in visited:
                break
            if buffer_turn and ram.last_session_pointer > start_ptr:
                break

            visited.add(start_ptr)

            if end_ptr >= start_ptr:
                sess_len = end_ptr - start_ptr
            else:
                sess_len = (ram.buffer_end - start_ptr) + (end_ptr - ram.session_buffer_addr)

            if sess_len < SESSION_HEADER_SIZE or sess_len > MAX_SESSION_BYTES:
                warnings.append(
                    f"Stopped ring walk at 0x{start_ptr:08x}: unexpected session size {sess_len}B"
                )
                break

            # Read the 79-byte header ONCE (handles circular wrap right inside header too)
            hdr_end = ram.advance(start_ptr, SESSION_HEADER_SIZE)
            if start_ptr + SESSION_HEADER_SIZE <= ram.buffer_end:
                hdr_bytes = await self.read_block(start_ptr, SESSION_HEADER_SIZE)
            else:
                hdr_bytes = await self.read_memory_range(start_ptr, hdr_end, ram)

            if not is_valid_nea_session_header(hdr_bytes):
                break

            # Incremental fast-stop: if this session's epoch is already stored, every older one is too!
            start_epoch = struct.unpack_from("<I", hdr_bytes, 10)[0]
            skey = f"ble_qspi:{start_epoch}"
            if not full_resync and existing_keys and skey in existing_keys:
                incremental_stopped = True
                if progress_cb:
                    progress_cb(
                        f"  Reached already-synced session {skey}; stopping early "
                        f"(fetched {len(sessions)} new session(s))."
                    )
                break

            # Reuse `hdr_bytes` and transfer ONLY the remaining body bytes [hdr_end .. end_ptr)
            raw = b""
            parsed: ParsedBleSession | None = None
            for attempt in range(2):
                if attempt == 0:
                    if sess_len > SESSION_HEADER_SIZE:
                        body = await self.read_memory_range(hdr_end, end_ptr, ram)
                        raw = hdr_bytes + body
                    else:
                        raw = hdr_bytes
                else:
                    # On checksum retry, re-read full session cleanly
                    raw = await self.read_memory_range(start_ptr, end_ptr, ram)

                if is_valid_nea_session(raw):
                    parsed = parse_nea_ble_session(
                        raw,
                        start_ptr=start_ptr,
                        end_ptr=end_ptr,
                        verify_checksum=True,
                        device_settings=info.settings,
                    )
                    break
                if attempt == 0:
                    await asyncio.sleep(0.1)

            if parsed is None:
                warnings.append(
                    f"Session at 0x{start_ptr:08x} ({len(raw)}B) failed checksum; stopping ring walk"
                )
                break

            sessions.append(parsed)
            if progress_cb:
                progress_cb(
                    f"  [{len(sessions)}] {parsed.sleep_date} "
                    f"{parsed.local_start.strftime('%H:%M')} · "
                    f"{parsed.useful_duration_sec / 3600:.2f}h · {parsed.minute_count} min"
                )

            if not buffer_turn and end_ptr < start_ptr:
                buffer_turn = True

            next_start = parsed.prev_ptr
            end_ptr = start_ptr
            start_ptr = next_start

        sessions.reverse()
        return info, sessions, warnings, incremental_stopped

    async def probe_qspi_extra(self) -> dict[str, Any]:
        """Read-only probe of @w structs, @N session table, and QSPI addresses beyond 0x60180000."""
        out: dict[str, Any] = {}
        try:
            out["struct_data"] = parse_struct_data(await self.send_command(b"@w"))
        except Exception as exc:  # noqa: BLE001
            out["struct_data_error"] = str(exc)

        try:
            out["session_table_info"] = parse_session_table_info(await self.send_command(b"@N"))
        except Exception as exc:  # noqa: BLE001
            out["session_table_error"] = str(exc)

        struct_dumps: dict[str, str] = {}
        for name in ("machineCharacteristics", "globalObservance", "config"):
            meta = (out.get("struct_data") or {}).get(name)
            if meta and 0 < meta["size"] <= 256 and meta["addr"] > 0:
                try:
                    data = await self.read_block(meta["addr"], meta["size"])
                    struct_dumps[name] = data.hex()
                except Exception as exc:  # noqa: BLE001
                    struct_dumps[name] = f"ERR: {exc}"
        out["struct_dumps"] = struct_dumps

        qspi_checks: dict[str, Any] = {}
        for probe_addr in (0x60180000, 0x60180100, 0x60200000, 0x60400000):
            key = f"0x{probe_addr:08x}"
            try:
                blk = await self.read_block(probe_addr, 64)
                unique = set(blk)
                qspi_checks[key] = {
                    "hex": blk.hex(),
                    "all_ff": unique == {0xFF},
                    "all_zero": unique == {0x00},
                    "ascii": "".join(chr(b) if 32 <= b <= 126 else "." for b in blk),
                }
            except Exception as exc:  # noqa: BLE001
                qspi_checks[key] = {"error": str(exc)}
        out["qspi_beyond_ring"] = qspi_checks

        try:
            out["live_snapshot"] = parse_live_snapshot(await self.send_command(b"@k"))
        except Exception as exc:  # noqa: BLE001
            out["live_snapshot_error"] = str(exc)

        return out

    async def read_live_snapshot(self) -> dict[str, Any]:
        return parse_live_snapshot(await self.send_command(b"@k"))


def _load_ble_sync_state(db_path: Path | str) -> tuple[str | None, set[str]]:
    """Load cached BLE device address and existing BLE session keys from SQLite."""
    p = Path(db_path)
    if not p.is_file():
        return None, set()
    conn = get_connection(p)
    try:
        dev = conn.execute(
            "SELECT ble_address FROM devices WHERE ble_address IS NOT NULL AND ble_address != '' "
            "ORDER BY last_imported_at DESC LIMIT 1"
        ).fetchone()
        cached_addr = str(dev["ble_address"]) if dev else None
        keys = {
            str(r["session_key"])
            for r in conn.execute(
                "SELECT session_key, raw_metadata_json FROM sessions WHERE source_type = 'ble'"
            ).fetchall() if session_metadata(r).get("stats_version") == BLE_STATS_VERSION
        }
        return cached_addr, keys
    except sqlite3.OperationalError:
        return None, set()
    finally:
        conn.close()


async def _resolve_target(address: str | None, scan_timeout: float) -> tuple[Any, str, str]:
    if address:
        return address, address, address
    found = await scan_sefam_nea_devices(timeout=scan_timeout, stop_on_first=True)
    if not found:
        raise BleSyncError(
            "No SEFAM Néa Auto found over Bluetooth. Wake the CPAP screen, confirm Bluetooth "
            "is ON in the Néa menu, and ensure your computer is within range."
        )
    best = found[0]
    return best["device"], best["name"], best["address"]


async def sync_nea_ble(
    *,
    address: str | None = None,
    db_path: Path | str = DEFAULT_DB_PATH,
    raw_dir: Path | str = DEFAULT_RAW_DIR,
    max_sessions: int = 100,
    scan_timeout: float = 10.0,
    probe_qspi: bool = False,
    full_resync: bool = False,
    archive_raw: bool = True,
    progress_cb: Callable[[str], None] | None = None,
) -> BleSyncSummary:
    """Connect to SEFAM Nea Auto over BLE, pull new QSPI sessions incrementally, and import to SQLite."""
    init_db(db_path)
    cached_addr, existing_keys = _load_ble_sync_state(db_path)

    async def _run_with_target(target: Any, name: str, addr: str) -> BleSyncSummary:
        if progress_cb:
            progress_cb(f"Connecting to SEFAM Néa Auto '{name}' ({addr})...")
        async with SefamNeaBleClient(target, name=name, address=addr) as client:
            info, sessions, warnings, inc_stopped = await client.read_all_sessions(
                max_sessions=max_sessions,
                existing_keys=None if full_resync else existing_keys,
                full_resync=full_resync,
                progress_cb=progress_cb,
            )
            qspi_probe = await client.probe_qspi_extra() if probe_qspi else None

        return import_ble_sessions_to_db(
            info,
            sessions,
            db_path=db_path,
            raw_dir=raw_dir,
            archive_raw=archive_raw,
            qspi_probe=qspi_probe,
            warnings=warnings,
            incremental_stopped=inc_stopped,
        )

    # Fast path: if no explicit address given, try cached BLE UUID directly (skips scan completely!)
    if not address and cached_addr:
        try:
            return await _run_with_target(cached_addr, cached_addr, cached_addr)
        except BleSyncError:
            if progress_cb:
                progress_cb("Cached BLE address unreachable; falling back to fast BLE scan...")

    target, name, addr = await _resolve_target(address, scan_timeout)
    return await _run_with_target(target, name, addr)


async def record_ble_live(
    *,
    address: str | None = None,
    raw_dir: Path | str = DEFAULT_RAW_DIR,
    duration_sec: float = 30.0,
    hz: float = 5.0,
    scan_timeout: float = 10.0,
    sample_cb: Callable[[dict[str, Any]], None] | None = None,
) -> tuple[Path, int]:
    """Poll @k ReadDeviceSnapshotCommand in real time and save JSONL samples to ./data/raw/ble/."""
    target, name, addr = await _resolve_target(address, scan_timeout)
    ble_dir = Path(raw_dir) / "ble"
    ble_dir.mkdir(parents=True, exist_ok=True)

    period = 1.0 / max(0.5, min(20.0, hz))
    count = 0

    async with SefamNeaBleClient(target, name=name, address=addr) as client:
        serial = parse_serial(await client.send_command(b"@&")) or name.replace("BLE", "") or "1265R"
        ts_tag = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = ble_dir / f"ble_live_{serial}_{ts_tag}.jsonl"

        t_end = time.monotonic() + duration_sec
        with out_path.open("w", encoding="utf-8") as fh:
            while time.monotonic() < t_end:
                t0 = time.monotonic()
                snap = await client.read_live_snapshot()
                snap["ts_utc"] = datetime.now(timezone.utc).isoformat()
                snap["serial"] = serial
                fh.write(json.dumps(snap) + "\n")
                fh.flush()
                count += 1
                if sample_cb:
                    sample_cb(snap)
                sleep_s = period - (time.monotonic() - t0)
                if sleep_s > 0:
                    await asyncio.sleep(sleep_s)

    return out_path, count


def export_csv_bundle(
    out_dir: Path | str,
    *,
    db_path: Path | str = DEFAULT_DB_PATH,
    raw_dir: Path | str = DEFAULT_RAW_DIR,
) -> dict[str, Any]:
    """Fast vectorized CSV export of nightly summaries, minute-by-minute telemetry, and events."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    # Select the same primary recordings used by the report. An archive folder may
    # contain superseded versions or entirely unrelated devices and databases.
    init_db(db_path)
    conn = get_connection(db_path)
    try:
        conn.execute("BEGIN")
        rows = conn.execute(
            """
            SELECT s.*, d.serial AS device_serial
            FROM daily_session_links l JOIN sessions s ON s.id = l.session_id
            JOIN devices d ON d.id = s.device_id
            ORDER BY s.start_time_ms, s.id
            """
        ).fetchall()
        rows = [reporting_session(row) for row in rows]
        ev_rows = conn.execute(
            """
            SELECT s.id AS session_id, s.sleep_date, s.source_type, s.start_time_ms, e.event_type,
                   e.start_ms, e.end_ms, e.duration_sec, e.counts_for_ahi
            FROM respiratory_events e JOIN daily_session_links l ON l.session_id = e.session_id
            JOIN sessions s ON s.id = e.session_id
            WHERE s.source_type != 'ble' OR e.counts_for_ahi = 1
            ORDER BY e.end_ms, e.id
            """
        ).fetchall()
    finally:
        conn.close()

    wanted = {
        (r["device_serial"], r["session_key"], r["content_checksum"]): r["id"]
        for r in rows if r["source_type"] == "ble" and r["has_waveforms"]
    }
    devices = {key[0] for key in wanted}
    ble_sessions: dict[int, ParsedBleSession] = {}
    for jf in sorted((Path(raw_dir) / "ble").glob("ble_sync_*.json"), reverse=True):
        if not wanted:
            break
        try:
            payload = _json_loads(jf.read_bytes())
            device = payload["device"]
            serial = device.get("serial") or device.get("ble_name", "").replace("BLE", "") or "1265R_BLE"
            if serial not in devices or not isinstance(payload.get("sessions"), list):
                continue
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            continue
        for item in payload["sessions"]:
            try:
                raw = bytes.fromhex(item["raw_hex"])
                sess = parse_nea_ble_session(
                    raw, verify_checksum=True, device_settings=device.get("settings"),
                )
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
            session_id = wanted.pop((serial, sess.session_key, sess.content_checksum), None)
            if session_id is not None:
                ble_sessions[session_id] = sess

    summary_path = out / "nea_nightly_summary.csv"
    summary_cols = [
        "sleep_date",
        "source_type",
        "start_time",
        "end_time",
        "usage_hours",
        "span_hours",
        "ahi",
        "oahi",
        "cahi",
        "oa_count",
        "ca_count",
        "oh_count",
        "ch_count",
        "hypopnea_count",
        "oa_index",
        "ca_index",
        "h_index",
        "snore_count",
        "snore_index",
        "pressure_min",
        "pressure_median",
        "pressure_avg",
        "pressure_p95",
        "pressure_max",
        "leak_total_median",
        "leak_total_p95",
        "leak_total_max",
        "leak_unintentional_median",
        "leak_unintentional_p95",
        "leak_unintentional_max",
        "large_leak_minutes",
        "large_leak_pct",
        "therapy_mode",
        "min_pressure_setting",
        "max_pressure_setting",
        "cpap_pressure_setting",
        "ramp_minutes",
        "comfort_level_ccplus",
        "humidifier_level",
        "mask_leak_setting_lpm",
    ]
    with summary_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(summary_cols)
        for r in rows:
            bs = ble_sessions.get(r["id"])
            if not r["has_waveforms"]:
                start_s = end_s = ""
            elif bs is not None:
                start_s = bs.local_start.strftime("%Y-%m-%d %H:%M:%S")
                end_s = (bs.local_start + timedelta(seconds=r["span_seconds"])).strftime(
                    "%Y-%m-%d %H:%M:%S"
                )
            else:
                start_s = datetime.fromtimestamp(r["start_time_ms"] / 1000.0).strftime(
                    "%Y-%m-%d %H:%M:%S"
                )
                end_s = datetime.fromtimestamp(r["end_time_ms"] / 1000.0).strftime(
                    "%Y-%m-%d %H:%M:%S"
                )
            w.writerow(
                [
                    r["sleep_date"],
                    r["source_type"],
                    start_s,
                    end_s,
                    round(float(r["usage_seconds"] or 0.0) / 3600.0, 3),
                    round(float(r["span_seconds"] or 0.0) / 3600.0, 3),
                    r["ahi"] if r["has_ahi"] else None,
                    *[
                        r[key] if r["has_waveforms"] and r["has_ahi"] else None
                        for key in (
                            "oahi", "cahi", "oa_count", "ca_count", "oh_count", "ch_count",
                            "hypopnea_count", "oa_index", "ca_index", "h_index", "snore_count", "snore_index",
                        )
                    ],
                    r["pressure_min"],
                    r["pressure_median"],
                    r["pressure_avg"],
                    r["pressure_p95"],
                    r["pressure_max"],
                    r["leak_total_median"],
                    r["leak_total_p95"],
                    r["leak_total_max"],
                    r["leak_unintentional_median"],
                    r["leak_unintentional_p95"],
                    r["leak_unintentional_max"],
                    round(r["large_leak_seconds"] / 60, 2) if r["has_large_leak"] else None,
                    r["large_leak_pct"] if r["has_large_leak"] else None,
                    r["therapy_mode"],
                    r["min_pressure"],
                    r["max_pressure"],
                    r["prescribed_pressure"],
                    r["ramp_minutes"],
                    r["comfort_level"],
                    r["humidifier_level"],
                    r["mask_leak_setting"],
                ]
            )

    minutes_path = out / "nea_minute_by_minute.csv"
    minute_count = 0
    ordered_ble = sorted(ble_sessions.values(), key=lambda s: s.start_epoch)

    # Stream formatted CSV lines directly from contiguous NumPy arrays (zero BleMinuteRecord allocs!)
    with minutes_path.open("w", newline="", encoding="utf-8") as fh:
        fh.write(
            "sleep_date,timestamp_local,minute_index,pressure_cmh2o,leak_total_lpm,"
            "leak_unintentional_lpm,obstructive_apneas,central_apneas,obstructive_hypopneas,"
            "central_hypopneas,snore_count,upper_airway_tendency,cheyne_stokes_rcs,"
            "ramp_active,mask_off,no_breathing,settings_changed,run_number,useful_minute\n"
        )
        hhmm_tbl = _HHMM_TABLE
        for s in ordered_ble:
            n = s.minute_count
            if n == 0:
                continue
            sdate = s.sleep_date
            p_vals = np.round(s.pressure_tenths.astype(np.float64) * 0.1, 1).tolist()
            leak_ok = ((s.leak_raw_arr < 255) & (~s.mask_disc_arr)).tolist()
            lt_vals = np.round(s.leak_total_arr.astype(np.float64), 2).tolist()
            lu_vals = np.round(s.leak_unint_arr.astype(np.float64), 2).tolist()
            oa_l = s.oa_arr.tolist()
            ca_l = s.ca_arr.tolist()
            oh_l = s.oh_arr.tolist()
            ch_l = s.ch_arr.tolist()
            sn_l = s.snore_arr.tolist()
            uaw_l = s.uaw_arr.tolist()
            rcs_l = s.rcs_arr.tolist()
            rm_l = s.ramp_arr.astype(np.uint8).tolist()
            md_l = s.mask_disc_arr.astype(np.uint8).tolist()
            nb_l = s.no_breath_arr.astype(np.uint8).tolist()
            sc_l = s.settings_chg_arr.astype(np.uint8).tolist()
            rn_l = s.run_arr.tolist()
            us_l = s.useful_arr.astype(np.uint8).tolist()

            start_day_ord = s.local_start.toordinal()
            start_mod = s.local_start.hour * 60 + s.local_start.minute
            # Build exact day prefix per contiguous calendar-day segment (usually 1 or 2 segments/night!)
            lines: list[str] = []
            seg_i = 0
            while seg_i < n:
                tot = start_mod + seg_i
                day_off = tot // 1440
                mod_start = tot - day_off * 1440
                seg_len = min(n - seg_i, 1440 - mod_start)
                seg_end = seg_i + seg_len
                prefix = f"{sdate},{datetime.fromordinal(start_day_ord + day_off).strftime('%Y-%m-%d')} "
                lines.extend(
                    f"{prefix}{hhmm_tbl[mod_start + (i - seg_i)]},{i},{p_vals[i]},"
                    f"{lt_vals[i] if leak_ok[i] else ''},{lu_vals[i] if leak_ok[i] else ''},"
                    f"{oa_l[i]},{ca_l[i]},{oh_l[i]},{ch_l[i]},{sn_l[i]},{uaw_l[i]},{rcs_l[i]},"
                    f"{rm_l[i]},{md_l[i]},{nb_l[i]},{sc_l[i]},{rn_l[i]},{us_l[i]}\n"
                    for i in range(seg_i, seg_end)
                )
                seg_i = seg_end
            fh.writelines(lines)
            minute_count += n

    # BLE records counts per minute. Do not export the artificial sub-minute marker
    # positions used for display as measured event times or durations.
    ble_counts: dict[tuple[int, int, str], int] = {}
    for er in ev_rows:
        if er["source_type"] == "ble":
            idx = (er["start_ms"] - er["start_time_ms"]) // 60_000
            key = (er["session_id"], idx, er["event_type"])
            ble_counts[key] = ble_counts.get(key, 0) + 1

    events_path = out / "nea_events.csv"
    with events_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow([
            "sleep_date", "minute_local", "event_type", "count_in_minute", "pressure_cmh2o",
            "leak_unintentional_lpm", "start_local", "end_local", "duration_sec", "counts_for_ahi",
            "source_type",
        ])
        for er in ev_rows:
            if er["source_type"] == "ble":
                idx = (er["start_ms"] - er["start_time_ms"]) // 60_000
                count = ble_counts.pop((er["session_id"], idx, er["event_type"]), 0)
                if not count:
                    continue
                bs = ble_sessions.get(er["session_id"])
                start = bs.local_start if bs else datetime.fromtimestamp(er["start_time_ms"] / 1000)
                minute = (start + timedelta(minutes=idx)).strftime("%Y-%m-%d %H:%M")
                pressure = leak = None
                if bs and 0 <= idx < bs.minute_count:
                    pressure = round(int(bs.pressure_tenths[idx]) * 0.1, 1)
                    if np.isfinite(bs.leak_unint_arr[idx]):
                        leak = round(float(bs.leak_unint_arr[idx]), 2)
                w.writerow([
                    er["sleep_date"], minute, er["event_type"], count, pressure, leak,
                    None, None, None, er["counts_for_ahi"], er["source_type"],
                ])
            else:
                w.writerow([
                    er["sleep_date"], None, er["event_type"], None, None, None,
                    datetime.fromtimestamp(er["start_ms"] / 1000).strftime("%Y-%m-%d %H:%M:%S"),
                    datetime.fromtimestamp(er["end_ms"] / 1000).strftime("%Y-%m-%d %H:%M:%S"),
                    er["duration_sec"], er["counts_for_ahi"], er["source_type"],
                ])

    return {
        "out_dir": str(out),
        "sessions_exported": len(rows),
        "minutes_exported": minute_count,
        "events_exported": len(ev_rows),
        "files": [str(summary_path), str(minutes_path), str(events_path)],
    }
