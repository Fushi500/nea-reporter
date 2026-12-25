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
# Blood can't read a file into a program, so the page's files go in as text it can.
assets() {
    local out=app/src/assets.blood version
    # The version covers the program too: a newer one on the same port replaces the one that runs.
    version=$(cat app/web/* $(ls app/src/*.blood mac/src/* | grep -v assets.blood) | openssl dgst -sha256 -r | cut -c1-12)
    if grep -qs "\"$version\"" "$out"; then return; fi
    {
        echo '/// Made by dev.sh from the files in app/web. Do not edit.'
        echo 'namespace nea.assets'
        echo "pub const VERSION: str = \"$version\""
        echo '/// A file of the page in base64, "" when there is none by that name.'
        echo 'pub fn find(name: str) -> str {'
        echo '    match name {'
        for f in app/web/*; do echo "        \"${f##*/}\" => \"$(base64 < "$f" | tr -d '\n')\""; done
        echo '        _ => ""'
        echo '    }'
        echo '}'
    } > "$out"
}
assets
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
