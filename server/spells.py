"""What the hero's spells do right away, from the client's own tables (spell_new, spell_effect), as the
1.3 server's spells.py but with the 4.2.5 effect types.

spell_new: 16 casting time (ms), 17 cooldown (ms), 21 range (m), 28 global cooldown (ms), 29 base spell of
the chain, 30 target (1 enemy, 4 ally), 31 duration (ms), 33..37 effects, 40 resource, 41 cost.
spell_effect: 4 target kind, 5 radius (cm, 0 = one target), 6 1 = aura (auras.py), 7 type, 8 school,
9 base, 10 random range, 11 misc, 21 when, 22 description.

The numbers were checked against the spells' own texts (String_Spell, the tooltip the client shows):
  1  Damage                  random(base, base + range)         Charge: "Deals 50 damage" (base 50)
  23 DamageByWeapon          main-hand roll x misc% + base      Swift strike I: "weapon damage plus 5"
  27 DamageByOffhandWeapon   off-hand roll x misc%              Vortex blade II: "115% ... both weapons"
  28 DamageByRangedWeapon    ranged roll x misc% + base         Rapid shot I: "+15 physical damage"
  21 DamageByPower           all the rage x base / 100          Decapitate II: "each point ... 5 damage"
  56 WeaponDamageByPower     main-hand roll x rage x misc / 100000  Decapitate: "1.5% of your Morale x weapon"
  66 DamageBySpellPower      spell power x random(base, base + range)% + misc
                             Focused Frost8 (44, 4, 241): "46% of your Spell Power and an additional 241"
  68 BaseDamage              base + random(0, range)            Lightning Revenge1 (340, 20): "350"
  31 DamageByShield          base + armor x misc% / 10 (our guess: "depends on the Block Value and Armor")
  3  Health                  random(base, base + range)         Minor Healing Potion: "140 to 180"
  67 HealByHealPower         healing power x random(base, base + range)% + misc
                             Celestial Light1 (89, 10, 40): "94% of your Healing Power, plus 40"
  26 / 58 Health by PCT      max life x base / 10000
  6  Power Recover           base points of resource misc (1 mana, 2 rage, 3 energy)
  32 Power Recover by PCT    max resource x base%
  9 / 30 Trigger Spell / EtherealAOE  base% chance (EtherealAOE: always) of the spell misc on the same target
An effect with a radius hits every monster within it (around the target, or around the hero for
spells without an enemy target). Physical damage can be a critical hit (stats.crit_pct, 200%); spells
of a magic school have their own chance (stats.spell_crit_pct, 150%). Talents change damage through talents.modify (talents.DAMAGE). The server also keeps
the cooldown (col 17, talents.COOLDOWN) and refuses a cast that comes too early.
"""
import random
import time

import castfx
import defence
import equipment
import skills
import stats
import talents
from common import log

SPELLS = talents.SPELLS
EFFECTS = talents.EFFECTS

TARGET_ENEMY, TARGET_ALLY = 1, 4
SELF_CENTRED = (1, 4, 6, 11)       # spell_effect col 4: effects centred on the caster
MELEE_RANGE = 5.0
LATENCY_S = 0.5                    # a cast may come this much before the cooldown ends
MAGIC = range(1, 7)                # schools: 1 fire, 2 frost, 3 poison, 4 lightning, 5 holy, 6 shadow; 0 / 7 physical

DMG_PLAIN, DMG_WEAPON, DMG_POWER, DMG_ARMOR, DMG_OFFHAND, DMG_RANGED, DMG_SHIELD = 1, 23, 21, 22, 27, 28, 31
DMG_WEAPON_POWER, DMG_SPELL, DMG_BASE = 56, 66, 68
HEAL, HEAL_PCT, HEAL_PCT2, HEAL_POWER = 3, 26, 58, 67
BLOCK_VALUE = 35                   # spell attribute (col 11)
POWER, POWER_PCT, TRIGGER, AOE_TRIGGER = 6, 32, 9, 30


def effects(spell, aura=False):
    r = SPELLS.get(spell)
    return [EFFECTS[e] for e in (r[33:38] if r else []) if e in EFFECTS and bool(EFFECTS[e][6]) == aura]


def roll(e):
    base, rng = int(e[9]), int(e[10] or 0)
    return random.randint(min(base, base + rng), max(base, base + rng))


def weapon_at(c, slot):
    """(min, max) of the weapon in equipment position slot (13 main hand, 14 off hand, 15 ranged)."""
    for it in equipment.equipped(c):
        r = equipment.row(it)
        if it.get("slot") == slot and r is not None and r[1] == 2 and r[48]:
            return int(r[48]), int(r[49])
    return None


def friends_hit(f, e, ally=None):
    """The fights (combat.Combat) a helpful effect reaches: the ally it was cast on, or the hero; with
    a radius also the group members around (spell_effect col 4: 11 around the caster, 9 and 10 around
    the ally)."""
    import gs
    import pvp
    radius = (e[5] or 0) / 100
    if e[4] not in (9, 10, 11) or radius <= 0:
        return [ally or f]
    mid = f if e[4] == 11 or ally is None else ally
    x, _, z = mid.hero.get("pos", (0, 0, 0))
    out = [mid]
    for s in pvp.allies(f.s):
        o = gs.fight(s)
        p = s.hero.get("pos", (0, 0, 0))
        if o is not mid and not o.dead and getattr(s, "visible", False) \
                and s.hero.get("map", 1) == mid.hero.get("map", 1) \
                and (p[0] - x) ** 2 + (p[2] - z) ** 2 <= radius * radius:
            out.append(o)
    return out


class Cast:
    """One cast of a spell by the hero (fight = combat.Combat)."""

    def __init__(self, fight, spell, ally=None, can_miss=False, worn=False):
        self.f, self.spell, self.ally = fight, spell, ally       # ally: the group member it is cast on
        self.c = fight.hero
        self.m = fight.mods()
        self.row = SPELLS[spell]
        self.worn = worn                 # an effect of the gear (procs.cast)
        self.can_miss = can_miss         # the skills the hero casts; not what they trigger, nor the items
        self.crit = False                # was one of the hits critical
        self.missed = {}                 # guid -> did it miss (one roll for all the effects)

    def misses(self, victim, magic):
        if self.can_miss and victim.guid not in self.missed:
            self.missed[victim.guid] = self.f.misses(victim, magic)
        return self.missed.get(victim.guid, False)

    # ---- numbers --------------------------------------------------------------------------------
    def weapon_roll(self, slot=13):
        if slot == 13:
            return self.f.damage()
        w = weapon_at(self.c, slot)
        if w is None:
            return 0
        lo, hi = combat_range(self.c, self.m, w)
        return random.randint(lo, hi)

    def amount(self, e):
        """Damage (> 0) or healing (< 0) of one immediate effect, None if it is neither."""
        t, base, misc = e[7], int(e[9] or 0), int(e[11] or 0)
        if t == DMG_PLAIN:
            return max(0, roll(e))
        if t == DMG_WEAPON:
            return self.weapon_roll() * (misc or 100) // 100 + base
        if t == DMG_OFFHAND:
            return self.weapon_roll(14) * (misc or 100) // 100
        if t == DMG_RANGED:
            r = self.weapon_roll(15) or self.weapon_roll()
            return r * (misc or 100) // 100 + base
        if t == DMG_POWER:
            pw = self.f.power.cur
            self.f.power.set(0)                  # "uses all your morale"
            return pw * base // 100
        if t == DMG_WEAPON_POWER:
            pw = self.f.power.cur
            self.f.power.set(0)
            return self.weapon_roll() * pw * misc // 100000
        if t == DMG_SPELL:
            return stats.spell_power(self.c, self.m, e[8] if e[8] in MAGIC else 0) * roll(e) // 100 + misc
        if t == DMG_BASE:
            return base + random.randint(0, int(e[10] or 0))
        if t == DMG_SHIELD:
            return base + equipment.armor(self.c) * (misc or 100) // 1000
        if t == DMG_ARMOR and "Attribute" in str(e[22]):
            if misc == BLOCK_VALUE:              # Shield Slap: 155% of the block value
                return stats.block_value(self.c, self.m) * base // 100
            ap = stats.attack_power(self.c, self.m)[0] if misc in (29, 30) else 0
            return ap * base // 100
        if t == HEAL:
            return -max(0, roll(e))
        if t == HEAL_POWER:
            return -(stats.healing_power(self.c, self.m) * roll(e) // 100 + misc)
        if t in (HEAL_PCT, HEAL_PCT2):
            return -(self.f.max_hp * base // 10000)
        return None

    def targets(self, e, main):
        """Monsters an effect hits: main, or all of them within its radius."""
        radius = (e[5] or 0) / 100
        if radius <= 0:
            return [main] if main is not None else []
        if main is not None and e[4] not in SELF_CENTRED:
            cx, _, cz = main.pos
        else:
            cx, _, cz = self.c.get("pos", (0, 0, 0))
        out = []
        for cr in self.f.foes():
            if (cr.pos[0] - cx) ** 2 + (cr.pos[2] - cz) ** 2 <= radius * radius:
                out.append(cr)
        return out

    # ---- doing it -------------------------------------------------------------------------------
    def run(self, cr, depth=0):
        """Immediate effects on cr (the target monster, None for spells on the hero). Returns the
        monsters that were hit."""
        hit = []
        for e in effects(self.spell):
            t = e[7]
            if t == POWER:
                self.recover(int(e[9] or 0), e[11])
                continue
            if t == POWER_PCT:
                self.recover(self.f.power.max * int(e[9] or 0) // 100, self.f.power.kind)
                continue
            if t in (TRIGGER, AOE_TRIGGER):
                trig = e[11]
                if depth < 3 and trig in SPELLS and trig != self.spell and \
                        (t == AOE_TRIGGER or random.random() * 100 < (e[9] or 100)):
                    import procs           # its conditions (life thresholds, internal cooldown)
                    procs.cast(self.f, trig, cr, depth + 1, self.worn)
                continue
            n = self.amount(e)
            if n is None or n == 0:
                continue
            if n < 0:
                n = -talents.healing(self.c, self.spell, -n, self.f.auras.active_buffs())
                for f in friends_hit(self.f, e, self.ally):       # "healing effects on you": Combat.heal
                    self.f.count_healing(f.heal(-n), f)
                    log(f"GS   {self.row[3]}: heals {f.hero['name']} {-n}")
                continue
            for victim in self.targets(e, cr):
                if victim.dead or victim.hp <= 0:
                    continue
                magic = e[8] if e[8] in MAGIC and e[7] not in (DMG_WEAPON, DMG_OFFHAND, DMG_RANGED) else 0
                if self.misses(victim, magic):
                    continue
                more = defence.against(self.c, victim, defence.SP_AGAINST) * int(e[9] or 0) // 100 if e[7] == DMG_SPELL else 0
                dmg = talents.modify(self.c, self.spell, talents.DAMAGE, n + more)
                buffs = self.f.auras.active_buffs()
                chance = stats.spell_crit_pct(self.c, self.m) / 100 if magic else self.f.crit_chance()
                chance += talents.points(self.c, self.spell, talents.CRIT, buffs) / 100
                crit = random.random() < chance
                self.crit = self.crit or crit
                dmg = talents.apply(dmg, self.m, "skill_damage")
                if crit:
                    more = 1 + talents.points(self.c, self.spell, talents.CRIT_DAMAGE, buffs) / 100
                    dmg = int(dmg * (stats.SPELL_CRIT_MULT if magic else stats.CRIT_MULT) * more)
                self.f.hit(victim, max(1, dmg), crit, magic)
                hit.append(victim)
        return hit

    def recover(self, amount, kind):
        if amount and kind == self.f.power.kind:
            self.f.power.set(self.f.power.cur + amount)


def combat_range(c, m, w, shot=None):
    """Damage range of a weapon in the hero's hands (as combat.damage_range for the main hand)."""
    import combat
    lo, hi = combat.damage_range(c, m, shot=shot)
    main = equipment.weapon(c) or (0, 0)       # swap the main-hand weapon's numbers for w's
    lo, hi = lo - main[0] + w[0], hi - main[1] + w[1]
    return max(1, lo), max(1, hi)


def cast_ms(c, m, spell):
    """Casting time (ms) after the talents and the haste: of spells for the magic schools, else the ranged one."""
    ms = talents.modify(c, spell, talents.CAST_TIME, int(SPELLS[spell][16] or 0))
    es = effects(spell) + effects(spell, aura=True)
    return int(ms * 100 / (100 + stats.haste_pct(c, m, any(e[8] in MAGIC for e in es))))


def immediate_damage(spell):
    return any(e[7] in (DMG_PLAIN, DMG_WEAPON, DMG_POWER, DMG_OFFHAND, DMG_RANGED, DMG_SHIELD,
                        DMG_WEAPON_POWER, DMG_SPELL, DMG_BASE)
               or (e[7] == DMG_ARMOR and "Attribute" in str(e[22])) for e in effects(spell))


def spell_range(spell):
    r = SPELLS.get(spell)
    return (r[21] or MELEE_RANGE) if r else MELEE_RANGE


class Cooldowns:
    """The server refuses the casts that come too early and tells the client what to show on the buttons."""

    def __init__(self, s=None):
        self.s = s
        self.until = {}          # spell, or -group (the ranks of a spell) -> end
        self.gcd = 0.0           # end of the global cooldown

    def key(self, spell):
        r = SPELLS.get(spell)
        return (-r[29] or spell) if r else spell

    def sharing(self, key):
        """The spells of the hero that this cooldown stops."""
        return [key] if key > 0 else [x for x in skills.known(self.s.hero) if self.key(x) == key]

    def left(self, spell):
        """Seconds before the spell can be cast again."""
        r = SPELLS.get(spell)
        now = time.monotonic()
        return max(0.0, self.until.get(self.key(spell), 0) - now, self.gcd - now if r and r[28] else 0)

    def ready(self, c, spell):
        left = self.left(spell)
        return left <= LATENCY_S, left

    @staticmethod
    def begin(end):
        """When the next cooldown starts to count: a cast let in early (LATENCY_S) must not shorten it every time."""
        now = time.monotonic()
        return min(max(now, end), now + LATENCY_S)

    def start_global(self, spell):
        r = SPELLS.get(spell)
        if r is not None and r[28]:
            self.gcd = self.begin(self.gcd) + r[28] / 1000
            castfx.global_cooldown(self.s, r[28])

    def start(self, c, spell, button=None):
        """button: the skill the client asked for, if `spell` took its place (Metamorphosis)."""
        r = SPELLS.get(spell)
        button = button or spell
        if r is None:
            return
        cd = talents.modify(c, spell, talents.COOLDOWN, int(r[17] or 0))
        if cd > 0:
            key = self.key(button)
            self.until[key] = self.begin(self.until.get(key, 0)) + cd / 1000
            for x in {button, *self.sharing(self.key(button))}:
                castfx.cooldown(self.s, x, cd)

    def show(self):
        """The cooldowns still running, for a client that has just loaded a map."""
        now = time.monotonic()
        for k, end in list(self.until.items()):
            if end <= now:
                del self.until[k]
                continue
            for x in self.sharing(k):
                castfx.cooldown(self.s, x, int((end - now) * 1000))

    def clear(self):
        """All of them end now (arena, battlefield)."""
        for k in self.until:
            for x in self.sharing(k):
                castfx.ready(self.s, x)
        self.until.clear()
        self.gcd = 0.0
