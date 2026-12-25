#!/usr/bin/env python3
"""The accounts of the server, from its own computer. The server must be stopped (but for "list", "exhaustion", "battlefield" and "arcade"): it keeps the files in memory.

  python3 tools/admin.py list                 accounts and their characters
  python3 tools/admin.py password NAME        a new password (asked here)
  python3 tools/admin.py ban NAME             keeps an account out
  python3 tools/admin.py unban NAME

These also with the server running:
  python3 tools/admin.py exhaustion on|off    off: Legend dungeons without a daily limit
  python3 tools/admin.py battlefield 2|4|6|8  the fewest players that start a Battlefield (8: as in the original)
  python3 tools/admin.py arcade open|closed|weekly   Nick's Arcade: always open, never, on Saturdays (as at the start)
"""
import getpass
import os
import secrets
import socket
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import accounts  # noqa: E402
import characters  # noqa: E402
import savefile  # noqa: E402
from common import DATA_DIR  # noqa: E402

EXHAUSTION_OFF = os.path.join(DATA_DIR, "exhaustion_off")        # exhaustion.py

BATTLEFIELD_MIN = os.path.join(DATA_DIR, "battlefield_min")       # battlefield.py
ARCADE_MODE = os.path.join(DATA_DIR, "arcade_mode")              # arcade.py


def running():
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", 9001)) == 0


def main():
    args = sys.argv[1:]
    known = accounts.FILE.data["accounts"]
    if args == ["list"]:
        for a in known.values():
            who = ", ".join(f"{c['name']} ({c.get('level', 1)})" for c in characters.of_account(a["uid"]))
            print(f"{a['uid']}  {a['name']}{'  BANNED' if a.get('banned') else ''}  {who}")
        return
    if args[:1] == ["exhaustion"] and args[1:] in (["on"], ["off"]):
        if args[1] == "off":
            open(EXHAUSTION_OFF, "w").close()
        elif os.path.exists(EXHAUSTION_OFF):
            os.remove(EXHAUSTION_OFF)
        print(f"exhaustion is {args[1]}")
        return
    if args[:1] == ["battlefield"] and args[1:] in (["2"], ["4"], ["6"], ["8"]):
        with open(BATTLEFIELD_MIN, "w", encoding="utf-8") as f:
            f.write(args[1])
        print(f"a Battlefield starts with {args[1]} players or more")
        return
    if args[:1] == ["arcade"] and args[1:] in (["open"], ["closed"], ["weekly"]):
        with open(ARCADE_MODE, "w", encoding="utf-8") as f:
            f.write(args[1])
        print(f"Nick's Arcade: {args[1]} (within a minute)")
        return
    if len(args) != 2 or args[0] not in ("password", "ban", "unban"):
        sys.exit(__doc__)
    acc = known.get(args[1].lower())
    if acc is None:
        sys.exit(f"no account {args[1]}")
    if running():
        sys.exit("the server is running: stop it first (sudo systemctl stop oac-server)")
    if args[0] == "password":
        pw = getpass.getpass("New password: ")
        if not pw or pw != getpass.getpass("Again: "):
            sys.exit("the two passwords are not the same")
        acc["salt"] = secrets.token_hex(16)
        acc["pw"] = accounts.hash_password(pw, acc["salt"])
    else:
        acc["banned"] = args[0] == "ban"
    acc["tokens"], acc["token"] = [], ""        # who is in with the old password must log in again
    accounts.FILE.save()
    savefile.flush()
    print("done")


if __name__ == "__main__":
    main()
