"""Friends and ignored players (client 4.2.5, DlgFriendList); kept in the character ("friends", "ignored").

  S->C 0x522 LISTS    u32 server, str server name, u32 n, n x friend, u32 m, m x (u64 guid, str name)
                      (0x55ee38); friend: u64 guid, str name, u8 online, [u32 server, str server name,
                      details when the server is one's own]
       details (0x3d73bc): u8 level, u8 race, u8 class, u16 map, float x, float z (the zone name
                      comes from these), u8 sex; read at 0x3d67d8: "%s (Lv %d) - %s %s"
  C->S 0x51b          no data (0x597938): the friends window opened -> S->C 0x51c u32 n, n x (u64 guid,
                      details) of those online (0x55fca0)
  C->S 0x51f ADD      u32 1 + u64 guid (0x597238) or u32 2 + str name (0x59749c), then u8 1 friend / 0 ignore
  C->S 0x520 REMOVE   u64 guid, u8 1 friend / 0 ignore (0x597788)
  S->C 0x523 ADDED    u8 1: u32 server, str server name, u64 guid, str name, u8 online, [...];
                      u8 0: u64 guid, str name (0x55f378)
  S->C 0x524 REMOVED  u8 1 friend / 0 ignore, u64 guid (0x55f844)
  S->C 0xa77 ASKED    u32, str name, u32 (0x568028): "%s has added you as a friend. Do you want to add %s as
                      your friend?"; yes = 0x51f ADD with the name, no = nothing (0x3d78e0)

A friendship needs a yes: ADD is a request, the other player gets ASKED (at the next entrance when not in the
game) and only its own ADD puts each one in the list of the other. The requests received wait in the character
("friend_asks": id of who asks -> has the question been shown). Taking a friend off the list takes one off the
other's list too.
"""
import struct
import time

import characters
import chat
import group
from chat import pstr, rstr
from common import log

SERVER, SERVER_NAME = 1, "Tunnel 1"
LIMIT = 100
MYSELF, ALREADY, LIST_FULL = 0xa00a, 0xa00b, 0xa00c
KEYS = ("ignored", "friends")
ASKED = 0xa77
ASK_AGAIN_S = 20
ASKS = 50                       # requests waiting for an answer, at most


def details(c):
    x, _, z = c.get("pos", (0.0, 0.0, 0.0))
    return struct.pack("<BBBHffB", min(c.get("level", 1), 255), c.get("race", 0) & 0xff, c.get("kind", 1),
                       c.get("map", 1), x, z, c.get("sex", 0))


def friend(c):
    x = group.online(c["id"])
    d = struct.pack("<Q", group.guid_of(c["id"])) + pstr(c["name"]) + struct.pack("<B", x is not None)
    if x is not None:
        d += struct.pack("<I", SERVER) + pstr(SERVER_NAME) + details(x.hero)
    return d


def known(c, key):
    ids = c.get(key) or []
    return [x for x in characters.by_ids(ids)] if ids else []


def send_lists(s):
    fr, ig = known(s.hero, "friends"), known(s.hero, "ignored")
    s.send(0x522, struct.pack("<I", SERVER) + pstr(SERVER_NAME)
           + struct.pack("<I", len(fr)) + b"".join(friend(c) for c in fr)
           + struct.pack("<I", len(ig))
           + b"".join(struct.pack("<Q", group.guid_of(c["id"])) + pstr(c["name"]) for c in ig))


def on_open(s, p):
    on = [x for x in map(group.online, s.hero.get("friends") or []) if x is not None]
    s.send(0x51c, struct.pack("<I", len(on)) + b"".join(struct.pack("<Q", x.hero_guid) + details(x.hero)
                                                        for x in on))


def save(c):
    characters.update(c["id"], friends=c.get("friends") or [], ignored=c.get("ignored") or [])


def drop(s, cid, as_friend):
    ids = s.hero.get(KEYS[as_friend]) or []
    if cid in ids:
        ids.remove(cid)
        s.send(0x524, struct.pack("<BQ", as_friend, group.guid_of(cid)))


def on_add(s, p):
    if struct.unpack_from("<I", p)[0] == 1:
        cid, o = struct.unpack_from("<Q", p, 4)[0] & 0xffffffff, 12
        c = next(iter(characters.by_ids([cid])), None)
    else:
        name, o = rstr(p, 4)
        c = characters.by_name(name)
    as_friend = 1 if o >= len(p) or p[o] else 0
    if c is None:
        return group.error(s, group.NOBODY)
    if c["id"] == s.hero["id"]:
        return group.error(s, MYSELF)
    ids = s.hero.get(KEYS[as_friend]) or []
    if c["id"] in ids:
        return group.error(s, ALREADY)
    if len(ids) >= LIMIT:
        return group.error(s, LIST_FULL)
    was_friend = not as_friend and c["id"] in (s.hero.get("friends") or [])
    drop(s, c["id"], 1 - as_friend)            # friend or ignored, not both
    if was_friend:
        part(s, c["id"])
    if as_friend:
        x = group.online(c["id"])
        other = x.hero if x is not None else c
        if str(c["id"]) in asks(s.hero) or s.hero["id"] in (other.get("friends") or []):
            befriend(s, x, other)
        else:
            ask(s, x, other)
        return
    if asks(s.hero).pop(str(c["id"]), None) is not None:
        characters.update(s.hero["id"], friend_asks=asks(s.hero))
    s.hero["ignored"] = ids + [c["id"]]
    save(s.hero)
    s.send(0x523, struct.pack("<BQ", 0, group.guid_of(c["id"])) + pstr(c["name"]))
    log(f"ignored: {s.hero['name']} adds {c['name']}")


def asks(c):
    return c.setdefault("friend_asks", {})


def ask(s, x, c):
    """`s` would like to be a friend of the character `c` (x: its session, None when it is not in the game)."""
    me, now = str(s.hero["id"]), time.monotonic()
    told = s.__dict__.setdefault("friend_asked", {})
    chat.system(s, f"Friend request sent to {c['name']}.")
    if s.hero["id"] in (c.get("ignored") or []) or now - told.get(c["id"], -ASK_AGAIN_S) < ASK_AGAIN_S \
            or (me not in asks(c) and len(asks(c)) >= ASKS):
        return
    told[c["id"]] = now
    asks(c)[me] = x is not None
    characters.update(c["id"], friend_asks=asks(c))
    if x is not None:
        question(x, s.hero["name"])
    log(f"friends: {s.hero['name']} asks {c['name']}")


def question(s, name):
    s.send(ASKED, struct.pack("<I", 0) + pstr(name) + struct.pack("<I", 0), relay=False)


def on_enter(s):
    """The requests that came while the player was away."""
    new = [int(i) for i, shown in asks(s.hero).items() if not shown]
    for c in characters.by_ids(new):
        question(s, c["name"])
    if new:
        s.hero["friend_asks"] = {i: True for i in asks(s.hero)}
        characters.update(s.hero["id"], friend_asks=s.hero["friend_asks"])


def befriend(s, x, c):
    """Both said yes: each one in the list of the other."""
    for one, me, you in ((s, s.hero, c), (x, c, s.hero)):
        asks(me).pop(str(you["id"]), None)
        if you["id"] not in (me.get("friends") or []):
            me["friends"] = (me.get("friends") or []) + [you["id"]]
            if one is not None:
                one.send(0x523, struct.pack("<BI", 1, SERVER) + pstr(SERVER_NAME) + friend(you))
        characters.update(me["id"], friend_asks=me["friend_asks"])
        save(me)
    log(f"friends: {s.hero['name']} and {c['name']}")


def part(s, cid):
    """`s` no longer has the character `cid` as a friend: nor the other way round."""
    x, me = group.online(cid), s.hero["id"]
    if x is not None:
        drop(x, me, 1)
        save(x.hero)
        return
    for c in characters.by_ids([cid]):
        if me in (c.get("friends") or []):
            c["friends"].remove(me)
            save(c)


def on_remove(s, p):
    g, as_friend = struct.unpack_from("<QB", p)
    cid = g & 0xffffffff
    drop(s, cid, 1 if as_friend else 0)
    save(s.hero)
    if as_friend:
        part(s, cid)


def ignores(s, other):
    return other.hero["id"] in (s.hero.get("ignored") or [])


def tell_friends(s):
    """`s` came online or went away: fresh lists to those who have it as a friend."""
    cid = s.hero["id"]
    for x in list(chat.ONLINE.values()):
        if x is not s and cid in (x.hero.get("friends") or []):
            send_lists(x)
