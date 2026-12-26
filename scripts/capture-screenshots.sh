#!/bin/bash
# Documentation screenshots, captured from the real windows on a real screen.
#
# Why on-screen and not offscreen: a window's shadow, corner radius, material
# and elevation are drawn by the window server, not by the view. An offscreen
# bitmap of the same view has none of them, and rendering at a larger scale does
# not bring them back. So the app opens its own window, prints that window's id,
# and the shared protocol in scripts/lib/capture.sh copies exactly what macOS drew:
# it waits for READY, requires a 2x display, a key window and the light appearance,
# keeps the shadow, and writes lossless WebP.
#
# What this driver keeps:
#   * Only Meantime's own windows are captured. Window ids come from the app
#     itself, never from guessing at the window list.
#   * The app is an accessory app and cannot take key focus on its own, so the
#     capture runs from a throwaway .app wrapper launched through LaunchServices.
#   * Sizes come from the design tokens and a fixed clock fixture, so the
#     result does not depend on this machine's window sizes or display.
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck source=scripts/lib/capture.sh
. scripts/lib/capture.sh

OUT="site/screenshots"
SCRATCH="${SWIFT_SCRATCH:-.build.noindex}"
WORK=$(mktemp -d "${TMPDIR:-/tmp}/meantime-screenshots.XXXXXX")
BUNDLE="$WORK/Meantime Capture.app"

# `open` is not the app process, so the app prints its own PID and the protocol stops that one.
capture_stop() {
    local app=''
    [[ ! -f ${CAPTURE_LOG:-} ]] || app=$(capture_field PID)
    if [[ $app =~ ^[0-9]+$ ]]; then
        kill -TERM "$app" 2>/dev/null || true
    fi
    if [[ -n ${CAPTURE_PID:-} ]]; then
        wait "$CAPTURE_PID" 2>/dev/null || true
        CAPTURE_PID=''
    fi
    return 0
}

launch_capture() {
    open -n "$BUNDLE" --stdout "$CAPTURE_LOG" --stderr "$CAPTURE_LOG" --args --capture-window "$1"
}

cleanup() {
    capture_cleanup
    rm -rf "$WORK"
}
trap cleanup EXIT

capture_preflight

swift build --scratch-path "$SCRATCH"
BIN_DIR=$(swift build --scratch-path "$SCRATCH" --show-bin-path)

# A throwaway bundle: LaunchServices is what lets the app become frontmost, and
# a bare binary launched from a shell cannot. It is deleted on exit.
mkdir -p "$BUNDLE/Contents/MacOS" "$BUNDLE/Contents/Frameworks"
cp "$BIN_DIR/Meantime" "$BUNDLE/Contents/MacOS/Meantime Capture"
cp -R "$BIN_DIR/Sparkle.framework" "$BUNDLE/Contents/Frameworks/"
cat > "$BUNDLE/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleExecutable</key><string>Meantime Capture</string>
<key>CFBundleIdentifier</key><string>com.martonpaulo.meantime.capture</string>
<key>CFBundleName</key><string>Meantime Capture</string>
<key>CFBundlePackageType</key><string>APPL</string>
</dict></plist>
PLIST

for subject in panel settings-clocks settings-format settings-general; do
    capture_window --name "$subject" --output-dir "$OUT" -- launch_capture "$subject"
done

echo "Captured screenshots (published width, and the width attribute to use):"
for image in "$OUT"/*.webp; do
    width=$(sips -g pixelWidth "$image" 2>/dev/null | awk '/pixelWidth/ {print $2}')
    height=$(sips -g pixelHeight "$image" 2>/dev/null | awk '/pixelHeight/ {print $2}')
    bytes=$(stat -f%z "$image")
    printf '  %-34s %5s x %-5s  %6s KB   width="%s"\n' \
        "$(basename "$image")" "$width" "$height" "$((bytes / 1024))" "$((width / 2))"
done
