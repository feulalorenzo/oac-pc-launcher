#!/bin/sh
# Updates the installed server with the last commit of this checkout, without a password (allow-updates.sh first).
# Changes to the unit, the installer or the DNS tool need update.sh and the password.
set -e
cd "$(dirname "$0")/.."
T=$(mktemp)
trap 'rm -f "$T"' EXIT
git ls-tree --name-only HEAD | grep -E '^[a-z0-9_]+\.py$' |
    xargs git archive --format=tar -o "$T" HEAD creature_loot.txt tools/admin.py tools/trial.py
sudo -n /usr/local/sbin/oac-remote update < "$T"
