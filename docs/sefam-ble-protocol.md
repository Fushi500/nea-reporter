# SEFAM Néa Auto (`1265R` / `REF M-117012`) — Reverse-Engineered BLE Protocol Specification

Extracted via REA + JADX + `hermes-dec` from `com.sefam.sefamaccess` v`2.9.0-release` (versionCode `610`) and **verified live** against SEFAM Néa Auto (`1265R`) hardware (firmware `VER :A010600`).

> **Medical Device Safety:** `nea-reporter` strictly enforces a **read-only opcode allowlist** (`ALLOWED_READ_OPCODES`). Write, configuration, RTC, Wi-Fi, remote button, and erase commands (`@#`, `@c`, `@H`, `@a`, `@L`, `@o`, `@[`) are never constructed or transmitted.

---

## 1. BLE Discovery & GATT Profile

- **Advertised Peripheral Name Regex:**
  - `/(1265R|1266R|1277R|1278R|1279R|1280R|1281R|1282R).{8}BLE/`
  - Néa Auto: `1265R<8-digit-serial>BLE` (e.g. `1265R00123456BLE`)
- **GATT Service UUID:** `0000abf0-0000-1000-8000-00805f9b34fb` (`0xABF0`)
- **Write Characteristic (`write-without-response`):** `0000abf1-0000-1000-8000-00805f9b34fb` (`0xABF1`)
- **Notify Characteristic (`notify`, requires BLE encryption/bonding):** `0000abf2-0000-1000-8000-00805f9b34fb` (`0xABF2`)
- **MTU:** Negotiated `receiveMtu = 200`, outgoing chunk size `sendMtu = 16`.
- **Bonding (macOS):** Subscribing to `0xABF2` requires an encrypted BLE link (`CBATTErrorDomain Code=15` until bonded). Reading `0xABF2` triggers the macOS CoreBluetooth pairing prompt; once paired, the bond persists in macOS Keychain.

---

## 2. Wire Framing & Multi-Packet Chunking

### Outgoing Command Frame (`NeaCommand.computeCommand(raw_cmd, cmd_id=2)`)
Given `raw_cmd` starting with `0x40` (`'@'`), e.g. `b"@g"` or `b"@U" + addr_be4 + size_be2`:
```text
payload_len = len(raw_cmd) - 2
frame = [0x40, 0x00, payload_len, cmd_id] + raw_cmd[1:] + [cmd_id ^ 0xFF]
wire  = frame + [sum(frame) & 0xFF]
```
Example (`@g`, `cmd_id=2`): `40 00 00 02 67 fd a6`.

### Outgoing BLE Chunking (`sendMtu = 16`)
- If `len(wire) <= 16`: write `wire` directly to `0xABF1` (`writeWithoutResponse`).
- If `len(wire) > 16`: split into 16-byte chunks, each prefixed with `b"##" + bytes([total_chunks, chunk_idx_1_based])`.

### Incoming BLE Reassembly (`0xABF2`)
- Packet starting with `0x40` (`'@'`): single-packet frame (emitted immediately with any buffered prefix).
- Packet starting with `b"##"`: multi-packet chunk `##<total><idx><data>`; append `pkt[4:]` and emit when `pkt[2] == pkt[3]`.
- Validation: `sum(frame[:-1]) & 0xFF == frame[-1]`; error if `frame[4] > 250`.

---

## 3. Verified Read-Only Opcodes

| Opcode | Command | Live Response on Néa Auto (`1265R`) |
|---|---|---|
| `@Z` | Echo | 7B echo ACK |
| `@g` | DeviceType | `0x38` (`'8'` = Néa Auto) |
| `@&` | Serial Number | `buf[5:25]` ASCII (e.g. `1265R00123456`) |
| `@i` | Software Version | `buf[5:17]` ASCII (`VER :A010600`) |
| `@+` | Hour Meter | `buf[5:9]` uint32 BE cumulative seconds |
| `@b` | DateTime | `buf[9:13]` uint32 BE UTC epoch, `buf[15]` DST flag, `buf[16]` TZ half-hour index |
| `@!` | Device Settings (42B) | `buf[5]` CPAP pressure, `[6]` mask leak/cat, `[7]` minP, `[8]` maxP, `[9]` comfortP, `[10..11]` ramp/maxRamp, `[14]` flags, `[18]` humidifier, `[19]` heated tube, `[21:23]` session count LE, `[29:37]` clock string |
| `@Y` | RAM/QSPI Layout (25B) | `QSPISize` `[5:7]`, `sessionBufferAddr` `[7:11]` (`0x60000000`), `sessionBufferSize` `[11:15]` (`0x00180000`), `lastSessionPointer` `[15:19]`, `QSPIStartPointer` `[19:23]` (all BE) |
| `@w` | Struct Data (45B) | 6 `(uint16 size, uint32 addr)` BE pairs starting at `buf[7:-2]` |
| `@N` | Session Table Info (20B) | `sessionTableAddress`, `sessionTableSize`, `ucTableSessionsPointer`, `ucTableElementSize` |
| `@C` | Current Session Struct (86B) | `buf[5:-2]` = 79B current session header (`prev_ptr` at `[4:8]` LE) |
| `@U` | Read Device Block `(addr, size)` | TX `b"@U" + addr_be4 + size_be2` (chunk size `(MTU - 4) // 2 = 98`B). Multi-frame RX: first payload `resp[7:-2]`, subsequent `resp[5:-2]`, ends on short ACK frame (`len <= 10`). |
| `@k` | Live Snapshot (DuoS) / Machine Characteristics (Néa Auto) | On **Néa Auto (`1265R`)**, `@k` returns the **static 17-byte `machineCharacteristics` struct** (`0x40100240`, identical both in standby and during active breathing!). Live 22-byte `@k` telemetry only exists on bi-level **DuoS / DuoST** models. |

---

## 3b. Hardware & App Exhaustiveness Verification (`Sefam Access Pro` + QSPI Flash Map)

Verified by decompiling **Sefam Access Pro** (`com.sefam.sefamaccess.pro` v`2.5.0-release`, code `227`) via REA + JADX + `hermes-dec`, plus live `--probe-qspi` and active-therapy `@k` testing on SEFAM Néa Auto (`1265R`):

1. **Identical 27 `@` opcodes in Lite & Pro:** `Sefam Access Pro` has zero extra clinician BLE opcodes; `NeaAutoDeviceProtocol` in both apps uses the exact same `@Y` + `@C` + `@U` QSPI ring-buffer reader and has **no** `ReadDeviceSnapshotCommand` (real-time polling in Pro is wired only to bi-level `SBoxDuoS` / `NeaDuoS` devices).
2. **4 MB QSPI Flash Map on `1265R` (`0x60000000 .. 0x603FFFFF`):**
   - `0x60000000 .. 0x6017FFFF` (1.5 MB): circular 1-minute session ring buffer (45 sessions / 11,794 minutes extracted live).
   - `0x60180000 .. 0x601FFFFF`: erased flash (`0xFF`).
   - `0x60200000 .. 0x603FFFFF`: static firmware/UI resources (grayscale LUTs/bitmaps).
   - `0x60400000+`: rejected by device (`@U` error).
3. **Conclusion:** 1-minute QSPI ring-buffer data (Pressure, Total & Unintentional Leak, OA/CA/OH/CH, Snore, Upper Airway Tendency, Cheyne-Stokes, Ramp/Mask-off, Settings) is **100% of the therapy data exposed by a SEFAM Néa Auto (`1265R`) over Bluetooth**. Breath-by-breath 10 Hz flow waveforms exist exclusively on the SD card.

---

## 4. Historical Session Ring Buffer (`@Y` + `@C` + `@U`)

Sessions live in a circular 1.5 MB QSPI ring buffer (`0x60000000 .. 0x60180000`), doubly bounded by `startPointer` (`previousSessionPointer` LE at header offset `4`) and `endPointer` (next session's start or `lastSessionPointer`). Wrap-around (`endPointer < startPointer`) splits cleanly into `[startPointer .. bufEnd)` + `[bufStart .. endPointer)`.

### Session Validation (`NeaAuto`)
- Bytes `0..1`: magic `0xA1, 0xFE` (`0xFEA1` LE)
- Byte `2`: checksum `sum(raw[3:]) & 0xFF`
- Total length: `79 + 7 * minute_count` bytes

### Session Header (79 bytes)
- `4..7` (uint32 LE): `previousSessionPointer`
- `10..13` (uint32 LE): UTC start epoch (seconds)
- `18..19` (uint16 LE): milliseconds
- `20`: timezone byte — `tz_offset_min = ((b >> 1) - 24) * 30 + (60 if (b & 1) else 0)`
- `26..29` (uint32 LE): total duration (seconds)
- `30..33` (uint32 LE): excluded duration 1 (seconds)
- `34..37` (uint32 LE): excluded duration 2 (seconds); `useful = max(0, total - d1 - d2)`
- `43..58` (8 × uint16 LE): apnea & hypopnea duration counters (normal & during ramp)
- `63..78` (16 bytes): therapy machine settings (`papPressure`, `maskLeak`/`maskCategory`, `comfortPressure`, `rampTime`, `maxRampTime`, `enableDisableFlag`, `maxPressure`, `minPressure`, `autoCpapFunction`, `memFunctionAutoCpap`, `maxPressCmdOnApnea`, `maxPressCmdOnRunLID`, `calibrationFlag`, `humidifSetting`, `heatedTubeSetting`, `settingSource`)

### Minute-by-Minute Records (starting at byte `79`, **7 bytes/minute**)
| Offset | Field | Decoding |
|---|---|---|
| `+0` | `pressure` | `b * 0.1` cmH₂O |
| `+1` | `leak` | `b * 0.6` L/min (`255` = invalid/not useful) |
| `+2` | Respiratory events | `OA = b & 3`, `CA = (b >> 2) & 3`, `OH = (b >> 4) & 3`, `CH = (b >> 6) & 3` |
| `+3` | Flags | `runNumber = b & 0x1F`, `maskDisconnected = (b >> 5) & 1`, `noBreathing = (b >> 6) & 1`, `settingsChanged = (b >> 7) & 1` |
| `+4` | Snore / Ramp | `snoringNumber = b & 0x7F`, `rampState = (b >> 7) & 1` |
| `+5` | `uawTendency` | Upper airway tendency score (`0..255`) |
| `+6` | `RCSNumber` | Cheyne-Stokes respiration indicator |

### Intentional Mask Vent Leak Formula
When `20 <= maskLeak <= 60` (L/min at 12.0 cmH₂O):
```python
intent_raw = (mask_leak * 100.0 / 60.0 / math.sqrt(120.0)) * math.sqrt(pressure_tenths)
unintentional_lpm = max(0.0, (leak_raw - math.floor(intent_raw)) * 0.6)
```
