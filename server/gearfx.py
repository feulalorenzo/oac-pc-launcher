"""What gear and set effects ("Gear Mastery") do beyond numbers and plain spells, from the client's spell_effect.

- abilities that a set or a worn item gives ("Increases your Armor Value by 10,000 immediately"): the hero knows them
  while the pieces are worn (`abilities`, in skills.known), each with its own cooldown (spell_new col 17);
- effects that need a state of the hero (col 17): 1 slowed, 2 stunned, 5 asleep, 10 and 22 silenced, 16 in fear. The
  server knows one kind of control only, so 2, 5 and 16 are the same;
- col 7: 12 takes a buff away (col 11), 13 frees the hero from a state (col 11, -1 = all), 15 ends the cooldown of the
  skills of its family, 18 gives back a resource every interval, 21 the same with % of the life, 24 invisible, 42
  cannot be stunned, slowed or silenced; 30 = col 10 / 100 % of attribute col 9 added to attribute col 11; 57 and 60 =
  col 9 / col 10 % of attribute col 11 for each 1% of life lost;
- lower armor, resistance or healing of the target (4 and 14 with col 4 = 2), more damage from the warriors' skills (8, "125
  points for 12 sec");
- footprints (39, "Trigger Spell When Move"): every col 32 ms while the hero walks, a spell with nothing but its visual;
- the Royal Crown's "Party Time!" (16215), whose effect was a script: the tables have its three parts (16212..16214, for all
  the heroes within 12 m, 10 s), which make them dance, wave or blow a kiss.

Our estimates: all the armor of a monster is worth 25% more physical damage; monsters stand still and rivals lose their
target while the hero is invisible; each use of the Royal Crown takes one of the three parts of its party by chance.
"""
import asyncio
import math
import random
import struct
import time

import auras
import talents
from common import log

SPELLS, EFFECTS = talents.SPELLS, talents.EFFECTS
FLAT, PCT, DISPEL, FREE, RESET, VANISH = 4, 14, 12, 13, 15, 24
POWER_TICK, LIFE_TICK, CONVERT, RESIST, EXTRA = 18, 21, 30, 42, 63
HASTE_BY_LIFE, SKILLS_BY_LIFE = 57, 60
DOT, TRIGGER_AT = 1, 30                   # 30 not lasting: a spell at a place
SLOWED, SILENCED, ALL = 1, (9, 10, 21, 22, 26), 0xffffffff
ENDED = 1 << 30                          # spell_effect col 20: the shield falls
ENEMY = 2                                # col 4
ARMOR, HEALING, RESIST_ALL = 0, 84, 9    # col 11
ARMOR_WORTH = 0.25
MORE, FROM_SPELLS = 8, 22                # col 7, col 11
WALKING, STEP_S = 39, 0.3
PARTY, PARTS = 16215, (16212, 16213, 16214)


def rows(spell):
    r = SPELLS.get(spell)
    return [EFFECTS[x] for x in (r[33:38] if r else []) if x in EFFECTS and EFFECTS[x][7] > 0]


def signed(v):
    return v - (1 << 32) if v >= 1 << 31 else v


# ---------------------------------------------------------------------- the abilities of the gear
def _abilities():
    import equipment
    import items
    all_ = {sp for _, bonuses in equipment.SETS for _, sp in bonuses} | \
        {r[i] for r in items.ITEMS.values() for i in (58, 64) if r[i + 1] == equipment.WHEN_WORN}
    return {sp for sp in all_ if sp in SPELLS and not talents.passive(sp) and any(e[7] not in (8, 18) or e[6] == 1 and e[7] == 18
                                                                                  for e in rows(sp))} | {PARTY}


ABILITIES = None


def is_ability(spell):
    global ABILITIES
    if ABILITIES is None:
        ABILITIES = _abilities()
    return spell in ABILITIES


def abilities(c):
    """The abilities of the items and sets that the hero wears."""
    import equipment
    return [sp for sp in equipment.spells_worn(c) if is_ability(sp)]


def on_gear(s):
    """Other pieces are worn: the client gets the list of spells again if the abilities changed."""
    import skills
    now = abilities(s.hero)
    if now != getattr(s, "set_abilities", []):
        s.set_abilities = now
        s.send(0x246, skills.spell_init(s.hero))
        log(f"GS abilities of the gear: {now}")


def launch(fight, spell, guid):
    """The hero uses an ability of its gear. True: it was one of them (the cooldown is the caller's)."""
    import castfx
    import combat
    import itemfx
    import spells
    if not is_ability(spell):
        return False
    if spell == PARTY:
        party(fight)
        return True
    r, es = SPELLS[spell], rows(spell)
    if any(e[4] not in (1, 6) or e[7] in (TRIGGER_AT, auras.AGAIN) for e in es):      # on enemies: as a used item
        cr = fight.enemy_for(r, guid)
        itemfx.play(fight, spell, cr if cr is not None else fight)
        for e in es:
            if cr is not None and e[4] == ENEMY and e[6] == 1 and e[7] == DOT:
                fight.auras.spawn(fight.auras.dot(cr, spell, spells.roll(e), (r[32] or 1000) / 1000, r[31] / 1000, e[8] or True))
            if e[7] == TRIGGER_AT and SPELLS.get(e[11], r)[31] <= 0 and r[31] >= 2000:        # "per sec for 5 sec"
                fight.auras.spawn(waves(fight, e[11], cr, r[31] // 1000 - 1))
        if cr is not None and any(e[4] == ENEMY and e[7] in (FLAT, PCT) for e in es):
            curse(getattr(cr, "f", cr), spell, r[31] / 1000)
        return True
    on = fight
    if SPELLS[spell][30] == combat.TARGET_ALLY:
        on = fight.ally(guid or getattr(fight.s, "target", 0), spell) or fight
    castfx.go(fight.s, fight.hero_guid(), spell, combat.target_struct(on.hero_guid(), tuple(on.hero["pos"])), [on.hero_guid()])
    if not play(on, spell, None):
        spells.Cast(fight, spell, ally=on, worn=True).run(None)
        on.auras.apply(spell, None, 0)
    return True


def party(fight):
    """The hero and everybody near it celebrate."""
    import castfx
    import combat
    import itemfx
    part = random.choice([x for x in PARTS if x in SPELLS])
    guests = [f for f in itemfx.around(fight, rows(part)[0][5] / 100) if f is fight or not f.aggro]
    castfx.go(fight.s, fight.hero_guid(), PARTY, combat.target_struct(fight.hero_guid(), tuple(fight.hero["pos"])),
              [f.hero_guid() for f in guests])
    for f in guests:
        f.auras.start_buff(part, SPELLS[part][31] / 1000)
    log(f"GS {fight.hero['name']}: Party Time! ({part}) for {len(guests)}")


async def footprints(fight):
    """The trail of the gear worn, while the hero walks."""
    import castfx
    import classfx
    import combat
    due, at = {}, None
    while True:
        await asyncio.sleep(STEP_S)
        c = getattr(fight.s, "hero", None)
        if c is None or not getattr(fight.s, "visible", True):
            at = None
            continue
        pos = tuple(c.get("pos", (0.0, 0.0, 0.0)))
        moved, at = at is not None and math.dist(at[::2], pos[::2]) > 0.1, pos
        if not moved or fight.dead or classfx.hidden(fight) or unseen(fight):
            continue
        now = time.monotonic()
        for sp in talents.gear(c):
            for e in rows(sp):
                if e[7] == WALKING and castfx.visual(e[11]) and now >= due.get(sp, 0) - 0.05:
                    due[sp] = now + (SPELLS[sp][32] or 600) / 1000
                    castfx.go(fight.s, fight.hero_guid(), e[11], combat.target_struct(fight.hero_guid(), pos), [fight.hero_guid()])


async def waves(fight, spell, cr, times):
    import itemfx
    for _ in range(times):
        await asyncio.sleep(1)
        if fight.dead or cr is not None and (cr.dead or cr.hp <= 0):
            return
        itemfx.play(fight, spell, cr if cr is not None else fight, 1)


# ---------------------------------------------------------------------- effects with a state, and the ones of their own
def state(fight, what):
    import itemfx
    if what == SLOWED:
        return fight.auras.slowed() > 0
    if what in SILENCED:
        return itemfx.silenced(fight)
    return what in (2, 5, 16) and fight.stunned


def states(spell):
    """The states of the hero one of which the spell needs; none if part of it works without."""
    es = rows(spell)
    return {e[17] for e in es} if es and all(e[17] for e in es) else set()


def special(spell):
    """Does `play` do this spell?"""
    return any(e[17] or e[7] in (DISPEL, FREE, VANISH, RESIST, POWER_TICK, LIFE_TICK, EXTRA)
               and e[4] == 1 or e[7] == RESET and e[6] != 1 for e in rows(spell))


def play(fight, spell, cr, depth=0):
    """The special effects of a spell on the hero, and the plain ones beside them. False: it has none of them."""
    import procs
    if not special(spell):
        return False
    r = SPELLS[spell]
    secs, every = r[31] / 1000, (r[32] or 1000) / 1000
    done, buff = set(), False
    for e in rows(spell):
        if e[17] and not state(fight, e[17]) and (e[7], e[11]) not in done:
            continue
        if (e[7], e[11]) in done:              # the same for another state
            continue
        done.add((e[7], e[11]))
        if e[7] in (9, auras.AGAIN):
            if depth < 3 and procs.roll(e[9]):
                procs.cast(fight, e[11], cr, depth + 1, worn=True)
        elif e[7] == DISPEL:
            fight.auras.stop_buff(e[11])
        elif e[7] == FREE:
            free(fight, e[11])
        elif e[7] == RESET:
            reset(fight, e[11] or spell)
        elif e[7] == VANISH:
            vanish(fight, spell, secs)
        elif e[7] in (POWER_TICK, LIFE_TICK):
            fight.auras.spawn(ticks(fight, spell, e, every, secs))
        else:                                  # modifiers: talents.mods and itemfx.resisted read them from the buff
            buff = True
    if buff and secs > 0:
        fight.auras.start_buff(spell, secs)
    return True


def free(fight, what):
    """The hero is free from a stun, a silence, or everything."""
    if fight.stunned and what not in SILENCED:
        fight.stunned_until = 0.0
        icon = getattr(fight, "stun_icon", None)
        if icon:
            auras.remove(fight.s, fight.hero_guid(), *icon)
    if what == ALL or what in SILENCED:
        fight.silenced_until = 0.0
    if what == ALL:
        fight.auras.free()
        fight.curses = {}
        fight.weak = {}
    log(f"GS   {fight.hero['name']} is free again")


def reset(fight, spell):
    """The cooldown of the skills of its family ends."""
    import castfx
    import skills
    mask = SPELLS[spell][talents.MASK]
    cds = fight.cooldowns
    for x in skills.known(fight.hero):
        if x in SPELLS and any(a & b for a, b in zip(mask, SPELLS[x][talents.MASK])) and cds.until.pop(cds.key(x), None):
            castfx.ready(fight.s, x)
            log(f"GS   {SPELLS[x][3]}: ready again")


def vanish(fight, spell, secs):
    import players
    fight.unseen_until, fight.unseen_spell = time.monotonic() + secs, spell
    fight.auras.show(fight.hero_guid(), spell, secs * 1000)
    players.update(fight.s)
    log(f"GS   {fight.hero['name']} is invisible for {secs:.0f} s")

    async def back():
        await asyncio.sleep(secs + 0.05)
        fight.auras.hide(fight.hero_guid(), spell)
        players.update(fight.s)
    fight.auras.spawn(back())


def show_again(fight, spell):
    """The invisibility of this spell is cancelled by the player."""
    import players
    if not unseen(fight) or getattr(fight, "unseen_spell", 0) != spell:
        return False
    fight.unseen_until = 0
    fight.auras.hide(fight.hero_guid(), spell)
    players.update(fight.s)
    return True


def unseen(fight):
    return getattr(fight, "unseen_until", 0) > time.monotonic()


async def ticks(fight, spell, e, every, secs):
    """Life (in %) or a resource (col 11) every `every` seconds."""
    fight.auras.show(fight.hero_guid(), spell, secs * 1000)
    for _ in range(max(1, int(secs / every))):
        await asyncio.sleep(every)
        if fight.dead:
            break
        if e[7] == LIFE_TICK:
            fight.count_healing(fight.heal(fight.max_hp * e[9] // 10000))
        elif hasattr(fight.power, "gain"):
            fight.power.gain(e[11], e[9])
        elif e[11] == fight.power.kind:
            fight.power.set(fight.power.cur + e[9])
    fight.auras.hide(fight.hero_guid(), spell)


def shield_fell(fight, spell):
    import procs
    if not fight.dead:
        procs.fire(fight, ENDED, None, spell, mine=False)     # the class skills have classfx.finished


# ---------------------------------------------------------------------- numbers of the hero that depend on others
def numbers(c, m):
    """Adds to m (talents.mods) what the gear gives from another attribute or from the life lost."""
    import stats
    for sp in talents.gear(c):
        for e in rows(sp):
            if e[7] == CONVERT and e[9] == 29:                          # Perfect Harmony: 27% of the attack power
                stat = talents.ATTR.get(e[11])
                if stat:
                    m.setdefault(stat, [0, 0])[0] += stats.attack_power(c, m)[0] * e[10] // 10000
            elif e[7] in (HASTE_BY_LIFE, SKILLS_BY_LIFE) and e[10]:
                top = stats.max_hp(c, m)
                lost = 100 - 100 * min(top, c.get("hp", top)) / max(1, top)
                if e[7] == HASTE_BY_LIFE:
                    m.setdefault("haste_pct", [0, 0])[0] += lost * e[9] / e[10]
                else:
                    m.setdefault("skill_damage", [0, 0])[1] += lost * e[9] / e[10]


# ---------------------------------------------------------------------- weaker targets
def curse(unit, spell, secs):
    """The target of the hero (a creature or a Combat) has less armor, resistance or healing for a while."""
    es = [e for e in rows(spell) if e[4] == ENEMY and e[7] in (FLAT, PCT, MORE) and e[6] == 1]
    if not hasattr(unit, "curses"):
        unit.curses = {}
    unit.curses[spell] = (time.monotonic() + secs, [(e[11], e[7], signed(e[9])) for e in es])


def cursed(unit, value, *attributes):
    """An attribute of the unit after what lowers it now."""
    now = time.monotonic()
    es = [x for end, es in getattr(unit, "curses", {}).values() if end > now for x in es if x[0] in attributes]
    flat, pct = (sum(v for _, k, v in es if k == kind) for kind in (FLAT, PCT))
    return (value + flat) * (100 + pct) / 100 if es else value


def torn(unit):
    """Points that each hit of a warrior's skill adds on this unit now (Dismemberment)."""
    now = time.monotonic()
    return sum(v for end, es in getattr(unit, "curses", {}).values() if end > now for a, k, v in es if (k, a) == (MORE, FROM_SPELLS))


def bare(cr, dmg):
    """Physical damage on a monster whose armor is lower now."""
    import defence
    full = defence.armor_of(cr)
    if full <= 0 or not getattr(cr, "curses", None):
        return dmg
    lost = 1 - max(0, cursed(cr, full, ARMOR)) / full
    return int(dmg * (1 + ARMOR_WORTH * max(0, lost)))
