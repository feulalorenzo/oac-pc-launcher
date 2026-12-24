#!/usr/bin/env python3
"""Tells Duck DNS the present address of this line (run every 5 minutes by oac-ddns.timer, see deploy/ddns.sh).

The name and the token come from $DUCKDNS_NAME and $DUCKDNS_TOKEN. The token is never printed."""
import os
import sys
import urllib.parse
import urllib.request

URL = "https://www.duckdns.org/update?"


def main():
    q = urllib.parse.urlencode({"domains": os.environ["DUCKDNS_NAME"], "token": os.environ["DUCKDNS_TOKEN"], "ip": ""})
    try:
        with urllib.request.urlopen(URL + q, timeout=20) as r:
            answer = r.read(100).decode("latin1").strip()
    except OSError as e:
        sys.exit(f"Duck DNS cannot be reached: {type(e).__name__}")
    if answer != "OK":
        sys.exit(f"Duck DNS refused the update ({answer}): check the name and the token")


if __name__ == "__main__":
    main()
