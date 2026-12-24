"""Mail between characters, ported from the 1.3 server (same commands, new opcodes).

Packets (libGame 4.2.5; str = u16 length + UTF-8 bytes):
  C->S 0x50e  u32 command, then:
     0  open the mailbox / list: u8 ?, u32 character                     -> 0x50f 0 (list)
     1  read: u32 character, u32 letter                                  -> 0x50f 1 (letter)
     2  send: str recipient, then a letter (format below)                -> 0x50f 2 (u32 result)
     5  take an attachment: u32 char, u32 letter, u32 item id, u32 entry, u32 count
                                                                         -> 0x50f 5 (u32 result, u32 entry, u32 count, u32 letter)
     6  delete: u32 char, u32 letter                                     -> 0x50f 6 (u32 result)
     7  take the money: u32 char, u32 letter                             -> 0x50f 7 (u32 result, u32 letter)
     0xb..0x11 the guild mailbox and diplomacy (guildrivals.py)
  S->C 0x50f  u32 command, then (parsed at 0x32f258):
     0/8  u32 n (at most 20), n x (u32 letter, u32 kind, str sender, str subject, 4 x u32 (0x332d28)):
          u32 read (1 = read: the head icon 0x2fe85c shows ui_head_mail_unread while any letter has
          another value, ui_head_mail_readed when all are 1), u32 has attachments, u32 seconds left,
          u32 send time (shown as "%Y-%m-%d %H:%M", 0x402f6c)
     1    u32 result (0x1000 = error), letter (0x332fe4):
          u32 id, u32 kind, u32 ?, u32 sender id, str sender, str subject, str text,
          u32 n attachments, u32 seconds left, u32 ?, u32 copper, u32 ?, u32 ?,
          20 x u32 (when sending: 5..9 = bag slots of the attachments, 0xffffffff = empty),
          n x attachment: u32 1, u64 guid, item data   (or u32 0, u32 entry, u32 count)
     With result 0 the client asks again for the list and the letter.
Letters live in data/mail.json for 30 days.
"""
import json
import os
import struct
import time

import characters
import chat
import items
import loot
from common import log

FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "mail.json")
LIFETIME = 30 * 24 * 3600
MAX_TEXT = 500
ERR = 0x6010
BAG_FULL = 0x6001
GUID_BASE = 0x7F000000   # ids of the attachments shown in a letter (never the bag's)
OP_C, OP_S = 0x50e, 0x50f


def pstr(s):
    b = s.encode("utf-8")
    return struct.pack("<H", len(b)) + b


def rstr(p, o):
    n = struct.unpack_from("<H", p, o)[0]
    return p[o + 2:o + 2 + n].decode("utf-8", "replace"), o + 2 + n


def _load():
    try:
        with open(FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"next_id": 1, "mails": []}


def _save(db):
    os.makedirs(os.path.dirname(FILE), exist_ok=True)
    tmp = FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=1)
    os.replace(tmp, FILE)


def _clean(db):
    now = time.time()
    db["mails"] = [m for m in db["mails"] if m["expires"] > now]


def mailbox(char_id):
    db = _load()
    _clean(db)
    return sorted((m for m in db["mails"] if m["to"] == char_id), key=lambda m: -m["id"])


def deliver(to_id, from_id, from_name, title, body, money=0, its=(), kind=0):
    """A letter in to_id's mailbox; the recipient is told if online."""
    db = _load()
    _clean(db)
    m = {"id": db["next_id"], "to": to_id, "from": from_id, "from_name": from_name, "kind": kind,
         "title": title, "body": body, "money": money, "items": list(its),
         "sent": int(time.time()), "expires": int(time.time()) + LIFETIME, "read": False}
    db["next_id"] += 1
    db["mails"].append(m)
    _save(db)
    log(f"GS mail {m['id']}: {from_name} -> {to_id} {title!r} copper {money} items {its}")
    other = chat.ONLINE.get(to_id)
    if other is not None:
        chat.system(other, f"You have new mail from {from_name}.")
        of(other).send_list(8)
    return m


def _find_char(name):
    name = name.strip().lower()
    return next((c for c in characters._load() if c["name"].lower() == name), None)


def _update(mail_id, fn):
    db = _load()
    for m in db["mails"]:
        if m["id"] == mail_id:
            r = fn(db, m)
            _save(db)
            return r
    return None


def list_record(m):
    left = max(0, m["expires"] - int(time.time()))
    d = struct.pack("<II", m["id"], m.get("kind", 0)) + pstr(m["from_name"]) + pstr(m["title"])
    sent = m.get("sent", m["expires"] - LIFETIME)
    return d + struct.pack("<4I", 1 if m["read"] else 0, 1 if (m["items"] or m["money"]) else 0, left, sent)


class Mail:
    def __init__(self, s):
        self.s = s

    @property
    def me(self):
        return self.s.hero["id"]

    def _mine(self, mail_id):
        return next((m for m in mailbox(self.me) if m["id"] == mail_id), None)

    def send_list(self, cmd=0):
        ms = mailbox(self.me)[:20]
        d = struct.pack("<II", cmd, len(ms)) + b"".join(list_record(m) for m in ms)
        self.s.send(OP_S, d)

    def send_mail(self, m):
        left = max(0, m["expires"] - int(time.time()))
        d = struct.pack("<II", 1, 0)
        d += struct.pack("<IIII", m["id"], m.get("kind", 0), 0, m["from"])
        d += pstr(m["from_name"]) + pstr(m["title"]) + pstr(m["body"])
        d += struct.pack("<6I", len(m["items"]), left, 0, m["money"], 0, 0) + bytes(80)
        for i, it in enumerate(m["items"]):
            fake = {"id": GUID_BASE + m["id"] * 8 + i, "entry": it["entry"], "count": it.get("count", 1)}
            d += struct.pack("<IQ", 1, items.guid(fake)) + items.data(fake)
        self.s.send(OP_S, d)

    def on_packet(self, p):
        if len(p) < 4 or not getattr(self.s, "hero", None):
            return
        cmd = struct.unpack_from("<I", p)[0]
        if cmd == 0:
            self.send_list(0)
        elif cmd == 1 and len(p) >= 12:
            mid = struct.unpack_from("<I", p, 8)[0]
            m = self._mine(mid)
            if m is None:
                import guildrivals
                m = guildrivals.read(self.s, mid)
                if m is not None:
                    return self.send_mail(m)
                self.s.send(OP_S, struct.pack("<II", 1, 0x1000))
                return
            if not m["read"]:
                _update(mid, lambda db, x: x.__setitem__("read", True))
                m["read"] = True
                self.send_list(8)                  # the client's copy of the list: read flag for the head icon
            self.send_mail(m)
        elif cmd == 2:
            self.on_send(p)
        elif cmd == 5 and len(p) >= 24:
            self.on_take_item(*struct.unpack_from("<IIII", p, 8))
        elif cmd == 6 and len(p) >= 12:
            mid = struct.unpack_from("<I", p, 8)[0]
            if self._mine(mid):
                _update(mid, lambda db, m: db["mails"].remove(m))
                log(f"GS mail {mid} deleted by {self.s.hero['name']}")
            self.s.send(OP_S, struct.pack("<II", 6, 0))
        elif cmd == 7 and len(p) >= 12:
            self.on_take_money(struct.unpack_from("<I", p, 8)[0])
        elif 0xb <= cmd <= 0x11:
            import guildrivals
            guildrivals.on_mail(self.s, cmd, p)
        else:
            log(f"GS mail: command {cmd} not handled: {p.hex()}")

    def fail(self, cmd, text):
        chat.system(self.s, text)
        self.s.send(OP_S, struct.pack("<II", cmd, ERR))

    def on_send(self, p):
        c = self.s.hero
        try:
            to, o = rstr(p, 4)
            o += 16                                    # id, kind, ?, sender id
            _name, o = rstr(p, o)
            title, o = rstr(p, o)
            body, o = rstr(p, o)
            _n, _left, _y, money, _a, _b = struct.unpack_from("<6I", p, o)
            o += 24
            extra = struct.unpack_from("<20I", p, o)
        except struct.error:
            log(f"GS mail: bad send {p.hex()}")
            return
        log(f"GS mail send: to {to!r} {title!r} copper {money} extra {extra}")
        slots = [v for v in extra[5:10] if v != 0xFFFFFFFF]
        target = _find_char(to)
        if target is None:
            return self.fail(2, f"There is no character named {to}.")
        if target["id"] == c["id"]:
            return self.fail(2, "You cannot send mail to yourself.")
        if money > loot.money(c):
            return self.fail(2, "You do not have enough money.")
        bag = items.bag(c)
        picked = []
        for sl in slots:
            it = next((x for x in bag if x["slot"] == sl and sl in items.bag_range(c)), None)
            if it is None:
                return self.fail(2, "Attachment not found in the bag.")
            if items.bound(it) and target.get("account") != c.get("account"):
                return self.fail(2, f"{items.name(it['entry'])} is bound to you.")
            picked.append(it)
        sent = [{k: v for k, v in it.items() if k not in ("id", "slot")} for it in picked]
        for it in picked:
            items.take(self.s, it)
        if money:
            loot.give_money(self.s, -money)
        deliver(target["id"], c["id"], c["name"], title[:60] or "(no subject)", body[:MAX_TEXT], money, sent)
        self.s.send(OP_S, struct.pack("<II", 2, 0))

    def on_take_item(self, mid, item_id, entry, count):
        m = self._mine(mid)
        if m is None:
            return self.s.send(OP_S, struct.pack("<II", 5, ERR))
        i = item_id - GUID_BASE - mid * 8
        if not (0 <= i < len(m["items"])):
            i = next((k for k, it in enumerate(m["items"]) if it["entry"] == entry), -1)
        if i < 0:
            return self.s.send(OP_S, struct.pack("<II", 5, ERR))
        it = m["items"][i]
        n = it.get("count", 1)
        plain = not set(it) - {"entry", "count"}
        if not items.free_slots(self.s.hero) and not (plain and items.stack_room(self.s.hero, it["entry"]) >= n):
            return self.s.send(OP_S, struct.pack("<II", 5, BAG_FULL))
        items.give(self.s, it["entry"], n) if plain else items.receive(self.s, it)

        def take(db, x):
            del x["items"][i]
        _update(mid, take)
        log(f"GS mail {mid}: took {items.name(it['entry'])} x{n}")
        self.s.send(OP_S, struct.pack("<IIIII", 5, 0, it["entry"], n, mid))

    def on_take_money(self, mid):
        m = self._mine(mid)
        if m is None or not m["money"]:
            return self.s.send(OP_S, struct.pack("<III", 7, ERR, mid))
        money = m["money"]

        def take(db, x):
            x["money"] = 0
        _update(mid, take)
        loot.give_money(self.s, money)
        log(f"GS mail {mid}: took {money} copper")
        self.s.send(OP_S, struct.pack("<III", 7, 0, mid))


def of(s):
    if getattr(s, "mail", None) is None:
        s.mail = Mail(s)
    return s.mail
