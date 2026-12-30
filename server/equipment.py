"""Equipment for the 4.2.5 client: wearing / taking off items, the hero's look and the stats they give.

Worn items stay in the hero's item list (c["bag"]) with a position 0..20; the bag starts at 21.

Packets (libGame):
  C->S 0x323 ITEM_MOVE    u32 position, u64 item, u32 new position, u32 first free bag cell
                          (sent by 0x5937a8 from the bag and Character windows, 0x49b038 / 0x49b120)
  S->C 0x312 ITEM_SET_SLOT u64 item, u32 old position, u32 new position (0x55a750 -> 0x2dda94):
                          the client moves the item and swaps it with the one already there
  S->C 0x315 HERO_LOOK    u64 unit, 23 u32 look fields (vfunc +0x350, same order as gs.HERO_EXTRA),
                          then for the hero the stats (0x2c8e50, gs.STATS_LEN bytes); the model is rebuilt (vfunc +0x368)

items.tbl: 1 class (2 weapon, 4 armour), 11 slot type, 13 classes allowed (bit 1 << class, 0 = all),
15/16 required level, 27 number of stats + (type, value) pairs from 28, 48/49 damage, 54 armour,
55 attack speed (ms).
"""
import struct

import gems
import items
import storage
import tables
from common import log

EQUIP_SLOTS = range(0, items.BAG_FIRST)
# items.tbl slot type (col 11) -> equipment positions it can go to (libGame 0x2dd858): 0 head,
# 1 neck, 2 shoulders, 3 shirt, 4 chest, 5 legs, 6 feet, 7 hands, 8/9 rings, 10/11 trinkets,
# 12 cloak, 13 main hand, 14 off hand, 15 ranged, 16..19 the four appearance slots
SLOTS_OF_TYPE = {1: (0,), 2: (1,), 3: (2,), 4: (3,), 5: (4,), 6: (5,), 7: (6,), 8: (7,), 9: (8, 9),
                 10: (10, 11), 11: (13, 14), 12: (14,), 13: (15,), 14: (12,), 15: (13,), 17: (4,),
                 18: (13,), 19: (14,), 21: (15,), 23: (16,), 24: (17,), 25: (18,), 26: (19,)}
ANY_BAG_SLOT = 0xffffffff
# results of S->C 0x31a (texts in the client, 0x6cf2ec)
FULL, INVALID_SLOT, CANNOT_WEAR = 0x6001, 0x6007, 0x6012      # My bag is full. Invalid slot. You cannot equip this

# look fields of the hero (1.3 fields + 1): position -> field, filled with the item entry
# (1.3: 0 head 37, 2 shoulders 38, 3 shirt 39, 4 chest 40, 5 legs 41, 6 feet 42, 7 hands 43,
# 12 cloak 44, 13 main hand 45, 14 off hand 47, 15 ranged 49); the four appearance slots 16..19
# (wings, head, back, feet effects: items.tbl slot type 23..26) are the 4 fields the 4.2.5 look
# packet has more than the 1.3 one: 51..54
VISIBLE_FIELDS = {0: 38, 2: 39, 3: 40, 4: 41, 5: 42, 6: 43, 7: 44, 12: 45, 13: 46, 14: 48, 15: 50,
                  16: 51, 17: 52, 18: 53, 19: 54}
# class and subclass (items col 1 and 2) of what is in the hands, two fields each: from them the client takes the gestures
# of that weapon (0x2f0118: "combat_load" + "_bow"). With 0 a shot has no gesture and the bow is never seen
WEAPON_FIELDS = {13: 25, 14: 27, 15: 29}


def row(it):
    return items.ITEMS.get(it["entry"])


def equipped(c):
    return [it for it in items.bag(c) if it["slot"] in EQUIP_SLOTS]


def at(c, slot):
    return next((it for it in items.bag(c) if it["slot"] == slot), None)


def required_level(r):
    """"Requires level" of the item card (col 15 is the "Item level", well above 80 for late gear)."""
    return r[items.C_LEVEL]


def slot_for(c, it):
    """Where an item goes when equipped from the bag: the first free position it fits, else the
    first one (swapping the item there)."""
    r = row(it)
    slots = SLOTS_OF_TYPE.get(r[items.C_SLOT], ()) if r else ()
    return next((p for p in slots if at(c, p) is None), slots[0] if slots else None)


def why_not(c, it, slot):
    """Why the item cannot be worn there (None = it can)."""
    r = row(it)
    if r is None or r[items.C_CLASS] not in (2, 4):
        return "not equipment"
    if slot not in SLOTS_OF_TYPE.get(r[items.C_SLOT], ()):
        return f"does not go in position {slot}"
    if r[13] and not r[13] & (1 << c.get("kind", 1)):
        return "wrong class"
    if required_level(r) > c.get("level", 1):
        return f"needs level {required_level(r)}"
    return None


def look_fields(c):
    f = {k: 0 for k in (*VISIBLE_FIELDS.values(), *range(25, 31))}
    for it in equipped(c):
        if it["slot"] in VISIBLE_FIELDS:
            f[VISIBLE_FIELDS[it["slot"]]] = it["entry"]
        if it["slot"] in WEAPON_FIELDS and row(it):
            k = WEAPON_FIELDS[it["slot"]]
            f[k], f[k + 1] = row(it)[items.C_CLASS], row(it)[2]
    if c.get("hide_helmet"):            # Options > Game Settings: the client itself clears only this field in its list
        f[VISIBLE_FIELDS[0]] = 0        # of characters (bit 0 of the "flag" of gs.LIST_LAYOUT), not the costume's head
    return f


def look_packet(guid, fields, hero_extra):
    """S->C 0x315: u64 unit, 23 u32 (hero fields in the order of gs.HERO_EXTRA), stats (75 u32)."""
    return (struct.pack("<Q", guid) + b"".join(struct.pack("<I", fields[k]) for k in hero_extra)
            + bytes(75 * 4))


def weapon(c):
    """(min, max, ms) of the main-hand weapon, None without one."""
    it = at(c, 13)
    r = row(it) if it else None
    if r is not None and r[items.C_CLASS] == 2 and r[48]:
        return int(r[48]), int(r[49]), int(r[55]) or 2000
    return None


def meets(c, spell_row):
    """A spell's equipment requirement (spell_new col 12 position: 13 main hand, 14 off hand,
    15 ranged; col 13 item class; col 14 bit mask of item subclasses, e.g. 14 / 4 / 1 << 5 = a
    shield, for Bottomless Void): the client greys the spell out without it."""
    pos, cls, mask = spell_row[12], spell_row[13], spell_row[14]
    if not isinstance(pos, int) or pos < 0 or not isinstance(cls, int) or cls < 0 or cls > 99:
        return True
    it = at(c, pos)
    r = row(it) if it else None
    if r is None or r[items.C_CLASS] != cls:
        return False
    return mask in (0, 0xffffffff, 0x7fffffff) or bool(mask & (1 << r[2]))


ARMOR_VALUE, BLOCK_VALUE = 10, 21             # item attributes (col 28..): "Increase Armor Value / block value by %d"
ARMOR, SHIELD = 4, 5                          # items col 1 and col 2 of a shield
C_SHIELD_BLOCK = 81                           # a shield's own block value ("Reduce 40 damage when blocking", Evil Pavise)


def attribute(r, kind):
    """Sum of the item attribute `kind` on one item (row r)."""
    return sum(int(r[29 + 2 * i]) for i in range(min(r[27] or 0, 10)) if r[28 + 2 * i] == kind)


def armor(c):
    """Armor of the worn items, with their "Increase Armor Value by" and the one of gems and Manaprisms."""
    return sum(int(r[54]) + attribute(r, ARMOR_VALUE) for r in map(row, equipped(c)) if r is not None) \
        + sum(attribute(r, ARMOR_VALUE) for r in gems.rows(c))


def shield(c):
    """The row of the shield in the off hand, None without one."""
    it = at(c, 14)
    r = row(it) if it else None
    return r if r is not None and (r[items.C_CLASS], r[2]) == (ARMOR, SHIELD) else None


# item_set.tbl: col 1..19 = the spell of 2, 3 .. 20 pieces worn, col 20 name, col 21..40 the pieces.
# items col 58 = the spell of a worn item when col 59 = 2 ("Gear Mastery: ..."), col 64 and 65 a second one (Legendary gems)
SETS = [(frozenset(e for e in r[21:41] if e), [(i + 1, r[i]) for i in range(1, 20) if r[i]])
        for r in tables.load("item_set")[1]]
SETS_OF = {}
for _s in SETS:
    for _e in _s[0]:
        SETS_OF.setdefault(_e, []).append(_s)
WHEN_WORN = 2


def spells_worn(c):
    """The spells that the worn items, their gems and the sets they make give. The same item spell counts once ("If you
    equip more than one weapon or shield that provides more XP, only one will have this effect")."""
    worn = {it["entry"] for it in equipped(c)}
    rows = [items.ITEMS[e] for e in sorted(worn) if e in items.ITEMS]
    out = list(dict.fromkeys(r[i] for r in rows + gems.rows(c) for i in (58, 64) if r[i + 1] == WHEN_WORN and r[i]))
    sets = {id(s): s for e in sorted(worn) for s in SETS_OF.get(e, ())}
    for pieces, bonuses in sets.values():
        n = len(pieces & worn)
        out += [spell for need, spell in bonuses if n >= need]
    return out


class Equipment:
    """C->S 0x319 (0x592714, from the item tip's Equip button 0x40fbc0): u32 position, u64 item,
    u8 1, u32 target (-1 = where it fits). C->S 0x323 for moves by hand (see on_move)."""

    def __init__(self, s, on_change):
        self.s, self.on_change = s, on_change

    @property
    def hero(self):
        return self.s.hero

    def set_slot(self, it, slot):
        self.s.send(0x312, struct.pack("<QII", items.guid(it), it["slot"], slot))
        it["slot"] = slot

    def belongs(self, it, slot):
        """Gems and Manaprisms stay in their bags and storage boxes, the other items out of them."""
        c, now = self.hero, items.container(self.hero, it["slot"])
        kind = items.kind_of(it["entry"])
        return slot in items.bag_range(c, kind) or slot in items.box_range(c, kind) or (now is not None and slot in now)

    def refuse(self, code):
        """S->C 0x31a (0x55aafc): u32 why not, a red line on the screen. The windows wait for the answer to every request:
        without it the lists of the Character window do not open again."""
        self.s.send(0x31a, struct.pack("<I", code))

    def on_equip(self, src, item_id, flag, target):
        c = self.hero
        it = next((x for x in items.carried(c) if items.guid(x) == item_id), None)
        if it is None:
            log(f"GS equip: item {item_id:#x} not found")
            return
        if src in EQUIP_SLOTS:          # worn: take it off
            dst = items.free_slot(c)
        elif src in items.WORN_PRISMS or target in items.WORN_PRISMS:
            return gems.on_prism(self.s, it, target)
        else:
            dst = target if target in EQUIP_SLOTS else slot_for(c, it)
        if dst is None:
            log(f"GS equip {items.name(it['entry'])}: no position")
            self.refuse(CANNOT_WEAR)
            return
        self.on_move(src, item_id, dst, ANY_BAG_SLOT)

    def on_swap(self, src, dst):
        """C->S 0x313 (0x592164, drag in the Bag / Character windows): u32 position, u32 new position."""
        it = at(self.hero, src)
        if it is None:
            log(f"GS move: nothing at {src}")
            return
        self.on_move(src, items.guid(it), dst, ANY_BAG_SLOT)

    def on_move(self, src, item_id, dst, free):
        c = self.hero
        it = next((x for x in items.bag(c) if items.guid(x) == item_id), None)
        if it is None or it["slot"] != src:
            log(f"GS move: item {item_id:#x} not at {src}")
            self.refuse(INVALID_SLOT)
            return
        if src in items.WORN_PRISMS:
            return                          # only from the Manaprism window (gems.on_prism)
        if items.in_box(c, src) and not storage.at_box(self.s):
            log("GS move: the storage box is far")
            self.refuse(INVALID_SLOT)
            return
        if dst == ANY_BAG_SLOT:
            dst = free if free != ANY_BAG_SLOT else items.free_slot(c, it["entry"])
            if dst is None or dst == ANY_BAG_SLOT:
                log(f"GS take off {items.name(it['entry'])}: bag full")
                self.refuse(FULL)
                return
        if dst in EQUIP_SLOTS:
            err = why_not(c, it, dst)
            if err:
                log(f"GS equip {items.name(it['entry'])}: {err}")
                self.refuse(CANNOT_WEAR)
                return
        elif not (items.in_bag(c, dst) or (items.in_box(c, dst) and storage.at_box(self.s))) \
                or not self.belongs(it, dst):
            log(f"GS move {items.name(it['entry'])}: bad position {dst}")
            self.refuse(INVALID_SLOT)
            return
        other = at(c, dst)
        if other is not None and src in EQUIP_SLOTS and why_not(c, other, src):
            log(f"GS move: {items.name(other['entry'])} cannot go to {src}")
            self.refuse(INVALID_SLOT)
            return
        if other is not None and src not in EQUIP_SLOTS and not self.belongs(other, src):
            log(f"GS move: {items.name(other['entry'])} cannot go to {src}")
            self.refuse(INVALID_SLOT)
            return
        if dst in EQUIP_SLOTS and gems.twice(c, it, dst):
            log(f"GS equip {items.name(it['entry'])}: its Unique Equipped gem is already worn")
            self.refuse(gems.ALREADY_WORN)
            return
        self.s.send(0x312, struct.pack("<QII", items.guid(it), src, dst))
        it["slot"] = dst
        if other is not None:
            other["slot"] = src            # the client swaps them by itself
        log(f"GS item {items.name(it['entry'])}: {src} -> {dst}"
            + (f", {items.name(other['entry'])} -> {src}" if other else ""))
        items.save(c)
        if src in EQUIP_SLOTS or dst in EQUIP_SLOTS:
            for x in (it, other):
                if x is not None:
                    items.bind(self.s, x)
            items.save(c)
            self.on_change()
