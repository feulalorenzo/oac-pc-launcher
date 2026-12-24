"""Auction house (client 4.2.5, DlgAuction), opened by the auctioneers (creature flag 0x200000).

  C->S 0x806  empty: an auctioneer was tapped (0x2d3a14)            -> S->C 0x811 empty: the window opens
  C->S 0x801  sell (0x57e3b0): u64 item, u32 1 (stacks), u32 starting bid, u32 fixed price (0 = none),
              u32 seconds (12, 24 or 48 hours), u32 0, u32 0        -> 0x80d
  C->S 0x802  u32 auction: cancel                                   -> 0x80e
  C->S 0x803  u32 auction, u32 price: bid                           -> 0x80f
  C->S 0x804  u32 auction: buy at the fixed price                   -> 0x810
  C->S 0x800  list (0x57dce8): 6 x (u32 field, u32 value) conditions, u32 column to sort by, u32 first,
              u32 how many (25), u8 descending                      -> 0x80c
              fields: 2 lowest level, 3 highest level, 4 quality, 7 seller, 8 bidder, 10 auction,
              11 type, 12 sub-type (places in the client's two lists: TYPES)
              columns: 1 time left, 2 level, 4 quality, 5 bid, 6 fixed price, 7 seller
  S->C 0x80c  (0x55fe84) u32 how many in all, u32 n, n x record (0x56d1fc): u32 auction, 2 u32, u32 level,
              u32, u32 bid, u32 fixed price, 2 u32, u32 seconds left, u32 bidder, 2 u32, str seller, str,
              u32, u64 item, item data
  S->C 0x80d..0x810  u32 result: 1 done, 0 "Auction data has been updated", -1 (bid only) "You have
              already bid on this item"
  S->C 0x80b  (0x560244) u32 0x1fa sold / 0x1f9 outbid, u32 name (String_Item), u32 0, u32 count: a line
              in the chat

The next bid is worked out by the client (0x5fc3bc): the starting price, then 10% more than the last one,
at least 1 silver more, never above the fixed price. The money of a bid is taken at once and comes back by
mail when somebody bids more; goods and earnings come by mail too. Fees are not known: none are taken.
Kept in data/auctions.json.
"""
import asyncio
import json
import os
import struct
import time

import chat
import items
import loot
import mail
from common import log

FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "auctions.json")
HOURS = (12 * 3600, 24 * 3600, 48 * 3600)
PAGE = 25
MAX_PRICE = 0x7fffffff
GUID_BASE = 0x7E000000          # ids of the goods shown in the lists (never the bag's)
LETTER = 1                      # kind of the letters: the auction watermark
SENDER = "Auction House"
DONE, STALE, ALREADY = 1, 0, -1
SOLD, OUTBID = 0x1fa, 0x1f9

ALL, WEAPON, ARMOUR = None, 2, 4
_ARMOUR_SLOTS = (1, 3, 5, 8, 6, 7)       # head, shoulder, chest, hand, leg, foot


def _pieces(subs, *more):
    return [(ARMOUR, subs, ALL)] + [(ARMOUR, subs, (sl,)) for sl in _ARMOUR_SLOTS + more]


# type list -> sub-type list -> (class, sub-classes, slots) of items.tbl, from the lists built at
# 0x509b04 (types) and 0x50b500 (sub-types); metal armour is 4 in this table, 3 in the client's own filter
TYPES = {
    1: [(WEAPON, range(0, 7), ALL), (WEAPON, (3,), ALL), (WEAPON, (0,), ALL), (WEAPON, (1,), ALL),
        (WEAPON, (2,), ALL), (WEAPON, range(0, 7), (19,)), (WEAPON, (4,), ALL)],
    2: [(WEAPON, range(8, 14), ALL)] + [(WEAPON, (n,), ALL) for n in range(8, 13)],
    3: [(WEAPON, range(16, 22), ALL), (WEAPON, (16,), ALL), (WEAPON, (17,), ALL)],
    4: _pieces((1,), 14),
    5: _pieces((2,)),
    6: _pieces((3, 4)),
    7: [(ARMOUR, ALL, (2, 9, 10, 19))] + [(ARMOUR, ALL, (n,)) for n in (9, 2, 10, 19)],
    8: [(0, ALL, ALL), (0, (1, 2), ALL), (0, (4,), ALL), (0, (9,), ALL), (0, (3,), ALL), (12, (2, 3, 4), ALL),
        (0, (0, 8, 10, 11, 12, 13), ALL)],
    9: [(6, ALL, ALL), (6, (5,), ALL), (6, (6,), ALL), (6, (7,), ALL), (12, (0,), ALL), (6, (0,), ALL),
        (6, (11,), ALL)],
    10: [(7, ALL, ALL), (7, (4,), ALL), (7, (1, 2), ALL)],
    11: [(3, ALL, ALL)],
}

_db = None


def db():
    global _db
    if _db is None:
        try:
            with open(FILE, encoding="utf-8") as f:
                _db = json.load(f)
        except FileNotFoundError:
            _db = {"next_id": 1, "auctions": []}
    return _db


def save():
    os.makedirs(os.path.dirname(FILE), exist_ok=True)
    tmp = FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(_db, f, ensure_ascii=False, indent=1)
    os.replace(tmp, FILE)


def find(aid):
    settle()
    return next((a for a in db()["auctions"] if a["id"] == aid), None)


def goods(a):
    n = a["item"].get("count", 1)
    return items.name(a["item"]["entry"]) + (f" x{n}" if n > 1 else "")


def coins(copper):
    parts = [(copper // 10000, "gold"), (copper // 100 % 100, "silver"), (copper % 100, "copper")]
    return " ".join(f"{n} {what}" for n, what in parts if n) or "0 copper"


def next_bid(a):
    """What the client offers with its Bid button."""
    if not a["bidder"]:
        return a["bid"]
    n = a["bid"] + max(a["bid"] // 10, 100)
    return min(n, a["buyout"]) if a["buyout"] else n


# ------------------------------------------------------------------------- letters and notices
def letter(to, title, body, money=0, item=None):
    mail.deliver(to, 0, SENDER, title, body, money, [item] if item else [], LETTER)


def notice(cid, code, a):
    s = chat.ONLINE.get(cid)
    if s is not None:
        s.send(0x80b, struct.pack("<4I", code, items.ITEMS[a["item"]["entry"]][items.C_NAME], 0, a["item"].get("count", 1)))


def refund(a):
    """The last bidder is no longer the best one: the money goes back."""
    if a["bidder"]:
        letter(a["bidder"], "Outbid", f"Somebody else offered more for {goods(a)}. Here is your money.", a["bid"])
        notice(a["bidder"], OUTBID, a)


def close(a):
    db()["auctions"].remove(a)
    save()


def sold(a, buyer, price):
    close(a)
    letter(buyer, "Auction won", f"{goods(a)} is yours for {coins(price)}.", 0, a["item"])
    letter(a["seller"], "Auction successful", f"{goods(a)} has been sold for {coins(price)}.", price)
    notice(a["seller"], SOLD, a)
    log(f"auction {a['id']}: {goods(a)} of {a['seller_name']} to {buyer} for {price}")


def settle():
    """Closes the auctions whose time is over."""
    now = time.time()
    for a in [a for a in db()["auctions"] if a["ends"] <= now]:
        if a["bidder"]:
            sold(a, a["bidder"], a["bid"])
        else:
            close(a)
            letter(a["seller"], "Auction expired", f"Nobody wanted {goods(a)}.", 0, a["item"])
            log(f"auction {a['id']}: {goods(a)} of {a['seller_name']} not sold")


async def run():
    while True:
        try:
            settle()
        except Exception as e:                      # one bad entry must not stop the others for ever
            log(f"auction: {e!r}")
        await asyncio.sleep(30)


# ------------------------------------------------------------------------------------ lists
def level(it):
    return items.ITEMS[it["entry"]][items.C_LEVEL]


def of_type(it, kind, sub=0):
    r = items.ITEMS[it["entry"]]
    subs = TYPES.get(kind)
    if not subs or sub >= len(subs):
        return False
    cls, sub_classes, slots = subs[sub]
    return r[items.C_CLASS] == cls and (sub_classes is ALL or r[2] in sub_classes) \
        and (slots is ALL or r[items.C_SLOT] in slots)


def matches(a, want):
    r = items.ITEMS[a["item"]["entry"]]
    if 11 in want and not of_type(a["item"], want[11], want.get(12, 0)):
        return False
    return want.get(2, 0) <= level(a["item"]) <= want.get(3, 0xffffffff) \
        and want.get(4, r[items.C_QUALITY]) == r[items.C_QUALITY] \
        and want.get(7, a["seller"]) == a["seller"] and want.get(8, a["bidder"]) == a["bidder"] \
        and want.get(10, a["id"]) == a["id"]


SORT = {
    1: lambda a: a["ends"],
    2: lambda a: level(a["item"]),
    4: lambda a: items.ITEMS[a["item"]["entry"]][items.C_QUALITY],
    5: lambda a: a["bid"],
    6: lambda a: a["buyout"],
    7: lambda a: a["seller_name"].lower(),
}


def record(a):
    it = {**a["item"], "id": GUID_BASE + a["id"], "slot": 0}
    d = struct.pack("<13I", a["id"], 0, 0, level(it), 0, a["bid"], a["buyout"],
                    0, 0, max(0, int(a["ends"] - time.time())), a["bidder"], 0, 0)
    return d + chat.pstr(a["seller_name"]) + chat.pstr("") + struct.pack("<IQ", 0, items.guid(it)) + items.data(it)


def on_list(s, p):
    v = struct.unpack_from("<15IB", p)
    want = {f: x for f, x in zip(v[0:12:2], v[1:12:2]) if f}
    column, first, count, down = v[12:]
    settle()
    for f in (7, 8):                    # only one's own sales and bids
        if f in want:
            want[f] = s.hero["id"]
    found = sorted((a for a in db()["auctions"] if matches(a, want)), key=lambda a: a["id"])
    found.sort(key=SORT.get(column, SORT[1]), reverse=bool(down))
    page = found[first:first + min(count, PAGE)]
    s.send(0x80c, struct.pack("<II", len(found), len(page)) + b"".join(record(a) for a in page))


# ------------------------------------------------------------------------------------ requests
def on_open(s, p):
    s.send(0x811, b"")


def answer(s, op, result, text=None):
    if text:
        chat.system(s, text)
    s.send(op, struct.pack("<i", result))


def on_sell(s, p):
    guid, _, bid, buyout, seconds = struct.unpack_from("<Q4I", p)
    c = s.hero
    it = next((x for x in items.bag(c) if items.guid(x) == guid and x["slot"] in items.bag_range(c)), None)
    if it is None or seconds not in HOURS or not 0 < bid <= MAX_PRICE or buyout > MAX_PRICE \
            or (buyout and buyout <= bid):
        return answer(s, 0x80d, STALE, "This item cannot be auctioned like this.")
    if items.bound(it):
        return answer(s, 0x80d, STALE, f"{items.name(it['entry'])} is bound to you.")
    d = db()
    a = {"id": d["next_id"], "seller": c["id"], "seller_name": c["name"], "bid": bid, "buyout": buyout,
         "bidder": 0, "ends": int(time.time()) + seconds,
         "item": {k: v for k, v in it.items() if k not in ("id", "slot")}}
    items.take(s, it)
    d["next_id"] += 1
    d["auctions"].append(a)
    save()
    items.refresh(s)
    log(f"auction {a['id']}: {c['name']} sells {goods(a)} from {bid}, fixed {buyout}, {seconds // 3600} h")
    answer(s, 0x80d, DONE)


def on_cancel(s, p):
    a = find(struct.unpack_from("<I", p)[0])
    if a is None or a["seller"] != s.hero["id"]:
        return answer(s, 0x80e, STALE)
    if a["bidder"]:
        return answer(s, 0x80e, STALE, "Someone has bid on this item; auction cannot be canceled.")
    close(a)
    letter(a["seller"], "Auction canceled", f"Here is your {goods(a)}.", 0, a["item"])
    log(f"auction {a['id']}: canceled by {a['seller_name']}")
    answer(s, 0x80e, DONE)


def payable(s, op, a, cost):
    if a["seller"] == s.hero["id"]:
        answer(s, op, STALE, "This is your own auction.")
    elif loot.money(s.hero) < cost:
        answer(s, op, STALE, "You do not have enough money.")
    else:
        return True


def on_bid(s, p):
    aid, price = struct.unpack_from("<II", p)
    a, me = find(aid), s.hero["id"]
    if a is None:
        return answer(s, 0x80f, STALE)
    if a["bidder"] == me:
        return answer(s, 0x80f, ALREADY)
    if price < next_bid(a) or price > MAX_PRICE:        # somebody was faster
        return answer(s, 0x80f, STALE)
    if a["buyout"]:
        price = min(price, a["buyout"])
    if not payable(s, 0x80f, a, price):
        return
    loot.give_money(s, -price)
    refund(a)
    a["bidder"], a["bid"] = me, price
    save()
    log(f"auction {aid}: {s.hero['name']} bids {price} for {goods(a)}")
    if price == a["buyout"]:
        sold(a, me, price)
    answer(s, 0x80f, DONE)


def on_buy(s, p):
    a, me = find(struct.unpack_from("<I", p)[0]), s.hero["id"]
    if a is None or not a["buyout"]:
        return answer(s, 0x810, STALE)
    cost = a["buyout"] - (a["bid"] if a["bidder"] == me else 0)     # one's own bid is already paid
    if not payable(s, 0x810, a, cost):
        return
    loot.give_money(s, -cost)
    if a["bidder"] != me:
        refund(a)
    sold(a, me, a["buyout"])
    answer(s, 0x810, DONE)


HANDLERS = ((0x800, on_list, 61), (0x801, on_sell, 24), (0x802, on_cancel, 4), (0x803, on_bid, 8),
            (0x804, on_buy, 4), (0x806, on_open, 0))
