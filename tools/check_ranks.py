#!/usr/bin/env python3
"""The skills of the talents grow with the level, leave the bar with their talent, and the cooldowns hold.

  OAC_OBB=main....obb python3 tools/check_ranks.py
"""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "server"))
import classfx  # noqa: E402
import merchants  # noqa: E402
import mounts  # noqa: E402
import skills  # noqa: E402
import spells  # noqa: E402
import talents  # noqa: E402

SPLIT = 113                                                  # the talent of Split Shot


def ranger(level, ups=(SPLIT,), **more):
    return {"id": 1, "kind": 3, "mastery": 130, "level": level, "talents": list(ups), **more}


for level, rank in ((15, 17084), (21, 17084), (22, 18154), (63, 18159), (64, 18160), (72, 18584), (75, 18584)):
    c = ranger(level, slots=[17084, 0, 0, 0, 0, 0], shortcuts={"3": [17084, 0, 0]})
    assert skills.from_talents(c) == [rank] and [s for s in skills.known(c) if skills.same(s, rank)] == [rank], level
    assert skills.bar(c)[0] == rank and skills.shortcuts(c)[3] == (rank, 0, 0), level
c = ranger(75, (), slots=[18584, 0, 0, 0, 0, 0])             # talents reset
assert 18584 not in skills.known(c) and 18584 not in skills.bar(c)

classes = {t: k for k, r in talents.CLASSES.items() for t in r[3:5] if t}
for up, r in talents.UPGRADES.items():                       # every talent of every class, at its level and at 75
    for level in (r[4], 75) if r[3] in classes else ():
        c = {"id": 1, "kind": classes[r[3]], "mastery": r[3], "level": level, "talents": [up]}
        for s in skills.from_talents(c) + talents.spells(c):
            assert s in classfx.MINE and skills.SPELLS[s][skills.C_LEVEL] <= max(level, 65 if c["kind"] == 5 else 0), (up, level, s)
        skills.spell_init(c)

for npc in (4870, 4871, 4872, 4873):                         # the trainers: the Reset Scroll is left, no old books
    goods = [r[2] for _, rows, _ in merchants.priced_tabs(npc) for r in rows]
    assert goods and not any(mounts.learn_spells_of(e) for e in goods), npc


class Session:
    hero = ranger(75)

    def send(self, *a):
        pass


now = [100.0]
time.monotonic = lambda: now[0]
cd, casts = spells.Cooldowns(Session()), 0
while now[0] < 120:                                          # as fast as it lets in: one every 2 s, not every 1.5
    if cd.ready(Session.hero, 18584)[0]:
        cd.start_global(18584)
        cd.start(Session.hero, 18584)
        casts += 1
    now[0] += 0.05
assert casts <= 11, casts
print("ranks and cooldowns: ok")
