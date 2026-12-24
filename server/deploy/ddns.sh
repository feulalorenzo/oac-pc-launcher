#!/bin/sh
# For a server at home, whose address changes: keeps a free Duck DNS name pointing at it.
#   sudo ./ddns.sh NAME       (NAME of NAME.duckdns.org; it asks for the token of your Duck DNS page)
# Run install.sh first. Again with another name or token to change them.
set -e
[ "$(id -u)" = 0 ] || { echo "Run it with sudo."; exit 1; }
NAME=${1%.duckdns.org}
case "$NAME" in ""|*[!A-Za-z0-9-]*) echo "Usage: sudo ./ddns.sh NAME"; exit 1;; esac
UNIT=/etc/systemd/system/oac-server.service
DEST=$(sed -n 's/^WorkingDirectory=//p' "$UNIT" 2>/dev/null || true)
[ -n "$DEST" ] && [ -f "$DEST/tools/ddns.py" ] || { echo "Run install.sh first."; exit 1; }
trap 'stty echo 2>/dev/null || true' EXIT
printf "Duck DNS token (it is not shown): "
stty -echo 2>/dev/null || true
read -r TOKEN
stty echo 2>/dev/null || true
echo
case "$TOKEN" in ""|*[!A-Za-z0-9-]*) echo "That is not a token."; exit 1;; esac

(umask 077; printf 'DUCKDNS_NAME=%s\nDUCKDNS_TOKEN=%s\n' "$NAME" "$TOKEN" > /etc/oac-ddns.conf)
chmod 600 /etc/oac-ddns.conf
cat > /etc/systemd/system/oac-ddns.service <<'U'
[Unit]
Description=Duck DNS name of the Order & Chaos Online server
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
User=oac
EnvironmentFile=/etc/oac-ddns.conf
U
# the same view of the home folders as the server
{ grep -E '^(ProtectHome|BindPaths)=' "$UNIT"; echo "ExecStart=/usr/bin/env python3 -E -s $DEST/tools/ddns.py"; } >> /etc/systemd/system/oac-ddns.service
cat > /etc/systemd/system/oac-ddns.timer <<'U'
[Unit]
Description=Duck DNS name of the Order & Chaos Online server, every 5 minutes

[Timer]
OnBootSec=30
OnUnitActiveSec=5min

[Install]
WantedBy=timers.target
U
systemctl daemon-reload
if ! systemctl start oac-ddns.service; then
    journalctl -u oac-ddns -n 3 --no-pager
    exit 1
fi
systemctl enable --now oac-ddns.timer
echo "$NAME.duckdns.org now points at this line, and follows it when the address changes."
