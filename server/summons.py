"""The stones near the dungeons that call the team there (staticobject_proto kind 105).

A tap opens the client's own window (DlgSummon, 0x4a8af8) with the members of the team, "only in a team" (text 0x53d)
without one. Each name, or "all", casts the spell of the stone (proto col 12):
  C->S 0x247       u32 spell, u64 member; all of them: 0, or whatever the hero has as its target (0x2cf938)
  S->C 0x68b       str who calls, u32 map, 3 float place (0x564cec): the question to the one called
  C->S 0x68c       u8 yes (0x597c74)
  S->C 0x68d       u64 who calls, str name, u64 member, str name, u32 result (0x564ef8): 0 done, 0xa003 the member said
                   no, 0xa017 its level is too low, anything else: it cannot be called
The effect of the spell ("Summon Team Member", type 37) has the lowest level in col 11.
Ours: how near the stone the hero has to be, how long the question stays good.
"""
import math
import struct
import time

import castfx
import chat
import group
import objects
import tables
from chat import pstr
from common import log

KIND, EFFECT, E_KIND, E_LEVEL = 105, 37, 7, 11
REACH, ASK_S = 15.0, 60.0
DONE, REFUSED, LOW_LEVEL, CANNOT = 0, 0xa003, 0xa017, 0xa002
_effects = {r[0]: r for r in tables.load("spell_effect")[1]}


def _levels():
    """{spell of a stone: lowest level}"""
    spells = {p[12] for p in objects._PROTO.values() if p[1] == KIND}
    return {spell: _effects[e][E_LEVEL] for spell in spells if spell in castfx.SPELLS
            for e in castfx.SPELLS[spell][33:38] if e in _effects and _effects[e][E_KIND] == EFFECT}


LEVELS = _levels()


def result(host, s, code):
    p = struct.pack("<Q", host.hero_guid) + pstr(host.hero["name"]) + struct.pack("<Q", s.hero_guid) \
        + pstr(s.hero["name"]) + struct.pack("<I", code)
    host.send(0x68d, p)
    if code != DONE:
        s.send(0x68d, p)


def stone(s, spell):
    c = s.hero
    near = [o for o in objects.near(c.get("map", 1), c["pos"], REACH) if o.kind == KIND and o.datum == spell]
    return min(near, key=lambda o: math.dist(o.pos, c["pos"]), default=None)


def on_cast(s, spell, member):
    """True if it is the spell of a stone."""
    import gs
    if spell not in LEVELS:
        return False
    fight, ob = gs.fight(s), stone(s, spell)
    if ob is None:
        fight.refuse(spell, castfx.TOO_FAR, "no summoning stone here")
    elif group.of(s) is None:
        group.error(s, group.NOT_IN_TEAM)
    else:
        fight.stop_auto()
        fight.work(spell, ob, lambda: call(s, spell, member))
    return True


def call(s, spell, member):
    mates = [x for x in group.mates(s) if x is not s]
    for x in [x for x in mates if x.hero_guid == member] or mates:
        ask(s, x, spell)


def ask(host, s, spell):
    import arena
    import battlefield
    import gs
    c, h = s.hero, host.hero
    if c.get("level", 1) < LEVELS[spell]:
        return result(host, s, LOW_LEVEL)
    if gs.fight(s).dead or not getattr(s, "visible", False) or arena.match_of(s) or battlefield.battle_of(s):
        return result(host, s, CANNOT)
    place = h.get("map", 1), tuple(h["pos"])
    s.summoned = host.hero["id"], place, time.monotonic()
    s.send(0x68b, pstr(h["name"]) + struct.pack("<I3f", place[0], *place[1]))
    log(f"GS summon: {h['name']} calls {c['name']}")


def on_answer(s, p):
    import gs
    import teleport
    who, place, when = getattr(s, "summoned", None) or (None, None, 0)
    s.summoned = None
    host = group.online(who) if who else None
    if host is None or not group.same_group(host, s):
        return
    if not p[0]:
        return result(host, s, REFUSED)
    if time.monotonic() - when > ASK_S or gs.fight(s).dead:
        return result(host, s, CANNOT)
    result(host, s, DONE)
    log(f"GS summon: {s.hero['name']} comes to {host.hero['name']}")
    m, (x, y, z) = place
    teleport.go(s, m, (x + 1.0, y, z))
