"""Quests and NPCs (client 4.2.5), tables quests, creature_quest_starter, creature_quest_finisher.

Packets (libGame 4.2.5; the 1.3 number in brackets):
  C->S 0x443 QUEST_STATUS   u64 creature: the client asks for the icon over its head (0x500)
  C->S 0x138 (attack) on a friendly NPC: the server opens the dialog
  S->C 0x455 QUEST_GET_QUEST  dialog window (0x555ddc -> 0x2f63a4), like 0x50b in 1.3: u64 npc,
        u32 quest, u32, u32, u32 kind; kinds 4..8: u32 x 3 text ids (4 adds a u32 text and
        a u32 0: without it the client takes the id of the first fixed reward for the number of rewards and crashes);
        then 24 u32, u32 money, 4 item lists (u32 n + n x (u64, item data))
  C->S 0x446 QUEST_ACCEPT     u64 npc, u32 quest (Accept button) (0x502)
  S->C 0x456 QUEST_ACCEPT     (0x2f6f8c) u32 quest, u32 place in the log (0-11), log entry
        (0x331640, as in 1.3), u32 n, u64 npc, n x (u32, u32) (0x50c)
  S->C 0x455 kinds 9..12 (reward): u32 title, u32 text, u32, then the same tail as the offer
  S->C 0x458 QUEST_COMPLETE   (0x2f72e4) u32 quest, u32 n, u64 npc, n x (u32, u32) (0x50e)
  S->C 0x44c QUEST_UPDATE_KILL u32 quest, u32 objective, u32 count (0x332094 -> entry +0x10 + i*4) (0x512)
  S->C 0x454 QUEST_STATUS   u8 n, n x (u64 creature, u32 state) (0x555cdc -> vtable+0x318 = 0x2fef5c,
        state at +0x12c; icons 0x2fe82c): 1/2 level too low, 4 in progress, 5 available special,
        6 green, 7 normal, 8 red; 9 to hand in special, 10 green, 11 normal, 12 red (0x50a)
  S->C 0x44d QUEST_UPDATE_LOOT u32 quest, u32 objective, u32 count, u8 (entry +0x20) (0x513)
  S->C 0x44f QUEST_CAN_FINISH u32 quest (0x3321ac: entry +0xa = 1, sound 0x34) (0x515)
  S->C 0x44b QUEST_DROP       u32 place in the log (0x2d6ecc: 0..11), u32 quest (0x5560e4) (0x511)
  S->C 0x450 / 0x451          u32 kind 0x12, u32 proto: ground object useful / no longer useful to the quests
                              (0x2d7c6c / 0x2d7da0) (0x516 / 0x517); with kind 0x40a the proto of a creature:
                              the client draws a light blue ring, pulsing, under all of them (0x2c49dc, 0x2de904)
  C->S 0x444 GET_QUESTS       u64 npc: the client sends it by itself after Accept (0x2f722c) and after the
                              hand-in (0x2f7520): the answer is the NPC's next quest, if there is one (0x501)
  C->S 0x447 FINISH           u64 npc, u32 quest, u32 chosen reward (0x2f61b0) (0x503)
  C->S 0x448 DROP             u32, u32 (place and quest, from the quest window 0x64784c / 0x649248) (0x504)
The columns of quests.tbl are those of 1.3 (4 minimum level, 8 classes, 16 next, 122 previous),
except the objectives: place i of the log (0..3) has the creatures 43+4i..46+4i (up to 4
alternatives) with the number of kills in 63+i, and the item 35+i with its quantity in 39+i. If a
place has both creatures and an item, the creatures are those that drop the item (e.g. 1401: 10
x item 11124 from creature 4976, kills required 0). Rewards: 75..80 to choose from (quantities
81..86), 87..90 fixed (91..94), 108 copper, 109 experience. Checked against the wiki (Bear Meat 585:
6 Bear Meat, 65 silver; Clear the Graveyard 599: 1 Anhil + 6 + 6, one of 3 armours, 87 silver).

The other objectives (client: the same counter as the kills, S->C 0x44c):
  17, 18        item handed over with the quest and how many (127, 128: a second one)
  19..22, 23    zones of the four objectives, zone of the hand-in
  59+i          ground object to use, 63+i times
  67+i          ability to use 63+i times: a first lesson, or the use of the item handed over
  117+i         number of "events" (talk to somebody, reach a place, an escort...): the original scripts are lost,
                targets() reads what to do from names, zones and texts, questdata.py has the exceptions
  121, 122..125 text with quests one of which must be done; quests that must all be done
Ground objects too can give and close quests (staticobject_quest_starter / _finisher).
"""
import asyncio
import math
import random
import re
import struct
import time

import characters
import items
import questdata
import tables
from common import game_day, log

STATUS_DAILY, STATUS_DAILY_DONE = 5, 9          # the "special" icons
STATUS_NONE, STATUS_LOW_LEVEL, STATUS_INCOMPLETE, STATUS_AVAILABLE, STATUS_FINISHED = 0, 1, 4, 7, 11
DIALOG_INCOMPLETE, DIALOG_OFFER, DIALOG_REWARD = 4, 7, 11

C_MIN_LEVEL, C_LEVEL, C_RACES, C_CLASSES, C_NEXT, C_PREV = 4, 5, 7, 8, 16, 122
C_TITLE, C_OFFER, C_OBJECTIVE, C_LOG, C_DONE_TEXT, C_INCOMPLETE_TEXT = 24, 25, 26, 27, 28, 29
C_ZONE = 19
C_OBJ_NAMES = 31
C_ITEMS, C_ITEM_COUNTS = 35, 39
C_KILLS, C_KILL_COUNTS = 43, 63
C_GIVEN, C_GIVEN2, C_OBJECTS, C_SPELLS, C_EVENTS = 17, 127, 59, 67, 117
C_ANY_PREV = 121
C_CHOICE, C_CHOICE_COUNTS, C_FIXED, C_FIXED_COUNTS = 75, 81, 87, 91
C_MONEY, C_XP = 108, 109
C_REPEAT = 14               # bits: 2 daily, 4 repeatable; 8 and 32 are on quests of the festivals
DAILY, REPEATABLE = 2, 4
NO_CHOICE = 0xffffffff
OBJECT_TYPE, CREATURE_TYPE = 0x12, 0x40a
DROP_CHANCE = 0.6           # chance that a source creature leaves a needed quest item (our guess: neither the wiki nor the client tables give one)
HAND_IN_ZONE = 1000000      # ids of the zones that are not in the table
ZONE_MARGIN = 15.0          # metres past the objective zone where monsters still count
USE_RANGE = 8.0             # metres from a ground object to pick it up
REACH_MARGIN = 4.0          # metres past a zone that has to be reached
MARK_RANGE = 12.0           # metres from who an item is used on
COME_BACK_S = 17            # after its corpse has gone
FOE_SECONDS = 120           # a challenged character comes back if nobody is fighting it after this time

QUESTS = {r[0]: r for r in tables.load("quests")[1]}
STARTERS, FINISHERS, OBJECT_STARTERS, OBJECT_FINISHERS = {}, {}, {}, {}


def _links(out, table, more=()):
    for who, q, *_ in [*tables.load(table)[1], *more]:
        who = questdata.SAME_NPC.get(who, who) if table.startswith("creature") else who
        if q in QUESTS and q not in out.setdefault(who, []):
            out[who].append(q)


_links(STARTERS, "creature_quest_starter", questdata.GIVERS)
_links(FINISHERS, "creature_quest_finisher", questdata.CLOSERS)
_links(OBJECT_STARTERS, "staticobject_quest_starter", questdata.OBJECT_GIVERS)
_links(OBJECT_FINISHERS, "staticobject_quest_finisher")
NEXT_OF = {}
for _q in QUESTS.values():
    if _q[C_NEXT] in QUESTS:
        NEXT_OF.setdefault(_q[C_NEXT], _q[0])
# quest -> the quests to do before: all of PREV, one of ANY_PREV
PREV, ANY_PREV = {}, {}
for _q in QUESTS.values():
    _all = [x for x in _q[C_PREV:C_PREV + 4] if x in QUESTS and x != _q[0]]
    _any = [int(x) for x in re.findall(r"\d+", str(_q[C_ANY_PREV])) if int(x) in QUESTS]
    if _any:
        ANY_PREV[_q[0]] = _any
        _all = [x for x in _all if x not in _any]
    if not _all and not _any and _q[0] in NEXT_OF:
        _all = [NEXT_OF[_q[0]]]
    if _all:
        PREV[_q[0]] = _all
# "The Beastmaster's Problem" comes after the first lesson, which is a different quest for each class
LESSONS = {}
for _q in QUESTS.values():
    if _q[C_CLASSES] and _q[C_NEXT] in QUESTS:
        LESSONS.setdefault(_q[C_NEXT], set()).add(_q[0])
FLAME_KNIGHT, WARRIOR = 5, 1

ZONES = {r[0]: r for r in tables.load("quests_zones")[1]}
_TEXTS = {r[0]: r[-1].rstrip("\x00") for r in tables.load("String_Quest_en")[1]}


class Objective:
    """Position i of the quest log: creatures to kill (or that drop the item) and/or an item, or something else
    to do `kills` times. how: "kill", "object", "cast", "event" or "" (only an item, or nothing)."""
    __slots__ = ("i", "how", "creatures", "kills", "item", "items", "name", "object", "spell")

    def __init__(self, r, i):
        self.i = i
        hand = questdata.HAND.get((r[0], i), {})
        self.creatures = [e for e in r[C_KILLS + 4 * i:C_KILLS + 4 * i + 4] if e]
        self.item = r[C_ITEMS + i] if r[C_ITEMS + i] in items.ITEMS else 0
        self.items = r[C_ITEM_COUNTS + i] if self.item else 0
        if self.item and not self.items:
            self.item = 0
        self.name = r[C_OBJ_NAMES + i]
        self.object = questdata.SAME_OBJECT.get(r[C_OBJECTS + i], r[C_OBJECTS + i])
        self.spell = r[C_SPELLS + i]
        n, events = r[C_KILL_COUNTS + i], r[C_EVENTS + i]
        self.how, self.kills = "", 0
        if hand:
            self.how, self.kills = "kill" if "kill" in hand else "event", n or events or 1
            self.creatures = list(hand.get("kill", ()))
        elif self.creatures and n:
            self.how, self.kills = "kill", n
        elif self.object and not self.item:
            self.how, self.kills = "object", n or 1
        elif self.spell:
            self.how, self.kills = "cast", n or 1
        elif events:
            import world
            self.how, self.kills = "event", events
            if any(world.hostile(e) for e in self.creatures):
                self.how = "kill"

    def __bool__(self):
        return bool(self.kills or self.items)


_OBJ = {}


def objectives(q):
    if q not in _OBJ:
        r = QUESTS[q]
        _OBJ[q] = [Objective(r, i) for i in range(4)]
    return _OBJ[q]


def choice_items(q):
    r = QUESTS[q]
    return [(r[C_CHOICE + i], r[C_CHOICE_COUNTS + i] or 1) for i in range(6) if r[C_CHOICE + i] in items.ITEMS]


def fixed_items(q):
    r = QUESTS[q]
    return [(r[C_FIXED + i], r[C_FIXED_COUNTS + i] or 1) for i in range(4) if r[C_FIXED + i] in items.ITEMS]


def title(q):
    r = QUESTS.get(q)
    return _TEXTS.get(r[C_TITLE], str(q)) if r else str(q)


def text(q, col):
    return _TEXTS.get(QUESTS[q][col], "").replace("br /", " ").strip()


# every item some quest asks for: monsters drop them only while a quest still needs them
QUEST_ITEMS = {o.item for q in QUESTS for o in objectives(q) if o.item}

# ground objects that give quest items (staticobject_quest_item_binding: proto, quest, item, ?), only
# the ones really placed in the world; the other items come from monsters
OBJECT_ITEMS = {}
for _p, _q, _item, _ in tables.load("staticobject_quest_item_binding")[1]:
    if _q in QUESTS and _p:
        OBJECT_ITEMS.setdefault(_p, []).append((_q, _item))
for _q in QUESTS:                       # some are only in the quest's own row (col 59)
    for _o in objectives(_q):
        if _o.item and _o.object and (_q, _o.item) not in OBJECT_ITEMS.setdefault(_o.object, []):
            OBJECT_ITEMS[_o.object].append((_q, _o.item))
for _p, _qi in questdata.OBJECT_GIVES.items():
    OBJECT_ITEMS.setdefault(_p, []).extend(_qi)
_SPAWNED = {r[1] for r in tables.load("staticobject_spawns")[1]} | {p for p, _, _ in questdata.OBJECTS}
FROM_OBJECTS = {qi for p, v in OBJECT_ITEMS.items() if p in _SPAWNED for qi in v}
# items that start a quest when they come into the bag (items col 75, e.g. letters)
START_ITEMS = {e: r[75] for e, r in items.ITEMS.items() if len(r) > 75 and isinstance(r[75], int) and r[75] in QUESTS}


def zone_block(zid):
    """u8 present + quests_zones row (id, map, 8 float): the objective's icon on the map."""
    z = ZONES.get(zid)
    if not zid or z is None:
        return b"\x00"
    return b"\x01" + struct.pack("<II8f", z[0], z[1], *z[2:10])


_HAND_IN = {}


def hand_in_block(q):
    """The place of the hand-in for the map and the arrow. The zone of some quests ("Lost Records") is where nobody
    stands: then it is the place of the nearest character, on the same map, who closes the quest."""
    if q not in _HAND_IN:
        import world
        z = ZONES.get(QUESTS[q][C_ZONE + 4])
        if z is not None and z[0]:
            who = {e for e, qs in FINISHERS.items() if q in qs}
            at = [r for r in world.spawns(z[1]) if r[1] in who]
            near = min(at, key=lambda r: (r[3] - z[2]) ** 2 + (r[5] - z[4]) ** 2, default=None)
            if near is not None and not inside(z, z[1], near[3:6], 5.0):
                z = [HAND_IN_ZONE + q, z[1], *near[3:6], 0.0, 8.0, 8.0, 8.0, 0.0]
        _HAND_IN[q] = b"\x00" if z is None or not z[0] else b"\x01" + struct.pack("<II8f", z[0], z[1], *z[2:10])
    return _HAND_IN[q]


def zones(q, i=None):
    """The zones of the objectives of a quest (i: the one of that objective, if it has one)."""
    own = ZONES.get(QUESTS[q][C_ZONE + i]) if i is not None else None
    if own is not None:
        return [own]
    return [z for z in map(ZONES.get, QUESTS[q][C_ZONE:C_ZONE + 4]) if z is not None]


def inside(z, map_id, pos, margin=ZONE_MARGIN):
    rad = max(z[6], z[8]) + margin
    return z[1] == map_id and (pos[0] - z[2]) ** 2 + (pos[2] - z[4]) ** 2 <= rad * rad


def in_zone(q, map_id, pos, i=None, margin=ZONE_MARGIN):
    return any(inside(z, map_id, pos, margin) for z in zones(q, i))


def given_items(q):
    """[(item, how many)] handed over with the quest."""
    r = QUESTS[q]
    out = [(r[C_GIVEN], r[C_GIVEN + 1] or 1)]
    if r[C_GIVEN2] != r[C_GIVEN]:
        out.append((r[C_GIVEN2], r[C_GIVEN2 + 4] or 1))
    if q in questdata.GIVE:
        out = [questdata.GIVE[q]]
    return [(e, n) for e, n in out if e in items.ITEMS]


# ---------------------------------------------------------------------- what the objectives without a kill ask for
class Target:
    """talk: characters to talk to; marks: who has to be near when the item is used; spells: uses of items that
    count; any_spell: every ability counts (first lessons); reach: zones where it is enough to go."""
    __slots__ = ("talk", "marks", "spells", "any_spell", "reach")

    def __init__(self):
        self.talk, self.marks, self.spells, self.any_spell, self.reach = set(), set(), set(), False, []

    def __bool__(self):
        return bool(self.talk or self.spells or self.any_spell or self.reach)


_NAMES = {}
_TARGETS = {}
_PLACED = {}


def creature_name(entry):
    import world
    if not _NAMES:
        _NAMES.update({r[0]: r[-1].rstrip("\x00").strip() for r in tables.load("String_Creature_en")[1]})
    a = world._appearance.get(entry)
    return _NAMES.get(a[1], "") if a else ""


def placed(entry):
    """Is this creature somewhere in the world? (also as the Legend version of another one)"""
    import world
    if not _PLACED:
        for r in world._spawns:
            _PLACED.setdefault(r[1], True)
            if len(r) > 35 and r[35]:
                _PLACED.setdefault(r[35], True)
    return entry in _PLACED


def who_in(z, margin):
    """{creature: distance from the centre} of who has its place in a zone."""
    import world
    out = {}
    for r in world.spawns(z[1]):
        if inside(z, r[2], r[3:6], margin):
            d = (r[3] - z[2]) ** 2 + (r[5] - z[4]) ** 2
            out[r[1]] = min(d, out.get(r[1], d))
    return out


def _named(entries, words, first_word=False):
    """Those whose name is in the text ("5 Wounded Saithions"); first_word: also with only their first name."""
    out = set()
    for e in entries:
        n = creature_name(e).lower().replace("'s", "")
        if n and not n.startswith("*") and (n in words or first_word and len(n.split()[0]) > 2 and re.search(
                rf"\b{re.escape(n.split()[0])}\b", words)):
            out.add(e)
    return out


def targets(q, o):
    if (q, o.i) not in _TARGETS:
        _TARGETS[q, o.i] = _targets(q, o)
    return _TARGETS[q, o.i]


def _targets(q, o):
    import world
    t, r = Target(), QUESTS[q]
    hand = questdata.HAND.get((q, o.i), {})
    if o.how not in ("cast", "event", "object") or (q, o.i) in questdata.AFTER:
        return t
    own = [z for z in [ZONES.get(r[C_ZONE + o.i])] if z is not None]
    uses = {items.ITEMS[e][58] for e, _ in given_items(q) if items.ITEMS[e][58]}
    if hand:
        t.talk = set(hand.get("talk", ()))
        t.marks = set(hand.get("near", ()))
        t.any_spell = bool(hand.get("any"))
        if hand.get("use"):
            t.spells = set(uses)
        if hand.get("reach"):
            t.reach = own or [z for z in [ZONES.get(r[C_ZONE + 4])] if z is not None]
        return t
    here = {}
    for z in own or zones(q):
        for e, d in who_in(z, ZONE_MARGIN).items():
            here[e] = min(d, here.get(e, d))
    name, words = text(q, C_OBJ_NAMES + o.i).lower(), " ".join(
        text(q, c) for c in (C_TITLE, C_OBJECTIVE, C_LOG, C_OBJ_NAMES + o.i)).lower().replace("'s", "")
    if o.how == "object":
        t.spells = {o.spell} if o.spell else set(uses)
        return t
    if o.how == "cast":
        if o.spell in LESSON_SPELLS:
            t.any_spell = True
        else:
            t.spells, t.marks = {o.spell}, _named(here, name.replace("'s", "")) or _named(here, words)
        return t
    if uses:
        t.spells = set(uses)
        t.marks = _named([e for e in here if not world.hostile(e)], words)
        return t
    friends = {e: d for e, d in here.items() if not world.hostile(e)}
    if o.creatures:
        t.talk = set(o.creatures)
        return t
    if own:
        t.talk = _named(friends, name.replace("'s", "")) or _named(friends, words) \
            or _named(friends, name, True) or _named(friends, words, True)
        near = min(friends, key=friends.get, default=None)
        if not t.talk and r[3] & 8 and near is not None and friends[near] <= 3 ** 2:
            t.talk = {near}
    if not t.talk:
        t.reach = own or [z for z in [ZONES.get(r[C_ZONE + 4])] if z is not None]
    return t


# the first ability of each class: the lessons ask for the ones of the first versions of the game, that a hero of
# 4.2.5 does not have on its bar, so any ability used on the spot counts
LESSON_SPELLS = {QUESTS[q][C_SPELLS] for q in QUESTS if QUESTS[q][C_LEVEL] <= 1 and QUESTS[q][3] == 1
                 and QUESTS[q][C_SPELLS] and not QUESTS[q][C_GIVEN] and QUESTS[q][C_CLASSES]} | {17954}


_DROPPED_BY = {}


def drop_sources(o):
    """Creatures that drop the item: the ones of the same log position, else the monster database."""
    if o.creatures:
        return set(o.creatures)
    if o.item in questdata.ITEM_DROPS:
        return set(questdata.ITEM_DROPS[o.item])
    if o.item not in _DROPPED_BY:
        import loot
        _DROPPED_BY[o.item] = {e for e, d in loot.DB.items() if o.item in d.get("drops", ())}
    return _DROPPED_BY[o.item]


_ZONE_SOURCES = {}


def place_drop(item, cr):
    """Items of the bosses of the dungeons, or of a whole dungeon. None: it is not one of them."""
    if item in questdata.MAP_ITEMS:
        return cr.map in questdata.MAP_ITEMS[item]
    if item not in questdata.BOSS_ITEMS:
        return None
    import bosses
    import dungeon
    maps, legend = questdata.BOSS_ITEMS[item]
    return bosses.is_boss(cr) and cr.map in (maps or dungeon.DUNGEON_MAPS) and (cr.legend or not legend)


def summon_zones(q):
    """Where the enemies without a place of their own appear: in the dungeon, never at its door."""
    import dungeon
    q = questdata.SAME_ZONE.get(q, q)
    inner = [z for z in zones(q) if z[1] in dungeon.DUNGEON_MAPS]
    return inner or ([] if title(q).startswith("(Dungeon)") else zones(q))


def ring_sources(q, o):
    """Creatures to mark for an item: its sources, or (no source known) the monsters of the objective's zone."""
    src = drop_sources(o)
    if src or (q, o.item) in FROM_OBJECTS or o.item in questdata.BOSS_ITEMS or o.item in questdata.MAP_ITEMS:
        return src
    if q not in _ZONE_SOURCES:
        import world
        _ZONE_SOURCES[q] = {e for z in zones(q) for e in who_in(z, ZONE_MARGIN) if world.hostile(e)}
    return _ZONE_SOURCES[q]


class Quests:
    def __init__(self, s):
        self.s = s

    @property
    def hero(self):
        return self.s.hero

    def active(self):
        return self.hero.setdefault("quests", {})       # "id" -> kills for the 4 log positions

    def done(self):
        return self.hero.setdefault("quests_done", [])

    def again(self, q):
        """May a quest already done be done again? The daily ones once a day."""
        r = QUESTS[q][C_REPEAT]
        return bool(r & REPEATABLE or r & DAILY and self.hero.get("quests_day", {}).get(str(q)) != game_day().isoformat())

    def kills(self, q):
        k = self.active().get(str(q))
        return (list(k) + [0] * 4)[:4] if k is not None else None

    def have(self, o):
        return min(o.items, items.count_of(self.hero, o.item)) if o.item else 0

    def complete(self, q):
        k = self.kills(q)
        if k is None:
            return False
        return all(k[o.i] >= o.kills and self.have(o) >= o.items for o in objectives(q) if o)

    def available(self, q):
        """None if not available, else True/False = level high enough."""
        if str(q) in self.active() or q in self.done() and not self.again(q):
            return None
        mask = QUESTS[q][C_CLASSES]
        if mask and not mask & (1 << self.hero.get("kind", 1)):
            return None
        races = QUESTS[q][C_RACES]
        if races and not races & (1 << self.hero.get("race", 0)):
            return None
        if q in questdata.CLOSED or not self.unlocked(q):
            return None
        import world
        if not all(world.in_season(e) for o in objectives(q) for e in o.creatures):
            return None
        return self.hero.get("level", 1) >= QUESTS[q][C_MIN_LEVEL]

    def unlocked(self, q):
        """Are the quests that come before it done? The ones nobody can give do not count."""
        done = self.done()
        lesson = bool(LESSONS.get(q, set()).intersection(done))
        if not all(p in done or lesson or self.no_lesson(p) or not offered(p) for p in PREV.get(q, ())):
            return False
        some = [p for p in ANY_PREV.get(q, ()) if offered(p)]
        return not some or any(p in done for p in some)

    def no_lesson(self, q):
        """The Flame Knight has no first lesson in the tables (it was a class for who already had a hero of
        level 70): it goes on from where the Warrior's ends."""
        return self.hero.get("kind", 1) == FLAME_KNIGHT and QUESTS[q][C_LEVEL] <= 1 \
            and bool(QUESTS[q][C_CLASSES] & (1 << WARRIOR))

    # --- icons over the heads --------------------------------------------------------------------
    def status(self, entry):
        ready = [q for q in FINISHERS.get(entry, []) if self.complete(q)]
        if ready:
            return STATUS_DAILY_DONE if all(QUESTS[q][C_REPEAT] & DAILY for q in ready) else STATUS_FINISHED
        if entry in self.people():              # a running quest wants the hero to talk to it
            return STATUS_FINISHED
        avail = {q: self.available(q) for q in STARTERS.get(entry, [])}
        new = [q for q, yes in avail.items() if yes]
        if new:
            return STATUS_DAILY if all(QUESTS[q][C_REPEAT] & DAILY for q in new) else STATUS_AVAILABLE
        if any(str(q) in self.active() for q in FINISHERS.get(entry, [])):
            return STATUS_INCOMPLETE
        if False in avail.values():
            return STATUS_LOW_LEVEL
        return STATUS_NONE

    def object_status(self, proto):
        """The letters and notices have an icon too; without one a tap on them does nothing."""
        ends = OBJECT_FINISHERS.get(proto, [])
        if any(self.complete(q) for q in ends):
            return STATUS_FINISHED
        avail = [self.available(q) for q in OBJECT_STARTERS.get(proto, [])]
        if any(avail):
            return STATUS_AVAILABLE
        if any(str(q) in self.active() for q in ends):
            return STATUS_INCOMPLETE
        return STATUS_LOW_LEVEL if False in avail else STATUS_NONE

    def status_packet(self, crs):
        return struct.pack("<B", len(crs)) + b"".join(
            struct.pack("<QI", x.guid, self.object_status(x.proto) if x.guid >> 32 == OBJECT_TYPE
                        else self.status(x.entry)) for x in crs)

    def show_objects(self, obs):
        obs = [o for o in obs if o is not None and (o.proto in OBJECT_STARTERS or o.proto in OBJECT_FINISHERS)]
        if obs:
            self.s.send(0x454, self.status_packet(obs), quiet=True)

    def on_status(self, guid):
        if guid >> 32 == OBJECT_TYPE:
            import objects
            self.show_objects([objects.get(guid, self.hero.get("map", 1))])
            return
        cr = getattr(self.s, "creatures", {}).get(guid)
        if cr is not None and (cr.entry in STARTERS or cr.entry in FINISHERS or cr.entry in self.people()):
            self.s.send(0x454, self.status_packet([cr]), quiet=True)

    def refresh(self):
        people = self.people()
        before, self.s.quest_people = getattr(self.s, "quest_people", set()), people
        npcs = [cr for cr in getattr(self.s, "creatures", {}).values()
                if cr.entry in STARTERS or cr.entry in FINISHERS or cr.entry in people or cr.entry in before]
        for i in range(0, len(npcs), 200):
            self.s.send(0x454, self.status_packet(npcs[i:i + 200]))
        import objects
        self.show_objects([objects.get(g, self.hero.get("map", 1)) for g in getattr(self.s, "objects", ())])

    # --- dialog ----------------------------------------------------------------------------------
    def rewards(self, q):
        """24 u32, u32 reward money, 4 item lists (u32 n + n x (u64 guid, item data)). As in 1.3 the
        client sorts the items by their slot field: 11.. fixed, 5..10 to choose (one of them)."""
        d = bytes(24 * 4) + struct.pack("<I", QUESTS[q][C_MONEY])
        for n, (base, lst) in enumerate(((11, fixed_items(q)), (5, choice_items(q)))):
            d += struct.pack("<I", len(lst))
            for i, (e, c) in enumerate(lst):
                it = {"id": 0xF000 + n * 16 + i, "entry": e, "count": c, "slot": base + i}
                d += struct.pack("<Q", items.guid(it)) + items.data(it)
        return d + bytes(2 * 4)

    def dialog(self, cr, q, kind):
        r = QUESTS[q]
        d = struct.pack("<QIIII", cr.guid, q, 0, r[C_LEVEL], kind)     # [level] in the title
        if kind == DIALOG_REWARD:
            d += struct.pack("<III", r[C_TITLE], r[C_DONE_TEXT], 0)
        elif kind == DIALOG_INCOMPLETE:
            d += struct.pack("<5I", r[C_TITLE], r[C_OBJECTIVE], r[C_LOG], r[C_INCOMPLETE_TEXT] or r[C_LOG], 0)
        else:
            d += struct.pack("<III", r[C_TITLE], r[C_OBJECTIVE], r[C_OFFER])
        self.s.send(0x455, d + self.rewards(q))

    def on_talk(self, cr, log=log, follow_up=False):
        """Talking to an NPC: a quest to hand in first, then a new one, then one still running
        (follow_up: the client asks again after Accept / Complete, only offers and rewards)."""
        self.s.talk_npc = cr
        self.on_meet(cr)
        for q in FINISHERS.get(cr.entry, []):
            if self.complete(q):
                self.dialog(cr, q, DIALOG_REWARD)
                log(f"GS dialog: reward of quest {q} ({title(q)})")
                return True
        if not follow_up and self.challenge(cr):
            return True
        for q in STARTERS.get(cr.entry, []):
            if self.available(q):
                self.dialog(cr, q, DIALOG_OFFER)
                log(f"GS dialog: offer of quest {q} ({title(q)})")
                return True
        if not follow_up:
            for q in FINISHERS.get(cr.entry, []):
                if str(q) in self.active():
                    self.dialog(cr, q, DIALOG_INCOMPLETE)
                    log(f"GS dialog: quest {q} still running")
                    return True
        log(f"GS dialog: no quest for NPC {cr.entry}")
        return False

    def on_get_quests(self, guid):
        if guid >> 32 == OBJECT_TYPE:
            self.on_read(guid)
            return
        cr = getattr(self.s, "creatures", {}).get(guid)
        if cr is not None and (cr.entry in STARTERS or cr.entry in FINISHERS):
            self.on_talk(cr, follow_up=True)

    # --- log -------------------------------------------------------------------------------------
    def entry(self, q):
        r = QUESTS[q]
        k = self.kills(q) or [0] * 4
        # u32 (+0x3ac), u32 level (+0x3b0, the [n] of the log), u8, u32, u32 (+0xc4), u8 1 = can be
        # handed in (+0xa, 0x331e38): then the map icon and the arrow on the ground lead to the
        # hand-in zone (col 23), else to the zones of the objectives not done yet (0x331c60)
        d = struct.pack("<IIBIIB", 0, r[C_LEVEL], 0, 0, 0, 1 if self.complete(q) else 0)
        d += struct.pack("<III", r[C_TITLE], r[C_OBJECTIVE], r[C_LOG])
        for o in objectives(q):
            # u32 killed (+0x10), u32 (+0x30), u32 collected (+0x20), u32 item, u32 items needed, u32,
            # 4 u32 creatures, u32, u32 kills needed, u32 name
            if not o:
                d += bytes(13 * 4)
                continue
            cs = (o.creatures + [0] * 4)[:4]
            d += struct.pack("<6I", k[o.i], 0, self.have(o), o.item, o.items, 0) + struct.pack("<4I", *cs)
            d += struct.pack("<III", 0, o.kills, o.name)
        d += struct.pack("<I", 0) + bytes(4 * 4)
        return d + b"".join(zone_block(r[C_ZONE + i]) for i in range(4)) + hand_in_block(q)

    def slot(self, q):
        slots = self.hero.setdefault("quest_slots", {})
        for k in [k for k in slots if k not in self.active()]:
            del slots[k]
        if str(q) not in slots:
            free = [i for i in range(12) if i not in set(slots.values())]
            if not free:
                return None
            slots[str(q)] = free[0]
        return slots[str(q)]

    def hero_block(self):
        qs = [(int(q), self.slot(q)) for q in self.active() if int(q) in QUESTS]
        qs = [(q, i) for q, i in qs if i is not None]
        return struct.pack("<I", len(qs)) + b"".join(struct.pack("<II", q, i) + self.entry(q) for q, i in qs)

    def save(self):
        characters.update(self.hero["id"], quests=self.active(), quests_done=self.done(),
                          quest_slots=self.hero.get("quest_slots", {}),
                          quests_day=self.hero.get("quests_day", {}), quest_met=self.hero.get("quest_met", {}))

    def on_accept(self, npc, q, log=log):
        if q not in QUESTS or not self.available(q):
            log(f"GS quest {q} cannot be accepted")
            return
        self.active()[str(q)] = [0, 0, 0, 0]
        i = self.slot(q)
        if i is None:
            del self.active()[str(q)]
            log(f"GS quest {q}: log full")
            return
        if not self.hand_over(q):
            del self.active()[str(q)]
            self.hero["quest_slots"].pop(str(q), None)
            say(self.s, "Your bag is full: this quest comes with an item.")
            log(f"GS quest {q}: no room for its item")
            return
        self.forget(q)
        self.s.send(0x456, struct.pack("<II", q, i) + self.entry(q) + struct.pack("<IQ", 0, npc))
        self.save()
        log(f"GS quest {q} accepted ({title(q)})")
        if self.complete(q):              # the items are already in the bag
            self.s.send(0x44f, struct.pack("<I", q))
        self.refresh()
        self.sync_objects()
        self.on_quest_done(0)
        self.escort(q)
        self.on_place()

    def on_drop(self, a, b, log=log):
        """Drop button of the quest log: u32, u32 = position and quest (either order)."""
        slots = self.hero.setdefault("quest_slots", {})
        q, pos = (a, b) if str(a) in self.active() else (b, a)
        if str(q) not in self.active():
            log(f"GS drop: quest {a}/{b} not in the log")
            return
        pos = slots.pop(str(q), pos)
        del self.active()[str(q)]
        self.s.send(0x44b, struct.pack("<II", pos, q))
        self.take_back(q)
        self.forget(q)
        self.save()
        log(f"GS quest {q} dropped ({title(q)})")
        self.refresh()
        self.sync_objects()

    def on_finish(self, npc, q, choice=None, give_xp=None, log=log):
        if not self.complete(q):
            log(f"GS quest {q} not complete")
            return
        choices = choice_items(q)
        if choice == NO_CHOICE:
            choice = None
        if choices and (choice is None or not 0 <= choice < len(choices)):
            log(f"GS quest {q}: no reward chosen ({choice}), the first one")
            choice = 0
        if not items.fits(self.hero, [e for e, _ in fixed_items(q) + ([choices[choice]] if choices else [])]):
            log(f"GS quest {q}: bag full")
            return
        for o in objectives(q):
            if o.item:
                self.take_items(o.item, o.items)     # the quest items go to the NPC
        del self.active()[str(q)]
        self.take_back(q)
        self.forget(q)
        self.hero.get("quest_slots", {}).pop(str(q), None)
        if q not in self.done():
            self.done().append(q)
        if QUESTS[q][C_REPEAT] & DAILY:
            today = game_day().isoformat()
            days = {k: d for k, d in self.hero.get("quests_day", {}).items() if d == today}
            self.hero["quests_day"] = {**days, str(q): today}
        self.s.send(0x458, struct.pack("<IIQ", q, 0, npc))
        r = QUESTS[q]
        log(f"GS quest {q} done ({title(q)}): {r[C_XP]} xp, {r[C_MONEY]} copper")
        if r[C_MONEY]:
            import loot
            loot.give_money(self.s, r[C_MONEY])
        for e, c in ([choices[choice]] if choices else []) + fixed_items(q):
            items.give(self.s, e, c)
            log(f"GS   reward: {items.name(e)} x{c}")
        self.save()
        import currency
        currency.on_quest_done(self.s)
        import achievements
        import daily
        import events
        daily.count(self.s, daily.QUEST)
        achievements.on_quest(self.s, q, bool(QUESTS[q][C_REPEAT] & DAILY))
        if QUESTS[q][C_REPEAT] & DAILY:
            events.add(self.s, events.DAILY_QUESTS)
        if give_xp and r[C_XP]:
            give_xp(r[C_XP])
        self.on_quest_done(q)
        self.refresh()
        self.sync_objects()

    def take_items(self, entry, n):
        for it in [x for x in items.bag(self.hero) if x["entry"] == entry and items.in_bag(self.hero, x["slot"])]:
            if n <= 0:
                break
            k = min(n, it.get("count", 1))
            items.take(self.s, it, k)
            n -= k

    # --- items and kills -------------------------------------------------------------------------
    def on_item(self, entry):
        """An item came into the bag: quest counters, and items that start a quest."""
        self.update_items()
        self.read_item(entry)

    def read_item(self, entry):
        """A letter that starts a quest: when it comes into the bag, or when it is used later."""
        q = START_ITEMS.get(entry)
        if q is None or not self.available(q):
            return False
        log(f"GS {items.name(entry)} starts quest {q}")
        self.on_accept(0, q)
        return True

    def update_items(self):
        """Counts the quest items in the bag (after looting, picking up or handing in)."""
        seen = self.hero.setdefault("quest_items_seen", {})
        for qs in list(self.active()):
            q = int(qs)
            if q not in QUESTS:
                continue
            for o in objectives(q):
                if not o.item:
                    continue
                key = f"{q}:{o.i}"
                have = self.have(o)
                if seen.get(key) != have:
                    seen[key] = have
                    self.s.send(0x44d, struct.pack("<IIIB", q, o.i, have, 0))
                    log(f"GS quest {q}: {have}/{o.items} {items.name(o.item)}")
                    if self.complete(q):
                        self.s.send(0x44f, struct.pack("<I", q))
                    self.refresh()
        for key in [k for k in seen if k.split(":")[0] not in self.active()]:
            del seen[key]
        self.sync_objects()

    def wants(self, entry):
        """Is this creature the objective of a quest that is running?"""
        return any(o.how == "kill" and entry in o.creatures for q in self.active() if int(q) in QUESTS
                   for o in objectives(int(q)))

    def on_kill(self, cr):
        changed = False
        for qs, k in self.active().items():
            q = int(qs)
            if q not in QUESTS:
                continue
            for o in objectives(q):
                if o.how == "kill" and cr.entry in o.creatures and k[o.i] < o.kills:
                    k[o.i] += 1
                    changed = True
                    self.s.send(0x44c, struct.pack("<III", q, o.i, k[o.i]))
                    log(f"GS quest {q}: objective {o.i} {k[o.i]}/{o.kills}")
                    if self.complete(q):
                        self.s.send(0x44f, struct.pack("<I", q))
        if changed:
            self.save()
            self.refresh()
            self.sync_objects()
            self.on_place()

    def wanted(self):
        """Quest items the hero still needs: {item: (quest, objective)}."""
        out = {}
        for qs in self.active():
            q = int(qs)
            if q not in QUESTS:
                continue
            for o in objectives(q):
                if o.item and self.have(o) < o.items:
                    out.setdefault(o.item, (q, o))
        return out

    def extra_loot(self, cr, luck=None):
        """Quest items the killed monster leaves (luck: the draws of this monster, the same for the whole group): if it is one of the item's sources, or (no source
        known) if its place is in the objective's zone. Never items that come from ground objects."""
        out = []
        for e, (q, o) in self.wanted().items():
            if (q, e) in FROM_OBJECTS:
                continue
            src, ok = drop_sources(o), place_drop(e, cr)
            if ok is None:
                ok = cr.entry in src if src else o.item not in questdata.ITEM_FROM and in_zone(q, cr.map, cr.home)
            if ok and ((luck if luck is not None else {}).setdefault(e, random.random()) < DROP_CHANCE or getattr(cr, "temp", False)):
                out.append((e, 1))
        starts = [e for e in questdata.START_DROPS.get(cr.entry, ()) if self.available(START_ITEMS[e]) and not self.owned(e)]
        if starts:
            out.append((random.choice(starts), 1))
        return out

    # --- ground objects --------------------------------------------------------------------------
    def object_needs(self, proto):
        need = self.wanted()
        return [(q, item) for q, item in OBJECT_ITEMS.get(proto, []) if item in need and need[item][0] == q]

    def prey(self):
        """Creatures a quest still needs: to kill, or for an item they leave."""
        out = set()
        for qs, k in self.active().items():
            q = int(qs)
            if q not in QUESTS:
                continue
            for o in objectives(q):
                if o.how == "kill" and k[o.i] < o.kills:
                    out.update(o.creatures)
                elif o.how in ("cast", "event") and k[o.i] < o.kills:
                    out.update(targets(q, o).marks)
                if o.item and self.have(o) < o.items and (q, o.item) not in FROM_OBJECTS \
                        and o.item not in questdata.ITEM_FROM:
                    out.update(ring_sources(q, o))
        return out

    def sync_objects(self, reset=False):
        """S->C 0x450 / 0x451 (u32 type, u32 proto): the client highlights and lets the hero use only the
        ground objects whose proto is in the hero's list, and draws the blue ring under the creatures."""
        marked = set() if reset else getattr(self.s, "marked_objects", set())
        if reset:
            self.on_enter()
        want = {(OBJECT_TYPE, p) for p in OBJECT_ITEMS if self.object_needs(p)}
        want |= {(OBJECT_TYPE, o.object) for q, o in self.to_do("object")}
        want |= {(OBJECT_TYPE, p) for p, qs in OBJECT_FINISHERS.items() if any(self.complete(q) for q in qs)}
        want |= {(OBJECT_TYPE, p) for p, qs in OBJECT_STARTERS.items() if any(self.available(q) for q in qs)}
        want |= {(CREATURE_TYPE, e) for e in self.prey()}
        for m in sorted(want - marked):
            self.s.send(0x450, struct.pack("<II", *m))
        for m in sorted(marked - want):
            self.s.send(0x451, struct.pack("<II", *m))
        if want != marked:
            log(f"GS useful to quests: objects {sorted(p for t, p in want if t == OBJECT_TYPE)}, "
                f"creatures {sorted(p for t, p in want if t == CREATURE_TYPE)}")
        self.s.marked_objects = want

    def can_use(self, ob):
        """A ground object in reach that a running quest needs, or that opens or closes one."""
        x, _, z = self.hero.get("pos", (0, 0, 0))
        return ob.available() and (ob.pos[0] - x) ** 2 + (ob.pos[2] - z) ** 2 <= USE_RANGE ** 2 and bool(
            self.object_needs(ob.proto) or any(o.object == ob.proto for _, o in self.to_do("object"))
            or any(self.complete(q) for q in OBJECT_FINISHERS.get(ob.proto, []))
            or any(self.available(q) for q in OBJECT_STARTERS.get(ob.proto, [])))

    def helpers(self, ob):
        """The quests of the group members near a ground object: what one of them gathers counts for all."""
        import group
        return [of(x) for x in group.sharing(self.s, ob) if x is not self.s]

    def use_object(self, guid):
        """Tap on a ground object a quest needs: gives the quest item, the object goes away for a while."""
        import objects
        o = objects.get(guid, self.hero.get("map", 1))
        if o is None or not o.available():
            return False
        x, _, z = self.hero.get("pos", (0, 0, 0))
        if (o.pos[0] - x) ** 2 + (o.pos[2] - z) ** 2 > USE_RANGE ** 2:
            log(f"GS object {o.id} too far")
            return False
        if self.read_object(o) or self.work_object(o):
            return True
        needs = self.object_needs(o.proto)
        if not needs:
            log(f"GS object {o.id} (proto {o.proto}): no quest needs it")
            return False
        q, item = needs[0]
        if not items.give(self.s, item, 1):
            log("GS bag full")
            return False
        o.use()
        import players
        players.gone_object(self.s, o)                      # back after o.respawn seconds
        log(f"GS picked up object {o.id} (proto {o.proto}) -> {items.name(item)} for quest {q}")
        self.update_items()
        for x in self.helpers(o):
            for q, item in x.object_needs(o.proto)[:1]:
                if items.give(x.s, item, 1):
                    log(f"GS   also to {x.hero['name']}: {items.name(item)} for quest {q}")
                    x.update_items()
                else:
                    say(x.s, "Your bag is full.")
        return True

    # --- the other objectives --------------------------------------------------------------------
    def to_do(self, *hows):
        """[(quest, objective)] of these kinds that are not finished yet."""
        return [(int(q), o) for q, k in self.active().items() if int(q) in QUESTS
                for o in objectives(int(q)) if o.how in hows and k[o.i] < o.kills]

    def people(self):
        """Creatures a running quest wants the hero to talk to: for a talk, an item or a challenge."""
        out = set()
        for q, o in self.to_do("event", "cast"):
            out |= targets(q, o).talk
        out |= self.rivals()
        for item in self.wanted():
            out.update(questdata.ITEM_FROM.get(item, ()))
        return out

    def rivals(self):
        """Friendly characters a running quest wants beaten, or that have an item nobody else has (the debts of
        Pippy's friends)."""
        import world
        out = {e for q, o in self.to_do("kill") for e in o.creatures if not world.hostile(e)}
        for item, (q, o) in self.wanted().items():
            if (q, item) not in FROM_OBJECTS and item not in questdata.ITEM_FROM:
                src = {e for e in drop_sources(o) if placed(e)}
                if not any(map(world.hostile, src)):
                    out |= src
        return out

    def credit(self, q, o, n=1, key=None):
        """One more step of an objective. key: who it was done with, each one counts once if there are enough."""
        k = self.active()[str(q)]
        if key is not None and o.kills > 1:
            met = self.hero.setdefault("quest_met", {}).setdefault(f"{q}:{o.i}", [])
            if key in met:
                return False
            met.append(key)
        k[o.i] = min(o.kills, k[o.i] + n)
        self.s.send(0x44c, struct.pack("<III", q, o.i, k[o.i]))
        name = text(q, C_OBJ_NAMES + o.i).rstrip(". ") or title(q)
        say(self.s, f"{name}: {k[o.i]}/{o.kills}")
        log(f"GS quest {q}: objective {o.i} {k[o.i]}/{o.kills} ({o.how})")
        if self.complete(q):
            self.s.send(0x44f, struct.pack("<I", q))
        self.save()
        self.refresh()
        self.sync_objects()
        return True

    def forget(self, q):
        met = self.hero.get("quest_met", {})
        for key in [k for k in met if k.split(":")[0] == str(q)]:
            del met[key]

    def missing(self, q, o):
        """An item of the same quest the hero still has to find (the key of the cage)."""
        return next((x for x in objectives(q) if x is not o and x.item and self.have(x) < x.items
                     and items.ITEMS[x.item][58] and items.ITEMS[x.item][58] == o.spell), None)

    # items that come with the quest
    def hand_over(self, q):
        lack = [(e, n - self.owned(e)) for e, n in given_items(q)]
        lack = [(e, n) for e, n in lack if n > 0]
        if not items.fits(self.hero, [e for e, _ in lack]):
            return False
        for e, n in lack:
            items.give(self.s, e, n)
            log(f"GS quest {q}: {items.name(e)} x{n} handed over")
        return True

    def owned(self, entry):
        return sum(it.get("count", 1) for it in items.carried(self.hero) if it["entry"] == entry)

    def take_back(self, q):
        """What was handed over goes away with the quest, unless another one needs it."""
        need = {e for x in self.active() if int(x) in QUESTS for e, _ in given_items(int(x))} | set(self.wanted())
        need |= {o.item for x in QUESTS if q in PREV.get(x, ()) for o in objectives(x)}     # the music box
        for e, n in given_items(q):
            if e not in need and not (e in START_ITEMS and START_ITEMS[e] not in self.done()):
                self.take_items(e, n)

    def on_enter(self):
        """The hero is in the world: quests accepted before their item existed get it now."""
        for q in [int(x) for x in self.active() if int(x) in QUESTS]:
            if not self.complete(q) and not self.hand_over(q):
                log(f"GS quest {q}: no room for its item")
        self.on_quest_done(0)
        self.on_place()

    # talking
    def on_meet(self, cr):
        """The hero talks to somebody a running quest is about."""
        for q, o in self.to_do("event", "cast"):
            if cr.entry in targets(q, o).talk:
                many = sum(1 for e in targets(q, o).talk for _ in _places(e)) >= o.kills
                self.credit(q, o, key=cr.id if many else None)
        for item, (q, o) in self.wanted().items():
            if cr.entry in questdata.ITEM_FROM.get(item, ()):
                if items.give(self.s, item, o.items - self.have(o)):
                    say(self.s, f"{creature_name(cr.entry)} gives you: {items.name(item)}.")
                    log(f"GS quest {q}: {items.name(item)} from NPC {cr.entry}")
                    self.update_items()
                else:
                    say(self.s, "Your bag is full.")

    def on_answer(self, cr, asked):
        """An option of a dialog that is there only for the quests `asked` ("Mendels' Fruits. Here you are."): what the
        quest wants done with this character is done. True if it was one of those."""
        done = False
        for q, o in self.to_do("event", "cast"):
            t = targets(q, o)
            if q not in asked or cr.entry not in t.talk | t.marks:
                continue
            if self.missing(q, o):
                say(self.s, f"You need: {items.name(self.missing(q, o).item)}.")
                continue
            many = sum(1 for e in t.talk | t.marks for _ in _places(e)) >= o.kills
            done = self.credit(q, o, key=cr.id if many else None) or done
        return done

    def challenge(self, cr):
        """A friendly character the quest wants beaten: it fights as a hostile copy, and comes back afterwards."""
        if cr.entry not in self.rivals():
            return False
        foe = call_foe(self.s, cr.entry, cr.pos, cr.facing)
        import gs
        gs.fight(self.s).provoke(foe)
        say(self.s, f"{creature_name(cr.entry)} attacks you!")
        import players
        cr.dead = True
        players.gone(cr)
        asyncio.ensure_future(_come_back(foe, cr))
        return True

    # places
    def on_place(self):
        """The hero has moved: places to reach, and enemies that appear only for the quest."""
        if not self.active() or not hasattr(self.s, "creatures"):
            return
        import world
        here, pos = self.hero.get("map", 1), self.hero.get("pos", (0, 0, 0))
        for q, o in self.to_do("event", "cast"):
            t = targets(q, o)
            if t.reach and any(inside(z, here, pos, REACH_MARGIN) for z in t.reach):
                self.credit(q, o, o.kills)
        for qs, k in list(self.active().items()):
            q = int(qs)
            for o in objectives(q) if q in QUESTS else ():
                if not o.creatures or not (o.how == "kill" and k[o.i] < o.kills or o.item and self.have(o) < o.items):
                    continue
                if any(placed(e) for e in o.creatures) or not any(inside(z, here, pos, 0.0) for z in summon_zones(q)):
                    continue
                if any(cr.entry in o.creatures and not cr.dead for cr in self.s.creatures.values()):
                    continue
                foes = [e for e in o.creatures if world.hostile(e)]
                if foes and time.monotonic() >= getattr(self.s, "next_foe", 0):
                    self.s.next_foe = time.monotonic() + 5
                    entry = foes[k[o.i] % len(foes)]
                    o_ = self.hero.get("facing", 0.0)
                    foe = call_foe(self.s, entry, (pos[0] + 6 * math.sin(o_), pos[1], pos[2] - 6 * math.cos(o_)), o_ + math.pi)
                    asyncio.ensure_future(_come_back(foe))

    def escort(self, q):
        """Who asked to be taken somewhere walks behind the hero, if no pet is out. It cannot be hurt: the
        quest is done when the hero gets there."""
        npc = getattr(self.s, "talk_npc", None)
        if QUESTS[q][3] & 256 and npc is not None and npc.entry in STARTERS and q in STARTERS[npc.entry]:
            import pets
            p = pets.of(self.s)
            if p.cr is None and any(targets(q, o).reach for x, o in self.to_do("event") if x == q):
                p.summon(0, npc.entry)

    # using things
    def uses(self, spell):
        """Does a running quest wait for this use of an item?"""
        return any(spell in targets(q, o).spells for q, o in self.to_do("cast", "event", "object"))

    def on_use(self, spell):
        """An item (or a spell of an item) has been used: True if it was for a quest."""
        import objects
        import world
        here, pos = self.hero.get("map", 1), self.hero.get("pos", (0, 0, 0))
        why = ""
        for q, o in self.to_do("cast", "event", "object"):
            t = targets(q, o)
            if spell not in t.spells:
                continue
            if o.how == "object":
                near = [x for x in objects.near(here, pos, USE_RANGE) if x.proto == o.object]
                if near and self.work_object(near[0]):
                    return True
                why = "There is nothing here to use it on."
                continue
            if zones(q, o.i) and not in_zone(q, here, pos, o.i):
                why = "This is not the right place."
                continue
            if self.missing(q, o):
                why = f"You need: {items.name(self.missing(q, o).item)}."
                continue
            if not t.marks:
                return self.credit(q, o)
            met = self.hero.get("quest_met", {}).get(f"{q}:{o.i}", [])
            many = sum(1 for e in t.marks for _ in _places(e)) >= o.kills
            near = [cr for cr in self.s.creatures.values() if cr.entry in t.marks and not cr.dead
                    and not (many and cr.friendly and cr.id in met)
                    and (cr.pos[0] - pos[0]) ** 2 + (cr.pos[2] - pos[2]) ** 2 <= MARK_RANGE ** 2]
            if not near:
                why = "Nobody here needs it: go nearer to " + creature_name(min(t.marks)) + "."
                continue
            cr = min(near, key=lambda c: (c.guid != getattr(self.s, "target", 0),
                                          (c.pos[0] - pos[0]) ** 2 + (c.pos[2] - pos[2]) ** 2))
            if world.hostile(cr.entry):
                import gs
                gs.fight(self.s).kill(cr)               # caught, tamed or burnt: it is no longer there
                return self.credit(q, o)
            return self.credit(q, o, key=cr.id if many else None)
        if why:
            say(self.s, why)
        return False

    def on_spell(self, spell):
        """An ability of the hero: the first lessons, and calling a mechanical pet."""
        import pets
        for q, o in self.to_do("cast", "event"):
            if spell in targets(q, o).spells and spell in pets.PETS:
                self.credit(q, o)
            elif targets(q, o).any_spell and (not zones(q, o.i) or in_zone(q, self.hero.get("map", 1), self.hero["pos"], o.i)):
                self.credit(q, o)

    # ground objects
    def on_read(self, guid, first=False):
        """C->S 0x442: a tap on a letter or notice with an icon."""
        import objects
        ob = objects.get(guid, self.hero.get("map", 1))
        if ob is None or not ob.available() or self.read_object(ob) or not first:
            return
        for q in OBJECT_FINISHERS.get(ob.proto, []):
            if str(q) in self.active():
                self.dialog(ob, q, DIALOG_INCOMPLETE)
                return

    def read_object(self, ob):
        """A letter, a notice: it closes a quest or offers one."""
        for q in OBJECT_FINISHERS.get(ob.proto, []):
            if self.complete(q):
                self.dialog(ob, q, DIALOG_REWARD)
                return True
        for q in OBJECT_STARTERS.get(ob.proto, []):
            if self.available(q):
                self.dialog(ob, q, DIALOG_OFFER)
                log(f"GS dialog: object {ob.id} offers quest {q} ({title(q)})")
                return True
        return False

    def work_object(self, ob):
        """Opened, broken, lit, mended...: one more step of the quest, and the object goes away for a while."""
        for q, o in self.to_do("object"):
            if o.object != ob.proto:
                continue
            if self.missing(q, o):
                say(self.s, f"You need: {items.name(self.missing(q, o).item)}.")
                return True
            ob.use()
            import players
            players.gone_object(self.s, ob)
            for x in self.helpers(ob):
                for q2, o2 in x.to_do("object"):
                    if o2.object == ob.proto and not x.missing(q2, o2):
                        x.credit(q2, o2)
                        break
            return self.credit(q, o)
        return False

    def on_win(self, where):
        """A match won: "arena" or "battlefield"."""
        for q, o in self.to_do("event"):
            if questdata.HAND.get((q, o.i), {}).get("win") == where:
                self.credit(q, o)

    def on_quest_done(self, q):
        """A quest whose objectives are other quests ("My Friend's Friend")."""
        for (x, i), other in questdata.AFTER.items():
            if other in self.done() and str(x) in self.active() and self.active()[str(x)][i] < objectives(x)[i].kills:
                self.credit(x, objectives(x)[i])


def _places(entry):
    """The places of a creature in the world."""
    import world
    return [r for r in world._spawns if r[1] == entry]


def say(s, words):
    import chat
    chat.system(s, words)


def call_foe(s, entry, pos, facing):
    """An enemy that exists only for a quest, even if its kind is friendly."""
    import bosses
    import players
    import world
    bosses.Fight._next_id += 1
    cr = world.Creature([bosses.Fight._next_id, entry, s.hero.get("map", 1), *pos, facing])
    cr.temp, cr.friendly, cr.aggressive, cr.team, cr.npc_flags = True, False, True, world.TEAM_MONSTER, 0
    players.appear(cr)
    log(f"GS quest: {creature_name(entry)} (creature {entry}) comes to fight")
    return cr


async def _come_back(foe, npc=None):
    """The enemy goes away if nobody fights it any more; the character it stands for is back afterwards."""
    import chat
    import players
    left = FOE_SECONDS
    while not foe.dead and left > 0:
        await asyncio.sleep(3)
        left -= 3
        if any(foe.guid in getattr(getattr(x, "combat", None), "aggro", ()) for x in chat.ONLINE.values()):
            left = max(left, 30)
    if not foe.dead:
        foe.dead = True
        players.gone(foe)
    if npc is not None:
        await asyncio.sleep(COME_BACK_S)
        npc.dead = False
        players.appear(npc)


_OFFERED = set()


def offered(q):
    """Is there somebody or something in the world that gives this quest?"""
    if not _OFFERED:
        import objects
        there = {r[1] for r in objects._SPAWNS}
        _OFFERED.update(x for e, qs in STARTERS.items() if placed(e) for x in qs)
        _OFFERED.update(x for p, qs in OBJECT_STARTERS.items() if p in there for x in qs)
        _OFFERED.update(START_ITEMS.values())
        _OFFERED.difference_update(questdata.CLOSED)
    return q in _OFFERED


def of(s):
    if getattr(s, "quests", None) is None:
        s.quests = Quests(s)
    return s.quests


def hero_block(c):
    """Quest log in the hero data (0x94): u32 n, n x (u32 quest, u32 position, entry)."""
    class _S:
        hero = c
    return Quests(_S()).hero_block()


def on_kill(s, cr, log=log):
    of(s).on_kill(cr)
