#!/bin/sh
# Builds stripped release binaries for both targets and puts them in the players' installers:
#   dist/OaC-Setup-windows-x64.exe
#   dist/OaC-Setup-linux-x64.tar.gz   (one program, OaC-Setup)
# The installer asks for the player's own APK and OBB and for a folder, and installs there a game that needs nothing
# else (setup/). The game files are NOT included.
# SERVER=<address> ./package.sh: for playing on a server that is always on. The installed game has its address in
# gamedata/server.txt and no server of its own. Without SERVER the launcher starts the bundled server by itself
# (Linux: needs python3 on the system; Windows: an embeddable Python is inside).
set -e
ROOT=$(cd "$(dirname "$0")" && pwd)
. "$ROOT/scripts/env.sh"
DIST=$ROOT/dist
VER=${VER:-0.4.8}

"$ROOT/scripts/fetch-deps.sh"
"$ROOT/scripts/build-dynarmic.sh" linux
"$ROOT/scripts/build-dynarmic.sh" windows
cmake -S "$ROOT" -B "$ROOT/build/linux-rel" -G Ninja -DCMAKE_BUILD_TYPE=Release -DOAC_STRIP=ON -DOAC_VERSION="$VER" \
  -DCMAKE_C_COMPILER=zcc -DCMAKE_CXX_COMPILER=zc++ -DCMAKE_AR="$DEPS/bin/zar" -DCMAKE_RANLIB="$DEPS/bin/zranlib" >/dev/null
ninja -C "$ROOT/build/linux-rel"
cmake -S "$ROOT" -B "$ROOT/build/windows-rel" -G Ninja -DCMAKE_BUILD_TYPE=Release -DOAC_STRIP=ON -DOAC_CONSOLE=OFF -DOAC_VERSION="$VER" \
  -DCMAKE_SYSTEM_NAME=Windows -DCMAKE_SYSTEM_PROCESSOR=x86_64 \
  -DCMAKE_C_COMPILER=zcc-win -DCMAKE_CXX_COMPILER=zc++-win -DCMAKE_AR="$DEPS/bin/zar" -DCMAKE_RANLIB="$DEPS/bin/zranlib" -DCMAKE_RC_COMPILER=zrc >/dev/null
ninja -C "$ROOT/build/windows-rel"

# the files to install, one folder for each system
STAGE=$ROOT/build/stage
rm -rf "$STAGE"
mkdir -p "$STAGE/linux/gamedata" "$STAGE/windows/gamedata" "$DIST"
cp "$ROOT/build/linux-rel/oac" "$STAGE/linux/oac"
cp "$ROOT/icon/oac.png" "$STAGE/linux/icon.png"             # for the menu entry and the shortcuts (setup.h, kIcon)
cp "$ROOT/icon/oac.ico" "$STAGE/windows/icon.ico"
cp "$ROOT/build/windows-rel/oac.exe" "$ROOT/build/windows-rel/SDL2.dll" "$STAGE/windows/"
for d in "$STAGE/linux" "$STAGE/windows"; do
    cp "$ROOT/dist-files/README.txt" "$d/"
    cp "$ROOT/dist-files/hosts.txt.example" "$d/gamedata/"
    if [ -n "$SERVER" ]; then
        printf '# Address of the server. Without this file the game starts its own.\r\n%s\r\n' "$SERVER" > "$d/gamedata/server.txt"
    else
        # bundled private server: only the files it runs (no accounts, logs or certificates: made at first start)
        mkdir -p "$d/server"
        cp "$ROOT"/server/*.py "$ROOT/server/creature_loot.txt" "$ROOT/server/README.md" "$ROOT/server/hosts.txt.example" "$d/server/"
    fi
done
[ -n "$SERVER" ] || cp -r "$DEPS/python-embed-win64" "$STAGE/windows/server/python"

# the Windows uninstaller: a small program that knows the names of the files above
python3 - "$STAGE/windows" "$STAGE/windows-names.inc" <<'PY'
import json, os, sys
src, out = sys.argv[1:]
names = sorted(os.path.relpath(os.path.join(b, f), src) for b, _, files in os.walk(src) for f in files)
with open(out, "w") as f:
    f.writelines(json.dumps(n) + ",\n" for n in names)
PY
setup_windows() { # target
    cmake -S "$ROOT/setup" -B "$ROOT/build/setup-windows" -G Ninja -DCMAKE_BUILD_TYPE=Release -DOAC_PAYLOAD="$STAGE/windows.zip" -DOAC_VERSION="$VER" \
      -DOAC_NAMES="$STAGE/windows-names.inc" -DMINIZ_DIR="$DEPS/miniz" -DCMAKE_SYSTEM_NAME=Windows -DCMAKE_SYSTEM_PROCESSOR=x86_64 \
      -DCMAKE_C_COMPILER=zcc-win -DCMAKE_CXX_COMPILER=zc++-win -DCMAKE_AR="$DEPS/bin/zar" -DCMAKE_RANLIB="$DEPS/bin/zranlib" >/dev/null
    ninja -C "$ROOT/build/setup-windows" "$1"
}
setup_windows uninstall
cp "$ROOT/build/setup-windows/uninstall.exe" "$STAGE/windows/"

# the installers, with those files inside
for t in linux windows; do
    python3 - "$STAGE/$t" "$STAGE/$t.zip" <<'PY'
import os, sys, zipfile
src, out = sys.argv[1:]
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
    for base, _, files in os.walk(src):
        for f in sorted(files):
            p = os.path.join(base, f)
            z.write(p, os.path.relpath(p, src))
PY
done
cmake -S "$ROOT/setup" -B "$ROOT/build/setup-linux" -G Ninja -DCMAKE_BUILD_TYPE=Release -DOAC_PAYLOAD="$STAGE/linux.zip" -DOAC_VERSION="$VER" \
  -DMINIZ_DIR="$DEPS/miniz" -DCMAKE_C_COMPILER=zcc -DCMAKE_CXX_COMPILER=zc++ -DCMAKE_AR="$DEPS/bin/zar" -DCMAKE_RANLIB="$DEPS/bin/zranlib" >/dev/null
ninja -C "$ROOT/build/setup-linux"
setup_windows oac-setup
cp "$ROOT/build/setup-windows/oac-setup.exe" "$DIST/OaC-Setup-windows-x64.exe"
cp "$ROOT/build/setup-linux/oac-setup" "$STAGE/OaC-Setup"
# (.tar.gz: a program downloaded alone loses the permission to run)
tar --owner=0 --group=0 --numeric-owner -czf "$DIST/OaC-Setup-linux-x64.tar.gz" -C "$STAGE" OaC-Setup
ls -la "$DIST"
