"""Merchants for the 4.2.5 client: the goods list, buying and selling, and the rune shop.

Client tables:
  creature_proto col 55             the NPC's sell programs, e.g. "121,118," (one per tab, max 4)
  creature_proto col 70..73         name of each tab (String_Creature: "New", "Cons.", "Mount", "Other")
  creature_machant_sell_program_item  id, program, item, count, ...
  items col 8 / col 9               buy / sell price in copper
  items col 103                     price in every other currency (the client multiplies it by the count)

Rune shop ("Ubiquitous Nick"). The shop buttons of the 4.2.5 client and the NPCs with flag 0x100 open a web
page (Java openWebShop, libGame 0x324448) that no longer exists. The older in-game shop is still in the
tables: NPC 2612 with four tabs. The launcher answers openWebShop with an empty C->S 0x32d (the page's own
purchase request: 5 u32) and the server sends that NPC's list, priced in runes (mode 5).

Packets (the 1.3 ones + 0x15, from the item tip dlgGoodsDesc 0x3e3xxx and dlgSell 0x47xxxx):
  S->C 0x32a (1.3 0x315)  u32 tabs; per tab: u32 title (String_Creature id), u32 n, u32 mode
                          (currency icon, libGame 0x369c8c: 0 money, 1..4, 5 runes, 6, 8, 9; 7: the
                          price is in items, items col 113, "10612 * 10 + ..."),
                          n x (u64 item, item data)
  C->S 0x326 (1.3 0x311)  u64 npc, u32 0, u32 position in the tab, u32 entry, u32 quantity: buy
  S->C 0x329 (1.3 0x314)  u32 result (0x6000 = done; libGame 0x55d71c: text 0x2c / 0x2d)
  C->S 0x328 (1.3 0x313)  u64 npc, u32 bag position, u64 item: sell the whole stack
  S->C 0x327 (1.3 0x312)  u32 result, u8
Tapping the merchant sends C->S 0x138 like any NPC: the server answers with the list.
"""
import re
import struct

import crafting
import currency
import items
import loot
import questdata
import tables
from common import log

PROGRAM_ITEMS = {}
for _r in tables.load("creature_machant_sell_program_item")[1]:
    PROGRAM_ITEMS.setdefault(_r[1], []).append(_r)
PROTO = {r[0]: r for r in tables.load("creature_proto")[1]}
LIST, BUY_RESULT, SELL_RESULT = 0x32a, 0x329, 0x327
OK, FAIL = 0x6000, 0x6001
COPPER, RUNES, BARTER = 0, 5, 7       # mode of a tab
C_BARTER = 113              # items: price in other items
# Who is paid in items. Many others were too (tokens of the dungeons, of the festivals): here they still take copper
BARTERERS = {6459}          # Liu Yao: Rattle-Drums
C_PRICE = 103               # items: price when the mode is not COPPER
RUNE_SHOP = 2612
VENDOR_ID = 0x40000000      # ids of the goods: VENDOR_ID + program row
_GOODS_ID = 900000          # rows of the goods that are only in the text of a quest ("buy it in Nick's Shop")


def programs(entry):
    p = PROTO.get(entry)
    if not p or not isinstance(p[55], str):
        return []
    return [int(x) for x in p[55].split(",") if x.strip().isdigit()][:4]


def tabs(entry):
    """[(title, [program row, ...]) per tab] of what the NPC sells (only items with an icon in this client)."""
    out = []
    for i, pr in enumerate(programs(entry)):
        rows = [r for r in PROGRAM_ITEMS.get(pr, []) if r[2] in items.ITEMS and items.has_icon(r[2])]
        if entry == RUNE_SHOP and i == len(programs(entry)) - 1:
            rows = rows + [(_GOODS_ID + e, pr, e, 1) for e in questdata.RUNE_GOODS]
        if rows:
            out.append((PROTO[entry][70 + i] or 0, rows))
    return out


def mode(entry):
    return RUNES if entry == RUNE_SHOP else BARTER if entry in BARTERERS else COPPER


def barter_price(entry, count=1):
    """[(item, how many)] to give for `count` of an item; [] if it has no price in items."""
    text = items.ITEMS[entry][C_BARTER]
    return [(int(a), int(b) * count) for a, b in re.findall(r"(\d+)\s*\*\s*(\d+)", text if isinstance(text, str) else "")]


def is_merchant(entry):
    return bool(tabs(entry))


def list_packet(entry):
    ts = tabs(entry)
    d = struct.pack("<I", len(ts))
    for title, tab in ts:
        d += struct.pack("<III", title, len(tab), mode(entry))
        for i, r in enumerate(tab):
            it = {"id": VENDOR_ID + r[0], "entry": r[2], "count": max(r[3], 1), "slot": i}
            d += struct.pack("<Q", items.guid(it)) + items.data(it)
    return d


class Merchant:
    def __init__(self, s):
        self.s = s
        self.entry = None       # merchant whose list is on screen

    def open(self, entry):
        self.entry = entry
        log(f"GS merchant {entry}: programs {programs(entry)}, {sum(len(t) for _, t in tabs(entry))} goods")
        if mode(entry) == RUNES:
            currency.send_runes(self.s)
        self.s.send(LIST, list_packet(entry))

    def on_buy(self, npc, pos, entry, n):
        cr = getattr(self.s, "creatures", {}).get(npc)
        shop = self.entry if self.entry == RUNE_SHOP or cr is None else cr.entry
        found = [(i, r) for _, t in (tabs(shop) if shop else []) for i, r in enumerate(t) if r[2] == entry]
        r = next((r for i, r in found if i == pos), found[0][1] if found else None)
        if r is None:
            log(f"GS buy: {entry} not sold here")
            self.s.send(BUY_RESULT, struct.pack("<I", FAIL))
            return
        count = max(r[3], 1) * max(n, 1)
        if mode(shop) == BARTER:
            self.barter(entry, count)
            return
        runes = mode(shop) == RUNES
        cur = currency.RUNES if runes else currency.COPPER
        price = items.ITEMS[entry][C_PRICE if runes else items.C_BUY] * count
        if currency.get(self.s.hero, cur) < price or (runes and price <= 0):
            log(f"GS buy {items.name(entry)}: needs {price} {currency.name(cur)}")
            self.s.send(BUY_RESULT, struct.pack("<I", FAIL))
            return
        if not items.give(self.s, entry, count):
            log(f"GS buy {items.name(entry)}: bag full")
            self.s.send(BUY_RESULT, struct.pack("<I", FAIL))
            return
        currency.give(self.s, cur, -price, items.name(entry))
        self.s.send(BUY_RESULT, struct.pack("<I", OK))
        log(f"GS bought {items.name(entry)} x{count} for {price} {currency.name(cur)}")

    def barter(self, entry, count):
        c, price = self.s.hero, barter_price(entry, count)
        if not price or any(items.count_of(c, e) < n for e, n in price) or not items.give(self.s, entry, count):
            log(f"GS buy {items.name(entry)}: not enough to give for it, or the bag is full")
            self.s.send(BUY_RESULT, struct.pack("<I", FAIL))
            return
        for e, n in price:
            crafting.take_count(self.s, e, n)
        self.s.send(BUY_RESULT, struct.pack("<I", OK))
        log(f"GS bought {items.name(entry)} x{count} for " + " + ".join(f"{n} {items.name(e)}" for e, n in price))

    def on_sell(self, npc, pos, item_id):
        c = self.s.hero
        it = next((x for x in items.bag(c) if items.guid(x) == item_id), None)
        if it is None or not items.in_bag(c, it["slot"]):
            log(f"GS sell: item {item_id:#x} (position {pos}) not in the bag")
            self.s.send(SELL_RESULT, struct.pack("<IB", FAIL, 0))
            return
        n = it.get("count", 1)
        price = items.ITEMS[it["entry"]][items.C_SELL] * n
        items.take(self.s, it)
        loot.give_money(self.s, price)
        self.s.send(SELL_RESULT, struct.pack("<IB", OK, 0))
        items.refresh(self.s)
        log(f"GS sold {items.name(it['entry'])} x{n} for {price} copper")


def of(s):
    if getattr(s, "merchant", None) is None:
        s.merchant = Merchant(s)
    return s.merchant
