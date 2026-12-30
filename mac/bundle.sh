#!/bin/sh
# Makes "Order and Chaos.app" (runs on a Mac): bundle.sh <output folder> <oac>...   (one for each kind of Mac: arm64, x86_64)
# There are no game files inside: the application asks the player for the APK and the OBB the first time.
# It has an ad-hoc signature (no Apple account): the first time the player allows it in System Settings.
set -e
HERE=$(cd "$(dirname "$0")" && pwd)
APP="$1/Order and Chaos.app"; shift
rm -rf "$APP"; mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
sed "s/@VERSION@/${VER:-0.4.6}/" "$HERE/Info.plist" > "$APP/Contents/Info.plist"
cp "$HERE/server.txt" "$HERE/../icon/oac.icns" "$APP/Contents/Resources/"
lipo -create "$@" -output "$APP/Contents/MacOS/oac"
strip -S -x "$APP/Contents/MacOS/oac"
chmod 755 "$APP/Contents/MacOS/oac"
codesign --force --sign - "$APP"
codesign --verify --strict --deep "$APP"
