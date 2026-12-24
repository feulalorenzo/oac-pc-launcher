"""Creatures of the world, from the client's original tables (creature_spawns, creature_proto,
creature_appearance). Object type 0x40a: the client creates a creature (0x140071cb0) and reads its data
with 0x140074580."""
import math
import struct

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
_spawns = tables.load("creature_spawns")[1]


def fl(x):
    return struct.unpack("<I", struct.pack("<f", x))[0]


class Creature:
    def __init__(self, row, legend=False):
        self.id = row[0]
        # creature_spawns col 35: legendary version of the monster (dungeon in Legend mode, dungeon.py)
        self.base_entry = row[1]
        self.legend = bool(legend and len(row) > 35 and row[35])
        self.entry = row[35] if self.legend else row[1]
        self.map = row[2]
        self.pos = (row[3], row[4], row[5])
        self.home = self.pos           # spawn point: it goes back there when it stops chasing
        self.facing = row[6]
        p = _proto.get(self.entry)
        self.level = p[4] if p else 1
        self.max_hp = (p[7] + p[8]) // 2 if p and p[8] else 50
        self.hp = self.max_hp
        self.scale = p[10] if p and p[10] > 0 else 1.0   # creature_proto col 10
        self.attack_ms = p[12] if p and p[12] else 2000   # col 12: time between two attacks
        self.dmg = (p[14], p[15]) if p and p[15] else (2, 4)   # col 14/15: min/max damage
        # col 51: kind of monster (0 fighter, 1 caster, 2 agile: thieves, assassins, archers),
        # used by combat.py for its abilities (the client has no list of monster abilities)
        self.mob_class = p[51] if p else 0
        # col 3: rank (2 elite, 4 boss, 5 world boss). The client's bosses are meant for a
        # group: for solo play their life and damage are reduced (SOLO_BOSS_HP / SOLO_BOSS_DMG)
        self.rank = p[3] if p else 0
        if self.rank >= BOSS_RANK:
            self.max_hp = max(1, int(self.max_hp * SOLO_BOSS_HP))
            self.dmg = (max(1, int(self.dmg[0] * SOLO_BOSS_DMG)), max(1, int(self.dmg[1] * SOLO_BOSS_DMG)))
            self.hp = self.max_hp
        self.temp = False          # helper summoned by a boss (bosses.py): does not respawn
        self.dead = False
        self.friendly = bool(p and p[6] == FRIENDLY)
        self.aggressive = bool(p and p[6] == 0)   # monsters attack on their own, neutral ones (2) do not
        self.returning = False                    # it is going back home: it does not engage again
        self.team = TEAM_FRIEND if self.friendly else TEAM_MONSTER
        # creature_proto col 11: NPC flags (+0x6fc), read by the client on the click (0x14008a410):
        # 1 = dialog (C->S 0x60c; with a quest available, a quest/dialog choice first),
        # 4 = merchant, 0x2000000 = Teleporter (teleport map, see teleport.py)
        self.npc_flags = p[11] if p and self.friendly else 0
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

    def data(self):
        """Data after the object id in packet 0x102."""
        f = [0] * 0x33
        f[0] = CREATURE_TYPE
        f[1] = self.entry
        f[3] = self.level
        f[6] = self.display      # look (0x140072e30): with 0 the model is never created
        f[7], f[8] = self.hp, self.max_hp
        f[19] = fl(3.0)
        f[21] = fl(3.0)
        f[50] = fl(self.scale)   # model scale (0x1400712e0): with 0 the creature is invisible
        x, y, z = self.pos
        o = self.facing
        d = struct.pack("<IQ6fI", self.map, 0, x, y, z, math.sin(o), 0.0, -math.cos(o), 0)  # 0x140096f20
        d += struct.pack("<30I", *f[1:31])
        d += bytes([0, 0, 0]) + struct.pack("<II", self.team, 0)     # u8 (!=0 = remove), u8, u8, u32, number of entries
        d += struct.pack("<20I", *f[31:0x33])                # fields 0x1f..0x32
        d += struct.pack("<II", self.name_id, self.subtitle_id)   # name and subtitle (text ids)
        d += struct.pack("<I4f", self.entry, x, y, z, o)    # creature id, starting position (+0xa90)
        # u32, then current position and destination of the movement (0x140093c90): with zeros the client
        # moves the creature to the origin of the map
        d += struct.pack("<I6f", self.team, x, y, z, x, y, z)
        d += struct.pack("<III", 0, 0, self.npc_flags)      # ?, look variant, flags (+0x6fc)
        # u8 (+0xae4), u8 (+0xb50), u32 (+0xa9c), u8, u8 (+0xae5): with +0xae5 = 0 the client
        # never brings the creature on stage (0x14009ec70), so it stays invisible
        d += struct.pack("<BBIBB", 0, 0, 0, 0, 1)
        return d


_live = {}   # spawn id -> Creature: the state (life, death) is kept between one search and the next
SKIP_SPAWNS = set()   # spawns handled by other modules (wildmounts.py)
EXTRA = []            # functions map -> extra creatures (they move: the current position is used)


def creature(spawn_id):
    return _live.get((spawn_id, False))


def creatures_near(map_id, pos, radius, legend=False):
    x0, _, z0 = pos
    r2 = radius * radius
    out = []
    for r in _spawns:
        if r[2] == map_id and (r[3] - x0) ** 2 + (r[5] - z0) ** 2 <= r2 and r[0] not in SKIP_SPAWNS:
            leg = bool(legend and r[35])
            c = _live.get((r[0], leg))
            if c is None:
                c = _live[(r[0], leg)] = Creature(r, leg)
            if not c.dead:
                out.append(c)
    for fn in EXTRA:
        out += [c for c in fn(map_id) if (c.pos[0] - x0) ** 2 + (c.pos[2] - z0) ** 2 <= r2]
    return out
