#!/usr/bin/env bash
# Unload and remove the macOS launchd LaunchAgent for SEFAM auto-sync.
set -euo pipefail

TARGET_PLIST="${HOME}/Library/LaunchAgents/com.sefam.nea-reporter.autosync.plist"
UID_NUM="$(id -u)"

launchctl bootout "gui/${UID_NUM}" "${TARGET_PLIST}" 2>/dev/null || true
rm -f "${TARGET_PLIST}"
echo "Removed LaunchAgent: ${TARGET_PLIST}"
