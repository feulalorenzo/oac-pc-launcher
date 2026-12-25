"""Battlefield (League > Battlefield): capture the flag, up to 4 against 4, on map 36. The queue's parties, the honor
and the way home are those of arena.py; the fight itself is in pvp.py (a Battle is an arena.Match).

Packets (libGame 4.2.5; str = u16 length + UTF-8):
  C->S 0x825  u32 0: join the queue               -> 0x826 u32 result (codes and texts of the arena)
  C->S 0x827  u32 0: leave it                     -> 0x828 u32 result
  C->S 0x837  the League window opens             -> 0x838 u8 1 in the queue, u32 0
  S->C 0x829  "Your team can now enter the Battlefield!"      C->S 0x82a  u32 0, u8 1 enter / 0 refuse
  S->C 0x82b  no invitation nor queue any more
  S->C 0x82c  the battle, before the map is loaded: for blue, then for red: u32 n, n x (u64 guid, str name,
              u8 class, u8 level, u32 0), u32 seconds to the start (0: the battle is on), u32 0, u32 seconds it lasts
  S->C 0x833  u32 seconds to the start: big digits from 5 on       S->C 0x82d  the battle starts
  S->C 0x82f  u32 seconds left, u32 points of blue, u32 of red, u32 n, n x (u64 guid, u32 kills, deaths, damage,
              healing, healing received, flags)
  S->C 0x82e  u32 side with the flag (SIDE_*, 2 = nobody), 3 float where it is (map)
  S->C 0x834  u32 text, u32 colour, u32 ms: a line on the screen     S->C 0x835  u8 show, u32 quests_zones: arrow
  S->C 0x836  str name, u32: who has the flag
  S->C 0x830  the end: for blue, then for red: u32 result (0 lost, 1 draw, 2 won), u32 n, n x (u64 guid, u32 Honor
              Points); u32 seconds before the client leaves by itself
  C->S 0x831  leave                               -> 0x832
Flag and switches are static objects with a spell of 7 s (staticobject_proto col 12, sent as the object's datum):
a touch casts it, C->S 0x247 on the object. The bridges must be sent as solid, or the heroes fall through.

Original, from the game's texts (0x8c5..0x8c9, 0x8ee..0x8f1, String_Menu 8668..8671) and tables: level 75, 15 minutes,
a point for the flag taken to one's own base, three points win; with the flag taken the bridges to the switches
appear and those to the bases go; a side's switch makes the bridge to its base appear; who kills the carrier
gets the flag; the carrier goes 30% slower; cooldowns start again going in; places of flag, switches, bridges and
graveyards; Honor Points of a victory and a defeat (wiki). Our guesses: those of a draw, the rating (as in the
arena), PREPARE_S, the bridges to the bases missing before the start, which graveyard (the one of the base while
its bridge is there, else the nearest of the other two), the 35 s of the Revival (nobody can hurt the hero) that end
when it attacks or touches flag and switches, the flag back in the middle when its carrier leaves.
Not here: the True Sight Observers (nobody is ever invisible on this server).
There is one map: with a battle on, the next one waits.

Not original, for a server with few players: the original waited for 8. Here a full battle starts at once, a smaller one
(2, 4 or 6 players, always as many on both sides) when nobody has joined for GATHER_S. Teams stay together if equal
sides can be made that way, else they are split. The fewest players are 2; to change it, also with the server running:
tools/admin.py battlefield 2|4|6|8, that is the file data/battlefield_min (8: as in the original).
For tests: OAC_BATTLEFIELD_SIDE=n = the most players a side, OAC_BATTLEFIELD_GATHER=n = GATHER_S,
OAC_BATTLEFIELD_LEVEL=n = the level needed.
"""
import asyncio
import math
import os
import struct
import time

import arena
import castfx
import characters
import combat
import objects
import tables
from arena import MATCHES, guid_of, online, pstr
from common import DATA_DIR, log

MAP, MODE = 36, 3                                   # mode: key of the rating in data/arena.json
SIDE = int(os.environ.get("OAC_BATTLEFIELD_SIDE", "4"))
MIN_LEVEL = int(os.environ.get("OAC_BATTLEFIELD_LEVEL", "75"))
GATHER_S = float(os.environ.get("OAC_BATTLEFIELD_GATHER", "20"))
FEWEST, FEWEST_FILE = 2, os.path.join(DATA_DIR, "battlefield_min")       # players in all
PREPARE_S, BATTLE_S, LEAVE_S, TO_WIN = 60, 900, 30, 3
SETTLE_S = 5                # after a loading, before the client can show the result (seen: ready 0.4-1.3 s after 0x4e)
HONOR = {"win": 300, "draw": 180, "loss": 60}
BLUE, RED, NOBODY = 0, 1, 2
NAMES = ("blue", "red")
LOST, DRAW, WON = 0, 1, 2
INFO, ALERT = 1, 4                                  # colours of 0x834
TAKE_FLAG, OPEN_SWITCH, BRING_BACK = 0x8f0, 0x8ef, 0x8f1

# staticobject_spawns
FLAG = 8186
BASE_BRIDGE, SWITCH_BRIDGE, SWITCH = (8184, 8185), (8183, 8182), (8316, 8317)
PROTOS = {566, 567, 568, 577, 578, 584, 587, 588}
# quests_zones: where the arrow points, and how near is near enough
BASE_ZONE, SWITCH_ZONE = (1348, 1350), (1349, 1347)
ZONES = {r[0]: r for r in tables.load("quests_zones")[1] if r[1] == MAP}
GRAVES = {side: [g[1:4] for g in tables.load("map_graveyard")[1] if g[6] == MAP and g[7] == team]
          for side, team in ((BLUE, 4), (RED, 5))}
CARRYING, SLOWED, REVIVAL = 12932, 13274, 13272     # spells
SLOW_PCT, SLOW_S, SLOW_EVERY, REVIVAL_S, REVIVE_LIFE = 30, 5.0, 3, 35, 1.0
USE_RANGE, HEIGHT = 7.0, 8.0
CAST_MS = {FLAG: 7000, SWITCH[0]: 7000, SWITCH[1]: 7000}
SPELL = {FLAG: 12933, SWITCH[BLUE]: 12952, SWITCH[RED]: 12951}

QUEUE = []                                          # [arena.Party]
_free_since = 0.0                                   # when the last battle ended
_timer = None                                       # the next look at the queue


def base_of(side):
    """The graveyard in the base: the one by the zone of the base."""
    z = ZONES[BASE_ZONE[side]]
    return min(GRAVES[side], key=lambda g: math.dist(g, z[2:5]))


def flat(a, b):
    return math.hypot(a[0] - b[0], a[2] - b[2])


def party_of(cid):
    return next((p for p in QUEUE if cid in p.ids), None)


def battle_of(s):
    """The battle the hero of `s` is in, None in an arena or outside."""
    m = arena.match_of(s)
    return m if isinstance(m, Battle) else None


# ---------------------------------------------------------------------- the queue
def on_join(s, p):
    import dungeon
    import group
    g = group.of(s)
    ids = list(g.ids) if g else [s.hero["id"]]
    team = [online(i) for i in ids]
    if g and g.leader != s.hero["id"]:
        err = arena.NOT_LEADER
    elif len(ids) > SIDE:
        err = arena.TOO_MANY
    elif not all(team):
        err = arena.MATE_OFFLINE
    elif any(i in MATCHES or arena.party_of(i)[1] or party_of(i) for i in ids):
        err = arena.QUEUED
    elif any(x.hero.get("level", 1) < MIN_LEVEL for x in team):
        err = arena.LOW_LEVEL
    elif any(x.hero.get("map", 1) in dungeon.DUNGEON_MAPS for x in team):
        err = arena.IN_DUNGEON
    elif any(arena.busy(x) for x in team):
        err = arena.FIGHTING
    else:
        err = arena.OK
    if err:
        log(f"battlefield: {s.hero['name']} cannot join the queue: {err:#x}")
        s.send(0x826, struct.pack("<I", err))
        return
    QUEUE.append(arena.Party(ids))
    for x in team:
        x.send(0x826, struct.pack("<I", arena.OK))
    log(f"battlefield: {[x.hero['name'] for x in team]} in the queue")
    make_battle()


def on_quit(s, p):
    party = party_of(s.hero["id"])
    if party is None:
        s.send(0x828, struct.pack("<I", arena.NOT_QUEUED))
    else:
        drop(party)


def drop(party):
    """A party leaves the queue (one who quits takes the others along)."""
    QUEUE.remove(party)
    for i in party.ids:
        x = online(i)
        if x is not None:
            x.send(0x828, struct.pack("<I", arena.OK))
    log(f"battlefield: {party.ids} out of the queue")


def fewest():
    """The fewest players a side."""
    try:
        with open(FEWEST_FILE, encoding="utf-8") as f:
            n = int(f.read())
    except (OSError, ValueError):
        n = FEWEST
    return max(1, min(SIDE, n // 2))


def whole(parties, size):
    """Two sides of `size` players made of whole parties, the oldest first, or None."""
    def place(i, a, b):
        na, nb = (sum(len(p.ids) for p in t) for t in (a, b))
        if na == nb == size:
            return a, b
        if i == len(parties):
            return None
        p = parties[i]
        n = len(p.ids)
        return (na + n <= size and place(i + 1, a + [p], b)) or (nb + n <= size and place(i + 1, a, b + [p])) or \
            place(i + 1, a, b)
    return place(0, [], [])


def sides():
    """The two sides of the largest battle that the queue can make, or None."""
    parties = QUEUE[:12]
    ids = [i for p in parties for i in p.ids]
    for n in range(min(SIDE, len(ids) // 2), fewest() - 1, -1):
        found = whole(parties, n)
        if found:
            return found
        # a team must be split: the first 2n players, one here and one there; who is left stays in the queue
        singles, left = [], []
        for p in parties:
            k = min(len(p.ids), 2 * n - len(singles))
            singles += [arena.Party([i], p.since) for i in p.ids[:k]]
            left += [arena.Party(p.ids[k:], p.since)] if p.ids[k:] else []
        QUEUE[:len(parties)] = singles + left
        return singles[::2], singles[1::2]
    return None


def make_battle():
    global _timer
    if _timer is not None:
        _timer.cancel()
        _timer = None
    if any(isinstance(m, Battle) for m in MATCHES.values()):
        return
    if sum(len(p.ids) for p in QUEUE) < 2 * SIDE:
        last = max([_free_since] + [p.since for p in QUEUE])
        wait = last + GATHER_S - time.monotonic()
        if wait > 0:
            if QUEUE:
                _timer = asyncio.get_running_loop().call_later(wait + 0.05, make_battle)
            return
    found = sides()
    if found:
        for p in found[0] + found[1]:
            QUEUE.remove(p)
        Battle(*found)


# ---------------------------------------------------------------------- a battle
class Battle(arena.Match):
    """Sides: BLUE 0, RED 1."""

    def __init__(self, a, b):
        self.id, self.queue, self.map, self.parties = 0, MODE, MAP, a + b
        self.teams = [[i for p in side for i in p.ids] for side in (a, b)]
        self.ids = self.teams[0] + self.teams[1]
        self.state = "invited"                      # preparing, fighting, over
        self.accepted, self.ready, self.gone = set(), set(), set()
        self.score = {i: dict.fromkeys(("kills", "deaths", "damage", "healing", "healed", "flags"), 0) for i in self.ids}
        self.points = [0, 0]
        self.people = {i: dict(online(i).hero) for i in self.ids}
        self.objects = {o.id: o for o in objects.all_of(MAP, PROTOS)}
        self.carrier = None                         # character id
        self.opened = [False, False]                # the switch of each side
        self.using = {}                             # character id -> (task, object, where it stood)
        self.told = {}                              # character id -> the last line shown
        self.safe = {}                              # character id -> end of its Revival
        self.clock = self.task = None
        self.since = time.monotonic()
        for i in self.ids:
            MATCHES[i] = self
            online(i).send(0x829)
        log(f"battlefield: {self.names(BLUE)} (blue) against {self.names(RED)} (red)")
        self.later(arena.INVITE_S + 3, self.expired)

    # ---- the invitation
    def cancel(self, refused):
        """Somebody refused: its party is out, the others go back to the head of the queue."""
        self.task.cancel()
        log(f"battlefield: cancelled, refused by {refused}")
        for i in self.ids:
            MATCHES.pop(i, None)
        QUEUE[:0] = [p for p in self.parties if not refused & set(p.ids) and all(online(i) for i in p.ids)]
        for s in self.sessions():
            s.send(0x82b)
            if party_of(s.hero["id"]) is not None:
                s.send(0x826, struct.pack("<I", arena.OK))
        make_battle()

    # ---- going in
    def start(self):
        import teleport
        self.task.cancel()                          # the time to answer
        self.state, self.since = "preparing", time.monotonic()
        for o in self.objects.values():
            o.hidden, o.state, o.used_until = False, 0, 0.0
            o.datum = SPELL.get(o.id, o.datum)      # the spell a touch casts (0x2d3b74)
        for i in (*BASE_BRIDGE, *SWITCH_BRIDGE):
            self.objects[i].hidden = self.objects[i].solid = True
        for s in self.sessions():
            c = s.hero
            arena._fight(s).fall()
            if getattr(s, "mounts", None):
                s.mounts.dismount("battlefield")
            c["arena_back"] = [c.get("map", 1), list(c.get("pos", (0, 0, 0)))]
            characters.update(c["id"], arena_back=c["arena_back"])
            side = self.team(s)
            x, y, z = base_of(side)
            flag = self.objects[FLAG].pos
            c["facing"] = math.atan2(flag[0] - x, z - flag[2])
            n = len(self.teams[side])
            self.send_battle(s)
            teleport.go(s, MAP, (x + 1.5 * (self.teams[side].index(c["id"]) - (n - 1) / 2), y, z),
                        lambda s=s: self.loaded(s), arena=True)
        self.clock = asyncio.ensure_future(self.run())

    def left(self):
        """Seconds to the start, or to the end."""
        whole = PREPARE_S if self.state == "preparing" else BATTLE_S
        return max(0, math.ceil(self.since + whole - time.monotonic()))

    def send_battle(self, s):
        d = b""
        for t in self.teams:
            d += struct.pack("<I", len(t))
            for i in t:
                c = self.people[i]
                d += struct.pack("<Q", guid_of(i)) + pstr(c["name"]) + struct.pack("<BBI", c.get("kind", 1),
                                                                                  c.get("level", 1), 0)
        preparing = self.state == "preparing"
        s.send(0x82c, d + struct.pack("<III", self.left() if preparing else 0, 0, BATTLE_S if preparing else self.left()))

    def loaded(self, s):
        """The client is on the map (the hero has just been created again)."""
        import players
        cid = s.hero["id"]
        if cid in self.gone:
            return
        fight = arena._fight(s)
        fight.auras.clear(arena.LONG_BUFF_S)
        fight.cooldowns.clear()
        fight.controls = (0.0, 0)
        if fight.dead:
            fight.revive(1.0)
        fight.set_hp(fight.max_hp)
        fight.power.reset()
        self.ready.add(cid)
        players.update(s)
        if self.state == "fighting":
            self.send_battle(s)
            s.send(0x82d)
            self.show_all(s)

    def show_all(self, s):
        self.send_stats([s])
        self.send_flag([s])
        self.guide(s)

    async def run(self):
        """The clock: the countdown, then once a second what the battle needs."""
        try:
            while self.state == "preparing" and self.left():
                n = self.left()
                if n <= 5 or n == 10:
                    self.tell(0x833, struct.pack("<I", n))
                await asyncio.sleep(max(0.05, self.since + PREPARE_S - n + 1 - time.monotonic()))
            if self.state != "preparing":
                return
            self.fight()
            n = 0
            while self.state == "fighting":
                if not self.left():
                    self.finish()
                    return
                await asyncio.sleep(1)
                n += 1
                try:
                    self.second(n)
                except Exception as e:  # noqa: BLE001 (the battle must reach its end anyway)
                    log(f"battlefield: {e!r}")
        except asyncio.CancelledError:
            pass

    def fight(self):
        self.state, self.since = "fighting", time.monotonic()
        self.bridges()
        for s in self.playing_all():
            self.send_battle(s)     # no more countdown: the client would show the rules again at every loading
        self.tell(0x82d)
        for s in self.playing_all():
            self.show_all(s)
        log("battlefield: the battle starts")
        self.check()

    def second(self, n):
        s = self.carrying()
        if s is not None:
            if n % SLOW_EVERY == 0:
                arena._fight(s).auras.start_slow(SLOWED, s.hero_guid, SLOW_PCT, SLOW_S)
            self.send_flag()
        if n % 5 == 0:
            self.send_stats()

    # ---- what the players are told
    def playing_all(self, side=None):
        return [s for s in self.sessions(side) if self.playing(s)]

    def tell(self, op, data=b"", to=None):
        for s in self.playing_all() if to is None else to:
            s.send(op, data, relay=False)

    def send_stats(self, to=None):
        d = struct.pack("<4I", self.left() if self.fighting else 0, self.points[BLUE], self.points[RED], len(self.ids))
        for i in self.ids:
            sc = self.score[i]
            d += struct.pack("<Q6I", guid_of(i), *(sc[k] for k in ("kills", "deaths", "damage", "healing", "healed", "flags")))
        self.tell(0x82f, d, to)

    def send_flag(self, to=None):
        s = self.carrying()
        side = NOBODY if s is None else self.team(s)
        pos = self.objects[FLAG].pos if s is None else s.hero["pos"]
        self.tell(0x82e, struct.pack("<I3f", side, *pos), to)

    def guide(self, s):
        """The line and the arrow that say what to do now."""
        side = self.team(s)
        mine = self.carrier is not None and self.carrier in self.teams[side]
        text = TAKE_FLAG if not mine else BRING_BACK if self.opened[side] else OPEN_SWITCH
        zone = BASE_ZONE[side] if self.opened[side] else SWITCH_ZONE[side]
        if self.told.get(s.hero["id"]) != text:     # not the same line again at every change
            self.told[s.hero["id"]] = text
            s.send(0x834, struct.pack("<III", text, INFO, 5000), relay=False)
        s.send(0x835, struct.pack("<BI", int(mine), zone), relay=False)

    # ---- bridges, flag and switches
    def bridges(self):
        """The ones that there must be now."""
        taken = self.carrier is not None
        for side in (BLUE, RED):
            self.put(BASE_BRIDGE[side], self.has_bridge(side))
            self.put(SWITCH_BRIDGE[side], taken)
        self.put(FLAG, not taken)

    def has_bridge(self, side):
        return self.carrier is None or self.opened[side]

    def put(self, oid, there):
        import gs
        import players
        o = self.objects[oid]
        if o.hidden is not there:
            return
        o.hidden = not there
        if o.hidden:
            for s in self.sessions():
                players.gone_object(s, o)
        else:
            for s in self.playing_all():
                gs.refresh_view(s)

    def may_use(self, s, o):
        """Can the hero use this object now?"""
        if not self.fighting or not self.playing(s) or arena._fight(s).dead or arena._fight(s).stunned or o.hidden:
            return False
        if flat(o.pos, s.hero["pos"]) > USE_RANGE:
            log(f"battlefield: {s.hero['name']} is too far from {o.id}")
            return False
        side = self.team(s)
        if o.id == FLAG:
            return self.carrier is None
        return o.id == SWITCH[side] and self.carrier is not None and not self.opened[side]

    def on_use(self, s, guid):
        """The hero touches the flag or a switch: 7 s without moving."""
        o = self.objects.get(guid & 0xffffffff)
        cid = s.hero["id"]
        if o is None or o.id not in SPELL or cid in self.using or not self.may_use(s, o):
            return
        self.unsafe(s)
        arena._fight(s).stop_auto()
        castfx.start(s, s.hero_guid, SPELL[o.id], CAST_MS[o.id], combat.target_struct(o.guid, o.pos))
        self.using[cid] = (asyncio.get_running_loop().call_later(CAST_MS[o.id] / 1000, self.used, s, o), o,
                           tuple(s.hero["pos"]))
        log(f"battlefield: {s.hero['name']} uses {o.id}")

    def stop_use(self, s):
        task, o, _ = self.using.pop(s.hero["id"], (None, None, None))
        if task is not None:
            task.cancel()
            castfx.stop(s, s.hero_guid, SPELL[o.id])

    def used(self, s, o):
        self.using.pop(s.hero["id"], None)
        if getattr(s, "hero", None) is None:
            return
        if not self.may_use(s, o):                  # somebody was faster
            castfx.stop(s, s.hero_guid, SPELL[o.id])
            return
        castfx.go(s, s.hero_guid, SPELL[o.id], combat.target_struct(o.guid, o.pos))
        if o.id == FLAG:
            self.take(s)
        else:
            self.opened[self.team(s)] = True
            log(f"battlefield: {s.hero['name']} opens the bridge of {NAMES[self.team(s)]}")
            self.bridges()
            self.guide_all()

    def guide_all(self):
        for s in self.playing_all():
            self.guide(s)

    def carrying(self):
        s = online(self.carrier) if self.carrier is not None else None
        return s if s is not None and self.playing(s) else None

    def take(self, s):
        """The hero has the flag now: from the middle, or from who carried it."""
        self.carrier = s.hero["id"]
        fight = arena._fight(s)
        fight.auras.start_buff(CARRYING, BATTLE_S * 2)
        fight.auras.start_slow(SLOWED, s.hero_guid, SLOW_PCT, SLOW_S)
        log(f"battlefield: {s.hero['name']} has the flag")
        self.bridges()
        self.tell(0x836, pstr(s.hero["name"]) + struct.pack("<I", self.team(s)))
        self.send_flag()
        self.guide_all()

    def let_go(self, s):
        """The hero no longer carries the flag."""
        import mounts
        fight = arena._fight(s)
        fight.auras.stop_buff(CARRYING)
        if fight.auras.slows.pop(SLOWED, None):
            fight.auras.hide(s.hero_guid, SLOWED)
            mounts.of(s).send_speed()

    def flag_home(self):
        """The flag is in the middle again, the bridges as at the start."""
        self.carrier, self.opened = None, [False, False]
        self.bridges()
        self.send_flag()
        self.guide_all()

    def on_move(self, s):
        """Every position of a hero."""
        cid = s.hero["id"]
        if cid in self.using and flat(self.using[cid][2], s.hero["pos"]) > 1.0:
            self.stop_use(s)
        if cid == self.carrier and self.fighting:
            side = self.team(s)
            z = ZONES[BASE_ZONE[side]]
            if self.has_bridge(side) and flat(z[2:5], s.hero["pos"]) <= z[6] and abs(z[3] - s.hero["pos"][1]) <= HEIGHT:
                self.capture(s, side)

    def capture(self, s, side):
        import events
        self.points[side] += 1
        self.score[s.hero["id"]]["flags"] += 1
        self.let_go(s)
        log(f"battlefield: {s.hero['name']} scores for {NAMES[side]}: blue {self.points[BLUE]}, red {self.points[RED]}")
        events.add(s, events.FLAGS)
        if self.points[side] >= TO_WIN:
            self.carrier = None
            self.finish()
            return
        self.flag_home()
        self.send_stats()

    # ---- the fight (pvp.py)
    def count(self, s, damage=0, healing=0, healed=None):
        if self.fighting:
            sc = self.score[s.hero["id"]]
            sc["damage"] += damage
            sc["healing"] += healing
            if healed is not None:
                self.score[healed.hero["id"]]["healed"] += healing

    def immune(self, attacker, victim):
        """During its Revival nobody can hurt a hero; attacking ends the attacker's own."""
        self.unsafe(attacker)
        return self.safe.get(victim.hero["id"], 0) > time.monotonic()

    def unsafe(self, s):
        if self.safe.pop(s.hero["id"], None) is not None:
            arena._fight(s).auras.stop_buff(REVIVAL)

    def on_death(self, s, killer):
        import events
        if not self.fighting:
            return
        self.score[s.hero["id"]]["deaths"] += 1
        self.score[killer.hero["id"]]["kills"] += 1
        self.stop_use(s)
        events.add(killer, events.BATTLE_KILLS)
        log(f"battlefield: {killer.hero['name']} kills {s.hero['name']}")
        if self.carrier == s.hero["id"]:
            self.let_go(s)
            if arena._fight(killer).dead:
                self.flag_home()
            else:
                self.stop_use(killer)
                self.take(killer)
        self.send_stats()

    def revive(self, s):
        """"Revive from cemetery"."""
        import teleport
        side, fight = self.team(s), arena._fight(s)
        if not self.fighting or not self.playing(s) or not fight.dead or getattr(s, "teleport_then", None) is not None:
            return
        base = base_of(side)
        spot = base if self.has_bridge(side) else min((g for g in GRAVES[side] if g != base),
                                                      key=lambda g: flat(g, s.hero["pos"]))
        teleport.go(s, MAP, spot, lambda: self.revived(s), arena=True)

    def revived(self, s):
        fight = arena._fight(s)
        if fight.dead:
            fight.revive(REVIVE_LIFE)
        if self.fighting:
            self.safe[s.hero["id"]] = time.monotonic() + REVIVAL_S
            fight.auras.start_buff(REVIVAL, REVIVAL_S)

    # ---- the end
    def check(self):
        """A side with nobody left has lost."""
        if self.fighting and not all(any(i not in self.gone for i in t) for t in self.teams):
            self.finish()

    def finish(self):
        import daily
        import events
        a, b = self.points
        here = [any(i not in self.gone for i in t) for t in self.teams]
        winner = int(here[RED]) if here[BLUE] != here[RED] else None if a == b else int(b > a)
        carrier = self.carrying()
        if carrier is not None:
            self.let_go(carrier)
        self.send_stats()
        self.state, self.carrier = "over", None
        for s in self.sessions():
            self.stop_use(s)
            fight = arena._fight(s)
            fight.stop_auto()
            if fight.dead:                          # the window of the dead would cover the result
                fight.revive(1.0)
                arena.close_death(s)
                s.landed = time.monotonic() + SETTLE_S      # 0x502 loads the map again, and no 0x4e says when
        self.send_flag()
        mean = [sum(arena.record(i, MODE)["rating"] for i in t) / len(t) for t in self.teams]
        d = b""
        for side, t in enumerate(self.teams):
            how = "draw" if winner is None else "win" if winner == side else "loss"
            change = arena.rating_change(mean[side], mean[1 - side], how)
            d += struct.pack("<II", {"win": WON, "draw": DRAW, "loss": LOST}[how], len(t))
            for i in t:
                old = arena.record(i, MODE)
                mine = how if i not in self.gone else "loss"        # who gave up has lost
                new = dict(old, rating=max(0, old["rating"] + (change if mine == how else min(change, 0))))
                new[mine] = old[mine] + 1
                arena.db()["players"].setdefault(str(i), {})[str(MODE)] = new
                s = online(i) if i not in self.gone else None
                if s is not None and how == "win":
                    daily.count(s, daily.BATTLEFIELD)
                    import quests
                    quests.of(s).on_win("battlefield")
                    events.add(s, events.BATTLES)
                d += struct.pack("<QI", guid_of(i), arena.give_honor(s, HONOR[how]) if s is not None else 0)
        arena.save()
        self.tell(0x835, struct.pack("<BI", 0, 0))
        for s in self.sessions():
            self.show_result(s, d + struct.pack("<I", LEAVE_S))
        log("battlefield: over, " + ("draw" if winner is None else f"{NAMES[winner]} wins") + f" ({a} to {b})")
        self.later(LEAVE_S + 5, self.close)

    def show_result(self, s, d):
        """The result window crashes the client on a map which is still being loaded (it reads the map's name):
        who is coming back from the cemetery gets it a moment later."""
        import teleport
        if s.hero["id"] in self.gone:
            return
        if teleport.landing(s, SETTLE_S):
            asyncio.get_running_loop().call_later(0.5, self.show_result, s, d)
        else:
            s.send(0x830, d, relay=False)

    def leave(self, s, back=True):
        """One goes home: at the end, or giving up. back: the client is still there."""
        import teleport
        cid = s.hero["id"]
        if cid in self.gone:
            return
        if self.state == "invited":
            self.cancel({cid})
            return
        self.stop_use(s)
        self.unsafe(s)
        carried = self.carrier == cid
        if carried:
            self.let_go(s)
        self.gone.add(cid)
        MATCHES.pop(cid, None)
        arena.go_back(s.hero)
        if back:
            fight = arena._fight(s)
            fight.stop_auto()
            if fight.dead:
                fight.revive(1.0)
                arena.close_death(s)
            s.send(0x832)
            m, pos = s.hero["map"], s.hero["pos"]
            s.hero["map"] = MAP                 # teleport.go must see that the map changes
            teleport.go(s, m, pos, lambda: self.home(s))
        log(f"battlefield: {self.people[cid]['name']} leaves")
        if carried and self.fighting:
            self.flag_home()
        self.check()
        if all(i in self.gone for i in self.ids):
            self.state = "over"
            self.task.cancel()
            if self.clock is not None:
                self.clock.cancel()
            for o in self.objects.values():
                o.hidden = False
            global _free_since
            _free_since = time.monotonic()
            make_battle()


def on_leave_world(s):
    """Disconnection, Main Menu: out of the queue (arena.on_leave_world takes care of the battle)."""
    party = party_of(s.hero["id"])
    if party is not None:
        drop(party)


# ---------------------------------------------------------------------- the client's requests
def on_answer(s, p):
    m = MATCHES.get(s.hero["id"])
    if isinstance(m, Battle):
        m.answer(s, bool(p[4]))


def on_exit(s, p):
    m = battle_of(s)
    if m is not None:
        m.leave(s)


def on_status(s, p):
    s.send(0x838, struct.pack("<BI", int(party_of(s.hero["id"]) is not None), 0))


HANDLERS = ((0x825, on_join, 0), (0x827, on_quit, 0), (0x82a, on_answer, 5), (0x831, on_exit, 0),
            (0x837, on_status, 0))
