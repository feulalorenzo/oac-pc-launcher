"""Items and bag (4.2.5 client), from the client's items table.

Item data (libGame 0x5db514, read when 0x94 creates an item object, guid type 4):
  u32 slot (0..20 equipped, 21.. bag), u32 name text id, u32 suffix, 5 u32 (+0x34 entry, +0x38,
  +0x3c class (the item tip offers Equip for 2..4 but 3), +0x40 subclass (guess), +0x44 quality), fields 3..7 (field 3 = count), u32, u32 n + n x (u32, u32) enchantments,
  u32 number of gem slots, 3 x (u32 gem, u32 colour) (see sockets), field 11, 10 u32, u32 expiry (0 = none).
Unlike 1.3 the item prototype is not sent: the client reads it from its own table.
items.tbl: 1 class (2 weapon, 4 armour), 3 name text, 5 quality, 11 slot type, 15 required level.
"""
import struct
import time

import characters
import tables
from common import log

ITEM_TYPE = 4
BAG_FIRST = 0x15   # 0..20 equipment, bag from 21 (libGame 0x2d84b8; container starts at 0x115f668)
BAG_START = 12
BOX_FIRST = 142    # storage box (same table, storage.py)
BOX_START = 24
# The kinds of bag: 0 everything, 1 gems, 2 Manaprisms, each with its storage box (3, the Manaprism Protectors from
# 829, does not exist here). First position of the bag and of the box (table 0x115f668), the hero's fields with their
# cells, and how many they are at the start (storage_upgrade.tbl).
BAG_KIND, GEM_KIND, PRISM_KIND = 0, 1, 2
BAGS = ((BAG_FIRST, "bag_slots", BAG_START), (243, "gem_slots", 12), (487, "prism_slots", 12))
BOXES = ((BOX_FIRST, "box_slots", BOX_START), (364, "gem_box_slots", 24), (728, "prism_box_slots", 24))
WORN_PRISMS = (465, 466)     # the Core and the Auxiliary Manaprism the hero has embedded (gems.py)

ITEMS = {r[0]: r for r in tables.load("items")[1]}
NAMES = {r[0]: r[-1] for r in tables.load("String_Item_en")[1]}
# items.tbl columns (same as 1.3 up to 112): 1 class (0 consumable, 2 weapon, 4 armour, 6 material),
# 3 name text, 5 quality, 8/9 buy/sell price, 11 slot type, 16 required level, 25 max stack
C_CLASS, C_NAME, C_QUALITY, C_BUY, C_SELL, C_SLOT, C_LEVEL, C_STACK = 1, 3, 5, 8, 9, 11, 16, 25
C_QUEST = 10                # class of the items that exist only for a quest
C_BIND = 70             # 1 when picked up, 2 when equipped, 3 when used, 4 quest item, 5 to the account
C_DURATION = 86         # seconds the item lasts (0 = for ever)
C_GEM_LEVEL, C_GEM_COLOUR, C_COMBINED, C_OPEN = 114, 115, 116, 117   # gems and Manaprisms; 117: slots already open
WEAPON, GEM, ARMOUR, PRISM = 2, 3, 4, 15                              # classes
PASS = 11               # class of the Teleport Passes
STARTER_WEAPON = 3907   # one-handed weapon, required level (col 15) 1


def guid(it):
    return (ITEM_TYPE << 32) | it["id"]


def bound(it):
    """It cannot go to another player."""
    return ITEMS[it["entry"]][C_BIND] in (1, 4, 5) or bool(it.get("bound"))


def bind(s, it, always=False):
    """An item that binds when equipped is worn: field 7 (0x5dbe28) says so to the client. `always`: also the ones
    that do not bind like that (a gem slot was opened or filled)."""
    if (always and not bound(it)) or (ITEMS[it["entry"]][C_BIND] == 2 and not it.get("bound")):
        it["bound"] = 1
        s.send(0x9e, struct.pack("<QII", guid(it), 8, 1 << 7) + struct.pack("<I", 1))


# Gem slots, original (libGame): the kinds of equipment with three of them (0x1185e08, by slot type) and their colours
# (0x1185e74: 1 red, 2 green, 3 blue). items col 117: bit mask of the ones that are open from the start.
SOCKET_TYPES = {1, 3, 5, 6, 7, 8, 11, 13, 14, 15, 18}
COLOURS = {8: (1, 2, 2), 14: (2, 2, 3)}
LOCKED, EMPTY = 1, 0


def colours(entry):
    """The colours of the gem slots of a piece of equipment, () without slots."""
    r = ITEMS[entry]
    if (r[C_CLASS] == WEAPON or (r[C_CLASS] == ARMOUR and r[2] != 10)) and r[C_SLOT] in SOCKET_TYPES:
        return COLOURS.get(r[C_SLOT], (1, 2, 3))
    return ()


def sockets(it):
    """What is in each gem slot: LOCKED, EMPTY or the entry of a gem. Kept in it["gems"] once something changed."""
    if it.get("gems"):
        return list(it["gems"])
    mask = ITEMS[it["entry"]][C_OPEN]
    mask = mask if isinstance(mask, int) else 0
    return [EMPTY if mask >> i & 1 else LOCKED for i in range(len(colours(it["entry"])))]


def sockets_data(it):
    now, col = sockets(it), colours(it["entry"])
    d = struct.pack("<I", len(now))
    return d + b"".join(struct.pack("<II", *x) for x in zip(now, col)) + bytes(8 * (3 - len(now)))


def data(it, owned=False):
    r = ITEMS[it["entry"]]
    d = struct.pack("<III", it.get("slot", BAG_FIRST), r[3], 0)
    d += struct.pack("<5I", it["entry"], 0, r[C_CLASS], r[2], r[5])   # +0x3c class: 2..4 can be equipped
    d += struct.pack("<5I", it.get("count", 1), 0, 0, 0, owned and bound(it))
    d += struct.pack("<II", 0, 0)                 # u32, no enchantments
    d += sockets_data(it) + struct.pack("<I", 0)  # gem slots, field 11
    d += bytes(10 * 4) + struct.pack("<I", 0)     # 10 u32, expiry
    return d


# itemdisplayinfo: entry -> icon file (col 5); some items of the table have no icon in this client
ICONS = {r[0]: r[5] for r in tables.load("itemdisplayinfo")[1] if r[5]}


def has_icon(entry):
    return entry in ICONS


def name(entry):
    r = ITEMS.get(entry)
    return NAMES.get(r[C_NAME], f"item {entry}").rstrip("\x00") if r else f"item {entry}"


def kind_of(entry):
    """The bag an item goes to (libGame 0x5dd23c)."""
    return {GEM: GEM_KIND, PRISM: PRISM_KIND}.get(ITEMS[entry][C_CLASS], BAG_KIND) if entry in ITEMS else BAG_KIND


def _cells(row, c):
    first, field, start = row
    return range(first, first + c.get(field, start))


def bag_range(c, kind=BAG_KIND):
    return _cells(BAGS[kind], c)


def box_range(c, kind=BAG_KIND):
    return _cells(BOXES[kind], c)


def bag_slots(c):
    return len(bag_range(c))


def in_bag(c, slot):
    """In one of the bags the hero carries."""
    return any(slot in bag_range(c, k) for k in range(len(BAGS)))


def in_box(c, slot):
    return any(slot in box_range(c, k) for k in range(len(BOXES)))


def container(c, slot):
    """The cells of the bag or of the storage box that a position belongs to, None for the others."""
    return next((r for f in (bag_range, box_range) for k in range(len(BAGS)) for r in (f(c, k),) if slot in r), None)


def carried(c):
    """Bags and worn items: what is in the storage box can only be moved."""
    return [it for it in bag(c) if it["slot"] < BOX_FIRST or it["slot"] in WORN_PRISMS or in_bag(c, it["slot"])]


def save(c):
    characters.update(c["id"], bag=c.get("bag", []), next_item=c.get("next_item", 2))


def free_slot(c, entry=None):
    """The first free cell for an item (None: for any that goes in the normal bag)."""
    used = {it["slot"] for it in c.get("bag", [])}
    return next((i for i in bag_range(c, kind_of(entry)) if i not in used), None)


def free_slots(c, entry=None):
    used = {it["slot"] for it in c.get("bag", [])}
    return sum(i not in used for i in bag_range(c, kind_of(entry)))


def fits(c, entries, leaving=()):
    """Is there a cell for each of these items, with the `leaving` ones gone?"""
    need, gone = [kind_of(e) for e in entries], [kind_of(e) for e in leaving]
    return all(need.count(kind_of(e)) <= free_slots(c, e) + gone.count(kind_of(e)) for e in set(entries))


def stack_room(c, entry):
    """How many more pieces fit in the stacks already in the bag."""
    stack = ITEMS[entry][C_STACK] or 1
    return sum(max(0, stack - it.get("count", 1)) for it in bag(c) if it["entry"] == entry and in_bag(c, it["slot"]))


def receive(s, it):
    """An item of another player, as it is (stones, expiry...), in the first free cell."""
    c = s.hero
    it = {**it, "id": c.get("next_item", 2), "slot": free_slot(c, it["entry"])}
    c["next_item"] = it["id"] + 1
    c["bag"].append(it)
    send_item(s, it)
    save(c)
    quest_hook(s, it["entry"])


def send_item(s, it):
    s.send(0x94, struct.pack("<Q", guid(it)) + data(it, True))


def send_count(s, it):
    """New stack size: S->C 0x9e value update on the item guid (0x55b014 -> item vfunc +0x28),
    item field 3 = count."""
    s.send(0x9e, struct.pack("<QII", guid(it), 4, 1 << 3) + struct.pack("<I", it.get("count", 1)))


def refresh(s):
    """S->C 0x32c u8, u8 1 (0x55b614): the Bag window redraws (0x408b68) and the shop's Sell grid
    follows (event 0x18). Needed after items leave the bag (sell, sort)."""
    s.send(0x32c, bytes([1, 1]))


def remove_item(s, it):
    """S->C 0x9c (0x55492c) u64 item: for type 4 the client takes the item out of the hero's
    container (0x2ddc3c) and redraws (hero vfunc +0x3b8). 0x9d (remove object) ignores items."""
    s.send(0x9c, struct.pack("<Q", guid(it)))


def give(s, entry, count=1):
    """Puts count items in the bag (fills stacks first). False if they do not all fit: then none goes in."""
    c = s.hero
    bag(c)
    stack = ITEMS[entry][C_STACK] or 1
    if stack_room(c, entry) + free_slots(c, entry) * stack < count:
        return False
    for it in c["bag"]:
        if it["entry"] == entry and it.get("count", 1) < stack and in_bag(c, it["slot"]):
            add = min(count, stack - it.get("count", 1))
            it["count"] = it.get("count", 1) + add
            count -= add
            send_count(s, it)
            if not count:
                save(c)
                quest_hook(s, entry)
                return True
    while count > 0:
        slot = free_slot(c, entry)
        if slot is None:
            save(c)
            return False
        n = min(count, stack)
        it = {"id": c.get("next_item", 2), "entry": entry, "count": n, "slot": slot}
        if ITEMS[entry][C_DURATION]:
            it["until"] = time.time() + ITEMS[entry][C_DURATION]
        c["next_item"] = it["id"] + 1
        c["bag"].append(it)
        send_item(s, it)
        count -= n
    log(f"GS in the bag: {name(entry)} ({entry})")
    save(c)
    quest_hook(s, entry)
    return True


def quest_hook(s, entry, gained=True):
    """Quest counters follow the quest items in the bag (and some items start a quest)."""
    import quests
    if entry in quests.QUEST_ITEMS or (gained and entry in quests.START_ITEMS):
        q = quests.of(s)
        q.on_item(entry) if gained else q.update_items()


def has_pass(s):
    """A Teleport Pass (class 11) still valid in the bag; the expired ones go away."""
    ok = False
    for it in [x for x in bag(s.hero) if ITEMS[x["entry"]][C_CLASS] == PASS and in_bag(s.hero, x["slot"])]:
        if it.get("until", float("inf")) > time.time():
            ok = True
        else:
            log(f"GS {name(it['entry'])} expired")
            take(s, it)
    return ok


def take(s, it, n=None):
    """Removes n pieces (default all) of a given item of the hero."""
    c = s.hero
    n = it.get("count", 1) if n is None else n
    it["count"] = it.get("count", 1) - n
    if it["count"] > 0:
        send_count(s, it)
    else:
        remove_item(s, it)
        c["bag"].remove(it)
    save(c)
    quest_hook(s, it["entry"], gained=False)


def count_of(c, entry):
    return sum(it.get("count", 1) for it in bag(c) if it["entry"] == entry and in_bag(c, it["slot"]))


def bag(c):
    """Items the hero owns; a new hero gets the starter weapon."""
    if "bag" not in c:
        c["bag"] = [{"id": 1, "entry": STARTER_WEAPON, "count": 1, "slot": BAG_FIRST}]
        c["next_item"] = 2
    return [it for it in c["bag"] if it["entry"] in ITEMS]


def bag_block(c):
    """Bag part of the hero data (0x2c9e04): 8 u32 (cells of the four kinds of bag at hero+0x21e8, then of the four
    storage boxes: 0 until one is opened, or the client looks for items where there are none), then (0x2ddd60)
    u32 n + n x (u64 item guid, item data). The list stays empty: the items are sent with 0x94 (see
    send_bag). (S->C 0x311 u32 0, u32 container, u32 size also sets a size, with a "Bag Upgrade
    Successful" box: it is for buying more cells.)"""
    sizes = [len(bag_range(c, k)) for k in range(len(BAGS))]
    return struct.pack("<8I", *sizes, 0, 0, 0, 0, 0) + struct.pack("<I", 0)


def settle(c):
    """Heroes from before the gem bag existed have their gems in the normal bag (and box): each goes to its own while
    there is room. What does not fit stays where it is and works all the same."""
    moved = 0
    for ranges in (bag_range, box_range):
        used = {it["slot"] for it in c.get("bag", [])}
        for it in bag(c):
            kind = kind_of(it["entry"])
            if kind == BAG_KIND or it["slot"] not in ranges(c):
                continue
            slot = next((i for i in ranges(c, kind) if i not in used), None)
            if slot is not None:
                it["slot"] = slot
                used.add(slot)
                moved += 1
    if moved:
        log(f"GS {moved} gems and Manaprisms of {c.get('name')} put in their own bags")
        save(c)


def send_bag(s, c):
    """Each item is its own object: S->C 0x94 with an item guid (type 4) + item data puts it in the
    hero's bag (0x5546d0 -> 0x2ddb78 -> 0x2dd7dc). Those of the storage box go when it is opened."""
    for it in carried(c):
        s.send(0x94, struct.pack("<Q", guid(it)) + data(it, True))


def sort_key(it):
    """Bag order of the sort button: equipment, then usable items, materials, the rest; inside a
    group by quality (best first), then entry."""
    r = ITEMS.get(it["entry"])
    cls = r[C_CLASS] if r else 99
    group = {2: 0, 4: 0, 0: 1, 6: 2}.get(cls, 3)
    return (group, -(r[C_QUALITY] if r else 0), it["entry"], -it.get("count", 1))


def sort_bag(s):
    """C->S 0x32b (0x5934f8, u8 1) = the sort button of the Bag window. Partial stacks are merged
    (new counts with 0x9e, emptied stacks dropped with 0x321), then every item is moved to its cell
    with S->C 0x312 (the client swaps it with the item already there)."""
    n = sum(sort_cells(s, list(bag_range(s.hero, k))) for k in range(len(BAGS)))
    save(s.hero)
    refresh(s)
    log(f"GS bag sorted: {n} items")


def sort_cells(s, cells):
    c = s.hero
    inside = [it for it in bag(c) if it["slot"] in cells]
    for it in sorted(inside, key=sort_key):
        stack = ITEMS[it["entry"]][C_STACK] or 1
        for other in inside:
            if it.get("count", 1) >= stack or it.get("count", 1) <= 0:
                break
            if other is it or other["entry"] != it["entry"] or other.get("count", 1) <= 0 \
                    or bool(other.get("bound")) != bool(it.get("bound")):
                continue
            move = min(stack - it.get("count", 1), other.get("count", 1))
            it["count"] = it.get("count", 1) + move
            other["count"] = other.get("count", 1) - move
    for it in inside:
        if it.get("count", 1) <= 0:
            remove_item(s, it)
            c["bag"].remove(it)
    inside = sorted((it for it in inside if it.get("count", 1) > 0), key=sort_key)
    for it in inside:
        send_count(s, it)
    where = {it["slot"]: it for it in inside}
    for cell, it in zip(cells, inside):
        src = it["slot"]
        if src == cell:
            continue
        other = where.get(cell)
        s.send(0x312, struct.pack("<QII", guid(it), src, cell))
        it["slot"], where[cell] = cell, it
        if other is not None:
            other["slot"], where[src] = src, other
        else:
            where.pop(src, None)
    return len(inside)
