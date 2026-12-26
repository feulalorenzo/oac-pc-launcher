"""Crafting (professions: Garment, Leather, Foundry), ported from the 1.3 server.

In the game:
  - Profession: "Handbook: Primary Garment" (and Leather, Foundry; sold by merchants, a "Learn" item):
    teaches the profession (skillset 24 tailor, 25 leatherworker, 23 smith; ranks Primary ->
    Intermediate -> Advanced -> Professional -> Master, each needs the one before, items col 19)
    and the first recipe. The other recipes: "Handbook: <item>" (col 19 = the profession).
  - Spells window: once a profession is known a 5th icon appears on the right (the spool for
    Garment) with its recipes, "You need" with the materials and the Produce button.

spell_creation.tbl (id = the recipe's spell, spell_new col 16 = cast time):
  col 1..22   11 pairs (material, count)
  col 23..25  item made, count, chance in 10000 (+ col 26..34: other products)
  col 41      profession (1 tailor, 2 leatherworker, 3 smith), col 42 points x10, col 43 handbook

Packets (4.2.5): Produce sends the recipe as a cast (C->S 0x247); S->C 0x24a cast bar, 0x24b done,
0x24d cancelled (castfx.py).
"""
import asyncio
import random
import struct

import castfx
import characters
import items
import racial
import tables
from common import log

SPELLS = {r[0]: r for r in tables.load("spell_new")[1]}
RECIPES = {}
CREATION = {}
for _r in tables.load("spell_creation")[1]:
    CREATION[_r[0]] = _r
    reag = [(_r[i], _r[i + 1]) for i in range(1, 23, 2) if _r[i] and _r[i + 1]]
    prod = [(_r[i], _r[i + 1], _r[i + 2]) for i in range(23, 35, 3) if _r[i] in items.ITEMS]
    if prod:
        RECIPES[_r[0]] = (reag, prod)

SKILLSETS = (23, 24, 25)                     # smith, tailor, leatherworker
TIERS = {1: [1392, 1420, 1452, 1453, 1454],   # tailor (Garment)
         2: [1393, 1448, 1449, 1450, 1451],   # leatherworker (Leather)
         3: [1394, 1429, 1455, 1456, 1457]}   # smith (Foundry)
PROF_OF = {sp: p for p, lst in TIERS.items() for sp in lst}
# hero fields read by the profession page ("Rank: <rank> / <points>", found with OAC_TEST_FIELDS and
# OAC_TEST_FIELDS_MUL=10;
# 1.3: 63/64): the client shows one profession page (the first one known)
F_RANK = 68     # 0 Primary, 1 Intermediate, 2 Advanced, 3 Professional, 4 Master
F_POINTS = 76   # points x10 (the client divides by 10)


def profession(known):
    """(profession, rank) of the page shown, or (None, 0)."""
    for sp in known:
        if sp in PROF_OF:
            p = PROF_OF[sp]
            return p, max(i for i, x in enumerate(TIERS[p]) if x in known)
    return None, 0


def fields(c):
    p, rank = profession(c.get("learned", []))
    if p is None:
        return {}
    return {F_POINTS: c.get("craft_points", {}).get(str(p), 0), F_RANK: rank}


MOST = 6000     # 600 points (wiki, "Tailoring": "max craft (600/600)")


def most_points(c, prof):
    return MOST


def bag_count(c, entry):
    return sum(it.get("count", 1) for it in items.bag(c) if it["entry"] == entry and items.in_bag(c, it["slot"]))


def take_count(s, entry, n):
    for it in list(items.bag(s.hero)):
        if n <= 0:
            break
        if it["entry"] == entry and items.in_bag(s.hero, it["slot"]):
            k = min(n, it.get("count", 1))
            items.take(s, it, k)
            n -= k


class Crafting:
    def __init__(self, s):
        self.s = s
        self.task = None
        self.spell = None
        self.pos = None

    def target(self):
        return struct.pack("<IQ3f", 0, self.s.hero_guid, *self.s.hero.get("pos", [0, 0, 0]))

    def on_cast(self, spell):
        """True if the spell is a recipe (handled here)."""
        if spell not in RECIPES:
            return False
        c = self.s.hero
        name = SPELLS[spell][3]
        if spell not in c.get("learned", []):
            log(f"GS craft {name}: recipe not known")
            return True
        if self.task and not self.task.done():
            return True
        reag, _ = RECIPES[spell]
        missing = [(e, n) for e, n in reag if bag_count(c, e) < n]
        if missing:
            log(f"GS craft {name}: missing " + ", ".join(f"{items.name(e)} x{n}" for e, n in missing))
            self.fail(spell)
            return True
        ms = int((SPELLS[spell][16] or 1000) * racial.time(c, racial.CRAFTS))
        castfx.start(self.s, self.s.hero_guid, spell, ms, self.target())
        x, _, z = c.get("pos", [0, 0, 0])
        self.pos, self.spell = (x, z), spell
        self.task = asyncio.ensure_future(self.finish(spell, ms / 1000))
        log(f"GS craft {name}: {ms / 1000:.0f} s")
        return True

    def fail(self, spell):
        castfx.stop(self.s, self.s.hero_guid, spell)

    async def finish(self, spell, secs):
        try:
            await asyncio.sleep(secs)
        except asyncio.CancelledError:
            return
        c = self.s.hero
        reag, prod = RECIPES[spell]
        if any(bag_count(c, e) < n for e, n in reag):
            self.fail(spell)
            return
        for e, n in reag:
            take_count(self.s, e, n)
        castfx.go(self.s, self.s.hero_guid, spell, self.target())
        made = []
        for e, n, chance in prod:
            if random.randint(1, 10000) <= (chance or 10000):
                if items.give(self.s, e, n or 1):
                    made.append(f"{items.name(e)} x{n or 1}")
                else:
                    log("GS craft: the bag is full")
        log(f"GS craft {SPELLS[spell][3]}: made " + (", ".join(made) or "nothing"))
        self.gain(spell)

    def gain(self, spell):
        """Profession points: spell_creation col 42 (tenths)."""
        row = CREATION[spell]
        prof, pts = row[41], row[42]
        if not prof or not pts:
            return
        c = self.s.hero
        cp = c.setdefault("craft_points", {})
        cp[str(prof)] = cp.get(str(prof), 0) + pts
        characters.update(c["id"], craft_points=cp)
        log(f"GS profession {prof}: {cp[str(prof)] / 10:.1f} points")
        import combat
        f = fields(c)
        if f:
            self.s.send(0x9e, combat.value_update(self.s.hero_guid, f))

    def interrupt(self, why):
        if self.task and not self.task.done():
            self.task.cancel()
            self.fail(self.spell)
            log(f"GS craft interrupted ({why})")

    def on_move(self):
        if self.task and not self.task.done() and self.pos:
            x, _, z = self.s.hero.get("pos", [0, 0, 0])
            if (x - self.pos[0]) ** 2 + (z - self.pos[1]) ** 2 > 1.0:
                self.interrupt("the hero moved")


def of(s):
    if getattr(s, "crafting", None) is None:
        s.crafting = Crafting(s)
    return s.crafting
