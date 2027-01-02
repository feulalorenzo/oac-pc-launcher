"""Attributes tab of the Character window (client 4.2.5).

  C->S 0x98 u32 hero, u32       the client asks for the statistics (opening the tab)
  S->C 0x99 72 x u32            0x54e6f8 -> 0x2c8e5c: copied to hero +0x9e50 (+0x6c and +0x98, the
                                damage per second, are computed by the client: not in the packet)

Positions (seen in game with OAC_TEST_STATS=probe, value 100 + position; pages are swiped):
   0 mana restore     1 life restore every 8 s     2 strength  3 agility  4 stamina  5 wisdom  6 armor
   7 8 9  main hand: damage min, max, ms           13 14 15 off hand: min, max, ms
  19 attack power  21 hit  23 critical  25 haste (ratings; melee and ranged pages)
  27 28 29 ranged: min, max, ms                    35 ranged attack power
  37..42 spell power (fire, frost, nature, arcane?, holy, shadow)  43 healing power
  44 spell hit  45 spell critical  46 spell haste  51 dodge  52 parry  53 block  54 block value  70 resilience
Next to a level the page writes its chance, "Block chance: 24 (7.4%)": floats, 1.0 = 100% (read by 0x370654,
0x3733c0): 22 hit  24 critical  26 haste  33 ranged hit  47 spell hit  48 spell critical  49 spell haste  55 dodge  56 parry
57 block  71 resilience.
Base attributes and item bonuses as in the 1.3 server (items col 27 = pairs at col 28.., type 11..14).
"""
import os
import struct

import combat
import equipment
import gems
import spells

N = 72
PROBE = os.environ.get("OAC_TEST_STATS") == "probe"   # tests: value 100 + position, to map the UI
STR, AGI, STA, WIS = 11, 12, 13, 14


# Level-1 attributes of a Human (Order & Chaos wiki: Warrior/Ranger "Starting Base Stats", Human page
# for Monk/Mage) and what each level adds (our guess, the wiki has no table: about +2 a level for the
# main attributes, as the level-70 Mendel monk on the Attributes page). 5 = Flame Knight, as a warrior.
START = {1: (20, 15, 20, 9), 2: (10, 10, 15, 25), 3: (10, 25, 15, 10), 4: (14, 11, 20, 20), 5: (20, 15, 20, 9)}
GROWTH = {1: (2, 1, 2, .5), 2: (.5, .5, 1.5, 2), 3: (1, 2, 1.5, .5), 4: (1, 1, 1.5, 2), 5: (2, 1, 2, .5)}
# race (character_race: 0 Human, 1 Elf, 2 Orc, 3 Undead, 7 Mendel) -> str, agi, sta from the Warrior and
# Ranger tables of the wiki; the race masteries are in racial.py
RACE = {0: (0, 0, 0), 1: (-2, 3, -2), 2: (3, -3, 3), 3: (-1, -1, -1), 7: (-1, 0, 1)}
# life = base + 10 x stamina, mana = base + 15 x wisdom (wiki, Attributes); bases: level 1 from the
# wiki's starting life (warrior 311 with 20 stamina, ranger 236 with 15) to the level-70 monk (6236 life,
# 4242 mana before stamina and wisdom)
HP_START = {1: 111, 2: 86, 3: 86, 4: 100, 5: 111}
HP_PER_LEVEL, MP_START, MP_PER_LEVEL = 89, 100, 60
HP_PER_STA, MP_PER_WIS = 10, 15
CRIT_PER_AGI, DODGE_PER_AGI = 0.03, 0.04          # % per point of agility (wiki, Attributes)
BASE_CRIT = 5.0
BASE_SPELL_CRIT, SPELL_CRIT_PER_WIS = 1.0, 0.0162  # % (wiki, Attributes)
SPELL_CRIT_MULT = 1.5                              # "Spell Crit dmg is 150% of normal (noncrit) dmg"
HEAL_PER_WIS = 2
BASE_MISS = 5.0                                    # % "The chance to hit an enemy at the same lvl is 95%" (wiki)
LEVEL_PCT = 0.1                                    # % per "Level" of hit, critical, dodge, parry, block (wiki)
BASE_BLOCK = 5.0                                   # % with a shield: our guess, the same as the critical hits' base
BLOCK_PER_STR = 0.5                                # block value per point of strength (wiki, Warrior)
REGEN_PERIOD = 8                                   # s: "Increase mana regeneration per 8 sec by %d" (the client)
CRIT_MULT = 2.0                                    # "Critical damage does 200% normal damage"


def base(c):
    """The hero's own attributes, by class (1 warrior, 2 mage, 3 ranger, 4 monk, 5 flame knight),
    race and level."""
    g = c.get("level", 1) - 1
    kind = c.get("kind", 1)
    st, ag, sta, wis = START.get(kind, START[1])
    gs, ga, gt, gw = GROWTH.get(kind, GROWTH[1])
    rs, ra, rt = RACE.get(c.get("race", 0), (0, 0, 0))
    return {STR: st + rs + int(gs * g), AGI: ag + ra + int(ga * g), STA: sta + rt + int(gt * g),
            WIS: wis + int(gw * g)}


def buffed(c, m=None):
    """Attributes with equipment, talents and buffs (m: talents.mods, computed if None)."""
    import talents
    if m is None:
        m = talents.mods(c, combat_buffs(c))
    a = attributes(c)
    for k, stat in ((STR, "str"), (AGI, "agi"), (STA, "sta"), (WIS, "wis")):    # scrolls, blessings
        a[k] = talents.apply(a[k], m, stat)
    return a


def max_hp(c, m=None):
    import talents
    if m is None:
        m = talents.mods(c, combat_buffs(c))
    a = buffed(c, m)
    kind, g = c.get("kind", 1), c.get("level", 1) - 1
    return talents.apply(HP_START.get(kind, 100) + HP_PER_LEVEL * g + HP_PER_STA * a[STA]
                         + a.get(ITEM_HP, 0), m, "max_hp")


def max_mana(c, m=None):
    a = buffed(c, m)
    return MP_START + MP_PER_LEVEL * (c.get("level", 1) - 1) + MP_PER_WIS * a[WIS] + a.get(ITEM_MP, 0)


def base_mana(c):
    """Without gear and buffs ("restoring 25% of your base Mana")."""
    return MP_START + MP_PER_LEVEL * (c.get("level", 1) - 1) + MP_PER_WIS * base(c)[WIS]


def attack_power(c, m=None):
    """Melee attack power: 2 per strength (ranger: 1 per strength + 1 per agility); ranged: 1 per agility
    (ranger 2). Wiki, Attributes / Strength / Ranger."""
    import talents
    if m is None:
        m = talents.mods(c, combat_buffs(c))
    a = buffed(c, m)
    if c.get("kind", 1) == 3:
        melee, ranged = a[STR] + a[AGI], 2 * a[AGI]
    else:
        melee, ranged = 2 * a[STR], a[AGI]
    melee, ranged = melee + a.get(ITEM_AP, 0), ranged + a.get(ITEM_RAP, 0)     # "attack power +x" on gear
    return talents.apply(melee, m, "attack"), talents.apply(ranged, m, "attack")


def crit_pct(c, m=None):
    import talents
    if m is None:
        m = talents.mods(c, combat_buffs(c))
    a = buffed(c, m)
    return BASE_CRIT + CRIT_PER_AGI * a[AGI] + m.get("crit", (0, 0))[1] \
        + flat(m, "crit_melee") + levels(c, m, "crit_lv") * LEVEL_PCT


def dodge_pct(c, m=None):
    import talents
    if m is None:
        m = talents.mods(c, combat_buffs(c))
    a = buffed(c, m)
    return DODGE_PER_AGI * a[AGI] + levels(c, m, "dodge_lv") * LEVEL_PCT \
        + flat(m, "dodge_pct")


def parry_pct(c, m):
    return levels(c, m, "parry_lv") * LEVEL_PCT + flat(m, "parry_pct")


def block_pct(c, m):
    """Chance to block an attack: only with a shield."""
    if equipment.shield(c) is None:
        return 0.0
    return max(0.0, BASE_BLOCK + levels(c, m, "block_lv") * LEVEL_PCT + flat(m, "block_pct"))


def block_value(c, m):
    """Damage that a block stops: the shield's own, "Increase block value by" on the gear and the strength."""
    r = equipment.shield(c)
    if r is None:
        return 0
    a = buffed(c, m)
    return _apply(int(r[equipment.C_SHIELD_BLOCK]) + a.get(equipment.BLOCK_VALUE, 0) + int(BLOCK_PER_STR * a[STR]),
                  m, "block_value")


def _apply(value, m, stat):
    import talents
    return talents.apply(value, m, stat)


def haste_pct(c, m, magic=False):
    lv, pct = ("spell_haste_lv", "spell_haste_pct") if magic else ("haste_lv", "haste_pct")
    return levels(c, m, lv) * LEVEL_PCT + flat(m, pct)


def regen(c, m, stat, own):
    """Mana ("mana_regen") or life ("hp_regen") restored every REGEN_PERIOD: `own`, what the gear adds, the buffs."""
    return _apply(own + attributes(c).get({"mana_regen": ITEM_MANA_REGEN, "hp_regen": ITEM_HP_REGEN}[stat], 0),
                  m, stat)


def mana_regen(c, m):
    """Mana restored every 8 s, in a fight too: by wisdom and level, plus gear and buffs. Wiki, Attributes: 303 mana for
    the level-70 monk with 182 wisdom, 59 of them by the level (the other levels in proportion)."""
    wis = buffed(c, m)[WIS]
    return regen(c, m, "mana_regen", int(0.9404 * wis + 0.00221 * wis ** 2 + 59 * c.get("level", 1) / 70))


def resilience(c, m_buffs):
    """Resilience of the gear (its sets and "Gear Mastery" too) and of the blessings."""
    import itemfx
    import talents
    return itemfx.resilience(attributes(c).get(ITEM_RESILIENCE, 0), talents.gear(c) + list(m_buffs))


def levels(c, m, stat):
    """The "Levels" (hit, critical, dodge, parry, block, haste: 0.1% each) of the gear and of the buffs."""
    return attributes(c).get(ITEM_LEVELS[stat], 0) + flat(m, stat)


def hit_level(c, m, magic=False):
    """Hit level (melee and ranged, or spells) of gear and buffs; 1% of hit chance = 10 levels."""
    lv, pct = ("spell_hit_lv", "spell_hit_pct") if magic else ("hit_lv", "hit_pct")
    return levels(c, m, lv) + flat(m, pct) / LEVEL_PCT


def miss_pct(c, m, magic=False):
    return max(0.0, BASE_MISS - hit_level(c, m, magic) * LEVEL_PCT)


def flat(m, stat):
    return m.get(stat, (0, 0))[0]


def attributes(c):
    out = base(c)
    for r in [equipment.row(it) for it in equipment.equipped(c)] + gems.rows(c):
        if r is None or not isinstance(r[27], int):
            continue
        for i in range(min(r[27], 10)):
            t, v = r[28 + 2 * i], r[29 + 2 * i]
            if isinstance(t, int) and isinstance(v, (int, float)):
                out[t] = out.get(t, 0) + int(v)
    return out


# other item attributes (items col 28.. type = the spell attribute id of 'Modify Attribute' - 14, seen
# from the client's own spell texts: 25..28 str..wis = items 11..14, 29 attack power, 30 ranged attack
# power, 38 magic attack power = spell power, 41 healing power)
ITEM_HP, ITEM_MP = 1, 2
ITEM_AP, ITEM_RAP, ITEM_SPELL_POWER, ITEM_HEAL_POWER = 15, 16, 24, 27
ITEM_MANA_REGEN, ITEM_HP_REGEN = 28, 29            # per 8 s (Frog Summoner Staff: 3 mana, 4 health)
ITEM_SCHOOL_POWER = 45                             # + school: 46 fire, 47 frost, 48 poison, 49 energy, 50 holy, 51 shadow
ITEM_RESILIENCE = 59
# the "Levels" on gear, checked against the items' pages of the wiki (e.g. Guard Commander's Gloves: parry 12)
ITEM_LEVELS = {"hit_lv": 17, "crit_lv": 18, "block_lv": 20, "dodge_lv": 22, "parry_lv": 23, "spell_hit_lv": 25,
               "spell_crit_lv": 26, "haste_lv": 60, "spell_haste_lv": 61}


def spell_power(c, m=None, school=0):
    """Spell power (of one school: 1 fire .. 6 shadow, some items add to it): only from gear and buffs. Wiki, Attributes and Mage/Hybrid-Guide: wisdom gives mana,
    mana restore and spell critical, not spell damage."""
    import talents
    if m is None:
        m = talents.mods(c, combat_buffs(c))
    a = buffed(c, m)
    return talents.apply(a.get(ITEM_SPELL_POWER, 0) + (a.get(ITEM_SCHOOL_POWER + school, 0) if school else 0),
                         m, "spell_power")


def healing_power(c, m=None):
    """Healing power: the gear's, and for monks 2 per wisdom (wiki, Monk)."""
    import talents
    if m is None:
        m = talents.mods(c, combat_buffs(c))
    a = buffed(c, m)
    return talents.apply(a.get(ITEM_HEAL_POWER, 0) + (HEAL_PER_WIS * a[WIS] if c.get("kind") == 4 else 0),
                         m, "heal_power")


def spell_crit_pct(c, m=None):
    """Critical chance of spells: 1% + 0.0162% per wisdom (wiki, Attributes: 182 wisdom = 2.9%)."""
    import talents
    if m is None:
        m = talents.mods(c, combat_buffs(c))
    return BASE_SPELL_CRIT + SPELL_CRIT_PER_WIS * buffed(c, m)[WIS] + m.get("crit", (0, 0))[1] \
        + flat(m, "crit_spell") + levels(c, m, "spell_crit_lv") * LEVEL_PCT


def combat_buffs(c):
    """Buff spells on the hero right now (the session's auras), for the attribute numbers."""
    import chat
    s = chat.ONLINE.get(c.get("id"))
    fight = getattr(s, "combat", None) if s is not None else None
    return fight.auras.active_buffs() if fight is not None else []


def values(c):
    if PROBE:
        return [100 + i for i in range(N)]
    v = [0] * N
    lvl = c.get("level", 1)
    import defence
    import talents
    m = talents.mods(c, combat_buffs(c))
    a = buffed(c, m)
    # life restored every 8 s (wiki, Attributes: the level-70 monk has 47 + 1.205 per stamina)
    v[1] = regen(c, m, "hp_regen", int(1.205 * a[STA] + 47 * lvl / 70))
    import power
    if power.kind_of(c) == power.MANA:
        v[0] = mana_regen(c, m)
    v[2], v[3], v[4], v[5] = a[STR], a[AGI], a[STA], a[WIS]
    v[6] = talents.apply(equipment.armor(c), m, "armor")
    v[19], v[35] = attack_power(c, m)
    lo, hi = combat.damage_range(c, m, shot=False)
    v[7], v[8], v[9] = lo, hi, int(combat.SWING_S * 1000)
    bow = spells.weapon_at(c, 15)
    if bow is not None:
        v[27:30] = [*spells.combat_range(c, m, bow, True), int(combat.SWING_S * 1000)]
    v[21], v[23], v[25] = round(hit_level(c, m)), levels(c, m, "crit_lv"), levels(c, m, "haste_lv")
    v[22], v[24], v[26] = 1 - miss_pct(c, m) / 100, crit_pct(c, m) / 100, haste_pct(c, m) / 100
    v[33] = v[22]
    v[37:43] = [spell_power(c, m, school) for school in range(1, 7)]
    v[43] = healing_power(c, m)
    v[44], v[45], v[46] = round(hit_level(c, m, True)), levels(c, m, "spell_crit_lv"), levels(c, m, "spell_haste_lv")
    v[47], v[48], v[49] = 1 - miss_pct(c, m, True) / 100, spell_crit_pct(c, m) / 100, haste_pct(c, m, True) / 100
    v[51], v[52], v[53] = levels(c, m, "dodge_lv"), levels(c, m, "parry_lv"), levels(c, m, "block_lv")
    v[54] = block_value(c, m)
    v[55], v[56], v[57] = dodge_pct(c, m) / 100, parry_pct(c, m) / 100, block_pct(c, m) / 100
    v[58:64] = [defence.resistance(c, m, school) for school in range(1, 7)]
    v[70] = int(resilience(c, combat_buffs(c)))
    v[71] = v[70] * LEVEL_PCT / 100
    return v


FLOATS = {22, 24, 26, 33, 47, 48, 49, 55, 56, 57, 71}


def packet(c):
    return b"".join(struct.pack("<f", x) if i in FLOATS and not PROBE else struct.pack("<I", int(x) & 0xffffffff)
                    for i, x in enumerate(values(c)))
