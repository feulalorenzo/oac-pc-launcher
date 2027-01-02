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

Buyback Merchant ("The Merchant's Employee", creature_proto col 74 & 4): a tap sends C->S 0x325 like the shops. This
client has no window for what was sold (1.3 had a tab, with packets of its own), only the goods list: the last KEPT
items the hero sold, anywhere, are its goods. The price is the one the client writes there: what the item was
sold for.
"""
import re
import struct
import time

import characters
import chat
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
# The ranger trainers ("Marksman", "Assassin") have lost their books: theirs are still in a program that no NPC has
PROGRAM_ITEMS[45] = PROGRAM_ITEMS.get(45, []) + [r for r in PROGRAM_ITEMS.get(411, []) if r[2] not in {x[2] for x in PROGRAM_ITEMS.get(45, [])}]
PROTO = {r[0]: r for r in tables.load("creature_proto")[1]}
BUYBACK = {e for e, r in PROTO.items() if r[74] & 4}
BUYBACK_TITLE = 37144       # String_Creature "Buyback Merchant"
KEPT = 12                   # sold items that can be bought back: as many as the 1.3 server, saved with the hero
LIST, BUY_RESULT, SELL_RESULT = 0x32a, 0x329, 0x327
OK, FAIL = 0x6000, 0x6001
COPPER, RUNES, BARTER = 0, 5, 7       # mode of a tab
C_BARTER = 113              # items: price in other items
# Goods with such a price are paid that way, unless a part of it cannot be had on this server: those still take copper.
# Nobody leaves or gives these, or only so rarely that a price would take years (Essence of Epoch: 1 in 800 from monsters
# below level 13; Alteration Cocoon and Mechanical Time Fragment: only the lottery wheel). All the other prices take less
# than a year of daily quests, daily bonuses and common monsters, by estimate, most of them a few days.
OUT_OF_REACH = {
    9336, 12019, 9657,                              # Essence of Epoch, Alteration Cocoon, Mechanical Time Fragment
    15321, 16230, 16231, 15078, 15079,              # Toxic Core, Doom Fragment, Rammer's Horn, Flame and Shadow Signet
    15323, 15324, 15325, 15318, 15316, 15308, 15309, 15312, 15315,      # Polluted shards, scraps, spurs, pincers...
    13156, 13279, 13501, 13502, 11371, 15428, 13194,        # Oban, Ancient Fossils, Turquoise Key and its Fragment,
                                                    # Golden Feather, Friendship Medal, Eminent Meditative Crystal
    15771, 15798, 15799, 15801, 15802, 15803, 15805,                    # Glory Srodinger's Power Amulet, Scrolls I-VI
    *range(15007, 15019), *range(15020, 15027)}     # Ruthless Mangler weapons
# Star Token: 30 Friendship Medals, that nobody has. For no copper it would make all that is paid in Star Tokens free;
# quests give it
NOT_SOLD = {10025}
MOST_TABS = 4               # with more the client crashes (seen)
C_PRICE = 103               # items: price when the mode is not COPPER
RUNE_SHOP = 2612
VENDOR_ID = 0x40000000      # ids of the goods: VENDOR_ID + program row
_GOODS_ID = 900000          # rows of the goods that are only in the text of a quest ("buy it in Nick's Shop")


def programs(entry):
    p = PROTO.get(entry)
    if not p or not isinstance(p[55], str):
        return []
    return [int(x) for x in p[55].split(",") if x.strip().isdigit()][:4]


def stale(entry):
    """A book of a class skill that teaches nothing here: that rank comes with the level, or is no more."""
    import mounts
    import skills
    teach = mounts.learn_spells_of(entry)
    return bool(teach) and all(skills.SPELLS[x][1] in skills.BOOK_SETS and x not in skills.BOOKS for x in teach)


def priced_tabs(npc):
    """[(title, [program row, ...], mode) per tab] of what the NPC sells (only items with an icon in this client). A tab
    has one kind of price: goods for items and goods for copper of the same program go in two, if there is room; else the
    whole tab takes copper."""
    programs_, whole, split = programs(npc), [], []
    for i, pr in enumerate(programs_):
        rows = [r for r in PROGRAM_ITEMS.get(pr, []) if r[2] in items.ITEMS and items.has_icon(r[2])
                and (r[2] not in NOT_SOLD or npc == RUNE_SHOP) and not stale(r[2])]
        if npc == RUNE_SHOP and i == len(programs_) - 1:
            rows = rows + [(_GOODS_ID + e, pr, e, 1) for e in questdata.RUNE_GOODS]
        if not rows:
            continue
        title, kinds = PROTO[npc][70 + i] or 0, dict.fromkeys(mode(npc, r[2]) for r in rows)
        split += [(title, [r for r in rows if mode(npc, r[2]) == k], k) for k in kinds]
        whole.append((title, rows, COPPER if len(kinds) > 1 else next(iter(kinds))))
    return split if len(split) <= MOST_TABS else whole


def tabs(npc):
    return [(title, rows) for title, rows, _ in priced_tabs(npc)]


def barter_price(entry, count=1):
    """[(item, how many)] to give for `count` of an item; [] if it has no price in items."""
    text = items.ITEMS[entry][C_BARTER]
    return [(int(a), int(b) * count) for a, b in re.findall(r"(\d+)\s*\*\s*(\d+)", text if isinstance(text, str) else "")]


def mode(npc, entry):
    """How this NPC is paid for an item."""
    if npc == RUNE_SHOP:
        return RUNES
    price = barter_price(entry)
    return BARTER if price and not any(e in OUT_OF_REACH for e, _ in price) else COPPER


def is_merchant(entry):
    return entry in BUYBACK or bool(tabs(entry))


def sold(c):
    """What the hero sold and can have back, the last one first."""
    now = time.time()
    c["sold"] = [it for it in c.get("sold", []) if it["entry"] in items.ITEMS and it.get("until", now + 1) > now][:KEPT]
    return c["sold"]


def back_price(it):
    return items.ITEMS[it["entry"]][items.C_SELL] * it.get("count", 1)       # what the client's window shows


def buyback_packet(its):
    d = struct.pack("<IIII", 1, BUYBACK_TITLE, len(its), COPPER)
    for i, it in enumerate(its):
        it = {**it, "id": VENDOR_ID + i, "slot": i}
        d += struct.pack("<Q", items.guid(it)) + items.data(it)
    return d


def list_packet(entry):
    ts = priced_tabs(entry)
    d = struct.pack("<I", len(ts))
    for title, tab, kind in ts:
        d += struct.pack("<III", title, len(tab), kind)
        for i, r in enumerate(tab):
            it = {"id": VENDOR_ID + r[0], "entry": r[2], "count": max(r[3], 1), "slot": i}
            d += struct.pack("<Q", items.guid(it)) + items.data(it)
    return d


class Merchant:
    def __init__(self, s):
        self.s = s
        self.entry = None       # merchant whose list is on screen
        self.back = []          # what the Buyback Merchant shows

    def open(self, entry):
        self.entry = entry
        if entry in BUYBACK:
            self.back = list(sold(self.s.hero))
            log(f"GS buyback merchant: {[items.name(it['entry']) for it in self.back]}")
            if self.back:
                self.s.send(LIST, buyback_packet(self.back))
            else:
                chat.system(self.s, "You have not sold anything yet.")
            return
        log(f"GS merchant {entry}: programs {programs(entry)}, {sum(len(t) for _, t in tabs(entry))} goods")
        if entry == RUNE_SHOP:
            currency.send_runes(self.s)
        self.s.send(LIST, list_packet(entry))

    def buy_back(self, pos, entry):
        """An item goes back to the hero as it was: gems, stones, number of pieces."""
        c = self.s.hero
        it = next((x for x in self.back[pos:pos + 1] + self.back if x["entry"] == entry and any(x is y for y in sold(c))), None)
        price = back_price(it) if it else 0
        if it is None or loot.money(c) < price or not items.fits(c, [entry]):
            log(f"GS buy back {items.name(entry)}: " + ("not here" if it is None else f"needs {price} copper and a free cell"))
            self.s.send(BUY_RESULT, struct.pack("<I", FAIL))
            return
        c["sold"] = [x for x in sold(c) if x is not it]
        characters.update(c["id"], sold=c["sold"])
        items.receive(self.s, it)
        loot.give_money(self.s, -price)
        self.s.send(BUY_RESULT, struct.pack("<I", OK))
        log(f"GS bought back {items.name(entry)} x{it.get('count', 1)} for {price} copper")
        # the window goes on showing it until it is opened again (a new list does not change it): a second try is refused

    def on_buy(self, npc, pos, entry, n):
        cr = getattr(self.s, "creatures", {}).get(npc)
        if cr.entry in BUYBACK if cr is not None else self.entry in BUYBACK:
            self.buy_back(pos, entry)
            return
        shop = self.entry if self.entry == RUNE_SHOP or cr is None else cr.entry
        found = [(i, r, k) for _, t, k in (priced_tabs(shop) if shop else []) for i, r in enumerate(t) if r[2] == entry]
        r, kind = next(((r, k) for i, r, k in found if i == pos), found[0][1:] if found else (None, None))
        if r is None:
            log(f"GS buy: {entry} not sold here")
            self.s.send(BUY_RESULT, struct.pack("<I", FAIL))
            return
        count = max(r[3], 1) * max(n, 1)
        if kind == BARTER:
            self.barter(entry, count)
            return
        runes = kind == RUNES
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
        kept = {k: v for k, v in it.items() if k not in ("id", "slot")}      # as it was: take() empties it
        items.take(self.s, it)
        loot.give_money(self.s, price)
        c["sold"] = [kept, *sold(c)][:KEPT]
        characters.update(c["id"], sold=c["sold"])
        self.s.send(SELL_RESULT, struct.pack("<IB", OK, 0))
        log(f"GS sold {items.name(it['entry'])} x{n} for {price} copper")


def of(s):
    if getattr(s, "merchant", None) is None:
        s.merchant = Merchant(s)
    return s.merchant
