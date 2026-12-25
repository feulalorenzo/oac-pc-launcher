"""Options > Gameloft Connect > Report to GM (client 4.2.5, DlgReport).

  C->S 0x51d  str text, u64 0, u16 0. No answer is expected: the window closes by itself.
The original asked for the name of a player, 14 letters. The launcher lets a whole message be written there, so
it is also how a player without a GitHub account can say what does not work. Every report is one line of
data/reports.txt, with who wrote it, where they were and when.
"""
import datetime
import os
import time

import chat
from common import DATA_DIR, log

FILE = os.path.join(DATA_DIR, "reports.txt")
FILE_MAX = 2_000_000
EVERY_S = 20.0              # one player's reports, at least this far apart
LAST = {}                   # character id -> when the last one was written


def on_report(s, p):
    if 2 + int.from_bytes(p[:2], "little") > len(p):
        return
    text = "".join(c if c.isprintable() else " " for c in chat.rstr(p, 0)[0])[:chat.TEXT_MAX].strip()
    c = s.hero
    if not text:
        return
    now = time.monotonic()
    if now - LAST.get(c["id"], -EVERY_S) < EVERY_S:
        chat.system(s, "Wait a moment before you send another report.")
        return
    try:
        if os.path.exists(FILE) and os.path.getsize(FILE) > FILE_MAX:
            raise OSError("the file is full: move it away")
        x, y, z = c.get("pos", (0.0, 0.0, 0.0))
        with open(FILE, "a", encoding="utf-8") as f:
            f.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M}  {c['name']} (level {c.get('level', 1)}, "
                    f"map {c.get('map', 1)} at {x:.0f} {y:.0f} {z:.0f}): {text}\n")
    except OSError as e:
        log(f"report of {c['name']} not saved: {e}")
        chat.system(s, "Your report could not be saved.")
        return
    LAST[c["id"]] = now
    log(f"report of {c['name']} saved in data/reports.txt")
    chat.system(s, "Thank you: your report was saved for who runs this server.")


HANDLERS = ((0x51d, on_report, 2),)
