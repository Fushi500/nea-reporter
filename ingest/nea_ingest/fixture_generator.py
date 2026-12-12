"""Synthetic SEFAM Nea Auto (1265R / REF M-117012) SD card and Bluetooth fixture generator.

Generates byte-accurate SEFAM SD card directories (<root>/1265R/<serial>/DATA_nnn/)
conforming to docs/sefam-format.md so the entire ingestion, SQLite, API, and 60fps
waveform pipeline can be verified end-to-end without a physical SD card mounted.
"""

from __future__ import annotations

import math
import struct
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

from .sefam_parser import (
    INVALID_SAMPLE,
    LOG_CENTRAL_APNEA,
    LOG_CENTRAL_HYPOPNEA,
    LOG_DEVICE_LIMITS,
    LOG_FLOW_LIMITATION,
    LOG_OBSTRUCTIVE_APNEA,
    LOG_OBSTRUCTIVE_HYPOP,
    LOG_RECORD_LEN,
    LOG_SETTINGS_CHANGE,
    LOG_SNORE,
    MODE_AUTO_PRESSURE,
    NO_PRESCRIBED_PRESSURE,
    RECORD_SECONDS,
    xor_header,
)


def encode_channel_header(serial: str, local_start: datetime, utc_epoch: int, fmt_ver: int = 3) -> bytes:
    """Build 71-byte XOR-0xBF channel header."""
    serial_field = serial[:20].ljust(20, " ")
    stamp = local_start.strftime("%y%m%d%H%M%S")
    hex32 = f"{utc_epoch:016X}A5C39E1F00001265"
    plain = f"#{fmt_ver:02d}/{serial_field}/{stamp}/{hex32}/".encode("ascii")
    assert len(plain) == 71
    return xor_header(plain)


def encode_log_header(serial: str, local_start: datetime, fmt_ver: int = 3) -> bytes:
    """Build 38-byte XOR-0xBF .LOG header."""
    serial_field = serial[:20].ljust(20, " ")
    stamp = local_start.strftime("%y%m%d%H%M%S")
    plain = f"#{fmt_ver:02d}/{serial_field}/{stamp}/".encode("ascii")
    assert len(plain) == 38
    return xor_header(plain)


def encode_channel_records(
    samples: np.ndarray,
    freq_hz: int,
    skip_record_index: int | None = None,
) -> bytes:
    """Pack uint8 samples into 10-second records: [samples][checksum8][seq16_BE]."""
    sample_bytes = freq_hz * RECORD_SECONDS
    n_records = len(samples) // sample_bytes
    trimmed = samples[: n_records * sample_bytes].reshape(n_records, sample_bytes)

    parts: list[bytes] = []
    seq = 1
    for i in range(n_records):
        if skip_record_index is not None and i == skip_record_index:
            seq = (seq + 1) & 0xFFFF
            continue
        rec_bytes = trimmed[i].tobytes()
        checksum = int(trimmed[i].sum(dtype=np.uint32) & 0xFF)
        parts.append(rec_bytes + struct.pack(">BH", checksum, seq))
        seq = (seq + 1) & 0xFFFF
    return b"".join(parts)


def encode_log_record(utc_seconds: int, code: int, arg: int = 0, payload: bytes = b"") -> bytes:
    """Pack a 49-byte plaintext .LOG record (uint32 LE epoch, uint32 zero, uint8 code, uint16 BE arg, 38B payload)."""
    pad = payload[:38].ljust(38, b"\x00")
    rec = struct.pack("<IIB", utc_seconds, 0, code) + struct.pack(">H", arg) + pad
    assert len(rec) == LOG_RECORD_LEN
    return rec


def build_settings_log_record(
    utc_seconds: int,
    min_p: float = 6.0,
    max_p: float = 15.0,
    ramp_p: float = 4.5,
    patient_ramp_min: int = 15,
    practitioner_ramp_min: int = 30,
    i_ramp: bool = False,
    cc_level: int = 2,
    circuit_mm: int = 15,
    humidifier_level: int = 4,
    mask_leak_lpm: int = 34,
    heated_tube_candidate: int = 5,
) -> bytes:
    """Construct a valid code-2 therapy settings .LOG record matching docs/sefam-format.md."""
    arg = (NO_PRESCRIBED_PRESSURE << 8) | (0x80 | (mask_leak_lpm & 0x7F))
    ramp_mode = 0x19 | (0x04 if i_ramp else 0x00)  # bit 3 set, bit 4 locked, bit 2 = I.Ramp
    if cc_level > 0:
        cc_bits = (((cc_level - 1) & 0x03) << 6) | 0x38
    else:
        cc_bits = 0x00
    packed_cc_circuit = cc_bits | (0x01 if circuit_mm == 15 else 0x00)

    payload = bytes(
        [
            int(round(ramp_p * 10)),
            patient_ramp_min,
            practitioner_ramp_min,
            ramp_mode,
            int(round(max_p * 10)),
            int(round(min_p * 10)),
            MODE_AUTO_PRESSURE,
            60,
            130,
            200,
            packed_cc_circuit,
            humidifier_level,
            heated_tube_candidate,
            3,
            0,
        ]
    )
    return encode_log_record(utc_seconds, LOG_SETTINGS_CHANGE, arg, payload)


def build_device_limits_log_record(utc_seconds: int) -> bytes:
    """Build a code-13 device limits snapshot (4.0 / 10.0 / 20.0) that must NOT overwrite settings."""
    payload = bytes([1, 0, 3, 40, 100, 200, 0, 7, 1]) + b"572954"
    return encode_log_record(utc_seconds, LOG_DEVICE_LIMITS, 0, payload)


def build_ini_content(serial: str, local_start: datetime) -> str:
    """Generate plaintext DATA_nnn.INI matching a SEFAM Nea Auto card."""
    return (
        "[Create Info]\n"
        "Created By=NEA_AUTO \n"
        "Version=VER :A010400\n"
        f"Serial={serial}\n"
        "\n"
        "[Start Record]\n"
        f"Year={local_start.year}\n"
        f"Month={local_start.month}\n"
        f"Day={local_start.day}\n"
        f"Hour={local_start.hour}\n"
        f"Min={local_start.minute}\n"
        f"Sec={local_start.second}\n"
        "\n"
        "[Chan0]\nName=FLW\nType=0\nUnit=L/min\nMin=-180\nMax=280\nFreq=10\nBit=8\n"
        "[Chan1]\nName=PRE\nType=0\nUnit=cmH20\nMin=0\nMax=25\nFreq=5\nBit=8\n"
        "[Chan2]\nName=LK\nType=0\nUnit=L/min\nMin=0\nMax=153\nFreq=1\nBit=8\n"
        "[Chan3]\nName=DET\nType=0\nUnit=\nMin=0\nMax=255\nFreq=10\nBit=8\n"
        "[Chan4]\nName=NSD\nType=0\nUnit=\nMin=0\nMax=255\nFreq=10\nBit=8\n"
        "[Chan5]\nName=SPO\nType=0\nUnit=%\nMin=0\nMax=100\nFreq=1\nBit=8\n"
        "[Chan6]\nName=HRT\nType=0\nUnit=bpm\nMin=0\nMax=255\nFreq=1\nBit=8\n"
        "[Chan7]\nName=PLS\nType=0\nUnit=\nMin=0\nMax=65535\nFreq=75\nBit=16\n"
        "[Chan8]\nName=POS\nType=0\nUnit=\nMin=0\nMax=255\nFreq=1\nBit=8\n"
        "[Chan9]\nName=THO\nType=0\nUnit=\nMin=0\nMax=255\nFreq=10\nBit=8\n"
        "[Chan10]\nName=ABD\nType=0\nUnit=\nMin=0\nMax=255\nFreq=10\nBit=8\n"
        "[Chan11]\nName=STS\nType=0\nUnit=\nMin=0\nMax=255\nFreq=1\nBit=8\n"
    )


def generate_synthetic_nea_card(
    output_root: Path | str,
    nights: int = 14,
    serial_digits: str = "00482917",
    base_end_date: datetime | None = None,
    seed: int = 42,
    duration_scale: float = 1.0,
) -> Path:
    """Create a realistic synthetic SEFAM Nea Auto SD card tree at <output_root>/1265R/<serial>/."""
    rng = np.random.default_rng(seed)
    root = Path(output_root)
    model_code = "1265R"
    full_serial = f"{model_code}{serial_digits}"
    serial_dir = root / model_code / serial_digits
    serial_dir.mkdir(parents=True, exist_ok=True)

    # Write small placeholder .RAM/.BKP files (like real Nea encrypted blobs)
    ram_preamble = b"\x4c\x00\x00\x01" + struct.pack("<I", 1765000000) + bytes(66)
    (serial_dir / f"{serial_digits}.RAM").write_bytes(ram_preamble + rng.integers(0, 256, 2048, dtype=np.uint8).tobytes())
    (serial_dir / f"{serial_digits}.BKP").write_bytes(ram_preamble + rng.integers(0, 256, 2048, dtype=np.uint8).tobytes())

    end_ref = base_end_date or datetime(2026, 12, 9, 7, 0, 0)
    flw_gain = 460.0 / 255.0
    flw_zero = 180.0 / flw_gain

    for idx in range(nights):
        night_offset = nights - 1 - idx
        night_date = (end_ref - timedelta(days=night_offset + 1)).date()
        start_hour = 22 if idx % 3 != 0 else 23
        start_min = int(rng.integers(5, 55))
        local_start = datetime(night_date.year, night_date.month, night_date.day, start_hour, start_min, 0)
        utc_epoch = int(local_start.replace(tzinfo=timezone.utc).timestamp())

        # Realistic night duration: mostly 6.2-8.1h, with 1 short non-compliant night (~3.4h)
        if idx == 4 and nights >= 7:
            base_hours = 3.4
        else:
            base_hours = float(rng.uniform(6.2, 8.1))
        total_seconds = max(120, int(round(base_hours * 3600 * duration_scale / 10.0)) * 10)
        n_10hz = total_seconds * 10
        n_5hz = total_seconds * 5
        n_1hz = total_seconds

        t10 = np.arange(n_10hz, dtype=np.float32) / 10.0
        t5 = np.arange(n_5hz, dtype=np.float32) / 5.0

        # Settings evolve mid-history: humidifier 4 -> 5 on night 7, CC+ 2 -> 3 on night 10
        humid_lvl = 4 if idx < max(1, nights // 2) else 5
        cc_lvl = 2 if idx < max(2, int(nights * 0.7)) else 3
        min_p = 6.0
        max_p = 14.5
        mask_leak_l12 = 34

        # Base APAP therapy pressure trajectory (ramp up, slow titration waves)
        ramp_sec = min(900.0, total_seconds * 0.15)
        ramp_factor = np.clip(t5 / max(ramp_sec, 1.0), 0.0, 1.0)
        base_p = (
            4.5
            + (min_p - 4.5 + 1.8) * ramp_factor
            + 1.6 * np.sin(2.0 * math.pi * t5 / max(total_seconds * 0.45, 60.0) + idx * 0.7) ** 2
            + 0.9 * np.sin(2.0 * math.pi * t5 / max(total_seconds * 0.18, 40.0) + idx) ** 2
        )
        base_p = np.clip(base_p, 4.5, max_p - 0.5)

        # Respiratory cycle (~14.5 breaths/min -> 0.242 Hz)
        breath_hz = float(rng.uniform(0.225, 0.265))
        phase10 = 2.0 * math.pi * breath_hz * t10
        phase5 = 2.0 * math.pi * breath_hz * t5

        # Patient flow: asymmetric physiological breath shape (peak insp ~ +32 L/min, exp ~ -24 L/min)
        raw_sin10 = np.sin(phase10)
        patient_flow = np.where(
            raw_sin10 >= 0,
            31.0 * (np.maximum(raw_sin10, 0.0) ** 0.85),
            -23.5 * (np.maximum(-raw_sin10, 0.0) ** 1.15),
        ) + rng.normal(0, 0.8, n_10hz).astype(np.float32)

        # DET bitfield: bit 5 (0x20) = inspiration, bit 6 (0x40) = peak insp, bit 1 (0x02) = connected
        det = np.full(n_10hz, 0x02, dtype=np.uint8)
        det[raw_sin10 > 0.15] |= 0x20
        det[raw_sin10 > 0.75] |= 0x40

        # Mask pressure: therapy pressure + breathing ripple (CC+ deepens expiratory relief)
        cc_relief = 0.26 * cc_lvl
        mask_p = base_p + (0.35 * np.sin(phase5)) - (cc_relief * np.maximum(-np.sin(phase5), 0.0))

        # Intentional mask vent leak follows orifice law L_vent = L12 * sqrt(P / 12)
        p_1hz = base_p[::5][:n_1hz]
        vent_leak = mask_leak_l12 * np.sqrt(np.maximum(p_1hz, 0.1) / 12.0)
        unint_leak = np.clip(rng.normal(2.2, 1.4, n_1hz), 0.0, 12.0).astype(np.float32)

        # Inject a realistic mask-seal leak burst on a few nights
        if idx % 3 == 1 and n_1hz > 300:
            burst_start = int(n_1hz * 0.58)
            burst_len = min(240, n_1hz - burst_start - 30)
            if burst_len > 20:
                unint_leak[burst_start : burst_start + burst_len] += 26.5

        total_leak = np.clip(vent_leak + unint_leak, 0.0, 145.0).astype(np.float32)

        # Inject realistic respiratory events (OA, CA, OH, CH, FL, Snore) into both waveforms & .LOG
        log_recs: list[bytes] = []
        if idx in (0, max(1, nights // 2), max(2, int(nights * 0.7))):
            log_recs.append(
                build_settings_log_record(
                    utc_epoch + 5,
                    min_p=min_p,
                    max_p=max_p,
                    cc_level=cc_lvl,
                    humidifier_level=humid_lvl,
                    mask_leak_lpm=mask_leak_l12,
                )
            )
        if idx == 2:
            # Also include a code 13 device limits record to prove parser ignores it
            log_recs.append(build_device_limits_log_record(utc_epoch + 20))

        # Target realistic AHI ~ 1.4 - 4.8 events/hr depending on night
        target_events = max(4, int(round((total_seconds / 3600.0) * float(rng.uniform(1.8, 4.6)))))
        event_times = np.sort(
            rng.integers(max(40, int(total_seconds * 0.08)), max(60, total_seconds - 50), size=target_events)
        )
        last_t = -60
        for ev_t in event_times:
            ev_sec = int(ev_t)
            if ev_sec - last_t < 35:
                continue
            last_t = ev_sec
            roll = float(rng.random())
            if roll < 0.38:
                code = LOG_OBSTRUCTIVE_APNEA
                dur_s = float(rng.uniform(12.0, 24.0))
                arg = int(round(dur_s * 10))
                s_idx = max(0, int((ev_sec - dur_s) * 10))
                e_idx = min(n_10hz, ev_sec * 10)
                patient_flow[s_idx:e_idx] *= 0.08
                # APAP pressure responds by rising after OA
                p_resp_end = min(n_5hz, (ev_sec + 45) * 5)
                mask_p[ev_sec * 5 : p_resp_end] += 1.4
            elif roll < 0.58:
                code = LOG_CENTRAL_APNEA
                dur_s = float(rng.uniform(11.0, 18.0))
                arg = int(round(dur_s * 10))
                s_idx = max(0, int((ev_sec - dur_s) * 10))
                e_idx = min(n_10hz, ev_sec * 10)
                patient_flow[s_idx:e_idx] *= 0.05
            elif roll < 0.80:
                code = LOG_OBSTRUCTIVE_HYPOP
                dur_s = 16.0
                arg = 0
                s_idx = max(0, int((ev_sec - dur_s) * 10))
                e_idx = min(n_10hz, ev_sec * 10)
                patient_flow[s_idx:e_idx] *= 0.42
            else:
                code = LOG_CENTRAL_HYPOPNEA
                dur_s = 15.0
                arg = 0
                s_idx = max(0, int((ev_sec - dur_s) * 10))
                e_idx = min(n_10hz, ev_sec * 10)
                patient_flow[s_idx:e_idx] *= 0.45

            log_recs.append(encode_log_record(utc_epoch + ev_sec, code, arg))

        # Add Flow Limitation & Snore events
        n_fl = max(2, int(round((total_seconds / 3600.0) * float(rng.uniform(3.0, 7.5)))))
        for fl_t in rng.integers(30, max(40, total_seconds - 20), size=n_fl):
            log_recs.append(encode_log_record(utc_epoch + int(fl_t), LOG_FLOW_LIMITATION, 0))
        n_snore = max(2, int(round((total_seconds / 3600.0) * float(rng.uniform(4.0, 10.0)))))
        for sn_t in rng.integers(30, max(40, total_seconds - 20), size=n_snore):
            log_recs.append(encode_log_record(utc_epoch + int(sn_t), LOG_SNORE, 0))

        # Sort log records chronologically
        log_recs.sort(key=lambda r: struct.unpack_from("<I", r, 0)[0])

        # Quantize channels into raw uint8 bytes
        lk_raw = np.clip(np.rint(total_leak / 0.6), 0, 254).astype(np.uint8)
        lk_at_10hz = np.repeat(lk_raw, 10)[:n_10hz].astype(np.float32) * 0.6
        total_flow = patient_flow + lk_at_10hz
        flw_raw = np.clip(np.rint(total_flow / flw_gain + flw_zero), 0, 254).astype(np.uint8)
        pre_raw = np.clip(np.rint(mask_p * 10.0), 0, 254).astype(np.uint8)
        nsd_raw = np.zeros(n_10hz, dtype=np.uint8)
        y17_raw = np.zeros(n_10hz, dtype=np.uint8)

        # Inject a 10-second sentinel at start & a mid-night blower-off pause (bathroom break) on night 1
        flw_raw[:100] = INVALID_SAMPLE
        pre_raw[:50] = INVALID_SAMPLE
        lk_raw[:10] = INVALID_SAMPLE
        if idx == 1 and total_seconds > 200:
            pause_s = total_seconds // 2
            pre_raw[pause_s * 5 : (pause_s + 40) * 5] = 2  # 0.2 cmH2O (blower off)
            lk_raw[pause_s : pause_s + 40] = INVALID_SAMPLE
            flw_raw[pause_s * 10 : (pause_s + 40) * 10] = INVALID_SAMPLE

        # Write DATA_nnn directory
        dir_name = f"DATA_{idx:03d}"
        sess_dir = serial_dir / dir_name
        sess_dir.mkdir(parents=True, exist_ok=True)
        (sess_dir / f"{dir_name}.INI").write_text(build_ini_content(full_serial, local_start), encoding="ascii")

        ch_hdr = encode_channel_header(full_serial, local_start, utc_epoch)
        log_hdr = encode_log_header(full_serial, local_start)

        # Inject a single skipped sequence number on night 3 to mirror real Nea Auto cards
        skip_rec = 2 if (idx == 3 and total_seconds >= 60) else None
        (sess_dir / f"{dir_name}.FLW").write_bytes(ch_hdr + encode_channel_records(flw_raw, 10, skip_rec))
        (sess_dir / f"{dir_name}.PRE").write_bytes(ch_hdr + encode_channel_records(pre_raw, 5, skip_rec))
        (sess_dir / f"{dir_name}.LK").write_bytes(ch_hdr + encode_channel_records(lk_raw, 1, skip_rec))
        (sess_dir / f"{dir_name}.DET").write_bytes(ch_hdr + encode_channel_records(det, 10, skip_rec))
        (sess_dir / f"{dir_name}.NSD").write_bytes(ch_hdr + encode_channel_records(nsd_raw, 10, skip_rec))
        (sess_dir / f"{dir_name}.Y17").write_bytes(ch_hdr + encode_channel_records(y17_raw, 10, skip_rec))
        (sess_dir / f"{dir_name}.LOG").write_bytes(log_hdr + b"".join(log_recs))

        # Polygraph header-only stubs (71 bytes each)
        for stub_ext in ("ABD", "HRT", "PLS", "POS", "SPO", "STS", "THO"):
            (sess_dir / f"{dir_name}.{stub_ext}").write_bytes(ch_hdr)

    # Partial trailing directory with only a .LOG (like real Nea Auto cards)
    partial_name = f"DATA_{nights:03d}"
    partial_dir = serial_dir / partial_name
    partial_dir.mkdir(parents=True, exist_ok=True)
    (partial_dir / f"{partial_name}.LOG").write_bytes(encode_log_header(full_serial, end_ref))

    return root


def make_synthetic_ble_sessions(count: int = 45, minutes_each: int = 400) -> list[tuple[int, int, bytes]]:
    """Generate realistic synthetic 79B + N*7B SEFAM Nea Auto QSPI binary sessions."""
    rng = np.random.default_rng(42)
    base_epoch = 1793052000  # 2026-10-26 22:00 UTC
    out: list[tuple[int, int, bytes]] = []
    ptr = 0x60000000

    for idx in range(count):
        prev_ptr = ptr - (79 + minutes_each * 7) if idx > 0 else 0
        hdr = bytearray(79)
        hdr[0] = 0xA1
        hdr[1] = 0xFE
        hdr[3] = 0x04
        struct.pack_into("<I", hdr, 4, max(0, prev_ptr))
        ts_sec = base_epoch + idx * 86400
        struct.pack_into("<I", hdr, 10, ts_sec)
        struct.pack_into("<H", hdr, 18, 0)
        hdr[20] = 0x35
        total_sec = minutes_each * 60
        struct.pack_into("<III", hdr, 26, total_sec, 0, 120)
        # 16B settings block at [63:79]
        hdr[63:79] = bytes([80, 0x5E, 40, 10, 30, 0x0B, 140, 70, 60, 60, 60, 120, 0x79, 4, 3, 1])

        p = rng.integers(68, 125, size=minutes_each, dtype=np.uint8)
        lk = rng.integers(38, 72, size=minutes_each, dtype=np.uint8)
        ev = np.zeros(minutes_each, dtype=np.uint8)
        ev[rng.choice(minutes_each, size=max(1, minutes_each // 35), replace=False)] = 0x01
        ev[rng.choice(minutes_each, size=max(1, minutes_each // 80), replace=False)] |= 0x04
        ev[rng.choice(minutes_each, size=max(1, minutes_each // 40), replace=False)] |= 0x10
        flags = np.zeros(minutes_each, dtype=np.uint8)
        sn = rng.integers(0, 4, size=minutes_each, dtype=np.uint8)
        uaw = rng.integers(150, 230, size=minutes_each, dtype=np.uint8)
        rcs = np.zeros(minutes_each, dtype=np.uint8)

        body = np.column_stack((p, lk, ev, flags, sn, uaw, rcs)).tobytes()
        blob = bytearray(hdr) + body
        blob[2] = sum(blob[3:]) & 0xFF
        raw = bytes(blob)
        end_ptr = ptr + len(raw)
        out.append((ptr, end_ptr, raw))
        ptr = end_ptr

    return out
