"""Mail between characters (mailboxes: static objects of type 8).

Packets (worked out from OrderAndChaos.exe; str = u16 length + UTF-8 bytes):
  C->S 0x606  u32 command, then:
     0  open the mailbox: u8 ?, u32 character id                      -> 0x607 0 (list)
     1  read: u32 character id, u32 letter                            -> 0x607 1 (content)
     2  send: str recipient, letter (format below; the 2nd name is the recipient again)         -> 0x607 2 (u32 result)
     5  take an item: u32 char., u32 letter, u32 item id, u32 entry, u32 quantity
                                                                        -> 0x607 5 (u32 result, u32, u32, u32 letter)
     6  delete: u32 char., u32 letter                                 -> 0x607 6 (u32 result)
     7  take the money: u32 char., u32 letter                         -> 0x607 7 (u32 result, u32 letter)
  S->C 0x607  u32 command, then (0x1400cd830):
     0/8  u32 n, n × (u32 letter, u32 kind, str sender, str subject, u32 ?, u32 read)
          kind 0 = player, 1 = auction house (0 opens the window, 8 only updates it)
     1    u32 result (0x1000 = error), letter:
          u32 id, u32 kind, u32 ?, u32 sender id, str sender, str subject, str text,
          u32 n attachments, u32 seconds left, u32 ?, u32 copper, u32 ?, u32 ?,
          20 × u32 (when sending: 5..9 = bag slots of the attachments, 0xffffffff = empty),
          n × attachment: u32 1, u64 guid, item data   (or u32 0, u32 entry, u32 quantity)
     With result 0 the client asks for the updated list and letter by itself.
Letters are in data/mail.json and stay for 30 days.
"""
import json
import os
import struct
import time

import chat
import loot
from common import log

FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "mail.json")
LIFETIME = 30 * 24 * 3600
MAX_TEXT = 500
ERR = 0x6010           # generic error result (the client shows a notice)
GUID_BASE = 0x7F000000  # ids of the attached items shown in the letter (they do not clash with the bag)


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


def deliver(to_id, from_id, from_name, title, body, money=0, items=(), kind=0):
    """Puts a letter in to_id's mailbox; tells the recipient if connected."""
    db = _load()
    _clean(db)
    m = {"id": db["next_id"], "to": to_id, "from": from_id, "from_name": from_name, "kind": kind,
         "title": title, "body": body, "money": money, "items": list(items),
         "expires": int(time.time()) + LIFETIME, "read": False}
    db["next_id"] += 1
    db["mails"].append(m)
    _save(db)
    log(f"mail {m['id']}: {from_name} -> {to_id} {title!r} copper {money} items {items}")
    other = chat.ONLINE.get(to_id)
    if other is not None:
        notify(other, f"You have received a letter from {from_name}.")
    return m


def notify(s, text):
    s.send(0x401, struct.pack("<QQI", 0, 0, chat.SAY) + pstr(text))


def _find_char(name):
    import server
    name = name.strip().lower()
    return next((c for c in server.load_chars() if c["name"].lower() == name), None)


def _update(mail_id, fn):
    db = _load()
    for m in db["mails"]:
        if m["id"] == mail_id:
            r = fn(db, m)
            _save(db)
            return r
    return None


class Mail:
    def __init__(self, s):
        self.s = s

    @property
    def me(self):
        return self.s.hero["id"]

    def _mine(self, mail_id):
        return next((m for m in mailbox(self.me) if m["id"] == mail_id), None)

    def send_list(self, cmd=0):
        ms = mailbox(self.me)
        d = struct.pack("<II", cmd, len(ms))
        for m in ms:
            d += struct.pack("<II", m["id"], m.get("kind", 0)) + pstr(m["from_name"]) + pstr(m["title"])
            d += struct.pack("<II", 1 if m["items"] else 0, 1 if m["read"] else 0)
        self.s.send(0x607, d)

    def send_mail(self, m):
        left = max(0, m["expires"] - int(time.time()))
        d = struct.pack("<II", 1, 0)
        d += struct.pack("<IIII", m["id"], m.get("kind", 0), 0, m["from"])
        d += pstr(m["from_name"]) + pstr(m["title"]) + pstr(m["body"])
        d += struct.pack("<6I", len(m["items"]), left, 0, m["money"], 0, 0) + bytes(80)
        for i, it in enumerate(m["items"]):
            fake = {"id": GUID_BASE + m["id"] * 8 + i, "entry": it["entry"], "count": it["count"]}
            d += struct.pack("<IQ", 1, loot.item_guid(fake)) + loot.item_data(fake, 0)
        self.s.send(0x607, d)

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
                self.s.send(0x607, struct.pack("<II", 1, 0x1000))
                return
            if not m["read"]:
                _update(mid, lambda db, x: x.__setitem__("read", True))
                m["read"] = True
            self.send_mail(m)
        elif cmd == 2:
            self.on_send(p)
        elif cmd == 5 and len(p) >= 24:
            self.on_take_item(*struct.unpack_from("<IIII", p, 8))
        elif cmd == 6 and len(p) >= 12:
            mid = struct.unpack_from("<I", p, 8)[0]
            if self._mine(mid):
                def rm(db, m):
                    db["mails"].remove(m)
                _update(mid, rm)
                log(f"mail {mid} deleted by {self.s.hero['name']}")
            self.s.send(0x607, struct.pack("<II", 6, 0))
        elif cmd == 7 and len(p) >= 12:
            self.on_take_money(struct.unpack_from("<I", p, 8)[0])
        else:
            log(f"mail: command {cmd} not handled: {p.hex()}")

    def fail(self, cmd, text):
        notify(self.s, text)
        self.s.send(0x607, struct.pack("<II", cmd, ERR))

    def on_send(self, p):
        c = self.s.hero
        try:
            to, o = rstr(p, 4)
            _id, _kind, _x, _sender = struct.unpack_from("<4I", p, o)
            o += 16
            _name, o = rstr(p, o)
            title, o = rstr(p, o)
            body, o = rstr(p, o)
            n, _left, _y, money, _a, _b = struct.unpack_from("<6I", p, o)
            o += 24
            extra = struct.unpack_from("<20I", p, o)
        except struct.error:
            log(f"mail: invalid sending {p.hex()}")
            return
        slots = [v for v in extra[5:10] if v != 0xFFFFFFFF]
        target = _find_char(to)
        if target is None:
            return self.fail(2, f"There is no character named {to}.")
        if target["id"] == c["id"]:
            return self.fail(2, "You cannot send a letter to yourself.")
        if money > c.get("money", 0):
            return self.fail(2, "You do not have enough money.")
        items = []
        bag = c.get("bag", [])
        for sl in slots:
            it = next((x for x in bag if x["slot"] == sl and sl in loot.bag_range(c)), None)
            if it is None:
                return self.fail(2, "Attachment not found in the bag.")
            items.append(it)
        sent = [{"entry": it["entry"], "count": it["count"]} for it in items]
        for it in items:
            self.s.take_item_at(it, it["count"])
        if money:
            self.s.give_money(-money)
        self.s.save()
        deliver(target["id"], c["id"], c["name"], title[:60] or "(no subject)", body[:MAX_TEXT], money, sent)
        self.s.send(0x607, struct.pack("<II", 2, 0))

    def on_take_item(self, mid, item_id, entry, count):
        m = self._mine(mid)
        if m is None:
            return self.s.send(0x607, struct.pack("<II", 5, ERR))
        i = item_id - GUID_BASE - mid * 8
        if not (0 <= i < len(m["items"])):
            i = next((k for k, it in enumerate(m["items"]) if it["entry"] == entry), -1)
        if i < 0:
            return self.s.send(0x607, struct.pack("<II", 5, ERR))
        it = m["items"][i]
        if loot.free_count(self.s.hero) < 1 and not self._fits_stack(it):
            return self.s.send(0x607, struct.pack("<II", 5, 0x6001))
        if not self.s.give_item(it["entry"], it["count"]):
            return self.s.send(0x607, struct.pack("<II", 5, 0x6001))

        def take(db, x):
            del x["items"][i]
        _update(mid, take)
        self.s.save()
        self.s.send(0x607, struct.pack("<IIIII", 5, 0, it["entry"], it["count"], mid))

    def _fits_stack(self, it):
        stack = loot.ITEMS[it["entry"]][25] or 1
        return any(x["entry"] == it["entry"] and x["count"] + it["count"] <= stack
                   for x in self.s.hero.get("bag", []))

    def on_take_money(self, mid):
        m = self._mine(mid)
        if m is None or not m["money"]:
            return self.s.send(0x607, struct.pack("<III", 7, ERR, mid))
        money = m["money"]

        def take(db, x):
            x["money"] = 0
        _update(mid, take)
        self.s.give_money(money)
        self.s.save()
        self.s.send(0x607, struct.pack("<III", 7, 0, mid))
