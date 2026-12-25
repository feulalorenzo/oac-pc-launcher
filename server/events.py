"""The Event Book: small competitions that come and go by themselves.

Packets: those of the Weekly Tournament (tournament.py, which passes on what is not its own), plus
  S->C 0xac2  n x (event, u32 seconds left): new events           S->C 0xac3  u16 id: an event is over
  S->C 0xac8  event, u32 score, u32 rank: "Objective achieved", with the prize of the score reached
  S->C 0xac9  event, u32 score, u32 rank: "Event has ended", with the prize of the rank; the client shows it only
              to who reached the first score
  event (0x5014c8), kinds 0 and 1 ("Guild") in the Event Book, four at most: u16 id, u16 type (dailyevent_type),
              u32 map or item, u32 0, 5 x (u32 item, u32 score) of which 3 are shown, 5 x 12 u32 prizes for a rank
              (to, count, item, from...), u32 condition (dailyevent_type col 5: what goes in the text: 1 the item,
              6 and 13 the dungeon), u32 kind, u8, u32 order, u32 start, u32 end

Original: the events and their texts (dailyevent_type), the rules (text 0xa6f): they appear at random and last
differently, points for each goal done, prizes for the first 50 of the leaderboard (1, 2, 3, 4-20, 21-50: the window), with the same points who got there first
is ahead; from level 5 (wiki, update 2.5.0.0); prizes by mail (String_Mail 556..559); Hero Emblems (text 0x838) and
Energy Tablets (wiki, Dungeons) among them; the Southern Watcher Buck for the event of the Daily Quests (wiki).
Our guesses, neither the client nor the wiki tells: how many at a time and which together (SLOTS), how long
(LASTS), the scores to reach, the other prizes and how many.
The event of Nick's Arcade comes only when the Arcade opens within two days, and ends with it (arcade.py).
Left out: the events of what this server does not have yet (Dungeon Finder, duels, online bonus, Trial
Field, festivals) and the kills in the arena, which are in the Weekly Tournament.
"""
import datetime
import random
import struct
import time

import characters
import chat
import dungeon
import items
import mail
import tables
import tournament
from common import DAY_STARTS, game_day, log
from savefile import SaveFile

FILE = SaveFile("events.json", lambda: {"next": FIRST_ID, "events": []})
TYPES = {r[0]: r for r in tables.load("dailyevent_type")[1]}
LEATHER, CLOTH, DAILY_QUESTS, AUCTION, DUNGEON, LEVEL_UP, LOTTERY = 3, 2, 4, 6, 7, 8, 9
WORLD_BOSS, ARENA, LEGEND, HONOR, MOUNTS, PETS = 11, 14, 15, 20, 21, 22
BATTLE_KILLS, BATTLES, FLAGS = 16, 17, 18       # battlefield
ARCADE = 33                             # bets
MIN_LEVEL = 5
LASTS = (1, 2, 3)                       # days
PVP, PVE, SOLO = 0, 1, 2                # dailyevent_type col 1
SLOTS = (PVP, PVE, SOLO, SOLO)
# type -> scores of the three prizes
STEPS = {LEATHER: (3, 8, 15), CLOTH: (3, 8, 15), DAILY_QUESTS: (3, 8, 15), AUCTION: (1, 3, 6), DUNGEON: (1, 2, 4),
         LEVEL_UP: (1, 2, 4), LOTTERY: (1, 3, 5), WORLD_BOSS: (1, 2, 4), ARENA: (1, 3, 6), LEGEND: (1, 2, 4),
         HONOR: (50, 150, 300), MOUNTS: (1, 2, 4), PETS: (1, 2, 3),
         BATTLE_KILLS: (3, 8, 15), BATTLES: (1, 3, 6), FLAGS: (1, 3, 6), ARCADE: (5, 15, 30)}
GOODS = {LEATHER: (5199, 5200, 5201, 5202, 5203), CLOTH: (5204, 5205, 5206, 5207, 5208)}   # what monsters leave
PACKAGE, CHEST, ENERGY = 10948, 10949, 6520         # 3 Hero Emblems, 10 Hero Emblems, Energy Tablets
STEP_PRIZES = (PACKAGE, CHEST, ENERGY)
# from, to (the places are written in the client's window), item, how many
RANKS = ((1, 1, CHEST, 5), (2, 2, CHEST, 3), (3, 3, CHEST, 2), (4, 20, CHEST, 1), (21, 50, PACKAGE, 1))
CHAMPION = {DAILY_QUESTS: (8295, 1)}                # Bond: Southern Watcher Buck
SHOWN = 50
FIRST_ID, MAX_ID = 1000, 60000        # below 1000 the client shows no prizes in the leaderboard (0x4f0320)
SENDER = "Event Book"


def running():
    return FILE.data["events"]


def find(eid):
    return next((e for e in running() if e["id"] == eid), None)


def title(e):
    names = {r[0]: r[-1].strip("\0") for r in tables.load("String_dailyevent_en")[1]}
    t = names.get(TYPES[e["type"]][2], "Event")
    return t.replace("%s", items.name(e["about"])) if "%s" in t else t


def ends(e):
    """The seconds left."""
    return max(0, int(e["end"] - time.time()))


# ---------------------------------------------------------------------------------- the scores
def ranking(e):
    """Character ids, best first; with the same score the one who got it first."""
    sc = e["scores"]
    return [int(i) for i in sorted(sc, key=lambda i: (-sc[i][0], sc[i][1]))]


def score(e, cid):
    return e["scores"].get(str(cid), (0, 0))[0]


def rank(e, cid):
    ids = ranking(e)
    return ids.index(cid) + 1 if cid in ids else 0


def add(s, kind, n=1, where=0):
    add_to(s.hero["id"], s.hero.get("level", 1), kind, n, where)


def add_to(cid, level, kind, n=1, where=0):
    """A character, maybe not in the world, did something n times; where: the dungeon or the item it is about."""
    if n <= 0 or level < MIN_LEVEL:
        return
    settle()
    for e in running():
        if e["type"] != kind or e["about"] not in (0, where):
            continue
        before, now = score(e, cid), score(e, cid) + n
        e["scores"][str(cid)] = [now, time.time()]
        FILE.save()
        s = chat.ONLINE.get(cid)
        if s is not None:
            s.send(0xa73, struct.pack("<HI", e["id"], now))
        for item, need in e["steps"]:
            if before < need <= now:
                prize(cid, e, item, 1, "Event Reward",
                      f"Congratulations! You got the {items.name(item)} because of your hard work in {title(e)}!")
                if s is not None:
                    s.send(0xac8, record(e) + struct.pack("<II", need, rank(e, cid)))
        log(f"event {e['id']} ({title(e)}): {cid} has {now}")


def prize(cid, e, item, count, subject, text):
    mail.deliver(cid, 0, SENDER, subject, text, its=[{"id": 1, "entry": item, "count": count}])


# ---------------------------------------------------------------------------------- they come and go
def dungeons(legend):
    """Dungeons with bosses that everybody can reach: not those of the festivals (creature levels 25 / 77)."""
    return [m for m in sorted(dungeon.DUNGEON_MAPS) if m in REGULAR and dungeon.bosses_of(m, legend)]


REGULAR = {14, 17, 18, 22, 25, 29, 32, 33, 34, 40, 41, 42}


def arcade_day():
    """The day on which the next opening of Nick's Arcade ends, None if it is not soon."""
    import arcade
    start = arcade.opening()
    left = start + arcade.DAY_S - time.time()
    if arcade.mode() != "weekly" or not 6 * 3600 < left < 3 * arcade.DAY_S:
        return None
    return game_day(start) + datetime.timedelta(days=1)


def new_event(slot):
    """A random event for a place of the book, different from the ones there are."""
    used = {e["type"] for e in running()} | {FILE.data.get("last", {}).get(str(slot))}
    bets_until = arcade_day()
    pool = [t for t in STEPS if TYPES[t][1] == SLOTS[slot] and (t != ARCADE or bets_until)]
    kind = random.choice([t for t in pool if t not in used] or pool)
    about = random.choice(dungeons(kind == LEGEND)) if kind in (DUNGEON, LEGEND) else random.choice(GOODS.get(kind, (0,)))
    last = bets_until if kind == ARCADE else game_day() + datetime.timedelta(days=random.choice(LASTS))
    end = datetime.datetime(last.year, last.month, last.day, DAY_STARTS, tzinfo=datetime.timezone.utc)
    ranks = [list(r) for r in RANKS]
    if kind in CHAMPION:
        ranks[0][2:] = CHAMPION[kind]
    d = FILE.data
    e = {"id": d["next"], "slot": slot, "type": kind, "about": about, "start": int(time.time()),
         "end": int(end.timestamp()), "steps": [[i, n] for i, n in zip(STEP_PRIZES, STEPS[kind])], "ranks": ranks,
         "scores": {}}
    d["next"] = d["next"] + 1 if d["next"] < MAX_ID else FIRST_ID
    d.setdefault("last", {})[str(slot)] = kind
    d["events"].append(e)
    FILE.save()
    log(f"event {e['id']}: {title(e)} {about or ''} until {end:%Y-%m-%d %H:%M} GMT")
    return e


def close(e):
    """The end: the prizes of the leaderboard, for who has at least the first score."""
    running().remove(e)                     # first: a letter that fails must not pay twice
    FILE.save()
    ids = [i for i in ranking(e) if score(e, i) >= e["steps"][0][1]]
    there = {c["id"] for c in characters.by_ids(ids)}
    for k, cid in enumerate([i for i in ids if i in there], 1):
        r = next((r for r in e["ranks"] if r[0] <= k <= r[1]), None)
        if r is None:
            break
        prize(cid, e, r[2], r[3], "Leaderboard Reward", f"You finished in position {k} of {title(e)}. "
              "Congratulations! You got this reward for your bravery and hard work.")
        s = chat.ONLINE.get(cid)
        if s is not None:
            s.send(0xac9, record(e) + struct.pack("<II", score(e, cid), k))
    log(f"event {e['id']} ({title(e)}) over, {len(e['scores'])} players")


def settle():
    over = [e for e in running() if e["end"] <= time.time()]
    for e in over:
        close(e)
    free = [i for i in range(len(SLOTS)) if i not in {e["slot"] for e in running()}]
    new = [new_event(i) for i in free]
    for s in list(chat.ONLINE.values()):
        for e in over:
            s.send(0xac3, struct.pack("<H", e["id"]))
        if new:
            s.send(0xac2, packets(new))


# ---------------------------------------------------------------------------------- packets
def record(e):
    d = struct.pack("<HHII", e["id"], e["type"], e["about"], 0)
    for item, need in (e["steps"] + [[0, 0]] * 5)[:5]:
        d += struct.pack("<II", item, need)
    for first, last, item, count in (e["ranks"] + [[0, 0, 0, 0]] * 5)[:5]:
        d += struct.pack("<4I", last, count, item, first) + bytes(8 * 4)
    r = TYPES[e["type"]]
    return d + struct.pack("<IIBIII", r[5], 0, 1, e["slot"] + 1, e["start"], e["end"])


def packets(es):
    return b"".join(record(e) + struct.pack("<I", ends(e)) for e in es)


def listing():
    settle()
    return packets(running())


def on_score(s, eid):
    e = find(eid)
    if e is not None:
        s.send(0xa73, struct.pack("<HI", eid, score(e, s.hero["id"])))


def on_board(s, eid):
    e = find(eid)
    if e is None:
        return
    page = [tournament.record(c["id"], k, c, score(e, c["id"]))
            for k, c in enumerate(characters.by_ids(ranking(e)[:SHOWN]), 1)]
    s.send(0xa71, record(e) + struct.pack("<IHH", ends(e), len(page), 0) + b"".join(page))


def on_rank(s, eid):
    e = find(eid)
    if e is not None:
        s.send(0xa75, struct.pack("<HI", eid, rank(e, s.hero["id"])))
