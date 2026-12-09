# SEFAM Néa Auto (`REF M-117012`) — SD Card Binary Format Specification

Reverse-engineered from `oscar-sql` (`oscar/SleepLib/loader_plugins/sefamDataParsing.{h,cpp}`, `sefam_loader.{h,cpp}`, and `Notes/Formats/Sefam/SEFAM_REVE_CARD_ANALYSIS.md`).

> **Hardware Platform Identity**
> - **Product:** SEFAM Néa Auto (`REF M-117012`), paired with Néa H2O heated humidifier (`REF M-217030-01`)
> - **SD Card:** Full-size SD card (`REF M-216430-05`)
> - **Hardware Model Code:** `1265R` (`Created By=NEA_AUTO` in `.INI`; firmware e.g. `VER :A010400`)
> - **Shared Platform:** Binary-identical container to the SEFAM/Sanrai Rêve Auto (`1279R` / `REVE_AUTO`). Also shares the family container with the S.Box AUTO (`1200R` / `1263R` / `S.Box_AUTO`), which uses `#02/` short headers, 25 Hz flow, and an unencrypted `.RAM` archive instead of `.LOG` files.

---

## 1. Directory Layout

```text
<SD Card Root>/
└── 1265R/                         # Hardware model code (<digits><letter>)
    └── <serial>/                  # Numeric device serial (full serial = "1265R" + <serial>)
        ├── <serial>.RAM           # 1,633,228 bytes — encrypted device RAM image (Néa/Rêve)
        ├── <serial>.BKP           # 1,633,228 bytes — previous RAM image backup
        └── DATA_000/              # One directory per mask-on/off session (3-digit zero-padded on Néa)
            ├── DATA_000.INI       # Plaintext channel & session metadata manifest (NOT obfuscated)
            ├── DATA_000.LOG       # 49-byte respiratory event & therapy settings records
            ├── DATA_000.FLW       # Total Flow waveform (10 Hz, 8-bit)
            ├── DATA_000.PRE       # Mask Pressure waveform (5 Hz, 8-bit)
            ├── DATA_000.LK        # Total Leak waveform (1 Hz, 8-bit)
            ├── DATA_000.DET       # Breath-phase bitfield (10 Hz, 8-bit)
            ├── DATA_000.NSD       # Near-constant status bitfield (10 Hz, 8-bit)
            ├── DATA_000.Y17       # Undeclared event-instant bitfield (10 Hz, 8-bit; absent from .INI)
            └── DATA_000.{ABD,HRT,PLS,POS,SPO,STS,THO}  # 71-byte header-only stubs (polygraph channels)
```

### Key Layout Rules
1. **Chronological ordering:** Never rely on `DATA_nnn` directory numbering for chronological order—devices wrap and overwrite old directory numbers. Always sort by the `[Start Record]` local timestamp inside `DATA_nnn.INI` (with numeric suffix as tie-breaker).
2. **Partial final directory:** The machine may create the next `DATA_nnn` folder containing only a `.LOG` (or header-only stub files) before any therapy is recorded. Skip directories with no populated channel files.
3. **Unpopulated channels:** A channel file whose total byte length equals its header length (71 bytes on Néa) is a header-only stub and carries no data.
4. **Raw backup preservation:** Always archive `.RAM` and `.BKP` alongside `DATA_nnn/` in `./data/raw/` even though Néa `.RAM`/`.BKP` payloads are encrypted (high-entropy 8.0 bits/byte after the 74-byte cleartext preamble), to preserve full forensic raw dumps.

---

## 2. File Header & XOR-0xBF Obfuscation

### Obfuscation Rule — HEADER ONLY
Every `.LOG` and channel binary file begins with a fixed-length ASCII text header whose bytes are XORed with `0xBF`:

```text
decoded_byte = raw_byte ^ 0xBF
```

**CRITICAL:** Obfuscation applies **exclusively to the header**. The sample records and `.LOG` records following the header are stored in **plaintext**, and record checksums are computed over the plaintext bytes as stored on the SD card. Descrambling the body corrupts all samples and fails every checksum.

### Header Variants (Auto-Detected, Never Hardcoded)

| Variant | Length | Format (after XOR `0xBF`) | Used By |
|---|---|---|---|
| **Long Channel Header** | **71 bytes** | `#NN/<20-char serial>/<YYMMDDhhmmss>/<32-char hex>/` | Néa Auto (`#03/`) & Rêve Auto (`#03/`) channel files |
| **Short Header** | **38 bytes** | `#NN/<20-char serial>/<YYMMDDhhmmss>/` | `.LOG` files on Néa/Rêve; channel files on S.Box (`#02/`) |

Field breakdown (byte offsets):
- `0..3`: Format tag `#NN/` (e.g., `#03/` on Néa/Rêve, `#02/` on S.Box). Accept any two ASCII digits `NN`.
- `4..23`: 20-byte ASCII serial number, space-padded (trim whitespace).
- `24`: `'/'` delimiter.
- `25..36`: 12-byte local wall-clock start timestamp `YYMMDDhhmmss` (2000 + `YY`). Matches `[Start Record]` in `.INI`.
- `37`: `'/'` delimiter.
- `38..69` *(Long variant only)*: 32 uppercase/lowercase ASCII hex characters:
  - Bytes `38..53` (first 16 hex digits): 64-bit big-endian **UTC Unix epoch** in seconds (`int(hex[:16], 16)`).
  - Bytes `54..69` (last 16 hex digits): 8-byte signature/checksum (unidentified, ignored).
- `70` *(Long variant only)*: `'/'` delimiter.

**Detection Rule:** Do **not** scan for the 4th `'/'` (a payload byte after offset 38 can XOR to `'/'`). Instead, check whether bytes `38..69` are 32 ASCII hex digits followed by `'/'` at byte `70`. If so, header length = `71` and `utcEpoch` is parsed; otherwise header length = `38` and `utcEpoch = 0`.

---

## 3. `.INI` Channel Manifest (Plaintext)

Each `DATA_nnn/DATA_nnn.INI` is standard INI plaintext (not obfuscated):

```ini
[Create Info]
Created By=NEA_AUTO
Version=VER :A010400
Serial=1265R00123456

[Start Record]
Year=2026
Month=12
Day=8
Hour=22
Min=45
Sec=12

[Chan0]
Name=FLW
Type=0
Unit=L/min
Min=-180
Max=280
Freq=10
Bit=8

[Chan1]
Name=PRE
Type=0
Unit=cmH20
Min=0
Max=25
Freq=5
Bit=8

[Chan2]
Name=LK
Type=0
Unit=L/min
Min=0
Max=153
Freq=1
Bit=8
```

Walk `[Chan0]`, `[Chan1]`, ... sequentially until `Name` is empty. Sample rates (`Freq`) and sample widths (`Bit`: 8 or 16) are read dynamically from the `.INI`.

---

## 4. Waveform Channel Record Structure

Immediately following the 71-byte (or 38-byte) header is a contiguous sequence of fixed-size **10-second records**:

```text
┌──────────────────────────────────┬──────────────┬─────────────────────────┐
│ samples: Freq * 10 * (Bit / 8) B │ checksum: 1B │ sequence: uint16 BE (2B)│
└──────────────────────────────────┴──────────────┴─────────────────────────┘
```

- **Record size:** `record_bytes = Freq * 10 * (Bit // 8) + 3`
  - `FLW` (10 Hz, 8-bit): `100 + 3 = 103 bytes`
  - `PRE` (5 Hz, 8-bit): `50 + 3 = 53 bytes`
  - `LK` (1 Hz, 8-bit): `10 + 3 = 13 bytes`
  - `DET`, `NSD`, `Y17` (10 Hz, 8-bit): `103 bytes`
  - `PLS` (75 Hz, 16-bit): `1503 bytes`
- **Checksum:** `sum(sample_bytes) & 0xFF`. If a record fails checksum verification (e.g., card removed mid-write), truncate cleanly at the last valid record.
- **Sequence number:** 1-based `uint16` big-endian counter (wraps mod 65536 after ~7.5 days).
  - **Skipped sequence numbers are NOT corruption:** Real Néa Auto cards occasionally drop a single 10-second record (e.g., `... 17, 18, 20, 21 ...`). When `missing = (sequence - expected) & 0xFFFF > 0` and `missing <= remaining_records`, fill `missing * sample_bytes` with `0xFF` (`kInvalidSample`) so subsequent timestamps stay accurately aligned. Only truncate if `missing > remaining_records` (backwards jump or implausible gap).
- **Session span duration:** `record_count * 10` seconds (where `record_count` includes filled gap records).

---

## 5. Channel Scaling, Invalid Sentinels & Derived Signals

All three primary channels use `0xFF` (`255`) as the **invalid / no-data sentinel** (e.g., during blower-off or mask disconnect).

| Channel | Nominal Rate | Raw Type | Physical Formula | Notes |
|---|---|---|---|---|
| `PRE` | 5 Hz | `uint8` | `raw * 0.1` cmH₂O | **Mask pressure** (includes ~1.0 cmH₂O breathing ripple). |
| `CPAP_Pressure` *(derived)* | 5 Hz | `float` | 10-second centered moving average of valid `PRE` | Unbiased therapy pressure estimate (matches Sefam Analyze mean within ±0.05 cmH₂O). |
| `LK` | 1 Hz | `uint8` | `raw * 0.6` L/min | **Total leak** (intentional mask vent + unintentional leak; `153 / 255 = 0.6`). |
| `FLW` | 10 Hz | `uint8` | `total_flow = -180 + raw * (460 / 255)` L/min | Raw `FLW` is **total flow** (patient + vent leak). Subtract concurrent `LK` (`patient_flow = total_flow - leak_flow`) to zero-center for breath detection, tidal volume, respiratory rate, and minute ventilation. |
| `DET` | 10 Hz | `uint8` | Bitfield | Bit 5 (`0x20`) = inspiration; Bit 6 (`0x40`) = peak inspiratory sub-phase; Bit 1 (`0x02`) = valid/patient connected. |
| `NSD` | 10 Hz | `uint8` | Bitfield | Near-constant status flag (99.6% zero); not imported as waveform. |
| `Y17` | 10 Hz | `uint8` | Bitfield | Undeclared brief-instant flag (~0.75 s runs); not event extent; not required for AHI. |

### Blower-Off Exclusion
SEFAM devices keep writing 10-second records while powered on with the blower stopped (`PRE` reads `0.0–0.4 cmH₂O` or `0xFF`).
- Any contiguous span of `PRE < 2.0 cmH₂O` (raw `< 20`) or `0xFF` lasting **≥ 10 seconds** is classified as **MaskOff / Blower-Off**.
- Blower-off spans are excluded from waveform statistics, pressure/leak quantiles, and **usage hours** (`mask_on_hours`), while `session_span_hours` tracks total recorded wall duration.

### Unintentional Leak Estimation
When the theoretical mask leak setting `L_12` (L/min at 12 cmH₂O) is present from `.LOG` code 2 (defaulting to a baseline orifice curve fitted to the 5th-percentile `LK / sqrt(PRE)` when absent):
- Expected intentional vent leak at pressure `P`: `L_vent(P) = L_12 * sqrt(max(P, 0) / 12.0)`
- Estimated unintentional leak: `L_unintentional = max(0, L_total - L_vent(P))`
- Large-leak threshold (clinical convention): unintentional leak `> 24.0 L/min`.

### Breath-by-Breath Derived Channels (Minute Ventilation & Tidal Volume)
From zero-centered patient flow `F(t)` (L/min) at 10 Hz (`dt = 0.1 s`):
- Detect respiratory cycles via inspiration segments (`DET` bit 5 when available, or positive zero-crossings of `F(t)`).
- **Tidal Volume (`TV`, mL):** `integral(max(F(t), 0) dt) * (1000 / 60)` per breath.
- **Respiratory Rate (`RR`, breaths/min):** `60 / breath_duration_s`.
- **Minute Ventilation (`MV`, L/min):** `TV_L * RR`.

---

## 6. `.LOG` File Format — 49-Byte Records

Header is the 38-byte XOR-`0xBF` short header. Body consists of plaintext 49-byte fixed records (ignore any trailing bytes `< 49`):

| Offset | Size | Type | Meaning |
|---|---|---|---|
| `0` | 4 | `uint32 LE` | UTC Unix epoch timestamp (seconds) — **event END time** |
| `4` | 4 | `uint32 LE` | Always `0` (upper 32 bits of 64-bit `time_t`) |
| `8` | 1 | `uint8` | Event code |
| `9` | 2 | `uint16 BE` | `arg` (duration in 0.1 s for apneas; bytes 9–10 are settings fields on code `2`) |
| `11` | 38 | `bytes` | Payload (`payload[0..37]`), zero on all event codes except `2` and `13` |

### Confirmed Event Codes

| Code | Event Type | `arg` Meaning | Included in AHI? |
|---|---|---|---|
| `2` | **Therapy Settings Change** | High byte = prescribed pressure (×0.1); low byte = mask leak (bits 0–6) | No |
| `3` | **Obstructive Apnea (OA)** | Duration in tenths of a second (`arg / 10.0` s, floor ≥ 10.0 s) | Yes (OA) |
| `4` | **Central Apnea (CA)** | Duration in tenths of a second (`arg / 10.0` s, floor ≥ 10.0 s) | Yes (CA) |
| `5` | **Obstructive Hypopnea (OH)** | `0` (~98% of records; duration not stored on card) | Yes (H / OH) |
| `6` | **Central Hypopnea (CH)** | `0` (~98% of records; duration not stored on card) | Yes (H / CH) |
| `7` | **Snore** | `0` | No |
| `8` | **Flow Limitation (FL)** | `0` | No |
| `9` | Therapy Stop (blower off) | `0` | No |
| `10` | Unidentified event | `0` | No |
| `13` | Device Limits Snapshot | **NOT therapy settings** (always 4.0 / 10.0 / 20.0 device limits — ignore!) | No |

### Timestamp Alignment
Log timestamps are UTC epoch seconds; channel files have `header.utcEpoch` (UTC) and `header.localStart` (wall clock). Compute event position relative to session start with zero timezone ambiguity:

```text
offset_ms = (rec.utcSeconds - header.utcEpoch) * 1000
event_end_ms = local_start_ms + offset_ms
event_start_ms = event_end_ms - duration_ms
```

### AHI Definitions
- **Total AHI (OSCAR & Sefam Analyze full):** `(OA + CA + OH + CH) / mask_on_hours`
- **Obstructive AHI (OAHI):** `(OA + OH) / mask_on_hours`
- **Central AHI (CAHI):** `(CA + CH) / mask_on_hours`
- **AHI (excl. CH):** `(OA + CA + OH) / mask_on_hours` (displayed alongside Total AHI for direct reconciliation with Sefam Analyze when "Exclude central hypopnoeas" is enabled)
- **RERA:** SEFAM Néa SD logs do not emit a separate RERA code (RERA count is `0` on SD imports, populated if present in Sefam Access Lite / external reports).

---

## 7. Therapy Settings Record (`.LOG` Code `2`)

Because code `2` is only emitted when settings change (or occasionally at session open), settings are **carried forward chronologically** across subsequent sessions. **Never fall back to code `13`**.

| Record Byte | Payload Index | Encoding | Field |
|---|---|---|---|
| `9` | *(arg >> 8)* | `raw * 0.1` cmH₂O (`80` = unset) | Prescribed CPAP pressure (used when Mode == `0`) |
| `10` | *(arg & 0xFF)* | `raw & 0x7F` L/min (`18..60`) | Theoretical mask leak at 12 cmH₂O |
| `11` | `0` | `raw * 0.1` cmH₂O | Ramp start pressure |
| `12` | `1` | minutes | Patient's selected ramp duration |
| `13` | `2` | minutes | Practitioner's maximum ramp ceiling |
| `14` | `3` | bitmask | Ramp mode & flags: bit 2 (`0x04`) = I.Ramp (else T.Ramp), bit 4 (`0x10`) = patient access lock |
| `15` | `4` | `raw * 0.1` cmH₂O | Maximum APAP pressure |
| `16` | `5` | `raw * 0.1` cmH₂O | Minimum APAP pressure |
| `17` | `6` | `0` = CPAP, `60` = A-PAP | Therapy mode |
| `18` | `7` | constant `60` | Reserved |
| `19` | `8` | `raw * 0.1` cmH₂O | Apnea response pressure |
| `20` | `9` | — | Unassigned |
| `21` | `10` | packed bits | **CC+ & Patient Circuit:** if `raw & 0x38`: `cc_level = ((raw >> 6) & 0x03) + 1`, else `0` (Off); `circuit_mm = 15 if (raw & 0x01) else 22` |
| `22` | `11` | `0..10` (`0` = Off) | **Humidifier level (Néa H2O)** |
| `23` | `12` | `0..6` *(unconfirmed)* | Candidate heated tube level (stored as diagnostic metadata only) |

**Effective Ramp Duration Rule:**
```python
ramp_minutes = practitioner_minutes if (ramp_mode & 0x04) else patient_minutes
```

---

## 8. S.Box `.RAM`/`.BKP` Ring Archive Compatibility

While Néa Auto (`1265R`) encrypts `.RAM`/`.BKP` and stores all events/settings in `.LOG`, our parser also supports reading unencrypted S.Box memory images (`offset = 0x1009B`, `ring_length = 0x160000`, block marker `0xFEA1`, 88-byte big-endian header + `6 * minutes` per-minute records) for full family compatibility.
