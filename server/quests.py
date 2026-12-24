"""Quests and NPCs (client 4.2.5), tables quests, creature_quest_starter, creature_quest_finisher.

Packets (libGame 4.2.5; the 1.3 number in brackets):
  C->S 0x443 QUEST_STATUS   u64 creature: the client asks for the icon over its head (0x500)
  C->S 0x138 (attack) on a friendly NPC: the server opens the dialog
  S->C 0x455 QUEST_GET_QUEST  dialog window (0x555ddc -> 0x2f63a4), like 0x50b in 1.3: u64 npc,
        u32 quest, u32, u32, u32 kind; kinds 4..8: u32 x 3 text ids (4 adds a u32 text);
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
"""
import random
import struct

import characters
import items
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
C_CHOICE, C_CHOICE_COUNTS, C_FIXED, C_FIXED_COUNTS = 75, 81, 87, 91
C_MONEY, C_XP = 108, 109
C_REPEAT = 14               # bits: 2 daily, 4 repeatable; 8 and 32 are on quests of the festivals
DAILY, REPEATABLE = 2, 4
NO_CHOICE = 0xffffffff
OBJECT_TYPE, CREATURE_TYPE = 0x12, 0x40a
DROP_CHANCE = 0.6           # chance that a source creature leaves a needed quest item (our guess: neither the wiki nor the client tables give one)
ZONE_MARGIN = 15.0          # metres past the objective zone where monsters still count
USE_RANGE = 8.0             # metres from a ground object to pick it up

QUESTS = {r[0]: r for r in tables.load("quests")[1]}
STARTERS, FINISHERS = {}, {}
for _npc, _q in tables.load("creature_quest_starter")[1]:
    if _q in QUESTS:
        STARTERS.setdefault(_npc, []).append(_q)
for _npc, _q in tables.load("creature_quest_finisher")[1]:
    if _q in QUESTS:
        FINISHERS.setdefault(_npc, []).append(_q)
PREREQ = {}
for _q in QUESTS.values():
    if _q[C_NEXT] in QUESTS:
        PREREQ.setdefault(_q[C_NEXT], _q[0])
for _q in QUESTS.values():
    if len(_q) > C_PREV and _q[C_PREV] in QUESTS:
        PREREQ[_q[0]] = _q[C_PREV]
# "The Beastmaster's Problem" comes after the first lesson, which is a different quest for each class
LESSONS = {}
for _q in QUESTS.values():
    if _q[C_CLASSES] and _q[C_NEXT] in QUESTS:
        LESSONS.setdefault(_q[C_NEXT], set()).add(_q[0])
FLAME_KNIGHT, WARRIOR = 5, 1

ZONES = {r[0]: r for r in tables.load("quests_zones")[1]}
_TITLES = {r[0]: r[-1].rstrip("\x00") for r in tables.load("String_Quest_en")[1]}


class Objective:
    """Position i of the quest log: creatures to kill (or that drop the item) and/or an item."""
    __slots__ = ("i", "creatures", "kills", "item", "items", "name")

    def __init__(self, r, i):
        self.i = i
        self.creatures = [e for e in r[C_KILLS + 4 * i:C_KILLS + 4 * i + 4] if e]
        self.kills = r[C_KILL_COUNTS + i] if self.creatures else 0
        self.item = r[C_ITEMS + i] if r[C_ITEMS + i] in items.ITEMS else 0
        self.items = r[C_ITEM_COUNTS + i] if self.item else 0
        if self.item and not self.items:
            self.item = 0
        self.name = r[C_OBJ_NAMES + i]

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
    return _TITLES.get(r[C_TITLE], str(q)) if r else str(q)


# every item some quest asks for: monsters drop them only while a quest still needs them
QUEST_ITEMS = {o.item for q in QUESTS for o in objectives(q) if o.item}

# ground objects that give quest items (staticobject_quest_item_binding: proto, quest, item, ?), only
# the ones really placed in the world; the other items come from monsters
OBJECT_ITEMS = {}
for _p, _q, _item, _ in tables.load("staticobject_quest_item_binding")[1]:
    if _q in QUESTS and _p:
        OBJECT_ITEMS.setdefault(_p, []).append((_q, _item))
_SPAWNED = {r[1] for r in tables.load("staticobject_spawns")[1]}
FROM_OBJECTS = {qi for p, v in OBJECT_ITEMS.items() if p in _SPAWNED for qi in v}
# items that start a quest when they come into the bag (items col 75, e.g. letters)
START_ITEMS = {e: r[75] for e, r in items.ITEMS.items() if len(r) > 75 and isinstance(r[75], int) and r[75] in QUESTS}


def zone_block(zid):
    """u8 present + quests_zones row (id, map, 8 float): the objective's icon on the map."""
    z = ZONES.get(zid)
    if not zid or z is None:
        return b"\x00"
    return b"\x01" + struct.pack("<II8f", z[0], z[1], *z[2:10])


def in_zone(q, map_id, pos):
    z = ZONES.get(QUESTS[q][C_ZONE])
    if z is None:
        return False
    rad = max(z[6], z[8]) + ZONE_MARGIN
    return z[1] == map_id and (pos[0] - z[2]) ** 2 + (pos[2] - z[4]) ** 2 <= rad * rad


def drop_sources(o):
    """Creatures that drop the item: the ones of the same log position, else the monster database."""
    if o.creatures:
        return set(o.creatures)
    import loot
    return {e for e, d in loot.DB.items() if o.item in d.get("drops", ())}


_ZONE_SOURCES = {}


def ring_sources(q, o):
    """Creatures to mark for an item: its sources, or (no source known) the monsters of the objective's zone."""
    src = drop_sources(o)
    if src or (q, o.item) in FROM_OBJECTS:
        return src
    if q not in _ZONE_SOURCES:
        import world
        z = ZONES.get(QUESTS[q][C_ZONE])
        _ZONE_SOURCES[q] = {r[1] for r in world.spawns(z[1]) if world.hostile(r[1]) and in_zone(q, r[2], r[3:6])} if z else set()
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
        p = PREREQ.get(q)
        if p and p not in self.done() and not LESSONS.get(q, set()).intersection(self.done()) and not self.no_lesson(p):
            return None
        return self.hero.get("level", 1) >= QUESTS[q][C_MIN_LEVEL]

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
        avail = {q: self.available(q) for q in STARTERS.get(entry, [])}
        new = [q for q, yes in avail.items() if yes]
        if new:
            return STATUS_DAILY if all(QUESTS[q][C_REPEAT] & DAILY for q in new) else STATUS_AVAILABLE
        if any(str(q) in self.active() for q in FINISHERS.get(entry, [])):
            return STATUS_INCOMPLETE
        if False in avail.values():
            return STATUS_LOW_LEVEL
        return STATUS_NONE

    def status_packet(self, crs):
        return struct.pack("<B", len(crs)) + b"".join(struct.pack("<QI", cr.guid, self.status(cr.entry)) for cr in crs)

    def on_status(self, guid):
        cr = getattr(self.s, "creatures", {}).get(guid)
        if cr is not None and (cr.entry in STARTERS or cr.entry in FINISHERS):
            self.s.send(0x454, self.status_packet([cr]), quiet=True)

    def refresh(self):
        npcs = [cr for cr in getattr(self.s, "creatures", {}).values()
                if cr.entry in STARTERS or cr.entry in FINISHERS]
        for i in range(0, len(npcs), 200):
            self.s.send(0x454, self.status_packet(npcs[i:i + 200]))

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
            d += struct.pack("<IIII", r[C_TITLE], r[C_OBJECTIVE], r[C_LOG], r[C_INCOMPLETE_TEXT] or r[C_LOG])
        else:
            d += struct.pack("<III", r[C_TITLE], r[C_OBJECTIVE], r[C_OFFER])
        self.s.send(0x455, d + self.rewards(q))

    def on_talk(self, cr, log=log, follow_up=False):
        """Talking to an NPC: a quest to hand in first, then a new one, then one still running
        (follow_up: the client asks again after Accept / Complete, only offers and rewards)."""
        self.s.talk_npc = cr
        for q in FINISHERS.get(cr.entry, []):
            if self.complete(q):
                self.dialog(cr, q, DIALOG_REWARD)
                log(f"GS dialog: reward of quest {q} ({title(q)})")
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
        return d + b"".join(zone_block(r[C_ZONE + i]) for i in range(5))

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
                          quests_day=self.hero.get("quests_day", {}))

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
        self.s.send(0x456, struct.pack("<II", q, i) + self.entry(q) + struct.pack("<IQ", 0, npc))
        self.save()
        log(f"GS quest {q} accepted ({title(q)})")
        if self.complete(q):              # the items are already in the bag
            self.s.send(0x44f, struct.pack("<I", q))
        self.refresh()
        self.sync_objects()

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
        need = len(fixed_items(q)) + (1 if choices else 0)
        free = sum(1 for i in items.bag_range(self.hero) if i not in {it["slot"] for it in items.bag(self.hero)})
        if need > free:
            log(f"GS quest {q}: bag full")
            return
        for o in objectives(q):
            if o.item:
                self.take_items(o.item, o.items)     # the quest items go to the NPC
        del self.active()[str(q)]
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
        self.refresh()
        self.sync_objects()

    def take_items(self, entry, n):
        for it in [x for x in items.bag(self.hero) if x["entry"] == entry and x["slot"] in items.bag_range(self.hero)]:
            if n <= 0:
                break
            k = min(n, it.get("count", 1))
            items.take(self.s, it, k)
            n -= k

    # --- items and kills -------------------------------------------------------------------------
    def on_item(self, entry):
        """An item came into the bag: quest counters, and items that start a quest."""
        self.update_items()
        q = START_ITEMS.get(entry)
        if q is not None and self.available(q):
            log(f"GS {items.name(entry)} starts quest {q}")
            self.on_accept(0, q)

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
        return any(o.kills and entry in o.creatures for q in self.active() if int(q) in QUESTS
                   for o in objectives(int(q)))

    def on_kill(self, cr):
        changed = False
        for qs, k in self.active().items():
            q = int(qs)
            if q not in QUESTS:
                continue
            for o in objectives(q):
                if o.kills and cr.entry in o.creatures and k[o.i] < o.kills:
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

    def extra_loot(self, cr):
        """Quest items the killed monster leaves: if it is one of the item's sources, or (no source
        known) if its place is in the objective's zone. Never items that come from ground objects."""
        out = []
        for e, (q, o) in self.wanted().items():
            if (q, e) in FROM_OBJECTS:
                continue
            src = drop_sources(o)
            ok = cr.entry in src if src else in_zone(q, cr.map, cr.home)
            if ok and random.random() < DROP_CHANCE:
                out.append((e, 1))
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
                if o.kills and k[o.i] < o.kills:
                    out.update(o.creatures)
                if o.item and self.have(o) < o.items and (q, o.item) not in FROM_OBJECTS:
                    out.update(ring_sources(q, o))
        return out

    def sync_objects(self, reset=False):
        """S->C 0x450 / 0x451 (u32 type, u32 proto): the client highlights and lets the hero use only the
        ground objects whose proto is in the hero's list, and draws the blue ring under the creatures."""
        marked = set() if reset else getattr(self.s, "marked_objects", set())
        want = {(OBJECT_TYPE, p) for p in OBJECT_ITEMS if self.object_needs(p)}
        want |= {(CREATURE_TYPE, e) for e in self.prey()}
        for m in sorted(want - marked):
            self.s.send(0x450, struct.pack("<II", *m))
        for m in sorted(marked - want):
            self.s.send(0x451, struct.pack("<II", *m))
        if want != marked:
            log(f"GS useful to quests: objects {sorted(p for t, p in want if t == OBJECT_TYPE)}, "
                f"creatures {sorted(p for t, p in want if t == CREATURE_TYPE)}")
        self.s.marked_objects = want

    def use_object(self, guid):
        """Tap on a ground object a quest needs: gives the quest item, the object goes away for a while."""
        import objects
        o = objects.get(guid)
        if o is None or not o.available():
            return False
        x, _, z = self.hero.get("pos", (0, 0, 0))
        if (o.pos[0] - x) ** 2 + (o.pos[2] - z) ** 2 > USE_RANGE ** 2:
            log(f"GS object {o.id} too far")
            return False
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
        return True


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
