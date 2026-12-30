#!/usr/bin/env python3
"""Checks the players' installers before they are given out:
    tools/check_release.py <version> <file>...

Opens each file, and the archive inside the Windows and Linux installers, and refuses:
  - any file that is not in the list of those the launcher needs (so: no APK, OBB or game file, no accounts, no logs);
  - text about the person or the PC that built it: home folder, user and host names, git name's e-mail, private
    addresses, names of the accounts in server/data;
  - a server.txt with a number in place of a name, or an installer of another version (where it is written).
It prints nothing private: only what kind of thing was found, and where."""
import getpass, io, json, os, re, socket, subprocess, sys, tarfile, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = "Order and Chaos.app/"
COMMON = {"README.txt", "gamedata/hosts.txt.example", "gamedata/server.txt"}
KINDS = {       # name -> (files allowed, files required)
    "OaC-Setup-windows-x64.exe": (COMMON | {"oac.exe", "SDL2.dll", "uninstall.exe", "icon.ico"},
                                  {"oac.exe", "SDL2.dll", "uninstall.exe", "icon.ico", "gamedata/server.txt"}),
    "OaC-Setup-linux-x64.tar.gz": (COMMON | {"oac", "icon.png"}, {"oac", "icon.png", "gamedata/server.txt"}),
    "OaC-Mac.zip": ({APP + "Contents/" + f for f in ("Info.plist", "PkgInfo", "MacOS/oac", "Resources/server.txt", "Resources/oac.icns",
                                                    "_CodeSignature/CodeResources")},
                    {APP + "Contents/MacOS/oac", APP + "Contents/Resources/server.txt"}),
}
MAX = 60 << 20                                              # far more than an installer, far less than the game


def private_words():
    """(what it is, text) of this PC; never printed."""
    out = [("home folder", os.path.expanduser("~")), ("user name", getpass.getuser())]
    if socket.gethostname() not in ("localhost", "ubuntu"):
        out.append(("host name", socket.gethostname()))
    mail = subprocess.run(["git", "-C", ROOT, "config", "user.email"], capture_output=True, text=True).stdout.strip()
    out.append(("e-mail", mail))
    data = os.environ.get("OAC_DATA") or os.path.join(ROOT, "server", "data")
    try:
        with open(os.path.join(data, "accounts.json"), encoding="utf-8") as f:
            out += [("account name", a["name"]) for a in json.load(f)["accounts"].values()]
    except FileNotFoundError:
        print("note: no server/data here, account names not looked for (OAC_DATA=<folder>)")
    return [(k, w.lower()) for k, w in out if len(w) >= 5]  # (shorter ones, as "test", are everywhere)


PATTERNS = [
    ("home folder", re.compile(rb"/home/[a-z0-9_.-]+/|/Users/(?!Shared|runner/)[a-z0-9_.-]+/|[a-z]:\\users\\[a-z0-9_.-]+", re.I)),
    ("private address", re.compile(rb"(?<![\d.])(?:192\.168|10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}(?![\d.])")),
    ("private key", re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----\s+[A-Za-z0-9+/]{40}")),
]


def look(where, data, words, bad):
    plain = data.replace(b"\0", b"")                        # UTF-16 text of Windows reads as plain text
    for blob in (data, plain):
        low = blob.lower()
        for kind, w in words:
            if re.search(rb"(?<![a-z0-9])" + re.escape(w.encode()) + rb"(?![a-z0-9])", low):
                bad.add(f"{where}: {kind}")
    for kind, rx in PATTERNS:
        if rx.search(data):
            bad.add(f"{where}: {kind}")


def inner_zip(data):
    """The archive with the launcher inside an installer (setup/payload.S)."""
    at = len(data)
    while (at := data.rfind(b"PK\5\6", 0, at)) >= 0:
        size, offset = (int.from_bytes(data[at + k:at + k + 4], "little") for k in (12, 16))
        start = at - size - offset
        if size and start >= 0 and data[start:start + 4] == b"PK\3\4":
            return data[start:at + 22]
    return None


def check(path, version, words):
    name, bad = os.path.basename(path), set()
    if name not in KINDS:
        return {f"{name}: not one of {', '.join(KINDS)}"}
    if os.path.getsize(path) > MAX:
        return {f"{name}: too big, is there a game file in it?"}
    with open(path, "rb") as f:
        data = f.read()
    allowed, required = KINDS[name]
    if name.endswith(".tar.gz"):
        with tarfile.open(fileobj=io.BytesIO(data)) as t:
            members = t.getmembers()
            if [m.name for m in members] != ["OaC-Setup"] or not members[0].isfile():
                return {f"{name}: it must hold OaC-Setup alone"}
            if members[0].uname or members[0].gname or members[0].uid or members[0].gid:
                bad.add(f"{name}: user name in the archive")
            if not members[0].mode & 0o100:
                bad.add(f"{name}: OaC-Setup has no permission to run")
            data = t.extractfile(members[0]).read()
    inner = data if name.endswith(".zip") else inner_zip(data)
    if not inner:
        return bad | {f"{name}: the launcher is not in it"}
    if inner is not data:
        look(f"{name}, installer", data.replace(inner, b""), words, bad)
    if name.endswith(".exe") and version.encode("utf-16-le") not in data:
        bad.add(f"{name}: not version {version}")
    with zipfile.ZipFile(io.BytesIO(inner)) as z:
        names = {i.filename for i in z.infolist() if not i.is_dir()}
        bad |= {f"{name}: unexpected file {n}" for n in names - allowed}
        bad |= {f"{name}: {n} is missing" for n in required - names}
        if sum(i.file_size for i in z.infolist()) > MAX:
            return bad | {f"{name}: too big, is there a game file in it?"}
        for i in z.infolist():
            if i.is_dir():
                continue
            d = z.read(i)
            look(f"{name}, {i.filename}", d, words, bad)
            if i.filename in ("oac.exe", "uninstall.exe") and version.encode("utf-16-le") not in d:
                bad.add(f"{name}: {i.filename} is not version {version}")
            if i.filename.endswith("server.txt"):
                lines = [ln.strip() for ln in d.decode("utf-8", "replace").splitlines()]
                lines = [ln for ln in lines if ln and not ln.startswith("#")]
                if len(lines) != 1 or not re.fullmatch(r"(?=.*[a-z])[a-z0-9-]+(\.[a-z0-9-]+)+", lines[0], re.I):
                    bad.add(f"{name}: server.txt must have one server, by name and not by number")
            if i.filename.endswith("Info.plist") and f"<string>{version}</string>".encode() not in d:
                bad.add(f"{name}: not version {version}")
    return bad


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    words, bad = private_words(), set()
    for path in sys.argv[2:]:
        b = check(path, sys.argv[1], words)
        print(f"{'NO' if b else 'ok'}  {os.path.basename(path)}")
        bad |= b
    if bad:
        sys.exit("\n".join(sorted(bad)) + "\nDo not give these files out.")


if __name__ == "__main__":
    main()
