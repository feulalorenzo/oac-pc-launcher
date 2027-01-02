"""Players who see each other in the world (client 4.2.5).

  S->C 0x94        u64 player (0x20a << 32 | id) + data: another player is read by libGame 0x2f0a90, the
                   first part of the hero's own data (gs.unit_data), without statistics, bag and quests
  S->C 0x223..0x22c (0x554d84, not 0x225)  the same movement packets the client sends, same layout
                   (0x6d0a58: u64 unit, 4 float, u32, u8, 4 u32 when the u8 is not 0): passed on as they are
  S->C 0x9c        u64 unit: out of sight (0x55492c, 1.3 0x10d), 0x9d u64 unit: removed

Everything else the others must see (hits, casts, life, look, mount...) is already sent to the player who
does it: relay() looks at each packet a session sends to its own client and passes a copy to the players
who have the same unit in sight. Private fields of 0x9e (money, experience...) are left out.
"""
import asyncio
import struct
import time

import chat
import duel
import pvp
from common import BRIEF, log

PLAYER_TYPE, CREATURE_TYPE = 0x20a, 0x40a
SEE, LOSE = 80.0, 95.0          # metres: players, characters and monsters appear / disappear
CREATE, OUT_OF_SIGHT, REMOVE, STATUS, VALUES = 0x94, 0x9c, 0x9d, 0x93, 0x9e
AURA_ADD, AURA_REMOVE = 0x2b6, 0x2b8
MOVES = (0x223, 0x224, 0x226, 0x227, 0x228, 0x229, 0x22a, 0x22b, 0x22c)
MOVE_LEN, STOP_LEN = 45, 29
STOPPED, CAST_START, CAST_GO, CAST_STOP = 0x224, 0x24a, 0x24b, 0x24d
CAST_REST_S = 0.8               # after a spell with a casting time: the gesture is over
# unit first: revive, death, life, fields, hits, casts, auras, transformation, look, mounts
UNIT_FIRST = {0x92, 0x507, STATUS, VALUES, 0x13a, 0x13c, 0x13d, 0x13e, 0x13f, 0x140, 0x24a, 0x24b, 0x24d,
              0x252, AURA_ADD, 0x2ba, 0x315, 0x900, 0x901, 0x89d}
SHOUT = 0x421                   # of a boss; the players' chat has its own rules (chat.py)
RELAYED = UNIT_FIRST | {AURA_REMOVE, REMOVE, 0x96, SHOUT}
# hero fields the others may know: level, sex, race, model, life, mana, speed, class, look, equipment
PUBLIC = {3, 4, 5, 6, 7, 8, 10, 11, 19, 20, 21, 22, *range(25, 31), *range(33, 55)}


def in_world(s):
    return getattr(s, "visible", False) and getattr(s, "hero", None) is not None


def others(s):
    return [x for x in list(chat.ONLINE.values()) if x is not s and in_world(x)]


def seen_by(s):
    """The sessions that have this player on screen."""
    return [x for x in others(s) if getattr(x, "players", {}).get(s.hero_guid) is s]


def _far(a, b, limit):
    import arena
    if arena.match_of(a) is not None and arena.match_of(a) is arena.match_of(b):
        return a.hero.get("map", 1) != b.hero.get("map", 1)      # an arena is small: always in sight
    p, q = a.hero.get("pos", (0, 0, 0)), b.hero.get("pos", (0, 0, 0))
    return a.hero.get("map", 1) != b.hero.get("map", 1) or (p[0] - q[0]) ** 2 + (p[2] - q[2]) ** 2 > limit ** 2


def veiled(to, s):
    """Is `s` invisible to `to`? To its rivals only; the client draws no invisible heroes, so they lose it from sight."""
    import classfx
    import gearfx
    import gs
    f = gs.fight(s)
    return (gearfx.unseen(f) or bool(classfx.effects_on(f, classfx.STEALTH, classfx.VANISH))) and pvp.of(s) in pvp.enemies(to)


# ---------------------------------------------------------------------- appearing and disappearing
def show(to, s):
    """`s` appears on the screen of `to`, with what it has on: mount, buffs, pet."""
    import auras
    import gs
    fight = gs.fight(s)
    to.players[s.hero_guid] = s
    to.send(CREATE, struct.pack("<Q", s.hero_guid) + gs.unit_data(s, pvp.team_for(to, s)), quiet=True, relay=False)
    to.send(STATUS, fight.hero_status(), quiet=True, relay=False)
    if getattr(s, "mounts", None) is not None and s.mounts.mounted:
        to.send(0x900, s.mounts.packet(), relay=False)
    now = time.monotonic()
    for spell, end in list(fight.auras.active.items()):
        if end > now:
            to.send(AURA_ADD, auras.packet(s, s.hero_guid, s.hero_guid, spell, (end - now) * 1000), quiet=True, relay=False)
    pet = getattr(getattr(s, "pets", None), "cr", None)
    if pet is not None:
        to.send(CREATE, struct.pack("<Q", pet.guid) + pet.data(), quiet=True, relay=False)
    if duel.opponent(to) is s:                  # it was invisible: still the one to fight
        to.send(VALUES, duel.flagged(s), quiet=True, relay=False)
    if not BRIEF:
        log(f"players: {to.hero['name']} sees {s.hero['name']}")


def hide(to, s):
    if to.players.pop(s.hero_guid, None) is None:
        return
    pet = getattr(getattr(s, "pets", None), "cr", None)
    if pet is not None:
        to.send(REMOVE, struct.pack("<Q", pet.guid), relay=False)
    to.send(OUT_OF_SIGHT, struct.pack("<Q", s.hero_guid), relay=False)
    if not BRIEF:
        log(f"players: {to.hero['name']} no longer sees {s.hero['name']}")


def update(s):
    """After every step of `s`: who comes into sight, who goes out of it (both ways)."""
    if not in_world(s):
        return
    for x in others(s):
        for to, who in ((x, s), (s, x)):
            known = who.hero_guid in to.players
            if known and (_far(s, x, LOSE) or veiled(to, who)):
                hide(to, who)
            elif not known and not _far(s, x, SEE) and not veiled(to, who):
                show(to, who)


def enter(s):
    """The client of `s` has loaded the map (it starts with no other unit)."""
    s.players = {}
    s.visible = True
    update(s)


def leave(s):
    """Load screen, Main Menu, disconnection: gone for the others."""
    if not in_world(s):
        return
    duel.leave(s)
    for x in seen_by(s):
        hide(x, s)
    s.visible = False
    s.players = {}


def on_move(s, op, p):
    """The movement packet as the client sent it, to those who see the player. The unit must be its own
    and the length the one of a movement packet: nobody moves somebody else."""
    if not in_world(s) or len(p) not in (STOP_LEN, MOVE_LEN) or op not in MOVES:
        return
    if struct.unpack_from("<Q", p)[0] != s.hero_guid:
        return
    s.walking = op != STOPPED
    for x in seen_by(s):
        x.send(op, p, quiet=True, relay=False)


def at_rest(s, spell):
    """The client leaves another player in the gesture of a spell that had a casting time, until its next step: a
    packet of a hero that stands still ends it, if the place is not the one it knows already: 1 cm is enough."""
    if not in_world(s) or s.casts != (spell, False) or getattr(s, "walking", False):
        return
    x, y, z = s.hero["pos"]
    p = struct.pack("<Q4fIB", s.hero_guid, x + 0.01, y, z, s.hero.get("facing", 0.0), 0, 0)
    for x in seen_by(s):
        x.send(STOPPED, p, quiet=True, relay=False)


def on_gesture(s, op, p):
    """Follows the spells of a hero: s.casts = (spell, is its bar running)."""
    spell = struct.unpack_from("<I", p, 8)[0]
    if op == CAST_START:
        s.casts = (spell, True)
    elif op == CAST_GO and getattr(s, "casts", None) == (spell, True):
        s.casts = (spell, False)
        asyncio.get_running_loop().call_later(CAST_REST_S, at_rest, s, spell)
    else:
        s.casts = None


# ---------------------------------------------------------------------- what a player does, for the others
def public_values(p):
    """A 0x9e packet of a player with the public fields only, None without any."""
    guid, n = struct.unpack_from("<QI", p)
    words = (n + 31) // 32
    mask = struct.unpack_from(f"<{words}I", p, 12)
    have = [i for i in range(n) if mask[i // 32] >> (i % 32) & 1]
    vals = struct.unpack_from(f"<{len(have)}I", p, 12 + 4 * words)
    keep = {i: v for i, v in zip(have, vals) if i in PUBLIC}
    if not keep:
        return None
    import combat
    return combat.value_update(guid, keep)


def relay(s, op, p):
    """Called for each packet of the world sent to `s`: the copies for the players around."""
    if op not in RELAYED or len(p) < 8 or len(chat.ONLINE) < 2 or not in_world(s):
        return
    unit = struct.unpack_from("<Q", p, 8 if op == AURA_REMOVE else 0)[0]
    kind = unit >> 32
    if kind == PLAYER_TYPE:
        if unit != s.hero_guid or op in (REMOVE, 0x96, SHOUT):
            return
        if op in (CAST_START, CAST_GO, CAST_STOP):
            on_gesture(s, op, p)
        if op == VALUES:
            p = public_values(p)
            if p is None:
                return
        for x in seen_by(s):
            x.send(op, p, quiet=True, relay=False)
    elif kind == CREATURE_TYPE:
        pet = getattr(getattr(s, "pets", None), "cr", None)
        if pet is not None and pet.guid == unit:
            for x in seen_by(s):
                x.send(op, p, quiet=True, relay=False)
            return
        if op in (REMOVE, 0x96):        # the wild mounts tell every session themselves; corpses: gone()
            return
        cr = getattr(s, "creatures", {}).get(unit)
        if cr is None:
            return
        for x in others(s):
            if x.creatures.get(unit) is cr:
                x.send(op, p, quiet=True, relay=False)


def show_pet(s):
    """The pet of `s` has just appeared on its own screen."""
    cr = s.pets.cr
    for x in seen_by(s):
        x.send(CREATE, struct.pack("<Q", cr.guid) + cr.data(), quiet=True, relay=False)


def gone(cr):
    """A creature leaves the world (corpse, helpers of a boss): for everybody who has it."""
    import world
    world.AWAY.discard(cr)
    for x in list(chat.ONLINE.values()):
        if in_world(x) and x.creatures.get(cr.guid) is cr:
            del x.creatures[cr.guid]
            loot = getattr(x, "loot", None)
            if loot is not None:
                loot.forget(cr.guid)
            x.send(REMOVE, struct.pack("<Q", cr.guid), relay=False)


def gone_object(s, o):
    """A ground object was picked up by `s`."""
    for x in {s, *chat.ONLINE.values()}:
        if o.guid in getattr(x, "objects", ()) and getattr(x, "hero", None) and x.hero.get("map", 1) == o.map:
            x.objects.discard(o.guid)
            # not 0x9d: it only hides a ground object, which then stays hidden when it is sent again
            x.send(OUT_OF_SIGHT, struct.pack("<Q", o.guid), relay=False)


def appear(cr):
    """A creature comes (back) into the world: for everybody near it."""
    import dungeon
    import gs
    for x in list(chat.ONLINE.values()):
        if not in_world(x) or x.hero.get("map", 1) != cr.map or cr.guid in x.creatures:
            continue
        if cr.has_legend and dungeon.legend_here(x.hero) != cr.legend:
            continue                  # dungeon mode: each one meets the monsters of its own
        px, _, pz = x.hero.get("pos", (0, 0, 0))
        if (cr.pos[0] - px) ** 2 + (cr.pos[2] - pz) ** 2 <= SEE ** 2:
            x.creatures[cr.guid] = cr
            x.send(CREATE, struct.pack("<Q", cr.guid) + cr.data(), quiet=True, relay=False)
