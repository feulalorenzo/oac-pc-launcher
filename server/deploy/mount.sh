#!/bin/sh
# Gives a mount to one hero of the installed server, whatever its level:
#   sudo server/deploy/mount.sh WHO RACE CLASS MOUNT       e.g.  mount.sh mary mendel mage "Pinnacle Pegasus"
# WHO is a word in the name of the account or of the hero. If it does not find exactly one hero of that race and class
# it says which ones there are and stops: nothing is changed.
# First it is done on a copy of the saves, while the server goes on. Then it asks, waits until nobody is playing, stops
# the server, puts the saves in backups/before-mount-*.tar.gz, adds the mount (and nothing else: it checks) and starts
# the server. If something goes wrong the saves of before are put back.
set -e
[ "$(id -u)" = 0 ] || { echo "Run it with sudo."; exit 1; }
[ $# = 4 ] || { sed -n '2,9s/^# \{0,1\}//p' "$0"; exit 1; }
HERE=$(cd "$(dirname "$0")" && pwd)
UNIT=/etc/systemd/system/oac-server.service
DEST=$(sed -n 's/^WorkingDirectory=//p' "$UNIT" 2>/dev/null || true)
[ -n "$DEST" ] && [ -f "$DEST/data/characters.json" ] || { echo "The server is not installed here."; exit 1; }

umask 077
T=$(mktemp -d /var/tmp/oac-mount.XXXXXX)
trap 'rm -rf "$T"' EXIT
chmod 711 "$T"
cp "$HERE/../tools/give_mount.py" "$T/"
chmod 644 "$T/give_mount.py"

# as the user of the server and with its view of the home folders
tool() {
    set -- /usr/bin/env python3 -B -E -s "$T/give_mount.py" "$@"
    for p in $(grep -E '^(ProtectHome|BindPaths)=' "$UNIT"); do set -- -p "$p" "$@"; done
    systemd-run --quiet --wait --collect --pipe --uid=oac -p PrivateNetwork=true -p UMask=0077 "$@"
}

echo "Trying on a copy of the saves (the server goes on)..."
mkdir "$T/copy"
cp "$DEST"/*.py "$DEST/creature_loot.txt" "$DEST/tables.bin" "$T/copy/"
cp -r "$DEST/data" "$T/copy/data"
chown -R oac:oac "$T/copy"
ID=$(tool "$T/copy" find "$1" "$2" "$3" "$4") || { echo "Nothing was changed."; exit 1; }
ID=$(echo "$ID" | tail -n 1)
tool "$T/copy" give "$ID" "$4" >/dev/null || { echo "It does not work on the copy. Nothing was changed."; exit 1; }
printf 'Is it the right hero? [y/N] '
read -r YES || YES=
case "$YES" in [yYsS]*) ;; *) echo "Nothing was changed."; exit 1;; esac

playing() { ss -Htn state established "( sport = :9001 )" | grep -c . || true; }
command -v ss >/dev/null || { echo "The command ss is missing. Nothing was changed."; exit 1; }
[ "$(playing)" = 0 ] || echo "Somebody is playing: waiting until everybody is out (Ctrl+C to give up, nothing was changed)..."
while [ "$(playing)" != 0 ]; do sleep 5; done

SAVED=$DEST/backups/before-mount-$(date +%Y-%m-%d-%H%M%S).tar.gz
trap 'systemctl start oac-server; rm -rf "$T"' EXIT        # whatever happens, the server is on again
systemctl stop oac-server
tar czpf "$SAVED" -C "$DEST" data
tar tzf "$SAVED" | grep -q '^data/characters.json$'
chown oac:oac "$SAVED"
if ! tool "$DEST" give "$ID" "$4"; then
    tar xzpf "$SAVED" -C "$DEST"
    echo "It did not work: the saves of before are back."
    exit 1
fi
echo "Done, the server starts again. The saves of before are in $SAVED"
