#!/usr/bin/env bash
# Install and load the macOS launchd LaunchAgent for automatic SEFAM SD & ez Share sync.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
TEMPLATE="${SCRIPT_DIR}/com.sefam.nea-reporter.autosync.plist"
TARGET_DIR="${HOME}/Library/LaunchAgents"
TARGET_PLIST="${TARGET_DIR}/com.sefam.nea-reporter.autosync.plist"
UID_NUM="$(id -u)"

chmod +x "${SCRIPT_DIR}/auto_sync.sh"
mkdir -p "${TARGET_DIR}" "${HOME}/Library/Logs"

sed \
    -e "s|__REPO_ROOT__|${APP_ROOT}|g" \
    -e "s|__HOME__|${HOME}|g" \
    "${TEMPLATE}" > "${TARGET_PLIST}"

# Unload prior instance if loaded, then bootstrap cleanly
launchctl bootout "gui/${UID_NUM}" "${TARGET_PLIST}" 2>/dev/null || true
launchctl bootstrap "gui/${UID_NUM}" "${TARGET_PLIST}"

echo "Installed & loaded LaunchAgent: ${TARGET_PLIST}"
echo "Logs: ${HOME}/Library/Logs/nea-reporter-sync.log"
echo "Test immediately: ${SCRIPT_DIR}/auto_sync.sh"
