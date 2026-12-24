"""Crafting (professions: Garment, Leather, Foundry).

How it works in the game:
  - Profession: "Handbook: Primary Garment" (and Leather, Foundry; sold by merchants, items col 58 =
    "Learn ..."): teaches the profession's ability (skillset 24 tailor, 25 tanner, 23 smith; ranks
    Primary -> Intermediate -> Advanced -> Professional -> Master, each needs the previous one,
    items col 19) and the first recipe. The other recipes: "Handbook: <item>" (col 19 = profession).
  - Spells window, tab of the profession: list of the recipes, "You need" with the materials (the
    client counts them by itself), Produce button.

spell_creation.tbl (id = ability of the recipe, spell_new col 16 = cast time):
  col 1..22   11 pairs (material, quantity)
  col 23..25  item produced, quantity, chance out of 10000 (+ col 26..34: other products)
  col 41      profession (1 tailor, 2 tanner, 3 smith), col 42 ?, col 43 handbook that teaches it

Packets:
  C->S 0x243 u32 recipe, u64 0         Produce: the client opens the "Producing..." bar by itself
  S->C 0x246 SPELL_START               moves the bar forward for the cast time
  S->C 0x247 SPELL_GO                  end: the bar closes
  S->C 0x24d CAST_FAILED               cancelled (X of the bar -> C->S 0x244, or the hero moves)
"""
import asyncio
import random
import struct

import loot
import tables
from common import log

SPELLS = {r[0]: r for r in tables.load("spell_new")[1]}
RECIPES = {}
CREATION = {}
for _r in tables.load("spell_creation")[1]:
    CREATION[_r[0]] = _r
    reag = [(_r[i], _r[i + 1]) for i in range(1, 23, 2) if _r[i] and _r[i + 1]]
    prod = [(_r[i], _r[i + 1], _r[i + 2]) for i in range(23, 35, 3) if _r[i] in loot.ITEMS]
    if prod:
        RECIPES[_r[0]] = (reag, prod)


# ranks of the professions (abilities taught by the handbooks), in the order Primary..Master
TIERS = {1: [1392, 1420, 1452, 1453, 1454],   # tailor (Garment)
         2: [1393, 1448, 1449, 1450, 1451],   # tanner (Leather)
         3: [1394, 1429, 1455, 1456, 1457]}   # smith (Foundry)
PROF_OF = {sp: p for p, l in TIERS.items() for sp in l}
# hero fields read by the profession's tab ("Rank: <rank> / <points>"): the client shows
# only one tab (the first profession known)
F_POINTS = 63   # points x10 (the client divides by 10)
F_RANK = 64     # 0 Primary, 1 Intermediate, 2 Advanced, 3 Professional, 4 Master


def profession(known):
    """(profession, rank) of the profession shown, or (None, 0)."""
    for sp in known:
        if sp in PROF_OF:
            p = PROF_OF[sp]
            return p, max(i for i, x in enumerate(TIERS[p]) if x in known)
    return None, 0


def fields(c, known):
    p, rank = profession(known)
    if p is None:
        return {}
    return {F_POINTS: c.get("craft_points", {}).get(str(p), 0), F_RANK: rank}


class Crafting:
    def __init__(self, s):
        self.s = s
        self.task = None
        self.spell = None
        self.pos = None

    def bag_count(self, entry):
        c = self.s.hero
        return sum(it["count"] for it in c.get("bag", [])
                   if it["entry"] == entry and it["slot"] in loot.bag_range(c))

    def on_cast(self, spell):
        """True if the ability is a recipe (handled here)."""
        if spell not in RECIPES:
            return False
        name = SPELLS[spell][3]
        if spell not in self.s.known_spells():
            log(f"crafting {name}: recipe not known")
            return True
        if self.task and not self.task.done():
            return True
        reag, prod = RECIPES[spell]
        missing = [(e, n) for e, n in reag if self.bag_count(e) < n]
        if missing:
            log(f"crafting {name}: missing " + ", ".join(f"{loot.name(e)} x{n}" for e, n in missing))
            self.fail(spell)
            return True
        ms = SPELLS[spell][16] or 1000
        self.s.send(0x246, struct.pack("<QIII", self.s.hero_guid, spell, ms, 0) + self.target())
        x, _, z = self.s.hero.get("pos", [0, 0, 0])
        self.pos, self.spell = (x, z), spell
        self.task = asyncio.ensure_future(self.finish(spell, ms / 1000))
        log(f"crafting {name}: {ms / 1000:.0f} s")
        return True

    def target(self):
        return struct.pack("<IQfff", 0, self.s.hero_guid, *self.s.hero.get("pos", [0, 0, 0]))

    def fail(self, spell):
        self.s.send(0x24d, struct.pack("<QII", self.s.hero_guid, spell, 0))

    async def finish(self, spell, secs):
        try:
            await asyncio.sleep(secs)
        except asyncio.CancelledError:
            return
        reag, prod = RECIPES[spell]
        if any(self.bag_count(e) < n for e, n in reag):
            self.fail(spell)
            return
        for e, n in reag:
            self.s.take_item(e, n)
        self.s.send(0x247, struct.pack("<QIIf", self.s.hero_guid, spell, 0, 0.0) + self.target() + bytes(1))
        made = []
        for e, n, chance in prod:
            if random.randint(1, 10000) <= (chance or 10000):
                if self.s.give_item(e, n or 1):
                    made.append(f"{loot.name(e)} x{n or 1}")
                else:
                    log("crafting: bag full")
        log(f"crafting {SPELLS[spell][3]}: produced " + (", ".join(made) or "nothing"))
        self.gain(spell)
        self.s.save()

    def gain(self, spell):
        """Points of the profession: spell_creation col 42 (in tenths; 10..16 depending on the recipe)."""
        row = CREATION[spell]
        prof, pts = row[41], row[42]
        if not prof or not pts:
            return
        cp = self.s.hero.setdefault("craft_points", {})
        cp[str(prof)] = cp.get(str(prof), 0) + pts
        log(f"profession points {prof}: {cp[str(prof)] / 10:.1f}")
        self.send_fields()

    def send_fields(self):
        import combat
        f = fields(self.s.hero, self.s.known_spells())
        if f:
            self.s.send(0x10e, combat.value_update(self.s.hero_guid, f))

    def interrupt(self, why):
        if self.task and not self.task.done():
            self.task.cancel()
            self.fail(self.spell)
            log(f"crafting interrupted ({why})")

    def on_move(self):
        if self.task and not self.task.done() and self.pos:
            x, _, z = self.s.hero.get("pos", [0, 0, 0])
            if (x - self.pos[0]) ** 2 + (z - self.pos[1]) ** 2 > 1.0:
                self.interrupt("the hero moved")
