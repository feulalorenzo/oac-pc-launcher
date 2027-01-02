#!/usr/bin/env python3
"""Presses "Pick All" the way the client does, with several corpses around (no game files needed):
python3 tools/check_loot.py"""
import os
import struct
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for name in ("combat", "creaturedb", "items", "lostbosses", "pets", "tables", "achievements", "events", "characters", "group"):
    sys.modules[name] = MagicMock()
import items  # noqa: E402
import tables  # noqa: E402

bag = []
items.ITEMS = {}
items.guid = lambda it: it["id"]
items.data = lambda it: struct.pack("<I", it["slot"])
items.give = lambda s, entry, count: bag.append(entry) or True
tables.load = lambda name: (None, [])
import loot  # noqa: E402


def pick_all(corpses, each, money=0, **flags):
    """What is in the bag after one Pick All, and the corpses left."""
    bag.clear()
    sent = []
    s = SimpleNamespace(hero={"id": 1, "name": "A", "money": 0}, hero_guid=9, send=lambda op, p, **k: sent.append((op, p)))
    mine = loot.of(s)
    for g in range(corpses):
        mine.corpses[100 + g] = {"corpse": 100 + g, "money": money, "map": 1, "pos": (g, 0, 0), "who": [s],
                                 "items": [{"entry": 100 * g + i, "count": 1, **flags} for i in range(each)]}
    mine.open(100)
    p = next(p for op, p in sent if op == 0x304)
    corpse, coins, n = struct.unpack_from("<QIB", p)
    assert n <= 21, n                                   # the client's buffer (0x558680)
    if coins:
        mine.take(corpse, loot.ALL)
    for k in range(n):
        _, position, state = struct.unpack_from("<QII", p, 13 + 16 * k)
        if state == 0:
            mine.take(corpse, position)
    return sorted(bag), len(mine.corpses)


every = [100 * g + i for g in range(3) for i in range(2)]
assert pick_all(3, 2) == (every, 0)
assert pick_all(3, 2, money=5) == (every, 0)
assert len(pick_all(15, 2)[0]) == 21                    # the rest stays on its corpses
assert pick_all(3, 2, leader=1) == ([], 3)              # leader allotment: one by one
print("loot ok")
