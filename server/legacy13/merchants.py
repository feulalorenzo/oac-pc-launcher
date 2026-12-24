"""Merchants: list of the items for sale, buying and selling.

Client tables:
  creature_proto col 55             the NPC's sell programs, e.g. "121,118,119,120," (one per tab, max 4)
  creature_machant_sell_program     id, name, kind
  creature_machant_sell_program_item  id, program, item, quantity, ...
  items col 8 / col 9               buy / sell price in copper

Packets (worked out from OrderAndChaos.exe):
  C->S 0x310 u64 npc                click on a merchant (0x140103130)
  S->C 0x315 (0x140105280)          u32 tabs; per tab: u32 title (0 = normal icon, otherwise a text
                                    id, window +0x330), u32 n, u32 mode = currency of the tab
                                    (0x1401c1fb0, see currency.py), n x (u64 item, item data like loot.item_data)
  C->S 0x311 u64 npc, u32 0, u32 position in the tab, u32 entry, u32 quantity   buy (0x1401031f0)
                                    (the tab is missing: with several tabs the position alone is not enough); the client
                                    shows price = items col 8 x quantity of the program's row
  C->S 0x313 u64 npc, u32 bag slot, u64 item   sell the whole stack (0x140103350):
                                    Sell tab -> tap on the item -> dlgGoodsDesc popup (mode 2) ->
                                    Sell button (0x1401f6ff0); dlgsell also sells a list (0x140284350)
  S->C 0x314 u32 result            result of the purchase (0x140104910): 0x6000 = done (confirmation sound),
                                    otherwise = error sound; if done the client asks for the list again
  C->S 0x316 u64 npc                (0x140103440) click on the Buy Back tab and after a purchase: asks
                                    for list 0x317 (answering with 0x315 takes the window back to the Buy tab)
  C->S 0x318 u64 npc, u64 item     buy back (0x140103500, button of the dlgGoodsDesc popup 0x1401f7b38)
  S->C 0x317 (0x1401056a0)          list of the Buy Back tab: u32 n, n x (u32 price?, u64 item,
                                    u64 ?, item data like loot.item_data) -> dlgBuy 0x1401c6050
  S->C 0x312 (0x1401045c0)          u32 result, u8: 0x6000 = done, otherwise = error sound + text
"""
import struct

import currency
import loot
import tables
from common import log

PROGRAM_ITEMS = {}
for _r in tables.load("creature_machant_sell_program_item")[1]:
    PROGRAM_ITEMS.setdefault(_r[1], []).append(_r)
PROTO = {r[0]: r for r in tables.load("creature_proto")[1]}
PROGRAM_TYPE = {r[0]: r[2] for r in tables.load("creature_machant_sell_program")[1]}
PRICE_OTHER = 103           # items: price in the tab's currency (col 8 = price in copper)
BUY_OK, BUY_FAIL = 0x6000, 0x6001
VENDOR_ID = 0x40000000      # ids of the items for sale: VENDOR_ID + row of the program
BUYBACK_MAX = 12            # sold items that can be bought back (only for this session)


def programs(entry):
    p = PROTO.get(entry)
    if not p or not isinstance(p[55], str):
        return []
    return [int(x) for x in p[55].split(",") if x.strip().isdigit()][:4]


def stock(entry):
    """[[program row, ...] per tab] of the items the NPC sells (only items the client knows)."""
    return [[r for r in PROGRAM_ITEMS.get(pr, []) if r[2] in loot.ITEMS] for pr in programs(entry)]


def tab_currency(program):
    """Currency of a tab = kind of the program (see currency.py); the kinds without a field (5, 7) stay
    in copper as before."""
    t = PROGRAM_TYPE.get(program, 0)
    return t if t in currency.FIELDS else currency.COPPER


def tabs(entry):
    """[(currency, [program row, ...])] of the tabs that are not empty, in the order sent to the client."""
    return [(tab_currency(pr), rows) for pr, rows in zip(programs(entry), stock(entry)) if rows]


def unit_price(r, cur):
    it = loot.ITEMS[r[2]]
    return it[8] if cur == currency.COPPER else it[PRICE_OTHER]


def vendor_item(r, i):
    return {"id": VENDOR_ID + r[0], "entry": r[2], "count": max(r[3], 1), "slot": i}


def list_packet(entry):
    ts = tabs(entry)
    d = struct.pack("<I", len(ts))
    for cur, tab in ts:
        d += struct.pack("<III", 0, len(tab), cur)      # mode of the tab = currency (price in col 103)
        for i, r in enumerate(tab):
            it = vendor_item(r, i)
            d += struct.pack("<Q", loot.item_guid(it)) + loot.item_data(it)
    return d


class Merchant:
    def __init__(self, s):
        self.s = s
        self.npc = None
        self.sold = []          # [(item sold, price paid)], the latest one last

    def send_buyback(self):
        d = struct.pack("<I", len(self.sold))
        for it, price in reversed(self.sold):
            d += struct.pack("<IQQ", price, loot.item_guid(it), 0) + loot.item_data(it)
        self.s.send(0x317, d)

    def on_open(self, npc):
        cr = self.s.creatures.get(npc)
        if cr is None:
            return
        tabs = stock(cr.entry)
        log(f"merchant {cr.entry}: programs {programs(cr.entry)}, {sum(map(len, tabs))} items")
        if not any(tabs):
            return
        self.npc = npc
        self.s.send(0x315, list_packet(cr.entry))
        self.send_buyback()

    def on_buy(self, npc, pos, entry, n):
        """pos = position of the item in its tab (the tab is not sent: all of them are searched)."""
        cr = self.s.creatures.get(npc)
        found = [(i, cur, r) for cur, t in (tabs(cr.entry) if cr else []) for i, r in enumerate(t)
                 if r[2] == entry]
        cur, r = next(((c, r) for i, c, r in found if i == pos),
                      found[0][1:] if found else (None, None))
        if r is None:
            log(f"buy: {entry} not for sale at this merchant")
            self.s.send(0x314, struct.pack("<I", BUY_FAIL))
            return
        n = max(n, 1)
        count = max(r[3], 1) * n
        price = unit_price(r, cur) * count
        if currency.get(self.s.hero, cur) < price:
            log(f"buy {loot.name(entry)}: needs {price} {currency.name(cur)}")
            self.s.send(0x314, struct.pack("<I", BUY_FAIL))
            return
        if not self.s.give_item(entry, count):
            log(f"buy {loot.name(entry)}: bag full")
            self.s.send(0x314, struct.pack("<I", BUY_FAIL))
            return
        currency.give(self.s, cur, -price)
        self.s.send(0x314, struct.pack("<I", BUY_OK))
        log(f"bought {loot.name(entry)} x{count} for {price} {currency.name(cur)}")
        self.s.save()

    def on_sell(self, npc, slot, item_guid):
        bag = self.s.hero.get("bag", [])
        it = next((x for x in bag if loot.item_guid(x) == item_guid), None)
        if it is None or it["slot"] < loot.BAG_FIRST:
            log(f"sell: item {item_guid:x} (slot {slot}) not in the bag")
            return
        n = it["count"]
        price = loot.ITEMS[it["entry"]][9] * n
        self.s.take_item_at(it, n)
        self.s.give_money(price)
        log(f"sold {loot.name(it['entry'])} x{n} for {price} copper")
        self.sold.append((dict(it, count=n), price))
        del self.sold[:-BUYBACK_MAX]
        self.send_buyback()
        self.s.save()

    def on_buyback(self, npc, item_guid):
        i = next((i for i, (it, _) in enumerate(self.sold) if loot.item_guid(it) == item_guid), None)
        if i is None:
            log(f"buy back: item {item_guid:x} not among those sold")
            self.s.send(0x312, struct.pack("<IB", BUY_FAIL, 0))
            return
        it, price = self.sold[i]
        if self.s.hero.get("money", 0) < price:
            log(f"buy back {loot.name(it['entry'])}: needs {price} copper")
            self.s.send(0x312, struct.pack("<IB", BUY_FAIL, 0))
            return
        if not self.s.give_item(it["entry"], it["count"]):
            log(f"buy back {loot.name(it['entry'])}: bag full")
            self.s.send(0x312, struct.pack("<IB", BUY_FAIL, 0))
            return
        del self.sold[i]
        self.s.give_money(-price)
        self.s.send(0x312, struct.pack("<IB", BUY_OK, 0))
        self.send_buyback()
        log(f"bought back {loot.name(it['entry'])} x{it['count']} for {price} copper")
        self.s.save()
