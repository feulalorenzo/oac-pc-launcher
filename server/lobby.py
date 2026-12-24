"""Server lobby (GLXComponentFaceBookLobby), TCP in chiaro sulla porta 9002.

Formato di un pacchetto (tutti i numeri sono big-endian):
    u16 lunghezza (byte che seguono questo campo)
    u16 0
    u16 comando     richieste 0x12xx, risposte 0x21xx (0x1203 -> 0x2103)
    u32 0
    campi TLV:  u16 lunghezza del campo (inclusi i 5 byte di testa) | u16 chiave | u8 tipo | valore
        tipo 6 = stringa (byte grezzi), 3 = int32, 2 = u16, 1 = u8, 0 = contenitore di altri campi
La chiave 0xff00 (int32) e' il codice d'errore delle risposte: 0 = successo.

All'apertura della connessione il client manda 8 byte di saluto (0d + 7 byte), poi il login.
"""
import asyncio
import struct

import accounts
from common import LISTEN, PUBLIC_HOST, hexdump, log

T_CONT, T_U8, T_U16, T_I32, T_STR = 0, 1, 2, 3, 6

# Indirizzo del game server consegnato con JoinRoomSuccess.
GAME_HOST = PUBLIC_HOST
GAME_PORT = 9001
ROOM_ID = 1
# Questa lobby (deve coincidere con getlobbyinfo del sito web).
LOBBY_HOST = PUBLIC_HOST
LOBBY_PORT = 9002

CMD_NAMES = {
    0x1203: "LOGIN", 0x1204: "LOGOUT", 0x1205: "KEEPALIVE", 0x1206: "JOIN_ROOM",
    0x1207: "REJOIN_ROOM", 0x1208: "LEAVE_ROOM", 0x1209: "REQ_1209", 0x120a: "REQ_120A",
    0x120b: "REQ_120B", 0x120c: "ROOM_LIST_BY_FILTER",
}

# Risposte (dalla tabella del client, 0x1407a36b0):
#   2103 login  2104 logout  2105 keepalive  2106 join room (indirizzo GS)  2107 rejoin
#   2108 leave room  2109 locate friends  210a search by name  210b search relay room
#   210c push GS maintenance  210d push nuovo indirizzo lobby  210e manutenzione lobby
#   210f push kickout  2111 push message  2112 lista stanze per filtro
RESPONSE_OF = {0x1203: 0x2103, 0x1204: 0x2104, 0x1205: 0x2105, 0x1206: 0x2106,
               0x1207: 0x2107, 0x1208: 0x2108, 0x1209: 0x2109, 0x120c: 0x2112}

# Stanze ("tunnel") di un mondo. Ognuna porta al game server locale.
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
    else:  # contenitore: value e' gia' una sequenza di campi codificati
        raw = b"".join(value)
    return struct.pack(">HHB", 5 + len(raw), key, typ) + raw


def parse_tlvs(data):
    """Restituisce una lista di (chiave, tipo, valore) senza interpretare i contenitori."""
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
        log(f"LOBBY -> 0x{cmd:04x} ({len(data)}B)\n{hexdump(data)}")
        self.w.write(data)

    async def run(self):
        peer = self.w.get_extra_info("peername")
        log(f"LOBBY connessione da {peer}")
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
                    log(f"LOBBY saluto: {buf[:8].hex(' ')}")
                    buf, greeted = buf[8:], True
                while len(buf) >= 2:
                    n = struct.unpack_from(">H", buf)[0]
                    if len(buf) < 2 + n:
                        break
                    pkt, buf = buf[:2 + n], buf[2 + n:]
                    self.handle(pkt)
                await self.w.drain()
        except Exception as e:  # noqa: BLE001
            log(f"LOBBY fine connessione: {e!r}")
        self.w.close()

    def handle(self, pkt):
        _, _zero, cmd, extra = struct.unpack_from(">HHHI", pkt)
        fields = parse_tlvs(pkt[10:])
        name = CMD_NAMES.get(cmd, "?")
        log(f"LOBBY <- 0x{cmd:04x} {name} extra={extra} campi="
            + ", ".join(f"{k:04x}:{t}={v!r}" for k, t, v in fields)
            + f"\n{hexdump(pkt)}")
        h = getattr(self, f"on_{cmd:04x}", None)
        if h is None:
            log(f"LOBBY comando 0x{cmd:04x} non gestito: rispondo con successo generico")
            if cmd in RESPONSE_OF:
                self.send(ok(RESPONSE_OF[cmd]))
            return
        h({k: v for k, _t, v in fields})

    # 0x1203 login: 0300=uid, 0301=ggi, 010d=versione, 030e=sid
    def on_1203(self, f):
        self.uid = f.get(0x0300)
        acc = accounts.by_uid(self.uid) if self.uid else None
        log(f"LOBBY login uid={self.uid} account={'trovato' if acc else 'sconosciuto'}")
        self.send(ok(0x2103))

    def on_1205(self, f):
        self.send(ok(0x2105))

    # 0x120c lista stanze: 0213=prefisso nome ("Tunnel "), 0211=inizio, 0212=quante.
    # Risposta 0x2112, letta come GLBlockTree (gestore 0x1407739c0): 0213 filtro, 0214 totale,
    # 0200 contenitore della lista che racchiude un contenitore 0201 per stanza:
    #   0202 id, 0210 nome, 0003 indirizzo lobby, 0001 porta lobby, 0203 nome tunnel, 020b/020c u8, 0205/0206/0207 int32
    # (il client cerca le stanze successive alla prima con la chiave 020e: per ora ne basta una)
    # Nota: il percorso DataPacket (0x140775a90 / 0x14079dd70) nel client non viene mai usato.
    def on_120c(self, f):
        rooms = []
        for r in ROOMS:
            rooms.append(tlv(0x0201, T_CONT, [
                tlv(0x0202, T_I32, r["id"]),
                tlv(0x0210, T_STR, r["name"]),
                # indirizzo della lobby che gestisce la stanza: se diverso da quella corrente il client
                # fa logout e si ricollega li' ("cross-lobby"). Indichiamo questa stessa lobby.
                tlv(0x0003, T_STR, LOBBY_HOST),
                tlv(0x0001, T_U16, LOBBY_PORT),
                tlv(0x0203, T_STR, r["name"]),  # nome del tunnel usato dal client (inizia con "Tunnel ")
                tlv(0x020b, T_U8, 0),
                tlv(0x020c, T_U8, 0),
                tlv(0x0205, T_I32, 0),
                tlv(0x0206, T_I32, 1000),
                tlv(0x0207, T_I32, 0),
            ]))
        self.send(ok(0x2112, tlv(0x0213, T_STR, f.get(0x0213, "")), tlv(0x0214, T_I32, len(ROOMS)), tlv(0x0200, T_CONT, rooms)))

    # 0x1206 join room -> 0x2106 con l'indirizzo del game server
    def on_1206(self, f):
        self.send(ok(0x2106, tlv(0x0003, T_STR, GAME_HOST), tlv(0x0101, T_U16, GAME_PORT)))

    # 0x1208 uscita dalla stanza (tornando alla scelta del server): il client aspetta 0x2108,
    # senza risposta dopo 30 s mostra "Request timed out (error id=30002)"
    def on_1208(self, f):
        self.send(ok(0x2108))

    def on_1207(self, f):
        self.send(ok(0x2107, tlv(0x0003, T_STR, GAME_HOST), tlv(0x0101, T_U16, GAME_PORT)))


async def start_lobby(port):
    srv = await asyncio.start_server(lambda r, w: LobbyClient(r, w).run(), LISTEN, port)
    log(f"lobby in ascolto su :{port}")
    return srv
