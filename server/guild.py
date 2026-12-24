"""Guilds (client 4.2.5: DlgGuildCreate, the guild window, DlgPlayerLink). Saved in data/guilds.json.

A Guild Manager (creature 1924) sells the Guild Stone (item 3800, 5 gold); using it opens the window where the
name is written. Level 70 is needed to create or join a guild (the client's own text).

  C->S 0x856 CREATE    str name, u64 stone, u32
  S->C 0x857           u32 result (> 0 done, -2 failed, -3 name in use, -4 Level 70 needed), u32 guild
  C->S 0x868 ASK       no data -> S->C 0x869 INFO  u32 1 + guild (0x56e300) + u32 n, n x member (0x56ebdc);
                       u32 0 = no guild. 0x867: the same without members
  C->S 0x858 QUIT      u32 hero, u32 guild; of the leader: the guild ends. S->C 0x859 u32 1
  C->S 0x85a INVITE    u32 1, str name, u32 guild. S->C 0x85b u32 result (1 sent, 0x61 already invited, 0x62
                       full, 0x63 no such player, 0x64 / 0x66 has a guild, 0x65 offline), str name
  S->C 0x85d INVITED   str who, str guild, u32 guild id, u32 who -> C->S 0x85c u32 who, u32 guild id, u8 yes
                       (0x88c u32, u32, u32 code: busy)
  S->C 0x85e           str name, u32 joined, for who invited;  0x85f u32 joined, for the invited
  C->S 0x860 KICK      u32 member, u32 guild. S->C 0x861 u32 1 to the one kicked
  C->S 0x862 RANK      u32 member, u32 new rank, u32 guild (0 = hands over the lead). S->C 0x863 str, u32, u32
  C->S 0x864 NOTE      u32 member, str, u32 guild. S->C 0x865 str
  C->S 0x86a TITLE     u32 rank, str, u32 guild. S->C 0x86b u32 1
  C->S 0x86c NOTICE    str, u32, u32. S->C 0x86d u32 1
  C->S 0x8a5 BROADCAST str, u32, u32
  C->S 0x8a7 LEVEL UP  u32 guild, u32 level. S->C 0x8a8 u32 result (LEVEL_*), u32
  C->S 0x8a9 DONATE    u32 Hero Emblems, u32 guild. S->C 0x8aa u32 0 done / 4 not enough, u32
  S->C EVENTS (0x562334) u32 guild, str a, str b, str rank title, u32: a line in the chat, then the client asks
              0x868.
              0x86e a joined, 0x86f the leader is b, 0x870 the rank of b is now the title / u32, 0x871 b kicked,
              0x872 a left, 0x873 notice a, 0x876 disbanded, 0x8a6 broadcast a, 0x8ab level b + 1,
              0x8ac a donated b

Ranks: 0 leader, 1 administrator, 2 member, 3 new member. Our guesses: what a level costs, how much Guild
Vitality a quest or a lottery draw gives (the client only tells that they do). The guild spells are in
guildspells.py, the mailbox and the rivals in guildrivals.py, the leaderboard in tournament.py.
"""
import json
import os
import struct
import time

import characters
import chat
import currency
import group
import items
import players
from chat import pstr, rstr
from common import DATA_DIR, log

import guildrivals          # noqa: E402  (they need this module)
import guildspells          # noqa: E402

PATH = os.path.join(DATA_DIR, "guilds.json")
STONE = 3800
LEVEL = 70
MAX_MEMBERS = 240         # the window of the client has no more places
LEADER, ADMIN, MEMBER, NEW = 0, 1, 2, 3
MAX_LEVEL = 10
VITALITY = {"quest": 10, "lottery": 5, "honor": 10}
INVITE_S = 60.0
NAME_MAX, NOTE_MAX, TEXT_MAX = 24, 60, 300
SENT, INVITED, FULL, UNKNOWN, HAS_GUILD, OFFLINE = 1, 0x61, 0x62, 0x63, 0x64, 0x65
LEVEL_DONE, LEVEL_MAX, LEVEL_RIGHTS, LEVEL_VITALITY, LEVEL_EMBLEMS = range(5)
JOINED, NEW_LEADER, RANK, KICKED, LEFT, NOTICE, DISBANDED = 0x86e, 0x86f, 0x870, 0x871, 0x872, 0x873, 0x876
BROADCAST, LEVEL_UP, DONATED = 0x8a6, 0x8ab, 0x8ac
NO_LEVEL = "You cannot create or join a guild before you reach Level 70."

INVITES = {}              # invited character id -> (guild id, inviter id, when)
_db = None


def db():
    """{"next": id, "guilds": {id: guild}}; guild: name, level, vitality, emblems, notice, titles (4),
    members {character id: {"rank", "note"}}."""
    global _db
    if _db is None:
        try:
            with open(PATH, encoding="utf-8") as f:
                _db = json.load(f)
        except FileNotFoundError:
            _db = {"next": 1, "guilds": {}}
    return _db


def save():
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(db(), f, indent=1, ensure_ascii=False)
    os.replace(tmp, PATH)


def of_id(cid):
    return next((g for g in db()["guilds"].values() if str(cid) in g["members"]), None)


def of(s):
    c = getattr(s, "hero", None)
    return of_id(c["id"]) if c else None


def rank(g, cid):
    return g["members"][str(cid)]["rank"]


def sessions(g):
    return [s for s in (group.online(int(i)) for i in g["members"]) if s is not None]


def tag(c):
    """Name of the guild in the data of a player ("- guild -" under the name), then its title
    (String_Title: 1 is "Hello World"; 0 none)."""
    g = of_id(c["id"])
    return pstr(g["name"] if g else "") + struct.pack("<I", 0)


def cost(g):
    """(most Guild Vitality, vitality and Hero Emblems of the next level)."""
    n = g["level"]
    return 1000 * n, 500 * n, 20 * n


# ---------------------------------------------------------------------- packets
def info(g):
    most, vitality, emblems = cost(g)
    d = struct.pack("<I", g["id"]) + pstr(g["name"])
    d += struct.pack("<11I", 0, g["level"] - 1, 0, 0, 0, 0, g["vitality"], g["emblems"], 0, 0, 0)
    for i, title in enumerate(g["titles"]):
        d += pstr(title) + struct.pack("<II", 0xffffffff if i <= ADMIN else 0, 0)
    d += struct.pack("<I", len(g["members"])) + pstr(g["notice"])
    # the first: guild letters sent today
    d += struct.pack("<6I", guildrivals.sent_today(g), 0, most, 0, vitality, emblems)
    # the guild spells (guildspells.py). The id of the one being upgraded must be -1 when there is
    # none: with 0 the client believes it is over and asks 0x868 again at every frame, and each
    # answer empties the fields of the window.
    return d + guildspells.block(g)


def member(g, c):
    m = g["members"][str(c["id"])]
    s = group.online(c["id"])
    c = s.hero if s is not None else c
    x, y, z = c.get("pos", (0.0, 0.0, 0.0))
    return (pstr(m["note"]) + struct.pack("<I", m["rank"]) + pstr(c["name"])
            + struct.pack("<BH3fBIBBIB", min(c.get("level", 1), 255), c.get("map", 1), x, y, z,
                          c.get("race", 0) & 0xff, 0, s is not None, c.get("sex", 0), c["id"], c.get("kind", 1)))


def on_ask(s, p=b""):
    g = of(s)
    if g is None:
        return s.send(0x869, struct.pack("<I", 0))
    who = prune(g)
    if who:
        s.send(0x869, struct.pack("<I", 1) + info(g) + struct.pack("<I", len(who))
               + b"".join(member(g, c) for c in who))


def prune(g):
    """The characters of the guild, the best rank first; those deleted since then are taken out."""
    who = characters.by_ids([int(i) for i in g["members"]])
    if len(who) < len(g["members"]):
        have = {str(c["id"]) for c in who}
        g["members"] = {i: m for i, m in g["members"].items() if i in have}
        if not who:
            del db()["guilds"][str(g["id"])]
        elif all(m["rank"] for m in g["members"].values()):
            min(g["members"].values(), key=lambda m: m["rank"])["rank"] = LEADER
        save()
    return sorted(who, key=lambda c: (rank(g, c["id"]), c["name"]))


def tell(g, op, a="", b="", title="", n=0, but=None):
    for s in sessions(g):
        if s is not but:
            s.send(op, struct.pack("<I", g["id"]) + pstr(a) + pstr(b) + pstr(title) + struct.pack("<I", n))


def new_tag(s):
    """The name of the guild over the head changed: the others get the player again."""
    for x in players.seen_by(s):
        players.hide(x, s)
        players.show(x, s)
    guildspells.refresh(s)


# ---------------------------------------------------------------------- who is in it
def on_create(s, p):
    name, o = rstr(p, 0)
    name = " ".join(name.split())
    stone = struct.unpack_from("<Q", p, o)[0]
    c = s.hero
    it = next((x for x in items.bag(c) if items.guid(x) == stone and x["entry"] == STONE), None)
    result = 1
    if c.get("level", 1) < LEVEL:
        result = -4
    elif it is None or of(s) is not None or not 2 <= len(name) <= NAME_MAX or not name.isprintable():
        result = -2
    elif any(g["name"].lower() == name.lower() for g in db()["guilds"].values()):
        result = -3
    if result < 0:
        log(f"guild: {c['name']} cannot create {name!r} ({result})")
        return s.send(0x857, struct.pack("<iI", result, 0))
    items.take(s, it, 1)
    d = db()
    g = {"id": d["next"], "name": name, "level": 1, "vitality": 0, "emblems": 0, "notice": "",
         "titles": [""] * 4, "created": time.strftime("%Y-%m-%d %H:%M:%S"),
         "members": {str(c["id"]): {"rank": LEADER, "note": ""}}}
    d["next"] += 1
    d["guilds"][str(g["id"])] = g
    save()
    log(f"guild: {c['name']} creates {name!r}")
    s.send(0x857, struct.pack("<iI", 1, g["id"]))
    on_ask(s)
    new_tag(s)


def on_quit(s, p):
    g = of(s)
    if g is None:
        return s.send(0x859, struct.pack("<I", 1))
    cid = s.hero["id"]
    if rank(g, cid) == LEADER:
        there = sessions(g)
        log(f"guild: {s.hero['name']} disbands {g['name']!r}")
        tell(g, DISBANDED)
        del db()["guilds"][str(g["id"])]
        save()
        for x in there:
            x.send(0x859, struct.pack("<I", 1))
            new_tag(x)
        return
    del g["members"][str(cid)]
    save()
    log(f"guild: {s.hero['name']} leaves {g['name']!r}")
    s.send(0x859, struct.pack("<I", 1))
    new_tag(s)
    tell(g, LEFT, s.hero["name"])


def manager(s, most=ADMIN):
    """The guild of `s` if its rank allows it to manage it, else None after telling why."""
    g = of(s)
    if g is None:
        return None
    if rank(g, s.hero["id"]) > most:
        chat.system(s, "You don't have permission to do this.")
        return None
    return g


def on_invite(s, p):
    name = rstr(p, 4)[0]
    g = manager(s)
    if g is None:
        return

    def answer(n):
        s.send(0x85b, struct.pack("<I", n) + pstr(name))
    other = chat.by_name(name)
    if other is None:
        return answer(OFFLINE if characters.by_name(name) else UNKNOWN)
    cid = other.hero["id"]
    old = INVITES.get(cid)
    if of(other) is not None:
        return answer(HAS_GUILD)
    if len(g["members"]) >= MAX_MEMBERS:
        return answer(FULL)
    if old is not None and time.monotonic() - old[2] < INVITE_S:
        return answer(INVITED)
    if other.hero.get("level", 1) < LEVEL:
        chat.system(s, f"{other.hero['name']}: Level {LEVEL} is needed to join a guild.")
        return
    if s.hero["id"] in (other.hero.get("ignored") or []):
        return refused(s, other, g)
    INVITES[cid] = (g["id"], s.hero["id"], time.monotonic())
    other.send(0x85d, pstr(s.hero["name"]) + pstr(g["name"]) + struct.pack("<II", g["id"], s.hero["id"]))
    answer(SENT)
    log(f"guild: {s.hero['name']} invites {other.hero['name']} to {g['name']!r}")


def refused(host, s, g):
    host.send(0x85e, pstr(s.hero["name"]) + struct.pack("<I", 0))
    log(f"guild: {s.hero['name']} does not join {g['name']!r}")


def on_answer(s, p, yes=None):
    inv = INVITES.pop(s.hero["id"], None)
    if inv is None:
        return
    g, host = db()["guilds"].get(str(inv[0])), group.online(inv[1])
    yes = bool(p[8]) if yes is None else yes
    if g is None or not yes or time.monotonic() - inv[2] > INVITE_S:
        if g is not None and host is not None:
            refused(host, s, g)
        return
    if of(s) is not None or len(g["members"]) >= MAX_MEMBERS or s.hero.get("level", 1) < LEVEL:
        s.send(0x85f, struct.pack("<I", 0))
        if host is not None:
            refused(host, s, g)
        return
    g["members"][str(s.hero["id"])] = {"rank": NEW, "note": ""}
    save()
    log(f"guild: {s.hero['name']} joins {g['name']!r}")
    s.send(0x85f, struct.pack("<I", 1))
    if host is not None:
        host.send(0x85e, pstr(s.hero["name"]) + struct.pack("<I", 1))
    tell(g, JOINED, s.hero["name"])
    new_tag(s)


def on_busy(s, p):
    on_answer(s, p, yes=False)


def target(s, g, cid):
    """The member a manager acts on: somebody of a lower rank."""
    if str(cid) not in g["members"] or cid == s.hero["id"] or rank(g, cid) <= rank(g, s.hero["id"]):
        chat.system(s, "You don't have permission to do this.")
        return None
    return next(iter(characters.by_ids([cid])), None)


def on_kick(s, p):
    cid = struct.unpack_from("<I", p)[0]
    g = manager(s)
    c = g and target(s, g, cid)
    if not c:
        return
    tell(g, KICKED, s.hero["name"], c["name"])
    del g["members"][str(cid)]
    save()
    log(f"guild: {c['name']} kicked from {g['name']!r}")
    x = group.online(cid)
    if x is not None:
        x.send(0x861, struct.pack("<I", 1))
        x.send(0x859, struct.pack("<I", 1))
        new_tag(x)


def on_rank(s, p):
    cid, new = struct.unpack_from("<II", p)
    g = manager(s)
    c = g and target(s, g, cid)
    if not c or new > NEW:
        return
    mine = rank(g, s.hero["id"])
    if new == LEADER and mine == LEADER:
        g["members"][str(s.hero["id"])]["rank"] = ADMIN
    elif new <= mine:
        chat.system(s, "You don't have permission to do this.")
        return
    g["members"][str(cid)]["rank"] = new
    save()
    log(f"guild: rank of {c['name']} is {new}")
    s.send(0x863, pstr(c["name"]) + struct.pack("<II", cid, new))
    if new == LEADER:
        tell(g, NEW_LEADER, s.hero["name"], c["name"])
    else:
        tell(g, RANK, s.hero["name"], c["name"], g["titles"][new], new)


# ---------------------------------------------------------------------- texts
def on_note(s, p):
    cid = struct.unpack_from("<I", p)[0]
    g = of(s)
    if g is None or str(cid) not in g["members"] or (cid != s.hero["id"] and manager(s) is None):
        return
    g["members"][str(cid)]["note"] = note = rstr(p, 4)[0][:NOTE_MAX]
    save()
    s.send(0x865, pstr(note))


def on_title(s, p):
    n, g = struct.unpack_from("<I", p)[0], manager(s)
    if g is None or n > NEW:
        return
    g["titles"][n] = rstr(p, 4)[0][:NAME_MAX]
    save()
    s.send(0x86b, struct.pack("<I", 1))


def on_notice(s, p):
    g = manager(s)
    if g is None:
        return
    g["notice"] = rstr(p, 0)[0][:TEXT_MAX]
    save()
    s.send(0x86d, struct.pack("<I", 1))
    tell(g, NOTICE, g["notice"])


def on_broadcast(s, p):
    g = manager(s)
    if g is not None:
        tell(g, BROADCAST, rstr(p, 0)[0][:TEXT_MAX])


# ---------------------------------------------------------------------- level
def on_level(s, p):
    g = of(s)
    if g is None:
        return
    _, vitality, emblems = cost(g)
    result = LEVEL_DONE
    if rank(g, s.hero["id"]) != LEADER:
        result = LEVEL_RIGHTS
    elif g["level"] >= MAX_LEVEL:
        result = LEVEL_MAX
    elif g["vitality"] < vitality:
        result = LEVEL_VITALITY
    elif g["emblems"] < emblems:
        result = LEVEL_EMBLEMS
    else:
        g["vitality"] -= vitality
        g["emblems"] -= emblems
        g["level"] += 1
        save()
        log(f"guild: {g['name']!r} is level {g['level']}")
    s.send(0x8a8, struct.pack("<II", result, g["level"]))
    if result == LEVEL_DONE:
        tell(g, LEVEL_UP, s.hero["name"], str(g["level"] - 1))


def on_donate(s, p):
    n, g = struct.unpack_from("<I", p)[0], of(s)
    if g is None or not n:
        return
    if currency.get(s.hero, currency.EMBLEMS) < n:
        return s.send(0x8aa, struct.pack("<II", LEVEL_EMBLEMS, 0))
    currency.give(s, currency.EMBLEMS, -n, "guild fund")
    g["emblems"] += n
    save()
    s.send(0x8aa, struct.pack("<II", 0, n))
    tell(g, DONATED, s.hero["name"], str(n))


def lively(s, what):
    """Guild Vitality grows with what the members do."""
    g = of(s)
    if g is not None and g["vitality"] < cost(g)[0]:
        g["vitality"] = min(g["vitality"] + VITALITY[what], cost(g)[0])
        save()


def on_view(s, p):
    """C->S 0x8a3 u32 guild: another guild, from the leaderboard -> S->C 0x8a4, as 0x869."""
    g = db()["guilds"].get(str(struct.unpack_from("<I", p)[0]))
    who = prune(g) if g else None
    if who:
        s.send(0x8a4, struct.pack("<I", 1) + info(g) + struct.pack("<I", len(who)) + b"".join(member(g, c) for c in who))


HANDLERS = ((0x8a3, on_view, 4), (0x856, on_create, 10), (0x858, on_quit, 0), (0x85a, on_invite, 6), (0x85c, on_answer, 9),
            (0x860, on_kick, 4), (0x862, on_rank, 8), (0x864, on_note, 6), (0x868, on_ask, 0),
            (0x86a, on_title, 6), (0x86c, on_notice, 2), (0x88c, on_busy, 0), (0x8a5, on_broadcast, 2),
            (0x8a7, on_level, 0), (0x8a9, on_donate, 4))
