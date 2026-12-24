"""Weapons and equipment: putting on/taking off items and the statistics they give the hero.

Worn items are in the same list as the bag (hero["bag"]) with slot 0..16.

Packets (worked out from OrderAndChaos.exe):
  C->S 0x327 CMSG_ITEM_EQUIP   u32 bag slot, u64 item, u8 1, u32 equipment
                               slot (Character window -> click on a cell -> "Select
                               Equipment" -> double click on the item) (0x140102e50); new slot
                               0xffffffff = take off (double click on the item already worn)
  S->C 0x323                   the hero's look (see visible_packet): rebuilds the model
  S->C 0x320 ITEM_SET_SLOT     u64 item, u32 old slot, u32 new one (0x140103ef0): the client
                               moves the item and, if the new slot was taken, puts the other one
                               in the old one (0x140093590); then it updates the hero

items.tbl: 1 class (2 weapon, 4 armour), 11 slot type, 13 classes allowed
(bit 1 << class, 0 = all), 16 level required, 27 number of statistics + pairs (kind, value) from 28,
48/49 min/max damage, 54 armour, 55 attack speed (ms).
"""
import struct
import time

import loot
from common import log

EQUIP_SLOTS = range(0, 17)
MAIN_HAND, OFF_HAND, RANGED = 13, 14, 15
ANY_BAG_SLOT = 0xffffffff      # 0x327 with this destination = take off and put in a free slot of the bag

# slots of the client (checked in the Character window): 0 head, 1 neck, 2 shoulders, 3 shirt,
# 4 chest, 5 legs, 6 feet, 7 hands, 8/9 rings, 10/11 trinkets, 12 cloak, 13 main hand,
# 14 off hand, 15 ranged
# slot type (items col 11) -> slots allowed
TYPE_SLOTS = {
    1: (0,), 2: (1,), 3: (2,), 4: (3,), 5: (4,), 6: (5,), 7: (6,), 8: (7,),
    9: (8, 9), 10: (10, 11), 11: (MAIN_HAND, OFF_HAND), 13: (RANGED,), 14: (12,),
    15: (MAIN_HAND,), 18: (MAIN_HAND,), 19: (OFF_HAND,),
}
TWO_HAND = 15

# kinds of statistic (pairs from col 28): 11 strength, 12 agility, 13 stamina, 14 wisdom
STR, AGI, STA, WIS = 11, 12, 13, 14


# hero field with the look of the item worn in each slot: the value is the item's entry
# (itemdisplayinfo has the same key as items.tbl).
# The client builds the model (0x1400a5010 -> 0x140014300) from fields 37..44 (armour), 45 main
# hand, 47 off hand, 49 ranged (0x140013b80 attaches the weapon to hand 0/1/2).
# (checked in the game: 37 head, 41 legs, 42 feet, 45/47 weapons; 39 and 40 are shirt and chest but 40
# is drawn on top, so the chest goes in 40; the client draws the shoulders (38) only with an option
# that it does not turn on for the hero, 0x1400a51e4)
VISIBLE_FIELDS = {0: 37, 2: 38, 3: 39, 4: 40, 5: 41, 6: 42, 7: 43, 12: 44,
                  MAIN_HAND: 45, OFF_HAND: 47, RANGED: 49}


def visible_fields(c):
    """{field: look of the item} for the hero's model (0 = nothing)."""
    f = {k: 0 for k in VISIBLE_FIELDS.values()}
    for it in equipped(c):
        if it["slot"] in VISIBLE_FIELDS:
            f[VISIBLE_FIELDS[it["slot"]]] = it["entry"]
    return f


# S->C 0x323 (0x1401040f0 -> vfunc +0x338 = 0x1400a0100): u64 hero, then 19 u32 written in these fields,
# in this order; then the client rebuilds the model (vfunc +0x348), also that of the Character
# window. Fields 24..29, 50, 51 (next to the weapons) stay 0 here.
VISIBLE_PACKET_ORDER = (37, 38, 39, 40, 41, 42, 43, 44, 45, 24, 25, 47, 26, 27, 49, 28, 29, 51, 50)


def visible_packet(guid, c):
    f = visible_fields(c)
    return struct.pack("<Q", guid) + b"".join(struct.pack("<I", f.get(k, 0)) for k in VISIBLE_PACKET_ORDER)


def row(it):
    return loot.ITEMS.get(it["entry"])


def equipped(c):
    return [it for it in c.get("bag", []) if it["slot"] in EQUIP_SLOTS]


def at(c, slot):
    return next((it for it in c.get("bag", []) if it["slot"] == slot), None)


def why_not(c, it, slot):
    """Reason why the item cannot be worn in that slot (None = it can)."""
    r = row(it)
    if r is None or r[1] not in (2, 4):
        return "not equipment"
    if slot not in TYPE_SLOTS.get(r[11], ()):
        return f"wrong slot {slot} for type {r[11]}"
    if r[13] and not r[13] & (1 << c.get("kind", 1)):
        return "not suitable for the class"
    if r[16] > c.get("level", 1):
        return f"needs level {r[16]}"
    return None


def ranged(c):
    """(min, max damage, ms) of the ranged weapon worn, None if there is none."""
    it = at(c, RANGED)
    r = row(it) if it else None
    if r is None or r[1] != 2:
        return None
    return int(r[48]), int(r[49]), int(r[55])


def stats(c):
    """Sum of the statistics of the equipment worn."""
    out = {"min": 0, "max": 0, "speed": 0, "armor": 0}
    out.update(base_stats(c))
    for it in equipped(c):
        r = row(it)
        if r is None:
            continue
        if it["slot"] == MAIN_HAND and r[1] == 2:
            out["min"], out["max"], out["speed"] = int(r[48]), int(r[49]), r[55]
        out["armor"] += r[54]
        for i in range(min(r[27], 10)):
            t, v = r[28 + 2 * i], r[29 + 2 * i]
            if t in out and isinstance(t, int) and t > 10:
                out[t] += v
    add_buffs(c, out)
    return out


BUFF_ATTR = {25: STR, 26: AGI, 27: STA, 28: WIS, 0: "armor"}


def base_stats(c):
    """The hero's own attributes, by class (1 warrior, 2 mage, 3 ranger, 4 monk) and level.
    Stamina and strength+agility are the same for all classes: combat.hero_max_hp and weapon_roll
    take away the base part, so life and damage stay as they were."""
    g = c.get("level", 1) - 1
    kind = c.get("kind", 1)
    total = 10 + 2 * g                      # strength + agility
    second = 4 + g // 2
    if kind == 1:
        st, ag = total - second, second
    elif kind in (3, 4):
        st, ag = second, total - second
    else:
        st = total // 2
        ag = total - st
    wis = {2: 8 + 3 * g, 4: 6 + 2 * g}.get(kind, 3 + g)
    return {STR: st, AGI: ag, STA: 5 + 2 * g, WIS: wis}


def add_buffs(c, out):
    """Active buffs (blessings, scrolls: see usable.py): [attribute, value, percentage?].
    Percentages apply to base + equipment attributes."""
    now = time.time()
    for b in c.get("buffs", []):
        if b["until"] <= now:
            continue
        for attr, val, pct in b["mods"]:
            k = BUFF_ATTR.get(attr)
            if k is None:
                continue
            if pct:
                out[k] += out[k] * val // 100
            else:
                out[k] += val


class Equipment:
    def __init__(self, s, send_item, free_slot, on_change):
        self.s, self.send_item, self.free_slot, self.on_change = s, send_item, free_slot, on_change

    @property
    def hero(self):
        return self.s.hero

    def send_worn(self, items=None):
        """S->C 0x32e (0x140104aa0 -> 0x140093ba0): u32 -> +0x1050 (cells of the grid of the bank and
        of the Sell tab, see loot.store_cells), u32 -> +0x1054, u8 n, n x (u64 item, item data);
        the client puts the items in their slots and then updates the hero and the grids (vfunc +0x380,
        +0x378)."""
        worn = equipped(self.hero) if items is None else items
        d = struct.pack("<IIB", loot.store_cells(self.hero), 0, len(worn))
        d += b"".join(struct.pack("<Q", loot.item_guid(it)) + loot.item_data(it) for it in worn)
        self.s.send(0x32e, d)

    def move(self, it, slot):
        old = it["slot"]
        self.s.send(0x320, struct.pack("<QII", loot.item_guid(it), old, slot))
        it["slot"] = slot

    def unequip_to_bag(self, it):
        slot = self.free_slot(self.hero)
        if slot is None:
            return False
        self.move(it, slot)
        return True

    def on_equip(self, src, item_id, dst):
        c = self.hero
        it = next((x for x in c.get("bag", []) if x["id"] == item_id), None)
        if it is None or it["slot"] != src:
            log(f"equip: item {item_id} not found in slot {src}")
            return
        if dst == ANY_BAG_SLOT:
            # take off: in the Character window, double click on the item worn (first in the list)
            if src not in EQUIP_SLOTS or not self.unequip_to_bag(it):
                log(f"take off {loot.name(it['entry'])}: bag full")
                return
            log(f"taken off {loot.name(it['entry'])} (slot {src} -> {it['slot']})")
            self.on_change()
            return
        if dst not in EQUIP_SLOTS:
            # from equipment to bag (or between slots of the bag and the bank)
            if dst not in loot.bag_range(c) and dst not in loot.bank_range(c):
                log(f"move {loot.name(it['entry'])}: slot {dst} not valid")
                return
            other = at(c, dst)
            if other and src in EQUIP_SLOTS and why_not(c, other, src):
                return
            self.s.send(0x320, struct.pack("<QII", loot.item_guid(it), src, dst))
            it["slot"] = dst
            if other:
                other["slot"] = src
            log(f"taken off {loot.name(it['entry'])} (slot {src} -> {dst})")
            self.on_change()
            return
        err = why_not(c, it, dst)
        if err:
            log(f"equip {loot.name(it['entry'])}: {err}")
            return
        r = row(it)
        # two hands: frees the off hand; off hand with a two-handed weapon: takes that one off
        if dst == MAIN_HAND and r[11] == TWO_HAND:
            off = at(c, OFF_HAND)
            if off and not self.unequip_to_bag(off):
                return
        if dst == OFF_HAND:
            main = at(c, MAIN_HAND)
            if main and row(main)[11] == TWO_HAND and not self.unequip_to_bag(main):
                return
        other = at(c, dst)
        self.s.send(0x320, struct.pack("<QII", loot.item_guid(it), src, dst))
        it["slot"] = dst
        if other:
            other["slot"] = src            # the client makes the same swap by itself
        log(f"worn {loot.name(it['entry'])} (slot {dst})"
            + (f", {loot.name(other['entry'])} goes back to the bag" if other else ""))
        self.on_change()
