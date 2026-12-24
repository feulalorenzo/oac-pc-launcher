"""League (the LEAGUE button): tiers and divisions of the ratings, season, leaderboards. Matches and
ratings are those of arena.py and battlefield.py (data/arena.json also keeps the season).

Packets (libGame 4.2.5, every field seen on the screen):
  C->S 0xad0  the window opens                    -> 0xad1 u8 1, u32 seconds to the end of the season, u32 Honor
              Points of today, u32 daily limit, u32 of the season, u32 its limit, then for 2v2, 4v4 and battlefield
              7 x u32 (0x4f1758): tier 0..4, division 0..2, f32 progress to the next division, wins, losses,
              draws, rating ("Lv."). The numbers next to the two limits come from hero fields 82 (today) and
              81 (season)
  C->S 0xad2  u8 mode 1..3, u8 list (1 my League, 2 top players, 3 friends), u32 first, u32 count
              -> 0xad3 u8 mode, u8 list, u32 total, u32 first, u32 n, n x record; arenas: the record of
              arena.record_data, str guild, u32; battlefield: u64, u32 rating, 3 x u32, u32 position,
              u8 class, str name, str guild, u32

From the client: tiers, thresholds and the item of each tier at the end of the season (league_config), season
of 21 days (text 0x8a4), 1500 Honor Points a day. Our guesses: one item for each mode played (the table has 9
columns, all the same), the limit of the season (the daily one x 21), everybody back to 1500 with a new season.
Unknown, not done: the "extra reward" of the daily limit.
"""
import struct
import time

import arena
import characters
import guild
import mail
import tables
from common import log

SEASON_S = 21 * 86400
SEASON_HONOR = arena.HONOR_DAY * 21
BATTLEFIELD = 3
MODES = {1: 0, 2: 2, 3: BATTLEFIELD}        # window -> mode of the ratings
MY_LEAGUE, TOP, FRIENDS = 1, 2, 3

_CONFIG = tables.load("league_config")[1]
TIERS = [r[1].strip("\x00").title() for r in _CONFIG]
STEPS = [[int(v) for v in r[2].strip("\x00").split(",") if int(v) >= 0] for r in _CONFIG]
REWARDS = [r[3] for r in _CONFIG]


def place(rating):
    """(tier, division, progress to the next division) of a rating."""
    tier = max(i for i, st in enumerate(STEPS) if rating >= st[0])
    st = STEPS[tier]
    div = max(i for i, v in enumerate(st[:3]) if rating >= v)
    if len(st) < 2:                         # Diamond: nothing above
        return tier, 0, 1.0
    lo, hi = max(st[div], arena.START_RATING - 100), st[div + 1]     # Bronze I starts from 0: nobody is there
    return tier, div, min(1.0, max(0.0, (rating - lo) / (hi - lo)))


# ---------------------------------------------------------------------------------- season
def season():
    db = arena.db()
    if "season" not in db:
        db["season"] = {"n": 1, "ends": int(time.time()) + SEASON_S}
        arena.save()
    return db["season"]


def honor(c):
    """Honor Points gained this season."""
    n, points = c.get("honor_season", (0, 0))
    return points if n == season()["n"] else 0


def settle():
    """The season is over: the item of the tier by mail, then everybody starts again."""
    now, sea = time.time(), season()
    if now < sea["ends"]:
        return
    if any(m.state != "over" for m in arena.MATCHES.values()):       # the last battles still count
        return
    db = arena.db()
    for cid, modes in db["players"].items():
        for mode, r in modes.items():
            tier, div, _ = place(r["rating"])
            if REWARDS[tier] and characters.by_ids([int(cid)]):
                n = arena.SIZE.get(int(mode))
                where = f"Arena {n}v{n}" if n else "Battlefield"
                mail.deliver(int(cid), 0, "League", "League reward", f"The season is over: you reached {TIERS[tier]} "
                             f"{'I' * (div + 1)} in the {where}. Here is your reward.", 0,
                             [{"id": 1, "entry": REWARDS[tier], "count": 1}])
    log(f"league: season {sea['n']} over, {len(db['players'])} players")
    db["players"] = {}
    sea["n"] += 1
    while sea["ends"] <= now:
        sea["ends"] += SEASON_S
    arena.save()


# ---------------------------------------------------------------------------------- the window
def on_open(s, p):
    settle()
    d = struct.pack("<B5I", 1, max(0, int(season()["ends"] - time.time())), arena.honor_today(s.hero), arena.HONOR_DAY,
                    honor(s.hero), SEASON_HONOR)
    for q in MODES.values():
        r = arena.record(s.hero["id"], q)
        d += struct.pack("<IIf4I", *place(r["rating"]), r["win"], r["loss"], r["draw"], r["rating"])
    s.send(0xad1, d)


def on_list(s, p):
    mode, which, first, count = struct.unpack_from("<BBII", p)
    q = MODES.get(mode)
    if q is None:
        return
    ids = arena.board(q)
    if which == MY_LEAGUE:
        mine = place(arena.record(s.hero["id"], q)["rating"])[0]
        ids = [i for i in ids if place(arena.record(i, q)["rating"])[0] == mine]
    elif which == FRIENDS:
        mates = set(s.hero.get("friends") or []) | {s.hero["id"]}
        ids = [i for i in ids if i in mates]
    page = []
    for k, c in enumerate(characters.by_ids(ids[first:first + min(count, 50)])):
        g = guild.of_id(c["id"])
        name = arena.pstr(g["name"] if g else "")
        if q == BATTLEFIELD:
            r = arena.record(c["id"], q)
            d = struct.pack("<Q5IB", arena.guid_of(c["id"]), r["rating"], r["win"], r["loss"], r["draw"], first + k + 1,
                            c.get("kind", 1)) + arena.pstr(c["name"])
        else:
            d = arena.record_data(c["id"], q, first + k + 1, c)
        page.append(d + name + struct.pack("<I", c.get("level", 1)))
    s.send(0xad3, struct.pack("<BBIII", mode, which, len(ids), first, len(page)) + b"".join(page))


HANDLERS = ((0xad0, on_open, 0), (0xad2, on_list, 10))
