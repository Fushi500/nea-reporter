#!/usr/bin/env bash
# Runs Blood with this project's compiler. `./dev.sh test`, `./dev.sh check`, `./dev.sh build`,
# `./dev.sh app` (Mac).
set -euo pipefail
cd "$(dirname "$0")"
blood="${BLOOD:-$HOME/.blood/bin/blood}"
if [ -z "${BLOOD_CC:-}" ] && ! command -v clang >/dev/null; then
    for c in "$HOME"/UnrealEngine-*/Engine/Extras/ThirdPartyNotUE/SDKs/HostLinux/Linux_x64/*/x86_64-unknown-linux-gnu/bin/clang; do
        [ -x "$c" ] && export BLOOD_CC="$c"
    done
fi
# Compiler scratch files stay beside the project: a full /tmp must not stop a build.
export TMPDIR="$PWD/.blood/tmp"; mkdir -p "$TMPDIR"
# Ties the Bluetooth reason inside the program to its signature. No Apple account needed.
sign() { if [ "$(uname)" = Darwin ]; then codesign --force --sign - --identifier local.nea-reporter "$1"; fi; }
run() { local kind="$1"; shift; if [ -x "$HOME/fleet/bin/fleet-run" ]; then "$HOME/fleet/bin/fleet-run" "$kind" -- "$@"; else "$@"; fi; }
case "${1:-}" in
    build) mkdir -p build; run --build "$blood" build nea.main --opt 3 -o build/nea; sign build/nea ;;
    # On a Mac: a program to double-click, for which macOS asks for Bluetooth in its own name.
    app)
        "./$(basename "$0")" build
        app="build/Néa Reporter.app/Contents"
        mkdir -p "$app/MacOS"
        cp build/nea "$app/MacOS/nea"
        cp mac/Info.plist "$app/Info.plist"
        sign "build/Néa Reporter.app" ;;
    # Quick build for trying things; small enough for the light queue.
    quick) mkdir -p build; run --light "$blood" build nea.main --opt 0 -o build/nea; run --light "$blood" build nea.sync_check.main --opt 0 -o build/nea-sync-check ;;
    *) run --light "$blood" "$@" ;;
esac
