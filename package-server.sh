#!/bin/sh
# Makes dist/OaC-server.tar.gz: the server alone, for a machine that is always on (see dist-files/SERVER.txt).
#   ./package-server.sh [--with-data]
# It holds the game tables taken from your own OBB: it is for your server, do not publish it.
# --with-data adds the accounts and characters of server/data (close the game first).
set -e
ROOT=$(cd "$(dirname "$0")" && pwd)
OUT=$ROOT/dist/OaC-server
rm -rf "$OUT" "$OUT.tar.gz"
mkdir -p "$OUT/server/tools"
cp "$ROOT"/server/*.py "$ROOT/server/creature_loot.txt" "$OUT/server/"
cp "$ROOT/server/tools/admin.py" "$OUT/server/tools/"
cp "$ROOT/server/deploy/install.sh" "$ROOT/server/deploy/oac-server.service" "$OUT/"
cp "$ROOT/dist-files/SERVER.txt" "$OUT/README.txt"
python3 "$ROOT/server/tools/export_tables.py" "$OUT/server/tables.bin"
if [ "$1" = "--with-data" ]; then
    mkdir "$OUT/server/data"
    cp "$ROOT"/server/data/*.json "$OUT/server/data/"
    rm -f "$OUT/server/data/tokens.json"
fi
(umask 077; tar czf "$OUT.tar.gz" -C "$ROOT/dist" OaC-server)
rm -rf "$OUT"
ls -la "$OUT.tar.gz"
