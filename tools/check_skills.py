#!/usr/bin/env python3
"""Casts every skill of the five classes on dummies, without the game and without waiting: the clock runs by itself.

  OAC_OBB=main....obb python3 tools/check_skills.py [talents] [-v] [-t] [class] [spell or talent id...]

For each skill it says what happened (damage, life, resources, auras with their length) and it complains about the ones
that do nothing, whose auras are missing, or that raise an error. With "talents": what changes with each talent.
-t: with the game's own text, -v: with the server's log. class: warrior, mage, ranger, monk, knight.
"""
import asyncio
import contextlib
import io
import os
import random
import re
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "server"))
sys.argv, ARGS = sys.argv[:1], sys.argv[1:]


class Clock(asyncio.SelectorEventLoop):
    """Nobody waits: the time jumps to the next timer."""
    now = 1000.0

    def __init__(self):
        super().__init__()
        select = self._selector.select

        def jump(timeout=None):
            if timeout:
                Clock.now += timeout
            return select(0)
        self._selector.select = jump

    def time(self):
        return Clock.now


time.monotonic = lambda: Clock.now
import characters  # noqa: E402
import classfx  # noqa: E402
import combat  # noqa: E402
import equipment  # noqa: E402
import gearfx  # noqa: E402
import players  # noqa: E402
import power  # noqa: E402
import procs  # noqa: E402
import pvp  # noqa: E402
import skills  # noqa: E402
import stats  # noqa: E402
import talents  # noqa: E402
import world  # noqa: E402
import chat  # noqa: E402

KINDS = {"warrior": (1, (126, 127)), "mage": (2, (137, 138)), "ranger": (3, (130, 131)), "monk": (4, (120, 121)),
         "knight": (5, (133, 134))}
equipment.meets = lambda c, row: True


async def no_footprints(fight):
    """Its timer would move the clock in other steps."""


gearfx.footprints = no_footprints
combat.REGEN_PCT = power.RAGE_DECAY = power.ENERGY_REGEN = 0         # only what the skills do
power.rage_rest = lambda c: 0
equipment.armor = lambda c: 3000                # they wear nothing else
stats.block_value = lambda c, m=None: 400
PROTO = next(r for r in world.tables.load("creature_spawns")[1] if world.Creature(r).aggressive
             and world.Creature(r).rank == 0)


class Wire:
    transport = property(lambda self: self)

    def write(self, b):
        pass

    def get_write_buffer_size(self):
        return 0


class Session:
    def __init__(self, cid, kind, mastery, ups, pos):
        self.hero = {"id": cid, "name": f"Hero{cid}", "kind": kind, "mastery": mastery, "level": 75, "talents": list(ups),
                     "learned": [skills.current(75, b) for b in skills.BY_BOOK],     # every rank
                     "pos": list(pos), "map": 1, "facing": 0.0, "slots": []}
        self.hero_guid = (players.PLAYER_TYPE << 32) | cid
        self.creatures, self.players, self.visible, self.w, self.sent = {}, {}, True, Wire(), []

    def send(self, op, payload=b"", quiet=False, relay=True):
        assert isinstance(payload, (bytes, bytearray))
        self.sent.append((op, bytes(payload)))


class Fight:
    """A hero with a friend by its side and five monsters in front of it."""

    def __init__(self, kind, mastery, ups=(), hp=10 ** 7, near=1.5, still=True):
        self.s, self.o = Session(1, kind, mastery, ups, (0, 0, 0)), Session(2, 4, 120, (), (2, 0, 2))
        chat.ONLINE.clear()
        self.team = [self.s, self.o]
        pvp.allies = lambda s: self.team
        for x in self.team:
            chat.ONLINE[x.hero["id"]] = x
            x.combat = combat.Combat(x)
            x.hero["hp"] = x.combat.max_hp
        self.f = self.s.combat
        self.f.power.reset()
        self.f.power.set(self.f.power.max)
        self.f.power.flame = 100
        for i in range(5):
            cr = world.Creature(PROTO)
            cr.id = 100 + i
            cr.group = cr.id
            cr.pos = cr.home = ((i - 2) * 1.0, 0.0, -near - abs(i - 2) * 0.5)
            cr.hp = cr.max_hp = hp
            cr.dmg = (100, 100)
            if still:
                cr.attack_ms = 10 ** 9
            self.s.creatures[cr.guid] = cr
        self.dummies = list(self.s.creatures.values())
        self.main = self.dummies[2]

    def close(self):
        for x in self.team:
            x.visible = False
        for x in self.team:
            x.combat.close()


STANCES = {17620, 17661, 17273, 16376, 16957, 17625, 18652, 16902, 17230, 17647, 18605}     # with these on, other talents work
THIRST = 16379


async def trouble(fight):
    """The hero as many talents want it: 20% of life, its stances on, slowed, before an enemy that is casting a spell."""
    f = fight.f
    for spell in skills.known(f.hero):
        if classfx.base_of(spell) in STANCES or spell in STANCES:
            classfx.Act(f, spell, ally=fight.o.combat if spell in (17625,) else None).run()
    if f.hero["mastery"] == 131:
        for _ in range(5):
            classfx.Act(f, THIRST).run()
    fight.main.casting_until = Clock.now + 100
    slow = classfx.Act(f, 17191)
    slow.put(fight.main, [classfx._row(classfx.SLOW, 2, 30)], 100)
    for u in (f, fight.o.combat):
        a = classfx.Aura(17191)
        a.es, a.end, a.by, a.act, a.bad = [classfx._row(classfx.SLOW, 2, 30)], Clock.now + 100, f, slow, True
        classfx.held(u)[17191, 0] = a
    f.hero["hp"] = f.max_hp // 5


async def cast(fight, spell, secs, text, on=None, low=False):
    """One cast: {what happened}."""
    f, row = fight.f, talents.SPELLS[spell]
    hurt = [cr.hp for cr in fight.dummies]
    f.hero["hp"], fight.o.hero["hp"] = f.max_hp // (5 if low else 2), fight.o.combat.max_hp // 2
    hp = f.hp
    if row[classfx.C_COND] == 1:
        for cr in fight.dummies:
            cr.hp = cr.max_hp // 10
        hurt = [cr.hp for cr in fight.dummies]
    if row[30] == 5:
        fight.o.hero["hp"] = 0
    power, flame = f.power.max * 7 // 10, 50
    f.power.set(power)
    f.power.flame = flame
    target = on or (fight.o.hero_guid if row[30] in (4, 5, 6) else fight.main.guid)
    start = len(text.getvalue())
    f.cooldowns.until[f.cooldowns.key(spell)] = 0
    f.cast(spell, target)
    seen = {}
    end, cd = Clock.now + secs, None
    while Clock.now < end:
        await asyncio.sleep(0.1)
        if cd is None and f.casting is None:
            cd = f.cooldowns.until.get(f.cooldowns.key(spell), 0) > Clock.now
        for who, u in [("me", f), ("friend", fight.o.combat)] + [(f"foe{i}", cr) for i, cr in enumerate(fight.dummies)]:
            for a in classfx.auras_on(u):
                key = (int(a), who)
                old = seen.get(key, (0, 0, 0))
                seen[key] = (max(old[0], round(a.end - Clock.now + 0.1, 1)), max(old[1], a.n), max(old[2], a.shield))
        if f.task is not None:                 # only the skill counts, not the automatic attack
            f.stop_auto()
    lines = text.getvalue()[start:].splitlines()
    return {"cd": cd, "lines": lines, "auras": seen, "damage": [a - cr.hp for a, cr in zip(hurt, fight.dummies)],
            "me": f.hp - hp, "friend": fight.o.combat.hp - fight.o.combat.max_hp // 2,
            "power": f.power.cur - power, "flame": f.power.flame - flame}


def expected(f, spell):
    """What the table says must be seen: "damage", "life", "aura"."""
    act = classfx.Act(f, spell)
    want = set()
    for e in act.effects():
        if any(e[12:18]) or e[19]:
            continue
        if e[6] == 1:
            want.add("aura")
        elif e[7] in (1, 21, 22, 23, 27, 28, 31, 66, 68):
            want.add("damage")
        elif e[7] in (3, 67):
            want.add("life")
    return want


def show(spell, r):
    row = talents.SPELLS[spell]
    out = [f"{spell} {row[3]}: damage {r['damage']}"] if any(r["damage"]) else [f"{spell} {row[3]}:"]
    out += [f"{k} {r[k]:+}" for k in ("me", "friend", "power", "flame") if r[k]]
    by = {}
    for (sp, who), (secs, n, shield) in r["auras"].items():
        by.setdefault((sp, secs if secs < 9999 else "-", n, shield), []).append(who)
    out += [f"[{talents.SPELLS[sp][3]} {sp} {secs}s x{n}{f' absorbs {sh}' if sh else ''}: {','.join(w)}]" for (sp, secs, n, sh), w in by.items()]
    return " ".join(out)


async def check(cls, only, verbose, text):
    kind, sets = KINDS[cls]
    bad = 0
    for mastery in sets:
        ups = [u for u in talents.UPGRADES if talents.UPGRADES[u][3] == mastery and u in talents.SKILLS]
        print(f"== {cls} {mastery}", file=sys.__stdout__)
        base = Fight(kind, mastery)
        known = [s for s in skills.known(base.f.hero) if s in classfx.MINE]
        jobs = [(s, None) for s in known if not talents.passive(s)]
        jobs += [(skills.current(75, s), u) for u in ups for s in skills.given(u)]
        base.close()
        for spell, up in jobs:
            if only and spell not in only and up not in only:
                continue
            fight = Fight(kind, mastery, [up] if up else [])
            fight.f.misses = lambda *a, **k: False
            secs = min(40.0, talents.SPELLS[spell][31] / 1000 + talents.SPELLS[spell][16] / 1000 + 6)
            began = len(text.getvalue())
            random.seed(5)
            r = await cast(fight, spell, secs, text)
            want = expected(fight.f, spell)
            wrong = []
            if "damage" in want and not any(r["damage"]):
                wrong.append("NO DAMAGE")
            if "life" in want and not (r["me"] or r["friend"]):
                wrong.append("NO HEALING")
            if "aura" in want and not r["auras"]:
                wrong.append("NO AURA")
            if not (any(r["damage"]) or r["auras"] or r["me"] or r["friend"] or r["flame"] > 0 or r["power"] > 0):
                wrong.append("NOTHING")
            errors = [x for x in text.getvalue()[began:].splitlines() if " error" in x]
            wrong += errors[:2]
            if wrong:
                bad += 1
            print(("!! " + "; ".join(wrong) + " " if wrong else "   ") + (f"(talent {up}) " if up else "") + show(spell, r),
                  file=sys.__stdout__)
            if "-t" in ARGS:
                print("        " + classfx.TEXTS.get(talents.SPELLS[spell][7], "").strip("\0"), file=sys.__stdout__)
            if verbose:
                print("\n".join("        " + x for x in r["lines"]), file=sys.__stdout__)
            fight.close()
            await asyncio.sleep(0)
    return bad


async def talents_of(cls, only, text):
    """Every talent: what is different with it, with chances always lucky and numbers always the middle ones."""
    kind, sets = KINDS[cls]
    procs.TEST_CHANCE = 100
    random.randint = lambda a, b: (a + b) // 2
    random.random = lambda: 0.5
    bad = 0
    for mastery in sets:
        print(f"== talents of {cls} {mastery}", file=sys.__stdout__)
        plain = await everything(kind, mastery, [], text)
        for up in talents.UPGRADES:
            if talents.UPGRADES[up][3] != mastery or only and up not in only:
                continue
            got = await everything(kind, mastery, [up], text)
            new = [f"{k}: {got[k]}" + (f"   (was {plain[k]})" if k in plain else "") for k in got if got[k] != plain.get(k)]
            bad += not new
            ids = " ".join(f"{s}{'p' if talents.passive(s) else ''}" for s in talents.SKILLS.get(up, []))
            words = talents.TEXTS.get(talents.UPGRADES[up][7], "").replace("\n", " ")
            print(f"{'   ' if new else '!! NO DIFFERENCE '}{up} [{ids}] {words}", file=sys.__stdout__)
            for x in new:
                print("        " + x, file=sys.__stdout__)
    return bad


async def everything(kind, mastery, ups, text):
    out = {}
    fight = Fight(kind, mastery, ups)
    known = [s for s in skills.known(fight.f.hero) if s in classfx.MINE and not talents.passive(s)]
    for k, v in sorted(fight.f.mods().items()):
        out["mod " + k] = v
    fight.f.misses = lambda *a, **k: False
    began = len(text.getvalue())
    hp = fight.main.hp
    fight.f.start_auto(fight.main.guid)
    await asyncio.sleep(3)
    fight.f.stop_auto()
    out["attack"] = (hp - fight.main.hp, on_all(fight))
    fight.close()
    for low in (0, 1):
        fight = Fight(kind, mastery, ups)
        fight.f.avoid = lambda: None
        fight.f.hero["hp"] = fight.f.max_hp * (20 if low else 90) // 100
        before = fight.f.hp, fight.main.hp
        fight.f.monster_hit(fight.main)
        await asyncio.sleep(1.5)
        out["hit, 20% life" if low else "hit"] = (fight.f.hp - before[0], before[1] - fight.main.hp, on_all(fight))
        fight.close()
    for name in ("CRIT_TAKEN", "SPELL_TAKEN", "SPELL_CRIT_TAKEN", "DODGED", "PARRIED", "BLOCKED"):
        fight = Fight(kind, mastery, ups)
        before = fight.main.hp, fight.f.hp
        cds = fight.f.cooldowns
        for spell in known:
            cds.until[cds.key(spell)] = Clock.now + 100
        procs.fire(fight.f, getattr(procs, name) | (procs.DAMAGE_TAKEN if "TAKEN" in name else 0), fight.main)
        await asyncio.sleep(0.1)
        over = [talents.SPELLS[x][3] for x in known if cds.key(x) not in cds.until]
        out[name] = (before[0] - fight.main.hp, on_all(fight), "cooldown over: " + ", ".join(over) if over else "")
        fight.close()
    for deadly in (False, True):
        fight = Fight(kind, mastery, ups)
        await trouble(fight)
        import mounts
        out["speed in trouble"] = mounts.of(fight.s).bonus_speed()
        out["swing in trouble"] = round(fight.f.swing(), 3)
        fight.f.avoid = lambda: None
        fight.main.dmg = (10 ** 6, 10 ** 6) if deadly else (100, 100)
        before = fight.f.hp, fight.main.hp, fight.f.power.flame
        fight.f.monster_hit(fight.main)
        await asyncio.sleep(1.5)
        out["killed in trouble" if deadly else "hit in trouble"] = (fight.f.hp - before[0], before[1] - fight.main.hp,
                                                                     fight.f.power.flame - before[2], on_all(fight))
        fight.close()
    fight = Fight(kind, mastery, ups)
    for i in range(20):
        fight.f.hero["pos"][0] += 1.0
        await asyncio.sleep(0.2)
    out["walk"] = on_all(fight)
    fight.close()
    for spell in known:
        fight = Fight(kind, mastery, ups)
        fight.f.misses = lambda *a, **k: False
        r = await cast(fight, spell, min(20.0, talents.SPELLS[spell][31] / 1000 + 10.45), text)
        name = f"{talents.SPELLS[spell][classfx.C_BASE] or spell} {talents.SPELLS[spell][3]}"
        cd = talents.modify(fight.f.hero, spell, talents.COOLDOWN, talents.SPELLS[spell][17])
        import spells
        cost = power.cost(spell, fight.f.hero)
        crit = Fight(kind, mastery, ups)
        crit.f.misses = lambda *a, **k: False
        random.random = lambda: 0.0
        k = await cast(crit, spell, min(20.0, talents.SPELLS[spell][31] / 1000 + 10.45), text)
        random.random = lambda: 0.5
        out[name + " (critical)"] = show(spell, k).split(":", 1)[1]
        if k["cd"] != r["cd"]:
            out[name + " (critical)"] += " cooldown over"
        crit.close()
        hard = Fight(kind, mastery, ups)
        hard.f.misses = lambda *a, **k: False
        await trouble(hard)
        if talents.SPELLS[spell][30] != 5:
            k = await cast(hard, spell, min(20.0, talents.SPELLS[spell][31] / 1000 + 10.45), text, low=True)
            out[name + " (in trouble)"] = show(spell, k).split(":", 1)[1] + ("" if k["cd"] else " cooldown over")
        hard.close()
        out[name] = ("" if r["cd"] else " no cooldown left") + show(spell, r).split(":", 1)[1] + f" cd {cd / 1000:.1f} cast {spells.cast_ms(fight.f.hero, fight.f.mods(), spell)} cost {cost[1]}"
        fight.close()
        await asyncio.sleep(0)
    out.update({"error": x for x in text.getvalue()[began:].splitlines() if " error" in x})
    return out


def on_all(fight):
    return [(who, talents.SPELLS[a][3], int(a), a.n) + ((a.shield,) if a.shield else ()) for who, u in [("me", fight.f), ("friend", fight.o.combat), ("foe", fight.main),
            ("foe2", fight.dummies[0])] for a in classfx.auras_on(u)]


def main():
    verbose = "-v" in ARGS
    names = [a for a in ARGS if a in KINDS] or list(KINDS)
    only = {int(a) for a in ARGS if a.isdigit()}
    text = io.StringIO()
    loop = Clock()
    asyncio.set_event_loop(loop)
    loop.set_exception_handler(lambda l, c: text.write(f"error {c.get('exception')!r}\n"))
    bad = 0
    with contextlib.redirect_stdout(text):
        for n in names:
            if "talents" not in ARGS:
                bad += loop.run_until_complete(check(n, only, verbose, text))
            else:
                bad += loop.run_until_complete(talents_of(n, only, text))
    print(f"{bad} to look at")


if __name__ == "__main__":
    main()
