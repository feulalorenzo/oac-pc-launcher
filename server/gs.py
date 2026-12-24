"""Game server (GS) per il client 4.2.5: per ora registra tutto quello che arriva.

La lobby (lobby.py) manda il client qui con JoinRoom (0x2106). Connessione TCP in chiaro.
Frame (libGame 0x5719cc invio, 0x571630 ricezione): u16 lunghezza totale | u16 opcode | u16 contatore | dati.
Il terzo campo il client lo calcola in invio e lo ignora in ricezione: noi mandiamo 0.
Tabella dei gestori del client: CGameSession + 0x400 + opcode*16 (riempita da 0x552638).
Gli opcode sono diversi dalla 1.3: login 0x04 -> 0x05, crea 0x47 -> 0x48, lista 0x4b -> 0x4c.
"""
import asyncio
import os
import socket
import ssl
import math
import struct

import accounts
import auction
import characters
import tables
import skills
import world
import combat
import crafting
import currency
import dungeon
import power
import quests
import items
import loot
import equipment
import friends
import group
import guild
import usable
import merchants
import mail
import lottery
import revive
import mounts
import pets
import players
import stats
import storage
import wildmounts
import objects
import chat
import talents
import teleport
import trade
from common import CERT, KEY, LISTEN, hexdump, log

GS_PORT = 9001
HANDLERS = {}
QUIET = {0x15, 0x58, 0x223, 0x229, 0x443}  # battito del client ogni secondo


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
    """Stringa del protocollo: u16 lunghezza + byte UTF-8."""
    b = s.encode("utf-8")
    return struct.pack("<H", len(b)) + b


class Session:
    def __init__(self, reader, writer):
        self.r, self.w = reader, writer
        self.peer = writer.get_extra_info("peername")
        self.uid = None

    def send(self, op, payload=b"", quiet=False, relay=True):
        """relay: what the hero does goes also to the players who see it (players.py)."""
        if getattr(self, "left_world", False) and op not in SELECT_OPS:
            # a timer of the hero that has just left the world (Main Menu / Character List)
            log(f"GS S->C 0x{op:03x} scartato: l'eroe ha lasciato il mondo")
            return
        pkt = struct.pack("<HHH", len(payload) + 6, op, 0) + payload
        if not quiet:
            log(f"GS S->C 0x{op:03x} len={len(payload)}\n{hexdump(payload)}")
        self.w.write(pkt)
        if relay:
            players.relay(self, op, payload)

    async def run(self):
        buf = b""
        try:
            while True:
                data = await self.r.read(65536)
                if not data:
                    break
                buf += data
                while len(buf) >= 6:
                    ln, op = struct.unpack_from("<HH", buf)
                    if ln < 6 or len(buf) < ln:
                        break
                    payload, buf = buf[6:ln], buf[ln:]
                    h = HANDLERS.get(op)
                    if op not in QUIET:
                        log(f"GS C->S 0x{op:03x} len={len(payload)}" + ("" if h else " (non gestito)")
                            + f"\n{hexdump(payload[:1024])}")
                    if h:
                        h(self, payload)
                await self.w.drain()
        except (ConnectionError, ssl.SSLError) as e:
            log(f"GS errore connessione: {e!r}")
        except Exception:  # noqa: BLE001  (a bug in a handler: log it, do not lose the trace)
            import traceback
            log(f"GS errore nel server:\n{traceback.format_exc()}")
        log(f"GS disconnesso {self.peer}")
        leave_world(self)
        self.w.close()


# What the login and character select screens receive: everything else is world traffic.
SELECT_OPS = {0x05, 0x07, 0x2d, 0x33, 0x44, 0x46, 0x48, 0x4c, 0x4d, 0x5d}
# Session attributes that belong to the connection, not to the hero in the world.
SESSION_KEYS = {"r", "w", "peer", "uid", "token"}


def leave_world(s):
    """The hero leaves the world (disconnection, Main Menu, Character List): fights and timers stop,
    the position is saved and every piece of state of that hero is dropped from the session, so the
    next character login starts clean."""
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
PLAYER_TYPE = 0x20a  # parte alta dell'id oggetto di un personaggio giocante


def guid(c):
    return (PLAYER_TYPE << 32) | c["id"]


def race_model(race, sex):
    """character_race.tbl: id razza -> modello maschile (col. 3) / femminile (col. 4)."""
    try:
        rows = {r[0]: r for r in tables.load("character_race")[1]}
        r = rows.get(race) or rows[0]
        return r[4] if sex else r[3]
    except Exception as e:  # noqa: BLE001
        log(f"GS tabella delle razze non disponibile: {e!r}")
        return 1684


def char_fields(c):
    """Campi dell'oggetto personaggio (u32 per indice). Come nella 1.3 ma dal 32 in poi spostati di uno:
    3 livello, 4 sesso, 5 razza, 6 modello, 33 classe, 34..37 pelle, acconciatura, colore capelli, volto."""
    f = [0] * 0x60
    f[0] = PLAYER_TYPE
    f[3] = c.get("level", 1)
    f[4] = c.get("sex", 0)
    f[5] = c.get("race", 0)
    f[6] = race_model(f[5], f[4])
    f[33] = c.get("kind", 1)
    looks = (list(c.get("looks", [])) + [0] * 5)[:5]
    f[34:38] = looks[:4]
    f[79] = looks[4]  # quinto valore dell aspetto (da verificare)
    return f


# record della lista 0x4c dopo l'id u64 (letto da libGame 0x2f02a4): stringa nome, poi 43 u32.
# Ogni voce e' l'indice del campo; "obj" = valore salvato fuori dai campi, "pos" = posizione (3 float),
# None = letto e scartato, "flag" = bit 0 azzera il campo 38.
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


def fbits(x):
    return struct.unpack("<I", struct.pack("<f", x))[0]


def hero_fields(c):
    """Campi dell'eroe in gioco: quelli della lista piu' vita, mana e velocita' (indici come nella 1.3,
    da verificare in 4.2.5: 7/8 vita, 10/11 mana, 19..22 velocita' come float)."""
    f = char_fields(c)
    f[7] = f[8] = stats.max_hp(c)
    f[10], f[11] = min(c.get("mp", power.start_value(c)), power.max_of(c)), power.max_of(c)
    f[19], f[20], f[21], f[22] = fbits(6.0), fbits(0.0), fbits(6.0), fbits(0.0)
    f[combat.XP], f[combat.XP_NEXT] = c.get("xp", 0), combat.xp_next(f[3])
    f[loot.MONEY] = c.get("money", 0)
    for k, v in list(currency.hero_fields(c).items()) + list(crafting.fields(c).items()):
        f[k] = v
    for k, v in equipment.look_fields(c).items():
        f[k] = v
    return f


# i 23 campi letti dal metodo virtuale +0x350 dell'eroe (libGame 0x2f1110), in quest'ordine
HERO_EXTRA = (38, 39, 40, 41, 42, 43, 44, 45, 46, 25, 26, 48, 27, 28, 50, 29, 30, 51, 52, 53, 54, 56, 55)


# 0x2c8e5c: 72 u32 of stats and 3 lists (u32 n + n u32, empty here, near the end): 75 u32.
# With only 72 the client took the bag size (12) as a list length and skipped the bag block.
STATS_LEN = 75 * 4


def hero_data(c):
    """Dati dell'eroe per 0x94 (creazione oggetto), letti da libGame 0x2c9b10:
    0x2f0a90 -> 0x2f0d20 -> 0x2c6cb0 posizione: u32 mappa, u64, 6 float (posizione, direzione), u32;
    31 u32 (campi 1..31; 19 e 20 float); u8, u8, u8, u32, u32 quanti + voci (0);
    stringa nome, stringa gilda, u32; 61 u32 (campi 32..92); 23 u32 (HERO_EXTRA); u32 stato (0);
    u32 confrontato col campo 6 (modello); poi 0x2c8e5c: STATS_LEN byte di statistiche (72 u32, piu' 3 liste u32 n + n u32);
    zaino (0x2c9e04): 8 u32 + u32 numero oggetti; u32 numero quest; u32; 8 u8."""
    f = hero_fields(c)
    d = unit_block(c, f, f[6])
    d += stats.packet(c) + bytes(STATS_LEN - stats.N * 4)   # Attributes tab, then 3 empty lists
    d += items.bag_block(c)
    d += quests.hero_block(c) + struct.pack("<I", 0) + bytes(8)
    return d


def unit_data(s):
    """The hero of `s` as the other players receive it (0x94): the first part of hero_data (libGame
    0x2f0a90), with its life, speed and look of the moment and without the private fields."""
    c, cb = s.hero, fight(s)
    f = hero_fields(c)
    own_look = f[6]
    f[6] = cb.auras.morph() or own_look
    f[7], f[8] = max(cb.hp, 0), cb.max_hp
    f[mounts.SPEED_FIELD] = fbits(mounts.of(s).bonus_speed() / 100)
    f = [v if i in players.PUBLIC else 0 for i, v in enumerate(f)]
    return unit_block(c, f, own_look)


def unit_block(c, f, own_look):
    x, y, z = c.get("pos", (0.0, 0.0, 0.0))
    o = c.get("facing", 0.0)
    d = struct.pack("<IQ6fI", c.get("map", 1), 0, x, y, z, math.sin(o), 0.0, -math.cos(o), 0)
    d += struct.pack("<31I", *f[1:32])
    d += bytes(3) + struct.pack("<II", 0, 0)
    d += pstr(c["name"]) + guild.tag(c)
    d += struct.pack("<61I", *f[32:93])
    d += struct.pack("<23I", *(f[i] for i in HERO_EXTRA))
    return d + struct.pack("<II", 0, own_look)


@handler(0x18)  # u16 (0x17): versione del protocollo? arriva subito prima del login, nessuna risposta
def on_hello(s, p):
    pass


@handler(0x04)  # login: stringa uid, stringa token, stringa id dispositivo, ..., nome account, versione
def on_login(s, p):
    r = Reader(p)
    uid, s.token = r.str(), r.str()
    if not accounts.valid_token(uid, s.token):     # not the token given with the password: somebody else's uid
        log(f"GS login uid={uid}: wrong token, refused")
        s.send(0x05, struct.pack("<II", LOGIN_REFUSED, 0))
        return
    s.uid = uid
    log(f"GS login uid={s.uid}")
    # 0x05 (libGame 0x54c350): u32 esito (0x4001 = ok), u32 livello (salvato in un globale)
    s.send(0x05, struct.pack("<II", LOGIN_OK, 0))


@handler(0x2c)  # after the login, empty: the revive prices
def on_2c(s, p):
    revive.send_prices(s)


@handler(0x2a)
def on_rune_service(s, p):
    """C->S 0x2a u32 kind: something paid with runes (2 = "Revive here for N rune(s)!")."""
    kind = struct.unpack_from("<I", p)[0] if len(p) >= 4 else 0
    if kind == 2 and getattr(s, "hero", None) is not None:
        revive.on_revive(s, fight(s), True)
    else:
        log(f"GS rune service {kind}: not handled")


@handler(0x32)  # dopo il login, senza dati -> 0x33 (libGame 0x56416c): u32
def on_32(s, p):
    s.send(0x33, struct.pack("<I", 0))


@handler(0x4b)  # lista personaggi
def on_char_list(s, p):
    chars = characters.of_account(s.uid)
    log(f"GS lista personaggi di {s.uid}: {len(chars)}")
    # 0x4c (libGame 0x54c8a4): u32 quanti + record (u64 id + dati letti da 0x2f02a4);
    # poi (se un flag globale e' attivo) u32 n + n x u64; poi u32 m + m x u64 (personaggi segnati)
    s.send(0x4c, struct.pack("<I", len(chars)) + b"".join(char_record(c) for c in chars)
           + struct.pack("<II", 0, 0))


@handler(0x5c)  # controllo del nome nella pagina 4/4: stringa nome + 8 byte
def on_check_name(s, p):
    name = Reader(p).str()
    free = not characters.name_taken(name)
    log(f"GS controllo nome {name!r}: {'libero' if free else 'gia usato'}")
    # 0x5d (libGame 0x54dde0): u8 (1 = libero, 0 = gia' usato -> errore 0x5004), stringa nome
    s.send(0x5d, struct.pack("<B", 1 if free else 0) + pstr(name))


@handler(0x47)  # creazione personaggio (libGame 0x54a850, chiamata da 0x3ff9bc)
def on_create(s, p):
    """stringa nome, u8 classe, u8 sesso, u16 razza (character_race: 0, 1, 2, 3, 7), 5 u8 di aspetto
    (pelle, acconciatura, colore capelli, volto, ...)."""
    r = Reader(p)
    name = r.str()
    kind, sex, race = r.u8(), r.u8(), r.u16()
    looks = [r.u8() for _ in range(5)]
    log(f"GS creazione personaggio {name!r}: classe={kind} sesso={sex} razza={race} aspetto={looks}")
    if not name or characters.name_taken(name):
        log("GS nome gia' usato")
        s.send(0x48, struct.pack("<I", 0x5004))
        return
    c = characters.create(s.uid, name, kind=kind, sex=sex, race=race, looks=looks)
    log(f"GS creato personaggio {name!r} id={c['id']}")
    s.send(0x48, struct.pack("<I", CREATE_OK))


@handler(0x43)  # PLAY: u64 id del personaggio scelto
def on_char_login(s, p):
    cid = Reader(p).u64() & 0xffffffff
    c = next((c for c in characters.of_account(s.uid) if c["id"] == cid), None)
    if c is None:
        log(f"GS login personaggio: {cid} non trovato")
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
    s.hero_guid = guid(c)
    m, (x, y, z) = c.get("map", 1), c.get("pos", (0.0, 0.0, 0.0))
    log(f"GS login personaggio {c['name']!r} id={cid} mappa={m} pos={x:.1f},{y:.1f},{z:.1f}")
    # 0x44 (libGame 0x54cb68): u32 esito (0x4001 ok, 0x4008 coda), u64 id, u16 mappa, 3 float posizione,
    # stringa (salvata nell'oggetto dell'eroe a +0x1f8: il nome)
    s.send(0x44, struct.pack("<IQH3f", LOGIN_OK, guid(c), m, x, y, z) + pstr(c["name"]))
    # 0x4d (libGame 0x54d818): carica la mappa: u64 id, u16 mappa, 3 float posizione
    s.send(0x4d, struct.pack("<QH3f", guid(c), m, x, y, z))


@handler(0x06)  # Options > Main Menu: u64 hero (libGame 0x54a2f4, sent by the menu at 0x6be74c)
def on_main_menu(s, p):
    """The hero leaves the world and the client goes back to the account screen: 0x07 (libGame
    0x54db30, no data) runs the return to the main menu; the client then logs in again from scratch."""
    log(f"GS Main Menu: {getattr(s, 'hero', {}).get('name')!r} lascia il mondo")
    leave_world(s)
    s.send(0x07)


@handler(0x45)  # Options > Character List: u64 hero (libGame 0x54a430, sent by the menu at 0x6be5c4)
def on_char_logout(s, p):
    """The hero leaves the world on the same connection: 0x46 (libGame 0x54daf8, no data) brings the
    client back to the character select screen, which then asks for the list again (0x4b)."""
    log(f"GS Character List: {getattr(s, 'hero', {}).get('name')!r} lascia il mondo")
    leave_world(s)
    s.send(0x46)


@handler(0x26)  # u64 hero: a window with the rune counter opened (libGame 0x5762e8, from 0x5b7738)
def on_rune_count(s, p):
    if getattr(s, "hero", None) is not None:
        currency.send_runes(s)


@handler(0x4e)  # mappa caricata: u16 mappa, u32, u32 (ora del client?)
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
    log(f"GS mappa caricata, invio l'eroe {c['name']!r}")
    # 0x94 (libGame 0x5546d0): u64 id + dati dell'oggetto; per l'eroe il client usa l'oggetto creato con 0x44
    s.send(0x94, struct.pack("<Q", guid(c)) + hero_data(c))
    items.send_bag(s, c)
    s.send(0x246, skills.spell_init(c))
    log(f"GS abilita': {[skills.name(x) for x in skills.bar(c)]}")
    # di nuovo quando l'interfaccia di gioco e' pronta (il primo puo' arrivare prima della HUD)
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
        friends.tell_friends(s)
    wildmounts.start(s)
    dungeon.on_loaded(s)
    if mail.mailbox(c["id"]):    # the head mail icon: lit while a letter is unread
        asyncio.get_running_loop().call_later(7, lambda: mail.of(s).send_list(8))
    teleport.on_loaded(s)      # after a teleport to another map
    asyncio.get_running_loop().call_later(
        7, lambda: getattr(s, "hero", None) and quests.of(s).sync_objects(reset=True))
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


VIEW_RADIUS = 40.0


def refresh_view(s):
    """Manda (0x94) le creature entrate nel raggio di vista dell'eroe."""
    c = getattr(s, "hero", None)
    if c is None or not hasattr(s, "creatures"):
        return
    new = [cr for cr in world.creatures_near(c.get("map", 1), tuple(c.get("pos", (0, 0, 0))), VIEW_RADIUS,
                                             dungeon.legend_here(c))
           if cr.guid not in s.creatures and not cr.dead]
    for cr in new:
        s.creatures[cr.guid] = cr
        s.send(0x94, struct.pack("<Q", cr.guid) + cr.data(), quiet=True)
    if new:
        log(f"GS creature inviate: {len(new)} (totale {len(s.creatures)})")
    if not hasattr(s, "objects"):
        s.objects = set()
    objs = [o for o in objects.near(c.get("map", 1), tuple(c.get("pos", (0, 0, 0))), VIEW_RADIUS)
            if o.guid not in s.objects]
    for o in objs:
        s.objects.add(o.guid)
        s.send(0x94, struct.pack("<Q", o.guid) + o.data(), quiet=True)
    if objs:
        log(f"GS objects sent: {len(objs)} (total {len(s.objects)})")


def on_move(s, p, moving, op=0x223):
    """0x223 movimento (45 byte) / 0x224 fermo (29 byte): u64 id, float x, y, z, float angolo, u32, u8
    (1 in movimento), poi in 0x223 altri 16 byte (direzione/velocita', da decodificare)."""
    c = getattr(s, "hero", None)
    if c is None or len(p) < 24 or struct.unpack_from("<Q", p)[0] != s.hero_guid:
        return
    x, y, z, o = struct.unpack_from("<4f", p, 8)
    if all(math.isfinite(v) for v in (x, y, z, o)):
        c["pos"], c["facing"] = [x, y, z], o
        refresh_view(s)
        players.on_move(s, op, p)
        players.update(s)
        if getattr(s, "crafting", None):
            s.crafting.on_move()
        if getattr(s, "usable", None):
            s.usable.on_move()
        teleport.on_move(s)
        mounts.of(s).on_move()
        if not moving:
            characters.update(c["id"], pos=c["pos"], facing=o)


@handler(0x223)
def on_move_start(s, p):
    on_move(s, p, True)


@handler(0x224)
def on_move_stop(s, p):
    on_move(s, p, False, 0x224)


# varianti di movimento viste nei log (stesso inizio: u64 id, 4 float); 0x22a e 0x226 dopo il salto
def _move(op):
    @handler(op)
    def on_move_other(s, p):
        on_move(s, p, True, op)


for _op in (0x226, 0x227, 0x228, 0x229, 0x22a, 0x22b, 0x22c):
    _move(_op)


TLS_CTX = None


async def wait_first_byte(sock):
    """Guarda il primo byte senza consumarlo: 0x16 = il client apre una connessione TLS."""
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
        log(f"GS {peer}: nessun dato ({e!r})")
        sock.close()
        return
    tls = first == b"\x16"
    log(f"GS connessione da {peer}, primo byte {first.hex()} ({'TLS' if tls else 'in chiaro'})")
    reader = asyncio.StreamReader()
    proto = asyncio.StreamReaderProtocol(reader)
    try:
        transport, _ = await loop.connect_accepted_socket(lambda: proto, sock, ssl=TLS_CTX if tls else None)
    except Exception as e:  # noqa: BLE001
        log(f"GS {peer}: handshake TLS fallito ({e!r})")
        sock.close()
        return
    writer = asyncio.StreamWriter(transport, proto, reader, loop)
    await Session(reader, writer).run()


SESSIONS = set()


async def accept_loop(lsock):
    loop = asyncio.get_running_loop()
    while True:
        sock, _ = await loop.sock_accept(lsock)
        sock.setblocking(False)
        # strong reference: the loop keeps tasks only weakly, and StreamReaderProtocol holds its
        # reader by weakref, so a session waiting for data could be garbage-collected (seen with
        # Python 3.12: "Task was destroyed but it is pending!", the client gets disconnected)
        t = asyncio.ensure_future(on_socket(sock))
        SESSIONS.add(t)
        t.add_done_callback(SESSIONS.discard)


class _Server:
    def __init__(self, lsocks):
        self.lsocks = lsocks

    async def serve_forever(self):
        await asyncio.gather(auction.run(), *(accept_loop(x) for x in self.lsocks))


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
        lsock.listen(16)
        lsock.setblocking(False)
        lsocks.append(lsock)
    log(f"game server in ascolto su {', '.join(LISTEN)}:{port}")
    return _Server(lsocks)


@handler(0x138)
def on_select_target(s, p):
    """C->S 0x138: u64 guid della creatura toccata (bersaglio)."""
    s.target = struct.unpack_from("<Q", p)[0] if len(p) >= 8 else 0
    cr = getattr(s, "creatures", {}).get(s.target)
    if cr is not None and cr.dead:
        if s.target in loot.of(s).corpses:
            loot.of(s).open(s.target)
        return
    if cr is not None and cr.friendly:
        quests.of(s).on_talk(cr, log)
        return
    log(f"GS attacco su {s.target:#x}")
    fight(s).start_auto(s.target)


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


@handler(0x442)  # u64 npc, u32: arriva quando si apre il dialogo (nessuna risposta)
def on_quest_talk(s, p):
    pass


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
    """C->S 0x242: u32 button, u32 spell, u8, u16 (a spell dragged on the bar)."""
    if getattr(s, "hero", None) is None or len(p) < 8:
        return
    button, spell = struct.unpack_from("<II", p)
    if skills.set_button(s.hero, button, spell):
        log(f"GS bar: button {button + 1} = {skills.name(spell) if spell else '-'}")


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
    """C->S 0x247: u32 abilita', u64 bersaglio."""
    if getattr(s, "hero", None) is None or len(p) < 12:
        return
    spell, tgt = struct.unpack_from("<IQ", p)
    log(f"GS lancio {skills.name(spell)} ({spell}) su {tgt:#x}")
    if mounts.of(s).on_cast(spell) or pets.of(s).on_cast(spell) or crafting.of(s).on_cast(spell):
        return
    mounts.of(s).dismount("spell cast")
    fight(s).cast(spell, tgt)


@handler(0x50c)
def on_tutorial_step(s, p):
    """C->S 0x50c (0x59afe0): u32 passo del tutorial, u8 fatto. Lo salvo per il prossimo accesso."""
    c = getattr(s, "hero", None)
    if c is None or len(p) < 5:
        return
    step, done = struct.unpack_from("<IB", p)
    steps = set(c.get("tutorial", []))
    steps.add(step) if done else steps.discard(step)
    c["tutorial"] = sorted(steps)
    characters.update(c["id"], tutorial=c["tutorial"])
    log(f"GS tutorial passo {step} {'fatto' if done else 'annullato'}")


@handler(0x30d)
def on_loot(s, p):
    """C->S 0x30d: u64 corpse (tap on a sparkling corpse) -> loot window 0x304."""
    if getattr(s, "hero", None) is None or len(p) < 8:
        return
    loot.of(s).open(struct.unpack_from("<Q", p)[0])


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
    """New look (0x315) for the hero and the Character window."""
    fight(s)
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
                         (0x408, group.on_answer, 1), (0x40a, group.on_quit, 0), (0x40d, group.on_kick, 8),
                         (0x40e, group.on_leader, 8), (0x51b, friends.on_open, 0), (0x51f, friends.on_add, 6),
                         (0x520, friends.on_remove, 9), (0x307, loot.on_assign, 20), (0x30a, loot.on_dice, 13),
                         (0x687, trade.on_action, 12), (0x688, trade.on_offer, 36), *guild.HANDLERS, *auction.HANDLERS):
    handler(_op)(in_world(_fn, _least))


@handler(0x516)
def on_npc_talk(s, p):
    """C->S 0x516 u64 npc: the speech-bubble button (talk to the targeted NPC)."""
    cr = getattr(s, "creatures", {}).get(struct.unpack_from("<Q", p)[0]) if len(p) >= 8 else None
    if cr is not None:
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
    if kind == 1:
        teleport.on_menu_link(s, cr, n, page)
    else:
        teleport.on_menu_script(s, cr, n)


@handler(0x501)
def on_revive_cemetery(s, p):
    """C->S 0x501 (empty): "Revive from cemetery" in the "You are dead!" window: the hero goes to the
    nearest graveyard of its map and stands up there with half of the life (revive after the move:
    like in 1.3, a revive first would be followed by a move-stop with the old position)."""
    cb = fight(s)
    if not cb.dead:
        return
    c = s.hero
    g = teleport.nearest_graveyard(c.get("map", 1), c.get("pos", [0, 0, 0]))
    if g is None:
        cb.revive(0.5)
        return
    log(f"GS revive at graveyard {g[0]}")
    teleport.go(s, g[6], (g[1], g[2], g[3]), lambda: cb.revive(0.5))


@handler(0xaca)
def on_revive_here(s, p):
    """C->S 0xaca u32 0: "Revive here for N Hero Emblems!"."""
    if getattr(s, "hero", None) is not None:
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
        quests.of(s).use_object(target)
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
    """C->S 0x689: "Reset All Dungeons" (nothing is kept per dungeon here)."""
    chat.system(s, "All dungeons have been reset.")
