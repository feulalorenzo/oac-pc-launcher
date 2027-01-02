"""Loot of killed creatures and money (4.2.5 client). Same rules as the 1.3 server (legacy13/loot.py).

Packets (libGame 4.2.5; 1.3 numbers in brackets):
  S->C 0x303 LOOTABLE       u64 corpse, u32 state (0x558c1c -> creature +0x70c): with 1 the client shows the gold
                            sparkles on the dead creature (visual 22, "SHINNING OBJ"), 0 = nothing to take
  S->C 0x304 LOOT_RESPONSE  u64 corpse, u32 money, u8 n, n x (u64 item id, item data, u32 state)
                            (0x558680: item data as in items.data, its slot is the position; n <= 21, the client's
                            buffer). State (0x426484 -> entry +0x100): 0 free, 1 can be tapped but "Pick All" leaves it,
                            2 or more greyed out. "Pick All" (0x42580c) sends the money, then every entry with state 0
  C->S 0x301 LOOT_ITEM      u64 corpse, u32 position (0xffffffff = money / take all) (0x303)
  S->C 0x302 LOOT_REMOVED   u64 corpse, u32 position (0xffffffff = money), u64 player (0x55895c -> loot window
                            0x4270c0): the entry is taken; the window closes by itself after the last one
  (S->C 0x30b, u64 corpse, u32 position, u32 state, changes the state of an entry: 0x558cc4 -> 0x42874c)
In a group (group.py has the rules):
  S->C 0x309 DICE           u64 corpse, u32 position, u64 item id, item data (0x55be68, DlgLootDice)
  C->S 0x30a DICE_ANSWER    u64 corpse, u32 item data's slot (= position), u8 1 wants it / 0 no
  S->C 0x306 GIVE_TO        u64 corpse, u32 position, u8 n, n x (u64 player, str name) (0x5589c0)
  C->S 0x307 GIVE           u64 corpse, u32 position, u64 player (0x591d60)
  S->C 0x308 BAG_FULL       str name: "%s's bag is full"
  S->C 0x30c LOOT_LINE      u32 kind (0x558d54); item = u32 entry, u32 prefix, u32 count
       0 picked up: u64 player, item          1 money: u64 player, u32 copper
       2 passes / 3 wants it: str name, item  4 dice: u32 n, n x (str name, u32 points), str winner, item
       5 nobody wants it: item                6 leader too late: u8 n, n x item

The window of a corpse shows what is left on all those around it (TOGETHER metres), as if it were one: Loot.window knows which
corpse each position belongs to. The rules of a group are still those of each corpse. How far is our choice.
"""
import asyncio
import math
import os
import random
import struct

import combat
import creaturedb
import items
import lostbosses
import pets
import tables
from chat import pstr
from common import log

ALL = 0xffffffff
MONEY = 59           # hero field with the copper (top bar of the menu: verified in game)
CORPSE_LOOT_S = 60  # a corpse with loot stays this long
DICE_S = 60.0       # the client's dice window answers "no" by itself after 60 s (0x42bb98)
TOGETHER, WINDOW_MOST = 15.0, 21      # m; items in one window (more would overflow the client's buffer)
ASSIGN_S = 60.0     # leader allotment: then "Leader allotment timed out." and the dice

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
# little animals (creature_proto col 1 = 9: rabbits, squirrels, frogs...), training dummies and the level 1 fillers
# of kind 0 (Sea Snake, Coral Crab) leave nothing, except what a quest wants or what the database lists for them
_CREATURE_NAMES = {r[0]: str(r[-1]) for r in tables.load("String_Creature_en")[1]}
_DUMMIES = {r[0] for r in tables.load("creature_appearance")[1] if "Dummy" in _CREATURE_NAMES.get(r[1], "")}
NOTHING = {r[0] for r in tables.load("creature_proto")[1]
           if (r[1] == 9 or r[1] == 0 and (r[4] <= 1 or r[0] in _DUMMIES))
           and not (DB.get(r[0]) and (DB[r[0]]["coins"] or DB[r[0]]["drops"]))}


def one_of(own):
    return [(random.choices(own, [QUALITY_CHANCE.get(ITEMS[e][5], 0.001) for e in own])[0], 1)]


def db_roll(d, level, entry=None):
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
    if entry in lostbosses.OWN_LOOT and not out:      # a list of a boss's own pieces only: always one of them
        out = one_of([e for e in d["drops"] if e in ITEMS])
    if entry in creaturedb.BOSS_LOOT:                 # always something to wear, if its list has any (our estimate)
        gear = [e for e in d["drops"] if ITEMS[e][1] in (2, 4) and e not in pets.PET_ITEMS]
        if gear and not any(e in gear for e, _ in out):
            out = one_of(gear) + out[:MAX_DROPS - 1]
    if random.random() < 0.25:                        # healing potions, as before
        entry = max((e for lv, e in POTIONS if lv <= level), default=POTIONS[0][1])
        out.append((entry, 1))
    return money, out


def roll(level, test=False, entry=None):
    """Loot of a creature of the given level: (copper, [(entry, count)])."""
    if entry in NOTHING and not test:
        return 0, []
    d = DB.get(entry)
    if d is not None and not test and (d["coins"] or d["drops"]):
        return db_roll(d, level, entry)
    if test:
        pool = [r for r in EQUIP if abs(equip_level(r) - level) <= 2] or EQUIP
        return 20 * level, [(POTIONS[0][1], 2), (material_for(level), 1), (random.choice(pool)[0], 1)]
    if entry in creaturedb.COINS:
        money = random.randint(*creaturedb.COINS[entry])
    else:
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


def on_kill(who, cr, test=False):
    """Loot of a dead creature for the sessions `who` (the killer first, then its group): how long the
    corpse must stay, 0 without loot."""
    import group
    import quests
    m, its = roll(cr.level, test, getattr(cr, "entry", None))
    its = [(e, n) for e, n in its if e not in quests.QUEST_ITEMS]   # only while a quest needs them
    pet = pets.drop(who[0], cr)
    if pet:
        its.append((pet, 1))
    items_ = [{"entry": e, "count": n} for e, n in its]
    d = DB.get(getattr(cr, "entry", None))
    luck = {}
    for x in who:
        for e, n in quests.of(x).extra_loot(cr, luck):         # each one finds the quest items it needs
            items_.append({"entry": e, "count": n, "for": x.hero["id"]})
        for e in (d["given"] if d else []):
            if e in ITEMS and items.give(x, e, 1):        # "Given on kill": straight into the bag
                log(f"GS given on kill: {items.name(e)}")
    if not m and not items_:
        return 0
    lt = {"corpse": cr.guid, "money": m, "items": items_, "who": list(who), "map": cr.map, "pos": tuple(cr.pos)}
    for x in who:
        of(x).corpses[cr.guid] = lt
    log(f"GS loot on {cr.guid:#x}: {m} copper, {[items.name(i['entry']) for i in items_]}")
    stay = CORPSE_LOOT_S
    g = group.of(who[0])
    if g is not None and len(who) > 1 and g.rule != group.FREE:
        shared = [i for i, it in enumerate(items_)
                  if "for" not in it and ITEMS[it["entry"]][5] >= g.quality]
        boss = next((x for x in who if x.hero["id"] == g.leader), None)
        if shared and g.rule == group.LEADER and boss is not None:
            for i in shared:
                items_[i]["leader"] = g.leader
            asyncio.get_running_loop().call_later(ASSIGN_S, leader_late, lt)
            stay = ASSIGN_S + DICE_S + CORPSE_LOOT_S
        elif shared:
            for i in shared:
                Dice(lt, i)
            stay = DICE_S + CORPSE_LOOT_S
    show_state(lt)
    return stay


def visible(lt, s):
    """[(position, item)] that `s` finds in the window: not other people's quest items, not what is
    being rolled for."""
    return [(i, it) for i, it in enumerate(lt["items"])
            if it and not it.get("dice") and it.get("for", s.hero["id"]) == s.hero["id"]]


def viewers(lt):
    return [x for x in lt["who"] if getattr(x, "hero", None) is not None
            and of(x).corpses.get(lt["corpse"]) is lt]


def show_state(lt):
    """The corpse sparkles for those who have something to take."""
    for x in viewers(lt):
        x.send(0x303, struct.pack("<QI", lt["corpse"], bool(lt["money"] or visible(lt, x))))


def tell(lt, payload, but=None):
    """A loot line (S->C 0x30c) to everybody who shares the corpse."""
    if len(lt["who"]) > 1:
        for x in viewers(lt):
            if x is not but:
                x.send(0x30c, payload)


def line(kind, name, it):
    return struct.pack("<I", kind) + pstr(name) + struct.pack("<III", it["entry"], 0, it["count"])


# ---------------------------------------------------------------------- the rules of a group
DICE = {}                # (corpse, position, its loot: two teams can have the same corpse, each in its dungeon) -> Dice


class Dice:
    """Team allotment: everybody says whether it wants the item, the highest number gets it."""

    def __init__(self, lt, i):
        self.lt, self.i, self.it = lt, i, lt["items"][i]
        self.it["dice"] = True
        self.points = {x.hero["id"]: None for x in viewers(lt)}       # None: no answer yet, 0: no
        self.names = {x.hero["id"]: x.hero["name"] for x in viewers(lt)}
        DICE[lt["corpse"], i, id(lt)] = self
        fake = {"id": 0x8000 + i, "entry": self.it["entry"], "count": self.it["count"], "slot": i}
        for x in viewers(lt):
            x.send(0x309, struct.pack("<QIQ", lt["corpse"], i, items.guid(fake)) + items.data(fake))
        self.timer = asyncio.get_running_loop().call_later(DICE_S + 2, self.end)

    def answer(self, s, wants):
        cid = s.hero["id"]
        if self.points.get(cid, 0) is not None:
            return
        self.points[cid] = random.randint(1, 100) if wants else 0
        tell(self.lt, line(3 if wants else 2, s.hero["name"], self.it))
        if None not in self.points.values():
            self.end()

    def end(self):
        if DICE.pop((self.lt["corpse"], self.i, id(self.lt)), None) is None:
            return
        self.timer.cancel()
        del self.it["dice"]
        rolled = {c: n for c, n in self.points.items() if n}
        lt, it = self.lt, self.it
        best = [c for c, n in rolled.items() if n == max(rolled.values())]
        win = random.choice(best) if best else None
        x = next((x for x in lt["who"] if getattr(x, "hero", None) and x.hero["id"] == win), None)
        if x is None:
            tell(lt, struct.pack("<IIII", 5, it["entry"], 0, it["count"]))       # nobody: free for all
        else:
            tell(lt, struct.pack("<II", 4, len(rolled))
                 + b"".join(pstr(self.names[c]) + struct.pack("<I", n) for c, n in rolled.items())
                 + line(4, self.names[win], it)[4:])
            hand_over(lt, self.i, x)
        log(f"GS dice for {items.name(it['entry'])}: {rolled} -> {self.names.get(win)}")
        show_state(lt)


def collected(s, it):
    """Events of the Event Book about collecting something."""
    import events
    for kind, goods in events.GOODS.items():
        if it["entry"] in goods:
            events.add(s, kind, it["count"], it["entry"])


def hand_over(lt, i, x):
    """The item goes to `x`, or stays on the corpse for everybody if its bag is full."""
    it = lt["items"][i]
    it.pop("leader", None)
    if items.give(x, it["entry"], it["count"]):
        lt["items"][i] = None
        collected(x, it)
        for y in viewers(lt):
            of(y).removed(lt, i, x.hero_guid)
        return True
    for y in viewers(lt):
        y.send(0x308, pstr(x.hero["name"]))
    return False


def leader_late(lt):
    """The leader has not given the items in time: the dice decide."""
    left = [i for i, it in enumerate(lt["items"]) if it and it.get("leader")]
    if not left or not viewers(lt):
        return
    tell(lt, struct.pack("<IB", 6, len(left))
         + b"".join(struct.pack("<III", lt["items"][i]["entry"], 0, lt["items"][i]["count"]) for i in left))
    for i in left:
        del lt["items"][i]["leader"]
        Dice(lt, i)
    show_state(lt)


def on_dice(s, p):
    corpse, i, wants = struct.unpack_from("<QIB", p)
    d = next((d for k, d in DICE.items() if k[:2] == (corpse, i) and s.hero["id"] in d.points), None)
    if d is not None:
        d.answer(s, wants)


def on_assign(s, p):
    """The leader gives an item: u64 corpse, u32 position, u64 player."""
    corpse, i, to = struct.unpack_from("<QIQ", p)
    lt, i = of(s).find(corpse, i)
    it = lt["items"][i] if lt and i < len(lt["items"]) else None
    x = next((x for x in viewers(lt) if x.hero_guid == to), None) if lt else None
    if not it or it.get("leader") != s.hero["id"] or x is None:
        return
    if hand_over(lt, i, x):
        tell(lt, struct.pack("<IQIII", 0, to, it["entry"], 0, it["count"]))
        log(f"GS {s.hero['name']} gives {items.name(it['entry'])} to {x.hero['name']}")
    show_state(lt)
    of(s).open(corpse)


def left(s):
    """`s` leaves the group or the world: no answer to the dice it had."""
    if getattr(s, "hero", None) is None:
        return
    for d in list(DICE.values()):
        if s.hero["id"] in d.points:
            d.answer(s, False)


class Loot:
    def __init__(self, s):
        self.s = s
        self.corpses = {}     # guid -> {"money", "items": [ {entry, count...} | None ], "who"}, shared
        self.window = None    # (corpse tapped, the loot of the corpses in it, [(loot, position there)])

    def forget(self, guid):
        self.corpses.pop(guid, None)

    def gather(self, corpse):
        """The window of this corpse: what its neighbours have goes into it too."""
        main = self.corpses.get(corpse)
        if main is None and self.window is not None and self.window[0] == corpse:
            main = self.window[1][0]              # emptied, with the others still full
        if main is None:
            self.window = None
            return
        x, y, z = main["pos"]

        def far(lt):
            return math.dist(lt["pos"], (x, y, z))
        lts = [main] + sorted((lt for lt in self.corpses.values() if lt is not main and lt["map"] == main["map"]
                               and far(lt) <= TOGETHER and (lt["money"] or visible(lt, self.s))), key=far)
        self.window = corpse, lts, [(lt, i) for lt in lts for i, _ in visible(lt, self.s)][:WINDOW_MOST]

    def find(self, corpse, k):
        """(loot, position there) of the position k of a window."""
        if self.window is not None and self.window[0] == corpse:
            return self.window[2][k] if k < len(self.window[2]) else (None, k)
        return self.corpses.get(corpse), k

    def removed(self, lt, i, by):
        """Somebody took something from a corpse this hero shares: it goes from the window, whichever corpse that is of."""
        corpse = lt["corpse"]
        if self.window is not None and any(x is lt for x in self.window[1]):
            corpse, lts, places = self.window
            if i == ALL:
                if any(x["money"] for x in lts):
                    return
            else:
                i = next((k for k, (x, j) in enumerate(places) if x is lt and j == i), None)
                if i is None:
                    return
        self.s.send(0x302, struct.pack("<QIQ", corpse, i, by))

    def response(self, corpse):
        self.gather(corpse)
        if self.window is None:
            return struct.pack("<QIB", corpse, 0, 0)
        _, lts, places = self.window
        d = struct.pack("<QIB", corpse, sum(lt["money"] for lt in lts), len(places))
        for k, (lt, i) in enumerate(places):
            it = lt["items"][i]
            fake = {"id": 0x8000 + k, "entry": it["entry"], "count": it["count"], "slot": k}
            d += struct.pack("<Q", items.guid(fake)) + items.data(fake) + struct.pack("<I", bool(it.get("leader")))
        return d

    def open(self, corpse):
        log(f"GS loot window for {corpse:#x}")
        self.s.send(0x304, self.response(corpse))

    def take_money(self, lt):
        """The coins, in equal parts for those who share the corpse."""
        import achievements
        who, total = viewers(lt), lt["money"]
        lt["money"] = 0
        part, rest = divmod(total, len(who))
        for x in who:
            n = part + (rest if x is self.s else 0)
            if n:
                give_money(x, n)
                achievements.on_money(x, n)
                if len(who) > 1:
                    x.send(0x30c, struct.pack("<IQI", 1, x.hero_guid, n))
            of(x).removed(lt, ALL, self.s.hero_guid)
        log(f"GS money looted: {total} for {len(who)} (total {money(self.s.hero)})")

    def take(self, corpse, idx):
        """idx: a position of the window, or ALL."""
        if self.window is None or self.window[0] != corpse:
            self.gather(corpse)
        if self.window is None:
            return
        if idx != ALL:
            lt, i = self.find(corpse, idx)
            if lt is not None:
                self.take_from(lt, i)
            return
        for lt in list(self.window[1]):
            self.take_from(lt, ALL)

    def take_from(self, lt, idx):
        if self not in [of(x) for x in viewers(lt)]:
            return                                # the corpse is gone
        if idx == ALL and lt["money"]:
            self.take_money(lt)
        for i, it in visible(lt, self.s):
            if idx not in (ALL, i):
                continue
            if it.get("leader"):
                self.ask_leader(lt, i, it, idx != ALL)
            elif items.give(self.s, it["entry"], it["count"]):
                lt["items"][i] = None
                collected(self.s, it)
                for x in viewers(lt):
                    of(x).removed(lt, i, self.s.hero_guid)
                if "for" in it:
                    self.share(lt, it["entry"])
                else:
                    tell(lt, struct.pack("<IQIII", 0, self.s.hero_guid, it["entry"], 0, it["count"]), self.s)
        if any(it and it.get("leader") for it in lt["items"]) and idx != ALL:
            return                        # the window stays as it is under the leader's list
        show_state(lt)
        if not lt["money"] and not any(lt["items"]):
            for x in viewers(lt):
                of(x).corpses.pop(lt["corpse"], None)

    def share(self, lt, entry):
        """A quest item has been taken from the corpse: the others of the group who need it get theirs with it."""
        for i, it in enumerate(lt["items"]):
            x = next((x for x in viewers(lt) if it and it["entry"] == entry and x.hero["id"] == it.get("for")), None)
            if x is not None and x is not self.s and items.give(x, entry, it["count"]):
                lt["items"][i] = None
                collected(x, it)
                of(x).removed(lt, i, x.hero_guid)

    def ask_leader(self, lt, i, it, tapped):
        """Leader allotment: S->C 0x306 opens the list of who can get the item."""
        import group
        if it["leader"] != self.s.hero["id"]:
            if tapped:
                group.error(self.s, group.NOT_LEADER)
            return
        if tapped:
            who = viewers(lt)
            corpse, k = lt["corpse"], i
            if self.window is not None and (lt, i) in self.window[2]:
                corpse, k = self.window[0], self.window[2].index((lt, i))
            self.s.send(0x306, struct.pack("<QIB", corpse, k, len(who))
                        + b"".join(struct.pack("<Q", x.hero_guid) + pstr(x.hero["name"]) for x in who))


def of(s):
    if getattr(s, "loot", None) is None:
        s.loot = Loot(s)
    return s.loot
