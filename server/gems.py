"""Gems and Manaprisms: opening the gem slots of the equipment, embedding, removing, combining.

ORIGINAL, from the client (libGame) and its tables:
  the slots of each kind of equipment and their colours (items.sockets), the prices of opening and removing, the
  chances of combining and what runes add to them (item_synthetic_initrate, item_synthetic_cost), the places where it is
  done (NPCs with the gem window: the Gem House of Greenmont and Polynia Island; Rita P. Stone for the Manaprisms),
  what fails takes 3 of the 5 Manaprisms (text 0xc15), a one-handed weapon in the off hand has no use of its gems
  (0x844), one Unique Equipped (Legendary) gem for each piece of equipment (0x829), and the same one only once on the
  hero (0x80d). Opening a slot or embedding binds the equipment.
OUR GUESS: gems that fail to combine leave 1 of the 3 (a player's guide only says "you are left with lesser gems").

Packets (u32 fields; position = of an item of the hero, slot = 1..3):
  C->S 0xa79 position, slot              open    -> 0xa7d 1, position, slot
  C->S 0xa7a position, slot, gem's pos.  embed   -> 0xa7e 4, position, slot, gem; 0x11 a second Legendary one
  C->S 0xa7b position, slot              remove  -> 0xa7f 10, position, slot; 9 the bag is full
  C->S 0xa7c gem's position, runes 0..3  combine -> 0xa80 14 done, 16 failed, 12 not enough gems, 15 not enough runes
  C->S 0xb79 position, runes 0..3        combine Manaprisms -> 0xb7a 0, item; 1 failed, 3 not enough runes
  S->C 0xb7b str hero, u32 item          "%s successfully created the %s."
  C->S 0x45b u32 quest -> 0x45c u32 quest, u8 done: Rita's window opens only after her quest (1943)
Manaprisms are worn like equipment, with 0x319 (equipment.py) to and from the positions items.WORN_PRISMS.
"""
import math
import random
import struct

import items
import tables
from common import log

OPEN_COPPER = 1500000                   # the first slot; then Drilling Cones (0x117cb48)
CONES = (0, 1, 3)
CONE, PLIERS = 10078, 10079
REMOVE = (1, 3, 5, 10, 20, 25, 30)      # Removal Pliers by level of the gem (0x117cb54)
PRISM_REMOVE = 15                       # pliers for a Manaprism (0x4448ac)
GEMS, GEMS_LEFT = 3, 1
PRISMS, PRISMS_LEFT = 5, 2
PRISM_LEVEL = 10
# by level of the gems: chance %, then what each more step of runes adds and costs (0x117cb20, 0x117ca30, 0x117caa8)
GEM_CHANCE = {1: 80, 2: 40, 3: 40, 4: 1}
GEM_BOOST = {1: ((5, 1), (5, 1), (10, 2)), 2: ((5, 2), (10, 3), (15, 5)), 3: ((5, 3), (5, 9), (10, 14)),
             4: ((5, 5), (10, 14), (15, 29))}
PRISM_CHANCE = {r[2]: r[3] for r in tables.load("item_synthetic_initrate")[1] if r[1] == items.PRISM}
PRISM_BOOST = {}
for _r in sorted(tables.load("item_synthetic_cost")[1]):
    if _r[1] == items.PRISM:
        PRISM_BOOST.setdefault(_r[2], []).append((_r[4], _r[5]))
GEM_NPC = 0x80000000                    # creature_proto col 44
PRISM_NPC = 16                          # creature_proto col 74
C_FLAGS, C_FLAGS2 = 44, 74
REACH = 15.0                            # m from the NPC
C_UNIQUE = 23                           # items: "Unique Equipped"
OFF_HAND, ONE_HAND = 14, 11             # position and slot type
ALREADY_WORN = 0x602c                   # S->C 0x31a: "You have already equipped an item embedded with this gem type"
OPENED, EMBEDDED, ONE_LEGENDARY, NO_ROOM, REMOVED = 1, 4, 0x11, 9, 10
ERROR = 2
FEW_GEMS, DONE, NO_RUNES, FAILED = 12, 14, 15, 16
PRISM_DONE, PRISM_FAILED, PRISM_NO_RUNES = 0, 1, 3
ANNOUNCED = 5                           # a Manaprism of this level is told to everybody

PROTO = {r[0]: (r[C_FLAGS], r[C_FLAGS2]) for r in tables.load("creature_proto")[1]}


def at(c, pos):
    return next((it for it in items.bag(c) if it["slot"] == pos), None)


def is_gem(entry):
    return entry in items.ITEMS and items.ITEMS[entry][items.C_CLASS] == items.GEM


def inside(it):
    """The gems embedded in an item."""
    return [g for g in items.sockets(it) if is_gem(g)]


def working(c):
    """The gems of the worn equipment that count."""
    out = []
    for it in items.bag(c):
        if it["slot"] < items.BAG_FIRST and "gems" in it \
                and not (it["slot"] == OFF_HAND and items.ITEMS[it["entry"]][items.C_SLOT] == ONE_HAND):
            out += inside(it)
    return out


def rows(c):
    """The rows (items.tbl) of the gems and Manaprisms that add to the hero's attributes."""
    return [items.ITEMS[g] for g in working(c)] \
        + [items.ITEMS[it["entry"]] for it in items.bag(c) if it["slot"] in items.WORN_PRISMS]


def unique(entry):
    return bool(items.ITEMS[entry][C_UNIQUE])


def worn_elsewhere(c, gem, but):
    """Is this Unique Equipped gem on another worn item? but: positions not to look at."""
    return unique(gem) and any(gem in inside(x) for x in items.bag(c)
                               if x["slot"] < items.BAG_FIRST and x["slot"] not in but)


def twice(c, it, dst):
    """Would wearing `it` at dst put a Unique Equipped gem on the hero twice?"""
    return any(worn_elsewhere(c, g, (dst, it["slot"])) for g in inside(it))


def near(s, col, flag):
    x, _, z = s.hero.get("pos", (0, 0, 0))
    return any(PROTO.get(cr.entry, (0, 0))[col] & flag and math.hypot(cr.pos[0] - x, cr.pos[2] - z) <= REACH
               for cr in s.creatures.values())


def at_gem_house(s):
    return near(s, 0, GEM_NPC)


def changed(s, it):
    """An item has other gems: if it is worn the hero's attributes change."""
    items.bind(s, it, always=True)
    items.save(s.hero)
    if it["slot"] < items.BAG_FIRST:
        import gs
        gs.on_gear_change(s)


def say(s, text):
    import chat
    chat.system(s, text)


def pay(s, entry, n):
    """n pieces of an item of the bags; False if they are not enough."""
    c = s.hero
    if items.count_of(c, entry) < n:
        return False
    for it in sorted((x for x in items.bag(c) if x["entry"] == entry and items.in_bag(c, x["slot"])),
                     key=lambda x: x.get("count", 1)):
        k = min(n, it.get("count", 1))
        if k:
            items.take(s, it, k)
        n -= k
    return True


def target(s, p):
    """(item, its gem slots, index) of a request, None if there is no such slot."""
    pos, n = struct.unpack_from("<II", p)
    it = at(s.hero, pos)
    if it is None or not (pos < items.BAG_FIRST or items.in_bag(s.hero, pos)) or not at_gem_house(s):
        return None
    now = items.sockets(it)
    return (it, now, n - 1) if 1 <= n <= len(now) else None


# ---------------------------------------------------------------------- gem slots
def on_open(s, p):
    t = target(s, p)
    ok = t is not None and t[1][t[2]] == items.LOCKED
    if ok:
        it, now, i = t
        n = len(now) - now.count(items.LOCKED)
        if n == 0:
            import currency
            ok = currency.get(s.hero, currency.COPPER) >= OPEN_COPPER
            if ok:
                currency.give(s, currency.COPPER, -OPEN_COPPER, "gem slot")
        else:
            ok = pay(s, CONE, CONES[n])
    if not ok:
        log("GS gems: slot not opened")
        s.send(0xa7d, struct.pack("<I", ERROR))
        return
    now[i] = items.EMPTY
    it["gems"] = now
    s.send(0xa7d, struct.pack("<III", OPENED, it["slot"], i + 1))
    log(f"GS gems: slot {i + 1} of {items.name(it['entry'])} open")
    changed(s, it)


def on_embed(s, p):
    t, gem = target(s, p), at(s.hero, struct.unpack_from("<I", p, 8)[0])
    error = ERROR
    if t is not None and gem is not None and is_gem(gem["entry"]) and items.in_bag(s.hero, gem["slot"]):
        it, now, i = t
        e = gem["entry"]
        if now[i] == items.EMPTY and items.ITEMS[e][items.C_GEM_COLOUR] == items.colours(it["entry"])[i]:
            if unique(e) and any(unique(g) for g in inside(it)):
                error = ONE_LEGENDARY
            elif it["slot"] < items.BAG_FIRST and worn_elsewhere(s.hero, e, (it["slot"],)):
                say(s, "You have already equipped an item embedded with this gem type.")
            else:
                error = None
    if error is not None:
        log(f"GS gems: not embedded ({error})")
        s.send(0xa7e, struct.pack("<I", error))
        return
    now[i] = e
    it["gems"] = now
    items.take(s, gem, 1)
    s.send(0xa7e, struct.pack("<4I", EMBEDDED, it["slot"], i + 1, e))
    log(f"GS gems: {items.name(e)} in slot {i + 1} of {items.name(it['entry'])}")
    changed(s, it)


def on_remove(s, p):
    t, error = target(s, p), ERROR
    if t is not None and is_gem(t[1][t[2]]):
        it, now, i = t
        e = now[i]
        level = max(1, min(items.ITEMS[e][items.C_GEM_LEVEL], len(REMOVE)))
        if items.free_slot(s.hero, e) is None:
            error = NO_ROOM
        elif pay(s, PLIERS, REMOVE[level - 1]):
            error = None
    if error is not None:
        log(f"GS gems: not removed ({error})")
        s.send(0xa7f, struct.pack("<I", error))
        return
    now[i] = items.EMPTY
    it["gems"] = now
    items.receive(s, {"entry": e, "count": 1, "bound": 1})
    s.send(0xa7f, struct.pack("<III", REMOVED, it["slot"], i + 1))
    log(f"GS gems: {items.name(e)} out of slot {i + 1} of {items.name(it['entry'])}")
    changed(s, it)


# ---------------------------------------------------------------------- combining
def odds(chances, boosts, level, runes):
    """(chance %, price in runes) with that many steps of runes."""
    steps = boosts.get(level, ())[:runes]
    return min(100, chances[level] + sum(x[0] for x in steps)), sum(x[1] for x in steps)


def combine(s, p, cls, chances, boosts, need, left):
    """(result, item made or that was tried): None = cannot be combined, "few", "runes", False = failed, True."""
    import currency
    pos, runes = struct.unpack_from("<II", p)
    it = at(s.hero, pos)
    if it is None or not items.in_bag(s.hero, pos):
        return None, 0
    r = items.ITEMS[it["entry"]]
    made, level = r[items.C_COMBINED], r[items.C_GEM_LEVEL]
    if r[items.C_CLASS] != cls or made not in items.ITEMS or not chances.get(level) or runes > 3:
        return None, 0
    if items.count_of(s.hero, it["entry"]) < need:
        return "few", made
    chance, price = odds(chances, boosts, level, runes)
    if currency.get(s.hero, currency.RUNES) < price:
        return "runes", made
    won = random.randrange(100) < chance
    if won and not items.fits(s.hero, [made]) and not items.stack_room(s.hero, made) \
            and items.count_of(s.hero, it["entry"]) > need:
        say(s, "Your bag is full.")
        return None, 0
    if price:
        currency.give(s, currency.RUNES, -price, "combining")
    pay(s, it["entry"], need if won else need - left)
    if won:
        items.give(s, made)
    log(f"GS combining {need} {items.name(it['entry'])}: {chance}%, {'done' if won else 'failed'}")
    import daily
    daily.count(s, daily.GEMS if cls == items.GEM else daily.PRISMS)
    return won, made


def on_combine(s, p):
    won, _ = combine(s, p, items.GEM, GEM_CHANCE, GEM_BOOST, GEMS, GEMS_LEFT) if at_gem_house(s) else (None, 0)
    s.send(0xa80, struct.pack("<I", {True: DONE, False: FAILED, "runes": NO_RUNES}.get(won, FEW_GEMS)))


def on_combine_prisms(s, p):
    won, made = combine(s, p, items.PRISM, PRISM_CHANCE, PRISM_BOOST, PRISMS, PRISMS_LEFT) \
        if near(s, 1, PRISM_NPC) else (None, 0)
    if won is not True:
        s.send(0xb7a, struct.pack("<I", PRISM_NO_RUNES if won == "runes" else PRISM_FAILED))
        return
    s.send(0xb7a, struct.pack("<II", PRISM_DONE, made))
    if items.ITEMS[made][items.C_GEM_LEVEL] >= ANNOUNCED:
        import chat
        for x in list(chat.ONLINE.values()):
            x.send(0xb7b, chat.pstr(s.hero["name"]) + struct.pack("<I", made))


def on_quest_check(s, p):
    import quests
    q = struct.unpack_from("<I", p)[0]
    s.send(0x45c, struct.pack("<IB", q, q in quests.of(s).done()))


# ---------------------------------------------------------------------- the two embedded Manaprisms
def on_prism(s, it, pos):
    """0x319 of the Manaprism window: from the bag to one of its two places, or out of it (15 Removal Pliers)."""
    c, src, e = s.hero, it["slot"], it["entry"]
    if src in items.WORN_PRISMS:
        if items.free_slot(c, e) is None and not items.stack_room(c, e):
            return say(s, "Your Manaprism Bag is full.")
        if not pay(s, PLIERS, PRISM_REMOVE):
            return log("GS Manaprism: not enough Removal Pliers")
        items.take(s, it)
        items.give(s, e)
        log(f"GS Manaprism out: {items.name(e)}")
    else:
        # items col 11: 27 = Core, 28 = Auxiliary
        if pos not in items.WORN_PRISMS or items.ITEMS[e][items.C_CLASS] != items.PRISM \
                or items.ITEMS[e][items.C_SLOT] != 27 + items.WORN_PRISMS.index(pos) or not items.in_bag(c, src) \
                or c.get("level", 1) < PRISM_LEVEL or at(c, pos) is not None:
            return log(f"GS Manaprism: {items.name(e)} cannot go to {pos}")
        if it.get("count", 1) > 1:
            items.take(s, it, 1)
            one = {**it, "id": c.get("next_item", 2), "count": 1, "slot": pos}
            c["next_item"] = one["id"] + 1
            c["bag"].append(one)
            items.send_item(s, one)
        else:
            s.send(0x312, struct.pack("<QII", items.guid(it), src, pos))
            it["slot"] = pos
        log(f"GS Manaprism embedded: {items.name(e)}")
    items.save(c)
    import gs
    gs.on_gear_change(s)


HANDLERS = ((0xa79, on_open, 8), (0xa7a, on_embed, 12), (0xa7b, on_remove, 8), (0xa7c, on_combine, 8),
            (0xb79, on_combine_prisms, 8), (0x45b, on_quest_check, 4))
