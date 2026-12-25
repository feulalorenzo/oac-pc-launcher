"""Buffs of the items and effects of the gear that trigger a spell by chance ("... have a 25% chance to ..."). The
talents and skills of the classes have theirs in classfx.fire.

An 'Aura' effect 'Trigger Spell' (spell_effect col 7 = 15):
  col 9  chance in %          col 11  the spell it triggers
  col 20 when (bit mask, as seen in the texts):
         1 | 4            the hero's normal attack (4 a critical hit)       0x100 | 0x400    the same with the bow
         2 | 8            a melee attack on the hero       1 << 16, 1 << 18 a spell on it   1 << 14  any damage taken
         0x30, 0xc0, 0x2000   the hero dodges, parries, blocks
         1 << 15, 1 << 17 a spell of the hero hits (1 << 17 a critical hit) 1 << 28  the hero casts a spell
For the spell ones the family mask (spell_new col 44..60, as for the spell modifiers) says which spells count; an
empty mask means any spell. Conditions of the triggered spell (spell_new): col 71/72 = 1 target life below col 72 %,
3 the hero's life below col 72 %; col 17 = its cooldown in ms.

What the server does with the triggered spell: spells.Cast (damage, heals, resource, chained spells), then its auras
(auras.Auras.apply: damage over time, stun, buffs, shields...).
"""
import random
import re
import time

import auras
import talents
from common import log

MELEE_DONE = 1 | 4
MELEE_NORMAL, MELEE_CRIT = 1, 4                 # "critical melee attacks": only the 4
RANGED_NORMAL, RANGED_CRIT = 0x100, 0x400       # "Melee and Ranged Attacks" = 0x505
DODGED, PARRIED, BLOCKED = 0x30, 0xc0, 0x2000   # "When you parry, dodge or block" (Eternal Life - Black Tortoise): 0x20a0
MELEE_TAKEN, CRIT_TAKEN = 1 << 1, 1 << 3
SPELL_TAKEN, SPELL_CRIT_TAKEN = 1 << 16, 1 << 18
DAMAGE_TAKEN = 1 << 14
SPELL_CAST = 1 << 28
SPELL_NORMAL, SPELL_CRIT = 1 << 15, 1 << 17
SPELL_HIT = SPELL_NORMAL | SPELL_CRIT | (1 << 19)
TEST_CHANCE = None      # tests: a fixed chance in % for every proc


def procs(buffs):
    """[(when, chance, spell, mask, needs)] of the items' buffs the hero has on. Its talents: classfx.fire."""
    out = []
    import itemfx
    for sp in dict.fromkeys(buffs):
        if type(sp) is not int or sp not in itemfx.PROCS or sp == itemfx.THOR:
            continue
        r = talents.SPELLS[sp]
        for e in r[33:38]:
            e = talents.EFFECTS.get(e)
            if e is not None and e[21] == "Aura" and e[7] == 15 and e[11] in talents.SPELLS and e[20] and e[9] > 0 \
                    and not any(e[12:20]):
                out.append((e[20], e[9], e[11], r[talents.MASK], {}))
    return out


BELOW = re.compile(r"(?:HP is|you are) below (\d+)%", re.I)     # "When you are below 30% HP"


def gear_procs(c):
    """The same for the worn items and sets. "HP is below 25%" is in the spell's own text."""
    import gearfx
    import itemfx
    out = []
    for sp in talents.gear(c):
        r = talents.SPELLS[sp]
        life = BELOW.search(itemfx.TEXTS.get(r[7], ""))
        for e in (talents.EFFECTS.get(x) for x in r[33:38]):
            if e is not None and e[7] == 15 and e[20] and e[9] > 0 and not any(e[12:20]) and doable(e[11]):
                need = {"life": int(life.group(1))} if life else {}
                need["states"] = gearfx.states(e[11])
                out.append((e[20], e[9], e[11], r[talents.MASK], need))
    return out


def doable(spell):
    """Does the server know what the triggered spell does? Not the ones with nothing but scripts (18)."""
    import gearfx
    if gearfx.special(spell):
        return True
    r = talents.SPELLS.get(spell)
    es = [talents.EFFECTS[x] for x in (r[33:38] if r else []) if x in talents.EFFECTS]
    return any(auras.self_buff(e[11]) if e[7] == auras.AGAIN else e[7] not in (0, 12, 15, 18, 24) for e in es) \
        and not any(x not in (0, 14) for e in es for x in e[12:20])


def pct(unit_hp, unit_max):
    return 100 * unit_hp / max(1, unit_max)


def allowed(fight, spell, cr):
    """The triggered spell's own condition (col 71/72) and cooldown (col 17)."""
    r = talents.SPELLS[spell]
    kind, value = r[71], r[72]
    if kind == 1 and (cr is None or pct(cr.hp, cr.max_hp) >= value):
        return False
    if kind == 3 and pct(fight.hp, fight.max_hp) >= value:
        return False
    if kind not in (0, 1, 3):
        return False
    ready = getattr(fight, "proc_ready", None)
    if ready is None:
        ready = fight.proc_ready = {}
    now = time.monotonic()
    if ready.get(spell, 0) > now:
        return False
    if r[17]:
        ready[spell] = now + r[17] / 1000
    return True


def roll(chance):
    return random.random() * 100 < (TEST_CHANCE if TEST_CHANCE is not None else chance)


def fire(fight, when, cr=None, spell=None, mine=True):
    """Something happened (when = MELEE_DONE...): the talents (mine), the buffs and the gear that trigger on it."""
    import gearfx
    if mine:
        import classfx
        classfx.fire(fight, when, cr, spell)
        if cr is not None and (cr.dead or cr.hp <= 0):
            cr = None
    c = fight.hero
    target = talents.SPELLS.get(spell) if spell else None
    done = set()                     # two talent spells can give the same proc (Entrancing Void)
    own = procs(fight.auras.active_buffs())
    for i, (flags, chance, trig, mask, need) in enumerate(own + gear_procs(c)):
        if not flags & when or trig in done:
            continue
        if "life" in need and pct(fight.hp, fight.max_hp) >= need["life"]:
            continue
        if need.get("stun") and not fight.stunned:
            continue
        if need.get("states") and not any(gearfx.state(fight, x) for x in need["states"]):
            continue
        if spell is not None and any(mask) and (target is None
                                                 or not any(a & b for a, b in zip(mask, target[talents.MASK]))):
            continue
        if trig == spell or not roll(chance):
            continue
        done.add(trig)
        cast(fight, trig, cr, worn=i >= len(own))


def cast(fight, spell, cr, depth=0, worn=False):
    """worn: an effect of the gear, which does not grow with the level."""
    r = talents.SPELLS[spell]
    if depth > 3 or not allowed(fight, spell, cr):
        return
    log(f"GS proc: {r[3]} ({spell})")
    if worn:
        import gearfx
        if gearfx.play(fight, spell, cr, depth):
            return
    alive = cr is not None and not cr.dead and cr.hp > 0
    import spells                     # damage, heals, resource and chained spells (spells.py)
    spells.Cast(fight, spell, worn=worn).run(cr if alive else None, depth + 1)
    alive = cr is not None and not cr.dead and cr.hp > 0
    fight.auras.apply(spell, cr if alive else None, 0 if worn else fight.hero.get("level", 1))
