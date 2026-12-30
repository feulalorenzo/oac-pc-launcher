"""Wild mounts to catch with traps (as in the 1.3 server).

creature_spawns rows whose creature is a mountprototype (= the model of a mount spell):
  col 26 path (id of the original server: the points are not in the client), col 28..33 three
  variants (creature, % chance), e.g. 35/35/30 or 45/45/10. Rows without variants are the special
  mounts (Glimmermoor Rangers' Stag, Buskin Howler Lion, ...). Rows with col 26 = 0 are the mounts
  standing in the stables (Aryurumoka, tutorial): they stay normal creatures.

Three pets (Vicky and the two Stans) and the Magic Lambs and Elephants are in the same rows (pets.WILD): they
share the mounts' turn, as on the wiki ("if a mount is up in that zone a pet will not also be up"). Rows
with variants but no path stand still.

Rules:
  - one wild mount per map at a time, at one of its spawn points;
  - the variant is picked with the table's chances; special points come out rarely (SPECIAL);
  - variants at <= RARE_WEIGHT % and special points are rare: everybody is told in chat
    (legendary if the bond item is orange, quality 5);
  - it always walks a fixed round around its spawn point (the original paths are not in the client:
    PATH_POINTS points at PATH_RADIUS, always the same for a point);
  - a trap that fails makes it run away from the hero, then it goes back to its round;
  - caught (the bond goes to the bag, mounts.capture) or killed: a new one after RESPAWN; left alone
    for LIFETIME: it goes and a new one comes.

S->C 0x96 (0x554cd0 -> creature vtable +0x2b8 = 0x2e0da0, 1.3 0x104): u64 unit, u8, u8, i32 state
  (< 0 stops it), f32 speed, f32, 3f dest, i32 n points (-1: walk straight from where it is to dest,
  0x2e1418; the height comes from the ground).
"""
import asyncio
import math
import os
import random
import struct
import time

import chat
import mounts
import pets
import tables
import world
from common import log

SPECIAL = 0.05
RARE_WEIGHT = 10
WALK_SPEED = 2.2
PET_SPEED = 5.0          # "harder to catch since they run faster" (wiki, Trappable Pets); our guess
FLEE_SPEED, FLEE_DIST = 6.5, 16.0     # after a failed trap (our guess)
PAUSE = (3, 10) if not os.environ.get("OAC_TEST_WILD_STILL") else (600, 601)   # tests: it stands still
PATH_POINTS = 8
PATH_RADIUS = (12.0, 30.0)
LIFETIME = 30 * 60
RESPAWN = 5 * 60
TICK = 1.0
MOVE = 0x96
TEST_WANT = int(os.environ.get("OAC_TEST_WILD", "0"))   # tests: this mount, at the point nearest the hero

# The names the player reads on the map and on entering a place (String_Zones), not those of map_info ("under world",
# "DraronBorn World"): col 2 the zone around this one, 3 map, 4 and 6 / 8 and 10 the corners
_ZONE_NAMES = {r[0]: " ".join(r[-1].rstrip("\x00").split()) for r in tables.load("String_Zones_en")[1]}
_ZONES = {r[0]: r for r in tables.load("zones")[1] if _ZONE_NAMES.get(r[0], "zone") not in ("", "zone")}


def place_name(map_id, x, z):
    """"Mushroom Marsh, Under Realm": the smallest place with a name around this point, and its region."""
    around = [r for r in _ZONES.values() if r[3] == map_id and r[4] <= x <= r[8] and r[6] <= z <= r[10]]
    if not around:
        return "a faraway land"
    zone = region = min(around, key=lambda r: (r[8] - r[4]) * (r[10] - r[6]))
    while region[2] in _ZONES and region[2] != region[0]:
        region = _ZONES[region[2]]
    return ", ".join(dict.fromkeys((_ZONE_NAMES[zone[0]], _ZONE_NAMES[region[0]])))


SPAWNS = {}
for _r in world._spawns:
    if _r[1] in mounts.PROTO_SPELL and (_r[26] or _r[28]) and mounts.PROTO_SPELL[_r[1]] in mounts.BOND_ITEM:
        SPAWNS.setdefault(_r[2], []).append(_r)
world.SKIP_SPAWNS |= {r[0] for rows in SPAWNS.values() for r in rows}
SPAWNS.pop(35, None)        # "Sky-Summit": no portal, route or teleport of the game leads there


def move_packet(guid, dest, speed=WALK_SPEED):
    return struct.pack("<QBBiff3fi", guid, 0, 0, 1, speed, 0.0, *dest, -1)


def variants(row):
    v = [(row[i], row[i + 1]) for i in (28, 30, 32) if row[i] and row[i + 1] and catchable(row[i])]
    return v or [(row[1], 100)]


def catchable(entry):
    return mounts.PROTO_SPELL.get(entry) in mounts.BOND_ITEM


def name(entry):
    if entry in pets.WILD:
        return pets.creature_name(entry)
    sp = mounts.PROTO_SPELL.get(entry)
    return mounts.SPELLS[sp][3] if sp else str(entry)


def quality(entry):
    r = mounts.ITEMS.get(mounts.BOND_ITEM.get(mounts.PROTO_SPELL.get(entry)))
    return r[5] if r else 0


def path(row):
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
    moving = False

    def __init__(self, row, entry):
        r = list(row)
        r[1] = entry
        self.cr = world.Creature(r)
        self.cr.temp = True       # killed: it does not come back by itself (combat.corpse)
        self.cr.wild = True
        self.row = row
        self.path = path(row) if row[26] else [self.src_of(row)]     # no path: it stays where it is
        self.speed = PET_SPEED if entry in pets.WILD else WALK_SPEED
        self.flee = None          # where it runs to after a failed trap
        self.i = 0
        self.src = self.cr.pos
        self.t0 = time.time()
        self.t1 = self.t0 + random.uniform(*PAUSE)
        self.seg = 0
        self.sent = {}
        self.born = time.time()

    @staticmethod
    def src_of(row):
        return row[3], row[4], row[5]

    def dest(self):
        return self.flee or self.path[self.i]

    def pace(self):
        return FLEE_SPEED if self.flee else self.speed

    def startle(self, hx, hz, now):
        """A trap failed: it runs straight away from the hero."""
        cr = self.cr
        if cr.hp < cr.max_hp:
            return                    # it is fighting: it stays where it is
        self.update(now)
        x, y, z = cr.pos
        d = math.hypot(x - hx, z - hz)
        ux, uz = ((x - hx) / d, (z - hz) / d) if d > 0.01 else (1.0, 0.0)
        self.flee = (x + ux * FLEE_DIST, y, z + uz * FLEE_DIST)
        self.src, self.t0, self.moving = cr.pos, now, True
        self.seg += 1

    def update(self, now):
        cr = self.cr
        if cr.hp < cr.max_hp:
            return
        if self.moving:
            dx, dy, dz = (self.dest()[k] - self.src[k] for k in range(3))
            dist = math.sqrt(dx * dx + dz * dz) or 0.001
            f = min(1.0, (now - self.t0) * self.pace() / dist)
            cr.pos = (self.src[0] + dx * f, self.src[1] + dy * f, self.src[2] + dz * f)
            cr.facing = math.atan2(dx, -dz)
            if f >= 1.0:
                self.moving, self.flee = False, None
                self.src = cr.pos
                self.t1 = now + random.uniform(*PAUSE)
        elif now >= self.t1 and (len(self.path) > 1 or cr.pos != self.path[0]):
            self.i = (self.i + 1) % len(self.path)
            self.src, self.t0, self.moving = cr.pos, now, True
            self.seg += 1


ACTIVE = {}
NEXT = {}
_task = None


def sessions():
    return list(chat.ONLINE.values())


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
    return row, v[i][0], not row[28] or v[i][1] <= RARE_WEIGHT


def spawn(map_id, want=0, near=None):
    row, entry, rare = pick(map_id)
    if want:
        best = None
        for r in SPAWNS[map_id]:
            for e, wgt in variants(r):
                d = (r[3] - near[0]) ** 2 + (r[5] - near[2]) ** 2 if near else 0
                if e == want and (best is None or d < best[0]):
                    best = (d, r, e, not r[28] or wgt <= RARE_WEIGHT)
        if best:
            _, row, entry, rare = best
    w = ACTIVE[map_id] = Wild(row, entry)
    q = quality(entry)
    where = place_name(map_id, row[3], row[5])
    log(f"wild mounts: {name(entry)} on {where} ({map_id}), quality {q}{', rare' if rare else ''}, "
        f"point {row[0]} {tuple(round(x) for x in row[3:6])}")
    if rare:
        kind = "legendary" if q >= 5 else "rare"
        for s in sessions():
            chat.system(s, f"A {kind} {'pet' if entry in pets.WILD else 'mount'} has appeared in {where}: {name(entry)}!")
    return w


def forget(s, guid):
    if s.creatures.pop(guid, None) is not None:
        s.send(0x9d, struct.pack("<Q", guid))
    lt = getattr(s, "loot", None)
    if lt is not None:
        lt.forget(guid)


def remove(map_id, why):
    w = ACTIVE.pop(map_id, None)
    NEXT[map_id] = time.time() + RESPAWN
    if w is None:
        return
    w.cr.dead = True
    for s in sessions():
        forget(s, w.cr.guid)
    log(f"wild mounts: {name(w.cr.entry)} on {map_id} {why}; next one in {RESPAWN} s")


def on_captured(cr):
    """Caught: it goes away for everybody and a new one comes after RESPAWN."""
    w = ACTIVE.get(cr.map)
    if w is not None and w.cr is cr:
        remove(cr.map, "caught")


def on_escape(cr, hero):
    """A trap failed on it; hero = x, z of who used it."""
    w = ACTIVE.get(cr.map)
    if w is not None and w.cr is cr:
        w.startle(*hero, time.time())


def tick(now):
    for m in SPAWNS:
        w = ACTIVE.get(m)
        if w is None:
            if now >= NEXT.get(m, 0):
                spawn(m)
            continue
        if w.cr.dead:
            ACTIVE.pop(m, None)
            NEXT[m] = now + RESPAWN
            log(f"wild mounts: {name(w.cr.entry)} on {m} killed; next one in {RESPAWN} s")
            continue
        if now - w.born > LIFETIME and w.cr.hp >= w.cr.max_hp:
            remove(m, "went away")
            continue
        w.update(now)
        for s in sessions():
            if w.cr.guid in getattr(s, "creatures", {}) and w.sent.get(id(s)) != w.seg:
                w.sent[id(s)] = w.seg
                if w.moving:
                    s.send(MOVE, move_packet(w.cr.guid, w.dest(), w.pace()), quiet=True)


async def run():
    while True:
        try:
            await asyncio.sleep(TICK)
            tick(time.time())
        except Exception as e:  # noqa: BLE001
            log(f"wild mounts error: {e!r}")


def start(s):
    """First hero in the world: the mounts appear and start walking."""
    global _task
    if _task is None:
        if TEST_WANT:
            m = s.hero.get("map", 1)
            if m in SPAWNS:
                spawn(m, TEST_WANT, s.hero.get("pos"))
        for m in SPAWNS:
            if m not in ACTIVE:
                spawn(m)
        _task = asyncio.ensure_future(run())
