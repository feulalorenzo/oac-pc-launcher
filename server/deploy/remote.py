#!/usr/bin/python3 -I
"""Updates or restarts the installed server without the password of sudo; allow-updates.sh installs it as
/usr/local/sbin/oac-remote (owned by root) and lets one user run just these two commands:

    oac-remote update < CODE.tar      (remote-update.sh makes the tar)
    oac-remote restart

It must not be a way to become root for who can change the repository or the folder the server is in. So:
- nothing that arrives is ever run by root: only the names in ALLOWED are taken, and they are run as the user
  "oac" in the sandbox of the service. Unit, installer, DNS tool and this file change only with the password;
- no path of the user is read by root: the code comes from the standard input;
- the folder of the server is opened without following links and must belong to root;
- in the folders the server can write (data/) root does nothing: the user "oac" does it."""
import fcntl
import grp
import io
import os
import pwd
import re
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import time

UNIT = "/etc/systemd/system/oac-server.service"
STATE = "/var/lib/oac-remote"
SAVED = STATE + "/saved"
TRIAL = STATE + "/trial"
KEEP = 5                                # updates whose saves and program are kept
ALLOWED = re.compile(r"[a-z0-9_]+\.py|creature_loot\.txt|tools/(admin|trial)\.py")
NEEDED = {"server.py", "gs.py", "common.py", "creature_loot.txt", "tools/admin.py", "tools/trial.py"}
MAX_BYTES, MAX_FILES = 32 << 20, 500
PORTS = (8080, 8443, 9001, 9002, 20001)
START_S = 90
AS_OAC = ["setpriv", "--reuid=oac", "--regid=oac", "--clear-groups", "--no-new-privs"]


def say(text):
    try:
        print(text, flush=True)
    except OSError:                     # who called has gone: go on all the same
        pass


def run(*cmd, **kw):
    return subprocess.run(cmd, check=True, stdin=subprocess.DEVNULL, **kw)


def enter_server_folder():
    """Goes in the folder of the server; from here on every path in it is relative, whatever happens to its name."""
    with open(UNIT, encoding="utf-8") as f:
        dest = re.search(r"^WorkingDirectory=(/.+)$", f.read(), re.M).group(1)
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    for part in dest.strip("/").split("/"):
        if part in ("", ".", ".."):
            sys.exit("The folder of the server is not a plain path.")
        inner = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
        os.close(fd)
        fd = inner
    st = os.fstat(fd)
    if st.st_uid != 0 or st.st_gid != grp.getgrnam("oac").gr_gid or st.st_mode & 0o022:
        sys.exit("The folder of the server does not belong to root: nothing was done.")
    os.fchdir(fd)
    if not (os.path.isfile("gs.py") and os.path.isfile("tables.bin")):
        sys.exit("The server is not in its folder: nothing was done.")


def read_code():
    raw = sys.stdin.buffer.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        sys.exit("Too big: nothing was done.")
    code = {}
    try:
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as tar:
            for m in tar:
                if m.isdir() and m.name == "tools":
                    continue
                plain = m.type in (tarfile.REGTYPE, tarfile.AREGTYPE) and not m.issparse()
                if not plain or not ALLOWED.fullmatch(m.name) or len(code) >= MAX_FILES:
                    sys.exit(f"Not a file of the server: {m.name!r}. Nothing was done.")
                code[m.name] = tar.extractfile(m).read()
    except tarfile.TarError as e:
        sys.exit(f"Not a tar of the server ({e}): nothing was done.")
    if NEEDED - set(code):
        sys.exit(f"Missing: {', '.join(sorted(NEEDED - set(code)))}. Nothing was done.")
    return code


def put(path, content, gid):
    """Writes a file only root can change and the server can read, in one go."""
    new = path + ".new"
    if os.path.lexists(new):
        os.unlink(new)
    with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), "wb") as f:
        f.write(content)
        os.fchown(f.fileno(), 0, gid)
        os.fchmod(f.fileno(), 0o640)
        f.flush()
        os.fsync(f.fileno())
    os.rename(new, path)


def try_out(code, gid):
    """The new code on a copy of the saves, in a network of its own, while the server goes on."""
    shutil.rmtree(TRIAL, ignore_errors=True)
    os.mkdir(TRIAL, 0o700)
    try:
        os.mkdir(TRIAL + "/tools")
        os.chown(TRIAL + "/tools", 0, gid)
        os.chmod(TRIAL + "/tools", 0o750)
        for name, content in code.items():
            put(f"{TRIAL}/{name}", content, gid)
        with open("tables.bin", "rb") as f:
            put(TRIAL + "/tables.bin", f.read(), gid)
        os.chown(TRIAL, pwd.getpwnam("oac").pw_uid, gid)
        run(*AS_OAC, "cp", "-r", "data", TRIAL + "/data")
        done = subprocess.run(
            ["systemd-run", "--quiet", "--wait", "--collect", "--pipe", "--uid=oac", "-p", "PrivateNetwork=true",
             "-p", "ProtectHome=true", "-p", "ProtectSystem=strict", "-p", "ReadWritePaths=" + TRIAL,
             "-p", "NoNewPrivileges=true", "-p", "CapabilityBoundingSet=", "-p", "PrivateTmp=true",
             "-p", "RuntimeMaxSec=240", "-p", "UMask=0077", "-p", "WorkingDirectory=" + TRIAL,
             "/usr/bin/python3", "-E", "-s", TRIAL + "/tools/trial.py"], stdin=subprocess.DEVNULL)
        if done.returncode:
            sys.exit("Nothing was changed: the server goes on as before.")
    finally:
        shutil.rmtree(TRIAL, ignore_errors=True)


def program():
    return sorted(n for n in os.listdir(".") if n.endswith(".py")) + ["creature_loot.txt", "tools/admin.py"]


def install(code, gid):
    for name in program():
        if name not in code:
            os.unlink(name)
    for name, content in code.items():
        if name != "tools/trial.py":
            put(name, content, gid)
    shutil.rmtree("__pycache__", ignore_errors=True)
    shutil.rmtree("tools/__pycache__", ignore_errors=True)


def save_data(path):
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
        run(*AS_OAC, "tar", "czf", "-", "data", stdout=f)
    with tarfile.open(path) as tar:
        tar.getmember("data/accounts.json")


def restore_data(path):
    run(*AS_OAC, "find", "data", "-mindepth", "1", "-delete")
    with open(path, "rb") as f:
        subprocess.run(AS_OAC + ["tar", "xzpf", "-"], stdin=f, check=True)


def works():
    """Has the service come up, and is it still the same process a few seconds later?"""
    def pid():
        return run("systemctl", "show", "-P", "MainPID", "oac-server", stdout=subprocess.PIPE, text=True).stdout.strip()

    def up():
        for p in PORTS:
            try:
                socket.create_connection(("127.0.0.1", p), 1).close()
            except OSError:
                return False
        return True

    end = time.monotonic() + START_S
    while time.monotonic() < end:
        first = pid()
        if first != "0" and up():
            time.sleep(6)
            if pid() == first and up():
                return True
        time.sleep(1)
    return False


def update():
    gid = grp.getgrnam("oac").gr_gid
    code = read_code()
    enter_server_folder()
    say("Trying the new server on a copy of the saves (the server goes on)...")
    try_out(code, gid)

    old = {}
    for name in program():
        with open(name, "rb") as f:
            old[name] = f.read()
    base = f"{SAVED}/{time.strftime('%Y-%m-%d-%H%M%S')}"
    with tarfile.open(base + "-program.tar.gz", "x:gz") as tar:
        for name in program():
            tar.add(name)

    for s in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
        signal.signal(s, signal.SIG_IGN)            # from here to the end, or back
    say("Stopping the server, saving, installing...")
    saved = False
    try:
        run("systemctl", "stop", "oac-server")
        save_data(base + "-data.tar.gz")
        saved = True
        install(code, gid)
        run("systemctl", "start", "oac-server")
        if not works():
            raise RuntimeError("the new server does not answer")
    except Exception as e:
        say(f"{type(e).__name__}: {e}\nPutting the old server back...")
        subprocess.run(["systemctl", "stop", "oac-server"], stdin=subprocess.DEVNULL)
        try:
            if saved:
                install(old, gid)
                restore_data(base + "-data.tar.gz")
        finally:
            subprocess.run(["systemctl", "start", "oac-server"], stdin=subprocess.DEVNULL)
        sys.exit("The old server is back. The update was not done." if works()
                 else "THE OLD SERVER DOES NOT ANSWER EITHER: see journalctl -u oac-server")
    for kind in ("-program.tar.gz", "-data.tar.gz"):
        for name in sorted(n for n in os.listdir(SAVED) if n.endswith(kind))[:-KEEP]:
            os.unlink(f"{SAVED}/{name}")
    say(f"Updated. The saves of before are in {base}-data.tar.gz")


def main():
    os.environ.clear()
    os.environ.update(PATH="/usr/sbin:/usr/bin:/sbin:/bin", LC_ALL="C.UTF-8")
    os.umask(0o077)
    if os.geteuid() != 0 or sys.argv[1:] not in (["update"], ["restart"]):
        sys.exit("Usage: sudo oac-remote update < CODE.tar | sudo oac-remote restart")
    os.makedirs(SAVED, 0o700, exist_ok=True)
    os.chmod(STATE, 0o711)                          # "oac" goes through it to the trial, SAVED is root's
    lock = open(STATE + "/lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        sys.exit("Another update is running.")
    if sys.argv[1] == "update":
        update()
    else:
        run("systemctl", "restart", "oac-server")
        sys.exit(None if works() else "The server does not answer: see journalctl -u oac-server")


if __name__ == "__main__":
    main()
