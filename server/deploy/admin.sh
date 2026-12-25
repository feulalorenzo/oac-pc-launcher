#!/bin/sh
# The accounts of the installed server, see tools/admin.py. Stop the server first, but for "list", "exhaustion", "battlefield" and "arcade":
#   sudo FOLDER/admin.sh list | password NAME | ban NAME | unban NAME | exhaustion on | exhaustion off | battlefield 2 | arcade open
set -e
[ "$(id -u)" = 0 ] || { echo "Run it with sudo."; exit 1; }
UNIT=/etc/systemd/system/oac-server.service
DEST=$(sed -n 's/^WorkingDirectory=//p' "$UNIT")
# as the user of the server and with its view of the home folders
set -- /usr/bin/env python3 -E -s "$DEST/tools/admin.py" "$@"
for p in $(grep -E '^(ProtectHome|BindPaths)=' "$UNIT"); do set -- -p "$p" "$@"; done
if [ -t 0 ]; then set -- --pty "$@"; else set -- --pipe "$@"; fi
exec systemd-run --quiet --wait --collect --uid=oac -p WorkingDirectory="$DEST" -p UMask=0077 "$@"
