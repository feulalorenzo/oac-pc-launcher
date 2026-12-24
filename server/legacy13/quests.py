"""Quests and the NPCs that give/receive them (tables quests, creature_quest_starter, creature_quest_finisher).

Packets (worked out from OrderAndChaos.exe):
  C->S 0x500 QUEST_STATUS       u64 creature: the client asks for the icon to show over its head
  S->C 0x50a QUEST_STATUS       u8 n, n x (u64 creature, u32 state)  -> vfunc +0x308, field +0xf4
        state (0x140073630): 0 nothing, 1 quest of too high a level, 3 grey "?" (in progress),
        4/5 "!" (special/normal), 6/7 yellow "?" (special/normal, to hand in)
  S->C 0x50b QUEST_GET_QUEST    dialog window (0x1400a8860): u64 npc, u32 quest, u32, u32, u32 kind;
        kind 3 (in progress: Complete disabled), 4/5 (offer, Back/Accept), 6/7 (reward, Complete -> 0x503): u32 x 3 text ids
        (title +0xd0, +0xf0, body +0x110); kind 3 adds u32 text +0x170 and u32;
        then 24 u32, u32 (shown in the window), 4 reward lists (u32 n + n x (u64, item data))
  S->C 0x50c QUEST_ACCEPT_QUEST (0x1400a7aa0) u32 quest, u32 place in the log (0-11), log entry, u32 n, u64 npc, n x (u32, u32)
  S->C 0x50e QUEST_COMPLETE     (0x1400a8170) u32 quest, u32 n, u64 npc, n x (u32, u32)
  S->C 0x512 QUEST_UPDATE_KILL  u32 quest, u32 objective, u32 count  (0x1400cec70 -> +0x10 + i*4)
  S->C 0x515 QUEST_UPDATE_CANBEFINISH u32 quest
  C->S 0x504 QUEST_DROP         u32 place in the log, u32 quest (Drop button) -> S->C 0x511 same fields
Log entry (0x1400cf170), also in the hero data after the bag (0x140088340: u32 n, n x
(u32 quest, u32, entry)): u32, u32, u8, u32, u32, u8, u32 x 3 text ids, 4 objectives x (u32 done,
u32, u32, u32 creature, u32 required, u32, 4 u32, u32, u32, u32 text id), u32, 4 item lists
(u32 0), 4 u8, u8.
"""
import random
import struct

import loot
import tables

STATUS_NONE, STATUS_LOW_LEVEL, STATUS_INCOMPLETE, STATUS_AVAILABLE, STATUS_FINISHED = 0, 1, 3, 5, 7
DIALOG_COMPLETE, DIALOG_OFFER, DIALOG_REWARD = 3, 4, 6

# columns of quests.tbl
C_MIN_LEVEL, C_LEVEL, C_CLASSES, C_NEXT, C_PREV = 4, 5, 8, 16, 122   # 8: mask 1 << class (0 = all)
C_TITLE, C_OFFER, C_OBJECTIVE, C_LOG, C_DONE_TEXT, C_INCOMPLETE_TEXT = 24, 25, 26, 27, 28, 29
C_OBJ_NAMES = 31          # 31..34 name of each objective
C_ITEMS, C_ITEM_COUNTS = 35, 39   # 35..38 items to collect, 39..42 quantity
C_KILLS, C_KILL_COUNTS = 43, 63   # 43..46 creatures to kill, 63..66 quantity
C_MONEY, C_XP = 108, 109
C_ZONE = 19               # zone of the objective (quests_zones: id, map, x, y, z, ?, radius x, y, z)
DROP_CHANCE = 1.0 if loot.TEST else 0.6   # chance that a monster of the zone drops the quest's item
ZONE_MARGIN = 15.0        # metres beyond the zone's radius where the monsters still count

QUESTS = {r[0]: r for r in tables.load("quests")[1]}
def choice_items(q):
    r = QUESTS[q]
    return [(r[75 + i], r[81 + i] or 1) for i in range(6) if r[75 + i] in loot.ITEMS]


def fixed_items(q):
    r = QUESTS[q]
    return [(r[87 + i], r[91 + i] or 1) for i in range(4) if r[87 + i] in loot.ITEMS]


STARTERS, FINISHERS = {}, {}
for _npc, _q in tables.load("creature_quest_starter")[1]:
    if _q in QUESTS:
        STARTERS.setdefault(_npc, []).append(_q)
for _npc, _q in tables.load("creature_quest_finisher")[1]:
    if _q in QUESTS:
        FINISHERS.setdefault(_npc, []).append(_q)
PREREQ = {}   # quest -> previous quest: column 122, otherwise the one that names it as its next (col. 16)
for _q in QUESTS.values():
    if _q[C_NEXT] in QUESTS:
        PREREQ.setdefault(_q[C_NEXT], _q[0])
for _q in QUESTS.values():
    if _q[C_PREV] in QUESTS:
        PREREQ[_q[0]] = _q[C_PREV]


ZONES = {r[0]: r for r in tables.load("quests_zones")[1]}
KILL, ITEM = "kill", "item"
TURNIN_ZONE = True    # hand-in zone (column 23) at the end of the entry

# ground objects that give the quests' items (staticobject_quest_item_binding:
# static object proto, quest, item, ?). The monsters do not drop these items.
OBJECT_ITEMS = {}      # proto -> [(quest, item)]
for _p, _q, _item, _ in tables.load("staticobject_quest_item_binding")[1]:
    if _q in QUESTS and _p:
        OBJECT_ITEMS.setdefault(_p, []).append((_q, _item))
# only if the ground object really exists in the world; otherwise the monsters of the zone drop the item
_SPAWNED = {r[1] for r in tables.load("staticobject_spawns")[1]}
FROM_OBJECTS = {qi for p, v in OBJECT_ITEMS.items() if p in _SPAWNED for qi in v}


def objectives(q):
    """4 places of the log: (kind, entry, quantity, text id of the name); kills first,
    then the items to collect. Empty places = (None, 0, 0, 0)."""
    r = QUESTS[q]
    out = [(KILL, r[C_KILLS + i], r[C_KILL_COUNTS + i]) for i in range(4) if r[C_KILLS + i] and r[C_KILL_COUNTS + i]]
    out += [(ITEM, r[C_ITEMS + i], r[C_ITEM_COUNTS + i]) for i in range(4) if r[C_ITEMS + i] and r[C_ITEM_COUNTS + i]]
    out = [(k, e, n, r[C_OBJ_NAMES + i]) for i, (k, e, n) in enumerate(out[:4])]
    return out + [(None, 0, 0, 0)] * (4 - len(out))


def zone_block(zid):
    """Position of an objective for the map: u8 present + row of quests_zones ("uuffffffff").
    The client reads it at the end of the log entry (0x1400cf170 -> 0x1400ce070)."""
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


class Quests:
    def __init__(self, s, log):
        self.s, self.log = s, log

    @property
    def hero(self):
        return self.s.hero

    def active(self):
        return self.hero.setdefault("quests", {})       # "id" -> [counts x 4]

    def done(self):
        return self.hero.setdefault("quests_done", [])

    def complete(self, q):
        counts = self.active().get(str(q))
        if counts is None:
            return False
        return all(counts[i] >= n for i, (k, e, n, _) in enumerate(objectives(q)) if k)

    def available(self, q):
        """None if not available, otherwise True/False = level high enough."""
        if q in self.done() or str(q) in self.active():
            return None
        mask = QUESTS[q][C_CLASSES]
        if mask and not mask & (1 << self.hero.get("kind", 1)):
            return None
        p = PREREQ.get(q)
        if p and p not in self.done():
            return None
        return self.hero.get("level", 1) >= QUESTS[q][C_MIN_LEVEL]

    # --- icons over the head ------------------------------------------------------------------
    def status(self, entry):
        if any(self.complete(q) for q in FINISHERS.get(entry, [])):
            return STATUS_FINISHED
        avail = [self.available(q) for q in STARTERS.get(entry, [])]
        if True in avail:
            return STATUS_AVAILABLE
        if any(str(q) in self.active() for q in FINISHERS.get(entry, [])):
            return STATUS_INCOMPLETE
        if False in avail:
            return STATUS_LOW_LEVEL
        return STATUS_NONE

    def status_packet(self, crs):
        d = struct.pack("<B", len(crs))
        for cr in crs:
            d += struct.pack("<QI", cr.guid, self.status(cr.entry))
        return d

    def refresh(self):
        npcs = [cr for cr in getattr(self.s, "creatures", {}).values()
                if cr.entry in STARTERS or cr.entry in FINISHERS]
        for i in range(0, len(npcs), 200):
            self.s.send(0x50a, self.status_packet(npcs[i:i + 200]))

    def on_status(self, guid):
        cr = getattr(self.s, "creatures", {}).get(guid)
        if cr is not None:
            self.s.send(0x50a, self.status_packet([cr]))

    # --- dialog -------------------------------------------------------------------------------
    def rewards(self, q):
        # 24 u32 (not used by the client), u32 "Reward Money", then 4 item lists (0x1400a8860):
        # u32 n + n x (u64 guid, item data); 15 items at most in all.
        # The client sorts the items by their "slot" field (0x1402686d0): 5..10 = to choose from
        # (quests col 75..80, quantities 81..86), 11..14 = fixed (87..90 / 91..94), 0 = "Required".
        d = bytes(24 * 4) + struct.pack("<I", QUESTS[q][C_MONEY])
        for n, (base, lst) in enumerate(((11, fixed_items(q)), (5, choice_items(q)))):
            d += struct.pack("<I", len(lst))
            for i, (e, c) in enumerate(lst):
                it = {"id": 0xF000 + n * 16 + i, "entry": e, "count": c, "slot": base + i}
                d += struct.pack("<Q", loot.item_guid(it)) + loot.item_data(it)
        return d + bytes(2 * 4)

    def on_talk(self, guid):
        cr = getattr(self.s, "creatures", {}).get(guid)
        if cr is None:
            return
        self.s.talk_npc = cr
        r = None
        for q in FINISHERS.get(cr.entry, []):
            if self.complete(q):
                # kind 6 (reward): title, text, u32; its "Complete" sends 0x503
                r = QUESTS[q]
                d = struct.pack("<QIIII", guid, q, 0, 0, DIALOG_REWARD)
                d += struct.pack("<III", r[C_TITLE], r[C_DONE_TEXT], 0)
                self.s.send(0x50b, d + self.rewards(q))
                self.log(f"dialog: reward of quest {q}")
                return
        for q in STARTERS.get(cr.entry, []):
            if self.available(q):
                r = QUESTS[q]
                d = struct.pack("<QIIII", guid, q, 0, 0, DIALOG_OFFER)
                d += struct.pack("<III", r[C_TITLE], r[C_OBJECTIVE], r[C_OFFER])
                self.s.send(0x50b, d + self.rewards(q))
                self.log(f"dialog: offer of quest {q}")
                return
        for q in FINISHERS.get(cr.entry, []):
            if str(q) in self.active():
                # kind 3 (quest in progress): the client keeps the Complete button disabled (0x140267850)
                r = QUESTS[q]
                d = struct.pack("<QIIII", guid, q, 0, 0, DIALOG_COMPLETE)
                d += struct.pack("<III", r[C_TITLE], r[C_OBJECTIVE], r[C_LOG])
                d += struct.pack("<II", r[C_INCOMPLETE_TEXT] or r[C_LOG], 0)
                self.s.send(0x50b, d + self.rewards(q))
                self.log(f"dialog: quest {q} still in progress")
                return
        self.log(f"dialog: no quest for NPC {cr.entry}")

    # --- log ------------------------------------------------------------------------------
    def entry(self, q):
        r = QUESTS[q]
        counts = self.active().get(str(q), [0, 0, 0, 0])
        d = struct.pack("<IIBIIB", r[C_LEVEL], 0, 0, 0, 0, 0)
        d += struct.pack("<III", r[C_TITLE], r[C_OBJECTIVE], r[C_LOG])
        for i, (k, e, n, name) in enumerate(objectives(q)):
            # u32 killed (+0x10), u32 (+0x30), u32 collected (+0x20), u32 item (+0x2b0), u32 items
            # required (+0x2c0), u32 (+0x330), 4 u32 (+0x2d0), u32 (+0x320), u32 kills required
            # (+0x310), u32 name. The quest box (0x140268f40) shows +0x20/+0x2c0 for the items and
            # +0x10/+0x310 for the kills; 0x512 updates +0x10, 0x513 updates +0x20.
            if k == KILL:
                d += struct.pack("<6I", counts[i], 0, 0, 0, 0, 0) + struct.pack("<4I", e, 0, 0, 0)
                d += struct.pack("<III", 0, n, name)
            elif k == ITEM:
                d += struct.pack("<6I", 0, 0, counts[i], e, n, 0) + bytes(16) + struct.pack("<III", 0, 0, name)
            else:
                d += bytes(13 * 4)
        d += struct.pack("<I", 0) + bytes(4 * 4)
        # zones of the 4 objectives (columns 19-22) and hand-in zone (column 23): icons on the map
        d += b"".join(zone_block(r[C_ZONE + i]) for i in range(4)) + (zone_block(r[C_ZONE + 4]) if TURNIN_ZONE else b"\x00")
        return d

    def slot(self, q):
        """Place of the quest in the log (0-11): the client wants it next to the id
        (0x14007f3d0) and drops a quest put in a place that is already taken."""
        slots = self.hero.setdefault("quest_slots", {})
        for k in [k for k in slots if k not in self.active()]:
            del slots[k]
        if str(q) not in slots:
            used = set(slots.values())
            free = [i for i in range(12) if i not in used]
            if not free:
                return None
            slots[str(q)] = free[0]
        return slots[str(q)]

    def hero_block(self):
        qs = [(int(q), self.slot(q)) for q in self.active()]
        qs = [(q, i) for q, i in qs if i is not None]
        return struct.pack("<I", len(qs)) + b"".join(struct.pack("<II", q, i) + self.entry(q) for q, i in qs)

    def send_accept(self, q, npc=0):
        self.active()[str(q)] = self.active().get(str(q), [0, 0, 0, 0])
        i = self.slot(q)
        if i is None:
            del self.active()[str(q)]
            self.log(f"quest {q}: log full")
            return False
        self.s.send(0x50c, struct.pack("<II", q, i) + self.entry(q) + struct.pack("<IQ", 0, npc))
        return True

    def on_accept(self, q, guid=None):
        cr = getattr(self.s, "talk_npc", None)
        if q not in QUESTS or not self.available(q):
            self.log(f"quest {q} cannot be accepted")
            return
        npc = guid or (cr.guid if cr else 0)
        if not self.send_accept(q, npc):
            return
        self.log(f"quest {q} accepted ({self.title(q)})")
        self.update_items(silent=True)
        if self.complete(q):
            self.s.send(0x515, struct.pack("<I", q))
        self.refresh()
        self.sync_objects()

    def on_drop(self, slot, q):
        """Drop button of the log: removes the quest; 0x511 (u32 place, u32 quest) removes it
        from the client's log too (0x1400e5400). The counts start from zero if it is taken again."""
        slots = self.hero.get("quest_slots", {})
        slot = slots.get(str(q), slot)
        if str(q) in self.active():
            del self.active()[str(q)]
            slots.pop(str(q), None)
            self.log(f"quest {q} dropped ({self.title(q)})")
        self.s.send(0x511, struct.pack("<II", slot, q))
        self.sync_objects()
        self.refresh()
        self.s.save()

    def on_item(self, entry):
        """Items that start a quest when they are received (items col 75, e.g. letters of introduction)."""
        self.update_items()
        q = loot.ITEMS[entry][75]
        if q in QUESTS and self.available(q):
            self.log(f"{loot.name(entry)} starts quest {q}")
            self.on_accept(q)

    def on_finish(self, q, guid=None, choice=None):
        if not self.complete(q):
            self.log(f"quest {q} cannot be completed")
            return
        choices = choice_items(q)
        if choices and (choice is None or choice >= len(choices)):
            self.log(f"quest {q}: no reward chosen ({choice})")
            return
        need = len(fixed_items(q)) + (1 if choices else 0)
        if need > loot.free_count(self.s.hero):
            self.log(f"quest {q}: bag full")
            return
        cr = getattr(self.s, "talk_npc", None)
        for k, e, n, _ in objectives(q):
            if k == ITEM:
                self.s.take_item(e, n)          # the quest's items go to the NPC
        del self.active()[str(q)]
        self.hero.get("quest_slots", {}).pop(str(q), None)
        self.done().append(q)
        npc = guid or (cr.guid if cr else 0)
        self.s.send(0x50e, struct.pack("<IIQ", q, 0, npc))
        r = QUESTS[q]
        self.log(f"quest {q} completed: {r[C_XP]} experience, {r[C_MONEY]} copper")
        combat = getattr(self.s, "combat", None)
        if combat and r[C_XP]:
            combat.give_xp(r[C_XP])
        if r[C_MONEY]:
            self.s.give_money(r[C_MONEY])
        for e, c in ([choices[choice]] if choices else []) + fixed_items(q):
            self.s.give_item(e, c)
            self.log(f"reward: {loot.name(e)} x{c}")
        import currency
        currency.on_quest_done(self.s)
        self.refresh()
        self.sync_objects()

    def extra_loot(self, cr):
        """Items of the active quests that the killed monster drops (if it is in the objective's zone)."""
        out = []
        for qs, counts in self.active().items():
            q = int(qs)
            for i, (k, e, n, _) in enumerate(objectives(q)):
                if (k == ITEM and counts[i] < n and (q, e) not in FROM_OBJECTS and in_zone(q, cr.map, cr.pos)
                        and random.random() < DROP_CHANCE):
                    if e in loot.ITEMS:
                        out.append((e, 1))
        return out

    # --- objects on the ground -----------------------------------------------------------------
    def object_needs(self, proto):
        """Items of the active quests (not complete yet) that the ground object can give."""
        out = []
        for q, item in OBJECT_ITEMS.get(proto, []):
            counts = self.active().get(str(q))
            if counts is None:
                continue
            for i, (k, e, n, _) in enumerate(objectives(q)):
                if k == ITEM and e == item and counts[i] < n:
                    out.append((q, item))
        return out

    def sync_objects(self, reset=False):
        """S->C 0x516/0x517 (u32 kind 0x12, u32 proto): the client makes clickable (and highlights)
        only the ground objects whose proto is in the hero's list (+0x8970, 0x14007f850)."""
        marked = getattr(self.s, "marked_objects", set())
        if reset:
            marked = set()
        want = {p for p in OBJECT_ITEMS if self.object_needs(p)}
        for p in want - marked:
            self.s.send(0x516, struct.pack("<II", 0x12, p))
        for p in marked - want:
            self.s.send(0x517, struct.pack("<II", 0x12, p))
        if want != marked:
            self.log(f"ground objects useful to the quests: {sorted(want)}")
        self.s.marked_objects = want

    def update_items(self, silent=False):
        """Counts the quests' items in the bag (after collecting or handing in)."""
        bag = self.hero.get("bag", [])
        for qs, counts in self.active().items():
            q = int(qs)
            was = self.complete(q)
            for i, (k, e, n, _) in enumerate(objectives(q)):
                if k != ITEM:
                    continue
                have = min(n, sum(it["count"] for it in bag if it["entry"] == e))
                if have != counts[i]:
                    counts[i] = have
                    if not silent:
                        self.s.send(0x513, struct.pack("<IIIB", q, i, have, 0))   # QUEST_UPDATE_LOOT
                        self.log(f"quest {q}: {have}/{n} {loot.name(e)}")
            if self.complete(q) != was and not silent:
                if self.complete(q):
                    self.s.send(0x515, struct.pack("<I", q))
                self.refresh()
        if not silent:
            self.sync_objects()

    def on_kill(self, entry):
        for qs, counts in self.active().items():
            q = int(qs)
            changed = False
            for i, (k, e, n, _) in enumerate(objectives(q)):
                if k == KILL and e == entry and counts[i] < n:
                    counts[i] += 1
                    changed = True
                    self.s.send(0x512, struct.pack("<III", q, i, counts[i]))
                    self.log(f"quest {q}: {counts[i]}/{n}")
            if changed and self.complete(q):
                self.s.send(0x515, struct.pack("<I", q))
                self.refresh()

    @staticmethod
    def title(q):
        return _titles.get(QUESTS[q][C_TITLE], str(q))


_titles = {r[0]: r[-1] for r in tables.load("String_Quest_en")[1]}
