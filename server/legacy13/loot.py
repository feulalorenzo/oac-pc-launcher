"""Creature loot and items in the bag.

Packets (worked out from OrderAndChaos.exe):
  S->C 0x305 LOOT_STATE      u64 object, u32 state (1 = corpse with loot: glitters)       (0x140103da0)
  C->S 0x300 LOOT            click on the corpse
  S->C 0x301 LOOT_RESPONSE   u64 corpse, u32 money, u8 count (<= 6),
                             count x (u64 item id, item data, u32)                        (0x140103850)
  C->S 0x303 LOOT_ITEM       picking up an item
  S->C 0x304 LOOT_REMOVED    u64 corpse, u32 position, u64                                (0x140103a30)
  S->C 0x102 CREATE_OBJECT   with an id of type 4: item in the bag (slot <= 500)          (0x140093850)
  S->C 0x320 ITEM_SET_SLOT   u64 item, u32 old slot, u32 new one

Item data (0x140091760): u32 slot, u32, u32 (random name), u32 entry, 4 x u32, 5 u32 fields,
u32 enchantments (n <= 9) + n x 2 u32, then the whole items.tbl row serialised column by
column (u/i/k/f = 4 bytes, s = u16 length + text).
"""
import os
import random
import struct

import tables

ITEM_TYPE = 4
# bag capacity (hero["bag_slots"]): a step of storage_upgrade (12, 18, 24, ... 72), it grows by
# buying slots (storage.py). New characters start from 12; those saved before
# buying existed had 36 slots and keep them.
BAG_START = 12
BAG_OLD_DEFAULT = 36
BAG_FIRST = 0x11   # slots 0..16 are the equipment; the bag starts at 17 (0x140092d50)


def bag_slots(c):
    return c.get("bag_slots", BAG_OLD_DEFAULT)


def bag_range(c):
    return range(BAG_FIRST, BAG_FIRST + bag_slots(c))


# bank (Storage Box): slots from 0x103 (client table 0x140afff20: start per container
# 0 bag 0x11, 1 bank 0x103; end 0x140afff10: 0x89, 0x17b), capacity in the second u32 of the
# container block (+0x104c). storage_upgrade: the bank starts from 24 slots.
BANK_FIRST = 0x103
BANK_START = 24


def bank_slots(c):
    return c.get("bank_slots", BANK_START)


def store_cells(c):
    """Cells of the bank's grid: the client takes them from +0x1050 (type 1 grids,
    0x140077c40), which is also the number of cells of the merchant's Sell grid (the bag). A single
    value for both: the larger one, so the bank has at least as many cells as the bag."""
    return max(bag_slots(c), bank_slots(c))


def free_count(c):
    used = {it["slot"] for it in c.get("bag", [])}
    return sum(1 for i in bag_range(c) if i not in used)


def bank_range(c):
    """Slots of the bank. The Storage Box window puts the items from 0x8a (second table
    of the client 0x140afff28: 0x8a..0x102), not from 0x103."""
    return range(STORE_FIRST, STORE_FIRST + store_cells(c))


STORE_FIRST = 0x8a

_types, _rows = tables.load("items")
ITEMS = {r[0]: r for r in _rows}
_names = {r[0]: r[-1] for r in tables.load("String_Item_en")[1]}

# columns of items.tbl: 1 class (0 consumable, 2 weapon, 4 armour, 6 material), 3 name id,
# 5 quality, 8/9 buy/sell price, 16 level required, 25 maximum quantity per stack
POTIONS = [(1, 1168), (3, 3711)]                 # (minimum level, entry): healing potions
MATERIALS = [r[0] for r in _rows if r[1] == 6 and r[9] > 0]
# level of the crafting materials = minimum level of the item they are used to make (spell_creation:
# col 1..22 materials, col 23 product; items col 16 level required)
MAT_LEVEL = {}
for _c in tables.load("spell_creation")[1]:
    _p = ITEMS.get(_c[23])
    if _p is None:
        continue
    for _i in range(1, 23, 2):
        if _c[_i] in ITEMS and _c[_i + 1] and ITEMS[_c[_i]][1] == 6:
            MAT_LEVEL[_c[_i]] = min(MAT_LEVEL.get(_c[_i], 999), _p[16])
RARE_PRICE = 1000   # symbols and essences (high sell price): rare


def material_for(level):
    """Crafting material suited to the monster's level (range: level -12 .. +2, minimum 8)."""
    lv = max(level, 8)
    pool = [m for m, ml in MAT_LEVEL.items() if lv - 12 <= ml <= lv + 2]
    common = [m for m in pool if ITEMS[m][9] < RARE_PRICE]
    rare = [m for m in pool if ITEMS[m][9] >= RARE_PRICE]
    if rare and random.random() < 0.08:
        return random.choice(rare)
    return random.choice(common or pool or MATERIALS)


EQUIP = [r for r in _rows if r[1] in (2, 4) and r[9] > 0 and 1 <= r[5] <= 3
         and "test" not in _names.get(r[3], "test").lower()]


def name(entry):
    r = ITEMS.get(entry)
    return _names.get(r[3], f"item {entry}") if r else f"item {entry}"


def proto_bytes(entry):
    out = b""
    for t, v in zip(_types, ITEMS[entry]):
        if t == "s":
            b = v.encode("utf-8")
            out += struct.pack("<H", len(b)) + b
        elif t == "f":
            out += struct.pack("<f", v)
        elif t == "i":
            out += struct.pack("<i", v)
        else:
            out += struct.pack("<I", v)
    return out


def item_data(it, slot=None):
    """it: {"id": n, "entry": entry, "count": quantity}"""
    s = it.get("slot", 0) if slot is None else slot
    d = struct.pack("<III", s, ITEMS[it["entry"]][3], 0)    # slot, text id of the name, suffix
    d += struct.pack("<I", it["entry"])
    # +0x28, +0x2c, +0x30, +0x34 (quality: colour of the name, 0x14022f6d0)
    d += struct.pack("<4I", 0, 0, 0, ITEMS[it["entry"]][5])
    # fields 3..7: field 3 is the quantity (with 0 the loot window does not show the item)
    d += struct.pack("<5I", it.get("count", 1), 0, 0, 0, 0)
    d += struct.pack("<I", 0)                                # no enchantments
    return d + proto_bytes(it["entry"])


def item_guid(it):
    return (ITEM_TYPE << 32) | it["id"]


TEST = os.environ.get("OAC_LOOT_TEST") == "1"   # tests: every creature drops every kind of loot


def roll(level):
    """Loot of a creature of the given level: (money in copper, [(entry, quantity)])."""
    if TEST:
        pool = [r for r in EQUIP if abs(r[16] - level) <= 2] or EQUIP
        return 20 * level, [(POTIONS[0][1], 2), (material_for(level), 1), (random.choice(pool)[0], 1)]
    money = random.randint(3 * level, 9 * level) + random.randint(0, 5)
    items = []
    if random.random() < 0.35:
        entry = max((e for lv, e in POTIONS if lv <= level), default=POTIONS[0][1])
        items.append((entry, random.randint(1, 2)))
    if MATERIALS and random.random() < 0.25:
        items.append((material_for(level), random.randint(1, 2)))
    if random.random() < 0.12:
        pool = [r for r in EQUIP if abs(r[16] - level) <= 2] or EQUIP
        items.append((random.choice(pool)[0], 1))
    return money, items


# --- sorting (button with the small squares at the top left of bag and Storage Box) --------------
# C->S 0x332 u8 where (1 = bag, 0 = Storage Box). The server merges the incomplete stacks and sorts with
# S->C 0x320 (the client swaps the two items by itself, 0x140103ef0), then S->C 0x333 u8 1, u8 1
# (0x140104c10) redraws bag, bank and merchant.
def sort_key(it):
    r = ITEMS.get(it["entry"])
    cls = r[1] if r else 99
    group = {2: 0, 4: 1, 0: 2}.get(cls, 3 + cls)     # weapons, armour, consumables, then the rest
    quality = r[5] if r else 0
    return (group, r[2] if r else 0, -quality, it["entry"], -it.get("count", 1))


def sort_items(s, slots):
    import struct
    c = s.hero
    slots = list(slots)
    items = [it for it in c.get("bag", []) if it["slot"] in slots]
    # 1. merges the incomplete stacks of the same item
    for it in sorted(items, key=sort_key):
        stack = ITEMS[it["entry"]][25] or 1
        if stack <= 1 or it.get("count", 1) >= stack or it.get("_gone"):
            continue
        for other in items:
            if other is it or other.get("_gone") or other["entry"] != it["entry"] or other.get("count", 1) >= stack:
                continue
            move = min(stack - it["count"], other["count"])
            it["count"] += move
            other["count"] -= move
            if other["count"] <= 0:
                other["_gone"] = True
            if it["count"] >= stack:
                break
    for it in items:
        if it.get("_gone"):
            c["bag"].remove(it)
            s.send(0x10c, struct.pack("<Q", item_guid(it)))
        else:     # quantity changed: creates the item again
            s.send(0x10c, struct.pack("<Q", item_guid(it)))
            s.send(0x102, struct.pack("<Q", item_guid(it)) + item_data(it))
    items = sorted([it for it in items if not it.get("_gone")], key=sort_key)
    # 2. puts every item in its cell, swapping it with the one that is there
    where = {it["slot"]: it for it in items}
    moved = 0
    for target, it in zip(slots, items):
        src = it["slot"]
        if src == target:
            continue
        other = where.get(target)
        s.send(0x320, struct.pack("<QII", item_guid(it), src, target))
        it["slot"] = target
        where[target] = it
        if other is not None:
            other["slot"] = src
            where[src] = other
        else:
            where.pop(src, None)
        moved += 1
    s.send(0x333, bytes([1, 1]))
    return moved
