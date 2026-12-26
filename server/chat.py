"""Chat between the players in the world (client 4.2.5; same layout as 1.3 0x400/0x401).

  C->S 0x420 (0x5963ac, DlgChatControl 0x3b4444)  u32 channel, u64 addressee (whisper), str message, str of the
             channel ("L", a zone, the guild...; empty in a whisper). str = u16 length + UTF-8 bytes.
  S->C 0x421 (0x55bf30)  u64 sender, [str name if the sender is a player (0x20a); u32 entry if a
             creature (0x40a)], u64 addressee, [same], u32 channel (0..15), str message,
             channels 5 and 12: str + u32; channel 6: u32.
Channels (the client's table at 0x1173fe8): 0 Say, 1 Yell, 2 Whisper, 3 Team, 4 Guild, 5 Local, 6 World.
Our rules: Say to players within 40 m, Yell and Local to the whole map, Global to everybody, Team to the
group, Guild to its members. Nothing reaches those who ignore the sender.
"""
import struct

import guard
from common import log

ONLINE = {}          # character id -> session (players in the world)
SAY, YELL, WHISPER, TEAM, GUILD, LOCAL, GLOBAL = range(7)
SAY_RANGE = 40.0
TEXT_MAX = 500
MESSAGE = 0x421


def pstr(s):
    b = s.encode("utf-8")
    return struct.pack("<H", len(b)) + b


def rstr(p, o):
    n = struct.unpack_from("<H", p, o)[0]
    return p[o + 2:o + 2 + n].decode("utf-8", "replace"), o + 2 + n


def join(s):
    ONLINE[s.hero["id"]] = s
    log(f"GS online: {', '.join(x.hero['name'] for x in ONLINE.values())}")


def leave(s):
    c = getattr(s, "hero", None)
    if c and ONLINE.get(c["id"]) is s:
        del ONLINE[c["id"]]


def by_name(name):
    name = name.lower()
    return next((x for x in ONLINE.values() if x.hero["name"].lower() == name), None)


def message(sender, channel, text, target=None):
    d = struct.pack("<Q", sender.hero_guid) + pstr(sender.hero["name"])
    if target is not None:
        d += struct.pack("<Q", target.hero_guid) + pstr(target.hero["name"])
    else:
        d += struct.pack("<Q", 0)
    d += struct.pack("<I", channel) + pstr(text)
    if channel in (5, 12):
        d += pstr("") + struct.pack("<I", 0)
    elif channel == 6:
        d += struct.pack("<I", 0)
    return d


def system(s, text):
    """A line from nobody (u64 0) on the Say channel."""
    s.send(MESSAGE, struct.pack("<QQI", 0, 0, SAY) + pstr(text))


def listeners(s, channel):
    import group
    import guild
    me = s.hero
    out = []
    for x in list(ONLINE.values()):
        c = x.hero
        if x is not s and me["id"] in (c.get("ignored") or []):
            continue
        if channel == GLOBAL or x is s:
            out.append(x)
        elif channel == TEAM:
            if group.same_group(s, x):
                out.append(x)
        elif channel == GUILD:
            g = guild.of(s)
            if g is not None and g is guild.of(x):
                out.append(x)
        elif c.get("map", 1) != me.get("map", 1):
            continue
        elif channel == SAY:
            a, b = c.get("pos", [0, 0, 0]), me.get("pos", [0, 0, 0])
            if (a[0] - b[0]) ** 2 + (a[2] - b[2]) ** 2 <= SAY_RANGE ** 2:
                out.append(x)
        else:
            out.append(x)
    return out


def on_chat(s, p):
    if len(p) < 14 or not getattr(s, "hero", None):
        return
    channel, target = struct.unpack_from("<IQ", p)
    pace = s.__dict__.setdefault("chat_pace", guard.Bucket(guard.CHAT_S, guard.CHAT_BURST))
    if pace.take() and not guard.local(s.ip):
        pace.left += 1                      # what is not said does not count
        return system(s, "You are writing too fast.")
    text, o = rstr(p, 12)
    text = text[:TEXT_MAX]
    if channel == WHISPER:
        to = rstr(p, o)[0] if o + 2 <= len(p) else ""
        other = ONLINE.get(target & 0xffffffff) if target else by_name(to)
        log(f"GS chat [{channel}] {s.hero['name']} -> {other.hero['name'] if other else to or hex(target)}: {text}")
        if other is None:
            system(s, f"{to or 'This player'} is not online.")
            return
        pkt = message(s, channel, text, other)
        if s.hero["id"] not in (other.hero.get("ignored") or []):
            other.send(MESSAGE, pkt)
        if other is not s:
            s.send(MESSAGE, pkt)
        return
    log(f"GS chat [{channel}] {s.hero['name']}: {text}")
    pkt = message(s, channel, text)
    for x in listeners(s, channel):
        x.send(MESSAGE, pkt)
