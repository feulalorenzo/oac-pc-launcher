#!/bin/sh
# Lets the user who runs it update and restart the installed server without a password, and nothing else, then
# does the first update:
#   sudo server/deploy/allow-updates.sh             (sudo server/deploy/allow-updates.sh --remove takes it back)
# What it allows is /usr/local/sbin/oac-remote (remote.py here): see there why it does not give root away.
set -e
[ "$(id -u)" = 0 ] || { echo "Run it with sudo."; exit 1; }
RULE=/etc/sudoers.d/oac-remote
TOOL=/usr/local/sbin/oac-remote
if [ "$1" = --remove ]; then
    rm -f "$RULE" "$TOOL"
    echo "Removed: updates and restarts ask for the password again. The server goes on."
    exit 0
fi
case "$SUDO_USER" in ""|root|*[!a-z0-9_-]*) echo "Run it with sudo from your own user."; exit 1;; esac
HERE=$(cd "$(dirname "$0")" && pwd)
mkdir -p /usr/local/sbin
install -o root -g root -m 755 "$HERE/remote.py" "$TOOL"
# a name with a dot is not read by sudo: the rule counts only once checked
(umask 227; echo "$SUDO_USER ALL=(root) NOPASSWD: $TOOL update, $TOOL restart" > "$RULE.new")
visudo -cf "$RULE.new" >/dev/null || { rm -f "$RULE.new"; echo "sudo does not take the rule: nothing was allowed."; exit 1; }
mv -f "$RULE.new" "$RULE"
echo "Allowed. Updating the server..."
exec runuser -u "$SUDO_USER" -- "$HERE/remote-update.sh"
