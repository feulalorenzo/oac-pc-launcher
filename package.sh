#!/bin/sh
# Builds stripped release binaries for both targets and assembles ready-to-run folders + archives in dist/
#   dist/OaC-PC-linux-x64/      oac + gamedata/ + server/ (needs python3 on the system)
#   dist/OaC-PC-windows-x64/    oac.exe + SDL2.dll + gamedata/ + server/ (with an embeddable Python)
# The launcher starts server/ by itself: the game works standalone, without Gameloft's servers.
# SERVER=<address> ./package.sh: for playing on a server that is always on. The packages have its address in
# gamedata/server.txt and no server of their own.
# The game files (APK + OBB) are NOT included: the user drops their own into gamedata/.
set -e
ROOT=$(cd "$(dirname "$0")" && pwd)
. "$ROOT/scripts/env.sh"
DIST=$ROOT/dist
VER=${VER:-0.1.0}

"$ROOT/scripts/fetch-deps.sh"
"$ROOT/scripts/build-dynarmic.sh" linux
"$ROOT/scripts/build-dynarmic.sh" windows
cmake -S "$ROOT" -B "$ROOT/build/linux-rel" -G Ninja -DCMAKE_BUILD_TYPE=Release -DOAC_STRIP=ON \
  -DCMAKE_C_COMPILER=zcc -DCMAKE_CXX_COMPILER=zc++ -DCMAKE_AR="$DEPS/bin/zar" -DCMAKE_RANLIB="$DEPS/bin/zranlib" >/dev/null
ninja -C "$ROOT/build/linux-rel"
cmake -S "$ROOT" -B "$ROOT/build/windows-rel" -G Ninja -DCMAKE_BUILD_TYPE=Release -DOAC_STRIP=ON -DOAC_CONSOLE=OFF \
  -DCMAKE_SYSTEM_NAME=Windows -DCMAKE_SYSTEM_PROCESSOR=x86_64 \
  -DCMAKE_C_COMPILER=zcc-win -DCMAKE_CXX_COMPILER=zc++-win -DCMAKE_AR="$DEPS/bin/zar" -DCMAKE_RANLIB="$DEPS/bin/zranlib" -DCMAKE_RC_COMPILER=zrc >/dev/null
ninja -C "$ROOT/build/windows-rel"

rm -rf "$DIST/OaC-PC-linux-x64" "$DIST/OaC-PC-windows-x64"
mkdir -p "$DIST/OaC-PC-linux-x64/gamedata" "$DIST/OaC-PC-windows-x64/gamedata"
cp "$ROOT/build/linux-rel/oac" "$DIST/OaC-PC-linux-x64/oac"
chmod +x "$DIST/OaC-PC-linux-x64/oac"
cp "$ROOT/build/windows-rel/oac.exe" "$ROOT/build/windows-rel/SDL2.dll" "$DIST/OaC-PC-windows-x64/"
for d in "$DIST/OaC-PC-linux-x64" "$DIST/OaC-PC-windows-x64"; do
    cp "$ROOT/dist-files/README.txt" "$d/"
    cp "$ROOT/dist-files/hosts.txt.example" "$ROOT/dist-files/PUT-APK-AND-OBB-HERE.txt" "$d/gamedata/"
    [ -z "$SERVER" ] || printf '# Address of the server. Without this file the game starts its own.\r\n%s\r\n' "$SERVER" > "$d/gamedata/server.txt"
done
cp "$ROOT/dist-files/oac.desktop" "$DIST/OaC-PC-linux-x64/"
if [ -z "$SERVER" ]; then
# bundled private server: only the files it runs (no accounts, logs or certificates: made at first start)
for d in "$DIST/OaC-PC-linux-x64" "$DIST/OaC-PC-windows-x64"; do
    mkdir -p "$d/server"
    cp "$ROOT"/server/*.py "$ROOT/server/creature_loot.txt" "$ROOT/server/README.md" "$ROOT/server/hosts.txt.example" "$d/server/"
done
cp -r "$DEPS/python-embed-win64" "$DIST/OaC-PC-windows-x64/server/python"
fi

cd "$DIST"
rm -f "OaC-PC-linux-x64-$VER.tar.gz" "OaC-PC-windows-x64-$VER.zip"
tar czf "OaC-PC-linux-x64-$VER.tar.gz" OaC-PC-linux-x64
python3 - "$VER" <<'PY'
import os, sys, zipfile
ver = sys.argv[1]
with zipfile.ZipFile(f"OaC-PC-windows-x64-{ver}.zip", "w", zipfile.ZIP_DEFLATED) as z:
    for base, _, files in os.walk("OaC-PC-windows-x64"):
        for f in files:
            p = os.path.join(base, f)
            z.write(p, p)
PY
ls -la "$DIST"
