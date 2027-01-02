"""Talents of the 4.2.5 client (Spells -> Talents; different from the 1.3 talent trees).

The class has two masteries (character_class col 3 and 4, e.g. warrior 126 Bloodseeker, 127 Guard).
Once one is learned, its row of spell_talent_upgrade opens: 7 tiers (col 1) at level 15, 25 ... 75
(col 4), 3 choices each (col 2); id, tier, column, mastery, level, icon, name, text (String_Talent).

Packets:
  talent block in 0x246 (0x59b188): 3 x (u32 tree, u32 points, u32 n + n u32); points != 0 marks
      the learned mastery (hero +0xa370 tree, +0xa374 its index); then u32 (stored / 10000 at
      +0xa378), u32 n + n u32 learned upgrades (set at +0xa328, 0x59dbec)
  C->S 0x29b u32 tree  "Learn" on the Mastery page  -> S->C 0x29c u32 tree (0x5585dc)
  C->S 0x293 u32 n + n u32 upgrades  "Learn" on the Talents page -> S->C 0x294 u32 n + n u32: added
      to the learned set (0x5584f8)
  C->S 0x29d (empty)  "Reset" -> S->C 0x29e the block without upgrades (the mastery stays)
  S->C 0x296 / 0x29a / 0x29e: the whole talent block again; 0x298: u64 + the block

Effects: every upgrade gives spells (spell_talent_skills: id, upgrade, spell_new id, 1). Active ones
(spell_new col 43 without the 4 bit) join the known spells (spellbook, bar, cast like the others);
passive ones (col 43 = 1028) are permanent auras whose effects (spell_effect, col 4 target 1 = self)
change the hero's numbers:
  'Modifier Attribute' (col 7 = 4, flat) / 'Modifier Attribute by PCT' (col 7 = 14), col 11 =
  attribute: 0 armor, 1 max life, 27 stamina, 29/30/18 attack power, 32/40/90 critical,
  77/78 damage dealt, 82 experience from monsters, 83 damage taken, 84 healing received; 25..28 strength, agility, stamina,
  wisdom; col 9 = value.
Spell modifiers ('Modifier Spell Flat' col 7 = 8, '... by PCT' col 7 = 9, both 'Aura'): they change
the spells whose family mask (spell_new col 44..60) shares a bit with the talent spell's mask
(e.g. Dominate col 55 = 32 and the 4.2.5 Charge col 55 = 0x8e0). col 11 = what: 1 duration (ms),
4 critical chance, 6 cooldown (ms), 5 casting time, 7 cost, 11 damage, 33 absorbed damage.
The server uses duration, cost, damage, absorption and cooldown (spells.Cooldowns refuses a cast
that comes too early); casting times are the client's.
Timed buffs from active talent spells (e.g. Battle Cry, +5% attack power for 5 minutes) count while
their aura is on the hero. What the talents do besides these numbers is in classfx.py.
"""
import struct

import characters
import skilltext
import tables
from common import log

CLASSES = {r[0]: r for r in tables.load("character_class")[1]}
UPGRADES = {r[0]: r for r in tables.load("spell_talent_upgrade")[1]}
SPELLS = {r[0]: r for r in tables.load("spell_new")[1]}
TEXTS = {r[0]: r[1].rstrip("\0") for r in tables.load("String_Talent_en")[1]}
EFFECTS = {r[0]: r for r in tables.load("spell_effect")[1]}
skilltext.correct(SPELLS, EFFECTS)
SKILLS = {}
for _r in tables.load("spell_talent_skills")[1]:
    if _r[3] == 1 and _r[2] in SPELLS:
        SKILLS.setdefault(_r[1], []).append(_r[2])

FLAT, PCT = 4, 14                       # spell_effect col 7: Modifier Attribute / ... by PCT (or Percent)
ATTR = {35: "block_value", 42: "mana_regen", 43: "hp_regen", 0: "armor", 1: "max_hp", 25: "str", 26: "agi", 27: "sta", 28: "wis", 83: "taken", 29: "attack", 30: "attack",
        32: "crit", 40: "crit", 90: "crit", 77: "damage", 78: "off_damage", 84: "healing", 82: "kill_xp",
        38: "spell_power", 41: "heal_power", 79: "ranged_damage", 11: "skill_damage", 85: "vigor_regen"}
# flat points: 18 / 90 % of critical chance (melee, spells), 19 / 91 % of hit chance, 20 / 21 / 22 % of block, dodge and parry,
# 93 / 95 % of haste (attacks, spells); the "Levels", 0.1% each (wiki, Attributes)
ATTR_FLAT = {20: "block_pct", 21: "dodge_pct", 22: "parry_pct", 34: "block_lv", 93: "haste_pct", 95: "spell_haste_pct",
             18: "crit_melee", 90: "crit_spell", 19: "hit_pct", 91: "spell_hit_pct", 31: "hit_lv", 32: "crit_lv", 36: "dodge_lv", 37: "parry_lv",
             39: "spell_hit_lv", 40: "spell_crit_lv", 92: "haste_lv", 94: "spell_haste_lv",
             2: "max_power", 75: "rage_start", 97: "flame_max", 98: "flame_start",
             3: "resist1", 4: "resist2", 5: "resist3", 6: "resist4", 7: "resist5", 8: "resist6", 9: "resist_all"}   # defence.py
HASTE_PCT = {92: "haste_pct", 93: "haste_pct", 94: "spell_haste_pct", 95: "spell_haste_pct"}      # a % of these: points of haste
CARDS = 13202                           # Card Boxman (pets.py): "your skill damage by 2%"; its mask is of older skills
EXTRA_DAMAGE = 63                       # "Extra Damage": base = % of the damage taken


def trees(c):
    cl = CLASSES.get(c.get("kind", 1))
    return list(cl[3:6]) if cl else [0, 0, 0]


def masteries(c):
    return trees(c)[:2]


def learned(c):
    return [u for u in c.get("talents", []) if isinstance(u, int) and u in UPGRADES]


def spells(c):
    """What the talents of the hero give, each at the rank of its level."""
    import skills
    return [skills.current(skills.skill_level(c), sp) for u in learned(c) for sp in SKILLS.get(u, [])]


def passive(spell):
    r = SPELLS.get(spell)
    return bool(r) and isinstance(r[43], int) and r[43] & 4 != 0


def passives(c):
    """The passive spells that count now: of the talents (some need a kind of item worn, e.g. a shield) and of
    the gear."""
    import classfx
    import racial
    return classfx.passives(c) + gear(c) + racial.passives(c)


def gear(c):
    """The passive spells of the worn items and sets ("Gear Mastery: ...")."""
    import equipment
    return [sp for sp in equipment.spells_worn(c) if passive(sp)]


def active_spells(c):
    return [sp for sp in spells(c) if not passive(sp)]


def stat_effects(spell):
    """(stat, kind, value) of a spell's attribute modifiers on the caster; of a classfx.Aura what is on the hero."""
    es = getattr(spell, "es", None)
    if es is None:
        r = SPELLS.get(spell)
        es = [EFFECTS[e] for e in (r[33:38] if r else []) if e in EFFECTS and EFFECTS[e][4] in (1, 6, 10, 11, 19)]
    out = []
    for e in es:
        if not isinstance(e[9], (int, float)) or not e[9]:
            continue
        if e[7] == EXTRA_DAMAGE:
            out.append(("taken", PCT, e[9]))
        elif e[7] == PCT and e[11] in HASTE_PCT:
            out.append((HASTE_PCT[e[11]], FLAT, e[9]))
        elif e[7] == FLAT and e[11] in ATTR_FLAT:
            out.append((ATTR_FLAT[e[11]], FLAT, e[9]))
        elif e[7] in (FLAT, PCT) and e[11] in ATTR:
            out.append((ATTR[e[11]], e[7], e[9]))
    return out


def mods(c, buffs=()):
    """{stat: [flat, pct]} from the passive talents and the active buffs (spell ids)."""
    import classfx
    out, all_ = {}, passives(c) + list(buffs)
    for sp in all_:
        one = {}                         # melee + ranged attack power of one spell count once
        for stat, kind, v in stat_effects(sp):
            k = (stat, 0 if kind == FLAT else 1)
            one[k] = max(one.get(k, 0), v, key=abs)
        for (stat, i), v in one.items():
            out.setdefault(stat, [0, 0])[i] += v
    turned = classfx.converted(c, [e for sp in all_ for e in getattr(sp, "es", ())], out)      # "2% of your Armor Value"
    for e in turned:
        for stat, _, v in stat_effects(classfx.plain([e])):
            out.setdefault(stat, [0, 0])[0] += v
    import gearfx
    gearfx.numbers(c, out)
    return out


def apply(value, m, stat):
    flat, pct = m.get(stat, (0, 0))
    return int((value + flat) * (100 + pct) / 100)


def refresh(s):
    """After a change of the talents: known spells, life and attributes again."""
    import mounts
    import skills
    c = s.hero
    s.send(0x246, skills.spell_init(c))
    fight = getattr(s, "combat", None)
    if fight is not None:
        fight.on_stats_changed()
        mounts.of(s).send_speed()
    log(f"GS talents: spells {spells(c)}, modifiers {mods(c)}")


MASK = slice(44, 61)
SPELL_FLAT, SPELL_PCT = 8, 9
DURATION, CRIT, COOLDOWN, CAST_TIME, COST, CRIT_DAMAGE, DAMAGE, ABSORB = 1, 4, 6, 5, 7, 8, 11, 33


# Bonuses of sets whose text names a skill, but whose family mask is still the one of the skill's older version, which no
# hero learns any more: they work on the skill with that name (our choice). First ranks.
NAMED = {
    2701: {17156, 17183, 18796},        # Fireball, Frost Bolt: damage
    2703: {17146},                      # Tiger Claw Strike: damage (its mask has only the extra hits of Swift Tiger)
    2704: {17743},                      # Rapid Shot: damage
    2706: {16774},                      # Decapitator: 40 morale back
    2708: {17156, 17183, 18796},        # Fireball, Frost Bolt: Flame and Frost
    2710: {16292},                      # Bruised: 7 s longer
    6821: {16943},                      # Vortex Blade: damage
    6825: {16785},                      # Blood Rain: the enemy takes more damage from the warriors' skills
    6836: {17084},                      # Split Shot: damage
    11509: {16756, 16943, 16806},       # Deicide, Vortex Blade, Sonic Slash: critical chance
    12285: {16943, 16806},              # Vortex Blade, Sonic Slash: critical damage
    19771: {17632, 17857, 17856},       # Phoenix Storm, Fire of Faith: 1 s longer
    19772: {16178, 16306, 16307},       # Iron Smite, Mega Crush, Starcrusher: cooldown
    19774: {17098, 17100, 17103},       # Fancy Footwork, Festering Wound, Sonic Boom: cooldown
    # talents whose mask misses some ranks of the skill they name
    17255: {17156},                     # Flame Master: Fireball
    17326: {17257},                     # Nebula Blessing: Celestial Light
    17713: {17648},                     # Flame Shock: Flame Vortex
}

ANY_SKILL = {6838}                      # "Increases any Ranger Skill Damage by 137 points"


def aims(sp, spell):
    """Does the passive spell or buff sp change this spell? They share a bit of the family mask, or its text says so."""
    a, b = SPELLS.get(sp), SPELLS.get(spell)
    if a is None or b is None:
        return False
    if sp in ANY_SKILL:
        import skills
        return skills.of_class(spell)
    return any(x & y for x, y in zip(a[MASK], b[MASK])) or sp in NAMED and (b[29] or b[0]) in NAMED[sp]


def spell_mods(spell):
    """[(kind, flat or PCT, value)] of a talent spell's spell modifiers."""
    r = SPELLS.get(spell)
    es = getattr(spell, "es", None)
    out = []
    for e in es if es is not None else [EFFECTS.get(x) for x in (r[33:38] if r else [])]:
        if e is not None and e[6] == 1 and e[7] in (SPELL_FLAT, SPELL_PCT) and isinstance(e[9], int):
            out.append((e[11], e[7], e[9]))
    return out


def modify(c, spell, what, value, buffs=None):
    """value of spell's property `what` (DURATION, COST, ...) after the hero's talents and
    buffs (by default the ones on the hero now, e.g. Blood Rain)."""
    target = SPELLS.get(spell)
    if target is None:
        return value
    if buffs is None:
        import stats
        buffs = stats.combat_buffs(c)
    flat = pct = 0
    if what == DAMAGE and CARDS in buffs:
        pct += spell_mods(CARDS)[0][2]
        buffs = [x for x in buffs if x != CARDS]
    for sp in passives(c) + list(buffs):
        for kind, how, v in spell_mods(sp):
            if kind == what and aims(sp, spell):
                if how == SPELL_FLAT:        # damage: -45 is 45 points more ("T1 FB Dam"), as 73 is ("T2 Mil AOE")
                    flat += abs(v) if what == DAMAGE else v
                else:
                    pct += v
    if not flat and not pct:
        return value
    return max(0, int((value + flat) * (100 + pct) / 100))


def points(c, spell, what, buffs):
    """Sum of the modifiers of a property that starts from nothing: % of critical chance or critical damage."""
    return sum(v for sp in passives(c) + list(buffs) for kind, _, v in spell_mods(sp) if kind == what and aims(sp, spell))


HEAL_MAX = 200          # Seal of Flame has 1500 for "15%": it is not for heals


def healing(c, spell, value, buffs):
    """Life given back by a spell after the talents and the gear ("spell effectiveness": 101 or -10%, always more)."""
    flat = pct = 0
    for sp in passives(c) + list(buffs):
        for kind, how, v in spell_mods(sp):
            if kind == DAMAGE and sp != CARDS and abs(v) <= HEAL_MAX and aims(sp, spell):
                flat, pct = (flat + abs(v), pct) if how == SPELL_FLAT else (flat, pct + abs(v))
    return int((value + flat) * (100 + pct) / 100)


def block(c):
    """Talent part of 0x246 and of the refresh packets."""
    m = c.get("mastery", 0)
    d = b"".join(struct.pack("<III", t, 1 if t and t == m else 0, 0) for t in trees(c))
    ups = learned(c)
    d += struct.pack("<I", 0)
    d += struct.pack("<I", len(ups)) + b"".join(struct.pack("<I", u) for u in ups)
    return d


def on_learn_mastery(s, tree):
    c = s.hero
    if tree not in masteries(c):
        log(f"GS talents: mastery {tree} is not of this class ({masteries(c)})")
        return
    if c.get("mastery") != tree:
        c["mastery"] = tree
        c["talents"] = [u for u in learned(c) if UPGRADES[u][3] == tree]
        characters.update(c["id"], mastery=tree, talents=c["talents"])
    log(f"GS talents: mastery {tree}")
    s.send(0x29c, struct.pack("<I", tree))
    refresh(s)


def can_learn(c, up):
    r = UPGRADES.get(up)
    if r is None or r[3] != c.get("mastery") or c.get("level", 1) < r[4]:
        return False
    return all(UPGRADES[u][1] != r[1] for u in learned(c))   # one choice per tier


def on_learn(s, up):
    c = s.hero
    if not can_learn(c, up):
        log(f"GS talents: {up} cannot be learned")
        return
    c["talents"] = learned(c) + [up]
    characters.update(c["id"], talents=c["talents"])
    log(f"GS talents: learned {up} (tier {UPGRADES[up][1]})")
    s.send(0x294, struct.pack("<II", 1, up))
    refresh(s)


def on_reset(s):
    c = s.hero
    c["talents"] = []
    characters.update(c["id"], talents=[])
    log("GS talents: reset")
    s.send(0x29e, block(c))
    refresh(s)
