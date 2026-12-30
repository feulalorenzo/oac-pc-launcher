"""Creatures of the world, from the client's original tables (creature_spawns, creature_proto,
creature_appearance). Object type 0x40a: with 0x94 the 4.2.5 client creates a creature (libGame 0x2c1120)
and reads its data with 0x2c3afc (same format as 1.3, but 31 + 20 fields instead of 30 + 20)."""
import datetime
import math
import random
import struct

import creaturedb
import floating
import lostbosses
import questdata
import tables

CREATURE_TYPE = 0x40a
TEAM_MONSTER = 1   # +0x378: the client takes as hostile whoever has a team other than its own (hero = 0)
TEAM_FRIEND = 0    # same team as the hero: name not red, cannot be attacked
# creature_proto col 6: 1 = friendly character (NPCs, guards, trainers), 0 = monster, 2 = neutral
FRIENDLY = 1
NPC_TELEPORTER = 0x2000000
BOSS_RANK = 4
SOLO_BOSS_HP, SOLO_BOSS_DMG = 0.25, 0.15

_proto = {r[0]: r for r in tables.load("creature_proto")[1]}
_appearance = {r[0]: r for r in tables.load("creature_appearance")[1]}
_looks = {r[0]: r for r in tables.load("creaturedisplayinfo")[1]}
_spawns = [r for r in tables.load("creature_spawns")[1] if r[0] not in lostbosses.OUT] + lostbosses.rows() \
    + questdata.npc_rows()
for _r in _spawns:
    if _r[0] in floating.GROUND:
        _r[4] = floating.GROUND[_r[0]]


def fl(x):
    return struct.unpack("<I", struct.pack("<f", x))[0]


# From how far a touch on a Teleporter opens the travel map: the client compares it with field 50 (0x2d380c), and with 0
# the hero has to stand on the NPC's feet (1.3 m). Our value: about as far as the other NPCs can be talked to.
TELEPORTER_RANGE = 8.0


_boss_damage = {}


def boss_damage(level):
    """For the bosses that hit for 1 in the table (Healique, Nacher, Teresa, Syphax Zotar: a script did the rest): the
    median of the hits of the other bosses of about that level. Our estimate."""
    if level not in _boss_damage:
        near = [p for p in _proto.values() if p[3] >= BOSS_RANK and p[6] != FRIENDLY and abs(p[4] - level) <= 2]
        hits = [creaturedb.DB.get(p[0], {}).get("damage") or (int(p[14] * p[12] / 1000), int(p[15] * p[12] / 1000))
                for p in near]
        hits = sorted(h for h in hits if h[1] >= level)
        _boss_damage[level] = hits[len(hits) // 2] if hits else None
    return _boss_damage[level]


DUMMIES = {784, 1040, 1041, 1042, 1043, 1226, 2885, 2886, 2887, 3270, 4275, 5030}   # "Dummy", "Training Dummy"
QUEST_DUMMIES = {1042, 5030}          # a quest wants them down: never more life than in the table


class Creature:
    def __init__(self, row, legend=False):
        self.id = row[0]
        # creature_spawns col 35: legendary version of the monster (dungeon in Legend mode, dungeon.py)
        self.base_entry = row[1]
        self.has_legend = bool(len(row) > 35 and row[35])
        self.legend = bool(legend and self.has_legend)
        self.entry = row[35] if self.legend else row[1]
        self.map = row[2]
        # col 34: spawn id of the leader of its pack (the leader may have its own); 0 = alone. combat.pack_mates
        self.group = row[34] if len(row) > 34 and row[34] else self.id
        self.pos = (row[3], row[4], row[5])
        self.home = self.pos           # spawn point: it goes back there when it stops chasing
        self.facing = self.home_facing = row[6]
        p = _proto.get(self.entry)
        self.level = p[4] if p else 1
        self.max_hp = (p[7] + p[8]) // 2 if p and p[8] else 50
        self.hp = self.max_hp
        self.attack_ms = p[12] if p and p[12] else 2000   # col 12: time between two attacks
        self.dmg = (p[14], p[15]) if p and p[15] else (2, 4)   # col 14/15: min/max damage
        # the oac-global database gives the damage of a hit for each monster (about col 14/15 x the
        # attack time in s: the table holds damage per second); without it, the same rule
        _db = creaturedb.DB.get(self.entry)
        if _db and _db["damage"]:
            self.dmg = _db["damage"]
        elif p and p[15]:
            k = self.attack_ms / 1000
            self.dmg = (max(1, int(p[14] * k)), max(1, int(p[15] * k)))
        # col 51: kind of monster (0 fighter, 1 caster, 2 agile: thieves, assassins, archers),
        # used by combat.py for its abilities (the client has no list of monster abilities)
        self.mob_class = p[51] if p else 0
        # col 3: rank (2 elite, 4 boss, 5 world boss). The client's bosses are meant for a
        # group: for solo play their life and damage are reduced (SOLO_BOSS_HP / SOLO_BOSS_DMG)
        self.rank = p[3] if p else 0
        if self.rank >= BOSS_RANK and self.dmg[1] < self.level and p[6] != FRIENDLY:
            self.dmg = boss_damage(self.level) or self.dmg
        if self.rank >= BOSS_RANK:
            self.max_hp = max(1, int(self.max_hp * SOLO_BOSS_HP))
            self.dmg = (max(1, int(self.dmg[0] * SOLO_BOSS_DMG)), max(1, int(self.dmg[1] * SOLO_BOSS_DMG)))
            self.hp = self.max_hp
        self.foe, self.tapped = None, None      # the Combat of the hero it is after; of the last one that hit it
        self.temp = False          # helper summoned by a boss (bosses.py): does not respawn
        self.dead = False
        self.friendly = bool(p and p[6] == FRIENDLY)
        self.aggressive = bool(p and p[6] == 0)   # monsters attack on their own, neutral ones (2) do not
        # training dummies: they never fight, move or chase (combat.provoke), whatever their row says
        self.dummy = self.entry in DUMMIES
        self.full_hp, self.rest = self.max_hp, None        # life of the table; timer that fills it again
        if self.dummy:
            self.aggressive = False
        self.returning = False                    # it is going back home: it does not engage again
        self.team = TEAM_FRIEND if self.friendly else TEAM_MONSTER
        # creature_proto col 11: NPC flags (+0x6fc), read by the client on tap (0x14008a410):
        # 1 = dialog (C->S 0x60c; with a quest available, a quest/dialog choice first),
        # 4 = merchant, 0x2000000 = Teleporter (teleport map, see teleport.py)
        self.npc_flags = p[11] if p and self.friendly else 0
        if self.npc_flags & NPC_TELEPORTER:
            # The client opens the travel map with every destination by itself (0x2d3a0c); with the dialog bit it asks
            # for the NPC's menu first, left over from before the map, which leaves only the next stop on it (0x47733c)
            self.npc_flags &= ~1
        self.menu = p[56] if p and isinstance(p[56], int) else 0   # col 56: dialog text (String_Menu)
        self.quest_status = 0     # icon over the head (SMSG_QUEST_STATUS)
        a = _appearance.get(self.entry)
        self.name_id = a[1] if a else 0
        self.subtitle_id = a[2] if a else 0     # e.g. "Warrior Trainer"
        # display id (creaturedisplayinfo): column 5 of creature_appearance. Column 6
        # often holds generic models (8, 355, 364) that cannot be seen for many NPCs: only as a fallback
        self.display = (a[5] or a[6]) if a else 0

    @property
    def guid(self):
        return (CREATURE_TYPE << 32) | self.id

    @property
    def size(self):
        """How big the client draws it: at creation it takes creaturedisplayinfo col 3 (%), whatever the field says."""
        r = _looks.get(self.display)
        return r[3] / 100 if r and r[3] > 0 else 1.0

    def data(self):
        """Data after the object id in packet 0x94 (libGame 0x2c3afc)."""
        f = [0] * 0x34
        f[0] = CREATURE_TYPE
        f[1] = self.entry
        f[3] = self.level
        f[6] = self.display      # look: with 0 the model is not created
        f[7], f[8] = self.hp, self.max_hp
        f[19] = fl(3.0)
        f[21] = fl(3.0)
        if self.npc_flags & NPC_TELEPORTER:
            f[50] = fl(TELEPORTER_RANGE)
        f[51] = fl(self.size)    # model size (1.3: field 50), also in the aura packets
        x, y, z = self.pos
        o = self.facing
        d = struct.pack("<IQ6fI", self.map, 0, x, y, z, math.sin(o), 0.0, -math.cos(o), 0)  # 0x2c6cb0
        d += struct.pack("<31I", *f[1:32])
        d += bytes([0, 0, 0]) + struct.pack("<II", self.team, 0)     # u8, u8, u8, u32 team, entries
        d += struct.pack("<20I", *f[32:0x34])                # fields 0x20..0x33
        d += struct.pack("<II", self.name_id, self.subtitle_id)   # name and subtitle (text ids)
        d += struct.pack("<I4f", self.entry, x, y, z, o)    # creature id, starting position (+0x6b8)
        d += struct.pack("<I6f", self.team, x, y, z, x, y, z)   # team, current position and destination
        d += struct.pack("<III", 0, 0, self.npc_flags)      # (+0x70c), look variant, NPC flags (+0x658)
        # u8 (+0x704), u8 (+0x710), u32 (+0x6c4), u8, u8 (+0x705: with 0 it stays invisible in 1.3)
        d += struct.pack("<BBIBB", 0, 0, 0, 0, 1)
        return d


_live = {}   # (spawn id, legend, run of the dungeon: instances.py) -> Creature: the state (life, death) is kept between one search and the next
SKIP_SPAWNS = set()   # spawns handled by other modules (wildmounts.py)
AWAY = set()          # creatures that are not at their place now (chase.py)
EXTRA = []            # functions map -> extra creatures (they move: the current position is used)


def _of(r, leg, place):
    run = getattr(place, "run", 0)
    c = _live.get((r[0], leg, run))
    if c is None:
        c = _live[(r[0], leg, run)] = Creature(r, leg)
        if run:
            c.map = place
    return c


def get(spawn_id, legend=False, place=0):
    """The creature of a spawn, made if nobody has met it yet. place: the map of who asks (its run of the dungeon)."""
    r = next((r for r in _spawns if r[0] == spawn_id), None)
    if r is None:
        return None
    return _of(r, bool(legend and r[35]), place)


MAP_INFO = {r[0]: r for r in tables.load("map_info")[1]}
OPEN_WORLD, RARE, DAY = 1, 1, 86400        # map_info col 2; creature_proto col 3


def respawn_s(cr, usual):
    """Seconds before a dead creature comes back: the time of the game's table (creature_proto col 19/20, from-to) for
    the rare monsters and the bosses of the open world, `usual` (ours, shorter than the table's 3 minutes) for the
    others. A day at most: some rows say weeks."""
    if MAP_INFO.get(int(cr.map), (0, 0, 0))[2] != OPEN_WORLD or not (cr.rank == RARE or cr.rank >= BOSS_RANK):
        return usual
    p = _proto.get(lostbosses.WORLD_BOSSES.get(cr.entry, cr.entry))
    lo, hi = sorted(min(int(v), DAY) for v in p[19:21]) if p else (0, 0)
    return random.uniform(max(lo, usual), hi) if hi > 180 else usual


def hostile(entry):
    p = _proto.get(entry)
    return bool(p and p[6] != FRIENDLY)


def spawns(map_id):
    return [r for r in _spawns if r[2] == map_id]


# Monsters of a festival, that the tables put in the world all year: creature -> its days (month, day from, month, day to).
# The Rock Goblins (level 25, also by the first village) are only for "A Bridge to Love III", of the Chinese Valentine's
# Day: the seventh day of the seventh moon, in August. The days are our estimate.
FESTIVAL_MONSTERS = {4976: ((8, 1), (8, 31))}


def in_season(entry, today=None):
    if entry not in FESTIVAL_MONSTERS:
        return True
    d = today or datetime.date.today()
    first, last = FESTIVAL_MONSTERS[entry]
    return first <= (d.month, d.day) <= last


def creatures_near(map_id, pos, radius, legend=False):
    x0, _, z0 = pos
    r2 = radius * radius
    out = []
    for r in _spawns:
        if r[2] == map_id and (r[3] - x0) ** 2 + (r[5] - z0) ** 2 <= r2 and r[0] not in SKIP_SPAWNS \
                and in_season(r[1]):
            leg = bool(legend and r[35])
            c = _of(r, leg, map_id)
            if not c.dead and not lostbosses.waiting(r[0], leg, map_id) and c not in AWAY:
                out.append(c)
    out += [c for c in AWAY if c.map == map_id and c.legend == bool(legend and c.has_legend) and not c.dead
            and (c.pos[0] - x0) ** 2 + (c.pos[2] - z0) ** 2 <= r2]        # where they are now, not their place
    for fn in EXTRA:
        out += [c for c in fn(map_id) if (c.pos[0] - x0) ** 2 + (c.pos[2] - z0) ** 2 <= r2]
    return out
