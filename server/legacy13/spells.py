"""Abilities read from the client's tables (spell_new, spell_effect), to use them in combat without
writing them one by one.

spell_new (columns used): 0 id, 1 set of abilities (skillset), 3 name, 6 rank, 16 cast time
(ms), 17 cooldown (ms), 21 range (m, 0 = melee), 28 global cooldown (ms), 29 base ability of the chain of ranks,
30 target (0 oneself/area around, 1 enemy, 4 ally), 31 duration (ms), 33..37 effects,
40 resource used (0 = passive, see power.py), 41 cost.
spell_effect: 0 id, 5 radius (cm, 0 = a single target), 6 1 = aura (effect over time),
9 base value, 11 secondary value (for weapon hits: percentage of the weapon's damage),
21 when, 22 description (e.g. "DamageByMainhandWeapon", "Damage", "Periodic Health").
"""
import tables

_SPELLS = {r[0]: r for r in tables.load("spell_new")[1]}
_EFFECTS = {r[0]: r for r in tables.load("spell_effect")[1]}

MELEE_RANGE = 5.0
TARGET_SELF, TARGET_ENEMY, TARGET_ALLY = 0, 1, 4


def exists(spell):
    return spell in _SPELLS


def name(spell):
    r = _SPELLS.get(spell)
    return r[3] if r else f"ability {spell}"


def passive(spell):
    r = _SPELLS.get(spell)
    return r is None or r[40] == 0


class Info:
    """Summary of what the ability does: damage (weapon and/or magic hit), healing, area."""

    def __init__(self, spell):
        r = _SPELLS[spell]
        self.spell, self.name = spell, r[3]
        self.target = r[30]
        self.range = r[21] or MELEE_RANGE
        self.cooldown = r[17] / 1000
        self.cast_ms = r[16]      # cast time (0 = instant)
        self.gcd = r[28] / 1000   # global cooldown
        self.power = r[40]        # resource used (power.py: 1 mana, 2 rage, 3 energy)
        self.cost = r[41]
        self.weapon_pct = 0       # percentage of the weapon's damage
        self.weapon_base = 0
        self.magic = 0            # base magic damage
        self.dot = 0              # damage over time (aura): in ticks, see auras.py
        self.heal = 0
        self.radius = 0.0         # metres
        for e in r[33:38]:
            ef = _EFFECTS.get(e)
            if not ef:
                continue
            desc, aura, base, misc = ef[22], ef[6], ef[9], ef[11]
            if ef[5] > 0:
                self.radius = max(self.radius, ef[5] / 100)
            if desc.startswith("DamageByOffhand"):
                continue                      # second weapon: only one weapon for now
            if desc.startswith("DamageBy"):
                self.weapon_pct += misc or 100
                self.weapon_base += max(base, 0)
            elif desc.startswith("Periodic Damage"):
                self.dot += max(base, 0)
            elif desc.startswith("Damage") and not aura:
                self.magic += max(base, 0)
            elif not aura and ("Health" in desc or "Heal" in desc):   # healing over time: auras.py
                self.heal += max(base, 0)

    @property
    def direct(self):
        """Immediate damage (abilities with only damage over time do not hit at once)."""
        return bool(self.weapon_pct or self.magic)

    @property
    def damaging(self):
        return bool(self.weapon_pct or self.magic or self.dot)

    def damage(self, weapon_roll, level):
        """Damage to a target: weapon_roll = roll of the hero's base damage."""
        d = weapon_roll * self.weapon_pct / 100 * 1.6 + self.weapon_base
        if self.magic:
            d += self.magic * (1 + 0.05 * level) + weapon_roll * 0.8   # the base values already grow with the tier of the talent
        return max(1, int(d))

    def heal_amount(self, level):
        return int(self.heal * (1 + 0.1 * level) * 1.5)


_info = {}


def info(spell):
    if spell not in _info and spell in _SPELLS:
        _info[spell] = Info(spell)
    return _info.get(spell)
