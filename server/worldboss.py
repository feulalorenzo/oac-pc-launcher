"""World Bosses of Polynia Island (Mangler, Abyssal Lord, Rammer): the warnings before they come back.

The client has the lines ("In 10 minutes, the Mangler will appear on Polynia Island", String_ShoutContent): who said
them and when was up to the original server. Here everybody in the world reads them in chat, 10 and 5 minutes before.
Where they stand and how long they take: lostbosses.WORLD_BOSSES, world.respawn_s.
"""
import asyncio

import chat
import lostbosses
import tables
from common import log

WARN = (10, 5)                 # minutes before
WORD = {6838: "Mangler", 7320: "Abyssal", 7521: "Rammer"}
_lines = {}


def line(entry, minutes):
    if not _lines:
        for r in tables.load("String_ShoutContent_en")[1]:
            text = str(r[-1]).rstrip("\x00")
            low = text.lower()
            for e, w in WORD.items():
                for m in WARN:
                    if w.lower() in low and f"{m} minutes" in low:
                        _lines.setdefault((e, m), text)
        _lines.setdefault((0, 0), "")
    return _lines.get((entry, minutes)) or f"In {minutes} minutes, {WORD[entry]} will appear on Polynia Island!"


def tell(text):
    for x in list(chat.ONLINE.values()):
        if getattr(x, "hero", None):
            chat.system(x, text)


async def wait(cr, secs):
    """The time until a creature comes back, with the warnings if it is a World Boss."""
    if cr.entry in lostbosses.WORLD_BOSSES:
        log(f"GS world boss {WORD[cr.entry]}: back in {secs / 60:.0f} minutes")
        for m in WARN:
            if secs > m * 60:
                await asyncio.sleep(secs - m * 60)
                tell(line(cr.entry, m))
                secs = m * 60
    await asyncio.sleep(secs)
