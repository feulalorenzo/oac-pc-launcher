#!/usr/bin/env python3
"""Tries this copy of the server on a copy of the saves, for deploy/update.sh: it must run where the ports are
free (a network of its own). It fails if the server does not start, logs an error, or if the accounts and
characters (admin.py list) are not the same before and after."""
import os
import signal
import socket
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORTS = (8080, 8443, 9001, 9002, 20001)
START_S, RUN_S = 60, 8
PY = [sys.executable, "-E", "-s"]


def is_open(port):
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


def saves():
    return subprocess.run(PY + [os.path.join(HERE, "tools", "admin.py"), "list"], check=True, timeout=60,
                          stdout=subprocess.PIPE, text=True).stdout


def main():
    if any(is_open(p) for p in PORTS):
        sys.exit("trial: the ports are taken, another server is running here")
    before = saves()
    path = os.path.join(HERE, "trial.log")
    with open(path, "w+", encoding="utf-8") as out:
        server = subprocess.Popen(PY + [os.path.join(HERE, "server.py")], cwd=HERE, stdout=out, stderr=out,
                                  env=dict(os.environ, OAC_LISTEN="127.0.0.1", OAC_LOG="brief", PYTHONUNBUFFERED="1"))
        try:
            end = time.monotonic() + START_S
            up = False
            while not up and server.poll() is None and time.monotonic() < end:
                time.sleep(0.5)
                up = all(is_open(p) for p in PORTS)
            if up:
                time.sleep(RUN_S)               # its first saves and backup
            alive = server.poll() is None
        finally:
            if server.poll() is None:
                server.send_signal(signal.SIGTERM)
                try:
                    server.wait(30)
                except subprocess.TimeoutExpired:
                    server.kill()
        out.seek(0)
        log = out.read()
    if not up or not alive or server.returncode != 0 or "Traceback" in log or "SAVE ERROR" in log:
        sys.exit(f"trial: the new server does not work (exit code {server.returncode}):\n{log[-3000:]}")
    if saves() != before:
        sys.exit("trial: the accounts or characters are not the same after the new server ran")
    print(f"trial: the new server works, {len(before.splitlines())} accounts and their characters are intact")


if __name__ == "__main__":
    main()
