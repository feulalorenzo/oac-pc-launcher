"""Weekly Tournament: the board next to Valkyry (Still Ladder) and Warlordon (Glory Plaza) in Greenmont.

Packets (libGame 4.2.5, seen on the screen):
  C->S 0xac0  what is on (login, Event Book)      -> 0xac1 n x (event, u32 seconds left)
  C->S 0xa72  u16 event id                        -> 0xa73 u16 event id, u32 own score
  C->S 0xa70  u16 event id, u8 page (0)           -> 0xa71 event, u32 seconds left, u16 n, u16 m, n + m x record
              (0x501fe0: u64 guid, u32 rank, str name, u8 class, str guild, u32 score): the leaderboard
  C->S 0xa74  u16 event id                        -> 0xa75 u16 event id, u32 own rank
  S->C 0xa76  u16 event id, str name: the new champion, for everybody
  event (0x5014c8): u16 id, u16 theme, u32, u32, 5 x (u32 item, u32 score) prizes for a score (none here),
              5 x 12 u32 prizes for a rank (to, ?, item, from, ?...), u32, u32 kind (0/1 Event Book, 2 weekly
              tournament, 3 the guilds' one), u8, u32 order, u32 start, u32 end
  themes (0x416d78): 0 Dungeons, 23 Arenas, 5 Honor Points...

Rules from the game's own texts (0x794, 0x795, String_Menu 8445..8455): players of level 70 and more; Arenas: kills
in the arena; Dungeons: dungeons of level 70 finished in Legend; the same score: who got it first is ahead. At the
end of the week, by mail: gold to the first 50; items to the first 20: healing items (11-20), Excited or Energy
Tablets (2-10), a special piece of equipment to the champion.
The guilds' leaderboard (event 2, kind 3, theme Honor Points; text 0x8ce): the Honor Points gained in a team with four
members of the same guild count for the guild, for ever, whoever leaves it. Its prizes are the items "For the Champion /
second-place / third-place Guild", for every member of those guilds (that everybody gets one is a guess).
Our guesses: the two themes take turns, a week each, from Monday; the amounts (GOLD, PRIZES); the champion of
the dungeons gets the other emblem; a dungeon is finished when all its legendary bosses fell to the same hero.
"""
import datetime
import json
import os
import struct
import time

import characters
import chat
import guild
import mail
import world
from common import log

FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "tournament.json")
ID, KIND = 1, 2
GUILDS, GUILDS_KIND, HONOR = 2, 3, 5
GUILD_TEAM = 4
GUILD_PRIZES = (11351, 11352, 11353)
ARENAS, DUNGEONS = 23, 0
MIN_LEVEL = 70
WOLF, BEAR = 7586, 8564                 # Wolf / Bear Emblem of Battlefront Champion (21 days)
EXCITED, ENERGY, POTION = 7538, 6520, 7534
CHAMPION = {ARENAS: WOLF, DUNGEONS: BEAR}
# last rank -> items: 10 Excited Tablets to the first half of the top 10, 10 Energy Tablets to the other
PRIZES = ((5, EXCITED, 10), (10, ENERGY, 10), (20, POTION, 10))
GOLD = ((1, 100), (10, 50), (20, 30), (50, 10))     # last rank -> gold
SHOWN = 50
_db = None


def monday(t=None):
    d = datetime.date.fromtimestamp(t or time.time())
    return d - datetime.timedelta(days=d.weekday())


def starts(day):
    return int(time.mktime(day.timetuple()))


def db():
    global _db
    if _db is None:
        try:
            with open(FILE, encoding="utf-8") as f:
                _db = json.load(f)
        except (OSError, ValueError):
            _db = {}
        if "week" not in _db:
            _db.update(week=monday().isoformat(), scores={})
    return _db


def save():
    os.makedirs(os.path.dirname(FILE), exist_ok=True)
    with open(FILE + ".tmp", "w", encoding="utf-8") as f:
        json.dump(db(), f, ensure_ascii=False, indent=1)
    os.replace(FILE + ".tmp", FILE)


def week():
    return datetime.date.fromisoformat(db()["week"])


def theme():
    return ARENAS if week().toordinal() // 7 % 2 == 0 else DUNGEONS


def left():
    return max(0, starts(week() + datetime.timedelta(days=7)) - int(time.time()))


def ranking():
    """Character ids, best first; with the same score the one who got it first."""
    sc = db()["scores"]
    return [int(i) for i in sorted(sc, key=lambda i: (-sc[i][0], sc[i][1]))]


def score(cid):
    return db()["scores"].get(str(cid), (0, 0))[0]


def add(s, kind):
    settle()
    c = s.hero
    if kind != theme() or c.get("level", 1) < MIN_LEVEL:
        return
    db()["scores"][str(c["id"])] = [score(c["id"]) + 1, time.time()]
    save()
    send_score(s)
    log(f"tournament: {c['name']} has {score(c['id'])}")


def guild_ranking():
    """Guild ids, best first."""
    sc = db().get("guilds", {})
    return [int(i) for i in sorted(sc, key=lambda i: (-sc[i][0], sc[i][1])) if i in guild.db()["guilds"]]


def on_honor(s, n):
    """Honor Points for a hero: for its guild too, with four of the same guild in the team."""
    import pvp
    g = guild.of(s)
    if not n or g is None or s.hero.get("level", 1) < MIN_LEVEL \
            or sum(guild.of(x) is g for x in pvp.allies(s)) < GUILD_TEAM:
        return
    settle()
    sc = db().setdefault("guilds", {})
    sc[str(g["id"])] = [sc.get(str(g["id"]), (0, 0))[0] + n, time.time()]
    save()
    log(f"tournament: the guild {g['name']!r} has {sc[str(g['id'])][0]} Honor Points")


def on_arena_kill(s):
    add(s, ARENAS)


def on_boss_killed(s, cr):
    """A legendary boss fell: is its dungeon finished?"""
    import bosses
    if not getattr(cr, "legend", False):
        return
    todo = {x.id for x in (world.Creature(r, True) for r in world.spawns(cr.map) if len(r) > 35 and r[35])
            if bosses.is_boss(x) and x.level >= MIN_LEVEL}
    c = s.hero
    if cr.id not in todo:
        return
    fallen = c.setdefault("legend_bosses", {})
    have = set(fallen.get(str(cr.map), ())) & todo | {cr.id}
    fallen[str(cr.map)] = [] if have == todo else sorted(have)
    characters.update(c["id"], legend_bosses=fallen)
    log(f"tournament: {c['name']}, map {cr.map}: {len(have)}/{len(todo)} legendary bosses")
    if have == todo:
        add(s, DUNGEONS)


# ---------------------------------------------------------------------------------- end of the week
def prize(rank, th):
    if rank == 1:
        return CHAMPION[th], 1
    return next(((i, n) for last, i, n in PRIZES if rank <= last), None)


def settle():
    if monday() <= week():
        return
    th, ids, gs = theme(), ranking(), guild_ranking()
    names = {c["id"]: c["name"] for c in characters.by_ids(ids)}
    ids = [i for i in ids if i in names]
    old = db()["week"]
    db().update(week=monday().isoformat(), scores={}, guilds={})     # first: a letter that fails must not pay twice
    save()
    for rank, i in enumerate(ids[:SHOWN], 1):
        it = prize(rank, th)
        gold = next(g for last, g in GOLD if rank <= last)
        mail.deliver(i, 0, "Weekly Tournament", "Weekly Tournament", f"You finished in position {rank} of the "
                     f"{'Arena' if th == ARENAS else 'Dungeon'} tournament. Here is your reward.", gold * 10000,
                     [{"id": 1, "entry": it[0], "count": it[1]}] if it else [])
    for g, item in zip((guild.db()["guilds"][str(i)] for i in gs), GUILD_PRIZES):
        for i in g["members"]:
            mail.deliver(int(i), 0, "Guild Leaderboard", "Guild Leaderboard Reward", "Congratulations! Here is your guild "
                         "leaderboard reward for last week. Enjoy!", 0, [{"id": 1, "entry": item, "count": 1}])
    log(f"tournament: week {old} over, {len(ids)} players")
    if ids:
        for s in list(chat.ONLINE.values()):
            s.send(0xa76, struct.pack("<H", ID) + chat_str(names[ids[0]]))


# ---------------------------------------------------------------------------------- packets
def chat_str(t):
    b = t.encode("utf-8")
    return struct.pack("<H", len(b)) + b


def event():
    th = theme()
    d = struct.pack("<HHII", ID, th, 0, 0) + bytes(5 * 8)
    for first, last, item in ((1, 1, CHAMPION[th]), (2, 10, EXCITED), (11, 20, POTION), (0, 0, 0), (0, 0, 0)):
        d += struct.pack("<4I", last, 0, item, first) + bytes(8 * 4)
    begin = starts(week())
    return d + struct.pack("<IIBIII", 0, KIND, 1, 1, begin, begin + 7 * 86400)


def guild_event():
    d = struct.pack("<HHII", GUILDS, HONOR, 0, 0) + bytes(5 * 8)
    for k, item in enumerate(GUILD_PRIZES + (0, 0), 1):
        d += struct.pack("<4I", k if item else 0, 0, item, k if item else 0) + bytes(8 * 4)
    begin = starts(week())
    return d + struct.pack("<IIBIII", 0, GUILDS_KIND, 1, 2, begin, begin + 7 * 86400)


def guild_record(gid, rank):
    g = guild.db()["guilds"][str(gid)]
    return (struct.pack("<QI", gid, rank) + chat_str(g["name"]) + struct.pack("<B", 0) + chat_str(g["name"])
            + struct.pack("<I", db()["guilds"][str(gid)][0]))


def record(cid, rank, c):
    g = guild.of_id(cid)
    return (struct.pack("<QI", 0x20a << 32 | cid, rank) + chat_str(c["name"]) + struct.pack("<B", c.get("kind", 1))
            + chat_str(g["name"] if g else "") + struct.pack("<I", score(cid)))


def send_score(s):
    s.send(0xa73, struct.pack("<HI", ID, score(s.hero["id"])))


def on_events(s, p):
    settle()
    s.send(0xac1, event() + struct.pack("<I", left()) + guild_event() + struct.pack("<I", left()))


def on_score(s, p):
    if struct.unpack_from("<H", p)[0] == GUILDS:
        g = guild.of(s)
        return s.send(0xa73, struct.pack("<HI", GUILDS, db().get("guilds", {}).get(str(g["id"]), (0,))[0] if g else 0))
    if struct.unpack_from("<H", p)[0] == ID:
        send_score(s)


def on_board(s, p):
    if struct.unpack_from("<H", p)[0] == GUILDS:
        settle()
        page = [guild_record(i, k) for k, i in enumerate(guild_ranking()[:SHOWN], 1)]
        return s.send(0xa71, guild_event() + struct.pack("<IHH", left(), len(page), 0) + b"".join(page))
    if struct.unpack_from("<H", p)[0] != ID:
        return
    settle()
    page = [record(c["id"], k, c) for k, c in enumerate(characters.by_ids(ranking()[:SHOWN]), 1)]
    s.send(0xa71, event() + struct.pack("<IHH", left(), len(page), 0) + b"".join(page))


def on_rank(s, p):
    if struct.unpack_from("<H", p)[0] == GUILDS:
        g, ids = guild.of(s), guild_ranking()
        return s.send(0xa75, struct.pack("<HI", GUILDS, ids.index(g["id"]) + 1 if g and g["id"] in ids else 0))
    if struct.unpack_from("<H", p)[0] == ID:
        ids = ranking()
        cid = s.hero["id"]
        s.send(0xa75, struct.pack("<HI", ID, ids.index(cid) + 1 if cid in ids else 0))


HANDLERS = ((0xac0, on_events, 0), (0xa72, on_score, 2), (0xa70, on_board, 3), (0xa74, on_rank, 2))
