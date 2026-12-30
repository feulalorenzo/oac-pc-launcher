"""Life around the heroes: monsters take a few steps about their place, and the characters of the towns fight.

One loop for the whole world, over the creatures somebody has on screen: the others stand still and cost nothing.

- Monsters walk within WANDER metres of their spawn, at the pace of the table (creature_proto col 41, cm/s; 0 = rooted), a few
  seconds apart. The table says who wandered (creature_spawns col 7 = 1, nearly all within 4 m, col 27) and who followed a path
  (col 26, its number): the points of the paths stayed on the original server. That all of them move, and how little, is
  what was asked for. Dummies, bosses and things (chests, webs, towers...) stay where they are.
- A friendly character goes for a monster within HELP metres that is after somebody, or that has come there from elsewhere: not
  for those that live next to it, or they would fight for ever. It hits with the life and damage of the table, for its level.
  A monster nobody else is after fights back. Who killed it: the hero that had hit it gets experience and loot.
  A character that falls is back after DOWN_S + BACK_S, less than half a minute.
"""
import asyncio
import math
import random
import re
import struct
import time

import chase
import chat
import players
import world
from common import log

TICK = 0.5
WANDER = 1.0
REST = (4.0, 12.0)              # s between two walks
HELP, LEASH = 10.0, 20.0        # m: from the character to the monster; from its place, there it turns back
REACH = 3.0
DOWN_S, BACK_S = 10.0, 15.0
MIN_LEVEL = 5                   # below: beggars, children, pets of the shops
OUTSIDE, DUNGEON = 1, 2         # map_info col 2: no arenas, no battlefields
C_KIND, C_WALK, C_RUN = 1, 41, 42
ANIMALS = (2, 9)                # col 1: of the friendly ones, the horses in the stables, dogs, chickens
THINGS = re.compile(r"[*#]|chest|\btest|dummy|\btrap\b|\bweb\b|\bvine\b|\btree\b|\bball\b|tower|energy core|stone$|remains"
                    r"|sleep|shrine$|shield$|unnamed|control#|judge?ment|hider|barrel|pillar|crystal$", re.I)
HELPLESS = re.compile(r"injur|wounded|^dead |captur|imprison|scared|slave|corpse|victim|student", re.I)

_walkers, _fighters = {}, {}
_loop = None
_tasks = set()


def _name(entry):
    import bosses
    return bosses._cname.get((world._appearance.get(entry) or (0, 0))[1], "")


def walker(entry):
    """Is it a monster that walks about?"""
    if entry not in _walkers:
        p = world._proto.get(entry)
        _walkers[entry] = bool(p and p[C_WALK] > 0 and p[3] < world.BOSS_RANK and entry not in world.DUMMIES
                               and not THINGS.search(_name(entry)))
    return _walkers[entry]


def fighter(entry):
    """Is it a character that can fight?"""
    if entry not in _fighters:
        p, name = world._proto.get(entry), _name(entry)
        _fighters[entry] = bool(p and p[6] == world.FRIENDLY and p[4] >= MIN_LEVEL and p[C_KIND] not in ANIMALS
                                and p[3] < world.BOSS_RANK and p[C_RUN] > 0 and name and not THINGS.search(name) and not HELPLESS.search(name))
    return _fighters[entry]


def held(cr):
    """Is a character of the town fighting this monster?"""
    return bool(getattr(cr, "guards", None))


def start():
    global _loop
    if _loop is None or _loop.done():
        _loop = asyncio.ensure_future(run())


async def run():
    while True:
        await asyncio.sleep(TICK)
        try:
            turn(time.monotonic())
        except Exception as e:  # noqa: BLE001
            log(f"GS life error: {e!r}")


def turn(now):
    seen = {}                                   # creature -> who has it on screen
    for s in list(chat.ONLINE.values()):
        if players.in_world(s) and world.MAP_INFO.get(int(s.hero.get("map", 1)), (0, 0, 0))[2] in (OUTSIDE, DUNGEON):
            for cr in s.creatures.values():
                seen.setdefault(cr, []).append(s)
    guests, guards = [], []
    for cr, who in seen.items():
        if cr.dead or cr.hp <= 0 or cr.returning:
            continue
        if cr.friendly:
            if getattr(cr, "enemy", None) is None and fighter(cr.entry):
                guards.append(cr)
        elif chase.busy(cr) or cr in world.AWAY:
            if not cr.dummy and not getattr(cr, "wild", False):
                guests.append(cr)
        elif now >= getattr(cr, "next_walk", 0.0):
            first = not hasattr(cr, "next_walk")
            cr.next_walk = now + random.uniform(0.0 if first else REST[0], REST[1])
            if not first and walker(cr.entry):
                stroll(cr, who, now)
    for npc in guards if guests else ():
        near = [cr for cr in guests if cr.map == npc.map and abs(cr.pos[1] - npc.pos[1]) <= chase.HEIGHT
                and chase.flat(cr.pos, npc.pos) <= HELP and chase.flat(cr.pos, npc.home) <= LEASH
                and (chase.busy(cr) or chase.flat(cr.home, npc.home) > HELP)]
        if near:
            engage(npc, min(near, key=lambda cr: chase.flat(cr.pos, npc.pos)))


# ---------------------------------------------------------------------- walking about
def stroll(cr, who, now):
    import wildmounts
    if held(cr) or cr.temp or getattr(cr, "wild", False) or getattr(cr, "disabled_until", 0) > now or cr.hp < cr.max_hp:
        return
    a, d = random.uniform(0, 2 * math.pi), WANDER * math.sqrt(random.uniform(0.1, 1.0))
    x, y, z = cr.home
    dest = (x + d * math.cos(a), y, z + d * math.sin(a))
    if chase.flat(cr.pos, dest) < 0.3:
        return
    p = wildmounts.move_packet(cr.guid, dest, min(2.0, world._proto[cr.entry][C_WALK] / 100))
    cr.facing = math.atan2(dest[0] - cr.pos[0], -(dest[2] - cr.pos[2]))
    cr.pos = dest                               # it is there in a second
    for s in who:
        s.send(0x96, p, quiet=True, relay=False)


# ---------------------------------------------------------------------- characters that fight
def engage(npc, cr):
    npc.enemy = cr
    cr.guards = getattr(cr, "guards", []) + [npc]
    log(f"GS {_name(npc.entry)} ({npc.guid:#x}, level {npc.level}) attacks {_name(cr.entry)} ({cr.guid:#x})")
    t = asyncio.ensure_future(battle(npc, cr))
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)


def blow(who, on):
    """Damage of a hit of a creature on another. Some characters have none in the table: about that of their level."""
    lo, hi = who.dmg
    if hi < who.level:
        lo, hi = 3 * who.level, 5 * who.level
    import bosses
    return max(1, int(bosses.guarded(on, random.randint(min(lo, hi), max(lo, hi)))))


def strike(who, on):
    import combat
    dmg = min(blow(who, on), on.hp)
    on.hp -= dmg
    chase.send(on, 0x13e, combat.melee_hit(who.guid, on.guid, dmg))
    chase.send(on, players.STATUS, combat.status(on))


async def battle(npc, cr):
    now = time.monotonic()
    swing, bite = now + npc.attack_ms / 2000, now + max(cr.attack_ms, 800) / 1000
    chase.send(npc, 0x13a, struct.pack("<QQ", npc.guid, cr.guid))
    try:
        while not (npc.dead or npc.hp <= 0 or cr.dead or cr.hp <= 0 or cr.returning) and chase.flat(npc.pos, npc.home) <= LEASH \
                and chase.flat(npc.pos, cr.pos) <= LEASH and any(npc.guid in s.creatures for s in list(chat.ONLINE.values())
                                                                 if players.in_world(s)):
            now, d = time.monotonic(), chase.flat(npc.pos, cr.pos)
            if d > REACH:
                f = (d - chase.STOP) / d
                dest = tuple(a + (b - a) * f for a, b in zip(npc.pos, cr.pos))
                chase.walk(npc, dest, chase.SPEED)
                await asyncio.sleep(chase.TICK)
                chase.advance(npc, dest, chase.SPEED * (time.monotonic() - now))
                continue
            if now >= swing:
                swing = now + max(npc.attack_ms, 1000) / 1000
                strike(npc, cr)
                if cr.hp <= 0:
                    slain(cr)
                    break
            if now >= bite and not chase.busy(cr) and cr.guards[0] is npc and getattr(cr, "disabled_until", 0) <= now:
                bite = now + max(cr.attack_ms, 800) / 1000
                strike(cr, npc)
                if npc.hp <= 0:
                    break
            await asyncio.sleep(0.2)
    finally:
        npc.enemy = None
        cr.guards = [n for n in cr.guards if n is not npc]
        if not npc.dead:
            chase.send(npc, 0x13d, struct.pack("<Q", npc.guid))
        if not cr.dead and not cr.guards and not chase.busy(cr):
            chase.go_home(cr)
        if npc.hp <= 0 and not npc.dead:
            npc.dead = True
            await down(npc)
        else:
            chase.go_home(npc)


def slain(cr):
    """A monster killed by a character: it is the hero's that had hit it, if it is still around."""
    import classfx
    import combat
    f = getattr(cr, "tapped", None) or (cr.foe if cr.temp else None)
    if f is not None and players.in_world(f.s) and f.s.creatures.get(cr.guid) is cr:
        f.kill(cr)
        return
    log(f"GS creature {cr.guid:#x} dead, killed by a character")
    cr.dead = True
    classfx.clear(cr)
    t = asyncio.ensure_future(combat.Combat.corpse(None, cr))
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)


async def down(npc):
    log(f"GS {_name(npc.entry)} ({npc.guid:#x}) falls")
    await asyncio.sleep(DOWN_S)
    players.gone(npc)
    await asyncio.sleep(BACK_S)
    npc.hp, npc.dead, npc.pos, npc.facing = npc.max_hp, False, npc.home, npc.home_facing
    players.appear(npc)
    log(f"GS {_name(npc.entry)} ({npc.guid:#x}) is back")
