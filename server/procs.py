"""Talents that trigger a spell by chance ("Normal attacks have a 25% chance to ...").

A passive talent spell (talents.spells) with an 'Aura' effect 'Trigger Spell' (spell_effect col 7 = 15):
  col 9  chance in %          col 11  the spell it triggers
  col 20 when (bit mask, as seen in the talent texts):
         1 | 4    the hero's normal (melee) attack        2        a melee attack on the hero
         16384    any damage taken by the hero            1 << 28  the hero casts a spell
         1 << 15, 1 << 17, 1 << 19   a spell of the hero hits
  col 12..19 extra conditions: col 12 or 14 = a spell whose aura must be on the hero (Entrancing
  Void: while Bottomless Void is active); col 17 = 14: the hero's life under the % the talent's text
  gives ("your HP is under 35%": not found elsewhere in the data); col 16 = an aura state on the hero:
  2 / 27 = stunned (Rock Mass: damage taken while stunned; combat.Combat.stun), others not done.
Conditions of the triggered spell (spell_new): col 71/72 = 1 target life below col 72 %, 3 the hero's
life below col 72 % (e.g. Indomitability: under 31%), other kinds (2, 4 aura states) are not done:
the spell does not trigger; col 17 = its cooldown in ms (Indomitability: once every 2 minutes).
An 'Immediately' 'Trigger Spell' effect of the triggered spell (col 9 chance, col 11 spell) chains
to the next one (Impenetrable Atmosphere -> its Trigger -> its Heal). The 100% procs on damage taken
with no condition and no cooldown along the chain (the threshold is somewhere we do not read) are
left out: they would trigger on every hit.
For the spell ones the talent spell's family mask (spell_new col 44..60, as for the spell modifiers)
says which spells count; an empty mask means any spell.

What the server does with the triggered spell: 'Damage' to the target (col 9), weapon damage
('DamageByMainhandWeapon', col 9 = % of a normal hit), 'Health by PCT' (col 9 / 100 = % of max life),
then its auras (auras.Auras.apply: damage over time, stun, buffs, shields...).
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
AVOIDED = 0x20 | 0x80 | 0x2000                  # "When you parry, dodge or block" (Eternal Life - Black Tortoise)
MELEE_TAKEN = 2
DAMAGE_TAKEN = 1 << 14
SPELL_CAST = 1 << 28
SPELL_NORMAL, SPELL_CRIT = 1 << 15, 1 << 17
SPELL_HIT = SPELL_NORMAL | SPELL_CRIT | (1 << 19)
SPELL_TAKEN = 1 << 16
TEST_CHANCE = None      # tests: a fixed chance in % for every proc


STUN_STATES = (2, 27)   # spell_effect col 16: aura states of a stun (27 = "Stun no reduce")
LIFE_TEXT = re.compile(r"HP is (?:under|lower than|below) (\d+)%", re.I)


def life_from_text(spell):
    """The life threshold written in the text of the talent that gives this spell."""
    for up, spells in talents.SKILLS.items():
        if spell in spells and up in talents.UPGRADES:
            m = LIFE_TEXT.search(talents.TEXTS.get(talents.UPGRADES[up][7], ""))
            if m:
                return int(m.group(1))
    return None


def condition(sp, e):
    """What an effect with col 12..19 needs: {"aura": spell, "life": %}; None if we cannot tell."""
    need = {}
    if e[16] not in (0,) + STUN_STATES or any(e[i] for i in (13, 15, 18, 19)):
        return None
    if e[16]:
        need["stun"] = True
    if e[12] or e[14]:
        need["aura"] = e[12] or e[14]
    if e[17] == 14:
        life = life_from_text(sp)
        if life is None:
            return None
        need["life"] = life
    elif e[17]:
        return None
    return need


def procs(c, buffs=()):
    """[(when, chance, spell, mask, needs)] of the hero's talents (and of the items' buffs it has on)."""
    out = []
    import itemfx
    worn = talents.gear(c)               # gear_procs
    for sp in [x for x in talents.passives(c) if x not in worn] + \
            [x for x in dict.fromkeys(buffs) if x in itemfx.PROCS and x != itemfx.THOR]:
        r = talents.SPELLS[sp]
        for e in r[33:38]:
            e = talents.EFFECTS.get(e)
            if e is None or e[21] != "Aura" or e[7] != 15 or e[11] not in talents.SPELLS:
                continue
            if not e[20] or e[9] <= 0:
                continue
            need = condition(sp, e) if any(e[12:20]) else {}
            if need is None:
                continue
            if e[20] & (MELEE_TAKEN | DAMAGE_TAKEN) and e[9] >= 100 and not need and not guarded(e[11]):
                continue    # a hidden condition: it would trigger on every hit
            out.append((e[20], e[9], e[11], r[talents.MASK], need))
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


def chained(spell):
    """[(chance, spell)] the spell triggers right away."""
    r = talents.SPELLS.get(spell)
    out = []
    for e in (r[33:38] if r else []):
        e = talents.EFFECTS.get(e)
        if e is not None and e[21] == "Immediately" and e[7] == 9 and e[11] in talents.SPELLS:
            out.append((e[9], e[11]))
    return out


def guarded(spell, depth=0):
    """A life condition or a cooldown somewhere along the chain."""
    r = talents.SPELLS.get(spell)
    if r is None or depth > 3:
        return False
    if r[71] or r[17] >= 1000:
        return True
    return any(guarded(sp, depth + 1) for _, sp in chained(spell))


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


def fire(fight, when, cr=None, spell=None):
    """Something happened (when = MELEE_DONE...): the talents that trigger on it."""
    import gearfx
    c = fight.hero
    target = talents.SPELLS.get(spell) if spell else None
    done = set()                     # two talent spells can give the same proc (Entrancing Void)
    own = procs(c, fight.auras.active_buffs())
    for i, (flags, chance, trig, mask, need) in enumerate(own + gear_procs(c)):
        if not flags & when or trig in done:
            continue
        if "aura" in need and not fight.auras.on_hero(need["aura"]):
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
