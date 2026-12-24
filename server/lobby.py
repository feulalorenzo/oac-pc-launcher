"""Lobby server (GLXComponentFaceBookLobby), plain TCP on port 9002.

Packet format (all numbers are big-endian):
    u16 length (bytes that follow this field)
    u16 0
    u16 command     requests 0x12xx, answers 0x21xx (0x1203 -> 0x2103)
    u32 0
    TLV fields:  u16 length of the field (with its 5 header bytes) | u16 key | u8 type | value
        type 6 = string (raw bytes), 3 = int32, 2 = u16, 1 = u8, 0 = container of other fields
Key 0xff00 (int32) is the error code of the answers: 0 = success.

When the connection opens the client sends 8 greeting bytes (0d + 7 bytes), then the login.
"""
import asyncio
import struct

import accounts
import guard
from common import BRIEF, LISTEN, PUBLIC_HOST, hexdump, log

T_CONT, T_U8, T_U16, T_I32, T_STR = 0, 1, 2, 3, 6

# Address of the game server handed over with JoinRoomSuccess.
GAME_HOST = PUBLIC_HOST
GAME_PORT = 9001
ROOM_ID = 1
# This lobby (it must match getlobbyinfo of the web site).
LOBBY_HOST = PUBLIC_HOST
LOBBY_PORT = 9002

CMD_NAMES = {
    0x1203: "LOGIN", 0x1204: "LOGOUT", 0x1205: "KEEPALIVE", 0x1206: "JOIN_ROOM",
    0x1207: "REJOIN_ROOM", 0x1208: "LEAVE_ROOM", 0x1209: "REQ_1209", 0x120a: "REQ_120A",
    0x120b: "REQ_120B", 0x120c: "ROOM_LIST_BY_FILTER",
}

# Answers (from the client's table, 0x1407a36b0):
#   2103 login  2104 logout  2105 keepalive  2106 join room (GS address)  2107 rejoin
#   2108 leave room  2109 locate friends  210a search by name  210b search relay room
#   210c push GS maintenance  210d push new lobby address  210e lobby maintenance
#   210f push kickout  2111 push message  2112 room list by filter
RESPONSE_OF = {0x1203: 0x2103, 0x1204: 0x2104, 0x1205: 0x2105, 0x1206: 0x2106,
               0x1207: 0x2107, 0x1208: 0x2108, 0x1209: 0x2109, 0x120c: 0x2112}

# Rooms ("tunnels") of a world. Each one leads to the local game server.
ROOMS = [{"id": ROOM_ID, "name": "Tunnel 1"}]


def tlv(key, typ, value):
    if typ == T_STR:
        raw = value.encode() if isinstance(value, str) else bytes(value)
    elif typ == T_I32:
        raw = struct.pack(">i", value)
    elif typ == T_U16:
        raw = struct.pack(">H", value)
    elif typ == T_U8:
        raw = struct.pack(">B", value)
    else:  # container: value is already a sequence of encoded fields
        raw = b"".join(value)
    return struct.pack(">HHB", 5 + len(raw), key, typ) + raw


def parse_tlvs(data):
    """Returns a list of (key, type, value) without interpreting the containers."""
    out, i = [], 0
    while i + 5 <= len(data):
        n, key, typ = struct.unpack_from(">HHB", data, i)
        if n < 5 or i + n > len(data):
            break
        raw = data[i + 5:i + n]
        if typ == T_STR:
            val = raw.decode("latin1")
        elif typ == T_I32 and len(raw) == 4:
            val = struct.unpack(">i", raw)[0]
        elif typ == T_U16 and len(raw) == 2:
            val = struct.unpack(">H", raw)[0]
        elif typ == T_U8 and len(raw) == 1:
            val = raw[0]
        elif typ == T_CONT:
            val = parse_tlvs(raw)
        else:
            val = raw
        out.append((key, typ, val))
        i += n
    return out


def packet(cmd, fields, extra=0):
    body = b"".join(fields)
    return struct.pack(">HHHI", 8 + len(body), 0, cmd, extra) + body


def ok(cmd, *fields):
    return packet(cmd, [tlv(0xff00, T_I32, 0), *fields])


class LobbyClient:
    def __init__(self, reader, writer):
        self.r, self.w = reader, writer
        self.uid = None

    def send(self, data):
        cmd = struct.unpack_from(">H", data, 4)[0]
        if not BRIEF:
            log(f"LOBBY -> 0x{cmd:04x} ({len(data)}B)\n{hexdump(data)}")
        self.w.write(data)

    async def run(self):
        peer = self.w.get_extra_info("peername")
        log(f"LOBBY connection from {peer}")
        buf = b""
        greeted = False
        try:
            while True:
                chunk = await asyncio.wait_for(self.r.read(65536), 300)
                if not chunk:
                    break
                buf += chunk
                if not greeted:
                    if len(buf) < 8:
                        continue
                    log(f"LOBBY greeting: {buf[:8].hex(' ')}")
                    buf, greeted = buf[8:], True
                while len(buf) >= 2:
                    n = struct.unpack_from(">H", buf)[0]
                    if len(buf) < 2 + n:
                        break
                    pkt, buf = buf[:2 + n], buf[2 + n:]
                    self.handle(pkt)
                await self.w.drain()
        except Exception as e:  # noqa: BLE001
            log(f"LOBBY connection ended: {e!r}")
        self.w.close()

    def handle(self, pkt):
        _, _zero, cmd, extra = struct.unpack_from(">HHHI", pkt)
        fields = parse_tlvs(pkt[10:])
        name = CMD_NAMES.get(cmd, "?")
        if not BRIEF:
            log(f"LOBBY <- 0x{cmd:04x} {name} extra={extra} fields="
                + ", ".join(f"{k:04x}:{t}={v!r}" for k, t, v in fields)
                + f"\n{hexdump(pkt)}")
        h = getattr(self, f"on_{cmd:04x}", None)
        if h is None:
            log(f"LOBBY command 0x{cmd:04x} not handled: answering with a generic success")
            if cmd in RESPONSE_OF:
                self.send(ok(RESPONSE_OF[cmd]))
            return
        h({k: v for k, _t, v in fields})

    # 0x1203 login: 0300=uid, 0301=ggi, 010d=version, 030e=sid
    def on_1203(self, f):
        self.uid = f.get(0x0300)
        acc = accounts.by_uid(self.uid) if self.uid else None
        log(f"LOBBY login uid={self.uid} account={'found' if acc else 'unknown'}")
        self.send(ok(0x2103))

    def on_1205(self, f):
        self.send(ok(0x2105))

    # 0x120c room list: 0213=name prefix ("Tunnel "), 0211=start, 0212=how many.
    # Answer 0x2112, read as a GLBlockTree (handler 0x1407739c0): 0213 filter, 0214 total,
    # 0200 container of the list, holding one 0201 container per room:
    #   0202 id, 0210 name, 0003 lobby address, 0001 lobby port, 0203 tunnel name, 020b/020c u8, 0205/0206/0207 int32
    # (the client looks for the rooms after the first with key 020e: one is enough for now)
    # Note: the DataPacket path (0x140775a90 / 0x14079dd70) is never used in the client.
    def on_120c(self, f):
        rooms = []
        for r in ROOMS:
            rooms.append(tlv(0x0201, T_CONT, [
                tlv(0x0202, T_I32, r["id"]),
                tlv(0x0210, T_STR, r["name"]),
                # address of the lobby that manages the room: if it is not the current one the client
                # logs out and connects there again ("cross-lobby"). We give this same lobby.
                tlv(0x0003, T_STR, LOBBY_HOST),
                tlv(0x0001, T_U16, LOBBY_PORT),
                tlv(0x0203, T_STR, r["name"]),  # tunnel name used by the client (starts with "Tunnel ")
                tlv(0x020b, T_U8, 0),
                tlv(0x020c, T_U8, 0),
                tlv(0x0205, T_I32, 0),
                tlv(0x0206, T_I32, 1000),
                tlv(0x0207, T_I32, 0),
            ]))
        self.send(ok(0x2112, tlv(0x0213, T_STR, f.get(0x0213, "")), tlv(0x0214, T_I32, len(ROOMS)), tlv(0x0200, T_CONT, rooms)))

    # 0x1206 join room -> 0x2106 with the address of the game server
    def on_1206(self, f):
        self.send(ok(0x2106, tlv(0x0003, T_STR, GAME_HOST), tlv(0x0101, T_U16, GAME_PORT)))

    # 0x1208 leave the room (back to the server choice): the client waits for 0x2108,
    # without an answer after 30 s it shows "Request timed out (error id=30002)"
    def on_1208(self, f):
        self.send(ok(0x2108))

    def on_1207(self, f):
        self.send(ok(0x2107, tlv(0x0003, T_STR, GAME_HOST), tlv(0x0101, T_U16, GAME_PORT)))


async def start_lobby(port):
    srv = await asyncio.start_server(guard.guarded(lambda r, w: LobbyClient(r, w).run()), LISTEN, port)
    log(f"lobby listening on :{port}")
    return srv
