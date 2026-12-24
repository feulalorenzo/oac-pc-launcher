"""Death and revival of the hero.

Packets (worked out from OrderAndChaos.exe and tried in the game):
  S->C 0x106 UPDATE_OBJECT_STATUS with life 0   the hero falls, the ability buttons turn red;
                                 after ~5 s the client opens the window "You are dead! You lost N Copper"
                                 with "Revive here for N Hero Emblem(s)!" and "Revive from cemetery"
  C->S 0x603 (empty)             "Revive from cemetery" (0x14010ffe0, called by 0x1402b2ce7)
  C->S 0xa02 (0x1400f9400)       "Revive here": the client sends it only with enough emblems
                                 (0x1402b2bef: currency 8 >= cost, otherwise message 0x106e). This
                                 version of the window (state 4, cost from 0x054) opens only if
                                 the last one to hit the hero (+0x8850, from the 0x206 hits) is a
                                 creature (0x14008a410 -> 0x1400723a0 looks for its creature_proto).
  C->S 0x04a u32 2               green button of the other version (death without a killer: cost 0,
                                 0x1402b28f0): we treat it as "Revive here"
  S->C 0x054 (0x1400f8d40)       u8, u8, u8, u32, u32, u32 cost in emblems of the revival on the spot
                                 (global 0x140d1d424, shown in the window)
  S->C 0x105 OBJECT_REVIVE       u64 unit: the hero gets up again
Graveyards: map_graveyard.tbl (id, x, height, z, orientation, ?, map, ?): the hero goes to the nearest
one on the same map (if the map has none, the revival is on the spot).
Our rules: no copper lost (the window says "You lost 0 Copper"); at the graveyard the hero comes back
with half of the life, on the spot with all of it.
"""
import math
import struct

import currency
import tables
from common import log

REVIVE_HERE_EMBLEMS = 2
CEMETERY_HP = 0.5
GRAVEYARDS = tables.load("map_graveyard")[1]


def cost_packet():
    return struct.pack("<BBBIII", 0, 0, 0, 0, 0, REVIVE_HERE_EMBLEMS)


def nearest_graveyard(map_id, pos):
    best = None
    for r in GRAVEYARDS:
        if r[6] != map_id:
            continue
        d = (r[1] - pos[0]) ** 2 + (r[3] - pos[2]) ** 2
        if best is None or d < best[0]:
            best = (d, r)
    return best[1] if best else None


def reopen(s):
    """The window closed without a revival: makes the hero get up and fall again, so the client
    reopens it."""
    s.send(0x105, struct.pack("<Q", s.hero_guid))
    s.combat.hero_died()


def on_cemetery(s):
    cb = s.combat
    if not cb.dead:
        return
    c = s.hero
    g = nearest_graveyard(c.get("map", 1), c.get("pos", [0, 0, 0]))
    hp = int(cb.hero_max() * CEMETERY_HP)
    if g is None:
        log("revival: no graveyard on this map, on the spot")
        cb.revive(hp)
        return
    log(f"revival at the graveyard {g[0]} ({math.dist((g[1], g[3]), (c['pos'][0], c['pos'][2])):.0f} m)")
    # first the trip, then the revival once the map is loaded (on_map_loaded): after 0x105 the client
    # sends the old position again with a MOVE_STOP, which would overwrite that of the graveyard
    s.revive_after_load = hp
    s.teleport.go(g[6], (g[1], g[2], g[3]), g[4])


def on_map_loaded(s):
    hp = getattr(s, "revive_after_load", None)
    if hp is not None:
        s.revive_after_load = None
        s.combat.revive(hp)


def on_revive_here(s):
    cb = s.combat
    if not cb.dead:
        return
    if currency.get(s.hero, currency.EMBLEMS) < REVIVE_HERE_EMBLEMS:
        log(f"revival on the spot: {REVIVE_HERE_EMBLEMS} emblems needed")
        reopen(s)
        return
    currency.give(s, currency.EMBLEMS, -REVIVE_HERE_EMBLEMS, "revival on the spot")
    cb.revive(cb.hero_max())
    s.save()
