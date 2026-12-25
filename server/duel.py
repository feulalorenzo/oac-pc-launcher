"""Duels between two players, anywhere in the open (client 4.2.5; the packets are read by 0x562f98).

  C->S 0x196 ASK      u64 player ("You have asked %s to duel.", 0x56f3c8)
  S->C 0x197 ASKED    u64 challenger: the window "%s wants to duel with you", 10 seconds to answer
  C->S 0x198 ANSWER   u64 challenger, u8 1 accepted, u8 1 answered / 0 the client could not ask
  S->C 0x199 REFUSED  u64 player
  S->C 0x19a READY    u64 who accepted, float x, float z of the middle of the area; the count is at 5
  S->C 0x19b TICK     no data: the next number on the screen
  S->C 0x19c START    u64 opponent ("Start!")
  C->S 0x19f LEFT     no data: 10 seconds out of the area, 40 m around the middle (the client watches it, 0x2da6b8)
  S->C 0x19d END      no data
  S->C 0x1a0 CANCELED no data
  S->C 0x1a1 WON      str winner, str loser: "%s just defeated %s in a duel!"
The client lets the hero attack its opponent when both have bit 8 in the unit field 0x42 (0x2da774).

As in the original nobody dies: who is left with 1 life has lost, and so has who leaves. Who is killed by
a monster meanwhile has lost too. Our choices: 30 m to ask, no duels in dungeons and arenas, no prize.
"""
import asyncio
import struct

import group
from chat import pstr
from common import log

ASKED, REFUSED, READY, TICK, START, END, CANCELED, WON = 0x197, 0x199, 0x19a, 0x19b, 0x19c, 0x19d, 0x1a0, 0x1a1
NOT_HERE, TOO_FAR, NOBODY, ALREADY, BUSY = 0xa00d, 0xa010, 0xa011, 0xa012, 0xa013      # texts 0x2055...
FLAGS, DUELIST = 0x42, 8
ASK_RANGE = 30.0
ANSWER_S = 15.0             # the client refuses by itself after 10
COUNT = 5

DUELS = {}                  # character id -> Duel, from the request on


class Duel:
    def __init__(self, asker, asked):
        self.asker, self.asked = asker, asked
        self.ids = (asker.hero["id"], asked.hero["id"])
        self.accepted = self.fighting = False
        for i in self.ids:
            DUELS[i] = self
        self.task = asyncio.ensure_future(self.expire())

    def both(self):
        return self.asker, self.asked

    def other(self, s):
        return self.asked if s is self.asker else self.asker

    def tell(self, op, data=b""):
        for s in self.both():
            if getattr(s, "hero", None) is not None:
                s.send(op, data, relay=False)

    async def expire(self):
        await asyncio.sleep(ANSWER_S)
        self.close()

    async def run(self):
        for _ in range(COUNT):
            self.tell(TICK)
            await asyncio.sleep(1)
        self.fighting = True
        self.flag(DUELIST)
        for s in self.both():
            s.send(START, struct.pack("<Q", self.other(s).hero_guid), relay=False)
        log(f"duel: {self.asker.hero['name']} against {self.asked.hero['name']}")

    def flag(self, value):
        import combat
        for s in self.both():
            self.tell(0x9e, combat.value_update(s.hero_guid, {FLAGS: value}))

    def close(self):
        self.task.cancel()
        for i in self.ids:
            if DUELS.get(i) is self:
                del DUELS[i]

    def cancel(self):
        """Before the start: nobody wins."""
        self.close()
        if self.accepted:
            self.tell(END)
        self.tell(CANCELED)

    def finish(self, loser):
        import classfx
        import gs
        import players
        winner = self.other(loser)
        self.close()
        self.fighting = False
        self.flag(0)
        self.tell(END)
        for s in self.both():
            f = gs.fight(s)
            f.stop_auto()
            players.update(s)
            classfx.free(f)             # what the opponent left on it: stuns, slows, damage over time
        text = pstr(winner.hero["name"]) + pstr(loser.hero["name"])
        for s in {*self.both(), *players.seen_by(winner), *players.seen_by(loser)}:
            s.send(WON, text, relay=False)
        log(f"duel: {winner.hero['name']} defeats {loser.hero['name']}")


def flagged(s):
    """0x9e: this hero is a duelist."""
    import combat
    return combat.value_update(s.hero_guid, {FLAGS: DUELIST})


def of(s):
    return DUELS.get(s.hero["id"]) if getattr(s, "hero", None) is not None else None


def opponent(s):
    """The session this one is fighting a duel with now, or None."""
    d = of(s)
    return d.other(s) if d is not None and d.fighting else None


def allowed(s):
    import arena
    import dungeon
    return arena.match_of(s) is None and s.hero.get("map", 1) not in dungeon.DUNGEON_MAPS


def near(a, b):
    p, q = a.hero["pos"], b.hero["pos"]
    return a.hero.get("map", 1) == b.hero.get("map", 1) \
        and (p[0] - q[0]) ** 2 + (p[2] - q[2]) ** 2 <= ASK_RANGE ** 2


def problem(s, x):
    """Error code that keeps these two from a duel, or None."""
    import friends
    import gs
    if x is None or x is s or not getattr(x, "visible", False):
        return NOBODY
    if not allowed(s) or not allowed(x):
        return NOT_HERE
    if not near(s, x):
        return TOO_FAR
    if gs.fight(s).dead or gs.fight(x).dead or friends.ignores(x, s):
        return BUSY
    return None


def on_ask(s, p):
    x = group.online(struct.unpack_from("<Q", p)[0] & 0xffffffff)
    d = of(s)
    if d is not None and x is d.asker and not d.accepted:      # they asked each other
        return accept(d)
    if d is not None and (d.accepted or x is d.other(s)):
        return group.error(s, ALREADY)
    why = problem(s, x) or (BUSY if of(x) is not None else None)
    if why:
        return group.error(s, why)
    if d is not None:
        d.close()
    Duel(s, x)
    x.send(ASKED, struct.pack("<Q", s.hero_guid), relay=False)
    log(f"duel: {s.hero['name']} asks {x.hero['name']}")


def on_answer(s, p):
    asker, yes, answered = struct.unpack_from("<QBB", p)
    d = of(s)
    if d is None or d.accepted or s is not d.asked or d.asker.hero_guid != asker:
        return
    if yes:
        return accept(d)
    d.close()
    if answered:
        d.asker.send(REFUSED, struct.pack("<Q", s.hero_guid), relay=False)
    else:
        group.error(d.asker, BUSY)


def accept(d):
    why = problem(d.asker, d.asked)
    if why:
        d.close()
        for s in d.both():
            group.error(s, why)
        return
    d.accepted = True
    d.task.cancel()
    p, q = d.asker.hero["pos"], d.asked.hero["pos"]
    d.tell(READY, struct.pack("<Qff", d.asked.hero_guid, (p[0] + q[0]) / 2, (p[2] + q[2]) / 2))
    d.task = asyncio.ensure_future(d.run())


def leave(s, p=b""):
    """Out of the area, another map, disconnected or killed by somebody else."""
    d = of(s)
    if d is None:
        return
    if d.fighting:
        d.finish(s)
    elif d.accepted:
        d.cancel()
    else:
        d.close()


HANDLERS = ((0x196, on_ask, 8), (0x198, on_answer, 10), (0x19f, leave, 0))
