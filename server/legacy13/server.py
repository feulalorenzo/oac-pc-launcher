"""Private Order & Chaos server - first version (probe + skeleton).

Frame of the game protocol (worked out from OrderAndChaos.exe, function 0x1400ee410):
    u16 length (header included, little-endian)
    u16 opcode
    payload
The connection is TLS but the client does not check the certificate.
"""
import asyncio
import os
import ssl
import math
import struct
import sys

from common import CERT, KEY, hexdump, log, opname

HOST = "127.0.0.1"
PORT = int(os.environ.get("OAC_PORT", "9001"))


class Session:
    def __init__(self, reader, writer):
        self.r, self.w = reader, writer
        self.peer = writer.get_extra_info("peername")

    def send(self, op, payload=b""):
        pkt = struct.pack("<HH", len(payload) + 4, op) + payload
        if op in QUIET_SEND and op not in QUIET:
            log(f"S->C {opname(op)} (0x{op:03x}) len={len(payload)} id={payload[:8][::-1].hex()}")
        elif op not in QUIET:
            log(f"S->C {opname(op)} (0x{op:03x}) len={len(payload)}\n{hexdump(payload)}")
        self.w.write(pkt)

    async def run(self):
        log(f"connection from {self.peer}")
        buf = b""
        try:
            while True:
                data = await self.r.read(65536)
                if not data:
                    break
                buf += data
                while len(buf) >= 4:
                    ln, op = struct.unpack_from("<HH", buf)
                    if ln < 4:
                        log(f"invalid frame ln={ln}; raw data:\n{hexdump(buf[:256])}")
                        buf = b""
                        break
                    if len(buf) < ln:
                        break
                    payload, buf = buf[4:ln], buf[ln:]
                    if op in QUIET and op not in (0x0d2,):
                        pass
                    elif op in QUIET or op in MOVE_OPS:
                        log(f"C->S {opname(op)} {payload.hex()}")
                    else:
                        log(f"C->S {opname(op)} (0x{op:03x}) len={len(payload)}\n{hexdump(payload)}")
                    await self.dispatch(op, payload)
                await self.w.drain()
        except (ConnectionError, ssl.SSLError) as e:
            log(f"connection error: {e!r}")
        finally:
            log(f"disconnected {self.peer}")
            chat.leave(self)
            if getattr(self, "combat", None):
                try:
                    self.combat.stop_all()
                except Exception:  # noqa: BLE001
                    pass
            save_hero(self)
            self.w.close()

    async def dispatch(self, op, payload):
        h = HANDLERS.get(op)
        if h:
            h(self, payload)


HANDLERS = {}
QUIET = {0x0d2, 0x0d3, 0x108, 0x109}  # ping/pong and statistics (every 0.1 s): not logged
QUIET_SEND = QUIET | {0x102}  # object creation: not logged in full
MOVE_OPS = {0x150, 0x151, 0x152, 0x153}  # movement: logged on one line


def handler(op):
    def deco(fn):
        HANDLERS[op] = fn
        return fn
    return deco


@handler(0x603)  # "Revive from cemetery" in the death window
def on_revive_cemetery(s, p):
    if getattr(s, "combat", None):
        death.on_cemetery(s)


@handler(0x04a)  # u32: green button of the death window in the version without a killer
def on_04a(s, p):
    if getattr(s, "combat", None) and s.combat.dead:
        death.on_revive_here(s)


@handler(0xa02)  # "Revive here" (emblems) in the death window
def on_revive_here(s, p):
    if getattr(s, "combat", None):
        death.on_revive_here(s)


@handler(0x290)  # CMSG_AURA_CANCEL: u32 ability
def on_aura_cancel(s, p):
    if len(p) >= 4 and getattr(s, "usable", None):
        spell = struct.unpack_from("<I", p)[0]
        if spell == s.mounts.mounted:
            s.mounts.dismount("cancelled")
        else:
            s.usable.cancel_buff(spell)


@handler(0x329)  # CMSG_ITEM_USE (0x140103050): u32 slot, u64 item, target (u32 kind, u64 id, ...)
def on_item_use(s, p):
    if len(p) < 24 or getattr(s, "hero", None) is None:
        return
    target = struct.unpack_from("<Q", p, 16)[0]
    if target >> 32 == objects.OBJECT_TYPE:
        use_object(s, target)
    else:
        slot, item = struct.unpack_from("<IQ", p)
        s.usable.on_use(slot, item, target)


def use_object(s, guid):
    """Click on a ground object useful to a quest: gives the quest's item and makes it disappear for a while."""
    o = objects.get(guid)
    if o is None or not o.available():
        return
    hx, _, hz = hero_pos(s.hero)
    if (o.pos[0] - hx) ** 2 + (o.pos[2] - hz) ** 2 > 8.0 ** 2:
        log(f"object {o.name} too far away")
        return
    needs = s.quests.object_needs(o.proto)
    if not needs:
        log(f"object {o.name} (proto {o.proto}): no quest needs it")
        return
    q, item = needs[0]
    if not give_item(s, item, 1):
        log("bag full")
        return
    o.use()
    s.objects.discard(o.guid)
    s.send(0x10c, struct.pack("<Q", o.guid))          # disappears; comes back after o.respawn seconds
    log(f"collected {o.name} (proto {o.proto}) -> {loot.name(item)} for quest {q}")
    s.quests.update_items()
    save_hero(s)


@handler(0x32d)  # tap on a Storage Box (type 9 object): u64 object
def on_storage_open(s, p):
    # S->C 0x32f u8 (0x140104a30): 1 opens the bank window (interface +0x4e8, vfunc +0x80),
    # 0 closes it. The client already knows the bank's slots (items with slot >= 0x103).
    if len(p) < 8:
        return
    o = objects.get(u64(p))
    if o is None or o.kind != objects.STORAGE_BOX:
        log(f"bank: object {u64(p):x} is not a Storage Box")
        return
    hx, _, hz = hero_pos(s.hero)
    if (o.pos[0] - hx) ** 2 + (o.pos[2] - hz) ** 2 > 8.0 ** 2:
        log("bank: too far away")
        return
    s.equipment.send_worn()          # refreshes the grids (+0x1050 = cells of the bank)
    s.send(0x32f, struct.pack("<B", 1))
    log("bank opened")


@handler(0x321)  # CMSG_ITEM_SWAP_BY_SLOT: u32 from, u32 to (dragging between bag and bank)
def on_item_swap(s, p):
    # S->C 0x322 (0x140103fb0): u64 item in "from", u32 from, u64 item in "to" (0 if empty), u32 to;
    # the client checks the items and swaps the two cells (0x140093590)
    if len(p) < 8 or not getattr(s, "hero", None):
        return
    src, dst = struct.unpack_from("<II", p)
    c = s.hero
    ok = lambda x: x in loot.bag_range(c) or x in loot.bank_range(c)
    a = next((i for i in c.get("bag", []) if i["slot"] == src), None)
    b = next((i for i in c.get("bag", []) if i["slot"] == dst), None)
    if a is None or not ok(src) or not ok(dst) or src == dst:
        log(f"swap {src} -> {dst} refused")
        return
    s.send(0x322, struct.pack("<QIQI", loot.item_guid(a), src, loot.item_guid(b) if b else 0, dst))
    a["slot"] = dst
    if b:
        b["slot"] = src
    where = lambda x: "bank" if x in loot.bank_range(c) else "bag"
    log(f"moved {loot.name(a['entry'])}: {where(src)} {src} -> {where(dst)} {dst}"
        + (f" (swapped with {loot.name(b['entry'])})" if b else ""))
    save_hero(s)


@handler(0x2c0)  # learns a rank of a talent: u32 talent
def on_talent_learn(s, p):
    # u32 talent, u32 ranks to add (with + repeated before Confirm)
    if len(p) >= 4 and getattr(s, "talents", None):
        tid = struct.unpack_from("<I", p)[0]
        n = struct.unpack_from("<I", p, 4)[0] if len(p) >= 8 else 1
        s.talents.on_learn(tid, max(1, min(n, 5)))
        save_hero(s)


@handler(0x60c)  # click on an NPC with a dialog: u64 npc -> S->C 0x60d u64 npc, u32 text (String_Menu)
def on_npc_talk(s, p):
    if len(p) < 8:
        return
    g = struct.unpack_from("<Q", p)[0]
    cr = getattr(s, "creatures", {}).get(g)
    menu = cr.menu if cr else 0
    log(f"NPC dialog {g & 0xffffffff} (entry {cr.entry if cr else '?'}): menu {menu}")
    s.send(0x60d, struct.pack("<QI", g, menu))


@handler(0x310)  # click on a merchant: u64 npc -> list 0x315
def on_vendor_open(s, p):
    if len(p) >= 8 and getattr(s, "merchant", None):
        s.merchant.on_open(u64(p))


@handler(0x311)  # buy: u64 npc, u32 0, u32 position in the tab, u32 entry, u32 quantity
def on_vendor_buy(s, p):
    log(f"merchant: buy {p.hex()}")
    if len(p) >= 24 and getattr(s, "merchant", None):
        npc, _, pos, entry, n = struct.unpack_from("<QIIII", p)
        s.merchant.on_buy(npc, pos, entry, n)


@handler(0x313)  # sell: u64 npc, u32 bag slot, u64 item
def on_vendor_sell(s, p):
    log(f"merchant: sell {p.hex()}")
    if len(p) >= 20 and getattr(s, "merchant", None):
        npc, slot, item = struct.unpack_from("<QIQ", p)
        s.merchant.on_sell(npc, slot, item)


@handler(0x316)  # Buy Back tab (also after a purchase): u64 npc -> list 0x317
def on_vendor_buyback_list(s, p):
    if len(p) >= 8 and getattr(s, "merchant", None):
        s.merchant.send_buyback()


@handler(0x318)  # buy back (Buy Back tab): u64 npc, u64 item sold
def on_vendor_buyback(s, p):
    log(f"merchant: buy back {p.hex()}")
    if len(p) >= 16 and getattr(s, "merchant", None):
        npc, item = struct.unpack_from("<QQ", p)
        s.merchant.on_buyback(npc, item)


@handler(0x330)  # buys slots (inventory): u32 kind, u32 col 2, u32 new capacity
def on_storage_buy(s, p):
    log(f"slots: buy {p.hex()}")
    if len(p) >= 12 and getattr(s, "storage", None):
        s.storage.on_buy(*struct.unpack_from("<III", p))


@handler(0x60e)  # option of the NPC dialog: u64 npc, u32 script, u32
def on_npc_script(s, p):
    if len(p) >= 12:
        npc, script = struct.unpack_from("<QI", p)
        log(f"NPC dialog {npc & 0xffffffff}: chosen action {script} ({p.hex()})")
        if getattr(s, "teleport", None):
            s.teleport.on_menu_script(npc, script)


@handler(0x60f)  # link_menu=0 in the NPC dialog (u64 npc)
def on_npc_link0(s, p):
    log(f"NPC dialog: link 0 {p.hex()}")


@handler(0x610)  # the client asks permission to show an NPC menu with options (u64 npc)
def on_npc_610(s, p):
    # S->C 0x611 (0x14010e740 -> 0x140247680): u8 1 = show, u64 npc (it must be that of the dialog)
    if len(p) >= 8:
        s.send(0x611, struct.pack("<BQ", 1, struct.unpack_from("<Q", p)[0]))


@handler(0x15d)  # Teleporter's map: u32 start, u32 destination
def on_teleport_ask(s, p):
    if len(p) >= 8 and getattr(s, "teleport", None):
        s.teleport.on_ask(*struct.unpack_from("<II", p))


@handler(0x15f)
def on_teleport_confirm(s, p):
    if getattr(s, "teleport", None):
        if len(p) >= 8:
            s.teleport.on_confirm(*struct.unpack_from("<II", p))


@handler(0x327)  # CMSG_ITEM_EQUIP: u32 slot, u64 item, u8, u32 new slot
def on_item_equip(s, p):
    if len(p) >= 17 and getattr(s, "equipment", None):
        src, guid, _, dst = struct.unpack_from("<IQBI", p)
        had = equipment.ranged(s.hero)
        s.equipment.on_equip(src, guid & 0xffffffff, dst)
        has = equipment.ranged(s.hero)
        shoot = combat.AUTO_SHOOT.get(s.hero.get("kind", 1), 58)
        if bool(had) != bool(has):                # ranged weapon put on / taken off: automatic shot
            s.send(0x297 if has else 0x298, struct.pack("<I", shoot))


@handler(0x240)  # ability dragged onto the bar (from the Spells book or from another button)
def on_set_slot(s, p):
    # u32 button (0..5), u32 ability (0 = button emptied), u32, u32 (0x140115510)
    if len(p) < 8 or not getattr(s, "hero", None):
        return
    slot, spell = struct.unpack_from("<II", p)
    if not 0 <= slot < 6 or (spell and spell not in s.known_spells()):
        log(f"button {slot}: ability {spell} refused")
        return
    slots = main_slots(s.hero)
    slots[slot] = spell
    s.hero["slots"] = slots
    save_hero(s)
    log(f"button {slot}: {spells.name(spell) if spell else 'empty'}")


@handler(0x2c4)  # resets the talents
def on_talent_reset(s, p):
    if getattr(s, "talents", None):
        s.talents.on_reset()
        save_hero(s)


@handler(0x0d2)  # CMSG_PING -> SMSG_PONG
def on_ping(s, p):
    s.send(0x0d3, p)


@handler(0x062)  # CMSG_ECHO -> SMSG_ECHO
def on_echo(s, p):
    s.send(0x063, p)


def pstr(s):
    """String of the game protocol: u16 LE length + bytes."""
    b = s.encode("utf-8") if isinstance(s, str) else bytes(s)
    return struct.pack("<H", len(b)) + b


LOGIN_OK = 0x4001


@handler(0x007)  # CMSG_MMORPG_LOGIN -> SMSG_LOGIN_RESP (0x1400e1a00: u32 result, u32 level, token string)
def on_mmorpg_login(s, p):
    s.send(0x006, struct.pack("<II", LOGIN_OK, 0) + pstr("localtoken"))


# ---- characters -------------------------------------------------------------
import json

import tables
import world
import bosses
import dungeon
import stats
import combat
import quests
import talents
import spells
import objects
import loot
import equipment
import teleport
import currency
import merchants
import storage
import usable
import mounts
import wildmounts
import power
import auras
import crafting
import chat
import mail
import skills
import death

VIEW_RADIUS = 60.0
CHARS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "characters.json")


def load_chars():
    try:
        with open(CHARS_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def save_chars(chars):
    os.makedirs(os.path.dirname(CHARS_FILE), exist_ok=True)
    with open(CHARS_FILE, "w", encoding="utf-8") as f:
        json.dump(chars, f, indent=1)


CREATE_OK = 0x5001
PLAYER_TYPE = 0x20a  # high part of the object id: player character (see 0x14009f5b0)


def guid(c):
    return (PLAYER_TYPE << 32) | c["id"]


@handler(0x1c7)  # -> 0x1c8 (0x1400e18f0): string + u32
def on_1c7(s, p):
    s.send(0x1c8, pstr("") + struct.pack("<I", 0))


@handler(0x04c)  # -> 0x04d (0x1400f7190): u32 count + count x (u32 kind, u32 value)
def on_04c(s, p):
    s.send(0x04d, struct.pack("<I", 0))


@handler(0x052)  # -> 0x053 (0x1400f8cc0): u32
def on_052(s, p):
    s.send(0x053, struct.pack("<I", 0))


@handler(0x021)  # CMSG_CHARACTER_CREATE -> 0x022 u32 result (0x5001 = created)
def on_create(s, p):
    """name string, u8 class, u8 sex (0 male, 1 female), u8 race (character_race: 0, 1, 2, 3, 7),
    u8, then 4 u8 of look (skin, hair style, hair colour, face)."""
    n = struct.unpack_from("<H", p)[0]
    name = p[2:2 + n].decode("utf-8", "replace")
    rest = p[2 + n:] + bytes(8)
    chars = load_chars()
    cid = max([c["id"] for c in chars] + [1000]) + 1
    c = {"id": cid, "name": name, "kind": rest[0] or 1, "sex": rest[1], "race": rest[2],
         "looks": list(rest[4:8]), "level": 1, "bag_slots": loot.BAG_START}
    chars.append(c)
    save_chars(chars)
    log(f"created character {name!r} id={cid} class={c['kind']} sex={c['sex']} race={c['race']} look={c['looks']}")
    s.send(0x022, struct.pack("<I", CREATE_OK))


DELETE_OK = 0x5002


@handler(0x023)  # CMSG_CHARACTER_DELETE u64 id + name string (Yes held for 3 s) -> 0x024 (0x1400e3110):
def on_delete(s, p):  # u32 result (0x5002 = deleted) + u32 > 0; then the client asks for the list again
    log(f"character deletion: {p.hex()}")
    cid = struct.unpack_from("<Q", p)[0] & 0xffffffff if len(p) >= 8 else 0
    chars = load_chars()
    left = [c for c in chars if c["id"] != cid]
    if len(left) == len(chars):
        log(f"character {cid} to delete not found")
        s.send(0x024, struct.pack("<II", 0, 0))
        return
    gone = next(c for c in chars if c["id"] == cid)
    save_chars(left)
    log(f"deleted character {gone['name']!r} id={cid}")
    s.send(0x024, struct.pack("<II", DELETE_OK, cid))


def fix_char(c):
    """Characters saved before the creation packet was decoded."""
    k = c.get("kind", 1)
    if k > 0xff:   # the first u32 had been saved whole: class | sex << 8 | race << 16
        c["kind"], c["sex"], c["race"] = k & 0xff, (k >> 8) & 0xff, (k >> 16) & 0xff
    c.setdefault("race", 0)
    c.setdefault("sex", 1)
    c.setdefault("looks", [1, 1, 1, 1])
    return c


# record of list 0x026 (read by 0x1400a1490): id, name, 10 u32 = hero fields in this order,
# 3 floats (position), 24 u32 = other fields (-1 = value read but dropped)
LIST_HEAD = (4, 3, 5, 32, 6, 33, 34, 35, 36, None)
LIST_TAIL = (52, 53, 37, -1, 38, 39, 40, 41, 42, 43, -1, -1, -1, -1, 44, 45, 47, 49, 24, 25, 26, 27, 54, -1)


def char_record(c):
    f = hero_fields(fix_char(c))
    head = [f[i] if i is not None else 1 for i in LIST_HEAD]
    tail = [f[i] if i >= 0 else 0 for i in LIST_TAIL]
    x, y, z = hero_pos(c)
    return (struct.pack("<Q", guid(c)) + pstr(c["name"]) + struct.pack("<10I", *head)
            + struct.pack("<3f", x, y, z) + struct.pack("<24I", *tail))


@handler(0x025)  # CMSG_CHARACTER_LIST -> SMSG_CHARACTER_LIST_RESP 0x026: u32 count + characters (max 10)
def on_char_list(s, p):
    chars = load_chars()[:10]
    s.send(0x026, struct.pack("<I", len(chars)) + b"".join(char_record(c) for c in chars) + struct.pack("<I", 0))


@handler(0x027)  # CMSG_CHARACTER_LOGIN -> SMSG_CHARACTER_LOGIN_RESP 0x028 (0x1400e21c0):
def on_char_login(s, p):  # u32 result (0x4001 ok), u64 character id, u16 map, 3 floats position
    chars = load_chars()
    cid = (struct.unpack_from("<Q", p)[0] & 0xffffffff) if len(p) >= 8 else (chars[0]["id"] if chars else 0)
    c = next((c for c in chars if c["id"] == cid), chars[0] if chars else None)
    if c is None:
        log("character login: no characters")
        return
    log(f"character login {c['name']!r} id={c['id']}")
    s.hero = fix_char(c)
    s.hero_guid = guid(c)
    c["max_hp"] = combat.hero_max_hp(c)
    c["hp"] = c["max_hp"]
    s.creatures = {}
    s.loot = {}
    s.combat = combat.Combat(s)
    s.quests = quests.Quests(s, log)
    s.talents = talents.Talents(s, log)
    s.teleport = teleport.Teleport(s)
    s.merchant = merchants.Merchant(s)
    s.storage = storage.Storage(s)
    s.usable = usable.Usable(s)
    s.mounts = mounts.Mounts(s)
    s.auras = auras.Auras(s)
    s.crafting = crafting.Crafting(s)
    s.mail = mail.Mail(s)
    chat.join(s)
    s.equipment = equipment.Equipment(s, None, free_slot, lambda: (s.combat.on_gear_change() if getattr(s, "combat", None) else None, save_hero(s)))
    c["slots"] = main_slots(c)          # fixes the bar before learning anything else
    s.quests.update_items(silent=True)   # brings the counts in line with the items in the bag
    x, y, z = hero_pos(c)
    s.send(0x028, struct.pack("<IQH3f", LOGIN_OK, guid(c), c.get("map", 1), x, y, z))
    # SMSG_CHARACTER_LOAD_MAP 0x02d (0x1400e2b30): u64 character id, u16 map, 3 floats position
    s.send(0x02d, struct.pack("<QH3f", guid(c), c.get("map", 1), x, y, z))


@handler(0x02e)  # CMSG_CHARACTER_LOAD_MAP_FINISH
def on_load_map_finish(s, p):
    log("the client has finished loading the map")
    c = getattr(s, "hero", None)
    if c:
        # SMSG_CREATE_OBJECT 0x102 (0x1400e5ee0): u64 object id + object data.
        # For the hero the client uses the object created with 0x028 and reads its data (0x140088340).
        s.send(0x102, struct.pack("<Q", guid(c)) + hero_data(c))
        s.send(0x242, spell_init(c))
        # again after the game interface has been created (the first one may arrive before the HUD)
        asyncio.get_running_loop().call_later(6, lambda: s.send(0x242, spell_init(c)))
        s.usable.send_auras()
        if s.mounts.mounted:                 # after a teleport the hero stays in the saddle
            s.mounts.interrupt("teleport")
            s.mounts.mount(s.mounts.mounted)
        s.send(0x054, death.cost_packet())
        s.map_loading = False
        death.on_map_loaded(s)
        dungeon.on_map_loaded(s)
        s.combat.send_stats()            # Attributes tab
        # creatures nearby (the client's original tables)
        s.creatures = {}
        for cr in world.creatures_near(c.get("map", 1), hero_pos(c), VIEW_RADIUS, dungeon.legend_here(c)):
            send_creature(s, cr)
        log(f"{len(s.creatures)} creatures sent")
        s.objects = set()
        send_objects(s)
        s.quests.sync_objects(reset=True)
        for it in c.setdefault("bag", []):
            if (it["slot"] not in loot.bag_range(c) and it["slot"] not in equipment.EQUIP_SLOTS
                    and it["slot"] not in loot.bank_range(c)):
                it["slot"] = -1
                it["slot"] = free_slot(c)
            if it["slot"] not in equipment.EQUIP_SLOTS:
                s.send(0x102, struct.pack("<Q", loot.item_guid(it)) + loot.item_data(it))
        s.equipment.send_worn()       # items worn (0x32e: the client updates the look too)


def send_creature(s, cr):
    """0x102 of a creature; a caught mount slumps again (0x204) and, if the loot belongs to
    this session, glitters again (0x305 after 0x204, which clears the glitter)."""
    s.creatures[cr.guid] = cr
    s.send(0x102, struct.pack("<Q", cr.guid) + cr.data())
    if getattr(cr, "captured", False):
        s.send(0x106, combat.status(cr.guid, cr.level, 0, cr.max_hp))      # life 0: it slumps
        s.send(0x204, struct.pack("<Q", cr.guid))
        if cr.guid in s.loot:
            s.send(0x305, struct.pack("<QI", cr.guid, 1))


def hero_pos(c):
    return tuple(c.get("pos", (0.0, 0.0, 0.0)))


def on_move(s, p):
    """CMSG_MOVE_START/STOP/TURN_DIR/JUMP: u64 character id, float x, y, z, float angle, ..."""
    c = getattr(s, "hero", None)
    if c is None or len(p) < 24:
        return
    x, y, z, o = struct.unpack_from("<4f", p, 8)
    if getattr(s, "map_loading", False):
        return              # teleport in progress: the client's old position is no longer valid
    if all(math.isfinite(v) for v in (x, y, z, o)):
        c["pos"], c["facing"] = [x, y, z], o
        refresh_view(s)
        if getattr(s, "teleport", None):
            s.teleport.on_move()
            s.usable.on_move()
            s.crafting.on_move()
            s.mounts.on_move()
            s.combat.on_move()


def refresh_view(s):
    """Creatures and objects around the hero: sends those that came within the radius, removes (0x10c) the
    creatures that went beyond 1.5 x the radius (alive and with no loot to collect)."""
    c = getattr(s, "hero", None)
    if c is None or not hasattr(s, "objects"):
        return
    near = world.creatures_near(c.get("map", 1), hero_pos(c), VIEW_RADIUS, dungeon.legend_here(c))
    for cr in near:
        if cr.guid not in s.creatures:
            send_creature(s, cr)
    keep = {cr.guid for cr in world.creatures_near(c.get("map", 1), hero_pos(c), VIEW_RADIUS * 1.5, dungeon.legend_here(c))}
    for g, cr in list(s.creatures.items()):
        if g not in keep and not cr.dead and g not in s.loot:
            del s.creatures[g]
            s.send(0x10c, struct.pack("<Q", g))
    send_objects(s)


Session.refresh_view = refresh_view


def send_objects(s):
    """Clickable objects on the ground within VIEW_RADIUS not sent yet (0x102 with an id of type 0x12)."""
    c = getattr(s, "hero", None)
    if c is None or not hasattr(s, "objects"):
        return
    new = [o for o in objects.near(c.get("map", 1), hero_pos(c), VIEW_RADIUS) if o.guid not in s.objects]
    for o in new:
        s.objects.add(o.guid)
        s.send(0x102, struct.pack("<Q", o.guid) + o.data())
    if new:
        log(f"sent {len(new)} ground objects: {sorted({o.name for o in new})}")


for _op in MOVE_OPS:
    handler(_op)(on_move)


@handler(0x151)  # CMSG_MOVE_STOP: updates the position and saves it
def on_move_stop(s, p):
    on_move(s, p)
    save_hero(s)


def save_hero(s):
    """Writes the hero's position, direction, level and experience to data/characters.json."""
    c = getattr(s, "hero", None)
    if c is None or "pos" not in c:
        return
    chars = load_chars()
    for e in chars:
        if e["id"] == c["id"]:
            e["pos"], e["facing"] = c["pos"], c.get("facing", 0.0)
            e["map"] = c.get("map", 1)
            e["level"], e["xp"] = c.get("level", 1), c.get("xp", 0)
            e["money"], e["bag"] = c.get("money", 0), c.get("bag", [])
            e["next_item"] = c.get("next_item", 1)
            e["quests"], e["quests_done"] = c.get("quests", {}), c.get("quests_done", [])
            e["quest_slots"] = c.get("quest_slots", {})
            e["dungeon_mode"] = c.get("dungeon_mode", 0)
            e["legend_week"], e["legend_done"] = c.get("legend_week", ""), c.get("legend_done", 0)
            e["talents"], e["slots"] = c.get("talents", {}), c.get("slots", [])
            e["bag_slots"] = loot.bag_slots(c)
            e["bank_slots"] = loot.bank_slots(c)
            e["currency"] = c.get("currency", {})
            e["buffs"] = c.get("buffs", [])
            e["learned"] = c.get("learned", [])
            e["ranks"] = c.get("ranks", {})
            save_chars(chars)
            log(f"position saved {c['name']!r}: {[round(v, 2) for v in c['pos']]}")
            return


Session.save = save_hero


@handler(0x912)
def on_912(s, p):
    s.send(0x913, struct.pack("<I", 0))


# starting abilities by class: see skills.py (starting one + level 1 and 3 books, ranks from the books)
BASE_SPELLS = [108, 7585]   # 108 automatic attack, 7585 change target


def hero_spells(c):
    out = BASE_SPELLS + skills.level_spells(c)
    if equipment.ranged(c):                       # automatic shot (58 bow, 89 wand)
        out = out + [combat.AUTO_SHOOT.get(c.get("kind", 1), 58)]
    out = out + [x for x in talents.spells_of(c) if x not in out]
    out = [skills.upgrade(c, x) for x in out]     # higher ranks learnt from the books
    return out + [x for x in c.get("learned", []) if x not in out]   # mounts, riding (mounts.py)


def main_slots(c):
    """6 buttons of the bar: 0 = automatic attack, then the active abilities (saved in "slots")."""
    sp = hero_spells(c)
    slots = [skills.upgrade(c, x) for x in c.get("slots", [])]
    slots = [x if x in sp else 0 for x in slots][:6]
    if not slots:
        slots = ([108] + [x for x in sp if x not in BASE_SPELLS and not spells.passive(x)
                          and x not in combat.AUTO_SHOOT.values()])[:6]
    return (slots + [0] * 6)[:6]


def place_spell(s, spell, old=None):
    """Puts an ability just learnt on the bar (in place of the previous rank or in the first free one)."""
    slots = main_slots(s.hero)
    if spell in slots:
        return
    i = slots.index(old) if old in slots else next((k for k in range(1, 6) if not slots[k]), None)
    if i is None:
        return
    slots[i] = spell
    s.hero["slots"] = slots
    s.send(0x241, struct.pack("<IIBH", i, spell, 0, 0))
    log(f"{spells.name(spell)} on button {i}")


def unplace_spell(s, spell):
    slots = main_slots(s.hero)
    if spell in slots:
        i = slots.index(spell)
        slots[i] = 0
        s.hero["slots"] = slots      # the client removes the button by itself with 0x298


Session.place_spell = place_spell
Session.unplace_spell = unplace_spell
Session.starter_spells = lambda s: skills.level_spells(s.hero)
Session.known_spells = lambda s: hero_spells(s.hero)


def spell_init(c):
    # SMSG_SPELL_INIT 0x242 (0x140116540)
    sp = hero_spells(c)
    d = struct.pack("<H", len(sp)) + b"".join(struct.pack("<I", x) for x in sp)  # known abilities
    d += talents.Talents(type("S", (), {"hero": c})(), None).block()   # 0x1401160e0: trees and talents
    d += struct.pack("<III", 0, 0, 0)                                    # 0x1401163a0: three empty lists
    # slot 0 = large button (automatic attack, treated separately by the client in 0x140184640)
    main = main_slots(c)
    d += b"".join(struct.pack("<IBH", x, 0, 0) for x in main)           # 6 ability buttons (+0x8f18)
    d += struct.pack("<IBH", 0, 0, 0) * 32                               # 32 shortcuts (+0x8f48)
    return d

# character_race.tbl: race id -> (male model, female model) in columns 3 and 4
RACES = {r[0]: (r[3], r[4]) for r in tables.load("character_race")[1]}


def race_display(race, sex):
    m, f = RACES.get(race, RACES[0])
    return f if sex else m


def hero_fields(c):
    """Fields of the object (one u32 per index, [obj+0x18]+idx*4). Meaning worked out from the client:
    3 level, 4 kind (as in the list), 7/8 current/maximum life, 10/11 current/maximum mana,
    19 running speed (float) and 20 its bonus (float, <= -1 blocks movement), 21/22 second
    speed (float), 23 block flags (0x18012 = stunned/rooted), 52/53 current/next experience."""
    f = [0] * 0x4b
    f[0] = PLAYER_TYPE
    for idx in (5, 6, 32, 33, 34, 35, 36):   # as in the character list (char_record)
        f[idx] = 1
    f[3] = c.get("level", 1)
    # the client reads the class from field 32 and the sex from field 4: the class label in the
    # character selection uses index 2*field32 + field4 (0x1401e4050: Warrior/Mage/Ranger/Monk, m/f)
    f[4] = c.get("sex", 0)
    # 5 race, 6 model (creaturedisplayinfo: with an id that does not exist the client uses a fallback
    # model, with 0 it crashes); 4 sex, 32 class; 33..36 skin, hair style, hair colour, face
    f[5], f[6] = c.get("race", 0), race_display(c.get("race", 0), c.get("sex", 0))
    f[32] = c.get("kind", 1)
    f[33:37] = (list(c.get("looks", [])) + [1, 1, 1, 1])[:4]
    f[7], f[8] = c.get("hp", 250), c.get("max_hp", 250)
    f[10], f[11] = min(c.get("mp", power.start_value(c)), power.max_of(c)), power.max_of(c)
    fl = lambda x: struct.unpack("<I", struct.pack("<f", x))[0]
    f[19] = fl(6.0); f[20] = fl(0.0)
    f[21] = fl(6.0); f[22] = fl(0.0)
    f[52] = c.get("xp", 0); f[53] = combat.xp_next(f[3])
    f[talents.FIELD_POINTS] = talents.free_points(c)   # talent points to spend
    for k, v in equipment.visible_fields(c).items():   # look of the equipment worn
        f[k] = v
    f[54] = c.get("money", 0)
    for k, v in crafting.fields(c, hero_spells(c)).items():   # tab of the profession
        f[k] = v   # money in copper (100 = 1 silver, 10000 = 1 gold); 58 blue gems, 72 emblems
    for k, v in currency.hero_fields(c).items():   # other currencies (emblems, blue gems, ...)
        f[k] = v
    return f


def hero_data(c):
    """Format read by 0x140088340 -> 0x1400a6c20 -> 0x1400bd4b0."""
    f = hero_fields(c)
    x, y, z = hero_pos(c)
    o = c.get("facing", 0.0)  # angle of the movement packets; direction = (sin, 0, -cos)
    d = struct.pack("<IQ6fI", c.get("map", 1), 0, x, y, z, math.sin(o), 0.0, -math.cos(o), 0)  # position (0x140096f20)
    d += struct.pack("<30I", *f[1:31])
    d += bytes([0, 0, 0]) + struct.pack("<II", 0, 0)        # u8, u8 flag, u8, u32, number of entries (0)
    d += pstr(c["name"]) + pstr(c["name"])
    d += struct.pack("<44I", *f[31:0x4b])
    d += struct.pack("<18I", *(f[i] for i in (37, 38, 39, 40, 41, 42, 43, 44, 45, 24, 25, 47, 26, 27, 49, 28, 29, 51)))
    # 0x140082030: 66 u32 of statistics (still zero). From the Attributes tab: 3 life regeneration
    # every 8 s, 4 strength, 5 agility, 6 stamina, 7 wisdom
    d += bytes(66 * 4)
    # container (0x140093a60): u32 bag capacity (+0x1048), u32 bank (+0x104c), u32 cells of the
    # bag active in the type 1 grids (+0x1050, e.g. the merchant's Sell tab: 0x140077c40 uses them
    # as the number of cells, 0 becomes 1 = only the first cell can be tapped), u32 (+0x1054),
    # then u8 number of items + (u64 id, item data); the items arrive later with 0x102
    d += struct.pack("<IIII", loot.bag_slots(c), loot.bank_slots(c), loot.store_cells(c), 0) + bytes(1)
    # quest log (0x140088340): the client reads the number of quests 8 bytes after the end of the bag
    # block (checked with the debugger: read at offset 728 instead of 720)
    d += bytes(8) + quests.Quests(type("S", (), {"hero": c})(), None).hero_block()
    return d + bytes(4096)                                  # the rest still zero


LIVE = []           # open sessions
DEV_CMD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "cmd.txt")


async def dev_commands():
    """Commands for the tests (written in data/cmd.txt, run and deleted): "hp N" sets the hero's
    life to N (0 = dies), "raw OP HEX" sends a packet (G = the hero's guid),
    "currency ID N" adds N of currency ID."""
    while True:
        await asyncio.sleep(1)
        try:
            if not os.path.exists(DEV_CMD):
                continue
            with open(DEV_CMD, encoding="utf-8") as f:
                cmds = f.read().splitlines()
            os.remove(DEV_CMD)
            for line in filter(None, (x.strip() for x in cmds)):
                log(f"test command: {line}")
                for s in [x for x in LIVE if getattr(x, "combat", None)]:
                    w = line.split()
                    if w[0] == "raw":            # raw OP HEX ("G" = the hero's guid, 8 bytes)
                        s.send(int(w[1], 16), bytes.fromhex("".join(w[2:]).replace(
                            "G", struct.pack("<Q", s.hero_guid).hex())))
                    if w[0] == "aggro":          # the nearest monster attacks the hero
                        foes = [cr for cr in s.creatures.values() if not cr.dead and not cr.friendly]
                        if foes:
                            cr = min(foes, key=lambda cr: combat.dist2(cr.pos, s.combat.hero_pos()))
                            log(f"aggro: {cr.entry} at {combat.dist2(cr.pos, s.combat.hero_pos()) ** 0.5:.0f} m")
                            s.combat.aggro(cr)
                    if w[0] == "walk":           # walk DX DZ: the nearest monster runs by (DX, DZ)
                        foes = [cr for cr in s.creatures.values() if not cr.dead]
                        if foes:
                            cr = min(foes, key=lambda cr: combat.dist2(cr.pos, s.combat.hero_pos()))
                            x, y, z = cr.pos
                            t = (x + float(w[1]), y, z + float(w[2]))
                            log(f"walk: {cr.entry} from {cr.pos} to {t}")
                            asyncio.ensure_future(s.combat.run_to(cr, lambda t=t: t, 0.3))
                    if w[0] == "currency":       # currency ID N
                        currency.give(s, int(w[1]), int(w[2]), "test command")
                    if w[0] == "quest":          # quest N: accepts quest N without requirements (tests)
                        q = int(w[1])
                        s.quests.send_accept(q)
                        s.quests.refresh()
                    if w[0] == "give":           # give ITEM [N]
                        give_item(s, int(w[1]), int(w[2]) if len(w) > 2 else 1)
                    if w[0] == "go":             # go MAP X Y Z
                        s.teleport.go(int(w[1]), tuple(float(v) for v in w[2:5]))
                    if w[0] == "learn":          # learn ABILITY
                        s.mounts.learn(int(w[1]))
                    if w[0] == "fields" and len(w) >= 3:   # fields A B [V]: fields A..B = V (or i) (tests)
                        a, b = int(w[1]), int(w[2])
                        v = (lambda i: int(w[3])) if len(w) > 3 else (lambda i: i)
                        s.send(0x10e, combat.value_update(s.hero_guid, {i: v(i) for i in range(a, b + 1)}))
                    if w[0] == "xp":             # xp N: experience (levels up as in the game)
                        s.combat.give_xp(int(w[1]))
                    if w[0] == "hit":            # hit N: N damage to the target (tests)
                        cr = s.combat.creature(s.combat.target)
                        if cr:
                            s.combat.hit(cr, dmg=int(w[1]), what="test command", crit_ok=False)
                    if w[0] == "boss":           # the nearest boss attacks the hero
                        foes = [cr for cr in s.creatures.values() if not cr.dead and bosses.is_boss(cr)]
                        if foes:
                            s.combat.aggro(min(foes, key=lambda cr: combat.dist2(cr.pos, s.combat.hero_pos())))
                    if w[0] == "catch":          # catch [PERCENTAGE]: trap on the current target (tests)
                        tgt = s.combat.target
                        wm = wildmounts.ACTIVE.get(s.hero.get("map", 1))
                        if wm and (tgt is None or tgt not in s.creatures or not wildmounts.is_wild(s.creatures[tgt])):
                            tgt = wm.cr.guid                 # without a target: the wild mount of the map
                        s.mounts.capture(tgt, int(w[1]) if len(w) > 1 else 100, anywhere=True)
                    if w[0] == "wild":           # wild [CREATURE]: new wild mount on the map, the hero goes there
                        m = s.hero.get("map", 1)
                        if m in wildmounts.SPAWNS:
                            wildmounts.remove(m, "replaced (test command)")
                            x, y, z = wildmounts.spawn(m, int(w[1]) if len(w) > 1 else None).cr.pos
                            s.teleport.go(m, (x + 8, y + 2, z))
                    if w[0] == "hp":
                        s.combat.set_hero_hp(int(w[1]))
                        if s.hero["hp"] <= 0:
                            s.combat.hero_died()
        except Exception as e:  # noqa: BLE001
            log(f"test command error: {e!r}")


async def main():
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(CERT, KEY)

    async def on_conn(r, w):
        s = Session(r, w)
        LIVE.append(s)
        try:
            await s.run()
        finally:
            LIVE.remove(s)

    asyncio.ensure_future(dev_commands())
    asyncio.ensure_future(wildmounts.run(lambda: list(LIVE)))

    srv = await asyncio.start_server(on_conn, HOST, PORT, ssl=ctx)
    log(f"game server listening on {HOST}:{PORT} (TLS)")
    import lobby
    import webserver
    await webserver.start_web()
    await lobby.start_lobby(webserver.LOBBY_PORT)
    async with srv:
        await srv.serve_forever()


@handler(0x108)  # the client asks for the statistics of the Attributes tab (stats.py)
def on_stats_request(s, p):
    if getattr(s, "hero", None):
        s.send(0x109, stats.packet(s.hero))


@handler(0x332)  # CMSG_SORT_ITEMS: u8 1 = bag, 0 = Storage Box (loot.sort_items)
def on_sort_items(s, p):
    if not getattr(s, "hero", None):
        return
    where = p[0] if p else 1
    rng = loot.bag_range(s.hero) if where == 1 else loot.bank_range(s.hero)
    n = loot.sort_items(s, rng)
    log(f"sorting {'bag' if where == 1 else 'storage'} ({where}): {n} moves")
    s.save()


@handler(0x709)  # CMSG_SET_DUNGEON_MODE: u8 0 Normal / 1 Legend -> 0x70a (dungeon.py)
def on_dungeon_mode(s, p):
    if getattr(s, "hero", None) and p:
        dungeon.on_set_mode(s, p[0])


@handler(0x704)  # CMSG_RESET_ALL_DUNGEONS (empty): answer not known, the dungeons have no progress yet
def on_reset_dungeons(s, p):
    log("reset of all dungeons requested")


@handler(0x200)  # CMSG_ATTACK_START: u32 (the client sends it with the attack button on a hostile target)
def on_attack_start(s, p):
    if getattr(s, "combat", None):
        cr = s.combat.creature(s.combat.target)
        log(f"automatic attack on {s.combat.target & 0xffffffff}: {'ok' if cr else 'no target'}")
        if cr is not None and not cr.dead and not cr.friendly:
            s.combat.start_auto(cr)


@handler(0x201)  # CMSG_CHANGE_TARGET: u64 target
def on_change_target(s, p):
    if getattr(s, "combat", None) and len(p) >= 8:
        s.combat.on_change_target(struct.unpack_from("<Q", p)[0])


@handler(0x243)  # CMSG_SPELL_CAST: u32 ability, u64 target
def on_spell_cast(s, p):
    if getattr(s, "combat", None) and len(p) >= 12:
        spell, tgt = struct.unpack_from("<IQ", p)
        if s.mounts.on_cast(spell) or s.crafting.on_cast(spell):
            return
        s.mounts.dismount("ability cast")
        s.combat.on_cast(spell, tgt)


@handler(0x400)  # CMSG_CHAT
def on_chat(s, p):
    chat.on_chat(s, p)


@handler(0x606)  # mail: mailbox, reading, sending, collecting, deleting (see mail.py)
def on_mail(s, p):
    if getattr(s, "mail", None):
        s.mail.on_packet(p)


@handler(0x244)  # CMSG_SPELL_CANCEL
def on_spell_cancel(s, p):
    if getattr(s, "mounts", None):
        s.mounts.interrupt("cancelled by the client")
        s.crafting.interrupt("cancelled by the client")


MONEY = 54   # hero field with the money


def give_money(s, amount):
    s.hero["money"] = s.hero.get("money", 0) + amount
    s.send(0x10e, combat.value_update(s.hero_guid, {MONEY: s.hero["money"]}))


Session.give_money = give_money


@handler(0x500)  # CMSG_QUEST_QUEST_STATUS: u64 creature -> 0x50a
def on_quest_status(s, p):
    if getattr(s, "quests", None) and len(p) >= 8:
        s.quests.on_status(u64(p))


@handler(0x501)  # CMSG_QUEST_GET_QUESTS: click on an NPC -> 0x50b
def on_quest_get(s, p):
    log(f"quest request: {p.hex()}")
    if getattr(s, "quests", None) and len(p) >= 8:
        s.quests.on_talk(u64(p))


@handler(0x502)  # CMSG_QUEST_ACCEPT_QUEST
def on_quest_accept(s, p):
    log(f"accept quest: {p.hex()}")
    if getattr(s, "quests", None):
        q, npc = quest_args(p)
        s.quests.on_accept(q, npc)


@handler(0x503)  # CMSG_QUEST_FINISH_QUEST
def on_quest_finish(s, p):
    log(f"hand in quest: {p.hex()}")
    if getattr(s, "quests", None):
        q, npc = quest_args(p)
        choice = struct.unpack_from("<I", p, 12)[0] if len(p) >= 16 else None
        s.quests.on_finish(q, npc, None if choice == 0xffffffff else choice)


@handler(0x504)  # CMSG_QUEST_DROP: u32 place in the log, u32 quest -> 0x511
def on_quest_drop(s, p):
    log(f"drop quest: {p.hex()}")
    if getattr(s, "quests", None) and len(p) >= 8:
        s.quests.on_drop(*struct.unpack_from("<II", p))


def quest_args(p):
    """u64 npc + u32 quest or u32 quest (+ u64 npc): recognised by the type in the id."""
    if len(p) >= 12 and struct.unpack_from("<I", p, 4)[0] == world.CREATURE_TYPE:
        return struct.unpack_from("<I", p, 8)[0], u64(p)
    q = struct.unpack_from("<I", p)[0] if len(p) >= 4 else 0
    return q, (u64(p, 4) if len(p) >= 12 else None)


def u64(p, o=0):
    return struct.unpack_from("<Q", p, o)[0] if len(p) >= o + 8 else 0


@handler(0x300)  # CMSG_LOOT: click on the corpse -> SMSG_LOOT_RESPONSE 0x301
def on_loot(s, p):
    corpse = u64(p)
    lt = getattr(s, "loot", {}).get(corpse)
    if lt is None:
        log(f"no loot for {corpse:x}")
        s.send(0x301, struct.pack("<QIB", corpse, 0, 0))
        return
    s.loot_open = corpse
    s.send(0x301, loot_response(corpse, lt))


def loot_response(corpse, lt):
    items = [(i, it) for i, it in enumerate(lt["items"]) if it]
    d = struct.pack("<QIB", corpse, lt["money"], len(items))
    for i, it in items:
        d += struct.pack("<Q", 0) + loot.item_data(it, slot=i) + struct.pack("<I", i)
    return d


def free_slot(c):
    used = {it["slot"] for it in c.get("bag", [])}
    return next((i for i in loot.bag_range(c) if i not in used), None)


def give_item(s, entry, count):
    """Puts the item in the bag (adds it to the stack if possible). Returns False if it is full."""
    c = s.hero
    bag = c.setdefault("bag", [])
    stack = loot.ITEMS[entry][25] or 1
    for it in bag:
        if it["entry"] == entry and it["count"] < stack:
            add = min(count, stack - it["count"])
            it["count"] += add
            count -= add
            s.send(0x10c, struct.pack("<Q", loot.item_guid(it)))   # creates the item again with the new quantity
            s.send(0x102, struct.pack("<Q", loot.item_guid(it)) + loot.item_data(it))
            if not count:
                if getattr(s, "quests", None):
                    s.quests.on_item(entry)
                return True
    slot = free_slot(c)
    if slot is None:
        return False
    it = {"id": c.get("next_item", 1), "entry": entry, "count": count, "slot": slot}
    c["next_item"] = it["id"] + 1
    bag.append(it)
    s.send(0x102, struct.pack("<Q", loot.item_guid(it)) + loot.item_data(it))
    log(f"into the bag: {loot.name(entry)} x{count} (slot {slot})")
    if getattr(s, "quests", None):
        s.quests.on_item(entry)
    return True


def take_item(s, entry, count):
    """Takes up to count items of the given entry from the bag (e.g. handing in a quest)."""
    bag = s.hero.setdefault("bag", [])
    for it in [x for x in bag if x["entry"] == entry and x["slot"] in loot.bag_range(s.hero)]:
        if count <= 0:
            break
        n = min(count, it["count"])
        it["count"] -= n
        count -= n
        s.send(0x10c, struct.pack("<Q", loot.item_guid(it)))
        if it["count"]:
            s.send(0x102, struct.pack("<Q", loot.item_guid(it)) + loot.item_data(it))
        else:
            bag.remove(it)
    log(f"taken from the bag: {loot.name(entry)}")


Session.take_item = take_item
Session.give_item = give_item


def take_item_at(s, it, n):
    """Takes n pieces from a given item of the bag (sale)."""
    it["count"] -= n
    s.send(0x10c, struct.pack("<Q", loot.item_guid(it)))
    if it["count"] > 0:
        s.send(0x102, struct.pack("<Q", loot.item_guid(it)) + loot.item_data(it))
    else:
        s.hero["bag"].remove(it)


Session.take_item_at = take_item_at


@handler(0x303)  # CMSG_LOOT_ITEM: u64 corpse, u32 position (0xffffffff = money / take all)
def on_loot_item(s, p):
    corpse = u64(p) or getattr(s, "loot_open", 0)
    lt = getattr(s, "loot", {}).get(corpse)
    if lt is None or len(p) < 12:
        return
    idx = struct.unpack_from("<I", p, 8)[0]
    # SMSG_LOOT_REMOVED 0x304: u64 corpse, u32 position (-1 = money), u64 who collects
    if idx == 0xffffffff:
        if lt["money"]:
            s.hero["money"] = s.hero.get("money", 0) + lt["money"]
            log(f"money collected: {lt['money']} (total {s.hero['money']})")
            s.send(0x10e, combat.value_update(s.hero_guid, {MONEY: s.hero["money"]}))
            lt["money"] = 0
            s.send(0x304, struct.pack("<QIQ", corpse, 0xffffffff, s.hero_guid))
        take = range(len(lt["items"]))
    else:
        take = [idx]
    for i in take:
        if 0 <= i < len(lt["items"]) and lt["items"][i]:
            it = lt["items"][i]
            if give_item(s, it["entry"], it["count"]):
                lt["items"][i] = None
                s.send(0x304, struct.pack("<QIQ", corpse, i, s.hero_guid))
    if not lt["money"] and not any(lt["items"]) and not lt.get("empty"):
        lt["empty"] = True
        s.send(0x305, struct.pack("<QI", corpse, 0))   # empty: it stops glittering
        if lt.get("capture"):                           # caught mount collected: it disappears
            cr = s.creatures.get(corpse)
            if cr is not None:
                s.mounts.on_claimed(cr)
    if getattr(s, "quests", None):
        s.quests.update_items()                         # quest items collected
    save_hero(s)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(0)

