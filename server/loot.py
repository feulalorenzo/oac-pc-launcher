"""Loot of killed creatures and money (4.2.5 client). Same rules as the 1.3 server (legacy13/loot.py).

Packets (libGame 4.2.5; 1.3 numbers in brackets):
  S->C 0x305 LOOT_STATE     u64 corpse, u8 1 = has loot: the corpse sparkles (0x55ebe4 -> 0x2fe2bc) (0x305)
  C->S 0x30d LOOT           u64 corpse: tap on a sparkling corpse (0x300)
  S->C 0x304 LOOT_RESPONSE  u64 corpse, u32 money, u8 n, n x (u64 item id, item data, u32 position)
                            (0x558680: same layout as 1.3 0x301, item data as in items.data)
  C->S 0x301 LOOT_ITEM      u64 corpse, u32 position (0xffffffff = money / take all) (0x303)
  S->C 0x30b LOOT_REMOVED   u64 corpse, u32 position (0x558cc4 -> loot window 0x42874c) (0x304)
"""
import os
import random
import struct

import combat
import creaturedb
import items
import pets
import tables
from common import log

ALL = 0xffffffff
MONEY = 59           # hero field with the copper (top bar of the menu: verified in game)
CORPSE_LOOT_S = 60  # a corpse with loot stays this long

ITEMS = items.ITEMS
_names = items.NAMES
POTIONS = [(1, 1168), (3, 3711)]                 # (min level, entry): healing potions
MATERIALS = [r[0] for r in ITEMS.values() if r[1] == 6 and r[9] > 0 and items.has_icon(r[0])]
# level of a crafting material = lowest required level of what it makes (spell_creation col 1..22
# materials, col 23 product)
MAT_LEVEL = {}
for _c in tables.load("spell_creation")[1]:
    _p = ITEMS.get(_c[23])
    if _p is None:
        continue
    for _i in range(1, 23, 2):
        if _c[_i] in ITEMS and _c[_i + 1] and ITEMS[_c[_i]][1] == 6 and items.has_icon(_c[_i]):
            MAT_LEVEL[_c[_i]] = min(MAT_LEVEL.get(_c[_i], 999), _p[16])
RARE_PRICE = 1000
EQUIP = [r for r in ITEMS.values() if r[1] in (2, 4) and r[9] > 0 and 1 <= r[5] <= 3
         and "test" not in _names.get(r[3], "test").lower() and items.has_icon(r[0])]


def material_for(level):
    lv = max(level, 8)
    pool = [m for m, ml in MAT_LEVEL.items() if lv - 12 <= ml <= lv + 2]
    common = [m for m in pool if ITEMS[m][9] < RARE_PRICE]
    rare = [m for m in pool if ITEMS[m][9] >= RARE_PRICE]
    if rare and random.random() < 0.08:
        return random.choice(rare)
    return random.choice(common or pool or MATERIALS)


def equip_level(r):
    return max(r[15], r[16])


# What each monster leaves: creaturedb.py (oac-global.com database). It lists the items but not their
# chances: ours go by quality.
DB = creaturedb.DB
# chance of each listed item by quality (items col 5: 0 poor, 1 common, 2 good, 3 rare, 4 epic, 5+)
QUALITY_CHANCE = {0: 0.12, 1: 0.08, 2: 0.03, 3: 0.01, 4: 0.003}
VANITY_CHANCE = 0.002          # costume pieces (no level, class 4) every monster of an area lists
MAX_DROPS = 3


def db_roll(d, level):
    money = random.randint(*d["coins"]) if d["coins"] else 0
    out = []
    for e in d["drops"]:
        r = ITEMS.get(e)
        if r is None or e in pets.PET_ITEMS:       # pets: much rarer, pets.drop
            continue
        if r[1] == 4 and r[16] == 0 and r[15] == 0:
            ch = VANITY_CHANCE
        else:
            ch = QUALITY_CHANCE.get(r[5], 0.001)
        if random.random() < ch:
            out.append((e, 1))
    random.shuffle(out)
    out = out[:MAX_DROPS]
    if random.random() < 0.25:                        # healing potions, as before
        entry = max((e for lv, e in POTIONS if lv <= level), default=POTIONS[0][1])
        out.append((entry, 1))
    return money, out


def roll(level, test=False, entry=None):
    """Loot of a creature of the given level: (copper, [(entry, count)])."""
    d = DB.get(entry)
    if d is not None and not test and (d["coins"] or d["drops"]):
        return db_roll(d, level)
    if test:
        pool = [r for r in EQUIP if abs(equip_level(r) - level) <= 2] or EQUIP
        return 20 * level, [(POTIONS[0][1], 2), (material_for(level), 1), (random.choice(pool)[0], 1)]
    money = random.randint(3 * level, 9 * level) + random.randint(0, 5)
    out = []
    if random.random() < 0.35:
        entry = max((e for lv, e in POTIONS if lv <= level), default=POTIONS[0][1])
        out.append((entry, random.randint(1, 2)))
    if MATERIALS and random.random() < 0.25:
        out.append((material_for(level), random.randint(1, 2)))
    if random.random() < 0.12:
        pool = [r for r in EQUIP if abs(equip_level(r) - level) <= 2] or EQUIP
        out.append((random.choice(pool)[0], 1))
    return money, out


def money(c):
    return c.get("money", 0)


def give_money(s, amount):
    c = s.hero
    c["money"] = money(c) + amount
    s.send(0x9e, combat.value_update(s.hero_guid, {MONEY: c["money"]}))
    import characters
    characters.update(c["id"], money=c["money"])


class Loot:
    def __init__(self, s):
        self.s = s
        self.corpses = {}     # guid -> {"money": n, "items": [ {entry, count} | None ]}
        self.next_id = 1

    def on_kill(self, cr, test=False):
        m, its = roll(cr.level, test, getattr(cr, "entry", None))
        import quests
        its = [(e, n) for e, n in its if e not in quests.QUEST_ITEMS]   # only while a quest needs them
        its += quests.of(self.s).extra_loot(cr)
        pet = pets.drop(self.s, cr)
        if pet:
            its.append((pet, 1))
        d = DB.get(getattr(cr, "entry", None))
        for e in (d["given"] if d else []):
            if e not in ITEMS:
                continue          # "Given on kill": straight into the bag
            if items.give(self.s, e, 1):
                log(f"GS given on kill: {items.name(e)}")
        if not m and not its:
            return False
        self.corpses[cr.guid] = {"money": m, "items": [{"entry": e, "count": n} for e, n in its]}
        self.s.send(0x305, struct.pack("<QB", cr.guid, 1))
        log(f"GS loot on {cr.guid:#x}: {m} copper, {[items.name(e) for e, _ in its]}")
        return True

    def forget(self, guid):
        self.corpses.pop(guid, None)

    def response(self, corpse):
        lt = self.corpses.get(corpse)
        if lt is None:
            return struct.pack("<QIB", corpse, 0, 0)
        out = [(i, it) for i, it in enumerate(lt["items"]) if it]
        d = struct.pack("<QIB", corpse, lt["money"], len(out))
        for i, it in out:
            fake = {"id": 0x8000 + i, "entry": it["entry"], "count": it["count"], "slot": i}
            d += struct.pack("<Q", items.guid(fake)) + items.data(fake) + struct.pack("<I", i)
        return d

    def open(self, corpse):
        log(f"GS loot window for {corpse:#x}")
        self.s.send(0x304, self.response(corpse))

    def take(self, corpse, idx):
        lt = self.corpses.get(corpse)
        if lt is None:
            return
        if idx == ALL:
            if lt["money"]:
                give_money(self.s, lt["money"])
                log(f"GS money looted: {lt['money']} (total {money(self.s.hero)})")
                lt["money"] = 0
                self.s.send(0x30b, struct.pack("<QIQ", corpse, ALL, self.s.hero_guid))
            take = range(len(lt["items"]))
        else:
            take = [idx]
        for i in take:
            if 0 <= i < len(lt["items"]) and lt["items"][i]:
                it = lt["items"][i]
                if items.give(self.s, it["entry"], it["count"]):
                    lt["items"][i] = None
                    self.s.send(0x30b, struct.pack("<QIQ", corpse, i, self.s.hero_guid))
        if not lt["money"] and not any(lt["items"]):
            self.s.send(0x305, struct.pack("<QB", corpse, 0))    # empty: stops sparkling
            self.corpses.pop(corpse, None)
        else:
            self.open(corpse)        # 0x30b only greys the entry: send the remaining loot again


def of(s):
    if getattr(s, "loot", None) is None:
        s.loot = Loot(s)
    return s.loot
