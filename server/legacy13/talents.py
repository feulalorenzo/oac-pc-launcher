"""Talent tree (Spells window -> Talents of the client).

Tables: character_class (class -> 3 sets of abilities: the first two are the two trees, e.g. warrior
114 Battle and 115 Guardian), spell_talent (id, tier 1..8, column 1..3, set, points required
in the tree, talent required, ?, ?, maximum ranks, then 5 x (ability of the rank, 4 u32), icon,
text, ...).

Packets (worked out from OrderAndChaos.exe):
  hero field 59               talent points to spend ("Usable points", 0x1402bd860)
  SMSG_SPELL_INIT 0x242       after the known abilities (0x1401160e0): 3 x (u32 set, u32 points
                              spent in that tree), u32 n, n x (u32 talent, u32 rank)
  C->S 0x2c0                  u32 talent, u32 ranks to add (0x140115770)
  S->C 0x2c1                  u32 talent, u32 rank, u32 points added (added to the points spent
                              in the tree; 0 = no change) (0x140118320)
  C->S 0x2c4                  (empty) resets the talents (0x140115920)
  S->C 0x2c5                  u64, then the talent block as in 0x242 (0x140118630)
  S->C 0x297 / 0x298          u32 ability: added to / removed from the known abilities (0x140118070)
  S->C 0x241                  u32 button (0..5), u32 ability, u8 0, u16 0: ability on a button
                              of the bar (0x140118110)
The first point comes at level 5, then one per level (tier n: 5 x (n-1) points in the tree).
"""
import struct

import spells
import tables

FIELD_POINTS = 59
FIRST_LEVEL = 5

CLASS_TREES = {r[0]: (r[3], r[4], r[5]) for r in tables.load("character_class")[1]}


class Talent:
    def __init__(self, r):
        self.id, self.tier, self.column, self.tree = r[0], r[1], r[2], r[3]
        self.need_points, self.parent, self.max_rank = r[4], r[5], r[8]
        self.spells = [r[9 + 5 * i] for i in range(5) if r[9 + 5 * i]][:self.max_rank]


TALENTS = {r[0]: Talent(r) for r in tables.load("spell_talent")[1]}


def total_points(level):
    return max(0, level - FIRST_LEVEL + 1)


def free_points(c):
    """Points that hero c (the character's dictionary) can spend."""
    return max(0, total_points(c.get("level", 1)) - sum(c.get("talents", {}).values()))


def spells_of(c):
    return [TALENTS[int(t)].spells[r - 1] for t, r in c.get("talents", {}).items() if r > 0]


class Talents:
    def __init__(self, s, log):
        self.s, self.log = s, log

    @property
    def hero(self):
        return self.s.hero

    def ranks(self):
        return self.hero.setdefault("talents", {})      # "talent id" -> rank

    def trees(self):
        return CLASS_TREES.get(self.hero.get("kind", 1), (0, 0, 0))

    def spent(self, tree=None):
        return sum(r for t, r in self.ranks().items()
                   if tree is None or TALENTS[int(t)].tree == tree)

    def free(self):
        return free_points(self.hero)

    def spells(self):
        """Abilities given by the talents (the current rank of each)."""
        return spells_of(self.hero)

    def block(self):
        """Talent block of SMSG_SPELL_INIT / 0x2c5."""
        d = b"".join(struct.pack("<II", t, self.spent(t) if t else 0) for t in self.trees())
        rk = [(int(t), r) for t, r in self.ranks().items() if r > 0]
        return d + struct.pack("<I", len(rk)) + b"".join(struct.pack("<II", t, r) for t, r in rk)

    def why_not(self, tal):
        if tal is None or tal.tree not in self.trees()[:2]:
            return "talent not of the class"
        rank = self.ranks().get(str(tal.id), 0)
        if rank >= tal.max_rank:
            return "maximum rank"
        if self.free() <= 0:
            return "no points"
        if self.spent(tal.tree) < tal.need_points:
            return f"needs {tal.need_points} points in the tree"
        if tal.parent and self.ranks().get(str(tal.parent), 0) <= 0:
            return f"needs talent {tal.parent} first"
        return None

    def send_points(self):
        from combat import value_update
        self.s.send(0x10e, value_update(self.s.hero_guid, {FIELD_POINTS: self.free()}))

    def on_learn(self, tid, count=1):
        tal = TALENTS.get(tid)
        start = rank = self.ranks().get(str(tid), 0)
        for _ in range(count):
            err = self.why_not(tal)
            if err:
                self.log(f"talent {tid}: rank {rank + 1} not learnt ({err})")
                break
            rank += 1
            self.ranks()[str(tid)] = rank
        if rank == start:
            self.s.send(0x2c1, struct.pack("<III", tid, rank, 0))
            return
        old = tal.spells[start - 1] if start else None
        new = tal.spells[rank - 1]
        if old and old != new:
            self.s.send(0x298, struct.pack("<I", old))
        self.s.send(0x297, struct.pack("<I", new))
        # the third u32 is the points added: the client adds them to those spent in the tree (unlocks the tiers)
        self.s.send(0x2c1, struct.pack("<III", tid, rank, rank - start))
        self.send_points()
        self.log(f"talent {tid} rank {rank}: {spells.name(new)} ({self.free()} points left)")
        if not spells.passive(new):
            self.s.place_spell(new, old)

    def on_reset(self):
        keep = set(self.s.starter_spells())     # e.g. Lacerate I: a talent but also a starting ability
        for sp in self.spells():
            if sp in keep:
                continue
            self.s.send(0x298, struct.pack("<I", sp))
            self.s.unplace_spell(sp)
        self.ranks().clear()
        self.s.send(0x2c5, struct.pack("<Q", 0) + self.block())
        self.send_points()
        self.log("talents reset")
