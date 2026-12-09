#!/usr/bin/env bash
# Automatic SEFAM Néa Auto SD Card & ez Share Wi-Fi SD sync script for macOS (launchd).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
INGEST_BIN="${APP_ROOT}/ingest/.venv/bin/nea-ingest"
DB_PATH="${NEA_DB_PATH:-${APP_ROOT}/data/nea.sqlite}"
RAW_DIR="${NEA_RAW_DIR:-${APP_ROOT}/data/raw}"
EZSHARE_URL="${NEA_EZSHARE_URL:-http://ezshare.card}"
LOCK_DIR="/tmp/nea-reporter-autosync.lock"

log() {
    printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"
}

notify_macos() {
    local title="$1"
    local msg="$2"
    if command -v osascript >/dev/null 2>&1; then
        osascript -e "display notification \"${msg//\"/\\\"}\" with title \"${title//\"/\\\"}\"" >/dev/null 2>&1 || true
    fi
}

# Atomic lock so simultaneous StartOnMount + StartInterval runs never collide
if ! mkdir "${LOCK_DIR}" 2>/dev/null; then
    exit 0
fi
trap 'rmdir "${LOCK_DIR}" 2>/dev/null || true' EXIT

if [[ ! -x "${INGEST_BIN}" ]]; then
    log "ERROR: nea-ingest executable not found at ${INGEST_BIN}. Run setup in README.md first."
    exit 1
fi

total_added=0

# 1. Scan mounted macOS volumes for SEFAM Néa Auto SD card (<vol>/<model>/<serial>/DATA_*)
if [[ -d "/Volumes" ]]; then
    for vol in /Volumes/*; do
        [[ -d "${vol}" ]] || continue
        # Check for 1265R/1279R/1200R/1263R or any <digits><letter>/<digits>/DATA_* layout
        found_sefam=0
        for candidate in "${vol}"/[0-9]*[A-Za-z]/[0-9]*/DATA_* "${vol}"/DATA_*; do
            if [[ -d "${candidate}" ]]; then
                found_sefam=1
                break
            fi
        done

        if [[ "${found_sefam}" -eq 1 ]]; then
            log "Detected SEFAM SD card at ${vol} — starting import..."
            if out="$("${INGEST_BIN}" --db "${DB_PATH}" --raw-dir "${RAW_DIR}" import-sd "${vol}" 2>&1)"; then
                log "${out}"
                if [[ "${out}" =~ \+([0-9]+)\ added ]]; then
                    added="${BASH_REMATCH[1]}"
                    total_added=$((total_added + added))
                fi
            else
                log "WARN: Failed importing ${vol}: ${out}"
            fi
        fi
    done
fi

# 2. Probe ez Share Wi-Fi SD HTTP endpoint if reachable on local network
if command -v curl >/dev/null 2>&1; then
    if curl -fsS --max-time 2 "${EZSHARE_URL%/}/dir?dir=A:" >/dev/null 2>&1; then
        log "Detected reachable ez Share Wi-Fi SD at ${EZSHARE_URL} — starting sync..."
        if out="$("${INGEST_BIN}" --db "${DB_PATH}" --raw-dir "${RAW_DIR}" sync-ezshare --url "${EZSHARE_URL}" 2>&1)"; then
            log "${out}"
            if [[ "${out}" =~ sessions\ \+([0-9]+) ]]; then
                added="${BASH_REMATCH[1]}"
                total_added=$((total_added + added))
            fi
        else
            log "WARN: ez Share sync failed: ${out}"
        fi
    fi
fi

if [[ "${total_added}" -gt 0 ]]; then
    notify_macos "SEFAM Néa Auto Sync" "Imported ${total_added} new sleep session(s) into nea.sqlite."
fi
