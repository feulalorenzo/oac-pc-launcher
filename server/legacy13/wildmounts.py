"""Wild mounts to catch (traps: mounts.capture).

Client data (creature_spawns):
  col 1 creature, col 26 path (id of the original server: the points are not in the client), col 28..33
  three variants (creature, chance %): e.g. 35/35/30 or 45/45/10. The rows without variants are
  the special mounts (Glimmermoor Rangers' Stag, Buskin Howler Lion, ...).
  The rows with col 26 = 0 are the still mounts of the stables (Aryurumoka, tutorial): they stay
  normal creatures.

Rules:
  - on every map there is only one wild mount at a time, in one of its spawn points;
  - the variant is chosen with the chances of the table; the special points come up rarely (SPECIAL);
  - the variants with chance <= RARE_WEIGHT % and the special points are rare: their appearance is
    announced in chat to everyone (legendary if the Bond item is orange, quality 5);
  - it always walks, even with nobody near, along a fixed round about its spawn point
    (the original paths are not there: PATH_POINTS points at PATH_RADIUS, always the same for each point);
  - if it is caught (or killed) another one appears after RESPAWN seconds; if nobody takes it,
    after LIFETIME seconds it leaves and another one appears.
"""
import asyncio
import math
import random
import struct
import time

import combat
import loot
import mounts
import tables
import world
from common import log

SPECIAL = 0.05          # chance of choosing a special point (without variants)
RARE_WEIGHT = 10        # 10% variants (and special points): rare, announced in chat
WALK_SPEED = 2.2        # m/s
PAUSE = (3, 10)         # seconds of rest at every point of the round
PATH_POINTS = 8
PATH_RADIUS = (12.0, 30.0)
LIFETIME = 30 * 60
CLAIM = 5 * 60          # after being caught it stays there to be collected for 5 minutes
RESPAWN = 5 * 60
TICK = 1.0
VIEW_RADIUS = 60.0

MAP_NAMES = {r[0]: next((x for x in r if isinstance(x, str)), "") for r in tables.load("map_info")[1]}

# map -> creature_spawns rows of the wild mounts
SPAWNS = {}
for _r in world._spawns:
    if _r[1] in mounts.PROTO_SPELL and _r[26]:
        SPAWNS.setdefault(_r[2], []).append(_r)
WILD_IDS = {r[0] for rows in SPAWNS.values() for r in rows}
world.SKIP_SPAWNS |= WILD_IDS      # the spawn points no longer create still creatures: this module handles them


def variants(row):
    v = [(row[i], row[i + 1]) for i in (28, 30, 32) if row[i] and row[i + 1]]
    return v or [(row[1], 100)]


def quality(entry):
    spell = mounts.PROTO_SPELL.get(entry)
    item = mounts.BOND_ITEM.get(spell)
    r = loot.ITEMS.get(item)
    return r[5] if r else 0


def name(entry):
    spell = mounts.PROTO_SPELL.get(entry)
    return mounts.SPELLS[spell][3] if spell in mounts.SPELLS else str(entry)


def path(row):
    """Closed round about the spawn point, always the same for the same point."""
    rnd = random.Random(row[0])
    x0, y0, z0 = row[3], row[4], row[5]
    start = rnd.uniform(0, 2 * math.pi)
    pts = []
    for i in range(PATH_POINTS):
        a = start + 2 * math.pi * i / PATH_POINTS + rnd.uniform(-0.25, 0.25)
        d = rnd.uniform(*PATH_RADIUS)
        pts.append((x0 + d * math.cos(a), y0, z0 + d * math.sin(a)))
    return [(x0, y0, z0)] + pts


class Wild:
    """The active wild mount of a map."""

    def __init__(self, row, entry):
        r = list(row)
        r[1] = entry
        self.cr = world.Creature(r)
        self.cr.temp = True             # once dead it does not come back by itself (combat.corpse)
        self.cr.wild = True
        self.row = row
        self.path = path(row)
        self.i = 0                       # point it is walking to
        self.src = self.cr.pos
        self.t0 = time.time()
        self.t1 = self.t0 + random.uniform(*PAUSE)   # starts after a rest
        self.seg = 0                     # number of the stretch (to send it once per session)
        self.sent = {}
        self.born = time.time()

    def dest(self):
        return self.path[self.i]

    def update(self, now):
        """Interpolated position; at the arrival point it rests and then goes on to the next."""
        cr = self.cr
        if cr.hp < cr.max_hp or self.captured:
            return                       # wounded (combat handles it) or caught
        if self.moving:
            dx, dy, dz = (self.dest()[k] - self.src[k] for k in range(3))
            dist = math.sqrt(dx * dx + dz * dz) or 0.001
            f = min(1.0, (now - self.t0) * WALK_SPEED / dist)
            cr.pos = (self.src[0] + dx * f, self.src[1] + dy * f, self.src[2] + dz * f)
            cr.facing = math.atan2(dx, -dz)
            if f >= 1.0:
                self.moving = False
                self.src = cr.pos
                self.t1 = now + random.uniform(*PAUSE)
        elif now >= self.t1:
            self.i = (self.i + 1) % len(self.path)
            self.src, self.t0, self.moving = cr.pos, now, True
            self.seg += 1

    moving = False
    captured = 0


ACTIVE = {}          # map -> Wild
NEXT = {}            # map -> when the next one appears
_sessions = lambda: []   # noqa: E731


def creatures_on(map_id):
    w = ACTIVE.get(map_id)
    return [w.cr] if w and not w.cr.dead else []


world.EXTRA.append(creatures_on)


def is_wild(cr):
    return getattr(cr, "wild", False)


def pick(map_id):
    rows = SPAWNS[map_id]
    special = [r for r in rows if not r[28]]
    normal = [r for r in rows if r[28]] or rows
    row = random.choice(special if special and random.random() < SPECIAL else normal)
    v = variants(row)
    i = random.choices(range(len(v)), weights=[w for _, w in v])[0]
    rare = not row[28] or v[i][1] <= RARE_WEIGHT
    return row, v[i][0], rare


def spawn(map_id, want=None):
    row, entry, rare = pick(map_id)
    if want:                     # tests: a given mount (where it can appear)
        for r in SPAWNS[map_id]:
            for e, wgt in variants(r):
                if e == want:
                    row, entry, rare = r, e, not r[28] or wgt <= RARE_WEIGHT
    w = ACTIVE[map_id] = Wild(row, entry)
    q = quality(entry)
    log(f"mounts: on {MAP_NAMES.get(map_id)} ({map_id}) {name(entry)} has appeared (quality {q}{', rare' if rare else ''}) "
        f"at point {row[0]} {tuple(round(x) for x in row[3:6])}")
    if rare:
        text = (f"A rare mount has appeared in {MAP_NAMES.get(map_id, 'the world')}: {name(entry)}!" if q < 5
                else f"A legendary mount has appeared in {MAP_NAMES.get(map_id, 'the world')}: {name(entry)}!")
        import mail
        for s in _sessions():
            if getattr(s, "hero", None):
                mail.notify(s, text)
    return w


def remove(map_id, why):
    """Removes the active mount from all the clients and schedules the next one."""
    w = ACTIVE.pop(map_id, None)
    NEXT[map_id] = time.time() + RESPAWN
    if w is None:
        return
    w.cr.dead = True
    for s in _sessions():
        lt = getattr(s, "loot", {})
        if lt.get(w.cr.guid, {}).get("capture"):
            lt.pop(w.cr.guid, None)          # loot of the catch not collected: it is lost
        crs = getattr(s, "creatures", None)
        if crs is not None and crs.pop(w.cr.guid, None) is not None and w.cr.guid not in lt:
            s.send(0x10c, struct.pack("<Q", w.cr.guid))
    log(f"mounts: {name(w.cr.entry)} on {map_id} {why}; the next one in {RESPAWN} s")


def on_captured(cr):
    """Caught: it stops where it is and stays there to be collected (only whoever caught it has the loot)
    for CLAIM seconds, then it disappears."""
    w = ACTIVE.get(cr.map)
    if w is None or w.cr is not cr:
        return
    w.captured = time.time()
    w.moving = False
    for s in _sessions():
        if cr.guid in getattr(s, "creatures", {}):
            s.send(*combat.move_packet(cr.guid, cr.pos, WALK_SPEED))    # it stops
            s.send(0x106, combat.status(cr.guid, cr.level, 0, cr.max_hp))   # life 0: it slumps
            s.send(0x204, struct.pack("<Q", cr.guid))


def on_claimed(cr):
    remove(cr.map, "collected")


async def run(get_sessions):
    global _sessions
    _sessions = get_sessions
    for m in SPAWNS:
        spawn(m)
    while True:
        try:
            await asyncio.sleep(TICK)
            now = time.time()
            for m in SPAWNS:
                w = ACTIVE.get(m)
                if w is None:
                    if now >= NEXT.get(m, 0):
                        spawn(m)
                    continue
                if w.cr.dead:
                    ACTIVE.pop(m, None)
                    NEXT[m] = now + RESPAWN
                    log(f"mounts: {name(w.cr.entry)} on {m} killed; the next one in {RESPAWN} s")
                    continue
                if w.captured:
                    if now - w.captured > CLAIM:
                        remove(m, "caught but not collected in time")
                    continue
                if now - w.born > LIFETIME and w.cr.hp >= w.cr.max_hp:
                    remove(m, "has left")
                    continue
                w.update(now)
                for s in _sessions():
                    if w.cr.guid in getattr(s, "creatures", {}) and w.sent.get(id(s)) != w.seg:
                        w.sent[id(s)] = w.seg
                        if w.moving:
                            s.send(*combat.move_packet(w.cr.guid, w.dest(), WALK_SPEED))
        except Exception as e:  # noqa: BLE001
            log(f"wild mounts error: {e!r}")
