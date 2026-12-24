#!/bin/sh
# Updates the installed server with the code of this repository (the game tables stay those installed):
#   sudo server/deploy/update.sh
# First it tries the new code on a copy of the saves, in a network of its own, while the server goes on. If that
# works: stops the server, puts saves and old program in backups/before-update-*.tar.gz, installs, starts it.
# If the new one does not start the old one is put back, saves included.
set -e
[ "$(id -u)" = 0 ] || { echo "Run it with sudo."; exit 1; }
HERE=$(cd "$(dirname "$0")" && pwd)
CODE=$(dirname "$HERE")
UNIT=/etc/systemd/system/oac-server.service
DEST=$(sed -n 's/^WorkingDirectory=//p' "$UNIT" 2>/dev/null || true)
[ -n "$DEST" ] && [ -f "$DEST/tables.bin" ] || { echo "The server is not installed: use install.sh."; exit 1; }

umask 077
T=$(mktemp -d /var/tmp/oac-update.XXXXXX)
trap 'rm -rf "$T"' EXIT
chmod 711 "$T"

# the package install.sh wants, without saves
P=$T/package
mkdir -p "$P/server/tools"
cp "$CODE"/*.py "$CODE/creature_loot.txt" "$DEST/tables.bin" "$P/server/"
cp "$CODE/tools/admin.py" "$CODE/tools/ddns.py" "$P/server/tools/"
cp "$HERE/install.sh" "$HERE/ddns.sh" "$HERE/admin.sh" "$HERE/oac-server.service" "$P/"

echo "Trying the new server on a copy of the saves (up to 2 minutes, the server goes on)..."
R=$T/trial
cp -r "$P/server" "$R"
cp "$CODE/tools/trial.py" "$R/tools/"
cp -r "$DEST/data" "$R/data"
chown -R oac:oac "$R"
systemd-run --quiet --wait --collect --pipe --uid=oac -p PrivateNetwork=true -p ProtectHome=true \
    -p ProtectSystem=strict -p ReadWritePaths="$R" -p NoNewPrivileges=true -p WorkingDirectory="$R" \
    /usr/bin/env python3 -E -s "$R/tools/trial.py" || { echo "Nothing was changed: the server goes on as before."; exit 1; }
rm -rf "$R"

SAVED=$DEST/backups/before-update-$(date +%Y-%m-%d-%H%M%S).tar.gz
back() {
    echo "Putting the old server back..."
    systemctl stop oac-server 2>/dev/null || true
    if [ -n "$1" ]; then
        rm -rf "$DEST/data" "$DEST"/*.py
        tar xzpf "$SAVED" -C "$DEST"
        cp "$T/unit" "$UNIT"
        systemctl daemon-reload
    fi
    systemctl start oac-server
    echo "The old server is back. The update was not done."
    exit 1
}
echo "Stopping the server, saving, installing..."
cp "$UNIT" "$T/unit"
systemctl stop oac-server || back
(cd "$DEST" && tar czpf "$SAVED" --exclude=./backups --exclude=./logs --exclude=__pycache__ .) || back
tar tzf "$SAVED" | grep -q '^\./data/accounts.json$' || back
chown oac:oac "$SAVED"
sh "$P/install.sh" || back saves
echo "Updated. The saves of before are in $SAVED"
