"""Achievements (Character > Achievements) and the titles they give (under the name).

Packets (libGame 4.2.5):
  C->S 0x898  u64 hero: the list     -> 0x899 u64 hero, u32 n, n x (u32 achievement, u8 done, 10 x u32 progress)
              (0x2f4c94; the client knows the others from its table and adds up the points by itself)
  C->S 0x89a  u64 hero: the titles   -> 0x89b u64 hero, u32 n, n x u32 title (0x2f4fd0)
  C->S 0x89c  u64 hero, u32 title (0 none)  -> 0x89d u64 hero, u32 title, for who sees the hero too
  S->C 0x897  u64 hero, u32 achievement: the "Achievement unlocked" window
  The title of a player is also in its data, after the guild name (guild.tag).

Original: the achievements with what they ask, points, prizes and titles (table achievement; the kinds of objective
are explained in achievement_type); the money at once and the items by mail (wiki "Leatherworking Guide").
Our guesses:
- what was worn or owned once stays counted, also when it is sold later;
- a hero older than this module gets at its first login all that can be seen from its save (level, items, mounts,
  quests done...), with the prizes but without the windows; gold picked up and kills count from now on;
- the important ones (col 80) are told to everybody in the world.
Not here: those of what the server does not have (Royal levels, battlefield, some festivals, Treasure Cave...) and
those of Relic's Key and of the Abyss of Limitless Gears.
"""
import asyncio
import struct
import time

import arena
import characters
import chat
import equipment
import items
import loot
import mail
import pets
import skills
import tables
from common import game_day, log

(KILL, KILL_PLAYER, ACHIEVE, USE, EQUIP, OWN, MONEY, KILLED, SKILL, QUEST, DAILY, LEVEL, FRIENDS, TEAM, LEAGUE,
 SCRIPT) = 1, 2, 6, 7, 10, 11, 12, 21, 26, 28, 29, 30, 32, 33, 34, 36
STATE = {ACHIEVE, EQUIP, OWN, SKILL}            # seen in the hero, remembered
LIVE = {LEVEL, FRIENDS, LEAGUE}                 # seen in the hero, never written: they are always there
ITEM, COPPER = 1, 2
LEADER, MEMBER = 2, 1                           # TEAM
HIDDEN = 4                                      # col 82: never shown by the client (left by the developers)
SLOTS = 10
READY_S, EVERY_S = 10.0, 3.0                    # after the map: the game interface must be there
SENDER = "Achievements"
MAIL_ITEMS = 5
# Last bosses that a script of the original server called in, and that are not in creature_spawns (only on map 9, the
# developers' one): achievement target -> the creature that stands for it here, Legend or not...
FORMS = {2975: (2973, False), 2978: (3016, True)}               # Zargis, The Palace: Sacharist
# ... or the dungeon whose bosses must all have fallen: (map, Legend). Nobody can be beaten in Relic's Key and in the
# Abyss of Limitless Gears (its bosses here are only actors), so theirs cannot be had.
FINISH = {2667: (14, False), 2670: (14, True),                  # Cosmo, Knahswahs Prison
          4815: (34, False), 4813: (34, True)}                  # Gunnar-Thyne, Rebirth of Faith
# SCRIPT: entering a place. achievement -> (map, x from, x to, z from, z to)
PLACES = {430: (52, None), 439: (53, (579.0, 612.0, -572.0, -501.0))}


class Achievement:
    def __init__(self, r, names):
        self.id, self.name, self.points = r[0], names.get(r[67], ""), r[68]
        self.goals = [(r[7 + i], tuple(r[17 + 3 * i:20 + 3 * i]), r[47 + i]) for i in range(r[6])]
        self.prizes = [(r[70 + i], r[73 + i], r[76 + i]) for i in range(3)]
        self.big, self.any = bool(r[80]), bool(r[81])
        self.title = r[85]


_names = {r[0]: str(r[1]).rstrip("\0") for r in tables.load("String_Achievement_en")[1]}
ALL = {r[0]: Achievement(r, _names) for r in tables.load("achievement")[1] if r[82] != HIDDEN}
TITLES = {a.title: a for a in ALL.values() if a.title}
BY_KIND = {}                                    # kind -> [(achievement, place of the goal, targets, how many)]
for _a in ALL.values():
    for _i, (_k, _t, _n) in enumerate(_a.goals):
        BY_KIND.setdefault(_k, []).append((_a, _i, _t, _n))


# ---------------------------------------------------------------------- what the hero has done
def book(c):
    """{"done": {achievement: day}, "n": {achievement: progress of its goals}}, keys as text (JSON)."""
    return c.setdefault("achievements", {"done": {}, "n": {}})


def save(c):
    characters.update(c["id"], achievements=c["achievements"])


def seen(c):
    """All that can be seen in the hero now, for STATE and LIVE."""
    bag = items.bag(c)
    return {OWN: frozenset(it["entry"] for it in bag),
            EQUIP: frozenset(it["entry"] for it in bag if it["slot"] in equipment.EQUIP_SLOTS),
            SKILL: frozenset(skills.known(c)) | frozenset(c.get("learned", ())) | frozenset(pets.known(c)),
            ACHIEVE: frozenset(int(k) for k in book(c)["done"]),
            LEVEL: c.get("level", 1), FRIENDS: len(c.get("friends") or ()),
            LEAGUE: tuple(rating(c["id"], n) for n in (2, 4))}


def rating(cid, side):
    mode = next(m for m, n in arena.SIZE.items() if n == side)
    r = arena.record(cid, mode)
    return r["rating"] if r["win"] + r["loss"] + r["draw"] else 0


def live(kind, targets, now):
    if kind == LEAGUE:                          # 1 = 2v2, 2 = 4v4, 3 = battlefield
        return now[LEAGUE][targets[0] - 1] if targets[0] in (1, 2) else 0
    return now[kind]


def progress(c, a, now):
    have = (book(c)["n"].get(str(a.id)) or []) + [0] * SLOTS
    return [live(k, t, now) if k in LIVE else have[i] for i, (k, t, _) in enumerate(a.goals)]


def complete(a, have):
    return (any if a.any else all)(h >= n for h, (_, _, n) in zip(have, a.goals))


def put(c, a, i, n):
    """The progress of a goal, never backwards and never beyond what is asked."""
    row = book(c)["n"].setdefault(str(a.id), [0] * len(a.goals))
    n = min(n, a.goals[i][2])
    if n <= row[i]:
        return False
    row[i] = n
    return True


# ---------------------------------------------------------------------- unlocking
def check(s, quiet=False):
    """Looks at the hero and unlocks what is complete."""
    c, new = s.hero, []
    while True:
        now, before = seen(c), len(new)
        changed = False
        for kind in STATE:
            for a, i, t, n in BY_KIND.get(kind, ()):
                if str(a.id) not in book(c)["done"] and t[0] in now[kind]:
                    changed |= put(c, a, i, n)
        for a in ALL.values():
            if str(a.id) not in book(c)["done"] and complete(a, progress(c, a, now)):
                book(c)["done"][str(a.id)] = game_day().isoformat()
                book(c)["n"].pop(str(a.id), None)
                new.append(a)
        if len(new) == before:                  # an achievement may complete another one: until nothing changes
            break
    s.achieve_seen = now
    if changed or new:
        save(c)                                 # before the prizes: nothing is ever paid twice
    if new:
        reward(s, new)
        tell(s, new, quiet)
    return new


def reward(s, new):
    copper = sum(n for a in new for kind, _, n in a.prizes if kind == COPPER)
    goods = [(a, entry, n) for a in new for kind, entry, n in a.prizes if kind == ITEM and entry and n]
    if copper:
        loot.give_money(s, copper)
    for k in range(0, len(goods), MAIL_ITEMS):
        some = goods[k:k + MAIL_ITEMS]
        names = ", ".join(dict.fromkeys(a.name for a, _, _ in some))
        mail.deliver(s.hero["id"], 0, SENDER, "Achievement reward", f"Congratulations! Here is your reward for: {names}.",
                     its=[{"id": j + 1, "entry": e, "count": n} for j, (_, e, n) in enumerate(some)])


def tell(s, new, quiet):
    name = s.hero["name"]
    log(f"achievements: {name} unlocks {', '.join(str(a.id) + ' ' + a.name for a in new)}")
    if quiet:
        chat.system(s, f"Your past deeds are worth {len(new)} achievements: see Character > Achievements.")
        return
    for a in new:
        s.send(0x897, struct.pack("<QI", s.hero_guid, a.id))
        for x in list(chat.ONLINE.values()) if a.big else [s]:
            chat.system(x, f"Player {name} has completed the achievement: {a.name}!")   # text 0x745


def add(s, kind, n=1, match=lambda t: True):
    """The hero did something that is counted: `match` tells if a goal wants it."""
    c = getattr(s, "hero", None)
    if c is None:
        return
    changed = False
    for a, i, t, _ in BY_KIND.get(kind, ()):
        if str(a.id) not in book(c)["done"] and match(t):
            row = book(c)["n"].get(str(a.id)) or [0] * len(a.goals)
            changed |= put(c, a, i, row[i] + n)
    if changed:
        save(c)
        s.achieve_seen = None                   # to be looked at in the next round


# ---------------------------------------------------------------------- what the hero does
def on_kill(s, cr):
    def wants(t):
        entry, legend = FORMS.get(t[0], (t[0], None))
        return entry in (0, cr.entry) and legend in (None, cr.legend)
    add(s, KILL, match=wants)


def on_dungeon(s, map_id, legend):
    """The last boss of a dungeon fell."""
    add(s, KILL, match=lambda t: FINISH.get(t[0]) == (map_id, legend))


def on_player_killed(killer, victim):
    v = victim.hero
    who = v.get("race", 0) + 1, v.get("kind", 1), v.get("sex", 0) + 1
    add(killer, KILL_PLAYER, match=lambda t: all(x in (0, y) for x, y in zip(t, who)))
    k = killer.hero
    who_k = k.get("race", 0) + 1, k.get("kind", 1), k.get("sex", 0) + 1
    add(victim, KILLED, match=lambda t: all(x in (0, y) for x, y in zip(t, who_k)))


def on_quest(s, q, daily):
    add(s, QUEST, match=lambda t: t[0] == 0 and t[1] in (0, q))
    if daily:
        add(s, DAILY)


def on_use(s, entry):
    add(s, USE, match=lambda t: t[0] in (0, entry))


def on_money(s, copper):
    add(s, MONEY, copper)


def on_team(leader, member, created):
    if created:
        add(leader, TEAM, match=lambda t: t[0] == LEADER)
    add(member, TEAM, match=lambda t: t[0] == MEMBER)


def on_enter(s):
    s.achieve_from = time.monotonic() + READY_S
    s.achieve_seen = None


def place(s):
    c = s.hero
    x, _, z = c.get("pos", (0.0, 0.0, 0.0))
    for a, (m, box) in PLACES.items():
        if c.get("map", 1) == m and str(a) not in book(c)["done"] \
                and (box is None or box[0] <= x <= box[1] and box[2] <= z <= box[3]):
            put(c, ALL[a], 0, 1)
            s.achieve_seen = None


def look(s):
    """Every few seconds for each player in the world; most of the times nothing has changed."""
    if getattr(s, "hero", None) is None or time.monotonic() < getattr(s, "achieve_from", float("inf")):
        return
    c = s.hero
    if not book(c).get("begun"):
        for a, i, t, n in BY_KIND[QUEST]:       # the quests done before this module
            done = c.get("quests_done", [])
            put(c, a, i, len(done) if t[:2] == (0, 0) else int(t[1] in done))
        book(c)["begun"] = game_day().isoformat()
        if not check(s, quiet=True):
            save(c)
        return
    place(s)
    if getattr(s, "achieve_seen", None) != seen(c):
        check(s)


async def run():
    while True:
        for s in list(chat.ONLINE.values()):
            try:
                look(s)
            except Exception as e:              # one player must not stop the others
                log(f"achievements: {e!r}")
        await asyncio.sleep(EVERY_S)


# ---------------------------------------------------------------------- the window
def titles(c):
    return [t for t, a in TITLES.items() if str(a.id) in book(c)["done"]]


def title(c):
    t = c.get("title", 0)
    return t if t and t in titles(c) else 0


def on_list(s, p):
    c, now, rows = s.hero, seen(s.hero), []
    for a in ALL.values():
        done = str(a.id) in book(c)["done"]
        have = [n for _, _, n in a.goals] if done else \
            [min(h, n) for h, (_, _, n) in zip(progress(c, a, now), a.goals)]
        if done or any(have):
            rows.append(struct.pack("<IB10I", a.id, done, *(have + [0] * SLOTS)[:SLOTS]))
    s.send(0x899, struct.pack("<QI", s.hero_guid, len(rows)) + b"".join(rows))


def on_titles(s, p):
    have = titles(s.hero)
    s.send(0x89b, struct.pack(f"<QI{len(have)}I", s.hero_guid, len(have), *have))


def on_title(s, p):
    t = struct.unpack_from("<I", p, 8)[0]
    if t and t not in titles(s.hero):
        return
    s.hero["title"] = t
    characters.update(s.hero["id"], title=t)
    s.send(0x89d, struct.pack("<QI", s.hero_guid, t))       # passed on to who sees the hero (players.UNIT_FIRST)
    log(f"achievements: {s.hero['name']} takes title {t}")


HANDLERS = ((0x898, on_list, 0), (0x89a, on_titles, 0), (0x89c, on_title, 12))
