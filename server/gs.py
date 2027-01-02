"""Game server (GS) for the 4.2.5 client: for now it logs everything that arrives.

The lobby (lobby.py) sends the client here with JoinRoom (0x2106). Plain TCP connection.
Frame (libGame 0x5719cc send, 0x571630 receive): u16 total length | u16 opcode | u16 counter | data.
The client computes the third field when sending and ignores it when receiving: we send 0.
Handler table of the client: CGameSession + 0x400 + opcode*16 (filled by 0x552638).
The opcodes are not those of 1.3: login 0x04 -> 0x05, create 0x47 -> 0x48, list 0x4b -> 0x4c.
"""
import asyncio
import os
import socket
import ssl
import math
import struct
import time

import accounts
import achievements
import arcade
import arena
import battlefield
import auction
import castfx
import characters
import tables
import skills
import world
import combat
import crafting
import currency
import daily
import dungeon
import events
import exhaustion
import falls
import power
import quests
import items
import itemfx
import league
import life
import tournament
import loot
import equipment
import duel
import friends
import gems
import guard
import group
import guild
import instances
import summons
import guildrivals
import guildspells
import usable
import visits
import merchants
import mail
import lottery
import report
import revive
import mounts
import pets
import players
import starter
import stats
import storage
import wildmounts
import objects
import chat
import talents
import teleport
import trade
from common import BRIEF, CERT, KEY, LISTEN, hexdump, log

GS_PORT = 9001
HANDLERS = {}
QUIET = {0x15, 0x58, 0x223, 0x229, 0x443}  # client heartbeat every second


def handler(op):
    def deco(fn):
        HANDLERS[op] = fn
        return fn
    return deco


class Reader:
    def __init__(self, data):
        self.d, self.i = data, 0

    def u8(self):
        v = self.d[self.i] if self.i < len(self.d) else 0
        self.i += 1
        return v

    def u16(self):
        v = struct.unpack_from("<H", self.d, self.i)[0] if self.i + 2 <= len(self.d) else 0
        self.i += 2
        return v

    def u32(self):
        v = struct.unpack_from("<I", self.d, self.i)[0] if self.i + 4 <= len(self.d) else 0
        self.i += 4
        return v

    def u64(self):
        v = struct.unpack_from("<Q", self.d, self.i)[0] if self.i + 8 <= len(self.d) else 0
        self.i += 8
        return v

    def str(self):
        n = self.u16()
        v = self.d[self.i:self.i + n].decode("utf-8", "replace")
        self.i += n
        return v

    def rest(self):
        return self.d[self.i:]


def pstr(s):
    """Protocol string: u16 length + UTF-8 bytes."""
    b = s.encode("utf-8")
    return struct.pack("<H", len(b)) + b


class Session:
    def __init__(self, reader, writer):
        self.r, self.w = reader, writer
        self.peer = writer.get_extra_info("peername")
        self.uid = None
        self.ip = self.peer[0] if self.peer else "?"

    def send(self, op, payload=b"", quiet=False, relay=True):
        """relay: what the hero does goes also to the players who see it (players.py)."""
        if getattr(self, "left_world", False) and op not in SELECT_OPS:
            # a timer of the hero that has just left the world (Main Menu / Character List)
            log(f"GS S->C 0x{op:03x} dropped: the hero has left the world")
            return
        pkt = struct.pack("<HHH", len(payload) + 6, op, 0) + payload
        if not quiet and not BRIEF:
            log(f"GS S->C 0x{op:03x} len={len(payload)}\n{hexdump(payload)}")
        self.w.write(pkt)
        if self.w.transport.get_write_buffer_size() > MAX_WAITING and not self.w.transport.is_closing():
            log(f"GS {self.peer}: it does not read what it is sent, disconnected")
            self.w.transport.abort()
        if relay:
            players.relay(self, op, payload)

    async def run(self):
        buf = b""
        pace = guard.Bucket(guard.PACKETS_S, guard.PACKETS_BURST)
        try:
            while True:
                # the client sends a heartbeat every second: silence = a connection that is no longer there
                data = await asyncio.wait_for(self.r.read(65536), SILENCE_S if self.uid else LOGIN_S)
                if not data:
                    break
                buf += data
                while len(buf) >= 6:
                    ln, op = struct.unpack_from("<HH", buf)
                    if ln < 6:
                        raise ConnectionError(f"packet of {ln} bytes")
                    if len(buf) < ln:
                        break
                    payload, buf = buf[6:ln], buf[ln:]
                    wait = pace.take()
                    if wait and not guard.local(self.ip):
                        await asyncio.sleep(min(wait, 1))
                    h = HANDLERS.get(op)
                    if self.uid is None and op not in BEFORE_LOGIN:
                        continue
                    if op not in QUIET and not BRIEF:
                        log(f"GS C->S 0x{op:03x} len={len(payload)}" + ("" if h else " (not handled)")
                            + f"\n{hexdump(payload[:1024])}")
                    elif BRIEF and not h and op not in UNKNOWN and len(UNKNOWN) < 200:
                        UNKNOWN.add(op)             # once: a button of the client that does nothing here
                        log(f"GS C->S 0x{op:03x} len={len(payload)} (not handled)")
                    if h:
                        h(self, payload)
                await self.w.drain()
        except (asyncio.TimeoutError, ConnectionError, ssl.SSLError) as e:
            log(f"GS connection error: {e!r}")
        except Exception:  # noqa: BLE001  (a bug in a handler: log it, do not lose the trace)
            import traceback
            log(f"GS server error:\n{traceback.format_exc()}")
        log(f"GS disconnected {self.peer}")
        leave_world(self)
        self.w.close()


# What the login and character select screens receive: everything else is world traffic.
SELECT_OPS = {0x05, 0x07, 0x2d, 0x33, 0x44, 0x46, 0x48, 0x4a, 0x4c, 0x4d, 0x5d}
# Session attributes that belong to the connection, not to the hero in the world.
SESSION_KEYS = {"r", "w", "peer", "ip", "uid", "token"}
BEFORE_LOGIN = {0x04, 0x18}
UNKNOWN = set()       # packets without a handler already named in the short log
LOGIN_S, SILENCE_S = 30, 180         # seconds without a word
MAX_WAITING = 8_000_000              # bytes a client has not taken yet


def leave_world(s):
    """The hero leaves the world (disconnection, Main Menu, Character List): fights and timers stop,
    the position is saved and every piece of state of that hero is dropped from the session, so the
    next character login starts clean."""
    if getattr(s, "hero", None) is not None and chat.ONLINE.get(s.hero["id"]) is s:
        arena.on_leave_world(s)
        instances.seen(s)
    players.leave(s)
    cb = getattr(s, "combat", None)
    if cb is not None:
        cb.close()
    mounts.of(s).cancel_cast("left", tell=False)
    pets.of(s).close()
    c = getattr(s, "hero", None)
    was_online = c is not None and chat.ONLINE.get(c["id"]) is s
    loot.left(s)
    trade.leave(s)
    chat.leave(s)
    if was_online:
        visits.leave(s)
        group.on_leave(s)
        friends.tell_friends(s)
    if c is not None and "pos" in c:
        characters.update(c["id"], pos=c["pos"], facing=c.get("facing", 0.0))
    if c is not None:
        for k in list(vars(s)):
            if k not in SESSION_KEYS:
                delattr(s, k)
        s.left_world = True


LOGIN_OK = 0x4001
LOGIN_REFUSED = 0x4002
CREATE_OK = 0x5001
DELETE_OK = 0x5002
PLAYER_TYPE = 0x20a  # high part of the object id of a player character


def guid(c):
    return (PLAYER_TYPE << 32) | c["id"]


def race_model(race, sex):
    """character_race.tbl: race id -> male model (col. 3) / female one (col. 4)."""
    try:
        rows = {r[0]: r for r in tables.load("character_race")[1]}
        r = rows.get(race) or rows[0]
        return r[4] if sex else r[3]
    except Exception as e:  # noqa: BLE001
        log(f"GS race table not available: {e!r}")
        return 1684


def char_fields(c):
    """Fields of the character object (one u32 per index). As in 1.3 but shifted by one from 32 on:
    3 level, 4 sex, 5 race, 6 model, 33 class, 34..37 skin, hair style, hair colour, face."""
    f = [0] * 0x60
    f[0] = PLAYER_TYPE
    f[3] = c.get("level", 1)
    f[4] = c.get("sex", 0)
    f[5] = c.get("race", 0)
    f[6] = race_model(f[5], f[4])
    f[33] = c.get("kind", 1)
    # experience: without it the bar in the character selection is drawn full
    f[combat.XP], f[combat.XP_NEXT] = c.get("xp", 0), combat.xp_next(f[3])
    looks = (list(c.get("looks", [])) + [0] * 5)[:5]
    f[34:38] = looks[:4]
    f[79] = looks[4]  # fifth value of the look (to be checked)
    return f


# record of list 0x4c after the u64 id (read by libGame 0x2f02a4): name string, then 43 u32.
# Each entry is the field index; "obj" = value stored outside the fields, "pos" = position (3 floats),
# None = read and dropped, "flag" = bit 0 clears field 38.
LIST_LAYOUT = (4, 3, 5, 33, 6, 34, 35, 36, 37, 79, "obj", "pos", 57, 58, 38, None, 39, 40, 41, 42, 43, 44,
               None, None, None, None, 45, 46, 48, 50, 51, 52, 53, 54, 25, 26, 27, 28, 59, "flag", 80)


def char_record(c):
    f = char_fields(c)
    for k, v in equipment.look_fields(c).items():    # worn items, for the preview model
        f[k] = v
    out = struct.pack("<Q", guid(c)) + pstr(c["name"])
    for k in LIST_LAYOUT:
        if k == "pos":
            out += struct.pack("<3f", *c.get("pos", (0.0, 0.0, 0.0)))
        elif isinstance(k, int):
            out += struct.pack("<I", f[k])
        else:
            out += struct.pack("<I", 0)
    return out


RUN = 6.0          # m/s of a hero on foot


def fbits(x):
    return struct.unpack("<I", struct.pack("<f", x))[0]


def hero_fields(c):
    """Fields of the hero in game: those of the list plus life, mana and speed (indices as in 1.3,
    to be checked in 4.2.5: 7/8 life, 10/11 mana, 19..22 speed as floats)."""
    f = char_fields(c)
    f[7] = f[8] = stats.max_hp(c)
    f[10], f[11] = min(c.get("mp", power.start_value(c)), power.max_of(c)), power.max_of(c)
    f[19], f[20], f[21], f[22] = fbits(RUN), fbits(0.0), fbits(RUN), fbits(0.0)
    f[combat.XP], f[combat.XP_NEXT] = c.get("xp", 0), combat.xp_next(f[3])
    f[loot.MONEY] = c.get("money", 0)
    for k, v in list(currency.hero_fields(c).items()) + list(crafting.fields(c).items()) + list(arena.honor_fields(c).items()) + list(exhaustion.fields(c).items()) + list(power.fields(c).items()):
        f[k] = v
    for k, v in equipment.look_fields(c).items():
        f[k] = v
    return f


# the 23 fields read by the hero's virtual method +0x350 (libGame 0x2f1110), in this order
HERO_EXTRA = (38, 39, 40, 41, 42, 43, 44, 45, 46, 25, 26, 48, 27, 28, 50, 29, 30, 51, 52, 53, 54, 56, 55)


# 0x2c8e5c: 72 u32 of stats and 3 lists (u32 n + n u32, empty here, near the end): 75 u32.
# With only 72 the client took the bag size (12) as a list length and skipped the bag block.
STATS_LEN = 75 * 4


def hero_data(c):
    """Hero data for 0x94 (object creation), read by libGame 0x2c9b10:
    0x2f0a90 -> 0x2f0d20 -> 0x2c6cb0 position: u32 map, u64, 6 floats (position, direction), u32;
    31 u32 (fields 1..31; 19 and 20 floats); u8, u8, u8, u32, u32 count + entries (0);
    name string, guild string, u32; 61 u32 (fields 32..92); 23 u32 (HERO_EXTRA); u32 state (0);
    u32 compared with field 6 (model); then 0x2c8e5c: STATS_LEN bytes of statistics (72 u32, plus 3 lists u32 n + n u32);
    bag (0x2c9e04): 8 u32 + u32 number of items; u32 number of quests; u32; 8 u8."""
    f = hero_fields(c)
    d = unit_block(c, f, f[6])
    d += stats.packet(c) + bytes(STATS_LEN - stats.N * 4)   # Attributes tab, then 3 empty lists
    d += items.bag_block(c)
    d += quests.hero_block(c) + struct.pack("<I", 0) + bytes(8)
    return d


def unit_data(s, team=0):
    """The hero of `s` as the other players receive it (0x94): the first part of hero_data (libGame
    0x2f0a90), with its life, speed and look of the moment and without the private fields."""
    c, cb = s.hero, fight(s)
    f = hero_fields(c)
    own_look = f[6]
    f[6] = cb.auras.morph() or own_look
    f[7], f[8] = max(cb.hp, 0), cb.max_hp
    f[mounts.SPEED_FIELD] = fbits(mounts.of(s).bonus_speed() / 100)
    f = [v if i in players.PUBLIC else 0 for i, v in enumerate(f)]
    return unit_block(c, f, own_look, team)


def unit_block(c, f, own_look, team=0):
    x, y, z = c.get("pos", (0.0, 0.0, 0.0))
    o = c.get("facing", 0.0)
    d = struct.pack("<IQ6fI", c.get("map", 1), 0, x, y, z, math.sin(o), 0.0, -math.cos(o), 0)
    d += struct.pack("<31I", *f[1:32])
    d += bytes(3) + struct.pack("<II", team, 0)          # team: not 0 = a rival (pvp.py)
    d += pstr(c["name"]) + guild.tag(c)
    d += struct.pack("<61I", *f[32:93])
    d += struct.pack("<23I", *(f[i] for i in HERO_EXTRA))
    return d + struct.pack("<II", 0, own_look)


@handler(0x18)  # u16 (0x17): protocol version? it arrives right before the login, no answer
def on_hello(s, p):
    pass


@handler(0x04)  # login: uid string, token string, device id string, ..., account name, version
def on_login(s, p):
    r = Reader(p)
    uid, s.token = r.str(), r.str()
    if not accounts.valid_token(uid, s.token):     # not the token given with the password: somebody else's uid
        log(f"GS login uid={uid}: wrong token, refused")
        s.send(0x05, struct.pack("<II", LOGIN_REFUSED, 0))
        return
    s.uid = uid
    log(f"GS login uid={s.uid}")
    # 0x05 (libGame 0x54c350): u32 result (0x4001 = ok), u32 level (stored in a global)
    s.send(0x05, struct.pack("<II", LOGIN_OK, 0))


@handler(0x2c)  # after the login, empty: the revive prices
def on_2c(s, p):
    revive.send_prices(s)


@handler(0x2a)
def on_rune_service(s, p):
    """C->S 0x2a u32 kind: something paid with runes (2 = "Revive here for N rune(s)!")."""
    kind = struct.unpack_from("<I", p)[0] if len(p) >= 4 else 0
    if kind == 2 and getattr(s, "hero", None) is not None and arena.match_of(s) is None:
        revive.on_revive(s, fight(s), True)
    else:
        log(f"GS rune service {kind}: not handled")


@handler(0x32)  # after the login, no data -> 0x33 (libGame 0x56416c): u32
def on_32(s, p):
    s.send(0x33, struct.pack("<I", 0))


@handler(0x4b)  # character list
def on_char_list(s, p):
    chars = characters.of_account(s.uid)
    log(f"GS character list of {s.uid}: {len(chars)}")
    # 0x4c (libGame 0x54c8a4): u32 count + records (u64 id + data read by 0x2f02a4);
    # then (if a global flag is set) u32 n + n x u64; then u32 m + m x u64 (marked characters)
    s.send(0x4c, struct.pack("<I", len(chars)) + b"".join(char_record(c) for c in chars)
           + struct.pack("<II", 0, 0))


@handler(0x5c)  # name check on page 4/4: name string + 8 bytes
def on_check_name(s, p):
    name = Reader(p).str()
    free = not characters.name_taken(name)
    log(f"GS name check {name!r}: {'free' if free else 'already used'}")
    # 0x5d (libGame 0x54dde0): u8 (1 = free, 0 = already used -> error 0x5004), name string
    s.send(0x5d, struct.pack("<B", 1 if free else 0) + pstr(name))


NAME_MAX = 32
CLASSES = {r[0] for r in tables.load("character_class")[1]}
RACES = {r[0] for r in tables.load("character_race")[1]}


@handler(0x47)  # character creation (libGame 0x54a850, called by 0x3ff9bc)
def on_create(s, p):
    """name string, u8 class, u8 sex, u16 race (character_race: 0, 1, 2, 3, 7), 5 u8 of look
    (skin, hair style, hair colour, face, ...)."""
    r = Reader(p)
    name = r.str()
    kind, sex, race = r.u8(), r.u8(), r.u16()
    looks = [r.u8() for _ in range(5)]
    log(f"GS character creation {name!r}: class={kind} sex={sex} race={race} look={looks}")
    if not 0 < len(name) <= NAME_MAX or not all(ch.isalnum() or ch in " '-_." for ch in name) or name != name.strip() \
            or kind not in CLASSES or race not in RACES or sex > 1 \
            or len(characters.of_account(s.uid)) >= characters.MAX_PER_ACCOUNT:
        log("GS creation refused")
        s.send(0x48, struct.pack("<I", 0x5004))
        return
    if characters.name_taken(name):
        log("GS name already used")
        s.send(0x48, struct.pack("<I", 0x5004))
        return
    if not starter.allowed(kind, characters.of_account(s.uid)):
        log("GS creation refused: a Flame Knight needs another character of level 70")
        s.send(0x48, struct.pack("<I", 0x5012))
        return
    c = characters.create(s.uid, name, kind=kind, sex=sex, race=race, looks=looks, **starter.place(race, kind),
                          **starter.outfit(kind))
    log(f"GS created character {name!r} id={c['id']}")
    s.send(0x48, struct.pack("<I", CREATE_OK))


@handler(0x49)  # Delete on the character list, after "are you sure": u64 id, name string
def on_delete(s, p):
    """-> 0x4a (libGame 0x54dc34) u32 result, u32: with DELETE_OK the client asks for the list again. (0x5013 and some
    seconds is "wait before deleting": nobody has to wait here)."""
    cid = Reader(p).u64() & 0xffffffff
    if not any(c["id"] == cid for c in characters.of_account(s.uid)):
        log(f"GS delete character: {cid} is not of this account")
        s.send(0x4a, struct.pack("<II", 0x5004, 0))
        return
    old = chat.ONLINE.get(cid)
    if old is not None:                        # still in the world from another client
        leave_world(old)
        old.w.close()
    if cid in group.GROUPS:
        group.GROUPS[cid].remove(cid)
    c = characters.delete(s.uid, cid)
    g = guild.of_id(cid)
    if g is not None:
        guild.prune(g)
    log(f"GS deleted character {c['name']!r} id={cid}, level {c.get('level', 1)}")
    s.send(0x4a, struct.pack("<II", DELETE_OK, 1))


@handler(0x43)  # PLAY: u64 id of the chosen character
def on_char_login(s, p):
    cid = Reader(p).u64() & 0xffffffff
    c = next((c for c in characters.of_account(s.uid) if c["id"] == cid), None)
    if c is None:
        log(f"GS character login: {cid} not found")
        s.send(0x44, struct.pack("<I", 0x4002))
        return
    old = chat.ONLINE.get(cid)
    if old is not None and old is not s:       # the same character from another client: the old one leaves
        log(f"GS {c['name']!r} enters from another client: the first one is disconnected")
        leave_world(old)
        old.w.close()
        c = next(c for c in characters.of_account(s.uid) if c["id"] == cid)      # as just saved
    s.left_world = False
    s.hero = c
    if "pos" not in c:                         # made before the starting places (starter.py) and never moved
        c.update(starter.place(c.get("race", 0)))
    arena.go_back(c)               # the server stopped during a match
    s.hero_guid = guid(c)
    instances.outside(c)
    c["map"] = instances.place(s, c.get("map", 1))
    m, (x, y, z) = c.get("map", 1), c.get("pos", (0.0, 0.0, 0.0))
    log(f"GS character login {c['name']!r} id={cid} map={m} pos={x:.1f},{y:.1f},{z:.1f}")
    # 0x44 (libGame 0x54cb68): u32 result (0x4001 ok, 0x4008 queue), u64 id, u16 map, 3 floats position,
    # string (stored in the hero's object at +0x1f8: the name)
    s.send(0x44, struct.pack("<IQH3f", LOGIN_OK, guid(c), m, x, y, z) + pstr(c["name"]))
    # 0x4d (libGame 0x54d818): load the map: u64 id, u16 map, 3 floats position
    s.send(0x4d, struct.pack("<QH3f", guid(c), m, x, y, z))


@handler(0x06)  # Options > Main Menu: u64 hero (libGame 0x54a2f4, sent by the menu at 0x6be74c)
def on_main_menu(s, p):
    """The hero leaves the world and the client goes back to the account screen: 0x07 (libGame
    0x54db30, no data) runs the return to the main menu; the client then logs in again from scratch."""
    log(f"GS Main Menu: {getattr(s, 'hero', {}).get('name')!r} leaves the world")
    leave_world(s)
    s.send(0x07)


@handler(0x45)  # Options > Character List: u64 hero (libGame 0x54a430, sent by the menu at 0x6be5c4)
def on_char_logout(s, p):
    """The hero leaves the world on the same connection: 0x46 (libGame 0x54daf8, no data) brings the
    client back to the character select screen, which then asks for the list again (0x4b)."""
    log(f"GS Character List: {getattr(s, 'hero', {}).get('name')!r} leaves the world")
    leave_world(s)
    s.send(0x46)


@handler(0x26)  # u64 hero: a window with the rune counter opened (libGame 0x5762e8, from 0x5b7738)
def on_rune_count(s, p):
    if getattr(s, "hero", None) is not None:
        currency.send_runes(s)


@handler(0x4e)  # map loaded: u16 map, u32, u32 (client time?)
def on_load_map_finish(s, p):
    c = getattr(s, "hero", None)
    if c is None:
        return
    pending = getattr(s, "teleport_then", None)
    if pending is not None and pending[0]:      # moved on the same map: only the new surroundings
        teleport.on_loaded(s)
        refresh_view(s)
        players.update(s)
        return
    log(f"GS map loaded, sending the hero {c['name']!r}")
    s.landed = time.monotonic()
    # 0x94 (libGame 0x5546d0): u64 id + object data; for the hero the client uses the object created with 0x44
    items.settle(c)
    s.send(0x94, struct.pack("<Q", guid(c)) + hero_data(c))
    items.send_bag(s, c)
    s.send(0x246, skills.spell_init(c))
    fight(s).cooldowns.show()          # also starts the monsters' watch (chase.py)
    log(f"GS abilities: {[skills.name(x) for x in skills.bar(c)]}")
    # again when the game interface is ready (the first one may arrive before the HUD)
    asyncio.get_running_loop().call_later(6, lambda: s.send(0x246, skills.spell_init(c)))
    pets.of(s).dismiss("load screen", gone=True)
    s.creatures = {}
    s.objects = set()
    refresh_view(s)
    first = chat.ONLINE.get(c["id"]) is not s
    chat.join(s)
    players.enter(s)
    group.on_enter(s)
    friends.send_lists(s)
    if first:
        visits.enter(s)
        friends.tell_friends(s)
        asyncio.get_running_loop().call_later(8, in_world(lambda s, p: friends.on_enter(s)), s, b"")
        daily.on_enter(s)
        achievements.on_enter(s)
    wildmounts.start(s)
    life.start()
    dungeon.on_loaded(s)
    if mail.mailbox(c["id"]):    # the head mail icon: lit while a letter is unread
        asyncio.get_running_loop().call_later(7, lambda: mail.of(s).send_list(8))
    teleport.on_loaded(s)      # after a teleport to another map
    asyncio.get_running_loop().call_later(
        7, lambda: getattr(s, "hero", None) and quests.of(s).sync_objects(reset=True))
    asyncio.get_running_loop().call_later(7, lambda: guildspells.refresh(s))
    if guild.of(s) is not None:   # until the client knows its guild, the guild's page of the chat stays shut
        asyncio.get_running_loop().call_later(7, in_world(guild.on_ask), s, b"")
    if usable.saved_buffs(c):     # scrolls and blessings still running (icons once the HUD is up)
        asyncio.get_running_loop().call_later(7, lambda: usable.restore(s, fight(s)))
    cf = crafting.fields(c)       # the profession page reads them only from updates
    if cf:
        asyncio.get_running_loop().call_later(7, lambda: s.send(0x9e, combat.value_update(s.hero_guid, cf)))
    if os.environ.get("OAC_TEST_FIGHT") == "1":       # tests: go to the nearest monster and fight it
        asyncio.get_running_loop().call_later(12, lambda: test_fight(s))
    if os.environ.get("OAC_TEST_TALK"):              # tests: talk to the NPC of this entry (quest dialog)
        asyncio.get_running_loop().call_later(12, lambda: test_talk(s, int(os.environ["OAC_TEST_TALK"])))
    probe = os.environ.get("OAC_TEST_FIELDS")          # tests: "lo-hi" hero fields = 1000 + index
    if probe:
        lo, hi = map(int, probe.split("-")[:2])
        mul = int(os.environ.get("OAC_TEST_FIELDS_MUL", "0"))   # i * mul instead of 1000 + i
        f = {i: (i * mul if mul else 1000 + i) for i in range(lo, hi + 1) if i != 59}
        asyncio.get_running_loop().call_later(8, lambda: s.send(0x9e, combat.value_update(s.hero_guid, f)))


def test_fight(s):
    c = s.hero
    x, _, z = c["pos"]
    foes = [cr for cr in getattr(s, "creatures", {}).values() if not cr.friendly and not cr.dead]
    if not foes:
        log("GS test fight: no monster in view")
        return
    cr = min(foes, key=lambda cr: (cr.pos[0] - x) ** 2 + (cr.pos[2] - z) ** 2)
    log(f"GS test fight: {cr.guid:#x} entry {cr.entry} level {cr.level} damage {cr.dmg}")
    cb = fight(s)

    def go():
        cb.provoke(cr)
        cb.start_auto(cr.guid)
        spell = int(os.environ.get("OAC_TEST_CAST", "0"))     # tests: cast it now, again 1 s later
        if spell:                                              # (cooldown), and after 20 s
            for t in (2, 3, 22):
                asyncio.get_running_loop().call_later(t, lambda: cb.cast(spell, cr.guid))
    teleport.go(s, c.get("map", 1), (cr.pos[0] + 1.0, cr.pos[1], cr.pos[2]), go)


def test_talk(s, entry):
    npc = next((cr for cr in getattr(s, "creatures", {}).values() if cr.entry == entry), None)
    if npc is None:
        log(f"GS test talk: NPC {entry} not in view")
        return
    qs = quests.of(s)
    qs.on_talk(npc, log)
    if os.environ.get("OAC_TEST_FINISH") == "1":     # tests: 25 s later the quests are done, talk again
        def finish():
            for q in list(qs.active()):
                for o in quests.objectives(int(q)):
                    if o.kills:
                        qs.active()[q][o.i] = o.kills
                    if o.item:
                        items.give(s, o.item, o.items)
            qs.on_talk(npc, log)
        asyncio.get_running_loop().call_later(25, finish)


def refresh_view(s):
    """Sends (0x94) the creatures that came within the hero's sight; the ones left far behind go (0x9c)."""
    c = getattr(s, "hero", None)
    if c is None or not hasattr(s, "creatures"):
        return
    new = [cr for cr in world.creatures_near(c.get("map", 1), tuple(c.get("pos", (0, 0, 0))), players.SEE,
                                             dungeon.legend_here(c))
           if cr.guid not in s.creatures and not cr.dead]
    for cr in new:
        s.creatures[cr.guid] = cr
        s.send(0x94, struct.pack("<Q", cr.guid) + cr.data(), quiet=True)
    x, _, z = c.get("pos", (0, 0, 0))
    far = [cr for cr in s.creatures.values() if (cr.pos[0] - x) ** 2 + (cr.pos[2] - z) ** 2 > players.LOSE ** 2
           and not cr.dead and not getattr(cr, "wild", False)]
    for cr in far:
        del s.creatures[cr.guid]
        s.send(players.OUT_OF_SIGHT, struct.pack("<Q", cr.guid), quiet=True, relay=False)
    if new:
        log(f"GS creatures sent: {len(new)} (total {len(s.creatures)})")
    if not hasattr(s, "objects"):
        s.objects = set()
    objs = [o for o in objects.near(c.get("map", 1), tuple(c.get("pos", (0, 0, 0))), players.SEE)
            if o.guid not in s.objects]
    for o in objs:
        s.objects.add(o.guid)
        s.send(0x94, struct.pack("<Q", o.guid) + o.data(), quiet=True)
    if objs:
        log(f"GS objects sent: {len(objs)} (total {len(s.objects)})")
        quests.of(s).show_objects(objs)


def on_move(s, p, moving, op=0x223):
    """0x223 movement (45 bytes) / 0x224 stopped (29 bytes): u64 id, float x, y, z, float angle, u32, u8
    (1 moving), then in 0x223 another 16 bytes (direction/speed, to be decoded)."""
    c = getattr(s, "hero", None)
    if c is None or len(p) < 24 or struct.unpack_from("<Q", p)[0] != s.hero_guid:
        return
    if teleport.leaving(s):       # sent before the client knew: it would put the hero at the old place of the new map
        return
    x, y, z, o = struct.unpack_from("<4f", p, 8)
    if all(math.isfinite(v) for v in (x, y, z, o)):
        c["pos"], c["facing"] = [x, y, z], o
        # the search goes through the whole map: once every 1.5 m or second is enough
        seen, now = getattr(s, "view_from", None), time.monotonic()
        if seen is None or now - seen[2] > 1 or (x - seen[0]) ** 2 + (z - seen[1]) ** 2 > 1.5 ** 2:
            s.view_from = (x, z, now)
            refresh_view(s)
            quests.of(s).on_place()
        players.on_move(s, op, p)
        players.update(s)
        if getattr(s, "crafting", None):
            s.crafting.on_move()
        if getattr(s, "usable", None):
            s.usable.on_move()
        if getattr(s, "combat", None):
            s.combat.on_move()
        teleport.on_move(s)
        if battlefield.battle_of(s) is not None:
            battlefield.battle_of(s).on_move(s)
        mounts.of(s).on_move()
        if op == falls.LANDING:
            falls.on_land(s, p)
        if not moving:
            characters.update(c["id"], pos=c["pos"], facing=o)


@handler(0x223)
def on_move_start(s, p):
    on_move(s, p, True)


@handler(0x224)
def on_move_stop(s, p):
    on_move(s, p, False, 0x224)


# movement variants seen in the logs (same start: u64 id, 4 floats); 0x22a and 0x226 after a jump
def _move(op):
    @handler(op)
    def on_move_other(s, p):
        on_move(s, p, True, op)


for _op in (0x226, 0x227, 0x228, 0x229, 0x22a, 0x22b, 0x22c):
    _move(_op)


TLS_CTX = None


async def wait_first_byte(sock):
    """Looks at the first byte without consuming it: 0x16 = the client is opening a TLS connection."""
    loop = asyncio.get_running_loop()
    fut = loop.create_future()
    loop.add_reader(sock.fileno(), lambda: fut.done() or fut.set_result(None))
    try:
        await asyncio.wait_for(fut, 30)
    finally:
        loop.remove_reader(sock.fileno())
    return sock.recv(1, socket.MSG_PEEK)


async def on_socket(sock):
    loop = asyncio.get_running_loop()
    peer = sock.getpeername()
    try:
        first = await wait_first_byte(sock)
    except Exception as e:  # noqa: BLE001
        log(f"GS {peer}: no data ({e!r})")
        sock.close()
        return
    tls = first == b"\x16"
    log(f"GS connection from {peer}, first byte {first.hex()} ({'TLS' if tls else 'plain'})")
    reader = asyncio.StreamReader()
    proto = asyncio.StreamReaderProtocol(reader)
    try:
        transport, _ = await loop.connect_accepted_socket(lambda: proto, sock, ssl=TLS_CTX if tls else None)
    except Exception as e:  # noqa: BLE001
        log(f"GS {peer}: TLS handshake failed ({e!r})")
        sock.close()
        return
    writer = asyncio.StreamWriter(transport, proto, reader, loop)
    s = Session(reader, writer)
    try:
        await s.run()
    finally:
        s.w.close()


SESSIONS = set()


async def accept_loop(lsock):
    loop = asyncio.get_running_loop()
    while True:
        try:
            sock, addr = await loop.sock_accept(lsock)
        except OSError as e:                # too many open files...: the others go on playing
            log(f"GS accept: {e!r}")
            await asyncio.sleep(1)
            continue
        sock.setblocking(False)
        ip = addr[0]
        if not guard.enter(ip):
            sock.close()
            continue
        # strong reference: the loop keeps tasks only weakly, and StreamReaderProtocol holds its
        # reader by weakref, so a session waiting for data could be garbage-collected (seen with
        # Python 3.12: "Task was destroyed but it is pending!", the client gets disconnected)
        t = asyncio.ensure_future(on_socket(sock))
        SESSIONS.add(t)
        t.add_done_callback(SESSIONS.discard)
        t.add_done_callback(lambda _t, ip=ip: guard.leave(ip))


async def run_seasons():
    """The ends of the League season and of the tournament week, also with nobody online."""
    while True:
        for m in (league, tournament, guildspells, guildrivals, events, exhaustion, arcade, instances):
            try:
                m.settle()
            except Exception as e:                  # one must not stop the other
                log(f"{m.__name__}: {e!r}")
        await asyncio.sleep(60)


class _Server:
    def __init__(self, lsocks):
        self.lsocks = lsocks

    async def serve_forever(self):
        await asyncio.gather(auction.run(), run_seasons(), achievements.run(), *(accept_loop(x) for x in self.lsocks))


async def start_gs(port=GS_PORT):
    global TLS_CTX
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(CERT, KEY)
    ctx.minimum_version = ssl.TLSVersion.TLSv1
    try:
        ctx.set_ciphers("DEFAULT:@SECLEVEL=0")
    except ssl.SSLError:
        pass
    TLS_CTX = ctx
    lsocks = []
    for addr in LISTEN:
        lsock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        lsock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        lsock.bind((addr, port))
        lsock.listen(128)
        lsock.setblocking(False)
        lsocks.append(lsock)
    log(f"game server listening on {', '.join(LISTEN)}:{port}")
    return _Server(lsocks)


@handler(0x138)
def on_select_target(s, p):
    """C->S 0x138: u64 guid of the creature tapped (target)."""
    s.target = struct.unpack_from("<Q", p)[0] if len(p) >= 8 else 0
    if not s.target:
        fight(s).deselect()
        return
    if s.target >> 32 == quests.OBJECT_TYPE:
        ob = objects.get(s.target, s.hero.get("map", 1))
        if ob is None or not ob.datum:              # the others are touched with a spell: on_cast
            quests.of(s).use_object(s.target)
        return
    cr = getattr(s, "creatures", {}).get(s.target)
    if cr is not None and cr.dead:
        if s.target in loot.of(s).corpses:
            loot.of(s).open(s.target)
        return
    if cr is not None and cr.friendly:
        quests.of(s).on_talk(cr, log)
        return
    if fight(s).creature(s.target) is not None:
        fight(s).select(s.target)


@handler(0x139)
def on_attack_stop(s, p):
    """C->S 0x139 (0x54edec): u32 0, the automatic attack ends; also our key "Clear target"."""
    if getattr(s, "hero", None) is not None:
        fight(s).select(0)


def fight(s):
    if getattr(s, "combat", None) is None:
        s.combat = combat.Combat(s)
    s.hero_guid = guid(s.hero)
    return s.combat


@handler(0x443)
def on_quest_status(s, p):
    if getattr(s, "hero", None) is None or len(p) < 8:
        return
    quests.of(s).on_status(struct.unpack_from("<Q", p)[0])


@handler(0x444)
def on_quest_get(s, p):
    """C->S 0x444 u64 npc: sent by the client after Accept and after Complete (next quest)."""
    if getattr(s, "hero", None) is not None and len(p) >= 8:
        quests.of(s).on_get_quests(struct.unpack_from("<Q", p)[0])


@handler(0x446)
def on_quest_accept(s, p):
    if getattr(s, "hero", None) is None or len(p) < 12:
        return
    npc, q = struct.unpack_from("<QI", p)
    quests.of(s).on_accept(npc, q, log)


@handler(0x447)
def on_quest_finish(s, p):
    """C->S 0x447 (0x2f61b0): u64 npc, u32 quest, u32 chosen reward (Complete button)."""
    if getattr(s, "hero", None) is None or len(p) < 12:
        return
    npc, q = struct.unpack_from("<QI", p)
    choice = struct.unpack_from("<I", p, 12)[0] if len(p) >= 16 else None
    quests.of(s).on_finish(npc, q, choice, fight(s).give_xp, log)


@handler(0x448)
def on_quest_drop(s, p):
    """C->S 0x448: u32, u32 (log position and quest) - the Drop button of the quest log."""
    if getattr(s, "hero", None) is not None and len(p) >= 8:
        quests.of(s).on_drop(*struct.unpack_from("<II", p), log)


@handler(0x442)
def on_quest_talk(s, p):
    """C->S 0x442: u64 npc, u32: the dialog opens (nothing to answer), or a letter with a quest is touched."""
    if getattr(s, "hero", None) is not None and len(p) >= 8 and p[4] == quests.OBJECT_TYPE:
        quests.of(s).on_read(struct.unpack_from("<Q", p)[0], first=True)


@handler(0x22f)
def on_travel_ask(s, p):
    if getattr(s, "hero", None) is not None and len(p) >= 8:
        teleport.on_ask(s, *struct.unpack_from("<II", p))


@handler(0x231)
def on_travel_go(s, p):
    if getattr(s, "hero", None) is not None and len(p) >= 8:
        teleport.on_confirm(s, *struct.unpack_from("<II", p))


@handler(0x242)
def on_bar_button(s, p):
    """C->S 0x242: u32 button, u32 spell, u8, u16 (a spell or an item dragged on a bar)."""
    if getattr(s, "hero", None) is None or len(p) < 8:
        return
    button, spell = struct.unpack_from("<II", p)
    item, extra = struct.unpack_from("<BH", p, 8) if len(p) >= 11 else (0, 0)
    if skills.set_button(s.hero, button, spell, item, extra):
        what = f"item {spell}" if item else skills.name(spell) if spell else "-"
        log(f"GS bar: {'button' if button < 6 else 'shortcut'} {button + 1 if button < 6 else button - 5} = {what}")


@handler(0x29b)
def on_learn_mastery(s, p):
    """C->S 0x29b u32 tree: "Learn" on the Mastery page of the talents."""
    if getattr(s, "hero", None) is not None and len(p) >= 4:
        talents.on_learn_mastery(s, struct.unpack_from("<I", p)[0])


@handler(0x293)
def on_learn_talents(s, p):
    """C->S 0x293 u32 n + n u32: talents chosen on the Talents page, then "Learn"."""
    if getattr(s, "hero", None) is None or len(p) < 4:
        return
    n = struct.unpack_from("<I", p)[0]
    for up in struct.unpack_from(f"<{min(n, (len(p) - 4) // 4)}I", p, 4):
        talents.on_learn(s, up)


@handler(0x29d)
def on_reset_talents(s, p):
    """C->S 0x29d (empty): "Reset for 0 Gold" on the talents page."""
    if getattr(s, "hero", None) is not None:
        talents.on_reset(s)


@handler(0x247)
def on_cast(s, p):
    """C->S 0x247: u32 ability, u64 target."""
    if getattr(s, "hero", None) is None or len(p) < 12:
        return
    spell, tgt = struct.unpack_from("<IQ", p)
    log(f"GS cast {skills.name(spell)} ({spell}) on {tgt:#x}")
    if battlefield.battle_of(s) is not None:
        if tgt >> 32 == quests.OBJECT_TYPE:
            battlefield.battle_of(s).on_use(s, tgt)
            return
        battlefield.battle_of(s).stop_use(s)        # another spell: the flag is no longer being taken
    if summons.on_cast(s, spell, tgt):
        return
    if tgt >> 32 == quests.OBJECT_TYPE:
        touch(s, spell, tgt)
        return
    if spell not in (skills.AUTO_ATTACK, skills.SWITCH_TARGET):
        quests.of(s).on_spell(spell)
    if mounts.of(s).on_cast(spell) or pets.of(s).on_cast(spell) or crafting.of(s).on_cast(spell):
        return
    if itemfx.on_cast(s, spell):
        return
    mounts.of(s).dismount("spell cast")
    fight(s).cast(spell, tgt)


def touch(s, spell, guid):
    """A ground object touched with its spell: the cast bar first, if a quest has a use for it."""
    q, ob = quests.of(s), objects.get(guid, s.hero.get("map", 1))
    if ob is None or not q.can_use(ob):
        fight(s).refuse(spell, castfx.CANNOT_USE, f"object {guid & 0xffffffff:#x}: nothing to do with it")
        return
    fight(s).stop_auto()
    fight(s).work(spell, ob, lambda: q.use_object(guid))


@handler(0x50c)
def on_tutorial_step(s, p):
    """C->S 0x50c (0x59afe0): u32 tutorial step, u8 done. Saved for the next login."""
    c = getattr(s, "hero", None)
    if c is None or len(p) < 5:
        return
    step, done = struct.unpack_from("<IB", p)
    steps = set(c.get("tutorial", []))
    steps.add(step) if done else steps.discard(step)
    c["tutorial"] = sorted(steps)
    characters.update(c["id"], tutorial=c["tutorial"])
    log(f"GS tutorial step {step} {'done' if done else 'cancelled'}")


@handler(0x30d)
def on_storage_box(s, p):
    """C->S 0x30d: u64 storage box (object of kind 9), opened with a tap."""
    if getattr(s, "hero", None) is not None and len(p) >= 8:
        storage.open_box(s, struct.unpack_from("<Q", p)[0])


@handler(0x301)
def on_loot_item(s, p):
    """C->S 0x301: u64 corpse, u32 position (0xffffffff = money / take all)."""
    if getattr(s, "hero", None) is None or len(p) < 12:
        return
    corpse, idx = struct.unpack_from("<QI", p)
    fight(s)
    loot.of(s).take(corpse, idx)


@handler(0x300)
def on_loot_opened(s, p):
    """C->S 0x300: u64 corpse, u8 1 - the client shows the loot window (no answer needed)."""


def gear(s):
    if getattr(s, "equipment", None) is None:
        s.equipment = equipment.Equipment(s, lambda: on_gear_change(s))
    return s.equipment


def on_gear_change(s):
    """New look (0x315) for the hero and the Character window, most life and mana with the new attributes."""
    import gearfx
    gearfx.on_gear(s)
    fight(s).on_stats_changed()
    s.send(0x315, equipment.look_packet(s.hero_guid, hero_fields(s.hero), HERO_EXTRA))


@handler(0x313)
def on_item_swap(s, p):
    """C->S 0x313: u32 position, u32 new position (drag and drop)."""
    if getattr(s, "hero", None) is None or len(p) < 8:
        return
    gear(s).on_swap(*struct.unpack_from("<II", p))


@handler(0x319)
def on_item_equip(s, p):
    """C->S 0x319: u32 position, u64 item, u8 1, u32 target position (-1 = any)."""
    if getattr(s, "hero", None) is None or len(p) < 17:
        return
    src, item, flag, target = struct.unpack_from("<IQBI", p)
    gear(s).on_equip(src, item, flag, target)


@handler(0x325)
def on_merchant(s, p):
    """C->S 0x325 (0x592ef0): u64 npc. Sent by the interact code (0x2d4264) for an NPC whose
    creature proto has flag 0x100 (+0x658): answer with the goods list."""
    cr = getattr(s, "creatures", {}).get(struct.unpack_from("<Q", p)[0]) if len(p) >= 8 else None
    if cr is not None and merchants.is_merchant(cr.entry):
        merchants.of(s).open(cr.entry)


@handler(0x326)
def on_buy(s, p):
    """C->S 0x326: u64 npc, u32 0, u32 position in the tab, u32 entry, u32 quantity."""
    if getattr(s, "hero", None) is None or len(p) < 24:
        return
    npc, _, pos, entry, n = struct.unpack_from("<QIIII", p)
    merchants.of(s).on_buy(npc, pos, entry, n)


@handler(0x32d)
def on_nick_shop(s, p):
    """C->S 0x32d: 5 u32, a purchase from the old web shop. The launcher sends it empty when the game opens it."""
    if getattr(s, "hero", None) is not None:
        merchants.of(s).open(merchants.RUNE_SHOP)


def _lottery(op):
    @handler(op)
    def on_lottery(s, p):
        if getattr(s, "hero", None) is not None:
            lottery.of(s).on_packet(op, p)


for _op in lottery.REQUESTS:
    _lottery(_op)


@handler(0x328)
def on_sell(s, p):
    """C->S 0x328: u64 npc, u32 bag position, u64 item."""
    if getattr(s, "hero", None) is None or len(p) < 20:
        return
    merchants.of(s).on_sell(*struct.unpack_from("<QIQ", p))


@handler(0x15)
def on_heartbeat(s, p):
    """C->S 0x15: u64 the client's clock (ms), every few seconds. S->C 0x16 (0x5717f4) gives it back: the client measures
    the delay to the server from it, for the dot next to the hero's portrait."""
    if len(p) >= 8:
        s.send(0x16, p[:8], quiet=True, relay=False)


@handler(0x525)
def on_hide_helmet(s, p):
    """C->S 0x525 (0x5967f8): u32 1, u8 hide (Options > Game Settings > Hide Helmet)."""
    if getattr(s, "hero", None) is None or len(p) < 5:
        return
    s.hero["hide_helmet"] = bool(p[4])
    characters.update(s.hero["id"], hide_helmet=s.hero["hide_helmet"])
    log(f"GS helmet {'hidden' if p[4] else 'shown'}")
    s.send(0x315, equipment.look_packet(s.hero_guid, hero_fields(s.hero), HERO_EXTRA))


@handler(0x2b5)
def on_cancel_aura(s, p):
    """C->S 0x2b5 (0x59a400): u32 spell, the Cancel button in the window of the buffs."""
    if getattr(s, "hero", None) is not None and len(p) >= 4:
        fight(s).auras.cancel(struct.unpack_from("<I", p)[0])


@handler(0x318)
def on_discard(s, p):
    """C->S 0x318: u64 item, u32 position, u32 how many ("You are discarding item", after a drag out of the bag)."""
    if getattr(s, "hero", None) is None or len(p) < 16:
        return
    item, slot, n = struct.unpack_from("<QII", p)
    it = next((x for x in items.bag(s.hero) if items.guid(x) == item and x["slot"] == slot), None)
    if it is None or not n or not items.in_bag(s.hero, slot):
        log(f"GS discard: no item {item:#x} at {slot}")
        return
    log(f"GS discarded: {items.name(it['entry'])} x{min(n, it.get('count', 1))}")
    items.take(s, it, min(n, it.get("count", 1)))


@handler(0x32b)
def on_sort_bag(s, p):
    """C->S 0x32b: u8 1 (sort button of the Bag window)."""
    if getattr(s, "hero", None) is not None:
        items.sort_bag(s)


@handler(0x420)
def on_chat(s, p):
    chat.on_chat(s, p)


def in_world(fn, least=0):
    def run(s, p):
        if getattr(s, "hero", None) is not None and len(p) >= least:
            fn(s, p)
    return run


for _op, _fn, _least in ((0x404, group.on_rule, 4), (0x405, group.on_quality, 4), (0x406, group.on_invite, 6),
                         (0x408, group.on_answer, 1), (0x68c, summons.on_answer, 1), (0x40a, group.on_quit, 0), (0x40d, group.on_kick, 8),
                         (0x40e, group.on_leader, 8), (0x51b, friends.on_open, 0), (0x51f, friends.on_add, 6),
                         (0x520, friends.on_remove, 9), (0x307, loot.on_assign, 20), (0x30a, loot.on_dice, 13),
                         (0x687, trade.on_action, 12), (0x688, trade.on_offer, 36), *guild.HANDLERS, *auction.HANDLERS,
                         *arena.HANDLERS, *duel.HANDLERS, *battlefield.HANDLERS, *league.HANDLERS,
                         *tournament.HANDLERS, *daily.HANDLERS, *guildspells.HANDLERS, *guildrivals.HANDLERS,
                         *achievements.HANDLERS, *report.HANDLERS, *gems.HANDLERS, *arcade.HANDLERS):
    handler(_op)(in_world(_fn, _least))


@handler(0x516)
def on_npc_talk(s, p):
    """C->S 0x516 u64 npc: the speech-bubble button (talk to the targeted NPC)."""
    cr = getattr(s, "creatures", {}).get(struct.unpack_from("<Q", p)[0]) if len(p) >= 8 else None
    if cr is not None:
        quests.of(s).on_meet(cr)
        teleport.on_talk(s, cr)


@handler(0x510)
def on_npc_menu_check(s, p):
    """C->S 0x510 u64 npc (0x597a2c): sent instead of showing a dialog menu that has action options
    (the teleport masters' destinations); the client opens it only on S->C 0x511."""
    cr = getattr(s, "creatures", {}).get(struct.unpack_from("<Q", p)[0]) if len(p) >= 8 else None
    if cr is not None:
        teleport.on_menu_check(s, cr)


@handler(0x518)
def on_npc_script(s, p):
    """C->S 0x518 u64 npc, u32 n, u32 kind, u32 menu: an option of an NPC dialog menu. kind 2: an
    action <link_menu=-1,...,script=n>; kind 1: a link <link_menu=n> to another page that the
    client does not have (menu = the String_Menu page it was on)."""
    if len(p) < 12:
        return
    npc, n = struct.unpack_from("<QI", p)
    kind, page = struct.unpack_from("<II", p, 12) if len(p) >= 20 else (2, 0)
    cr = getattr(s, "creatures", {}).get(npc)
    if cr is None:
        return
    if quests.of(s).on_answer(cr, teleport.answers(teleport.menu_of(cr.entry), n)):
        return
    if kind == 1:
        teleport.on_menu_link(s, cr, n, page)
    else:
        teleport.on_menu_script(s, cr, n)


@handler(0x501)
def on_revive_cemetery(s, p):
    """C->S 0x501 (empty): "Revive from cemetery" in the "You are dead!" window: the hero goes to the
    nearest graveyard of its map (from a dungeon, outside) and stands up there with half of the life (revive after the move:
    like in 1.3, a revive first would be followed by a move-stop with the old position)."""
    cb = fight(s)
    if battlefield.battle_of(s) is not None:
        battlefield.battle_of(s).revive(s)
        return
    if not cb.dead or arena.match_of(s) is not None:
        return
    g = teleport.cemetery(s.hero)
    if g is None:
        cb.revive(0.5)
        return
    log(f"GS revive at graveyard {g[0]}")
    teleport.go(s, g[6], (g[1], g[2], g[3]), lambda: cb.revive(0.5))


@handler(0x513)
def on_break_away(s, p):
    if getattr(s, "hero", None) is not None:
        teleport.break_away(s)


@handler(0xaca)
def on_revive_here(s, p):
    """C->S 0xaca u32 0: "Revive here for N Hero Emblems!"."""
    if getattr(s, "hero", None) is not None and arena.match_of(s) is None:
        revive.on_revive(s, fight(s), False)


@handler(0x310)
def on_confirm_310(s, p):
    """C->S 0x310 u32, u32, u32: buying bag cells (storage.py), also sent by other confirmations."""
    if getattr(s, "hero", None) is None or len(p) < 12:
        return
    a, b, c = struct.unpack_from("<III", p)
    if not storage.on_buy(s, a, b, c):
        log(f"GS 0x310 {a} {b} {c}: not a bag upgrade")


@handler(0x98)
def on_stats(s, p):
    """C->S 0x98: the Attributes tab asks for the statistics (stats.py)."""
    if getattr(s, "hero", None) is not None:
        s.send(0x99, stats.packet(s.hero))


@handler(0x31b)
def on_item_use(s, p):
    """C->S 0x31b: u32 position, u64 item, target (see usable.py)."""
    if getattr(s, "hero", None) is None or len(p) < 12:
        return
    pos, item, target = usable.parse(p)
    if target >> 32 == quests.OBJECT_TYPE:          # as in 1.3: "use" on a ground object
        if battlefield.battle_of(s) is not None:
            battlefield.battle_of(s).on_use(s, target)
            return
        ob = objects.get(target, s.hero.get("map", 1))
        touch(s, ob.datum if ob is not None else 0, target)
        return
    usable.use(s, fight(s), pos, item, target)


@handler(0x323)
def on_item_move(s, p):
    """C->S 0x323: u32 position, u64 item, u32 new position, u32 first free bag cell."""
    if getattr(s, "hero", None) is None or len(p) < 20:
        return
    src, item, dst, free = struct.unpack_from("<IQII", p)
    gear(s).on_move(src, item, dst, free)


@handler(0x50e)
def on_mail(s, p):
    """C->S 0x50e mail commands (mail.py)."""
    mail.of(s).on_packet(p)


@handler(0x690)
def on_dungeon_mode(s, p):
    """C->S 0x690 u8: dungeon mode chosen in Team > Dungeon (dungeon.py)."""
    if getattr(s, "hero", None) is not None and p:
        dungeon.on_set_mode(s, p[0])


@handler(0x689)
def on_dungeon_reset(s, p):
    """C->S 0x689: "Reset All Dungeons"."""
    instances.reset(s)
