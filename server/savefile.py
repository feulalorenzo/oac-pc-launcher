"""The files in data/ (accounts, characters, mail, ...): kept in memory, written a moment after a change.

  save()       marks a file as changed; run() writes the changed ones once a second, all together, so what
               moved from one file to another (an item from a bag to a letter) is on disk in both
  flush()      writes them now (server closing)
  backup()     data/ in a zip in backups/, one a day, the last KEEP are kept

A file is written whole next to the old one, then takes its place: a crash leaves the old or the new one.
A file that cannot be read stops the server: starting empty would overwrite everybody's saves.
"""
import asyncio
import atexit
import datetime
import json
import os
import zipfile

from common import BACKUP_DIR, DATA_DIR, log

FLUSH_S = 1.0
KEEP = 14
FILES = []


class SaveFile:
    def __init__(self, name, empty):
        self.name, self.empty = name, empty
        self.path = os.path.join(DATA_DIR, name)
        self.dirty = False
        self._data = None
        FILES.append(self)

    @property
    def data(self):
        if self._data is None:
            try:
                with open(self.path, encoding="utf-8") as f:
                    self._data = self.decode(json.load(f))
            except FileNotFoundError:
                self._data = self.decode(self.empty())
            except ValueError as e:
                raise SystemExit(f"{self.path} is damaged ({e}): put back a copy from {BACKUP_DIR}") from e
        return self._data

    def save(self):
        self.dirty = True

    # what is in memory <-> what is in the file (characters.py has its own)
    def decode(self, data):
        return data

    def encode(self):
        return json.dumps(self._data, ensure_ascii=False)


def plain(value):
    """A copy made only of what JSON can hold, as if it had been written and read again."""
    return json.loads(json.dumps(value))


def _changed():
    out = []
    for f in FILES:
        if f.dirty:
            out.append((f.path, f.encode()))
            f.dirty = False
    return out


def _write(changed):
    os.makedirs(DATA_DIR, exist_ok=True)
    for path, text in changed:
        fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with open(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
    for path, _ in changed:
        os.replace(path + ".tmp", path)


def flush():
    _write(_changed())


atexit.register(flush)


def backup():
    """Today's copy, if it is not there yet."""
    names = [f.name for f in FILES if os.path.exists(f.path)]
    path = os.path.join(BACKUP_DIR, f"data-{datetime.date.today().isoformat()}.zip")
    if not names or os.path.exists(path):
        return
    os.makedirs(BACKUP_DIR, mode=0o700, exist_ok=True)
    fd = os.open(path + ".tmp", os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o600)
    with open(fd, "w+b") as raw, zipfile.ZipFile(raw, "w", zipfile.ZIP_DEFLATED) as z:
        for n in names:
            z.write(os.path.join(DATA_DIR, n), n)
    os.replace(path + ".tmp", path)
    for old in sorted(n for n in os.listdir(BACKUP_DIR) if n.startswith("data-") and n.endswith(".zip"))[:-KEEP]:
        os.remove(os.path.join(BACKUP_DIR, old))
    log(f"backup: {path}")


async def run():
    loop = asyncio.get_running_loop()
    n = 0
    while True:
        try:
            changed = _changed()
            if changed:
                try:
                    await loop.run_in_executor(None, _write, changed)
                except OSError:
                    for f in FILES:                 # disk full...: try again with everything
                        f.dirty = f.dirty or any(p == f.path for p, _ in changed)
                    raise
            if n % 600 == 0:
                await loop.run_in_executor(None, backup)
        except Exception as e:  # noqa: BLE001
            log(f"SAVE ERROR: {e!r}")
        n += 1
        await asyncio.sleep(FLUSH_S)
