#!/bin/sh
# Makes "Order and Chaos.app" for both kinds of Mac (runs on a Mac): bundle.sh <arm64 oac> <x86_64 oac> <output folder>
# There are no game files inside: the application asks the player for the APK and the OBB the first time.
# It has an ad-hoc signature (no Apple account): the first time the player allows it in System Settings.
set -e
HERE=$(cd "$(dirname "$0")" && pwd)
APP="$3/Order and Chaos.app"
rm -rf "$APP"; mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
sed "s/@VERSION@/${VER:-0.3.0}/" "$HERE/Info.plist" > "$APP/Contents/Info.plist"
cp "$HERE/server.txt" "$APP/Contents/Resources/"
lipo -create "$1" "$2" -output "$APP/Contents/MacOS/oac"
strip -S -x "$APP/Contents/MacOS/oac"
chmod 755 "$APP/Contents/MacOS/oac"
codesign --force --sign - "$APP"
codesign --verify --strict --deep "$APP"
