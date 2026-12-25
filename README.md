# Néa Reporter

Review SEFAM Néa Auto (1265R, REF M-117012) CPAP recordings on your own computer. Start with your latest recorded night, compare it with recent nights, inspect individual sessions and print a summary for an appointment.

![Néa Reporter dashboard showing 30 synthetic nights](docs/overview.png)

## Start on Linux or macOS

Use Node.js 22 with npm, plus either uv or Python 3.11+ with venv and pip. From the project root, run

```bash
./start
```

Open [Néa Reporter](http://127.0.0.1:8765). The first launch installs dependencies and builds the dashboard. Subsequent launches reuse the local build. Press Ctrl+C in the terminal to stop it. Run `./start --build` for setup alone.

On Linux with a systemd user session, `./start --install-desktop` adds **Néa Reporter** to your app launcher. Opening the shortcut starts the local server on demand. You can also use `./start --background` to start it without opening a window. Stop the background server with `systemctl --user stop nea-reporter`. The shortcut references this checkout, so rerun the installer if you move it.

## The Blood version

[`blood/`](blood) holds the same reporter as one small program, written in [Blood](blood/workspace.blood), with no Python, Node or React. It gives the same numbers: `blood/parity.py` compares both on generated recordings. The Python version stays and works as before.

```bash
cd blood
./dev.sh build          # or ./dev.sh app on a Mac, for a program to double-click
./build/nea             # opens the page in the browser and leaves it running; ./build/nea stop ends it
```

It opens on a plain screen in Romanian that shows the night as a clock. The doctor's sheet is in Romanian too; the detailed screen and the CSV export are in English. The address is `http://127.0.0.1:8766`, one above the Python version's. Bluetooth works only on a Mac here. It keeps its own database, apart from `data/`. `./build/nea import FOLDER` reads a card, and `./build/nea csv FOLDER` writes everything as tables. Blood is an early language, so the version is pinned.

## Bring in recordings

An empty database opens a read-only **Sample data** view. These 30 generated nights live in a separate temporary database. Select the × beside the label to see the empty library, or import your recordings directly from the sample view.

| Source | How to use it | What you get |
|---|---|---|
| SD card | Drop the card folder or ZIP on the page, or use **Import → Choose folder**. Select one device at a time. | Available signals including airflow, pressure and leak, plus events from the recording log |
| Bluetooth | Wake the Néa Auto, enable Bluetooth and choose **Sync Bluetooth**. Use **Import → Sync options** for a device address or to re-read older sessions. | Minute readings and event counts. Bluetooth provides no breath-level airflow or exact event durations. |
| Bluetooth archive | Use **Choose files** with one or more `ble_sync_*.json` archives. | Offline replay of saved minute recordings |
| ez Share Wi-Fi SD | Connect to the card's network and open **Import → ez Share Wi-Fi card**. | The SD recordings available on the card |
| Access Lite or Analyze | Import a CSV, TXT or text-based PDF. Scanned images require a text export. | Nightly summaries where available. Period-only reports appear separately. |

The Bluetooth client allows only read operations. It cannot change machine settings. Imports show added, updated and unchanged counts plus any warnings. Reimport a more complete recording to fill in missing data. Retain your original files.

**Sync Bluetooth** uses the Bluetooth adapter on the computer running the local server. Keep that computer near the Néa and disconnect other apps from the machine while syncing. The dashboard reads up to 500 sessions, stopping at a previously imported session unless you select **Re-read older sessions**. If another computer is closer, run the app there, sync and transfer the resulting `data/raw/ble/ble_sync_*.json` files privately. Drop the files onto the dashboard on the computer where you keep your library.

## Review and export

- **Overview** opens on the most recent recording in the last 30 days of data. The date arrows step between recorded nights in the selected range. **View waveforms** opens the longest recording for that night by default. Choose a different session to keep it selected while you review that night.
- **Nightly trends** shows period values. Choose a metric to plot the recorded nights, or use the calendar for a custom interval. The outlined bar marks the night shown above. Arrow keys move between bars and Enter opens a night.
- **Session times** places up to seven recorded nights on a local clock. Each segment spans a recording from start to finish. Gaps between sessions stay visible. A recording can include pauses, so its span can differ from usage. Summary files may have no start or end times.
- **Night details** lists individual sessions. Open it from the date view, a bar, a session timeline or a history row. Save a private note to record changes such as a mask switch. Use the **With notes** filter to find these nights again.
- **[Waveforms](docs/waveforms.png)** supports zoom, drag to pan, event filters and a clickable timeline. Select an event to center the signals on it. Change sessions with the date list or arrows.
- **Report** uses the same dates. Optional names and report comments stay in the current tab until a reload or dataset change. Private night notes appear only if you check the inclusion box. Choose **Print / Save PDF** to open the print dialog.
- **Export CSV** includes all nights in the date range, regardless of sorting, pagination or history filter. It omits free text and device identifiers. Sample exports are marked and rejected by the personal importer.

## How to read the numbers

Each date uses one source, preferring detailed SD data, then Bluetooth minute data, then a summary. Repeated imports of the same recording do not add hours twice. When more than one device appears, review the warning and check the dates. Use a separate database for each person.

AHI uses events per hour of recorded use. Summary-only nights contribute their reported rates weighted by hours. The event breakdown and the option to exclude central hypopneas use detailed recordings only. Pressure and leak percentiles are duration-weighted averages of available session statistics. A dash indicates missing data. The report shows the four-hour count over both recorded and calendar nights.

The software presents device estimates for review with a clinician. It does not diagnose a condition or prescribe settings.

## Storage, privacy and upgrades

The dashboard uses a local API and bundled fonts. It has no cloud sign-in or analytics. The launcher binds to `127.0.0.1`. Browser requests are restricted to the dashboard origin and loopback development servers on port 5173. Local programs can still access the service. Run it on a trusted computer and keep the data directory and exports private.

The SQLite database and saved notes live in `data/nea.sqlite`. The default raw archive is `data/raw/`. Stop the app before copying the whole `data/` directory for a backup. Data and exported reports can contain identifying information. The app does not encrypt these files.

The first run upgrades older databases and rebuilds the daily summaries. Unverified zero AHI readings from older SD imports are hidden until the log can be checked. Reimport the card to check them. Replay a saved Bluetooth JSON file or re-read older sessions to refresh legacy leak statistics.

To run a second, separate library, use a different database, archive and port together.

```bash
NEA_DB_PATH="$HOME/nea-other/nea.sqlite" NEA_RAW_DIR="$HOME/nea-other/raw" NEA_PORT=8766 ./start
```

## CLI and development

After `./start --build`, run individual commands from the repository root. Replace the example paths with your files.

```bash
ingest/.venv/bin/nea-ingest --help
ingest/.venv/bin/nea-ingest import-sd /path/to/card
ingest/.venv/bin/nea-ingest import-report /path/to/report.csv
ingest/.venv/bin/nea-ingest sync-ble
ingest/.venv/bin/nea-ingest import-ble-dump /path/to/ble_sync_recording.json
ingest/.venv/bin/nea-ingest export-csv --out ./csv_export
```

The CLI export writes session summaries, individual events and Bluetooth minute readings when matching raw captures are available. For another library, put `--db` and `--raw-dir` before the subcommand. The default `generate-fixtures --import` target is `data/fixtures/sample.sqlite`.

The [SD format](docs/sefam-format.md) and [Bluetooth protocol](docs/sefam-ble-protocol.md) describe the source data. The backend uses FastAPI, SQLite and NumPy. The frontend uses React, TypeScript, Vite and Canvas. For live frontend edits, keep the local API running and run `npm run dev` from `web/`.

### Verification

```bash
./start --build
cd ingest
uv pip install --python .venv/bin/python -e ".[dev]"
.venv/bin/ruff check .
.venv/bin/pytest -q
.venv/bin/python benchmarks/bench_pipeline.py
cd ../web
npm run typecheck
npm run lint
npm run build
npm test
```

The browser tests start the compiled app on an ephemeral loopback port with a temporary database and synthetic files. They use system Chromium or Chrome on Linux. Set `CHROMIUM_PATH` to another executable or run `npx playwright install chromium` if needed.

[MIT license](LICENSE)
