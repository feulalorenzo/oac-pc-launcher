"""Arena 2v2 and 4v4 (Team > Arena): queue, invitation, match, result, rating, Honor Points, leaderboards.
The fight itself is in pvp.py; the League window in league.py, the weekly tournament in tournament.py.

Packets (libGame 4.2.5; str = u16 length + UTF-8, queue / mode: 0 = 2v2, 2 = 4v4):
  C->S 0x81c  u32 queue: join                      -> 0x81d u32 queue, u32 result (texts of 0x565974)
  C->S 0x81e  u32 queue: leave                     -> 0x81f u32 queue, u32 result
  S->C 0x824  u32 battle: "Your team can now enter the PvP arena!" for 30 s
  C->S 0x812  u32 battle, u8 1 enter / 0 refuse (0 also when the 30 s are over)
  S->C 0x821  u32 battle, then for each side u32 n (at most 4), n x (u64 guid, str name, u8 class, u32 level)
  S->C 0x823  u8 kind, u32 seconds: 1 = "Battle will start in" (big digits from 5 on), 0 = "Battle time
              remaining": a line each time it is sent (CLOCK)
  S->C 0x305  u64 object, u8 1: the gates of the bases open (objects.py)
  S->C 0x820  u32 winner side, u32 other side (the same = draw), u8 n (4 or 8), n x (0x360500): u64 guid,
              u8, u8, u32 damage, u32 healing, u16 kills, i16 rating change, u16 Honor Points, u32 survival
              time in s (0 = alive at the end), u32 rating. By position: the names come from 0x821
  C->S 0x814  leave the arena (the client sends it alone 30 s after the result)
  S->C 0x815  no longer in an arena
  C->S 0x816  u64 player                           -> 0x817 u64 player, u32 status (0 none, 1 queued,
              2 invited, 3 accepted, 4 fighting), u32 battle, u32 seconds queued, u16 Honor Points of
              today, u8 n, n x record
  C->S 0x818  u32 mode, u32 first, u32 count       -> 0x819 u32 mode, u32 total, u32 first, u32 n, n x record
  C->S 0x81a  str name, u8 mode                    -> 0x81b u8 found, u8 n, n x record
  record (0x35ffdc): u64 guid, str name, u8 class, u8 mode, u32 position, u16, u32 rating, u16 wins,
              u16 losses, u16 draws, u16

Rules from the game's own texts (String_Menu 8310..8331, 8663..8667; client texts 0x7d2, 0x88a, 0x20ae):
level 75; 5 minutes; the side that defeats all the rivals wins, or the one with more survivors, else a draw;
going in, buffs shorter than 1 hour end and the cooldowns start again; rating from 1500; no more than 1500
Honor Points a day; seasons of 21 days (league.py); the points of a victory and of a defeat (HONOR: the wiki's
PvP page). Our guesses (no source gives them): the points of a draw, the rating formula (Elo with K = 32 between
the averages of the sides, nothing for beating a side RATING_GAP below), the countdown before the fight.
A match uses a whole arena map: with every map busy the next match waits.
OAC_ARENA_SIDE=n starts matches with n players a side (e.g. 1 for two friends), OAC_ARENA_LEVEL=n changes
the level needed.
"""
import asyncio
import math
import os
import random
import struct
import time

import characters
import chat
import currency
import objects
from common import game_day, log
from savefile import SaveFile

SIZE = {0: 2, 2: 4}                     # queue -> players a side
SIDE = int(os.environ.get("OAC_ARENA_SIDE", "0"))
MIN_LEVEL = int(os.environ.get("OAC_ARENA_LEVEL", "75"))
INVITE_S, LOAD_S, COUNTDOWN_S, FIGHT_S, LEAVE_S = 30, 45, 15, 300, 30
LONG_BUFF_S = 3600
START_RATING, K, RATING_GAP = 1500, 32, 400
HONOR = {0: {"win": 100, "draw": 55, "loss": 10}, 2: {"win": 200, "draw": 110, "loss": 20}}
HONOR_DAY = 1500
HONOR_TABLETS, VALOR_TABLETS = 13222, 13223            # spells
HONOR_BUFFS = {HONOR_TABLETS: 100, VALOR_TABLETS: 10}     # +%
# map_info col 2 = 3: where the two bases (staticobject_spawns, objects 141 and 142) are
MAPS = {10: ((-24.1, -17.3, 127.8), (-23.5, -17.3, 202.7)), 11: ((159.9, 0.0, 120.0), (159.5, 0.0, 208.7)),
        12: ((67.9, -38.0, 5.9), (4.6, -38.0, 56.9)), 27: ((87.3, -6.2, 352.0), (-21.6, -6.1, 353.1)),
        28: ((223.8, 24.3, 120.5), (223.8, 24.3, 201.8))}
CLOCK = {"countdown": (10, 5, 4, 3, 2, 1), "fighting": (240, 180, 120, 60, 30, 10, 5, 4, 3, 2, 1)}
GATES = {176, 177, 178, 457, 458}        # static objects: the gates of the two bases, shut until the fight
OK, INVALID, TOO_MANY, QUEUED, FIGHTING, MATE_OFFLINE, LOW_LEVEL, NOT_LEADER, IN_DUNGEON, NOT_QUEUED = \
    0, 0xa014, 0xa015, 0xa016, 0xa018, 0x1001, 0x9001, 0xa005, 0xe005, 0xa007

QUEUES = {0: [], 2: []}                 # queue -> [Party]
MATCHES = {}                            # character id -> Match: from the invitation to the way back
_last_id = 0


def pstr(t):
    b = t.encode("utf-8")
    return struct.pack("<H", len(b)) + b


def guid_of(cid):
    return 0x20a << 32 | cid


def online(cid):
    s = chat.ONLINE.get(cid)
    return s if s is not None and getattr(s, "hero", None) is not None else None


# ---------------------------------------------------------------------- ratings, kept in data/arena.json
DB = SaveFile("arena.json", dict)


def db():
    DB.data.setdefault("players", {})
    return DB.data


def save():
    DB.save()


def record(cid, mode):
    """The rating of a character in a mode this season (the default one before its first match)."""
    p = db()["players"].get(str(cid), {})
    return p.get(str(mode)) or {"rating": START_RATING, "win": 0, "loss": 0, "draw": 0}


def board(mode):
    """Character ids by rating, best first."""
    have = [(int(i), p[str(mode)]) for i, p in db()["players"].items() if str(mode) in p]
    return [i for i, r in sorted(have, key=lambda x: (-x[1]["rating"], -x[1]["win"], x[0]))]


def record_data(cid, mode, pos, c):
    r = record(cid, mode)
    return struct.pack("<Q", guid_of(cid)) + pstr(c["name"]) + struct.pack(
        "<BBIHIHHHH", c.get("kind", 1), mode, pos & 0xffffffff, 0, r["rating"], r["win"], r["loss"], r["draw"], 0)


def info_block(c):
    d = b""
    for mode in SIZE:
        ids = board(mode)
        d += record_data(c["id"], mode, ids.index(c["id"]) + 1 if c["id"] in ids else -1, c)
    return struct.pack("<HB", honor_today(c), len(SIZE)) + d


# ---------------------------------------------------------------------- Honor Points
def honor_today(c):
    day, n = c.get("honor_day", ("", 0))
    return n if day == str(game_day()) else 0


def honor_fields(c):
    """Fields of the hero: Honor Points of the season and of today (League window)."""
    import league
    return {81: league.honor(c), 82: honor_today(c)}


def honor_bonus(c):
    """% more Honor Points: Honor Tablets (double) or Valor Tablets, for 2 hours."""
    now = time.time()
    return max([HONOR_BUFFS.get(b["spell"], 0) for b in c.get("buffs", []) if b["until"] > now] or [0])


def ease_honor(s, n):
    """Living and Vita Tablets: n of the Honor Points of today do not count any more. False with none to take away."""
    import combat
    c = s.hero
    today = honor_today(c)
    if not today:
        return False
    c["honor_day"] = [str(game_day()), max(0, today - n)]
    characters.update(c["id"], honor_day=c["honor_day"])
    s.send(0x9e, combat.value_update(s.hero_guid, honor_fields(c)))
    return True


def give_honor(s, n):
    """Honor Points up to the daily limit; returns how many."""
    import combat
    import league
    import guild
    import tournament
    import events
    c = s.hero
    today, before = honor_today(c), league.honor(c)
    n += n * honor_bonus(c) // 100
    n = max(0, min(n, HONOR_DAY - today))
    c["honor_day"] = [str(game_day()), today + n]
    c["honor_season"] = [league.season()["n"], league.honor(c) + n]
    characters.update(c["id"], honor_day=c["honor_day"], honor_season=c["honor_season"])
    s.send(0x9e, combat.value_update(s.hero_guid, honor_fields(c)))
    if n:
        currency.give(s, currency.HONOR, n, "arena")
        tournament.on_honor(s, n)
        events.add(s, events.HONOR, n)
        if (before + n) // 500 > before // 500:     # every 500 points (the text of the guild window, 0x973)
            guild.lively(s, "honor")
    return n


def close_death(s):
    """After a revival that the player did not ask for: 0x502 (0x54e46c) closes the "You are dead!" window."""
    fight = _fight(s)
    s.send(0x502, struct.pack("<Q3f4I", s.hero_guid, *s.hero["pos"], fight.hp, fight.max_hp,
                              *(gs_fields(s.hero)[i] for i in (10, 11))))


# ---------------------------------------------------------------------- the queue
class Party:
    def __init__(self, ids, since=None):
        self.ids, self.since = ids, time.monotonic() if since is None else since


def party_of(cid):
    return next(((q, p) for q, ps in QUEUES.items() for p in ps if cid in p.ids), (None, None))


def send_status(s):
    """Where the hero stands (0x817): also puts the client's arena button right again."""
    cid = s.hero["id"]
    q, p = party_of(cid)
    m = MATCHES.get(cid)
    st, battle, secs = 0, 0, 0
    if m is not None and m.queue in SIZE:       # not a battle of battlefield.py
        st, battle = {"invited": 3 if cid in m.accepted else 2}.get(m.state, 4), m.id
    elif p is not None:
        st, secs = 1, int(time.monotonic() - p.since)
    s.send(0x817, struct.pack("<QIII", s.hero_guid, st, battle, secs) + info_block(s.hero))


def on_join(s, p):
    import battlefield
    import dungeon
    import group
    q = struct.unpack_from("<I", p)[0]
    g = group.of(s)
    ids = list(g.ids) if g else [s.hero["id"]]
    team = [online(i) for i in ids]
    if q not in SIZE:
        err = INVALID
    elif g and g.leader != s.hero["id"]:
        err = NOT_LEADER
    elif len(ids) > (SIDE or SIZE[q]):
        err = TOO_MANY
    elif not all(team):
        err = MATE_OFFLINE
    elif any(i in MATCHES or party_of(i)[1] or battlefield.party_of(i) for i in ids):
        err = QUEUED
    elif any(x.hero.get("level", 1) < MIN_LEVEL for x in team):
        err = LOW_LEVEL
    elif any(x.hero.get("map", 1) in dungeon.DUNGEON_MAPS for x in team):
        err = IN_DUNGEON
    elif any(busy(x) for x in team):
        err = FIGHTING
    else:
        err = OK
    if err:
        log(f"arena: {s.hero['name']} cannot join queue {q}: {err:#x}")
        s.send(0x81d, struct.pack("<II", q, err))
        return
    QUEUES[q].append(Party(ids))
    for x in team:
        x.send(0x81d, struct.pack("<II", q, OK))
        send_status(x)
    log(f"arena: {[x.hero['name'] for x in team]} in queue {q}")
    make_matches()


def busy(s):
    import gs
    f = gs.fight(s)
    return f.dead or bool(f.aggro) or getattr(s, "teleport_then", None) is not None


def on_quit(s, p):
    q, party = party_of(s.hero["id"])
    if party is None:
        s.send(0x81f, struct.pack("<II", struct.unpack_from("<I", p)[0], NOT_QUEUED))
        return
    drop(q, party)


def drop(q, party):
    """A party leaves the queue (one who quits takes the others along)."""
    QUEUES[q].remove(party)
    for i in party.ids:
        x = online(i)
        if x is not None:
            x.send(0x81f, struct.pack("<II", q, OK))
            send_status(x)
    log(f"arena: {party.ids} out of queue {q}")


def fill(parties, size):
    """Parties (oldest first) that make exactly `size` players, or None."""
    if size == 0:
        return []
    for i, p in enumerate(parties):
        if len(p.ids) <= size:
            rest = fill(parties[i + 1:], size - len(p.ids))
            if rest is not None:
                return [p] + rest
    return None


def make_matches():
    for q, parties in QUEUES.items():
        size = SIDE or SIZE[q]
        while True:
            free = [m for m in MAPS if all(x.map != m for x in MATCHES.values())]
            a = fill(parties, size) if free else None
            b = fill([p for p in parties if p not in a], size) if a else None
            if not b:
                break
            for p in a + b:
                parties.remove(p)
            Match(q, random.choice(free), a, b)


# ---------------------------------------------------------------------- a match
class Match:
    def __init__(self, queue, map_id, a, b):
        global _last_id
        _last_id += 1
        self.id, self.queue, self.map, self.parties = _last_id, queue, map_id, a + b
        self.teams = [[i for p in side for i in p.ids] for side in (a, b)]
        self.ids = self.teams[0] + self.teams[1]
        self.state = "invited"                      # loading, countdown, fighting, over
        self.accepted, self.ready, self.gone = set(), set(), set()
        self.out = {}                               # character id -> seconds it survived
        self.score = {i: {"damage": 0, "healing": 0, "kills": 0} for i in self.ids}
        self.people = {i: dict(online(i).hero) for i in self.ids}
        for i in self.ids:
            MATCHES[i] = self
            online(i).send(0x824, struct.pack("<I", self.id))
        log(f"arena: battle {self.id} on map {map_id}: {self.names(0)} against {self.names(1)}")
        self.task = None
        self.later(INVITE_S + 3, self.expired)

    def names(self, side):
        return [self.people[i]["name"] for i in self.teams[side]]

    def later(self, secs, fn):
        """The one timer of the match."""
        if self.task is not None:
            self.task.cancel()
        self.task = asyncio.get_running_loop().call_later(secs, fn)

    @property
    def fighting(self):
        return self.state == "fighting"

    def team(self, s):
        return int(s.hero["id"] in self.teams[1])

    def sessions(self, side=None):
        ids = self.ids if side is None else self.teams[side]
        return [s for s in (online(i) for i in ids if i not in self.gone) if s is not None]

    def playing(self, s):
        """In the arena now, on its feet or not."""
        return s.hero["id"] in self.ready and s.hero["id"] not in self.gone and s.hero.get("map") == self.map

    # ---- the invitation
    def answer(self, s, yes):
        cid = s.hero["id"]
        if self.state != "invited" or cid in self.accepted:
            return
        if not yes:
            self.cancel({cid})
            return
        self.accepted.add(cid)
        if len(self.accepted) == len(self.ids):
            self.start()

    def expired(self):
        self.cancel(set(self.ids) - self.accepted)

    def cancel(self, refused):
        """Somebody refused: its party is out, the others go back to the head of the queue."""
        self.task.cancel()
        log(f"arena: battle {self.id} cancelled, refused by {refused}")
        for i in self.ids:
            MATCHES.pop(i, None)
        back = [p for p in self.parties if not refused & set(p.ids) and all(online(i) for i in p.ids)]
        QUEUES[self.queue][:0] = back
        for s in self.sessions():
            s.send(0x815)
            if party_of(s.hero["id"])[1] is not None:
                s.send(0x81d, struct.pack("<II", self.queue, OK))
            send_status(s)
        make_matches()

    # ---- going in
    def start(self):
        import teleport
        self.state = "loading"
        self.gates(False)
        self.later(LOAD_S, self.countdown)
        for s in self.sessions():
            c = s.hero
            fight = _fight(s)
            fight.fall()
            if getattr(s, "mounts", None):
                s.mounts.dismount("arena")
            c["arena_back"] = [c.get("map", 1), list(c.get("pos", (0, 0, 0)))]
            characters.update(c["id"], arena_back=c["arena_back"])
            side = self.team(s)
            x, y, z = MAPS[self.map][side]
            gate = min((o.pos for o in objects.all_of(self.map, GATES)), key=lambda g: math.dist(g, (x, y, z)))
            c["facing"] = math.atan2(gate[0] - x, z - gate[2])
            i = self.teams[side].index(c["id"])
            n = len(self.teams[side])
            teleport.go(s, self.map, (x + 1.5 * (i - (n - 1) / 2), y, z), lambda s=s: self.loaded(s), arena=True)

    def loaded(self, s):
        """The client is on the arena map (the hero has just been created again)."""
        import players
        fight = _fight(s)
        fight.auras.clear(LONG_BUFF_S)
        fight.cooldowns.clear()
        fight.controls = (0.0, 0)
        if fight.dead:
            fight.revive(1.0)
        fight.set_hp(fight.max_hp)
        fight.power.reset()
        self.ready.add(s.hero["id"])
        players.update(s)
        d = struct.pack("<I", self.id)
        for t in self.teams:
            d += struct.pack("<I", len(t))
            for i in t:
                c = self.people[i]
                d += struct.pack("<Q", guid_of(i)) + pstr(c["name"]) + struct.pack("<BI", c.get("kind", 1),
                                                                                    c.get("level", 1))
        s.send(0x821, d)
        send_status(s)
        if self.state == "loading" and all(i in self.ready or i in self.gone for i in self.ids):
            self.countdown()
        elif self.state != "loading":
            self.send_clock(s)

    def countdown(self):
        if self.state != "loading":
            return
        self.state, self.since = "countdown", time.monotonic()
        for i in set(self.ids) - self.ready:        # still loading after LOAD_S: they missed it
            self.gone.add(i)
            self.out[i] = 0
        for s in self.sessions():
            self.send_clock(s)
        self.later(COUNTDOWN_S, self.fight)
        self.tick(self.state, COUNTDOWN_S)

    def tick(self, state, left):
        """0x823 is only a line on the screen, not a running clock: said again at the moments in CLOCK."""
        if self.state != state:
            return
        if left in CLOCK[state]:
            for s in self.sessions():
                s.send(0x823, struct.pack("<BI", int(state == "countdown"), left))
        if left > 1:
            whole = COUNTDOWN_S if state == "countdown" else FIGHT_S
            wait = self.since + whole - left + 1 - time.monotonic()
            asyncio.get_running_loop().call_later(max(0, wait), self.tick, state, left - 1)

    def send_clock(self, s):
        whole, kind = (COUNTDOWN_S, 1) if self.state == "countdown" else (FIGHT_S, 0)
        s.send(0x823, struct.pack("<BI", kind, max(0, int(whole - (time.monotonic() - self.since)))))

    def gates(self, opened):
        for o in objects.all_of(self.map, GATES):
            o.state = int(opened)
            if opened:
                for s in self.sessions():
                    s.send(0x305, struct.pack("<QB", o.guid, 1))

    def fight(self):
        self.state, self.since = "fighting", time.monotonic()
        for s in self.sessions():
            s.send(0x823, struct.pack("<BI", 1, 0))         # "Battle start!"
            self.send_clock(s)
        self.gates(True)
        log(f"arena: battle {self.id} starts")
        self.later(FIGHT_S, self.finish)
        self.tick(self.state, FIGHT_S)
        self.check()

    # ---- during the fight
    def immune(self, attacker, victim):
        """Can the victim not be hurt now? (battlefield.py)"""
        return False

    def count(self, s, damage=0, healing=0, healed=None):
        if self.fighting:
            sc = self.score[s.hero["id"]]
            sc["damage"] += damage
            sc["healing"] += healing

    def on_death(self, s, killer):
        self.score[killer.hero["id"]]["kills"] += 1
        import tournament
        tournament.on_arena_kill(killer)
        self.fallen(s.hero["id"])

    def fallen(self, cid):
        if self.fighting:
            self.out.setdefault(cid, max(1, int(time.monotonic() - self.since)))
            log(f"arena: battle {self.id}: {self.people[cid]['name']} is out")
            self.check()

    def alive(self, side):
        return sum(1 for i in self.teams[side] if i not in self.out)

    def check(self):
        if self.fighting and not (self.alive(0) and self.alive(1)):
            self.finish()

    # ---- the end
    def finish(self):
        a, b = self.alive(0), self.alive(1)
        self.state = "over"
        winner = None if a == b else int(b > a)
        for s in self.sessions():
            _fight(s).stop_auto()
        mean = [sum(record(i, self.queue)["rating"] for i in t) / len(t) for t in self.teams]
        rows = []
        for side, t in enumerate(self.teams):
            how = "draw" if winner is None else "win" if winner == side else "loss"
            change = rating_change(mean[side], mean[1 - side], how)
            for i in t:
                old = record(i, self.queue)
                new = dict(old, rating=max(0, old["rating"] + change))
                new[how] = old[how] + 1
                db()["players"].setdefault(str(i), {})[str(self.queue)] = new
                s = online(i) if i not in self.gone else None
                if s is not None and how == "win":
                    import daily
                    import events
                    import quests
                    daily.count(s, daily.ARENA)
                    if SIZE[self.queue] == 4:
                        quests.of(s).on_win("arena")
                    events.add(s, events.ARENA)
                honor = give_honor(s, HONOR[self.queue][how]) if s is not None else 0
                sc = self.score[i]
                rows.append(struct.pack("<QBBIIHhHII", guid_of(i), self.people[i].get("kind", 1), side, sc["damage"],
                                        sc["healing"], sc["kills"], new["rating"] - old["rating"], honor,
                                        self.out.get(i, 0), new["rating"]))
            rows += [bytes(32)] * (SIZE[self.queue] - len(t))       # the client wants 4 or 8 rows
        save()
        w = 0 if winner is None else winner
        for s in self.sessions():
            s.send(0x820, struct.pack("<IIB", w, w if winner is None else 1 - w, len(rows)) + b"".join(rows))
            send_status(s)
        log(f"arena: battle {self.id} over: " + ("draw" if winner is None else f"{self.names(winner)} win"))
        self.later(LEAVE_S + 5, self.close)

    def close(self):
        for s in self.sessions():
            self.leave(s)

    def leave(self, s, back=True):
        """One goes home: at the end, or giving up (a defeat for it). back: the client is still there."""
        import teleport
        cid = s.hero["id"]
        if cid in self.gone:
            return
        if self.state in ("invited",):
            self.cancel({cid})
            return
        self.gone.add(cid)
        MATCHES.pop(cid, None)
        if self.state != "over":
            self.out.setdefault(cid, max(1, int(time.monotonic() - self.since)) if self.fighting else 1)
        go_back(s.hero)
        if back:
            fight = _fight(s)
            fight.stop_auto()
            if fight.dead:
                fight.revive(1.0)
                close_death(s)                  # the window would follow the hero home
            s.send(0x815)
            m, pos = s.hero["map"], s.hero["pos"]
            s.hero["map"] = self.map            # teleport.go must see that the map changes
            teleport.go(s, m, pos, lambda: self.home(s))
        log(f"arena: {self.people[cid]['name']} leaves battle {self.id}")
        if all(i in self.gone for i in self.ids):
            self.task.cancel()
            if self.state != "over":
                self.state = "over"
            make_matches()
        elif self.state == "loading" and all(i in self.ready or i in self.gone for i in self.ids):
            self.countdown()
        else:
            self.check()

    def home(self, s):
        import league
        fight = _fight(s)
        if fight.dead:
            fight.revive(1.0)
        fight.set_hp(fight.max_hp)
        send_status(s)
        league.on_open(s, b"")          # the League window shows the new numbers


def gs_fields(c):
    import gs
    return gs.hero_fields(c)


def _fight(s):
    import gs
    return gs.fight(s)


def rating_change(mine, other, how):
    """Elo between the average ratings of the two sides."""
    if how == "win" and other < mine - RATING_GAP:
        return 0
    expected = 1 / (1 + 10 ** ((other - mine) / 400))
    return round(K * ({"win": 1, "draw": 0.5, "loss": 0}[how] - expected))


def match_of(s):
    """The match the hero of `s` is fighting (None during the invitation)."""
    c = getattr(s, "hero", None)
    m = MATCHES.get(c["id"]) if c else None
    return m if m is not None and m.state != "invited" else None


def go_back(c):
    """The hero's place before the arena (also at the next login, if the server stopped during a match)."""
    back = c.pop("arena_back", None)
    if back:
        c["map"], c["pos"] = back
        characters.update(c["id"], map=c["map"], pos=c["pos"], arena_back=None)


def on_leave_world(s):
    """Disconnection, Main Menu: out of the queue and of the match."""
    import battlefield
    battlefield.on_leave_world(s)
    cid = s.hero["id"]
    q, party = party_of(cid)
    if party is not None:
        drop(q, party)
    m = MATCHES.get(cid)
    if m is not None:
        m.leave(s, back=False)


# ---------------------------------------------------------------------- the client's requests
def on_answer(s, p):
    battle, yes = struct.unpack_from("<IB", p)
    m = MATCHES.get(s.hero["id"])
    if m is not None and m.queue in SIZE and battle in (0, m.id):       # seen in game: 0
        m.answer(s, yes)


def on_exit(s, p):
    m = match_of(s)
    if m is not None and m.queue in SIZE:
        m.leave(s)


def on_info(s, p):
    g = struct.unpack_from("<Q", p)[0]
    if g == s.hero_guid or not g:
        return send_status(s)
    other = characters.by_ids([g & 0xffffffff])
    if other:
        s.send(0x817, struct.pack("<QIII", g, 0, 0, 0) + info_block(other[0]))


def rows(mode, ids, first):
    have = {c["id"]: c for c in characters.by_ids(ids)}
    return [record_data(i, mode, first + k + 1, have[i]) for k, i in enumerate(ids) if i in have]


def on_board(s, p):
    mode, first, count = struct.unpack_from("<III", p)
    if mode not in SIZE:
        return
    ids = board(mode)
    page = rows(mode, ids[first:first + min(count, 50)], first)
    s.send(0x819, struct.pack("<4I", mode, len(ids), first, len(page)) + b"".join(page))


def on_search(s, p):
    n = struct.unpack_from("<H", p)[0]
    c = characters.by_name(p[2:2 + n].decode("utf-8", "replace"))
    found = [record_data(c["id"], m, board(m).index(c["id"]) + 1, c) for m in SIZE if c["id"] in board(m)] if c else []
    s.send(0x81b, struct.pack("<BB", bool(found), len(found)) + b"".join(found))


HANDLERS = ((0x812, on_answer, 5), (0x814, on_exit, 0), (0x816, on_info, 8), (0x818, on_board, 12),
            (0x81a, on_search, 2), (0x81c, on_join, 4), (0x81e, on_quit, 4))
