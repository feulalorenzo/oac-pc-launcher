"""Resistances, defence level, reflected damage and bonuses against a kind of creature.

Item attributes (items col 28..): 3..8 resistance to fire, frost, poison, energy, holy, shadow, 9 to all of them; 19
defence level; 30..37 attack power and 38..45 spell power against humanoids, beasts, dragons, elementals, undead, giants,
demons, mechanicals (creature_proto col 1 = 1..8, the same order); 52..58 damage given back to who hits in melee.
Spell attributes: 3..8 and 9 the resistances (talents.ATTR_FLAT). creature_proto col 23..28: the monsters' own.
A school is spell_effect col 8: 1 fire .. 6 shadow.

Our estimates, the client has no numbers for them: resistance takes off resistance / (5 x the attacker's level) x 75% of
the damage, at most 75%, as in World of Warcraft (like the armor between players, pvp.reduced); a defence level is 0.1%
less chance to be hit, as every other level is worth 0.1%.
"""
import stats
import tables

SCHOOLS = range(1, 7)
RESIST, RESIST_ALL, DEFENCE = 2, 9, 19              # RESIST + school
AP_AGAINST, SP_AGAINST = 29, 37                     # + kind of creature
REFLECTED = range(52, 59)
MOST = 0.75
KINDS = range(1, 9)

_PROTO = {r[0]: (r[1], r[23:29], r[22]) for r in tables.load("creature_proto")[1]}


def resistance(c, m, school):
    """Resistance points of a hero to a school (m: talents.mods)."""
    a = stats.attributes(c)
    return a.get(RESIST + school, 0) + a.get(RESIST_ALL, 0) \
        + stats.flat(m, f"resist{school}") + stats.flat(m, "resist_all")


def share(points, level):
    """Part of the damage that so much resistance takes off, against an attacker of this level."""
    return min(MOST, max(0.0, points / (5 * max(1, level)) * MOST))


def resisted(fight, dmg, school, level):
    """Damage of a school left after the hero's resistance."""
    if school not in SCHOOLS or type(school) is bool:
        return dmg
    import gearfx
    points = gearfx.cursed(fight, resistance(fight.hero, fight.mods(), school), RESIST + school, RESIST_ALL)
    return int(dmg * (1 - share(points, level)))


def armor_of(cr):
    return _PROTO.get(cr.entry, (0, (), 0))[2]


def creature_resisted(cr, dmg, school, level):
    """The same for a monster."""
    if school not in SCHOOLS or type(school) is bool:
        return dmg
    import gearfx
    own = gearfx.cursed(cr, _PROTO.get(cr.entry, (0, (0,) * 6))[1][school - 1], RESIST + school, RESIST_ALL)
    return int(dmg * (1 + max(-own, 0) / (5 * max(1, level)) * MOST - share(own, level)))


def against(c, cr, first):
    """Attack power (AP_AGAINST) or spell power (SP_AGAINST) more against this creature."""
    kind = _PROTO.get(getattr(cr, "entry", 0), (0, ()))[0]
    return stats.attributes(c).get(first + kind, 0) if kind in KINDS else 0


def missed_pct(c):
    """% of the attacks on the hero that its defence level makes miss."""
    return stats.attributes(c).get(DEFENCE, 0) * stats.LEVEL_PCT


def reflect(fight, cr):
    """A melee hit on the hero: its gear gives some damage back."""
    if cr is None or cr.dead or cr.hp <= 0:
        return
    a = stats.attributes(fight.hero)
    dmg = sum(a.get(k, 0) for k in REFLECTED)
    if dmg > 0:
        fight.hit(cr, dmg, magic=True)
