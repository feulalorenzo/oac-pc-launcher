#!/bin/sh
# Installs or updates the server on a Linux machine with systemd and Python 3.10 or later (Ubuntu and Mint
# since 2022, Debian 12, Fedora, Arch...; x86 or ARM):
#   sudo ./install.sh [FOLDER]
# It goes in FOLDER (/opt/oac-server if not given; an update finds the folder by itself), runs as the user
# "oac", starts with the machine and again if it falls.
# Accounts and characters (data/), certs/ and backups/ of an installed server are never touched; those in
# this package (package-server.sh --with-data) are used only if there are none yet.
set -e
[ "$(id -u)" = 0 ] || { echo "Run it with sudo."; exit 1; }
SRC=$(cd "$(dirname "$0")" && pwd)
UNIT=/etc/systemd/system/oac-server.service
NOW=$(sed -n 's/^WorkingDirectory=//p' "$UNIT" 2>/dev/null || true)
if [ -n "$1" ]; then DEST=$(realpath -m -- "$1"); else DEST=${NOW:-/opt/oac-server}; fi
case "$DEST" in
    /|*[!A-Za-z0-9/._-]*) echo "The path of the folder can have only letters, digits and . _ - in it: $DEST"; exit 1;;
esac
if [ -n "$NOW" ] && [ "$NOW" != "$DEST" ] && [ -e "$NOW" ]; then
    echo "The server is already in $NOW: run this without a folder to update it. Nothing was changed."; exit 1
fi
# it becomes a folder of the server alone: never one with something else in it
if [ -e "$DEST" ] && [ ! -f "$DEST/gs.py" ] && [ -n "$(ls -A "$DEST")" ]; then
    echo "$DEST is not empty: give the name of a new folder, e.g. $DEST/oac-server"; exit 1
fi
PORTS="8080 8443 9001 9002 20001"

[ -d /run/systemd/system ] || [ -n "$OAC_NO_SYSTEMD_CHECK" ] || { echo "This Linux does not use systemd: start server/server.py by hand."; exit 1; }
command -v python3 >/dev/null || { echo "Python 3 is missing: install it with the package manager (python3)."; exit 1; }
python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' || { echo "Python 3.10 or later is needed, this is $(python3 -V)."; exit 1; }
[ -f "$SRC/server/tables.bin" ] || { echo "server/tables.bin is missing: make the package with package-server.sh."; exit 1; }

# does it all load with the Python of this machine? Before touching the server that is running
(cd "$SRC/server" && python3 -E -s -c "import gs, web, services, store") || { echo "The server does not start with $(python3 -V): nothing was changed."; exit 1; }
rm -rf "$SRC/server/logs"

id oac >/dev/null 2>&1 || useradd --system --home-dir "$DEST" --shell "$(command -v nologin || echo /bin/false)" oac
systemctl stop oac-server 2>/dev/null || true
mkdir -p "$DEST/tools"
rm -f "$DEST"/*.py
cp "$SRC"/server/*.py "$SRC/server/creature_loot.txt" "$SRC/server/tables.bin" "$DEST/"
cp "$SRC"/server/tools/*.py "$DEST/tools/"
if [ -d "$SRC/server/data" ] && [ ! -e "$DEST/data" ]; then
    cp -r "$SRC/server/data" "$DEST/data"
    echo "Accounts and characters of the package installed."
fi
cp "$SRC/admin.sh" "$DEST/"
chmod 755 "$DEST/admin.sh"
# the server can change its data, not its own program (admin.sh is run by root)
mkdir -p "$DEST/data" "$DEST/certs" "$DEST/logs" "$DEST/backups"
rm -rf "$DEST/__pycache__"
chown -R root:oac "$DEST"
chmod -R u=rwX,g=rX,o= "$DEST"
for d in data certs logs backups; do
    chown -R oac:oac "$DEST/$d"
    chmod -R u=rwX,go= "$DEST/$d"
done
# in a home folder the server sees its own folder and nothing else of the homes
case "$DEST" in
    /home/*|/root/*) HOMES="ProtectHome=tmpfs\nBindPaths=$DEST";;
    *) HOMES="ProtectHome=true";;
esac
sed -e "s|^ProtectHome=.*|$HOMES|" -e "s|/opt/oac-server|$DEST|g" "$SRC/oac-server.service" > "$UNIT"
systemctl daemon-reload
systemctl enable oac-server >/dev/null 2>&1
systemctl start oac-server

# the machine's own firewall; the provider's one is opened from its web site
if command -v ufw >/dev/null && ufw status | grep -q "Status: active"; then
    for p in $PORTS; do ufw allow "$p/tcp" >/dev/null; done
elif command -v firewall-cmd >/dev/null && firewall-cmd --state >/dev/null 2>&1; then
    for p in $PORTS; do firewall-cmd --quiet --permanent --add-port="$p/tcp"; done
    firewall-cmd --quiet --reload
elif command -v iptables >/dev/null && iptables -S INPUT 2>/dev/null | grep -Eq -- "-j (REJECT|DROP)|-P INPUT DROP"; then
    # Oracle Cloud's Ubuntu images come with everything closed but SSH
    for p in $PORTS; do
        iptables -C INPUT -p tcp --dport "$p" -j ACCEPT 2>/dev/null || iptables -I INPUT -p tcp --dport "$p" -j ACCEPT
    done
    if command -v netfilter-persistent >/dev/null; then
        netfilter-persistent save >/dev/null 2>&1
    else
        echo "NOTE: the ports are open until the next restart of the machine: install iptables-persistent and run this again."
    fi
fi

for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 21 22 23 24 25 26 27 28 29 30; do
    if python3 -c 'import socket; [socket.create_connection(("127.0.0.1", p), 1) for p in (8080, 8443, 9001, 9002, 20001)]' 2>/dev/null; then
        echo "The server is running in $DEST. Open TCP ports $PORTS on the router (or the provider's firewall) too."
        exit 0
    fi
    sleep 2
done
echo "The server does not answer. Its last messages:"
journalctl -u oac-server -n 30 --no-pager
exit 1
