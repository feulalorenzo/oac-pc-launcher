"""Groups ("teams") of up to 4 players (client 4.2.5, classes DlgTeam, DlgTeamSetting).

  C->S 0x406 INVITE     u32 1 + u64 player (0x59b928) or u32 2 + str name (0x59bad0)
  S->C 0x413            no data: "Invite was successfully sent."
  S->C 0x407 INVITED    u64 who, str name (0x55cb8c): "%s invites you to join a team."
  C->S 0x408 ANSWER     u8 1 yes / 0 no (0x59bd08; the client says no by itself to an ignored player)
  S->C 0x410 TEAM       (0x2ff48c) u64 leader, u32 loot rule, u32 loot quality, str team name, u32 n,
                        n x member. The hero itself is not in the list: the window has 3 places.
       member (0x30e5a0): u64 guid, str name, u8 race, u8 class, u8 sex, u32, u32, u16 map,
                        u64 (as in the unit data), u8 level, u8 life %, u8 mana %, u8 online, u32,
                        3 float position
  S->C 0x411 UPDATE     (0x2ff704) u32 mask: 1 = u64 leader, 2 = u32 loot rule, 4 = u32 loot quality,
                        8 = u32 n (all the members) + n x (u64 guid, str name, u16 map ... as above)
  S->C 0x40c JOINED     member (0x2ffeac): "%s joined this team."; the count comes with the next 0x411
  S->C 0x40b LEFT       u64 guid, u8 1 kicked / 0 quit (0x2ffcd4)
  S->C 0x412 OVER       u8 1 = kicked, 0 = disbanded (0x55c9a4)
  C->S 0x40a QUIT       no data;  0x40d KICK u64;  0x40e NEW LEADER u64
  C->S 0x404 / 0x405    u32 loot rule (0 free, 1 team allotment, 2 leader allotment) /
                        u32 lowest quality it is for (3 excellent, 4 rare, 5 epic, 6 artifact)
  S->C 0x91 ERROR       u32 code (0x6cf2ec turns it into one of the client's texts)

Life and position of the members travel every UPDATE_S: the client uses them when the player is not in
sight, and on the maps. Our guesses: the starting loot rule, how far a kill is shared, how the experience
is divided. Groups live in memory: a member who disconnects finds it again, a server restart ends them.
"""
import asyncio
import struct
import time

import chat
from chat import pstr, rstr
from common import log

SIZE = 4
SHARE_RANGE = 60.0        # metres from the dead monster
UPDATE_S = 2.0
INVITE_S = 60.0
FREE, TEAM, LEADER = 0, 1, 2
# experience of a kill for each member, by how many share it (as in most games of the kind)
XP_PART = {1: 1.0, 2: 0.6, 3: 0.45, 4: 0.375}
CANNOT_INVITE, REFUSED, NOT_IN_TEAM, NOT_LEADER, NOBODY = 0xa002, 0xa003, 0xa004, 0xa005, 0xa006
HAS_TEAM, FULL, OFFLINE = 0xa008, 0xa009, 0xa01a

GROUPS = {}               # character id -> Group
INVITES = {}              # invited character id -> (inviter id, when)


def error(s, code):
    s.send(0x91, struct.pack("<I", code))


def guid_of(cid):
    return 0x20a << 32 | cid


def online(cid):
    s = chat.ONLINE.get(cid)
    return s if s is not None and getattr(s, "hero", None) is not None else None


class Group:
    def __init__(self, leader):
        self.ids = []
        self.heroes = {}          # id -> hero as last seen
        self.leader = leader.hero["id"]
        self.rule, self.quality = TEAM, 3
        self.sent, self.run = None, 0         # run: its dungeons (instances.py)
        self.add(leader)
        self.task = asyncio.ensure_future(self.loop())

    def add(self, s):
        cid = s.hero["id"]
        self.ids.append(cid)
        self.heroes[cid] = s.hero
        GROUPS[cid] = self
        import instances
        instances.joined(self, s)

    def sessions(self):
        return [s for s in map(online, self.ids) if s is not None]

    # ------------------------------------------------------------------ packets
    def state(self, cid):
        s, c = online(cid), self.heroes[cid]
        hp = mp = 0
        if s is not None:
            import gs
            c = s.hero
            fight = gs.fight(s)
            hp = min(100, 100 * max(fight.hp, 0) // max(fight.max_hp, 1))
            if fight.hp > 0:
                hp = max(hp, 1)
            mp = max(0, min(100, 100 * int(fight.power.cur) // max(int(fight.power.max), 1)))
        x, y, z = c.get("pos", (0.0, 0.0, 0.0))
        return struct.pack("<HQ4BI3f", c.get("map", 1), 0, min(c.get("level", 1), 255), hp, mp,
                           s is not None, 0, x, y, z)

    def member(self, cid):
        c = self.heroes[cid]
        return (struct.pack("<Q", guid_of(cid)) + pstr(c["name"])
                + struct.pack("<BBBII", c.get("race", 0) & 0xff, c.get("kind", 1), c.get("sex", 0), 0, 0)
                + self.state(cid))

    def send_all(self, s):
        """The whole team, to one of its members."""
        rest = [i for i in self.ids if i != s.hero["id"]]
        s.send(0x410, struct.pack("<QII", guid_of(self.leader), self.rule, self.quality) + pstr("")
               + struct.pack("<I", len(rest)) + b"".join(self.member(i) for i in rest))

    def update(self, force=False):
        states = {i: struct.pack("<Q", guid_of(i)) + pstr(self.heroes[i]["name"]) + self.state(i)
                  for i in self.ids}
        if states == self.sent and not force:
            return
        self.sent = states
        for s in self.sessions():
            rest = [v for i, v in states.items() if i != s.hero["id"]]
            s.send(0x411, struct.pack("<II", 8, len(rest)) + b"".join(rest), quiet=True)

    def tell(self, op, payload, but=None):
        for s in self.sessions():
            if s is not but:
                s.send(op, payload)

    async def loop(self):
        while True:
            await asyncio.sleep(UPDATE_S)
            try:
                self.update()
            except Exception as e:  # noqa: BLE001
                log(f"group: update failed: {e!r}")

    # ------------------------------------------------------------------ who is in it
    def join(self, s):
        cid = s.hero["id"]
        self.add(s)
        self.tell(0x40c, self.member(cid), but=s)
        self.send_all(s)
        self.update(force=True)
        log(f"group: {s.hero['name']} joins, now {[c['name'] for c in self.heroes.values()]}")

    def remove(self, cid, kicked=False):
        s = online(cid)
        self.ids.remove(cid)
        name = self.heroes.pop(cid)["name"]
        GROUPS.pop(cid, None)
        log(f"group: {name} {'kicked' if kicked else 'quits'}")
        if s is not None:
            import loot
            loot.left(s)
            s.send(0x412, struct.pack("<B", kicked))
        self.tell(0x40b, struct.pack("<QB", guid_of(cid), kicked))
        import instances
        instances.left(self, cid, s)
        if len(self.ids) < 2:
            self.disband()
            return
        if self.leader == cid:
            self.pass_lead()
        self.update(force=True)

    def disband(self):
        log("group: disbanded")
        self.task.cancel()
        self.tell(0x412, struct.pack("<B", 0))
        for i in self.ids:
            GROUPS.pop(i, None)
        self.ids = []

    def set_leader(self, cid):
        self.leader = cid
        self.tell(0x411, struct.pack("<IQ", 1, guid_of(cid)))
        log(f"group: {self.heroes[cid]['name']} is the leader")

    def pass_lead(self):
        self.set_leader(next((i for i in self.ids if online(i)), self.ids[0]))


def of(s):
    c = getattr(s, "hero", None)
    return GROUPS.get(c["id"]) if c else None


def mates(s):
    """The session itself and those of its group."""
    g = of(s)
    return g.sessions() if g else [s]


def sharing(s, cr):
    """Who gets something from a monster killed by `s`: s first, then the group members near it."""
    out = [s]
    for x in mates(s):
        p = x.hero.get("pos", (0, 0, 0))
        if x is not s and getattr(x, "visible", False) and x.hero.get("map", 1) == cr.map \
                and (p[0] - cr.pos[0]) ** 2 + (p[2] - cr.pos[2]) ** 2 <= SHARE_RANGE ** 2:
            out.append(x)
    return out


def same_group(a, b):
    g = of(a)
    return g is not None and g is of(b)


# ---------------------------------------------------------------------- the player's requests
def on_invite(s, p):
    kind = struct.unpack_from("<I", p)[0]
    if kind == 1:
        other = online(struct.unpack_from("<Q", p, 4)[0] & 0xffffffff)
    else:
        other = chat.by_name(rstr(p, 4)[0])
    if other is None:
        return error(s, OFFLINE)
    if other is s:
        return error(s, CANNOT_INVITE)
    g, cid = of(s), other.hero["id"]
    if g is not None and g.leader != s.hero["id"]:
        return error(s, NOT_LEADER)
    if of(other) is not None:
        return error(s, HAS_TEAM)
    if g is not None and len(g.ids) >= SIZE:
        return error(s, FULL)
    if s.hero["id"] in other.hero.get("ignored", []):
        return error(s, REFUSED)
    old = INVITES.get(cid)
    if old is not None and time.monotonic() - old[1] < INVITE_S and online(old[0]):
        return error(s, CANNOT_INVITE)          # already looking at an invitation
    INVITES[cid] = (s.hero["id"], time.monotonic())
    other.send(0x407, struct.pack("<Q", s.hero_guid) + pstr(s.hero["name"]))
    s.send(0x413)
    log(f"group: {s.hero['name']} invites {other.hero['name']}")


def on_answer(s, p):
    import achievements
    inv = INVITES.pop(s.hero["id"], None)
    if inv is None or time.monotonic() - inv[1] > INVITE_S:
        return
    host = online(inv[0])
    if not p or not p[0]:
        if host is not None:
            error(host, REFUSED)
        return
    if host is None:
        return error(s, OFFLINE)
    if of(s) is not None:
        return error(s, HAS_TEAM)
    g = of(host)
    if g is not None and len(g.ids) >= SIZE:
        return error(s, FULL)
    if g is None:
        g = Group(host)
        g.add(s)
        for x in (host, s):
            g.send_all(x)
        host.send(0x40c, g.member(s.hero["id"]))      # "%s joined this team."
        g.update(force=True)
        log(f"group: {host.hero['name']} and {s.hero['name']}")
        achievements.on_team(host, s, True)
    else:
        g.join(s)
        achievements.on_team(host, s, False)


def on_quit(s, p):
    g = of(s)
    if g is None:
        return error(s, NOT_IN_TEAM)
    g.remove(s.hero["id"])


def _as_leader(s, cid=None):
    """The group if `s` leads it (and cid is another member), else None after telling why."""
    g = of(s)
    if g is None:
        error(s, NOT_IN_TEAM)
    elif g.leader != s.hero["id"]:
        error(s, NOT_LEADER)
    elif cid is not None and (cid not in g.ids or cid == s.hero["id"]):
        error(s, NOT_IN_TEAM)
    else:
        return g
    return None


def on_kick(s, p):
    cid = struct.unpack_from("<Q", p)[0] & 0xffffffff
    g = _as_leader(s, cid)
    if g:
        g.remove(cid, kicked=True)


def on_leader(s, p):
    cid = struct.unpack_from("<Q", p)[0] & 0xffffffff
    g = _as_leader(s, cid)
    if g:
        g.set_leader(cid)


def on_rule(s, p):
    v = struct.unpack_from("<I", p)[0]
    g = _as_leader(s)
    if g and v in (FREE, TEAM, LEADER):
        g.rule = v
        g.tell(0x411, struct.pack("<II", 2, v))
        log(f"group: loot rule {v}")


def on_quality(s, p):
    v = struct.unpack_from("<I", p)[0]
    g = _as_leader(s)
    if g and 3 <= v <= 6:
        g.quality = v
        g.tell(0x411, struct.pack("<II", 4, v))
        log(f"group: loot quality {v}")


# ---------------------------------------------------------------------- coming and going
def on_enter(s):
    """The hero is in the world (login or another map): its client gets the team (again)."""
    g = of(s)
    if g is not None:
        g.heroes[s.hero["id"]] = s.hero
        g.send_all(s)
        g.update(force=True)


def on_leave(s):
    """Disconnection, Main Menu: still a member, offline. Called when it is no longer in ONLINE."""
    INVITES.pop(s.hero["id"], None)
    g = of(s)
    if g is None:
        return
    g.heroes[s.hero["id"]] = s.hero
    if not g.sessions():
        import instances
        instances.asleep(g)
        g.disband()
        return
    if g.leader == s.hero["id"]:
        g.pass_lead()
    g.update(force=True)
