"""Monsters that attack whoever comes near, run after them and go back to their place.

  S->C 0x96 u64 unit, u32 0, u32 0, u8 1, f32 speed, f32 0, 3f destination, i32 -1 (wildmounts.move_packet):
            the client walks the unit there and finds the height of the ground by itself

The client has no rule for any of this (the original server decided): creature_proto col 6 says which
monsters attack on their own (0) and which only answer (2). The distances and the speed are our estimates:
AGGRO metres for a monster of the hero's level, one more or less for each level of difference; gray
monsters (combat.GRAY_LEVELS) leave the hero alone, and nobody attacks first who stands in a cemetery (SAFE metres):
some have monsters a few steps away, as the Fish Men of the one above Silence, and who had just come back to life died
again at once. The server knows no walls: they run in a straight line.
"""
import asyncio
import math
import time

import chat
import players
import world
from common import log

AGGRO, AGGRO_MIN, AGGRO_MAX = 8.0, 3.0, 12.0
HEIGHT = 6.0           # not from another floor
LOOK_S = 0.5           # how often the surroundings are checked
SPEED = 6.5            # m/s: a little more than the hero on foot (6)
HOME_SPEED = 9.0
TICK = 0.3
STOP = 1.8             # m from the hero where the monster stops
LEASH, BOSS_LEASH = 40.0, 60.0      # m from its place: there it gives up
LANDING_S = 4.0        # peace after a loading
SAFE = 20.0            # m around the point of a cemetery

_walks = set()


def flat(p, q):
    return math.hypot(p[0] - q[0], p[2] - q[2])


def send(cr, op, payload):
    """To everybody who has the monster on screen."""
    for x in list(chat.ONLINE.values()):
        if players.in_world(x) and x.creatures.get(cr.guid) is cr:
            x.send(op, payload, quiet=True, relay=False)


def walk(cr, dest, speed):
    import wildmounts
    send(cr, 0x96, wildmounts.move_packet(cr.guid, dest, speed))


def advance(cr, dest, metres):
    """Moves the server's position towards dest. True on arrival."""
    d = flat(cr.pos, dest)
    if d > 0.01:
        cr.facing = math.atan2(dest[0] - cr.pos[0], -(dest[2] - cr.pos[2]))
    f = 1.0 if d <= metres else metres / d
    cr.pos = tuple(a + (b - a) * f for a, b in zip(cr.pos, dest))
    if getattr(cr, "wild", False):
        pass                             # wildmounts.py knows where it is
    elif flat(cr.pos, cr.home) > 0.5:
        world.AWAY.add(cr)
    else:
        world.AWAY.discard(cr)
    return f >= 1.0


# ---------------------------------------------------------------------- who is attacked
def radius(level, cr, part=1.0):
    """How near a hero of this level can go to the monster."""
    import combat
    diff = cr.level - level
    if diff <= -combat.GRAY_LEVELS:
        return 0.0
    return min(max(AGGRO + diff, AGGRO_MIN), AGGRO_MAX) * part


def busy(cr):
    foe = getattr(cr, "foe", None)
    return foe is not None and cr.guid in foe.aggro


def notices(cr, pos, level, part=1.0):
    if not cr.aggressive or cr.friendly or cr.dead or cr.hp <= 0 or cr.returning or getattr(cr, "wild", False):
        return False
    r = radius(level, cr, part)
    return r > 0 and abs(cr.pos[1] - pos[1]) <= HEIGHT and flat(cr.pos, pos) <= r and not busy(cr)


def in_cemetery(map_id, pos):
    import teleport
    g = teleport.nearest_graveyard(map_id, pos)
    return g is not None and abs(g[2] - pos[1]) <= HEIGHT and flat(g[1:4], pos) <= SAFE


async def watch(fight):
    """The monsters around the hero of this fight notice it."""
    import arena
    import battlefield
    import classfx
    import racial
    import teleport
    s = fight.s
    try:
        while True:
            await asyncio.sleep(LOOK_S)
            if not players.in_world(s) or fight.dead or classfx.hidden(fight) or teleport.landing(s, LANDING_S) \
                    or arena.match_of(s) is not None or battlefield.battle_of(s) is not None:
                continue
            pos, level = s.hero["pos"], s.hero.get("level", 1)
            if in_cemetery(s.hero.get("map", 1), pos):
                continue
            part = racial.SNEAK if classfx.stacks(fight, racial.PRETENDER) else 1.0
            for cr in list(s.creatures.values()):
                if cr.map == s.hero.get("map", 1) and notices(cr, pos, level, part):
                    log(f"GS {cr.guid:#x} (level {cr.level}) notices the hero at {flat(cr.pos, pos):.1f} m")
                    fight.provoke(cr)
    except asyncio.CancelledError:
        pass


# ---------------------------------------------------------------------- running after the hero
def lost(fight, cr):
    """The hero got away: another map, too far from the monster's place, a loading."""
    import bosses
    s = fight.s
    if not players.in_world(s) or s.hero.get("map", 1) != cr.map or getattr(s, "teleport_then", None):
        return True
    return flat(cr.pos, cr.home) > (BOSS_LEASH if bosses.is_boss(cr) else LEASH) or flat(cr.pos, s.hero["pos"]) > LEASH


def speed(cr):
    """Slower under a chill (auras.py)."""
    end, pct = getattr(cr, "slowed", (0, 0))
    return SPEED * max(0.1, 1 - pct / 100) if end > time.monotonic() else SPEED


def halt(cr):
    """Stunned on the way: it stops where it is."""
    if cr in world.AWAY:
        walk(cr, cr.pos, SPEED)


async def step(fight, cr):
    """One step towards the hero. False: the monster gives up."""
    if lost(fight, cr):
        return False
    hero = fight.s.hero["pos"]
    d = flat(cr.pos, hero)
    f = max(0.0, d - STOP) / d if d > 0.01 else 0.0
    dest = tuple(a + (b - a) * f for a, b in zip(cr.pos, hero))
    v = speed(cr)
    walk(cr, dest, v)
    t = time.monotonic()
    await asyncio.sleep(TICK)
    if not cr.dead:
        advance(cr, dest, v * (time.monotonic() - t))
    return True


def go_home(cr):
    """The fight is over and the monster is alive: back to its place, with all its life."""
    import life
    if cr.dead or cr.returning or getattr(cr, "wild", False) or life.held(cr):
        return                          # held: a character of the town goes on with it
    cr.returning = True
    t = asyncio.ensure_future(_home(cr))
    _walks.add(t)
    t.add_done_callback(_walks.discard)


async def _home(cr):
    import classfx
    import combat
    try:
        t = time.monotonic()
        if flat(cr.pos, cr.home) > 0.5:
            walk(cr, cr.home, HOME_SPEED)
        while not cr.dead and flat(cr.pos, cr.home) > 0.05:
            await asyncio.sleep(TICK)
            now = time.monotonic()
            advance(cr, cr.home, HOME_SPEED * (now - t))
            t = now
        classfx.clear(cr)
        if not cr.dead and cr.hp < cr.max_hp:
            cr.hp = cr.max_hp
            send(cr, players.STATUS, combat.status(cr))
    finally:
        cr.returning, cr.tapped = False, None
