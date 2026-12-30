"""Doors of the dungeons that stay shut until some bosses are dead.

Knahswahs Prison: the Executioner and Ariel first, then the door of the last hall opens and Cosmo can be reached. In the
client: the door (staticobject_spawns 2818, kind 4), its animations, and the line everybody reads (String_Script 197). Which
bosses open it: as the players remember it.

A door that is shut is sent as solid (objects.py). S->C 0x305 only plays the animation and changes the state: the client makes
the solid body when the object is created (0x2fdfa0), so the open door is sent again, without it.
"""
import asyncio
import struct

import instances
import objects
from common import log

# spawn of the door -> (map, spawns of the bosses that keep it shut, what is read when it opens)
GATES = {2818: (14, (20009, 21714), "You hear a faraway gate creaking open...")}
OPENING_S = 2.5         # the animation

objects.SHUT |= set(GATES)


def on_kill(cr):
    """A creature is dead: does it open a door of its run?"""
    import world
    for door, (map_id, bosses, line) in GATES.items():
        run = instances.run_of(cr.map)
        if cr.map != map_id or cr.id not in bosses:
            continue
        if not all(any(c is not None and c.dead for c in (world._live.get((b, leg, run)) for leg in (False, True)))
                   for b in bosses):
            continue
        o = next((o for o in objects.all_of(cr.map, [r[1] for r in objects._SPAWNS if r[0] == door]) if o.id == door), None)
        if o is None or o.state:
            continue
        o.state, o.solid = 1, False
        log(f"GS gate {door} opens")
        asyncio.ensure_future(opened(o, line))


async def opened(o, line):
    import chat
    who = [s for s in list(chat.ONLINE.values()) if getattr(s, "hero", None) and s.hero.get("map", 1) == o.map]
    for s in who:
        chat.system(s, line)
        if o.guid in getattr(s, "objects", ()):
            s.send(0x305, struct.pack("<QB", o.guid, 1), relay=False)
    await asyncio.sleep(OPENING_S)
    for s in who:
        if getattr(s, "hero", None) and s.hero.get("map", 1) == o.map and o.guid in getattr(s, "objects", ()):
            s.send(0x9c, struct.pack("<Q", o.guid), relay=False)
            s.send(0x94, struct.pack("<Q", o.guid) + o.data(), relay=False)
