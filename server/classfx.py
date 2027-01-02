"""What the skills and talents of the five classes do, from the client's own tables (spell_new, spell_effect).

Everything else (items, gear, guild spells, pets) keeps to spells.py, auras.py and procs.py: `MINE` tells them apart.

spell_new, besides the columns in spells.py: 20 least range, 24 what ends the aura (below), 32 interval, 67 stacks,
71 / 72 condition (1 / 2 target's life below / from col 72 %, 3 / 4 the same for the hero).
spell_effect: 4 whom (below), 5 radius (cm), 6 1 = lasting, 7 what, 9 base, 10 random part, 11 misc, 20 when a trigger
answers, conditions:
  12 aura needed on the target (on the hero for passive spells), 24 / 25 its fewest / most stacks
  14 aura needed on the caster, 26 / 27 the same
  16 state of the target: 1 slowed, 2 / 27 stunned, 3 chilled, 4 burning
  17 the caster: 8 in stealth, 14 under the life % written in the talent's text      19 the hero's life below so many %
Spell modifiers (lasting effects 8 flat, 9 %; col 11 = which number) act on the spells whose family mask (spell_new 44..60)
shares a bit with theirs: 1 duration, 3 radius, 4 critical chance, 5 casting time, 6 cooldown, 7 cost, 8 critical damage,
11 damage and healing, 19 the same over time, 15 more targets, 22 more damage from those spells (on a target),
25..28 and 33..36 the number of the 1st..4th effect, 29 and 37 the 5th one, 38 the 6th, 31 the condition of col 72, 39 the share of Burden
Bearer, 12 switches on the 5th effect, which otherwise sleeps (dormant). They were read off the talents' texts: e.g. 34
is +20% on "recover 30 Power", 31 with 70 lets Decapitate (target below 30%) work at any life.

Our estimates, where the files give no number: a chill slows by 30% (auras.CHILL_PCT); taking all the armor from a
monster, which has none here, is worth 25% more physical damage (ARMOR_WORTH); Fiery Revenge adds 58% of the share of
life lost with the hit; a monster under Influence hits the others with its own damage.
"""
import asyncio
import functools
import math
import random
import re
import struct
import time

import defence
import racial
import tables
import talents
from common import BRIEF, log

SPELLS, MASK = talents.SPELLS, talents.MASK
C_LEAST, C_BREAK, C_BASE, C_RANK, C_STACKS, C_COND = 20, 24, 29, 6, 67, 71


def signed(v):
    return v - (1 << 32) if isinstance(v, int) and v >= 1 << 31 else v


FX = {i: [signed(v) if n in (8, 9, 10, 11) else v for n, v in enumerate(r)] for i, r in talents.EFFECTS.items()}

# whom an effect reaches (spell_effect col 4)
SELF = (1, 15)
FRIENDS = (6, 9, 10, 11, 13, 17, 18, 19, 20, 21, 25)
FRONT, LINE = (3, 8), (22, 24)
# lasting effects
DOT, HOT, FIELD, ATTR, SLOW, MOD, MOD_PCT, CHILL, BURN, SLEEP, ATTR_PCT, PROC = 1, 2, 3, 4, 7, 8, 9, 11, 12, 13, 14, 15
SPEED, MORPH, POWER_TICK, LIFE_TICK, MANA_TICK, STEALTH, VANISH, MOVE_DOT = 16, 17, 18, 21, 22, 23, 24, 25
HASTE, CHARM, IMMORTAL, CONVERT, SILENCE, REFLECT, DEATHLESS, AGAIN = (26, 27), 28, 29, 30, 31, (33, 38), 34, 37
WALKING, PHYSICAL, MAGICAL, RESIST, IMMUNE, LOST, LOST_MOD, SHIELD = 39, 40, 41, 42, 48, (57, 58), (59, 60), 61
EXTRA, REVENGE, FEIGN, SEANCE, SHARE, DYING, SHORTER, HOT_POWER = 63, 64, 65, 66, 67, 68, 71, 72
BARRED = 73
STUNS = (10, 13, 44, 45, 62, 76)
# immediate ones that wait for something: they are kept like the lasting ones
POISON = 29
CHANCE_TYPES = (9, 40)
RADIUS, CRIT, CRIT_DAMAGE, DAMAGE, FIFTH, OVER_TIME, TARGETS, FROM_SPELLS, FIFTH_VALUES, CONDITION, BURDEN, SIXTH = \
    3, 4, 8, 11, 12, 19, 15, 22, (29, 37), 31, 39, 38
# when a trigger answers (col 20)
MELEE, MELEE_CRIT, RANGED, RANGED_CRIT = 1, 4, 0x100, 0x400
HURT_MELEE, HURT_MELEE_CRIT, HURT_SPELL, HURT_SPELL_CRIT, HURT = 1 << 1, 1 << 3, 1 << 16, 1 << 18, 1 << 14
DODGED, PARRIED, BLOCKED = 0x30, 0xc0, 0x2000
HIT, HIT_CRIT, HELP, CAST, MANY, ENDED = 1 << 15, 1 << 17, 1 << 19, 1 << 28, 1 << 29, 1 << 30
# what ends an aura (spell_new col 24)
B_HURT, B_NEXT, B_DEALT, B_MOVED = 0x2, 0x4, 0x10, 0x20

ARMOR_WORTH = 0.25
SPREAD = 5.0                    # m: how far a "nearby enemy" is when the table gives no radius
LINE_WIDTH = 3.0                # m on each side
FOREVER = 86400.0
MANY_HITS = 3
KEYNOTE = {17273, 17576}        # Lunar Eclipse, Blade of Fury: on until they are used again
NEXT = {10542, 17863, 16834}    # for the next spell of their family, without a time of their own
MORPHS = {17175, 17276, 17560}  # "Transforms the enemy into an animal": the time is in the text only, 4 s
MORPH_S, NO_TIME_S = 4.0, 3.0
# immediate effects that come back every interval ("every 1 sec for 4 sec"), by first rank
WAVES = {16805, 17201, 17770, 18001, racial.NOCTURNE, racial.EDIFICATION}
# "The caster must channel": they end when the hero moves
CHANNELS = {16805, 17235, 17291, 17312, 17856, 17770, 18001, racial.NOCTURNE, racial.EDIFICATION}
DECAPITATE = 16774              # "When Morale is fully recovered, the damage [...] will increase by 20%"
EINHERJAR = 16786               # "... for 30 sec or until you use up all your Morale"
SPENDS = {16833}                # Shredder: all the morale, not its cost
PEACEFUL = {16376, 17977, 17424, 17568, 17577, *racial.ACTIVE}     # "You cannot use this skill during combat"
RUSH, RUSH_STOP = 0x252, 2.0    # packet of a Charge; metres from the target where it stops (estimate)
RUSHES = 14                     # effect: the hero rushes to the target, no projectile to wait for
BODY = 1.0                      # m: a trap feels the side of a monster, not its middle (estimate)
KILLS = 17961                   # Deadly Strike
# passive spells that only another talent mentions, and what a talent that shares its 5th effect's mask really turns on
WITH = {17105: (17106, 17107, 17108, 17989), 16591: (17079,)}
TURNS_ON = {17080: {18304}, 17079: {16591}, 17095: {17094}}
REALM, REALM_OF_FREEDOM = 18121, 17081
SUFFERING, SUFFERING_PCT, SUFFERING_LIFE = 17904, 50, 25       # Divine Light: "by 50% to targets whose HP is under 25%"
DIVINE_LIGHT = 18610
ADRENALINE = 17097
WEAKNESS = 17311                # Asteroid Belt: "they cannot be shielded again for 30 sec"
# the "special effects" at more stacks of Thirst for Slaughter that the tables leave to the original server's scripts:
# first rank of the skill -> (fewest stacks, spell of rank 1, 2...)
THIRST = 16379
FINISH = {16380: (5, (17608, 17609, 17610, 17611, 17612, 17613, 17614, 17615, 18664)),
          16389: (3, (18002,)), 17619: (5, (17420,)), 17976: (5, (17420,))}
SAME = {17620: 17661}           # the other Metamorphosis
CROWN = (17661, 17928, 17929)   # Metamorphosis changes Crown of Flame too: its other version is in no effect
MIST = {18815: 5, 18832: 3}     # Violet Mist, Root Of Desire: the stacks of Thirst that make them poisonous
MIST_POISON = 18831
WARRIOR, LIGHTNING_SHIELD, SHIELD_HEALS = 1, 17234, 20795         # "... Lightning Shield ... will restore 5% of your Max HP"
REFRESHES = {16955: 17896}      # "refresh ... and Influence": not in the family mask


class Aura(int):
    """The id of a spell with what it does now: its effects (changed by the talents), stacks, end and caster. It goes
    where the plain ids of the buffs go (talents.mods, talents.modify, stats)."""
    es = ()
    n = 1
    end = 0.0
    by = None
    act = None
    bad = False
    shield = 0


def plain(es):
    """Loose effects, for the functions that take a spell."""
    a = Aura(0)
    a.es = es
    return a


def rows(spell):
    r = SPELLS.get(spell)
    return [(i, FX[x]) for i, x in enumerate(r[33:38]) if x in FX and FX[x][7] >= 0] if r else []


def lasting(e):
    return e[6] == 1 or e[7] == POISON


def _closure():
    """The skills and talents of the classes, with every spell they lead to."""
    import skills
    todo = [s for s in skills.OURS if s in SPELLS] + [s for v in talents.SKILLS.values() for s in v]
    todo += [s for _, v in FINISH.values() for s in v] + [17081, 17995, 17652, 17653]
    todo += racial.ACTIVE
    seen = set()
    while todo:
        s = todo.pop()
        if s in seen or s not in SPELLS or s < 10:
            continue
        seen.add(s)
        for _, e in rows(s):
            if e[6] != 1 and e[7] in (9, 29, 30, 40, 57, 63) or e[6] == 1 and e[7] in (PROC, AGAIN, WALKING, SEANCE, DYING):
                todo.append(e[11])
    return seen


MINE = _closure()
BY_RANK = {}
for _r in SPELLS.values():
    if _r[C_BASE] and _r[C_RANK]:
        BY_RANK.setdefault(_r[C_BASE], {})[_r[C_RANK]] = _r[0]
_FIFTH = [(s, SPELLS[s][MASK]) for s, r in SPELLS.items() if any(r[MASK]) and any(e[6] == 1 and e[7] in (MOD, MOD_PCT)
          and e[11] == FIFTH for _, e in rows(s))]
# the 5th effect of these works only with one of these talents (or pieces of gear)
OWNERS = {}
for _s in MINE:
    if SPELLS[_s][37] in FX and not SPELLS[_s][43] & 4:
        _o = {s for s, m in _FIFTH if s != _s and any(a & b for a, b in zip(m, SPELLS[_s][MASK]))}
        if _o:
            OWNERS[_s] = _o
del _r, _s
TEXTS = {r[0]: str(r[1]) for r in tables.load("String_Spell_en")[1]}
LIFE_TEXT = re.compile(r"(?:HP|Health) is (?:under|lower than|below) (\d+)%", re.I)


def life_limit(spell):
    """The life threshold written in the text of a talent (its own, or the one that gives the spell)."""
    up = next((u for u, v in talents.SKILLS.items() if spell in v or base_of(spell) in v), None)
    texts = [talents.TEXTS.get(talents.UPGRADES[up][7], "")] if up in talents.UPGRADES else []
    m = next((m for m in map(LIFE_TEXT.search, texts + [TEXTS.get(SPELLS[spell][7], "")]) if m), None)
    return int(m.group(1)) if m else None


def base_of(spell):
    r = SPELLS.get(spell)
    return r[C_BASE] or r[0] if r else spell


def same(a, b):
    return a == b or SAME.get(a, a) == SAME.get(b, b) or bool(a in SPELLS and b in SPELLS and SPELLS[a][C_BASE]
                                                               and SPELLS[a][C_BASE] == SPELLS[b][C_BASE])


def touches(a, b):
    """Does the talent spell a change the spell b?"""
    return talents.aims(a, b)


# ---------------------------------------------------------------------- units: the hero's Combat, a Rival, a creature
def hero_of(u):
    """The Combat of a hero (also of a pvp.Rival), None for a creature."""
    return u if hasattr(u, "auras") else getattr(u, "f", None)


def held(u):
    """{(spell, caster's guid): Aura} on a unit."""
    f = hero_of(u)
    if f is not None:
        return f.auras.fx
    if not hasattr(u, "fx"):
        u.fx = {}
    return u.fx


def auras_on(u):
    now = time.monotonic()
    return [a for a in list(held(u).values()) if a.end > now]


def effects_on(u, *kinds):
    """[(aura, effect)] of these kinds on a unit now."""
    return [(a, e) for a in auras_on(u) for e in a.es if e[7] in kinds]


def stacks(u, spell):
    return max((a.n for a in auras_on(u) if same(int(a), spell)), default=0)


def where(u):
    f = hero_of(u)
    return tuple(f.hero.get("pos", (0.0, 0.0, 0.0))) if f is not None else u.pos


def guid(u):
    f = hero_of(u)
    return f.hero_guid() if f is not None else u.guid


def alive(u):
    return u is not None and not u.dead and u.hp > 0


def life(f):
    """The hero's life in %. Its greatest life is the last one computed: talents can depend on this number."""
    return 100 * f.hero.get("hp", 1) / max(1, getattr(f, "last_max", 0) or f.hero.get("hp", 1))


def percent(u):
    return 100 * u.hp / max(1, u.max_hp)


def hidden(f):
    """Stealth, Midnight Domination, a feigned death: nobody finds the hero."""
    return bool(effects_on(f, STEALTH, VANISH, FEIGN))


def state(u, what):
    """spell_effect col 16."""
    f = hero_of(u)
    now = time.monotonic()
    if what in (2, 27):
        return f.stunned if f is not None else getattr(u, "disabled_until", 0) > now
    kinds = {e[7]: e for a in auras_on(u) for e in a.es}
    if what == 1:
        return SLOW in kinds or CHILL in kinds or (f.auras.slowed() > 0 if f is not None else getattr(u, "slowed", (0, 0))[0] > now)
    if what == 3:
        return CHILL in kinds or any(e[7] == SLOW and e[8] == 2 for a in auras_on(u) for e in a.es)
    if what == 4:
        return BURN in kinds
    return False


def casting(u):
    f = hero_of(u)
    return f.casting is not None if f is not None else getattr(u, "casting_until", 0) > time.monotonic()


def interrupt(u):
    """The spell the unit is casting stops."""
    f = hero_of(u)
    if f is not None:
        f.interrupt("stopped by an enemy")
    else:
        u.kicked = time.monotonic()


def silenced(u):
    import itemfx
    return itemfx.silenced(hero_of(u) or u) or bool(effects_on(u, SILENCE))


# ---------------------------------------------------------------------- what always works
def fight_of(c):
    import chat
    return getattr(chat.ONLINE.get(c.get("id")), "combat", None)


def caster_ok(e, f, spell):
    """Conditions of an effect about the hero who has it or casts it."""
    if e[14]:
        n = stacks(f, e[14]) if f is not None else 0
        if n < max(1, e[26]) or e[27] and n > e[27]:
            return False
    if e[17] == 8 and not (f is not None and (hidden(f) or getattr(f, "was_hidden", False))):
        return False
    if e[17] == 14 or e[19]:
        limit = e[19] or life_limit(spell)
        if limit and (f is None or life(f) >= limit):
            return False
    return True


def target_ok(e, u):
    """Conditions about the unit an effect is for."""
    if e[12]:
        n = stacks(u, e[12]) if u is not None else 0
        if n < max(1, e[24]) or e[25] and n > e[25]:
            return False
    return not e[16] or u is not None and state(u, e[16])


def live(e, f):
    """An effect that follows the life lost, as a plain one."""
    if e[7] in LOST + LOST_MOD:
        e, lost = list(e), 100 - life(f) if f is not None else 0
        e[7] = {57: ATTR, 58: ATTR_PCT, 59: MOD, 60: MOD_PCT}[e[7]]
        e[9] = round(max(0, lost) * e[9] / 100)
    elif e[7] == MOD and e[11] == talents.COOLDOWN and 0 < abs(e[9]) < 100:      # Rainbow's Gravity: 3 for "3 sec."
        e = list(e)
        e[9] *= 1000
    elif e[7] == MOD_PCT and e[11] == DAMAGE and e[9] >= 1000:                   # Seal of Flame: 1500 for "15%"
        e = list(e)
        e[9] //= 100
    return e


@functools.lru_cache(maxsize=1000)
def _passives(kind, mastery, level, ups):
    import skills
    c = {"kind": kind, "mastery": mastery, "level": level, "talents": list(ups)}
    ids = skills.passives(c) + [s for s in talents.spells(c) if talents.passive(s)]
    ids += [x for s in ids for x in WITH.get(s, ())]
    out = []
    for s in dict.fromkeys(ids):
        es = [e for _, e in rows(s) if e[6] == 1]
        a = Aura(s)                             # the same one every time, if nothing about it can change
        a.end, a.es = math.inf, es
        fixed = not any(any(e[12:20]) or live(e, None) is not e for e in es)
        out.append((s, SPELLS[s], es, a if fixed else None))
    return out


def passives(c):
    """The passive skills and talents of the hero that count now, as Auras."""
    import equipment
    f, out = fight_of(c), []
    for s, row, es, same_ in _passives(c.get("kind", 1), c.get("mastery", 0), c.get("level", 1), tuple(talents.learned(c))):
        if equipment.meets(c, row):
            a = same_
            if a is None:
                a = Aura(s)
                a.end = math.inf
                a.es = [live(e, f) for e in es if caster_ok(e, f, s) and target_ok(e, f)]
            out.append(a)
    return out


def converted(c, es, m):
    """[(effect as a plain attribute)] of "Increases Attack Power by 2% of your Armor Value" (30)."""
    out = []
    for e in es:
        if e[7] == CONVERT and e[10]:
            n = [0] * len(e)
            n[4], n[7], n[9], n[11] = 1, ATTR, attribute(c, m, e[9]) * e[10] // 10000, e[11]
            out.append(n)
    return out


def attribute(c, m, what, school=0):
    """A number of the hero by its attribute id (spell_effect col 11)."""
    import equipment
    import power
    import stats
    if what in (stats.STR, stats.AGI, stats.STA, stats.WIS):
        return stats.buffed(c, m)[what]
    return {0: lambda: talents.apply(equipment.armor(c), m, "armor"), 1: lambda: stats.max_hp(c, m),
            2: lambda: power.max_of(c), 29: lambda: stats.attack_power(c, m)[0],
            30: lambda: stats.attack_power(c, m)[1], 32: lambda: stats.levels(c, m, "crit_lv"),
            35: lambda: stats.block_value(c, m), 36: lambda: stats.levels(c, m, "dodge_lv"),
            37: lambda: stats.levels(c, m, "parry_lv"), 38: lambda: stats.spell_power(c, m, school),
            41: lambda: stats.healing_power(c, m)}.get(what, lambda: 0)()


# ---------------------------------------------------------------------- one spell taking effect
class Act:
    """A class spell of `f` (combat.Combat): main = the enemy it is for, ally = the friend (Combat), pos = the place of
    an area, me = who has the aura that triggers it, when it is not the caster."""

    def __init__(self, f, spell, main=None, ally=None, pos=None, me=None, can_miss=False, depth=0, times=1):
        self.f, self.c, self.spell, self.row = f, f.hero, int(spell), SPELLS[spell]
        self.main, self.ally, self.me, self.pos = main, ally, me or f, pos
        self.can_miss, self.depth, self.times = can_miss, depth, times
        self.missed, self.hit, self.crit, self.healed = {}, {}, False, False
        self.m = f.mods()
        self.buffs = passives(self.c) + talents.gear(self.c) + f.auras.active_buffs()
        self.kinds, self.on = {}, set()
        for b in self.buffs:
            if b == talents.CARDS:
                self.add(DAMAGE, MOD_PCT, talents.spell_mods(b)[0][2])
            elif talents.aims(b, self.spell):
                for kind, how, v in talents.spell_mods(b):
                    if kind == FIFTH:
                        self.on.add(int(b))
                    if kind == DAMAGE and not isinstance(b, Aura):          # on gear -45 and -10% mean more, too
                        v = abs(v)
                    self.add(kind, how, v)

    def add(self, kind, how, v):
        self.kinds.setdefault(kind, [0, 0])[how == MOD_PCT] += v

    def change(self, v, *kinds):
        flat = sum(self.kinds.get(k, (0, 0))[0] for k in kinds)
        pct = sum(self.kinds.get(k, (0, 0))[1] for k in kinds)
        return (v + flat) * (100 + pct) / 100

    # ---- the effects as the talents make them ----
    def effects(self):
        out = []
        for i, e in rows(self.spell):
            if i == 4 and not self.awake(e):
                continue
            kinds = (25 + i, 33 + i) if i < 4 else FIFTH_VALUES
            if any(k in self.kinds for k in kinds) and e[7] not in (SEANCE,):
                e = list(e)
                e[9] = int(self.change(e[9], *kinds))
            out.append(e)
        if SHIELD_HEALS in self.buffs and base_of(self.spell) == LIGHTNING_SHIELD:       # its 1st effect is armor, not life
            out = [_row(58, 1, talents.spell_mods(SHIELD_HEALS)[0][2]) if e[7] == ATTR and e[11] == 0 else e for e in out]
            out[0][6] = 0
        more = self.kinds.get(SIXTH, (0, 0))[0]
        if more > 0 and self.row[38] in FX and FX[self.row[38]][11] == THIRST:       # a set: "30% chance [of] 1 more stack"
            e = list(FX[self.row[38]])
            e[9], e[10] = more, 0
            out.append(e)
        return out

    def awake(self, e):
        owners = OWNERS.get(self.spell)
        if not owners:
            return True
        return bool(self.on & TURNS_ON.get(e[11], owners))

    # ---- whom ----
    def near(self, units, at, metres, but=()):
        x, y, z = at
        d = [((where(u)[0] - x) ** 2 + (where(u)[2] - z) ** 2, i, u) for i, u in enumerate(units)
             if u not in but and abs(where(u)[1] - y) <= 8]
        return [u for q, _, u in sorted(d, key=lambda t: t[:2]) if q <= metres * metres]

    def ahead(self, units, metres, line):
        x, _, z = where(self.f)
        if alive(self.main) and self.near([self.main], where(self.f), metres):
            dx, dz = where(self.main)[0] - x, where(self.main)[2] - z
        else:
            o = self.c.get("facing", 0.0)
            dx, dz = math.sin(o), -math.cos(o)
        d = math.hypot(dx, dz) or 1.0
        dx, dz = dx / d, dz / d
        out = []
        for u in self.near(units, where(self.f), metres):
            ux, uz = where(u)[0] - x, where(u)[2] - z
            on, off = ux * dx + uz * dz, abs(ux * dz - uz * dx)
            if on >= -0.5 and (off <= LINE_WIDTH if line else off <= max(1.5, on * 1.732)):       # 60 degrees a side
                out.append(u)
        return out

    def targets(self, e):
        t, metres = e[4], (e[5] or 0) / 100
        if metres:
            metres = self.change(metres, RADIUS)
        if t in SELF or t == 0 and not metres:
            return [self.me]
        if t in FRIENDS:
            return self.friends(t, metres)
        main = self.main if alive(self.main) else None
        if t == 2:
            return [main] if main is not None else []
        foes = [u for u in self.f.foes() if alive(u)]
        if t in (7, 12, 14) and main is None:
            return []
        if t == 7:
            more = int(self.change(0, TARGETS))
            return [main] + (self.near(foes, where(main), metres or SPREAD, (main,))[:more] if more > 0 else [])
        if t == 12:
            return self.near(foes, where(main), metres or SPREAD, (main,))[:1]
        if t == 14:
            return self.near(foes, where(main), metres or SPREAD)
        if t in FRONT + LINE:
            return self.ahead(foes, metres or SPREAD, t in LINE)
        at = self.pos if t == 16 and self.pos is not None else where(main) if t == 16 and main is not None else where(self.me)
        return self.near(foes, at, metres or SPREAD)

    def friends(self, t, metres):
        import gs
        import pvp
        here = hero_of(self.me) or self.f
        one = self.ally or here
        if t in (6, 21):
            return [one]
        around = [here]
        for s in pvp.allies(here.s):
            if s is not here.s and getattr(s, "visible", False) and s.hero.get("map", 1) == here.hero.get("map", 1):
                around.append(gs.fight(s))
        around = [f for f in around if not f.dead]
        if t == 9:
            return [one] + self.near(around, where(one), metres or SPREAD, (one,))[:max(0, int(self.change(0, TARGETS)))]
        at = where(one) if t == 10 else self.pos if t in (17, 18) and self.pos is not None else where(here)
        return self.near(around, at, metres or SPREAD, (here,) if t in (20, 25) else ())

    # ---- doing it ----
    def run(self):
        f, first = self.f, base_of(self.spell)
        thirst = stacks(f, THIRST)
        now, last, waves = [], [], []
        es = self.effects()
        if thirst >= MIST.get(first, 99):
            es.append(_row(30, 1))
            es[-1][6], es[-1][9], es[-1][11] = 0, 100, MIST_POISON
        for e in es:
            if not caster_ok(e, f, self.spell):
                continue
            if lasting(e):
                last.append(e)
            elif self.row[32] and self.row[31] and (e[7] == 30 or first in WAVES):
                waves.append(e)
            else:                                    # a damage asks before the spell changes the target
                ok = e[7] in CHANCE_TYPES or [u for u in self.targets(e) if target_ok(e, u)] if e[12] or e[16] else None
                now.append((e, ok if isinstance(ok, list) else None))
        for e, only in now:
            self.at_once(e, only)
        if self.spell in MORPHS and alive(self.main):
            self.put(self.main, [_row(STUNS[0], 2)], MORPH_S, B_HURT if self.spell != 17560 else 0)
        self.land(last)
        if waves:
            self.start_waves(waves, first)
        if first in FINISH and thirst >= FINISH[first][0]:
            ids = FINISH[first][1]
            trigger(f, ids[min(max(self.row[C_RANK], 1), len(ids)) - 1], self.main, me=self.me, depth=self.depth + 1)
        return self.hit

    def start_waves(self, es, first):
        secs, step = self.length(), self.row[32] / 1000
        n = max(1, int(secs / step + 0.01))
        if first in WAVES:                                           # Lava Flow: 4 times in 2 s, at 0, 0.6, 1.2, 1.8
            n = math.ceil(secs / step - 0.01)
        fixed = self.pos
        if fixed is None and any(e[4] == 2 for e in es) and self.main is not None:
            fixed = where(self.main)
        elif fixed is None and not effects_on(self.f, SEANCE):       # the Flame Knight's storms go with it
            fixed = where(self.me)
        late = secs <= step + 0.01                                   # Annihilate: one blast at the end

        async def waves():
            for i in range(n):
                if late or i:
                    await asyncio.sleep(step)
                if self.f.dead or getattr(self.f.s, "hero", None) is None:
                    return
                for e in es:
                    if e[7] == 30:
                        if target_ok(e, self.main):
                            show_at(self.f, e[11], fixed or where(self.me))
                            trigger(self.f, e[11], self.main, self.ally, fixed or where(self.me), self.me, self.depth + 1)
                    else:
                        self.at_once(e)
        t = self.f.auras.spawn(waves())
        if first in CHANNELS:
            self.f.channel_at = time.monotonic()
            self.f.channel = (t, self.spell, where(self.f), time.monotonic() + secs)

    def length(self):
        """How long its auras last (s)."""
        return max(0.0, self.change(self.row[31], talents.DURATION)) / 1000

    def at_once(self, e, only=None):
        t, base, misc = e[7], e[9], e[11]
        if t in (9, 30, 40, 57):
            units = self.targets(e) if t != 30 else [self.main]
            for u in units:
                if u is not None and u in self.missed and self.missed[u]:
                    continue
                if t != 30 and not target_ok(e, u) or t == 57 and not (u is not None and casting(u)):
                    continue
                import procs
                if t != 30 and (base <= 0 or not procs.roll(base)):
                    continue
                g = hero_of(u) if u is not None and not hasattr(u, "f") else None
                foe = u is not None and g is None
                # a spell for the hero itself, or for a friend; one on an enemy has that enemy as its target
                trigger(self.f, misc, u if foe and u is not self.me else self.main, g if g is not self.f else self.ally,
                        self.pos if t != 30 or self.pos is not None else where(self.main) if e[4] == 2 and self.main is not None
                        else where(self.me), self.me, self.depth + 1, max(1, e[10] or 1))
        elif t in (0, 5, 10, 16, 18, 19, 42):
            return
        elif t == 25:
            self.raise_dead(e)
        elif t == 63:
            self.f.auras.spawn(self.trap(e))
        elif t == 15:
            self.reset(misc)
        elif t in (12, 64):
            for u in self.targets(e):
                for a in auras_on(u):
                    if same(int(a), misc):
                        if t == 64 and a.n > max(1, base):
                            a.n -= max(1, base)
                        else:
                            remove(u, a)
        elif t == 13:
            for u in self.targets(e):
                if hero_of(u) is not None:
                    free(hero_of(u))
        elif t == 65:
            for u in self.targets(e):
                for a in auras_on(u):
                    if same(int(a), misc):
                        a.end += base / 1000
        else:
            for u in only if only is not None else self.targets(e):
                self.one(e, u)

    def one(self, e, u):
        """An immediate effect on one unit."""
        import chase
        import power
        t, base, misc = e[7], e[9], e[11]
        f = hero_of(u)
        foe = f is None or hasattr(u, "f")
        if t in (26, 58) and not foe:
            n = f.max_hp * base // 10000
            if n < 0:
                lose_life(f, -n)
            elif n:
                self.heal(f, n, plain=True)
        elif t in (26, 58):
            if base < 0:
                self.f.hit(u, max(1, u.max_hp * -base // 10000), spell=self.spell, dot=True)
        elif t in (3, 67):
            if foe:
                return
            n = roll(e)
            if t == 67:
                n = attribute(self.c, self.m, 41) * n // 100 + misc
            self.heal(f, n)
        elif t in (6, 32, 55):
            if f is None:
                return
            kind = f.power.kind if misc == 5 else misc
            if t == 6:
                f.power.gain(kind, base)
            elif t == 55:                            # "restoring 92% of your base Mana": without gear and buffs
                import stats
                f.power.gain(kind, stats.base_mana(f.hero) * base // 10000)
            else:
                f.power.gain(kind, f.power.top(kind) * base // 10000)
        elif t == 14:
            if foe:
                self.jump(u)
        elif t in (61, 62):
            if f is None and not u.returning and not u.dummy:
                x, y, z = where(self.f)
                d = chase.flat(u.pos, (x, y, z))
                if d > chase.STOP:
                    k = chase.STOP / d
                    dest = (x + (u.pos[0] - x) * k, y, z + (u.pos[2] - z) * k)
                    chase.walk(u, dest, 25.0)
                    chase.advance(u, dest, d)
                self.f.provoke(u)
        elif t == 35:
            if f is None:
                taunt(self.f, u)
        elif t == 43:
            if foe:
                interrupt(u)
        elif t == 20:
            if f is not None:
                import items
                items.give(f.s, misc, max(1, base))
        else:
            n = self.amount(e, u)
            if n and foe:
                self.hurt(e, u, n)

    def jump(self, u):
        """Charge, Lucid Dreaming: the hero rushes to the target. S->C 0x252 (0x54e128): u64 unit, 3 float position,
        float direction (radians), u32 1 = the client draws the rush from the old place (0x306748)."""
        x, y, z = where(u)
        a, _, b = where(self.f)
        d = math.hypot(a - x, b - z)
        if d <= RUSH_STOP:
            return
        dest = [x + (a - x) * RUSH_STOP / d, y, z + (b - z) * RUSH_STOP / d]
        self.c["pos"], self.c["facing"] = dest, math.atan2(x - a, b - z)
        self.f.s.send(RUSH, struct.pack("<Q4fI", self.f.hero_guid(), *dest, self.c["facing"], 1))

    def reset(self, misc):
        """Cooldowns that are over: of one spell, or of the family of this one."""
        import castfx
        import skills
        cd = self.f.cooldowns
        for s in skills.known(self.c):
            if s in MINE and cd.key(s) in cd.until and (same(s, misc) if misc else touches(self.spell, s)
                                                        or same(s, REFRESHES.get(self.spell, -1))):
                for x in cd.sharing(cd.key(s)):
                    castfx.ready(self.f.s, x)
                cd.until.pop(cd.key(s), None)

    def raise_dead(self, e):
        import arena
        f = self.ally
        if f is None or not f.dead:
            return
        f.revive(e[9] / 100)
        arena.close_death(f.s)
        f.power.set(f.power.max * e[11] // 100)
        log(f"GS   {self.c['name']} brings {f.hero['name']} back to life")

    async def trap(self, e):
        """It waits on the ground for the first enemy to come near."""
        at, end = where(self.f), time.monotonic() + self.length()
        old = getattr(self.f, "traps", {})
        self.f.traps = {**old, self.spell: at}
        await asyncio.sleep(e[9] / 1000)
        while time.monotonic() < end and self.f.traps.get(self.spell) is at:
            near = self.near([u for u in self.f.foes() if alive(u)], at, (e[5] or 200) / 100 + BODY)
            if near:
                self.f.traps.pop(self.spell, None)
                show_at(self.f, e[11], at)
                hit = trigger(self.f, e[11], near[0], pos=at, depth=1)
                for u in hit or ():
                    self.f.provoke(u)
                return
            await asyncio.sleep(0.25)

    # ---- numbers ----
    def weapon(self, slot, u=None):
        """A hit of the main hand (13), the other hand (14) or the bow (15) weapon on u."""
        import combat
        import defence
        import spells
        w = spells.weapon_at(self.c, slot)
        if w is None and slot == 14:
            return 0
        lo, hi = combat.damage_range(self.c, self.m) if w is None or slot == 13 else spells.combat_range(self.c, self.m, w)
        n = random.randint(lo, hi) + int(defence.against(self.c, u, defence.AP_AGAINST) * combat.SWING_S / 14)
        n = talents.apply(n, self.m, "attack")
        return talents.apply(n, self.m, {13: "damage", 14: "off_damage", 15: "ranged_damage"}[slot])

    def amount(self, e, u):
        t, base, misc = e[7], e[9], e[11]
        if t in (1, 68):
            return u.hp if self.spell == KILLS and not boss(u) else 0 if self.spell == KILLS else max(0, roll(e))
        if t in (23, 27, 28):
            n = self.weapon({23: 13, 27: 14, 28: 15}[t], u)
            return 0 if t == 27 and not n else n * (misc or 100) // 100 + roll(e)
        if t == 21:
            pw = self.f.power.cur
            if not (e[10] and random.random() * 100 >= e[10]):       # "a 60% chance of the cost decreasing by 100%"
                self.f.power.set(0)
            return pw * base // 100
        if t == 22:
            more = defence.against(self.c, u, {29: defence.AP_AGAINST, 38: defence.SP_AGAINST}[misc]) if misc in (29, 38) else 0
            return more * base // 100 + attribute(self.c, self.m, misc, max(0, e[8])) * base // 100 + (e[10] or 0)
        if t == 31:
            return base + attribute(self.c, self.m, 0) * (misc or 100) // 100
        if t == 66:
            return attribute(self.c, self.m, 38, e[8] if 1 <= e[8] <= 6 else 0) * roll(e) // 100 + misc
        return 0

    def hurt(self, e, u, n):
        import gearfx
        import spells
        import stats
        if not alive(u):
            return
        magic = e[8] if e[8] in spells.MAGIC and e[7] not in (23, 27, 28) else 0
        if self.can_miss and u not in self.missed:
            self.missed[u] = self.f.misses(u, magic)
        if self.missed.get(u):
            return
        if self.spell != KILLS:
            if base_of(self.spell) == DECAPITATE and self.f.was_full:
                n *= 1.2
            n = self.change(n, DAMAGE) + (gearfx.torn(getattr(u, "f", u)) if self.c.get("kind") == WARRIOR else 0)
            n *= (100 + abs(self.kinds.get(10, (0, 0))[1]) + self.m.get("skill_damage", (0, 0))[0]
                  + self.m.get("skill_damage", (0, 0))[1]) / 100
        chance = stats.spell_crit_pct(self.c, self.m) if magic else stats.crit_pct(self.c, self.m)
        crit = random.random() * 100 < self.change(chance, CRIT)
        if crit:
            n *= (stats.SPELL_CRIT_MULT if magic else stats.CRIT_MULT) * (1 + sum(self.kinds.get(CRIT_DAMAGE, (0, 0))) / 100)
            self.crit = True
        self.hit[u] = self.hit.get(u, False) or crit
        self.f.hit(u, max(1, int(n)), crit, magic, spell=self.spell)

    def heal(self, f, n, plain=False):
        import stats
        if f.dead:
            return
        if not plain:
            n = self.change(n, DAMAGE)
            if SUFFERING in self.buffs and same(self.spell, DIVINE_LIGHT) and percent(f) < SUFFERING_LIFE:
                n *= 1 + SUFFERING_PCT / 100
            if random.random() * 100 < self.change(stats.spell_crit_pct(self.c, self.m), CRIT):
                n *= stats.SPELL_CRIT_MULT * (1 + sum(self.kinds.get(CRIT_DAMAGE, (0, 0))) / 100)
                self.crit = True
            self.healed = True
        self.f.count_healing(f.heal(int(n)), f)
        log(f"GS   {self.row[3]}: heals {f.hero['name']} {int(n)}")

    # ---- what stays ----
    def land(self, es):
        if not es:
            return
        secs, brk = self.length(), self.row[C_BREAK]
        if not self.row[31]:
            if base_of(self.spell) in KEYNOTE or self.spell in NEXT:
                secs = FOREVER
            elif any(e[7] in STUNS for e in es):
                secs = NO_TIME_S
            else:
                return
        if secs <= 0:
            return
        reach = {}
        for e in es:
            for u in self.targets(e):
                if target_ok(e, u) and not self.missed.get(u) and (hero_of(u) is not None or alive(u)):
                    reach.setdefault(u, []).append(e)
        for u, own in reach.items():
            self.put(u, own, secs, brk)

    def put(self, u, es, secs, brk=0):
        """The aura of this spell on one unit."""
        import auras
        import pvp
        f, foe = hero_of(u), hero_of(u) is None or hasattr(u, "f")
        es = [self.final(e, u) for e in es]
        if foe and f is not None:                    # a rival: pvp.py has the rules for stuns and slows
            if pvp.spared(self.f, u) or pvp.target(self.f.s, u.guid) is None:      # or the blow ended the duel
                return
            stun = next((e for e in es if e[7] in STUNS + (CHARM,)), None)
            slow = next((e for e in es if e[7] in (SLOW, CHILL)), None)
            if stun is not None and pvp.stun(self.f, u, self.spell, secs) and brk & 0x42:
                f.sleeping = self.spell
            elif slow is not None and stun is None:
                pvp.slow(self.f, u, self.spell, slow[9] or auras.CHILL_PCT, secs)
            if any(e[7] == SILENCE for e in es):
                secs = 0 if resists(f, SILENCE) else pvp.control(f, secs)
                if secs:
                    interrupt(u)
            es = [e for e in es if e[7] not in STUNS + (CHARM, SLOW, CHILL)]
            if not es or secs <= 0:
                return
        store, key = held(u), (self.spell, self.f.hero_guid())
        a, now = store.get(key), time.monotonic()
        fresh = a is None or a.end <= now
        if fresh:
            a = store[key] = Aura(self.spell)
            a.n = 0
        most = max(1, self.row[C_STACKS])
        a.n = min(most, a.n + self.times)
        a.es, a.end, a.by, a.act, a.bad, a.brk = es, now + secs, self.f, self, foe, brk
        a.shield = sum(e[9] for e in es if e[7] == SHIELD)
        if f is not None:
            f.auras.active[self.spell] = a.end
            auras.add(f.s, f.hero_guid(), self.f.hero_guid(), self.spell, secs * 1000)
        else:
            self.f.auras.show_on(u, self.spell, secs * 1000)
        if fresh or not BRIEF:
            log(f"GS   {self.row[3]} ({self.spell}) on {guid(u) & 0xffffffff}: {secs:.1f} s" + (f", {a.n} times" if a.n > 1 else ""))
        changed(u, a)
        if fresh:
            (f or self.f).auras.spawn(watch(u, a, key))
        if foe and f is None:
            self.f.provoke(u)

    def final(self, e, u):
        """A lasting effect with its numbers."""
        e = list(e)
        if e[7] in (DOT, HOT, MOVE_DOT):
            e[9], e[10] = int(self.change(e[9], OVER_TIME)), int(self.change(e[10] or 0, OVER_TIME))
        elif e[7] == HOT_POWER:
            e[9], e[10], e[11] = int(self.change(attribute(self.c, self.m, 41) * roll(e) // 100 + e[11], OVER_TIME)), 0, 0
        elif e[7] == SHIELD:
            e[9], e[10] = max(0, attribute(self.c, self.m, e[11]) * e[9] // 100 + (e[10] or 0)), 0
        elif e[7] == FIELD:                          # Bolstering Charge: 30% less damage
            e[7], e[9] = EXTRA, e[11]
        elif e[7] == REVENGE:
            e[7], e[9] = MOD_PCT, round(e[9] * getattr(self.f, "last_hurt", 0))
        elif e[7] == SHARE:
            e[10] = max(0, self.change(100, BURDEN))
        return e


def _row(kind, whom, base=0):
    e = [0] * 28
    e[4], e[6], e[7], e[8], e[9] = whom, 1, kind, -1, base
    return e


def roll(e):
    base, rng = int(e[9]), int(e[10] or 0)
    return random.randint(min(base, base + rng), max(base, base + rng))


def boss(u):
    import bosses
    return hero_of(u) is None and bosses.is_boss(u)


def lose_life(f, n):
    """The price of a skill: it does not kill."""
    f.set_hp(max(1, f.hp - n))


def show_at(f, spell, at):
    import castfx
    import combat
    if castfx.visual(spell):
        castfx.go(f.s, f.hero_guid(), spell, combat.target_struct(0, tuple(at)))


# ---------------------------------------------------------------------- triggered spells
def allowed(f, spell, main):
    """The triggered spell's own condition, least range and cooldown."""
    r = SPELLS[spell]
    if r[C_LEAST] and main is not None:
        d = math.dist(where(f)[::2], where(main)[::2])
        if d < r[C_LEAST] or r[21] and d > r[21]:
            return False
    if not condition(f, spell, main):
        return False
    if not hasattr(f, "proc_ready"):
        f.proc_ready = {}
    now = time.monotonic()
    if f.proc_ready.get(spell, 0) > now:
        return False
    if r[17]:
        f.proc_ready[spell] = now + talents.modify(f.hero, spell, talents.COOLDOWN, r[17]) / 1000
    return True


def condition(f, spell, main):
    """spell_new col 71 / 72."""
    r = SPELLS[spell]
    kind, limit = r[C_COND], r[C_COND + 1]
    if not kind:
        return True
    limit = talents.modify(f.hero, spell, CONDITION, limit)
    u = main if kind in (1, 2) else f
    if u is None:
        return False
    return percent(u) < limit if kind in (1, 3) else percent(u) >= limit


def trigger(f, spell, main=None, ally=None, pos=None, me=None, depth=1, times=1):
    if spell not in SPELLS or depth > 6 or f.dead and me in (None, f):
        return None
    if not allowed(f, spell, main):
        return None
    if depth < 3 and not BRIEF:
        log(f"GS   -> {SPELLS[spell][3]} ({spell})")
    return Act(f, spell, main, ally, pos, me, depth=depth, times=times).run()


def fire(f, when, cr=None, spell=None, victims=None):
    """Something happened to the hero, or it did something: the talents and auras that answer. victims: {unit: was it a
    critical hit} of a spell."""
    c = f.hero
    if spell is not None and spell not in SPELLS:
        spell = None
    done = set()
    for part in (when & ~(CAST | MANY), when & (CAST | MANY)):      # Pray for Flame: the hit uses it up, the cast renews it
        if not part:
            continue
        for a in passives(c) + auras_on(f):
            if spell is not None and any(SPELLS[a][MASK]) and not touches(a, spell):
                continue
            if a == ADRENALINE and spell is not None and part & (HIT | HIT_CRIT):
                f.power.gain(3, FX[SPELLS[a][35]][9])
            for e in a.es:
                if e[7] not in (PROC, POISON) or not e[20] & part or e[11] == spell or e[9] <= 0:
                    continue
                if not (caster_ok(e, f, a) and target_ok(e, f)):
                    continue
                each = [cr]
                if victims and part & (HIT | HIT_CRIT) and at_target(e):
                    each = [u for u, crit in victims.items() if e[20] & (HIT_CRIT if crit else HIT)]
                for u in each:
                    if (e[11], u) in done or (at_target(e) and not alive(u)):
                        continue
                    import procs
                    if procs.roll(e[9]):
                        done.add((e[11], u))
                        trigger(f, e[11], u if alive(u) else None, me=f)


def at_target(e):
    """Is this trigger for the enemy (and not for the hero)?"""
    return e[4] == 2 or any(x[4] in (2, 7, 14) for _, x in rows(e[11]))


def finished(u, a):
    """An aura is over, or its shield broke: "When Glacial Shell is broken..."."""
    f = hero_of(u)
    for e in a.es:
        if e[7] == PROC and e[20] & ENDED and e[9] > 0 and f is not None and not f.dead:
            trigger(a.by if a.by.s is f.s else f, e[11], None, me=f)


# ---------------------------------------------------------------------- auras as time goes by
TICKS = (DOT, HOT, POWER_TICK, LIFE_TICK, MANA_TICK, MOVE_DOT, AGAIN, WALKING, HOT_POWER)


async def watch(u, a, key):
    """Its ticks, then its end."""
    step = (SPELLS[a][32] or 2000) / 1000
    ticks = any(e[7] in TICKS for e in a.es)
    due = time.monotonic() + step if ticks else math.inf
    at = where(u)
    while held(u).get(key) is a:
        if has_left(a.by):                          # its player left: nobody does this damage any more
            remove(u, a)
            return
        now = time.monotonic()
        if now >= due - 0.01 and due <= a.end + 0.1:
            here = where(u)
            moved, at = math.dist(at[::2], here[::2]) > 0.3, here
            due += step
            try:
                tick(u, a, moved)
            except Exception as e:  # noqa: BLE001
                log(f"GS aura error: {int(a)} {e!r}")
        elif now >= a.end - 0.01:
            remove(u, a, over=True)
            return
        else:
            await asyncio.sleep(max(0.01, min(due if due <= a.end + 0.1 else a.end, a.end if a.end > now else due) - now))


def gone(u, by):
    """Out of the fight: dead, or no longer around."""
    f = hero_of(u)
    if f is not None:
        return f.dead or getattr(f.s, "hero", None) is None
    return not alive(u) or by.creature(u.guid) is None


def tick(u, a, moved=False):
    import procs
    f, by = hero_of(u), a.by
    if gone(u, by):
        if f is None:
            remove(u, a)
        return
    enemy = u if f is None else None
    if f is not None and by.s is not f.s and a.bad:
        import pvp
        enemy = pvp.of(f.s)
    for e in list(a.es):
        t = e[7]
        if t == DOT or t == MOVE_DOT and moved:
            if enemy is not None:
                by.hit(enemy, max(1, roll(e) * a.n), magic=e[8] if 1 <= e[8] <= 6 else 0, spell=int(a), dot=True)
        elif t in (HOT, HOT_POWER) and f is not None:
            by.count_healing(f.heal(roll(e) * a.n), f)
        elif t == POWER_TICK and f is not None:
            f.power.gain(e[11], e[9] * a.n)
            if base_of(a) == EINHERJAR and f.power.cur <= 0:
                remove(u, a, over=True)
                return
        elif t == MANA_TICK and f is not None:
            f.power.gain(e[11], f.power.top(e[11]) * e[9] // 10000)
        elif t == LIFE_TICK:
            n = u.max_hp * e[9] * a.n // 10000
            if f is None or enemy is not None:
                by.hit(enemy, max(1, -n), magic=True, spell=int(a), dot=True)
            elif n < 0:
                lose_life(f, -n)
            else:
                f.count_healing(f.heal(n))
        elif t == AGAIN or t == WALKING and moved:
            if (f is None or caster_ok(e, f, a)) and procs.roll(e[9]):
                if t == WALKING and f is not None:            # Royal Flame-step: the wall of fire, one piece every 2 m
                    old = getattr(f, "trail", None)
                    if old is not None and math.dist(old[::2], where(f)[::2]) < 2.0:
                        continue
                    f.trail = where(f)
                trigger(by if f is None else f, e[11], enemy or a.act.main, pos=where(u) if t == WALKING else None,
                        me=u if f is None else f, depth=2)
        if gone(u, by):
            return


async def loop(f):
    """The passive ones that work by themselves: "every 12 sec", "when you move", "your HP is under 30%"."""
    due, at, still, prev = {}, None, time.monotonic(), None
    while True:
        await asyncio.sleep(0.4)
        c = getattr(f.s, "hero", None)
        if c is None or f.dead:
            continue
        try:
            now = time.monotonic()
            moved = at is not None and math.dist(at[::2], where(f)[::2]) > 0.1
            at = where(f)
            if moved:
                still = now
            for a in passives(c):
                r = SPELLS[a]
                step = max(400, r[32] or 1000) / 1000
                for e in a.es:
                    if e[7] not in (AGAIN, WALKING) or e[7] == WALKING and not moved or now < due.get((a, e[0]), 0):
                        continue
                    if SPELLS[e[11]][C_BREAK] & B_MOVED and now - still < step:        # Brutal Expulsion: standing still
                        continue
                    due[a, e[0]] = now + step
                    trigger(f, e[11], None, me=f, depth=2)
            hurt = life(f)                       # talents that follow the life: the numbers on the screen again
            if prev is not None and abs(hurt - prev) >= 5 and any(e[7] in LOST or e[19] for a in passives(c)
                                                                  for _, e in rows(a)):
                f.on_stats_changed()
                prev = hurt
            prev = hurt if prev is None else prev
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log(f"GS talents error: {e!r}")


STATS = (ATTR, ATTR_PCT, EXTRA, CONVERT) + HASTE + LOST


def changed(u, a):
    """An aura came or went: what depends on it."""
    import chase
    f, kinds = hero_of(u), {e[7] for e in a.es}
    if f is None:
        now = time.monotonic()
        slows = [(x.end, max(1, (e[9] or 30) * (x.n if e[9] else 1))) for x, e in effects_on(u, SLOW, CHILL)]
        if SLOW in kinds or CHILL in kinds:
            pct = max((p for _, p in slows), default=0)
            u.slowed = (max((end for end, p in slows if p == pct), default=0), min(100, pct))
        if kinds & set(STUNS) or CHARM in kinds:
            was = getattr(u, "disabled_until", 0) > now
            u.disabled_until = max((x.end for x, e in effects_on(u, *STUNS, CHARM) if e[7] != CHARM or e[11] == 100), default=0)
            if u.disabled_until > now and not was:
                interrupt(u)
                chase.halt(u)
        if SILENCE in kinds:
            interrupt(u)
        return
    if kinds & set(STATS):
        f.on_stats_changed()
    if SPEED in kinds:
        import mounts
        mounts.of(f.s).send_speed()
    if MORPH in kinds:
        f.auras.send_model()
    if kinds & {STEALTH, VANISH, FEIGN} and hidden(f):
        for t in list(f.aggro.values()):         # the monsters lose the hero
            t.cancel()
        import players
        for s in players.seen_by(f.s):           # and so do the players that were hitting it
            x = s.combat
            if x is not None and x.target == f.hero_guid() and x.task is not None and not x.task.done():
                x.stop_auto()
    if kinds & {STEALTH, VANISH}:                # out of the rivals' sight, or in it again
        import players
        if hidden(f) and f.task is not None and not f.task.done():
            f.stop_auto()                        # its own next blow would give it away
        players.update(f.s)
    if a in held(f).values() and kinds & set(STUNS):
        f.interrupt("it cannot act")
        f.stunned_until = max(f.stunned_until, a.end)
        f.stun_icon = (a.by.hero_guid(), int(a))


def has_left(f):
    """Has the player of this Combat left the world?"""
    return getattr(f.s, "combat", None) is not f


def remove(u, a, over=False):
    """over: it ends by itself (or its shield broke), and may leave something behind."""
    import auras
    import chat
    store = held(u)
    key = next((k for k, x in store.items() if x is a), None)
    if key is None:
        return
    del store[key]
    f = hero_of(u)
    if f is not None:
        if not stacks(f, int(a)):
            f.auras.active.pop(int(a), None)
        if getattr(f.s, "hero", None) is None:
            return
        auras.remove(f.s, f.hero_guid(), key[1], int(a))
    elif not u.dead:
        s = a.by.s if not has_left(a.by) else next((x for x in chat.ONLINE.values() if getattr(x, "creatures", {}).get(u.guid) is u), None)
        if s is not None:
            auras.remove(s, u.guid, key[1], int(a))
    changed(u, a)
    if over and not (a.shield > 0):
        finished(u, a)
        if f is not None and any(e[7] == SHIELD for e in a.es):
            import gearfx
            gearfx.shield_fell(f, int(a))


def clear(u, shorter=None):
    """Every aura of the unit ends (the ones that last less than so many seconds)."""
    now = time.monotonic()
    for a in list(held(u).values()):
        if shorter is None or a.end - now < shorter:
            remove(u, a)


def free(f):
    """Every control effect and debuff on the hero ends."""
    import auras
    now = time.monotonic()
    if f.stunned:
        f.stunned_until = 0.0
        by, sp = getattr(f, "stun_icon", (0, 0))
        auras.remove(f.s, f.hero_guid(), by, sp)
    if getattr(f, "silenced_until", 0) > now:
        f.silenced_until = 0
    f.auras.free()
    for a in auras_on(f):
        if a.bad:
            remove(f, a)


def drop(u, flag):
    """The auras that this breaks: damage taken or dealt, a step."""
    for a in auras_on(u):
        if getattr(a, "brk", 0) & flag:
            remove(u, a)


def on_move(f):
    """The hero took a step."""
    import combat
    drop(f, B_MOVED)
    ch, now = getattr(f, "channel", None), time.monotonic()
    if ch is None or now >= ch[3] or math.dist(ch[2][::2], where(f)[::2]) <= 0.5:
        return
    if now - f.channel_at < combat.CAST_SETTLE_S:       # still the last step before the skill
        f.channel = (*ch[:2], where(f), ch[3])
    else:
        stop_channel(f, "the hero moved")


def stop_channel(f, why):
    import castfx
    t, spell, _, end = f.channel
    f.channel = None
    if time.monotonic() >= end:
        return
    if t is not None:
        t.cancel()
    castfx.stop(f.s, f.hero_guid(), spell)
    key = (spell, f.hero_guid())
    import gs
    import pvp
    for u in list(getattr(f.s, "creatures", {}).values()) + [f] + [gs.fight(s) for s in pvp.allies(f.s) if s is not f.s]:
        a = getattr(u, "fx", {}).get(key) if hero_of(u) is None else held(u).get(key)
        if a is not None:
            remove(u, a)
    log(f"GS {spell}: stopped ({why})")


# ---------------------------------------------------------------------- damage
def received(by, u, dmg, magic, spell):
    """Damage on an enemy after what is on it: more damage taken, from certain spells, a broken armor."""
    pct = 0
    for a in auras_on(u):
        for e in a.es:
            if e[7] in (MAGICAL if magic else PHYSICAL, EXTRA) or e[7] in (ATTR, ATTR_PCT) and e[11] == 83:
                pct += e[9] * a.n if hero_of(u) is None else 0       # a hero's own: defend, talents.mods
            elif e[7] in (MOD, MOD_PCT) and e[11] == FROM_SPELLS and spell in SPELLS and touches(a, spell):
                pct += e[9] * a.n
            elif e[7] == ATTR_PCT and e[11] == 0 and not magic and hero_of(u) is None:
                pct -= e[9] * a.n * ARMOR_WORTH
    return max(0, int(dmg * (100 + pct) / 100))


def after_hit(by, u, dot):
    """The enemy was hurt: sleep ends, the hero comes out of the shadows, what answers to its wounds."""
    if not dot:
        drop(by, B_DEALT)
    drop(u, B_HURT | 0x40)
    f = hero_of(u)
    if f is not None:
        return
    for a in auras_on(u):
        for e in a.es:
            if e[7] == PROC and e[20] & HURT and alive(u) and not has_left(a.by):
                import procs
                if procs.roll(e[9]):
                    trigger(a.by, e[11], u, me=u, depth=3)


_reflecting = False


def defend(f, dmg, magic, by):
    """Damage on the hero after its own skills: less damage, a share for the Flame Knight, shields, reflection."""
    global _reflecting
    if effects_on(f, IMMORTAL):
        return 0
    kind = MAGICAL if magic else PHYSICAL
    pct = sum(e[9] * getattr(a, "n", 1) for a in passives(f.hero) + auras_on(f) for e in a.es if e[7] == kind)
    dmg = max(0, int(dmg * (100 + pct) / 100))
    if not _reflecting and by is not None and dmg:
        back = sum(e[9] for _, e in effects_on(f, REFLECT[1] if magic else REFLECT[0]) if random.random() * 100 < (e[11] or 100))
        if back and alive(by):
            _reflecting = True
            try:
                f.hit(by, max(1, dmg * back // 100), magic=magic, dot=True)
            finally:
                _reflecting = False
    for a, e in effects_on(f, SHARE):
        other = a.by
        if other.s is not f.s and not other.dead and getattr(other.s, "hero", None) is not None:
            part = dmg * int(e[9]) // 100
            dmg -= part
            lose_life(other, int(part * e[10] / 100))
    for a in auras_on(f):
        if a.shield > 0 and dmg > 0:
            took = min(a.shield, dmg)
            a.shield -= took
            dmg -= took
            if a.shield <= 0:
                remove(f, a, over=True)
    if dmg:
        f.last_hurt = dmg / max(1, f.max_hp)
        drop(f, B_HURT | 0x40)
        if getattr(f, "sleeping", 0) and f.stunned:
            import auras
            f.stunned_until = 0.0
            auras.remove(f.s, f.hero_guid(), *getattr(f, "stun_icon", (0, 0)))
        f.sleeping = 0
    if dmg >= f.hp:
        dmg = dying(f, dmg)
    return dmg


def dying(f, dmg):
    """A blow that would kill."""
    if effects_on(f, DEATHLESS):
        return max(0, f.hp - 1)
    saved = False
    for a in passives(f.hero):
        for e in a.es:
            if e[7] == DYING and getattr(f, "proc_ready", {}).get(e[11], 0) <= time.monotonic():
                saved = True
                trigger(f, e[11], None, me=f)
    return 0 if saved else dmg


def resists(f, *kinds):
    """The chance of the talents and auras to resist a control effect (42), or the immunity to all (48)."""
    pct = 0
    for a in passives(f.hero) + auras_on(f):
        pct += max((e[9] for e in a.es if e[7] == RESIST and e[11] in kinds or e[7] == IMMUNE), default=0)
    if random.random() * 100 >= pct:
        return False
    log(f"GS {f.hero['name']} resists")
    return True


def control(f, spell, secs):
    """How long a control effect lasts on the hero after its skills (0: resisted)."""
    kinds = {e[7] for _, e in rows(spell)}
    if resists(f, *kinds):
        return 0
    return secs * max(0, 100 - max((e[9] for _, e in effects_on(f, SHORTER)), default=0)) / 100


# ---------------------------------------------------------------------- a monster under these effects
def weak(cr):
    """How much of its damage a monster still does (1.0 = all)."""
    pct = 0
    for a in auras_on(cr):
        pct += min((e[9] * a.n for e in a.es if e[7] == ATTR_PCT and e[11] in (29, 30, 38, 77, 78, 79)), default=0)
    return max(0.0, 1 + pct / 100)


def blind(cr):
    """% of its hits that miss for the debuffs."""
    return -sum(min((e[9] * a.n for e in a.es if e[7] == ATTR and e[11] in (19, 91)), default=0) for a in auras_on(cr))


def pace(cr):
    """How much slower it hits (1.0 = as always)."""
    pct = sum(min((e[9] * a.n for e in a.es if e[7] in HASTE or e[7] in (ATTR, ATTR_PCT) and e[11] in (92, 93, 94, 95)),
                  default=0) for a in auras_on(cr))
    return 100 / max(20, 100 + pct)


def charmed(cr):
    """Who has it under Influence."""
    return next((a.by for a, e in effects_on(cr, CHARM) if e[11] != 100 and not has_left(a.by)), None)


def turncoat(cr):
    """A monster under Influence hits another one."""
    f = charmed(cr)
    near = [o for o in f.foes() if o is not cr and hero_of(o) is None and math.dist(o.pos[::2], cr.pos[::2]) <= 10]
    if near:
        o = min(near, key=lambda o: math.dist(o.pos[::2], cr.pos[::2]))
        f.hit(o, random.randint(min(cr.dmg), max(cr.dmg)), dot=True)


def taunt(f, cr):
    """The monster leaves whoever it is hitting for this hero."""
    foe = getattr(cr, "foe", None)
    if foe is not None and foe is not f and cr.guid in foe.aggro:
        cr.hunters = {f}
        foe.aggro[cr.guid].cancel()
    else:
        f.provoke(cr)


# ---------------------------------------------------------------------- the hero's buttons
def archer(c):
    """A ranger with the bow: those of the other mastery (131, Shadow) fight with two blades."""
    return c.get("kind") == 3 and c.get("mastery") != 131


def haste(f, shot):
    """% of attack speed from the skills (26 melee, 27 ranged)."""
    kind = HASTE[1] if shot else HASTE[0]
    return sum(e[9] * a.n for a in passives(f.hero) + auras_on(f) for e in a.es if e[7] == kind)


def button(f, spell):
    """The skill the hero has now for a button: its current rank, or what a talent put in its place."""
    import skills
    spell = skills.current(skills.skill_level(f.hero), spell)
    return skills.replaced(f.hero).get(base_of(spell), spell)


def stand_in(f, spell):
    """What the skill becomes during Metamorphosis, at the same rank."""
    changes = [e for _, e in effects_on(f, SEANCE)]
    if stacks(f, CROWN[0]):
        changes.append([0] * 9 + [CROWN[1], 0, CROWN[2]])
    for e in changes:
        if same(spell, e[9]):
            return BY_RANK.get(base_of(e[11]), {}).get(SPELLS[spell][C_RANK], e[11])
    return spell


def cools(spell):
    """The skill whose cooldown is the one of this skill: Blood Rain with its talent has none and casts the plain one."""
    if SPELLS[spell][17]:
        return spell
    return next((e[11] for _, e in rows(spell) if e[6] != 1 and e[7] == 9 and e[9] >= 100 and not e[12]
                 and SPELLS.get(e[11], [0] * 18)[17] and SPELLS[e[11]][3] == SPELLS[spell][3]), spell)


def refused(f, spell, guid_, main):
    """Why the hero cannot cast this class skill now ("" if it can)."""
    import skills
    if spell not in skills.known(f.hero):
        return "not learned"
    if spell in PEACEFUL and (f.aggro or f.task is not None and not f.task.done()):
        return "not during a fight"
    if not condition(f, spell, main):
        return "the target's or the hero's life is not right for it"
    if any(e[11] == WEAKNESS for _, e in rows(spell)) and effects_on(friend(f, guid_, spell) or f, BARRED):
        return "shielded a moment ago"
    return ""


def launch(f, spell, guid_, main):
    """The hero casts a class skill: its effects and what answers to them. The cost is paid, the cooldown started."""
    import castfx
    import combat
    import spells
    row, real = SPELLS[spell], stand_in(f, spell)
    on = None
    if row[30] in (4, 5, 6) or main is None and row[30] not in (1, 8):
        on = friend(f, guid_, spell, dead=row[30] == 5)
    if base_of(spell) in KEYNOTE and stacks(f, spell):                  # used again: over
        castfx.go(f.s, f.hero_guid(), spell, combat.target_struct(f.hero_guid(), where(f)), [f.hero_guid()])
        for a in auras_on(f):
            if a == spell:
                remove(f, a)
        return
    enemy = main if row[30] not in (4, 5, 6) else None
    shown = enemy if row[30] in (1, 8) else on or f
    castfx.go(f.s, f.hero_guid(), real, combat.target_struct(guid(shown), where(shown)), [guid(shown)])
    f.was_hidden = hidden(f)
    if f.was_hidden and spell not in PEACEFUL:
        f.was_hidden = True
    act = Act(f, real, enemy, on, can_miss=True)
    for a in auras_on(f):                                      # "your next Divine Light"
        if a in NEXT and touches(a, spell):
            remove(f, a)
    if base_of(real) in CHANNELS and row[31]:
        f.channel_at = time.monotonic()
        f.channel = (None, real, where(f), time.monotonic() + act.length())
    wait = f.flight(real, enemy) if enemy is not None and row[30] in (1, 8) and base_of(real) not in CHANNELS else 0
    if wait and not any(e[7] == RUSHES for _, e in rows(real)):
        f.was_hidden, hid, aimed = False, f.was_hidden, f.target
        f.auras.spawn(arrive(f, wait, act, spell, enemy, hid, aimed))
    else:
        finish(f, act, spell, enemy)


async def arrive(f, wait, act, spell, enemy, hid, aimed):
    """The projectile of a skill reaches the enemy, or the place where it fell."""
    await asyncio.sleep(wait)
    f.was_hidden = hid
    finish(f, act, spell, enemy, f.target == aimed)


def finish(f, act, spell, enemy, attack=True):
    """A class skill takes effect; attack: the automatic attack starts after it."""
    import spells
    row = SPELLS[spell]
    hit = act.run()
    f.was_hidden = False
    when = CAST
    if hit or act.healed:
        when |= HIT_CRIT if act.crit else HIT
    elif enemy is not None and not act.missed.get(enemy) and row[30] in (1, 8):       # Morph, a pull...
        when |= HIT
    elif row[30] not in (1, 8):
        when |= HELP
    if len(hit) > MANY_HITS:
        when |= MANY
    fire(f, when, enemy if alive(enemy) else next((u for u in hit if alive(u)), None), spell, hit)
    old_procs(f, when, enemy, spell)
    target = enemy if alive(enemy) and (enemy in hit or row[30] == spells.TARGET_ENEMY) else next((u for u in hit if alive(u)), None)
    if attack and target is not None and spell not in MORPHS and not act.missed.get(target) and not asleep(target):
        f.start_auto(guid(target))


def old_procs(f, when, enemy, spell):
    import procs
    procs.fire(f, when, enemy, spell, mine=False)


def asleep(u):
    """Hitting it now would wake it up."""
    return any(getattr(a, "brk", 0) & 0x42 and any(e[7] in STUNS for e in a.es) for a in auras_on(u))


def friend(f, g, spell, dead=False):
    """The group member a helpful skill is cast on (its Combat), None for the hero itself. dead: a fallen one, the
    nearest if none is chosen."""
    import gs
    import pvp
    import spells
    if not dead:
        return f.ally(g or getattr(f.s, "target", 0), spell)
    fallen = [gs.fight(s) for s in pvp.allies(f.s) if s is not f.s and getattr(s, "visible", False)
              and s.hero.get("map", 1) == f.hero.get("map", 1) and gs.fight(s).dead]
    fallen = [o for o in fallen if math.dist(where(o)[::2], where(f)[::2]) <= spells.spell_range(spell) + 5]
    return next((o for o in fallen if o.hero_guid() == g), None) or \
        min(fallen, key=lambda o: math.dist(where(o)[::2], where(f)[::2]), default=None)
