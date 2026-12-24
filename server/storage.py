"""The storage boxes of the villages, and buying cells for them and for the bag (no merchant needed).

storage_upgrade.tbl: id, kind (0 bag, 1 bank), ?, new size, currency (0 copper, 8 emblems), price,
?, size before. Bag: 12 -> 18 -> ... -> 72 (the last step costs 49 emblems).

The cell after the last usable one shows the next step; tapping it asks for confirmation and sends
  C->S 0x310 u32 kind, u32 col 2, u32 new size       (1.3 0x330)
  S->C 0x311 u32 kind, u32 col 2, u32 new size       (1.3 0x331): "Bag Upgrade Successful" (0),
                                                     "Storage Box Upgrade Successful" (1) (0x55bb88)
Storage box: 24 -> 36 -> 48 -> 60 for copper, 72 -> 84 -> 96 for emblems.

Opening a box (static object of kind 9):
  C->S 0x30d u64 object
  S->C 0x30e 4 u32 (cells of the four kinds of storage, only the first is used), u32 n, n x (u64 item, item data)
  S->C 0x30f u8 1 opens the window (DlgStorageBox), 0 closes it
The items stay in the hero's list with positions from 142 (table 0x115f668: bag 21..141, storage 142..242);
the window moves them with 0x313 / 0x323 like the bag (equipment.py).
"""
import math
import struct

import items
import tables
from common import log

BAG, BOX = 0, 1
BOX_KIND = 9
REACH = 12.0            # m from the box
ROWS = tables.load("storage_upgrade")[1]


def step(kind, start):
    return next((r for r in ROWS if r[1] == kind and r[2] == 0 and r[7] == start), None)


def open_box(s, guid):
    """C->S 0x30d: the hero taps on a storage box."""
    import objects
    c, o = s.hero, objects.get(guid)
    if o is None or o.kind != BOX_KIND or o.map != c.get("map", 1) or math.dist(o.pos, c["pos"]) > REACH:
        log(f"GS storage: no box {guid:#x} near the hero")
        return
    inside = [it for it in items.bag(c) if it["slot"] in items.box_range(c)]
    s.send(0x30e, struct.pack("<5I", items.box_slots(c), 0, 0, 0, len(inside))
           + b"".join(struct.pack("<Q", items.guid(it)) + items.data(it, True) for it in inside))
    s.send(0x30f, b"\1")
    s.box = o
    log(f"GS storage box open: {len(inside)} items, {items.box_slots(c)} cells")


def at_box(s):
    """The hero is still at the box it opened."""
    o = getattr(s, "box", None)
    return o is not None and o.map == s.hero.get("map", 1) and math.dist(o.pos, s.hero["pos"]) <= REACH


def on_buy(s, kind, col2, new_size):
    """True if it was an upgrade of the bag or of the storage (0x310 is also sent by other confirmations)."""
    c = s.hero
    if kind not in (BAG, BOX):
        return False
    what, field = ("bag", "bag_slots") if kind == BAG else ("storage", "box_slots")
    cur = items.bag_slots(c) if kind == BAG else items.box_slots(c)
    r = step(kind, cur)
    if r is None or r[3] != new_size or col2 != 0:
        return False
    cur_type, price = r[4], r[5]
    import currency
    if currency.get(c, cur_type) < price:
        log(f"GS {what} {cur} -> {new_size}: {price} {currency.name(cur_type)} needed")
        return True
    currency.give(s, cur_type, -price, f"{what} cells")
    c[field] = new_size
    import characters
    characters.update(c["id"], **{field: new_size})
    s.send(0x311, struct.pack("<III", kind, 0, new_size))
    log(f"GS {what} {cur} -> {new_size} cells for {price} {currency.name(cur_type)}")
    return True
