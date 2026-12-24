"""Chat between connected players and register of the players online.

Packets (worked out from OrderAndChaos.exe):
  C->S 0x400  u32 channel, u64 target, str message, str name of the recipient
              (str = u16 length + UTF-8 bytes, without a final 0)
              channels (buttons of the chat window): 0 Speak, 1 Yell, 2 Team, 3 Guild, 5 Local, 6 Global
  S->C 0x401  (0x14010ab10) u64 sender, [str name if the sender is a player 0x20a],
              u64 recipient, [str name if a player], u32 channel (0..13), str message,
              [channels 5 and 13: str + u32; channel 6: u32]
Our rules: Speak to players within 40 m, Yell and Local to the whole map, Global to everyone;
Team and Guild (not done yet) only to oneself.
"""
import struct

from common import log

PLAYER_TYPE = 0x20a
ONLINE = {}          # character id -> session (players in the world)


def pstr(s):
    b = s.encode("utf-8")
    return struct.pack("<H", len(b)) + b


def rstr(p, o):
    n = struct.unpack_from("<H", p, o)[0]
    return p[o + 2:o + 2 + n].decode("utf-8", "replace"), o + 2 + n


def join(s):
    ONLINE[s.hero["id"]] = s
    log(f"online: {', '.join(x.hero['name'] for x in ONLINE.values())}")


def leave(s):
    c = getattr(s, "hero", None)
    if c and ONLINE.get(c["id"]) is s:
        del ONLINE[c["id"]]


def by_name(name):
    name = name.lower()
    return next((x for x in ONLINE.values() if x.hero["name"].lower() == name), None)


SAY, YELL, TEAM, GUILD, LOCAL, GLOBAL = 0, 1, 2, 3, 5, 6
SAY_RANGE = 40.0


def message(sender, channel, text, target=None):
    d = struct.pack("<Q", sender.hero_guid) + pstr(sender.hero["name"])
    if target is not None:
        d += struct.pack("<Q", target.hero_guid) + pstr(target.hero["name"])
    else:
        d += struct.pack("<Q", 0)
    d += struct.pack("<I", channel) + pstr(text)
    if channel & ~8 == 5:
        d += pstr("") + struct.pack("<I", 0)
    elif channel == 6:
        d += struct.pack("<I", 0)
    return d


def listeners(s, channel):
    me = s.hero
    out = []
    for x in list(ONLINE.values()):
        c = x.hero
        if channel == GLOBAL or x is s:
            out.append(x)
        elif channel in (TEAM, GUILD):
            continue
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
    channel, target_guid = struct.unpack_from("<IQ", p)
    text, o = rstr(p, 12)
    to = rstr(p, o)[0] if o + 2 <= len(p) else ""
    log(f"chat [{channel}] {s.hero['name']}{' -> ' + to if to else ''}: {text}")
    if to:
        other = by_name(to)
        if other is None:
            s.send(0x401, struct.pack("<QQI", 0, 0, SAY) + pstr(f"{to} is not connected."))
            return
        pkt = message(s, channel, text, other)
        other.send(0x401, pkt)
        if other is not s:
            s.send(0x401, pkt)
        return
    pkt = message(s, channel, text)
    for x in listeners(s, channel):
        x.send(0x401, pkt)
