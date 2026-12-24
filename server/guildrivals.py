"""Guild mailbox and Guild Diplomacy (client 4.2.5: DlgGuildMailBox, the "guilddipiomacy" page).

Guild mail: the commands of the mail packets 0x50e / 0x50f (mail.py), one mailbox for the guild:
  0xc  C->S u8, u32 character -> S->C the list as command 0;   0xd send, as 2;   1 read;   0xb delete
Diplomacy, letters with the same packets:
  0xf / 0x10  C->S u32 command, u32 guild: declare war / propose an alliance -> S->C u32 result (0 sent), u32 guild
  0x11 C->S u8, u32 character -> S->C u32 n, n x record of a list (kind 0xf war, 0x10 alliance; the "subject" is
       the id of the other guild; the last u32 = seconds left to answer)
Its own packets:
  C->S 0xb6f u32 hero (0x56ff74): how things are -> S->C 0xb70 u32 (skipped), u32 0, str, u32 hours left of the war (or to answer), u32 own
       score, u32 rival score, u32 letters waiting, 3 x str, 4 x (u32 guild, str name, u32 0 none / 1 asked / 2 on):
       the rival, then three allies (0x56b3e0, 0x4da314)
  C->S 0xb63 u32 hero, u32 level (0 all), str name: search -> S->C 0xb64 u32 n, n x (u16 length of the row, u32 id, str name,
       u32 level - 1, u32 members, u32 1 in battle) (0x500fdc)
  C->S 0xb6d u32 hero: Battle Board -> S->C 0xb6e u32 n, n x (str challenger, u32 score, str guardian, u32 score,
       u32 hours left) (0x501288)
  C->S 0xb5d / 0xb5f accept / refuse the war, 0xb67 / 0xb69 the alliance: u32 hero, u32 own guild, u32 the other,
       u32 letter -> S->C op + 1: u32 result, u32 guild, u32 letter
  C->S 0xb61 / 0xb6b end the war / an alliance: u32 hero, u32 own guild, u32 the other -> S->C op + 1:
       u32 result, u32 guild

Rules from the game's own text (0xb54): members of rival guilds fight everywhere except in the main city, level gap
at most 10; one rival, from guild level 2, for 7 days; three allies, from level 1; every kill is a point (also in the
arena); only the leader accepts, within 24 hours; 10 guild mails a day (0x974). ending it early costs 1000 Hero Emblems
(the client's own question). Our guess: refused or late letters are only deleted.
"""
import struct
import time

import characters
import chat
import guild
from chat import pstr, rstr
from common import log

WAR, ALLY = 0xf, 0x10
MAILS_A_DAY = 10
MAIL_S = 30 * 86400
ANSWER_S = 24 * 3600
WAR_S = 7 * 86400
WAR_LEVEL = 2
ALLIES = 3
LEVEL_GAP = 10
MAIN_CITY = 13
REMOVE_EMBLEMS = 1000           # the client takes them from the Guild Fund by itself (0x56b538)
ERR = 0x6010


def state(g):
    """rival: [guild, end, own score, True for the one that declared war] or None; allies: [guild]; asked: [[id, kind, from guild, end]]."""
    return g.setdefault("diplomacy", {"rival": None, "allies": [], "asked": []})


def by_id(gid):
    return guild.db()["guilds"].get(str(gid))


def leads(s, g, most=0):        # 0 = guild.LEADER (not loaded yet when this module is)
    return guild.rank(g, s.hero["id"]) <= most


def next_id():
    d = guild.db()
    d["letter"] = d.get("letter", 0x40000000) + 1       # never the id of a personal letter
    return d["letter"]


# ---------------------------------------------------------------------- guild mail
def letters(g):
    now = time.time()
    g["mail"] = [m for m in g.get("mail", []) if m["sent"] + MAIL_S > now]
    return g["mail"][::-1]


def sent_today(g):
    day, n = g.get("mail_day", ("", 0))
    return n if day == time.strftime("%Y-%m-%d") else 0


def send_list(s, cmd=0xc):
    import mail
    g = guild.of(s)
    ms = letters(g)[:20] if g else []
    me = s.hero["id"]
    recs = [mail.list_record(dict(m, read=me in m["seen"], expires=m["sent"] + MAIL_S, items=[], money=0)) for m in ms]
    s.send(mail.OP_S, struct.pack("<II", cmd, len(ms)) + b"".join(recs))


def read(s, mid):
    """The guild letter `mid` as a letter of mail.py, or None."""
    g = guild.of(s)
    m = next((m for m in letters(g) if m["id"] == mid), None) if g else None
    if m is None:
        return None
    if s.hero["id"] not in m["seen"]:
        m["seen"].append(s.hero["id"])
        guild.save()
        send_list(s)
    return dict(m, items=[], money=0, expires=m["sent"] + MAIL_S)


def on_mail(s, cmd, p):
    """Commands 0xb..0x11 of 0x50e."""
    import mail
    g = guild.of(s)
    if cmd == 0xc:
        send_list(s)
    elif cmd == 0x11:
        send_asked(s)
    elif cmd in (WAR, ALLY) and len(p) >= 8:
        ask(s, cmd, struct.unpack_from("<I", p, 4)[0])
    elif cmd == 0xb and len(p) >= 12:
        mid = struct.unpack_from("<I", p, 8)[0]
        if g and leads(s, g, guild.ADMIN):
            g["mail"] = [m for m in letters(g)[::-1] if m["id"] != mid]
            guild.save()
        send_list(s)
    elif cmd == 0xd:
        _to, o = rstr(p, 4)
        _name, o = rstr(p, o + 16)
        title, o = rstr(p, o)
        body, o = rstr(p, o)
        if g is None or not leads(s, g, guild.ADMIN):
            chat.system(s, "Only the Guild Leader and Administrator can send mail.")
        elif sent_today(g) >= MAILS_A_DAY:
            chat.system(s, "Cannot send more mail. Your Guild has sent 10 mails today.")
        else:
            letters(g)
            g["mail_day"] = [time.strftime("%Y-%m-%d"), sent_today(g) + 1]
            g["mail"].append({"id": next_id(), "from": s.hero["id"], "from_name": s.hero["name"], "kind": 0,
                              "title": title[:60] or "(no subject)", "body": body[:mail.MAX_TEXT],
                              "sent": int(time.time()), "seen": [s.hero["id"]]})
            guild.save()
            log(f"guild: {s.hero['name']} writes to {g['name']!r}: {title!r}")
            s.send(mail.OP_S, struct.pack("<II", 0xd, 0))
            for x in guild.sessions(g):
                send_list(x)
            return
        s.send(mail.OP_S, struct.pack("<II", 0xd, ERR))
    else:
        log(f"guild mail: command {cmd} not handled: {p.hex()}")


# ---------------------------------------------------------------------- diplomacy
def asked(g):
    now = time.time()
    d = state(g)
    d["asked"] = [a for a in d["asked"] if a[3] > now and by_id(a[2])]
    return d["asked"]


def waiting(g, kind):
    """The guilds this one has asked, still without an answer."""
    return [x["id"] for x in guild.db()["guilds"].values() if x is not g
            and any(a[1] == kind and a[2] == g["id"] for a in asked(x))]


def slot(gid, status):
    g = by_id(gid) if gid else None
    return struct.pack("<I", gid) + pstr(g["name"]) + struct.pack("<I", status) if g else bytes(10)


def score(g):
    r = state(g)["rival"]
    return r[2] if r else 0


def send_state(s, p=b""):
    g = guild.of(s)
    if g is None:
        return
    settle()
    r, now = state(g)["rival"], time.time()
    war = waiting(g, WAR)
    end = r[1] if r else next((a[3] for a in asked(by_id(war[0])) if a[1] == WAR and a[2] == g["id"]), 0) if war else 0
    rival = slot(r[0], 2) if r else slot(war[0], 1) if war else bytes(10)
    allies = [slot(i, 2) for i in state(g)["allies"]] + [slot(i, 1) for i in waiting(g, ALLY)]
    s.send(0xb70, struct.pack("<II", g["id"], 0) + pstr("") + struct.pack(
        "<4I", max(0, int((end - now) / 3600 + 0.99)), score(g), score(by_id(r[0])) if r else 0, len(asked(g)))
        + pstr("") * 3 + rival + b"".join((allies + [bytes(10)] * ALLIES)[:ALLIES]))


def everybody(*gs):
    for g in gs:
        for s in guild.sessions(g):
            send_state(s)


def send_asked(s):
    g = guild.of(s)
    now, out = time.time(), []
    for mid, kind, other, end in asked(g) if g else []:
        out.append(struct.pack("<II", mid, kind) + pstr(by_id(other)["name"]) + pstr(str(other))
                   + struct.pack("<4I", 1, 0, 0, int(end - now)))
    s.send(0x50f, struct.pack("<II", 0x11, len(out)) + b"".join(out))


def ask(s, kind, gid):
    g, other = guild.of(s), by_id(gid)
    why = None
    if g is None or not leads(s, g):
        why = "Only the Guild Leader can do this."
    elif other is None or other is g:
        why = "Could not choose this guild."
    elif kind == WAR and (g["level"] < WAR_LEVEL or other["level"] < WAR_LEVEL):
        why = f"Both guilds need Guild Level {WAR_LEVEL}."
    elif gid in state(g)["allies"] or (state(g)["rival"] or [0])[0] == gid:
        why = "Could not choose this guild."
    elif kind == WAR and (state(g)["rival"] or state(other)["rival"] or waiting(g, WAR)):
        why = "A guild can have only one Rival Guild."
    elif kind == ALLY and (len(state(g)["allies"]) + len(waiting(g, ALLY)) >= ALLIES
                           or len(state(other)["allies"]) >= ALLIES or gid in waiting(g, ALLY)):
        why = "A guild can have only three Allied Guilds."
    if why:
        chat.system(s, why)
        return s.send(0x50f, struct.pack("<III", kind, 1, gid))
    asked(other).append([next_id(), kind, g["id"], time.time() + ANSWER_S])
    guild.save()
    log(f"guild: {g['name']!r} asks {other['name']!r}: {'war' if kind == WAR else 'alliance'}")
    s.send(0x50f, struct.pack("<III", kind, 0, gid))
    text = f"{g['name']} declares war on your guild!" if kind == WAR else f"{g['name']} wants to be allies with your guild!"
    for x in guild.sessions(other):
        chat.system(x, text + " The Guild Leader can answer in the Guild Mailbox.")
        send_asked(x)
    everybody(g, other)


def answer(op, kind, yes):
    def fn(s, p):
        g = guild.of(s)
        _me, _own, gid, mid = struct.unpack_from("<4I", p)
        a = next((a for a in asked(g) if a[0] == mid and a[1] == kind and a[2] == gid), None) if g else None
        other = by_id(gid)
        full = a and yes and ((kind == WAR and (state(g)["rival"] or state(other)["rival"]))
                              or (kind == ALLY and max(len(state(x)["allies"]) for x in (g, other)) >= ALLIES))
        if a is None or full or not leads(s, g):
            chat.system(s, "Only the Guild Leader can do this." if a and not full else "Could not choose this guild.")
            return s.send(op + 1, struct.pack("<III", 1, gid, mid))
        state(g)["asked"].remove(a)
        if yes and kind == WAR:
            end = time.time() + WAR_S
            state(g)["rival"], state(other)["rival"] = [gid, end, 0, False], [g["id"], end, 0, True]
        elif yes:
            state(g)["allies"].append(gid)
            state(other)["allies"].append(g["id"])
        guild.save()
        log(f"guild: {g['name']!r} {'accepts' if yes else 'refuses'} {other['name']!r} ({kind:#x})")
        s.send(op + 1, struct.pack("<III", 0, gid, mid))
        for x in guild.sessions(other):
            chat.system(x, f"{g['name']} has {'accepted' if yes else 'refused'} your "
                           f"{'declaration of war' if kind == WAR else 'alliance proposal'}.")
        for x in guild.sessions(g):
            send_asked(x)
        everybody(g, other)
        if yes and kind == WAR:
            seen_again(g, other)
    return fn


def end(g, gid):
    """The war or the alliance with the guild `gid` is over, for both."""
    for x, y in ((g, gid), (by_id(gid), g["id"])):
        if x is not None:
            d = state(x)
            if d["rival"] and d["rival"][0] == y:
                d["rival"] = None
            d["allies"] = [i for i in d["allies"] if i != y]


def on_remove(op):
    def fn(s, p):
        g = guild.of(s)
        gid = struct.unpack_from("<I", p, 8)[0]
        d = state(g) if g else None
        war = op == 0xb61
        result = 0
        if g is None or not leads(s, g):
            chat.system(s, "Only the Guild Leader can do this.")
            result = 1
        elif not (d["rival"] and d["rival"][0] == gid if war else gid in d["allies"]):
            result = 1
        elif g["emblems"] < REMOVE_EMBLEMS:
            chat.system(s, "Not enough Hero Emblems in the Guild Fund.")
            result = 1
        if result == 0:
            g["emblems"] -= REMOVE_EMBLEMS
            end(g, gid)
            guild.save()
            log(f"guild: {g['name']!r} ends it with {gid}")
        s.send(op + 1, struct.pack("<II", result, gid))
        other = by_id(gid)
        if result == 0 and other:
            everybody(g, other)
            if war:
                seen_again(g, other)
    return fn


def on_search(s, p):
    level = struct.unpack_from("<I", p, 4)[0]
    name = rstr(p, 8)[0].strip().lower()
    mine = guild.of(s)
    found = [g for g in guild.db()["guilds"].values() if g is not mine and name in g["name"].lower()
             and (not level or g["level"] == level)][:50]
    rows = [struct.pack("<I", g["id"]) + pstr(g["name"])
            + struct.pack("<3I", g["level"] - 1, len(g["members"]), 1 if state(g)["rival"] else 0) for g in found]
    s.send(0xb64, struct.pack("<I", len(rows)) + b"".join(struct.pack("<H", len(x)) + x for x in rows))


def on_board(s, p):
    settle()
    now, out = time.time(), []
    for g in guild.db()["guilds"].values():
        r = state(g)["rival"]
        if r and r[3]:
            other = by_id(r[0])
            out.append(pstr(g["name"]) + struct.pack("<I", r[2]) + pstr(other["name"])
                       + struct.pack("<II", score(other), max(0, int((r[1] - now) / 3600 + 0.99))))
    s.send(0xb6e, struct.pack("<I", len(out)) + b"".join(out))


# ---------------------------------------------------------------------- the war
def at_war(a, b):
    """May the heroes of these sessions fight in the open?"""
    ca, cb = a.hero, b.hero
    if ca.get("map", 1) != cb.get("map", 1) or ca.get("map", 1) == MAIN_CITY \
            or abs(ca.get("level", 1) - cb.get("level", 1)) > LEVEL_GAP:
        return False
    import itemfx
    if itemfx.peaceful(a) or itemfx.peaceful(b):             # War-Free Brand
        return False
    g = guild.of(a)
    r = state(g)["rival"] if g else None
    return bool(r and r[1] > time.time() and str(cb["id"]) in (by_id(r[0]) or {"members": ()})["members"])


def on_kill(killer, victim):
    """A hero beat another one, anywhere."""
    g, v = guild.of(killer), guild.of(victim)
    r = state(g)["rival"] if g else None
    if r and v and v["id"] == r[0]:
        r[2] += 1
        guild.save()
        log(f"guild: {g['name']!r} has {r[2]} points against {v['name']!r}")


def seen_again(*gs):
    """Friend or foe is part of the data of a player: they get each other again."""
    for g in gs:
        for s in guild.sessions(g):
            guild.new_tag(s)


def settle():
    """The wars that are over, the guilds that are gone."""
    now = time.time()
    for g in list(guild.db()["guilds"].values()):
        d = state(g)
        r = d["rival"]
        gone = [i for i in d["allies"] if by_id(i) is None]
        if gone:
            d["allies"] = [i for i in d["allies"] if i not in gone]
            guild.save()
        if r and (r[1] <= now or by_id(r[0]) is None):
            other = by_id(r[0])
            text = f"The war between {g['name']} and {other['name']} is over: {r[2]} to {score(other)}." if other \
                else "Your Rival Guild was dismissed."
            end(g, r[0])
            guild.save()
            log(f"guild: {text}")
            for x in [g] + ([other] if other else []):
                for s in guild.sessions(x):
                    chat.system(s, text)
                    send_state(s)
                seen_again(x)


HANDLERS = ((0xb6f, send_state, 0), (0xb63, on_search, 10), (0xb6d, on_board, 0),
            (0xb5d, answer(0xb5d, WAR, True), 16), (0xb5f, answer(0xb5f, WAR, False), 16),
            (0xb67, answer(0xb67, ALLY, True), 16), (0xb69, answer(0xb69, ALLY, False), 16),
            (0xb61, on_remove(0xb61), 12), (0xb6b, on_remove(0xb6b), 12))
