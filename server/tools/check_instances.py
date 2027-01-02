#!/usr/bin/env python3
"""Who is taken out of a dungeon and how long its run lasts (no game files needed):
python3 tools/check_instances.py"""
import os
import sys
import types
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for name in ("tables", "characters", "teleport", "gs", "loot", "achievements", "world", "objects", "lostbosses"):
    sys.modules[name] = MagicMock()
import tables  # noqa: E402

tables.load = lambda name: (None, [[1, 0, 1, 0, 1], [14, 0, 2, 0, 20], [15, 0, 2, 0, 30]])
import chat  # noqa: E402
import dungeon  # noqa: E402
import group  # noqa: E402
import gs  # noqa: E402
import instances  # noqa: E402
import lostbosses  # noqa: E402
import objects  # noqa: E402
import teleport  # noqa: E402
import world  # noqa: E402

world._live, world.AWAY, objects._live, lostbosses._turn = {}, set(), {}, {}
group.asyncio = MagicMock()
group.pstr = lambda text: b""
clock = [1000.0]
instances.time = types.SimpleNamespace(monotonic=lambda: clock[0])
teleport.way_out = lambda c: (1, "outside", 1, 5.0, 6.0, 7.0)


def go(s, map_id, pos=(0, 0, 0)):
    s.hero["map"] = instances.place(s, map_id)


teleport.go = go
gs.on_revive_cemetery = lambda s, p: go(s, 1)
gs.fight = lambda s: s.fight


def hero(cid):
    fight = types.SimpleNamespace(dead=False, hp=1, max_hp=1, power=types.SimpleNamespace(cur=1, max=1))
    s = types.SimpleNamespace(hero={"id": cid, "name": f"H{cid}", "map": 1}, fight=fight, hero_guid=cid,
                              send=lambda *a, **k: None)
    chat.ONLINE[cid] = s
    return s


def leave(s):                   # the order of gs.leave_world
    instances.seen(s)
    del chat.ONLINE[s.hero["id"]]
    group.on_leave(s)


def back(s):                    # the order of gs.on_char_login
    s.hero["map"] = int(s.hero["map"])
    instances.outside(s.hero)
    s.hero["map"] = instances.place(s, s.hero["map"])
    chat.ONLINE[s.hero["id"]] = s


def run(s):
    return instances.run_of(s.hero["map"])


def enter(s, map_id=14):
    go(s, map_id)
    return run(s)


# alone: out after a disconnection, same run within 5 minutes, another one later
a = hero(1)
first = enter(a)
assert first
clock[0] += 1000                # a long time inside does not count
leave(a)
clock[0] += 299
back(a)
assert a.hero["map"] == 1 and a.hero["pos"] == [5.0, 6.0, 7.0] and not run(a)
assert enter(a) == first
go(a, 1)
clock[0] += 200
assert enter(a) == first        # coming back stops the count
go(a, 1)
clock[0] += 301
second = enter(a)
assert second != first and first not in instances.RUNS

# the difficulty: the same again changes nothing, another one starts over; not from inside
dungeon.on_set_mode(a, dungeon.LEGEND)
assert dungeon.mode(a.hero) == dungeon.NORMAL
go(a, 1)
dungeon.on_set_mode(a, dungeon.NORMAL)
assert enter(a) == second
go(a, 1)
dungeon.on_set_mode(a, dungeon.LEGEND)
third = enter(a)
assert third != second
go(a, 1)

# a team: who disconnects finds the run of the others, who leaves is out even if dead or the only one inside
b, c = hero(2), hero(3)
g = group.Group(a)
g.add(b)
g.add(c)
r = enter(a)
assert enter(b) == enter(c) == r
leave(b)
clock[0] += 3000
back(b)
assert not run(b) and enter(b) == r
go(b, 1)
dungeon.on_set_mode(b, dungeon.LEGEND)      # somebody is inside: the run of the team stays
assert enter(b) == r
c.fight.dead = True
g.remove(3)
assert not run(c) and enter(c) != r
go(a, 1)
go(c, 1)
g.add(c)
g.remove(2)
assert not run(b) and run(a) == 0 and enter(a) == r

# everybody disconnects: the team ends, its run waits for them
assert enter(c) == r
for s in (a, c):
    leave(s)
assert not group.GROUPS
for s in (a, c):
    back(s)
assert not run(a) and enter(a) == enter(c) == r

# the reset, twice: nobody inside
go(a, 1)
go(c, 1)
g = group.Group(a)
g.add(c)
instances.reset(a)
assert g.run == 0
said = []
chat.system = lambda s, text: said.append(text)
instances.reset(a)
assert said == ["All dungeons have been reset."]
assert enter(a) == enter(c) != r
print("instances: all right")
