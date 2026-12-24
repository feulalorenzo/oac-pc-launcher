"""The DAILY window: the 30-day Daily Bonus and the Daily Activity.

Packets (libGame 4.2.5):
  C->S 0xb20  u64 hero: the activities        -> 0xb21 u32 points of today, u32 n, n x (u32 id (icon), u32 type (text),
              u32 done, u32 target, u32 points), 6 x reward (u32 item, u32 amount, u32 points needed, u32 kind: 0 item,
              1 copper, 2 runes, 100 the end of the bar), u32 n, n x u32 (1 = taken)
  C->S 0xb23  "Collect All"
  C->S 0xb25  u64 hero: the calendar          -> 0xb26 u32 days logged in, u32 days to the end, 30 x (u32 item, u32 count),
              6 x (u32 item, u32 count, u32 1 = taken): the Royal bonuses of days 5, 10... 30
  S->C 0xb24  the window at the login: u32 item, u32 count of today, u32 item, u32 count of tomorrow, u32 days logged in,
              u32 days to the end. Its OK is C->S 0xb27 u64 hero: takes today's bonus
  S->C 0xb28  the red dot on the DAILY button

Original: the bonuses (table new_daily_bonus, rows 4..6: the Fashion Pack on day 26 is the one of update 3.0.0.0),
the three sets one after the other (wiki, same update), the activities with their points and rewards (daily_activity,
daily_activity_reward), the rules (texts 0xa63, 0xc38, 0xc3b): from level 3; a cycle lasts 30 days, who skips a day
gets that day's bonus at the next login and at the end misses the last one; activities are of the account and
what is not collected is lost at the reset, 3:00 GMT (the quiz of String_Menu 9064).
Our guess: the calendar too belongs to the account.
Not here: the Royal bonuses (Royal 4 or higher: this server has no Royal levels) and the activities whose feature
does not exist yet (Dungeon Finder, battlefield, combining gems and Manaprisms, feeding a Protector).
"""
import asyncio
import datetime
import struct

import currency
import dungeon
import items
import loot
import mail
import tables
from common import game_day, log
from savefile import SaveFile

FILE = SaveFile("daily.json", dict)         # account -> {"bonus": ..., "activity": ...}
MIN_LEVEL, DAYS = 3, 30
SETS = [r for r in tables.load("new_daily_bonus")[1] if r[1] == 1]
QUEST, ARENA, LOTTERY, LEGEND, NORMAL, WORLD_BOSS = 1, 4, 6, 7, 8, 9        # daily_activity col 3
ACTIVITIES = [(r[0], r[3], r[4], r[5]) for r in tables.load("daily_activity")[1]]       # id, type, target, points
REWARDS = [tuple(r) for r in tables.load("daily_activity_reward")[1]][:6]   # id, points, item, amount, kind
ITEM, COPPER, RUNES, END = 0, 1, 2, 100
SENDER = "Daily Bonus"
WINDOW_S = 9.0                              # after the map: the game interface must be there


def prizes(row):
    """The 30 bonuses of a set, then the 6 Royal ones: [(item, count)]."""
    return [tuple(int(x) for x in v.strip("\0").split(",")) for v in row[2:38]]


def of(uid):
    return FILE.data.setdefault(str(uid), {})


def uid(s):
    return s.hero["account"]


def hand_over(s, entry, count, title, text):
    """In the bag, or by mail when it is full."""
    if not items.give(s, entry, count):
        mail.deliver(s.hero["id"], 0, SENDER, title, text, its=[{"id": 1, "entry": entry, "count": count}])


# ---------------------------------------------------------------------- Daily Bonus
def bonus(s):
    """The account's calendar; a new one when its 30 days are over."""
    b, today = of(uid(s)).get("bonus"), game_day()
    if b is None or (today - datetime.date.fromisoformat(b["start"])).days >= DAYS:
        b = of(uid(s))["bonus"] = {"set": (b["set"] + 1) % len(SETS) if b else 0, "start": today.isoformat(),
                                   "taken": 0, "last": ""}
        FILE.save()
    return b


def due(s):
    """Is there a bonus to take today?"""
    return s.hero.get("level", 1) >= MIN_LEVEL and bonus(s)["last"] != game_day().isoformat()


def day(s):
    """Today's place in the calendar, 1..30."""
    b = bonus(s)
    return min(DAYS, b["taken"] + (b["last"] != game_day().isoformat()))


def days_left(s):
    return DAYS - (game_day() - datetime.date.fromisoformat(bonus(s)["start"])).days - 1


def send_calendar(s):
    ps = prizes(SETS[bonus(s)["set"]])
    d = struct.pack("<II", day(s), days_left(s)) + b"".join(struct.pack("<II", *p) for p in ps[:DAYS])
    s.send(0xb26, d + b"".join(struct.pack("<III", *p, 0) for p in ps[DAYS:]))


def send_today(s):
    n, k = day(s), bonus(s)["set"]
    now = prizes(SETS[k])[n - 1]
    then = prizes(SETS[k])[n] if n < DAYS else prizes(SETS[(k + 1) % len(SETS)])[0]
    s.send(0xb24, struct.pack("<6I", *now, *then, n, days_left(s)))


def on_calendar(s, p):
    send_calendar(s)


def on_take(s, p):
    if not due(s):
        return
    b, n = bonus(s), day(s)
    entry, count = prizes(SETS[b["set"]])[n - 1]
    b.update(taken=n, last=game_day().isoformat())
    FILE.save()
    log(f"daily bonus: {s.hero['name']}, day {n} of set {b['set'] + 1}: {items.name(entry)} x{count}")
    hand_over(s, entry, count, "Daily Bonus Reward", "Congratulations! Here is your daily bonus reward. Enjoy!")
    if to_collect(s):
        s.send(0xb28)


# ---------------------------------------------------------------------- Daily Activity
def activity(s):
    a, today = of(uid(s)).get("activity"), game_day().isoformat()
    if a is None or a["day"] != today:
        a = of(uid(s))["activity"] = {"day": today, "done": {}, "taken": []}
    return a


def points(a):
    return sum(pts for _, kind, target, pts in ACTIVITIES if a["done"].get(str(kind), 0) >= target)


def to_collect(s):
    a = activity(s)
    return [r for r in REWARDS if r[4] != END and r[1] <= points(a) and r[0] not in a["taken"]]


def count(s, kind):
    """The hero did something the Daily Activity counts."""
    a = activity(s)
    target = next(t for _, k, t, _ in ACTIVITIES if k == kind)
    n = a["done"].get(str(kind), 0)
    if n >= target:
        return
    a["done"][str(kind)] = n + 1
    FILE.save()
    if n + 1 == target:
        log(f"daily activity: {s.hero['name']} finished {kind}, {points(a)} points")
        if to_collect(s):
            s.send(0xb28)


def on_activity(s, p):
    a = activity(s)
    d = struct.pack("<II", points(a), len(ACTIVITIES))
    for i, kind, target, pts in ACTIVITIES:
        d += struct.pack("<5I", i, kind, min(a["done"].get(str(kind), 0), target), target, pts)
    for i, need, entry, amount, kind in REWARDS:
        d += struct.pack("<4I", entry, amount, need, kind)
    d += struct.pack(f"<I{len(REWARDS)}I", len(REWARDS), *(int(r[0] in a["taken"]) for r in REWARDS))
    s.send(0xb21, d)


def on_collect(s, p):
    for i, need, entry, amount, kind in to_collect(s):
        activity(s)["taken"].append(i)
        FILE.save()
        log(f"daily activity: {s.hero['name']} takes the reward of {need} points")
        if kind == ITEM:
            hand_over(s, entry, amount, "Daily Activity Reward",
                      "Congratulations! Here is your daily activity reward. Enjoy!")
        elif kind == COPPER:
            loot.give_money(s, amount)
        elif kind == RUNES:
            currency.give(s, currency.RUNES, amount, "daily activity")


# ---------------------------------------------------------------------- what the hero does
def on_enter(s):
    """The hero has entered the world: today's bonus, or the red dot."""
    def show():
        if getattr(s, "hero", None) is None or getattr(s, "left_world", False):
            return
        if due(s):
            send_today(s)
        elif to_collect(s):
            s.send(0xb28)
    asyncio.get_running_loop().call_later(WINDOW_S, show)


def on_boss_killed(s, cr):
    """A boss fell to the hero or its team: a World Boss of Polynia Island, or the last one of a dungeon."""
    import achievements
    import events
    if cr.map not in dungeon.DUNGEON_MAPS:
        if cr.level >= dungeon.WORLD_BOSS_LEVEL:
            events.add(s, events.WORLD_BOSS)
            if cr.map == dungeon.POLYNIA:
                count(s, WORLD_BOSS)
    elif dungeon.finished(s, cr):
        legend = dungeon.is_legend(s.hero, cr.map)
        achievements.on_dungeon(s, cr.map, legend)
        count(s, LEGEND if legend else NORMAL)
        events.add(s, events.LEGEND if legend else events.DUNGEON, where=cr.map)


HANDLERS = ((0xb20, on_activity, 0), (0xb23, on_collect, 0), (0xb25, on_calendar, 0), (0xb27, on_take, 0))
