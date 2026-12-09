# SEFAM Néa Auto Local Reporter (`nea-reporter`)

Open-source, 100% local Bluetooth (BLE) + SD card data ingestion pipeline, clinical API, and web dashboard for **SEFAM Néa Auto (`REF M-117012` / `1265R`)** CPAP devices.

All therapy data stays **100% local** in `./data/nea.sqlite` and `./data/raw/`. No cloud accounts, no telemetry, no third-party servers.

> **Medical Device Safety:** The BLE engine enforces a strict **read-only opcode allowlist** (`ALLOWED_READ_OPCODES` in `ingest/nea_ingest/sefam_ble.py`). Write, prescription, clock, Wi-Fi, remote button, and erase commands are rejected in code and never transmitted.

---

## Features

- **Direct Bluetooth (BLE) Sync — No SD Card Required:**
  - Reverse-engineered `0xABF0` / `0xABF1` / `0xABF2` protocol ([`docs/sefam-ble-protocol.md`](docs/sefam-ble-protocol.md)).
  - Reads the entire **1.5 MB QSPI circular session ring buffer** at **1-minute resolution**: Pressure, Total & Unintentional Leak (exact SEFAM vent-leak formula), **OA / CA / OH / CH** events, Snore, Upper Airway Tendency, Cheyne-Stokes, Ramp/Mask-off slices, and machine settings.
  - **Incremental daily sync:** caches device BLE address, exits scanning on first match, reuses 79-byte headers, and stops immediately upon reaching already-imported nights (**~43× fewer BLE transfers** on daily morning syncs).
- **Full 10 Hz SD Card & ez Share Wi-Fi SD Parser:**
  - Standalone XOR-`0xBF` binary parser ([`docs/sefam-format.md`](docs/sefam-format.md)) with vectorized NumPy signal processing and multi-core session ingestion.
- **Sefam Access Lite PDF / CSV / TXT Importer & CSV Exporter:**
  - Export clean `nea_nightly_summary.csv`, `nea_minute_by_minute.csv`, and `nea_events.csv` bundles with one command (`nea-ingest export-csv`).
- **Fast Local REST API + Interactive Web Dashboard:**
  - Pooled WAL/mmap SQLite reads, LRU-cached chunk decompression, vectorized int16 envelope bucketing, and `orjson` NumPy serialization.

---

## Architecture

```text
nea-reporter/
├── docs/
│   ├── sefam-ble-protocol.md    # Reverse-engineered SEFAM Néa Auto (1265R) BLE & QSPI spec
│   └── sefam-format.md          # SEFAM SD card binary waveform & .LOG specification
├── ingest/                      # Python 3.11+ BLE sync, SD parser, CSV export & FastAPI server
│   ├── ble_probe.py             # Generic BLE GATT scanner & JSONL capture tool
│   ├── benchmarks/              # Reproducible performance benchmark suite
│   ├── nea_ingest/
│   │   ├── sefam_ble.py         # Strictly read-only BLE client, vectorized QSPI parser & CSV export
│   │   ├── sefam_parser.py      # Multi-core vectorized SD card binary parser
│   │   ├── access_lite_importer.py  # Sefam Access Lite / Analyze PDF/CSV/TXT importer
│   │   ├── ezshare_sync.py      # ez Share Wi-Fi SD HTTP client
│   │   ├── fixture_generator.py # Synthetic SEFAM Néa Auto card generator for tests
│   │   ├── schema.py            # SQLite schema, pooled WAL/mmap readers & batched daily rollups
│   │   ├── api.py               # FastAPI server + vectorized LOD waveform engine
│   │   └── cli.py               # Unified `nea-ingest` CLI
│   └── tests/                   # End-to-end pytest suite (anonymized synthetic fixtures)
├── web/                         # React + TypeScript + Vite + Tailwind dashboard & Canvas viewer
└── macos/                       # macOS launchd LaunchAgent (`StartOnMount` + ez Share polling)
```

---

## Quickstart (macOS & Linux)

```bash
# 1. Python ingestion engine & local API (using uv, or python3 -m venv + pip)
cd ingest
uv venv .venv --python 3.12
uv pip install --python .venv/bin/python -e ".[dev]"

# 2. Build the local web dashboard
cd ../web
npm ci
npm run build
```

### Sync Over Bluetooth (No SD Card Needed)

Wake your SEFAM Néa Auto screen, make sure Bluetooth is ON in the machine menu, and run from a local GUI terminal (on macOS, CoreBluetooth requires running from Terminal rather than SSH):

```bash
cd ingest

# Pull all new nights over Bluetooth (incremental by default; pass --full-resync to re-read all)
.venv/bin/nea-ingest sync-ble

# Export nightly summaries, minute-by-minute telemetry, and events to CSV
.venv/bin/nea-ingest export-csv --out ./csv_export

# Launch the local web dashboard at http://127.0.0.1:8765 (includes 1-click "Sync Bluetooth")
.venv/bin/nea-ingest serve --host 127.0.0.1 --port 8765
```

### Other CLI Commands

```bash
cd ingest

# Import a mounted SD card volume (10 Hz breath-by-breath flow, 5 Hz pressure, 1 Hz leak)
.venv/bin/nea-ingest import-sd /Volumes/NO\ NAME

# Import a Sefam Access Lite PDF / CSV / TXT report
.venv/bin/nea-ingest import-report ~/Downloads/sefam_report.pdf

# Replay an archived BLE JSON dump offline
.venv/bin/nea-ingest import-ble-dump ../data/raw/ble/ble_sync_*.json

# Generate synthetic 14-night test data for development
.venv/bin/nea-ingest generate-fixtures --nights 14 --import
```

---

## Performance Benchmarks

Measured via [`ingest/benchmarks/bench_pipeline.py`](ingest/benchmarks/bench_pipeline.py) (baseline vs. vectorized NumPy / `orjson` / WAL+mmap / incremental BLE):

| Workload | Baseline | Optimized | Speedup |
|---|---:|---:|---:|
| Daily BLE sync (45 stored nights, 1 new night) | 1,350 `@U` reads | 31 `@U` reads | **43.5× fewer transfers** |
| API 5-channel waveform envelope (`/waveforms`, 1800 pts) | 86.56 ms | 4.45 ms *(1.05 ms core)* | **19.4× faster** |
| BLE QSPI binary parsing (45 nights / 18,000 mins) | 42.08 ms | 3.02 ms | **13.9× faster** |
| 8-hour breath metrics (288,000 samples @ 10 Hz) | 31.38 ms | 2.32 ms | **13.5× faster** |
| CSV export (45 nights / 18,000 minutes + events) | 150.97 ms | 38.36 ms | **3.9× faster** |
| 1-second min/max/avg overview build (8h @ 10 Hz) | 12.19 ms | 4.21 ms | **2.9× faster** |
| Multi-night SD card import (8 nights @ 10 Hz + archive) | 196.85 ms | 77.09 ms | **2.6× faster** |

---

## Verification & Tests

```bash
# Python tests, linter, and benchmark
cd ingest
.venv/bin/pytest -v
.venv/bin/ruff check .
.venv/bin/python benchmarks/bench_pipeline.py

# Web TypeScript check, ESLint, and build
cd ../web
npm run typecheck
npm run lint
npm run build
```

## License

[MIT](LICENSE)
