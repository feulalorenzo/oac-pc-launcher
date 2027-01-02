#!/usr/bin/env python3
"""The ranks of the skills of the talents come from the books, they leave the bar with their talent, and the cooldowns hold.

  OAC_OBB=main....obb python3 tools/check_ranks.py
"""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "server"))
import characters  # noqa: E402
import classfx  # noqa: E402
import merchants  # noqa: E402
import mounts  # noqa: E402
import skills  # noqa: E402
import spells  # noqa: E402
import talents  # noqa: E402

SPLIT = 113                                                  # the talent of Split Shot


def ranger(level, ups=(SPLIT,), **more):
    return {"id": 1, "kind": 3, "mastery": 130, "level": level, "talents": list(ups), **more}


for books, rank in (((), 17084), ((18154,), 18154), ((18157, 18154), 18157)):      # never with the level alone
    c = ranger(75, slots=[17084, 0, 0, 0, 0, 0], shortcuts={"3": [17084, 0, 0]}, learned=list(books))
    level = books
    assert skills.from_talents(c) == [rank] and [s for s in skills.known(c) if skills.same(s, rank)] == [rank], level
    assert skills.bar(c)[0] == rank and skills.shortcuts(c)[3] == (rank, 0, 0), level
c = ranger(75, (), slots=[18160, 0, 0, 0, 0, 0], learned=[18160])             # talents reset
assert 18160 not in skills.known(c) and 18160 not in skills.bar(c)
c["talents"] = [SPLIT]                                       # taken again: what was read stays
assert skills.from_talents(c) == [18160]

classes = {t: k for k, r in talents.CLASSES.items() for t in r[3:5] if t}
for up, r in talents.UPGRADES.items():                       # every talent of every class, at its level and at 75
    for level in (r[4], 75) if r[3] in classes else ():
        c = {"id": 1, "kind": classes[r[3]], "mastery": r[3], "level": level, "talents": [up]}
        for s in skills.from_talents(c) + talents.spells(c):
            assert s in classfx.MINE and skills.SPELLS[s][skills.C_LEVEL] <= max(level, 65 if c["kind"] == 5 else 0), (up, level, s)
        skills.spell_init(c)


class Session:
    hero = ranger(75)

    def send(self, *a):
        pass


# the books: the trainers sell them, each teaches its rank to who has the talent and the level
characters.update = lambda *a, **k: None
goods = {r[2] for n in (4870, 4872, 4873) for _, rows, _ in merchants.priced_tabs(n) for r in rows}
taught = {e: skills.BOOKS[mounts.learn_spells_of(e)[0]] for e in goods if mounts.learn_spells_of(e)}
assert [taught[e] for e in range(6952, 6959)] == list(range(18154, 18161))       # Split Shot II-VIII
for hero, book, ok in ((ranger(75, ()), 6952, False), (ranger(21), 6952, False), (ranger(22), 6952, True),
                       (ranger(75, learned=[18156]), 6953, False), (ranger(75, learned=[18156]), 6958, True)):
    s = Session()
    s.hero = hero
    before = skills.from_talents(hero)
    assert mounts.learn(s, mounts.learn_spells_of(book), book) == ok, book
    assert skills.from_talents(hero) == ([taught[book]] if ok else before), book
read = set()
for up, r in talents.UPGRADES.items():                       # every book on sale can be read by someone
    for s in skills.given(up) if r[3] in classes else ():
        for e in [e for e, x in taught.items() if skills.same(x, s)]:
            h = Session()
            h.hero = {"id": 1, "kind": classes[r[3]], "mastery": r[3], "level": 75, "talents": [up]}
            assert mounts.learn(h, mounts.learn_spells_of(e), e) and taught[e] in skills.known(h.hero), (up, e)
            read.add(e)
assert read == set(taught), set(taught) - read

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
