"""Trade between two players (client 4.2.5, DlgTrade).

  C->S 0x687  u64 other, u32 action [, u8]: 1 ask (player menu, 0x5a4088), 2 accept (0x5a4214), 3 refuse
              (0x5a43a0; the client does it by itself when busy or for an ignored player), 4 + u8 Confirm
              pressed / taken back (0x5a452c), 5 close (0x5a4714)
  C->S 0x688  what one offers (0x5c4ce0): u64 other, u32 copper, 6 u32 bag positions (-1 = empty), u8.
              Not sent while somebody has confirmed.
  S->C 0x685  u64 other, u32 state (jump table 0x1182f80): 1 asked, 2 started (to who
              asked only: the client that accepts opens the window by itself), 3 refused, 4 + u8 the other's
              Confirm, 5 canceled, 6 + u32 failed (2 = the bag is full), 7 done
  S->C 0x686  (0x5a506c) u64 other, u32 copper, u32 n, n x (u32 place 0..5, u64 item, item data); clears both Confirms

Bound and quest items stay where they are (items.bound; the client refuses them too). Our guess: how near
the two must be.
"""
import struct
import time

import group
import items
import loot
from common import log

ASK, ACCEPT, REFUSE, LOCK, CLOSE = 1, 2, 3, 4, 5
ASKED, STARTED, REFUSED, LOCKED, CANCELED, FAILED, DONE = 1, 2, 3, 4, 5, 6, 7
BAG_FULL = 2
PLACES, EMPTY = 6, 0xffffffff
RANGE = 15.0
ASK_S = 60.0
MAX_MONEY = 0x7fffffff
BUSY, TOO_FAR = 0xa013, 0xa010

ASKS = {}       # asked character id -> (id of who asks, when)
TRADES = {}     # character id -> Trade


def near(a, b):
    p, q = a.hero.get("pos", (0, 0, 0)), b.hero.get("pos", (0, 0, 0))
    return a.hero.get("map", 1) == b.hero.get("map", 1) and getattr(a, "visible", False) \
        and getattr(b, "visible", False) and (p[0] - q[0]) ** 2 + (p[2] - q[2]) ** 2 <= RANGE ** 2


def state(s, other, n, extra=b""):
    s.send(0x685, struct.pack("<QI", other.hero_guid, n) + extra)


class Trade:
    def __init__(self, a, b):
        self.sides = {a: [0, {}], b: [0, {}]}       # session -> [copper, {place: item id}]
        self.locked = set()
        for s in (a, b):
            TRADES[s.hero["id"]] = self

    def other(self, s):
        return next(x for x in self.sides if x is not s)

    def end(self, n, extra=b"", but=None):
        for s in self.sides:
            TRADES.pop(s.hero["id"], None)
        for s in self.sides:
            if s is not but:
                state(s, self.other(s), n, extra)

    def goods(self, s):
        """[(place, item)] of the offer of `s`, None if something is no longer in the bag."""
        have = {it["id"]: it for it in items.bag(s.hero) if items.in_bag(s.hero, it["slot"])}
        out = []
        for place, (iid, count) in self.sides[s][1].items():
            it = have.get(iid)
            if it is None or it.get("count", 1) != count or items.bound(it):
                return None
            out.append((place, it))
        return out

    def offer(self, s, copper, slots):
        if self.locked:
            return
        places, used = {}, set()
        for place, slot in enumerate(slots):
            it = next((x for x in items.bag(s.hero) if x["slot"] == slot), None) if slot != EMPTY else None
            if it is None or not items.in_bag(s.hero, slot) or it["id"] in used or items.bound(it):
                continue
            used.add(it["id"])
            places[place] = (it["id"], it.get("count", 1))
        self.sides[s] = [min(copper, loot.money(s.hero)), places]
        goods = self.goods(s) or []
        self.other(s).send(0x686, struct.pack("<QII", s.hero_guid, self.sides[s][0], len(goods))
                           + b"".join(struct.pack("<IQ", place, items.guid(it)) + items.data(it) for place, it in goods))

    def lock(self, s, on):
        (self.locked.add if on else self.locked.discard)(s)
        state(self.other(s), s, LOCKED, struct.pack("<B", on))
        if len(self.locked) == 2:
            self.exchange()

    def exchange(self):
        a, b = self.sides
        ga, gb = self.goods(a), self.goods(b)
        ma, mb = self.sides[a][0], self.sides[b][0]
        ca, cb = loot.money(a.hero), loot.money(b.hero)
        if ga is None or gb is None or not near(a, b) or ma > ca or mb > cb \
                or ca - ma + mb > MAX_MONEY or cb - mb + ma > MAX_MONEY:
            log("trade: failed")
            return self.end(FAILED, struct.pack("<I", 0))
        for s, out, come in ((a, ga, gb), (b, gb, ga)):
            if not items.fits(s.hero, [it["entry"] for _, it in come], [it["entry"] for _, it in out]):
                log(f"trade: the bag of {s.hero['name']} is full")
                return self.end(FAILED, struct.pack("<I", BAG_FULL))
        ga, gb = [dict(it) for _, it in ga], [dict(it) for _, it in gb]
        for s, out in ((a, ga), (b, gb)):
            for it in out:
                items.take(s, next(x for x in s.hero["bag"] if x["id"] == it["id"]))
        for s, come in ((a, gb), (b, ga)):
            for it in come:
                items.receive(s, it)
        for s, diff in ((a, mb - ma), (b, ma - mb)):
            if diff:
                loot.give_money(s, diff)
            items.refresh(s)
        log(f"trade: {a.hero['name']} gives {[items.name(i['entry']) for i in ga]} + {ma}, "
            f"{b.hero['name']} gives {[items.name(i['entry']) for i in gb]} + {mb}")
        self.end(DONE)


# ---------------------------------------------------------------------- the player's requests
def on_action(s, p):
    guid, action = struct.unpack_from("<QI", p)
    me, cid = s.hero["id"], guid & 0xffffffff
    t = TRADES.get(me)
    if action == ASK:
        return ask(s, cid)
    if action in (ACCEPT, REFUSE):
        other = group.online(cid)
        asked = ASKS.get(me)
        mine = asked is not None and asked[0] == cid
        if mine:
            del ASKS[me]
        if action == REFUSE:
            if mine and other is not None:
                state(other, s, REFUSED)
            return
        if t is not None and t.other(s).hero["id"] == cid:
            return                              # accepted twice
        code = None if mine and time.monotonic() - asked[1] <= ASK_S else group.OFFLINE
        if other is None:
            code = group.OFFLINE
        elif t is not None or cid in TRADES:
            code = BUSY
        elif not near(s, other):
            code = TOO_FAR
        if code is not None:                    # who accepts has its window open already: close it
            group.error(s, code)
            s.send(0x685, struct.pack("<QI", guid, CANCELED))
            if mine and other is not None:
                state(other, s, REFUSED)
            return
        Trade(other, s)
        state(other, s, STARTED)                # not to `s`: a second opening closes the bag beside the window
        log(f"trade: {other.hero['name']} and {s.hero['name']}")
        return
    if t is None or t.other(s).hero["id"] != cid:
        return
    if action == LOCK:
        t.lock(s, len(p) > 12 and bool(p[12]))
    elif action == CLOSE:
        log(f"trade: closed by {s.hero['name']}")
        t.end(CANCELED)


def ask(s, cid):
    other, me = group.online(cid), s.hero["id"]
    if other is None:
        return group.error(s, group.OFFLINE)
    if other is s:
        return
    if not near(s, other):
        return group.error(s, TOO_FAR)
    old = ASKS.get(cid)
    waiting = old is not None and time.monotonic() - old[1] < ASK_S and old[0] != me and group.online(old[0])
    if me in TRADES or cid in TRADES or waiting:
        return group.error(s, BUSY)
    if me in (other.hero.get("ignored") or []):
        return state(s, other, REFUSED)
    ASKS[cid] = (me, time.monotonic())
    state(other, s, ASKED)


def on_offer(s, p):
    t = TRADES.get(s.hero["id"])
    guid, copper, *slots = struct.unpack_from(f"<QI{PLACES}I", p)
    if t is not None and t.other(s).hero_guid == guid:
        t.offer(s, copper, slots)


def leave(s):
    """Load screen, Main Menu, disconnection."""
    c = getattr(s, "hero", None)
    if c is None:
        return
    ASKS.pop(c["id"], None)
    t = TRADES.get(c["id"])
    if t is not None and s in t.sides:
        t.end(CANCELED, but=s)
