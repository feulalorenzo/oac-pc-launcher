"""The three lotteries of the store (LOTTO button, LOTTERY tab): chests, Wheel of Fortune, Gem Lotto.

Where the data comes from:
  gems     gemlotto_common / gemlotto_rare (client tables): item, tier, weight. Wiki: one draw free every
           24 hours, ten draws cost 80 runes. The window: one gem of level 3 or 4 in every ten (the rare table).
  wheel    wiki "Wheel of Fortune": level 55, prizes, first spin of the day free, then 5 runes and rising
           up to 40; a refresh of the prizes costs 39 Hero Emblems. Left out: Honor and Valor Tablets
           (7 days), whose icons are missing in this client.
  chests   wiki "Lottery": levels 5 / 35 / 55, one free opening a day each, prizes by class. The prize
           lists were only on Gameloft's servers: here are the items the wiki says came from the lottery.
OUR GUESS (nothing in the client or on the wiki): the runes for a chest and for one gem draw, the crossed
out price of ten draws, the step of the wheel's price, all the odds and counts of chests and wheel.

Packets (u32 unless noted; handlers libGame 0x565504.. and 0x56a060..; result 0x6000 = done,
0x6010 = not enough currency, 0x6022 = bag full):
  chests C->S 0x88d                         S->C 0x88e u8 tutorial, n, n x (u8 can pay, seconds to the free
                                                 opening, currency (0 copper, 5 runes), price)
         C->S 0x893                         S->C 0x894 n, n x (k, k x item): the last three are shown big
         C->S 0x88f chest, currency, price (0 = free)
                                            S->C 0x890 result, item, count, u8, missing
         C->S 0x891 u8, item: take it       S->C 0x892 result, item
  wheel  C->S 0xb08                         S->C 0xb09 seconds to the free spin (lottery menu)
         C->S 0xb00                         S->C 0xb01 result, price (0 = free), 10 x item, price of a refresh
         C->S 0xb02 price: spin             S->C 0xb03 result, item, count, missing
         C->S 0xb04 item: the wheel stopped S->C 0xb05 result, item
         C->S 0xb06: refresh                S->C 0xb07 result, 10 x item, missing
  gems   C->S 0xb30                         S->C 0xb31 seconds to the free draw (lottery menu)
         C->S 0xb32                         S->C 0xb33 seconds, price of one (0 = free), full price of ten, of ten
         C->S 0xb34 kind (1 one, 2 ten)     S->C 0xb35 kind, result, 1 or 10 x (item, tier)
         C->S 0xb36 kind: take them         S->C 0xb37 kind, result
A prize is saved with the character as soon as it is drawn, and handed over when the client takes it (or
at the next draw or request, if the game was closed in between). With a full bag it goes by mail.
"""
import random
import struct
import time

import characters
import currency
import guild
import items
import mail
import tables
from common import log

OK, NO_MONEY, BAG_FULL = 0x6000, 0x6010, 0x6022
RUNES_MODE = 5
DAY = 24 * 3600

GEMS_COMMON = [(r[1], r[2], r[3]) for r in tables.load("gemlotto_common")[1]]
GEMS_RARE = [(r[1], r[2], r[3]) for r in tables.load("gemlotto_rare")[1]]
GEM_LEVEL = 70
GEM_ONE, GEM_TEN, GEM_TEN_FULL = 10, 80, 100       # 80: wiki

WHEEL_LEVEL = 55
WHEEL_STEP, WHEEL_MAX, WHEEL_REFRESH = 5, 40, 39
# (item, count, weight)
WHEEL = (
    [(e, 1, 12) for e in (5828, 5823, 5826, 5820, 6128, 6126)]                          # pets, good
    + [(e, 1, 6) for e in (5833, 5832, 5830, 5839, 5837)]                              # pets, rare
    + [(e, 1, 2) for e in (8695, 8697, 10551, 10550, 10588, 10589, 10548, 10549, 10586, 10587, 9102, 8570)]
    + [(10515, 1, 1), (10516, 1, 1)]                                                   # mounts
    + [(e, 1, 2) for e in (12209, 12029, 12010, 11414, 11699, 11759, 11763, 11757, 11005, 11007, 11006,
                           12210, 12208, 12207)]                                       # vanity
    + [(12031, 1, 15), (12012, 1, 15), (7537, 2, 30), (11319, 2, 30)]
    + [(12019, 1, 4), (11258, 1, 20), (10894, 5, 20), (10266, 10, 20), (10267, 1, 8), (9336, 1, 4),
       (6199, 1, 4), (10946, 10, 25), (8924, 2, 12), (9657, 2, 12), (6608, 2, 12)]     # currencies
    + [(6520, 1, 30), (7506, 1, 4), (11316, 2, 30), (5928, 2, 30), (9574, 1, 6), (9501, 1, 6), (9499, 1, 6)])
WHEEL = [w for w in WHEEL if w[0] in items.ITEMS and items.has_icon(w[0])]

# level, runes, prizes (item, count, weight), the best ones last
CHESTS = (
    (5, 5, [(5928, 2, 30), (5930, 2, 30), (5932, 2, 30), (5934, 2, 30), (9704, 2, 25), (9705, 2, 25),
            (9706, 2, 25), (11316, 1, 20), (7371, 1, 25), (8340, 1, 10), (8341, 1, 10), (8342, 1, 10),
            (6520, 1, 10), (6421, 1, 6), (5289, 1, 2)]),
    (35, 15, [(6550, 2, 30), (6551, 2, 30), (6552, 2, 30), (6553, 2, 30), (7538, 1, 25), (6520, 1, 25),
              (7371, 3, 25), (10914, 1, 10), (10915, 1, 10), (10916, 1, 10), (6421, 2, 12), (5289, 1, 8),
              (6197, 1, 8), (5832, 1, 3), (5837, 1, 3)]),
    (55, 30, [(6709, 3, 30), (6710, 3, 30), (6711, 3, 30), (6712, 3, 30), (6520, 2, 25), (7371, 5, 25),
              (6197, 2, 15), (6421, 3, 15), (9336, 1, 8), (6199, 1, 8), (7712, 1, 3), (7713, 1, 3), (7714, 1, 3)]
     + [(e, 1, 2) for e in (12783, 12784, 12785, 12786, 12787, 12788, 12789, 13516)]   # Maritime Pendants
     + [(e, 1, 2) for e in range(13343, 13367)]                                        # Dazzling, by class
     + [(e, 1, 2) for e in (9474, 9475, 9481, 9935, 10584, 10585)]                     # wiki: "from Lottery"
     + [(8695, 1, 1), (8697, 1, 1), (8570, 1, 1)]),
)


def pick(pool):
    return random.choices(pool, weights=[p[2] for p in pool])[0]


def of(s):
    if getattr(s, "lottery", None) is None:
        s.lottery = Lottery(s)
    return s.lottery


class Lottery:
    def __init__(self, s):
        self.s = s
        self.d = s.hero.setdefault("lottery", {})

    # --- common ---
    def save(self):
        characters.update(self.s.hero["id"], lottery=self.d)

    def level(self):
        return self.s.hero.get("level", 1)

    def wait(self, key):
        """Seconds until the free try of `key` is back."""
        return max(0, int(self.d.get("free", {}).get(key, 0) - time.time()))

    def use_free(self, key):
        # gems: 24 hours (wiki); the others start again every day, at midnight
        end = time.time() + DAY
        if key != "gem":
            t = time.localtime()
            end = time.mktime((t.tm_year, t.tm_mon, t.tm_mday + 1, 0, 0, 0, 0, 0, -1))
        self.d.setdefault("free", {})[key] = int(end)

    def pay(self, cur, price, why):
        """0 if paid, otherwise how much is missing."""
        missing = price - currency.get(self.s.hero, cur)
        if price and missing > 0:
            return missing
        if price:
            currency.give(self.s, cur, -price, why)
        return 0

    def won(self, kind, prizes):
        import daily
        import events
        guild.lively(self.s, "lottery")
        daily.count(self.s, daily.LOTTERY)
        events.add(self.s, events.LOTTERY)
        self.d.setdefault("pending", []).extend([kind, e, n] for e, n in prizes)
        self.save()
        log(f"GS lottery {kind}: " + ", ".join(f"{items.name(e)} x{n}" for e, n in prizes))

    def hand_over(self, kind=None):
        """Gives the prizes drawn and not taken yet. BAG_FULL if some went by mail."""
        todo = self.d.get("pending", [])
        mine = [p for p in todo if kind in (None, p[0])]
        if not mine:
            return OK
        self.d["pending"] = [p for p in todo if p not in mine]
        self.save()
        left = []
        for _, e, n in mine:
            before = items.count_of(self.s.hero, e)
            if not items.give(self.s, e, n):
                left.append({"entry": e, "count": n - (items.count_of(self.s.hero, e) - before)})
        for i in range(0, len(left), 6):
            mail.deliver(self.s.hero["id"], 0, "Lottery System", "Lottery System",
                         "Please check your lottery award.", its=left[i:i + 6])
        return BAG_FULL if left else OK

    # --- chests ---
    def pool(self, i):
        cls = 1 << self.s.hero.get("kind", 1)
        return [p for p in CHESTS[i][2] if p[0] in items.ITEMS and items.has_icon(p[0])
                and (not items.ITEMS[p[0]][13] or items.ITEMS[p[0]][13] & cls)]

    def open_chests(self):
        return [i for i, c in enumerate(CHESTS) if self.level() >= c[0]]

    def chest_state(self):
        n = self.open_chests()
        d = struct.pack("<BI", 0, len(n))
        for i in n:
            d += struct.pack("<B3I", 1, self.wait(f"chest{i}"), RUNES_MODE, CHESTS[i][1])
        self.s.send(0x88e, d)

    def chest_prizes(self):
        n = self.open_chests()
        d = struct.pack("<I", len(n))
        for i in n:
            ids = [p[0] for p in self.pool(i)]
            d += struct.pack(f"<I{len(ids)}I", len(ids), *ids)
        self.s.send(0x894, d)

    def chest_draw(self, i):
        if i not in self.open_chests():
            return
        self.hand_over("chest")
        key = f"chest{i}"
        if self.wait(key):
            missing = self.pay(currency.RUNES, CHESTS[i][1], f"lottery chest {i + 1}")
            if missing:
                self.s.send(0x890, struct.pack("<3IBI", NO_MONEY, 0, 0, 0, missing))
                return
        else:
            self.use_free(key)
        e, n, _ = pick(self.pool(i))
        self.won("chest", [(e, n)])
        self.s.send(0x890, struct.pack("<3IBI", OK, e, n, 0, 0))

    def chest_take(self, entry):
        self.s.send(0x892, struct.pack("<II", self.hand_over("chest"), entry))

    # --- wheel ---
    def wheel_items(self):
        w = self.d.get("wheel")
        today = time.strftime("%Y-%m-%d")
        if not w or w["day"] != today:          # new prizes and prices every day
            w = self.d["wheel"] = {"day": today, "spins": 0, "items": self.new_wheel()}
            self.save()
        return w

    @staticmethod
    def new_wheel():
        pool, out = list(WHEEL), []
        while len(out) < 10:
            p = pick(pool)
            pool.remove(p)
            out.append(list(p))
        return out

    def wheel_price(self):
        w = self.wheel_items()
        return min(WHEEL_MAX, WHEEL_STEP * w["spins"]) if self.wait("wheel") else 0

    def wheel_state(self):
        ids = [p[0] for p in self.wheel_items()["items"]]
        self.s.send(0xb01, struct.pack("<13I", OK, self.wheel_price(), *ids, WHEEL_REFRESH))

    def wheel_wait(self):
        self.s.send(0xb09, struct.pack("<I", self.wait("wheel")))

    def wheel_spin(self):
        if self.level() < WHEEL_LEVEL:
            return
        self.hand_over("wheel")
        w = self.wheel_items()
        missing = self.pay(currency.RUNES, self.wheel_price(), "wheel of fortune")
        if missing:
            self.s.send(0xb03, struct.pack("<4I", NO_MONEY, 0, 0, missing))
            return
        if not self.wait("wheel"):
            self.use_free("wheel")
        w["spins"] += 1
        e, n, _ = pick(w["items"])
        self.won("wheel", [(e, n)])
        self.s.send(0xb03, struct.pack("<4I", OK, e, n, 0))

    def wheel_take(self, entry):
        self.s.send(0xb05, struct.pack("<II", self.hand_over("wheel"), entry))
        self.wheel_state()

    def wheel_refresh(self):
        if self.level() < WHEEL_LEVEL:
            return
        w = self.wheel_items()
        missing = self.pay(currency.EMBLEMS, WHEEL_REFRESH, "new prizes on the wheel")
        if missing:
            self.s.send(0xb07, struct.pack("<12I", NO_MONEY, *[0] * 10, missing))
            return
        w["items"] = self.new_wheel()
        self.save()
        self.s.send(0xb07, struct.pack("<12I", OK, *[p[0] for p in w["items"]], 0))

    # --- gems ---
    def gem_state(self):
        wait = self.wait("gem")
        self.s.send(0xb33, struct.pack("<4I", wait, GEM_ONE if wait else 0, GEM_TEN_FULL, GEM_TEN))

    def gem_wait(self):
        self.s.send(0xb31, struct.pack("<I", self.wait("gem")))

    def gem_draw(self, kind):
        if self.level() < GEM_LEVEL or kind not in (1, 2):
            return
        self.hand_over("gem")
        price = GEM_TEN if kind == 2 else GEM_ONE if self.wait("gem") else 0
        missing = self.pay(currency.RUNES, price, "gem lotto")
        if missing:
            self.s.send(0xb35, struct.pack("<3I", kind, NO_MONEY, missing))
            return
        if not price:
            self.use_free("gem")
        got = [pick(GEMS_COMMON)] if kind == 1 else [pick(GEMS_COMMON) for _ in range(9)] + [pick(GEMS_RARE)]
        random.shuffle(got)
        self.won("gem", [(g[0], 1) for g in got])
        self.s.send(0xb35, struct.pack("<II", kind, OK) + b"".join(struct.pack("<II", g[0], g[1]) for g in got))

    def gem_take(self, kind):
        self.s.send(0xb37, struct.pack("<II", kind, self.hand_over("gem")))
        self.gem_state()

    # --- requests ---
    def on_packet(self, op, p):
        u = struct.unpack(f"<{len(p) // 4}I", p[:len(p) // 4 * 4])
        if op in (0x893, 0xb00, 0xb32) and self.d.get("pending"):     # the window was opened again
            self.hand_over({0x893: "chest", 0xb00: "wheel", 0xb32: "gem"}[op])
        if op == 0x88d:
            self.chest_state()
        elif op == 0x893:
            self.chest_prizes()
        elif op == 0x88f and u:
            self.chest_draw(u[0])
        elif op == 0x891 and len(p) >= 5:
            self.chest_take(struct.unpack_from("<I", p, 1)[0])
        elif op == 0xb08:
            self.wheel_wait()
        elif op == 0xb00:
            self.wheel_state()
        elif op == 0xb02:
            self.wheel_spin()
        elif op == 0xb04 and u:
            self.wheel_take(u[0])
        elif op == 0xb06:
            self.wheel_refresh()
        elif op == 0xb30:
            self.gem_wait()
        elif op == 0xb32:
            self.gem_state()
        elif op == 0xb34 and u:
            self.gem_draw(u[0])
        elif op == 0xb36 and u:
            self.gem_take(u[0])


REQUESTS = (0x88d, 0x88f, 0x891, 0x893, 0xb00, 0xb02, 0xb04, 0xb06, 0xb08, 0xb30, 0xb32, 0xb34, 0xb36)
