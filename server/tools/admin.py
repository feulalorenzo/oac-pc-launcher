#!/usr/bin/env python3
"""The accounts of the server, from its own computer. The server must be stopped: it keeps the files in memory.

  python3 tools/admin.py list                 accounts and their characters
  python3 tools/admin.py password NAME        a new password (asked here)
  python3 tools/admin.py ban NAME             keeps an account out
  python3 tools/admin.py unban NAME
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
