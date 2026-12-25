"""What the items do beyond healing, food, buffs and teleports (usable.py calls it).

An item casts a spell (items col 58); spell_new and spell_effect say what happens. This module does the
effects that only items use, and the spells whose effect is "Effect Do Nothing" (18): there the original
server ran a script of its own, rebuilt here from the item's text and from the spells with a similar
name in the table (SCRIPTS).

spell_new col 30 = who the spell is for: 0 nobody, 1 an enemy, 4 a friend, 5 a dead friend, 6 any player.
spell_effect col 4 = whom one effect touches: 1 the hero, 2 the target, 3 / 4 / 14 / 16 enemies around, 6 / 21 the
selected player, 10 / 11 the group around, 17 / 19 / 20 everybody around; col 5 = radius (cm).
spell_effect col 7, with col 6 = 1 (it lasts):
  3 shield, 7 slow, 10 / 13 / 44 stun, sleep, fear, 14 on an enemy (attack power), 15 a chance of another spell when
  something happens (procs.py), 16 speed, 31 silence, 40 / 41 more damage taken (on the group: less, "Cheese
  of Defense"), 46 size, 48 immune. Life or mana again and again: usable.py
with col 6 = 0 (at once):
  1 / 23 / 68 damage, 22 damage in % of the hero's own life, 8 a creature that follows the hero (kites, pets with
  a time limit), 9 / 30 / 40 another spell, 12 takes an aura away, 20 a new item, 34 forgets the
  profession, 41 currency, 54 level, 69 / 70 life and mana by level

OUR GUESSES (not in the game's files, not on the wiki): which looks the Magic Lollipop, the Unmarked Brew
and Archmage Lee's Crazy Wand can give, half of the life for who is revived by the Sterilized Scalpel, 60 s for the
services called by the hero (mailbox, chest, merchant, dummy). Bosses do not sleep, run or get stunned by
an item.
"""
import asyncio
import math
import random
import struct
import time

import auras
import castfx
import items
import mounts
import objects
import pets
import tables
import world
from common import log

SPELLS, EFFECTS = mounts.SPELLS, mounts.EFFECTS
TEXTS = {r[0]: str(r[1]).rstrip("\0") for r in tables.load("String_Spell_en")[1]}
NOBODY, ENEMY, FRIEND, FALLEN, PLAYER = 0, 1, 4, 5, 6
STUNS = (10, 13, 44)
GROUP, AROUND = (9, 10, 11), (17, 19, 20)
MAILBOX, STORAGE, DUMMY, MERCHANT, METAMORPHOSIS = 16634, 16636, 16637, 16638, 14615
SERVICES = (MAILBOX, STORAGE, DUMMY, MERCHANT)
FREE_WILL = 8
FASTER = 15413                                  # what Metamorphosis triggers: +30% speed
LEARNED = {FREE_WILL, METAMORPHOSIS, *SERVICES}         # taught by items, in no profession and no riding skill
SERVICE_S = 60.0
PEACE = {1628, 18444}                           # War-Free Brand, Emblem of Greed
HALO, HALO_REVIVE = 11547, 11548
THOR, THOR_STUN = 11553, 11555
PROCS = {THOR, 11323, 13158, 13168}             # buffs of items that answer to what happens in the fight
GOBLIN = 2256                                   # "Transform a target into a goblin!"
CHEESE = 7170                                   # its 30 means 30% less (Auras.reduce)
LOW_LIFE = {13076: 13008, 18467: 18468}
RESTRAINT, RESTRAINT_MOST = 20640, 5
RESIST = 42                                     # spell_effect col 7
NO_ARENA = {15729, 15730}                       # "Cannot be used in the Arena or the Battlefield"
OUTDOORS = {14542, 14543, 14544, 14204}         # neither in the dungeons
TIRAMISU = 17773
BIG_BOSS_SECONDS = 600

# "Change Boss" spells, 120 s as the lollipop's cooldown; the ones of 60 s for the other two
LOLLIPOP = [13367, 13368, 13369, 13371, 13372]
STRANGERS = [15101, 15102, 15103, 15104, 15105, 16788, 16789, 16790]
TRANSFORMATRON = [17938, 17939, 17940, 17941]
HAMSTER_BALLS = [16820, 16823, 16825]
LANTERNS = [16818, 16819]
LAUNCHER = [6698, 6699, 6700, 6701, 12977]
GIFTS = {13119: 13148, 13120: 13149, 13234: 13239, 13235: 13240, 13236: 13241, 13237: 13242, 13238: 13243}
BANDAGES = {16601: 16549, 16602: 16560, 16603: 16561, 16604: 16562}
BONFIRE = 16539
GHOST_SLOW, GHOST_FAST = 16045, 16046
AKAONI, SON_OF_AKAONI, DULLAHAN = "Akaoni", "Son of Akaoni", "Dullahan"

# places and events that this server does not have: the item stays in the bag
NOT_HERE = "This can only be used during its event or in a place that is not open."
CLOSED = {
    14235, 14693, 16044, 16406, 17943, 17740, 18549, 18548, 20688, 20689, 20591, 20647, 20733,
    20734, 20735, 20836, 20837, 20838, 21033, 21035, 21063, 21019, 13064, 13153, 15471, 20567,
    12013, 12014, 12015, 12016, 12017, 12018, 12019}


def effects(spell):
    return mounts._effects(spell)


def say(s, text):
    import chat
    chat.system(s, text)


def level(fight):
    return fight.hero.get("level", 1)


# ---------------------------------------------------------------------- whom the item is for
def kind_of(spell):
    k = SPELLS[spell][30]
    if k == NOBODY:
        codes = {e[4] for e in effects(spell)}
        if codes & {6} and SPELLS[spell][21]:
            return PLAYER                       # Useless Package
        if codes and codes <= {2} and not any(e[7] in (18, 12) or e[7] in (50, 52) for e in effects(spell)):
            return ENEMY                        # Krowerif
    if spell in (16027, 14204):
        return PLAYER                           # Naughty Ghost, Snowball
    if spell in (15871, 13795):
        return ENEMY                            # Sulphur Egg, Pumpkin Knight Virus
    if spell in (12260, GOBLIN):
        return FRIEND                           # Frost Dust, Wand: Goblin
    if k in (FRIEND, PLAYER) and spell not in SCRIPTS and {e[4] for e in effects(spell)} <= {0, 1, *GROUP, *AROUND}:
        return NOBODY                           # it reaches the hero (and who is around) anyway
    return k


def player(s, guid):
    """The fight of another player in sight, None if there is nobody with this guid."""
    import gs
    import players
    return next((gs.fight(x) for x in players.seen_by(s) if x.hero_guid == guid), None)


def reach(spell):
    return (SPELLS[spell][21] or 25.0) + 1.5


def near(fight, pos, metres):
    x, _, z = fight.hero["pos"]
    return (pos[0] - x) ** 2 + (pos[2] - z) ** 2 <= metres ** 2


def aim(fight, spell, guid):
    """The unit the item is used on: a creature or pvp.Rival, the Combat of a player, the hero's own Combat.
    None when it cannot be used: the client has the reason."""
    s, k = fight.s, kind_of(spell)
    if k not in (ENEMY, FRIEND, FALLEN, PLAYER):
        return fight
    guid = guid or getattr(s, "target", 0) or (fight.target if k == ENEMY else 0)
    why = castfx.NEED_TARGET
    if k == ENEMY:
        cr = fight.creature(guid) if guid else fight.nearest_enemy(reach(spell))
        if cr is not None and (cr.dead or getattr(cr, "friendly", False)):
            cr, why = None, castfx.BAD_TARGET
        if cr is not None and not near(fight, cr.pos, reach(spell)):
            cr, why = None, castfx.TOO_FAR
        if cr is None:
            castfx.failed(s, spell, why)
        return cr
    on = fight if guid == s.hero_guid else player(s, guid) if guid else None
    if on is None and k == FRIEND and spell in (*BANDAGES, GOBLIN):
        on = fight                              # nobody chosen: for the hero
    if on is not None:
        if on is fight and (k in (PLAYER, FALLEN) or spell not in (*BANDAGES, GOBLIN)):
            on, why = None, castfx.BAD_TARGET
        elif on.dead != (k == FALLEN):
            on, why = None, castfx.BAD_TARGET if k == FALLEN else castfx.TARGET_DEAD
        elif not near(fight, on.hero["pos"], reach(spell)):
            on, why = None, castfx.TOO_FAR
    if on is None:
        castfx.failed(s, spell, why)
    return on


def guid_of(on):
    return on.hero_guid() if hasattr(on, "hero_guid") else on.guid


def pos_of(on):
    return tuple(on.hero["pos"]) if hasattr(on, "hero_guid") else tuple(on.pos)


def show(fight, spell, on=None):
    """The gesture and the visual effect of an item's spell."""
    import combat
    on = on or fight
    castfx.go(fight.s, fight.hero_guid(), spell, combat.target_struct(guid_of(on), pos_of(on)), [guid_of(on)])


def in_match(s):
    import arena
    return arena.match_of(s) is not None


def in_dungeon(s):
    import revive
    return revive.in_dungeon(s.hero)


def refused(s, spell):
    """Why this item cannot be used here (a text), "" if it can."""
    if spell in CLOSED:
        return NOT_HERE
    if in_match(s) and (spell in NO_ARENA or spell in OUTDOORS or kind_of(spell) in (FRIEND, PLAYER, FALLEN)):
        return "This cannot be used in the Arena or the Battlefield."
    if spell in OUTDOORS and in_dungeon(s):
        return "This cannot be used in dungeons."
    return ""


# ---------------------------------------------------------------------- who is around
def around(fight, metres):
    """Everybody in sight within so many metres, the hero first."""
    import gs
    import players
    out = [fight]
    for x in players.seen_by(fight.s):
        f = gs.fight(x)
        if not f.dead and near(fight, x.hero["pos"], metres):
            out.append(f)
    return out


def touched(fight, e, on):
    """The heroes one effect reaches."""
    metres = (e[5] or 0) / 100
    if e[4] in AROUND or (e[4] == 10 and e[7] == 0):       # the balls: "Let's dance with your friends"
        return around(fight, metres or 20.0)
    if e[4] in GROUP:
        import spells
        return spells.friends_hit(fight, e)
    if e[4] in (6, 21):
        return [on] if hasattr(on, "hero_guid") else [fight]
    return [fight]


# ---------------------------------------------------------------------- things that last
def give_buff(fight, spell, secs=None, keep=True):
    """An aura on a hero for the time of its spell; keep: it is saved with the character."""
    import usable
    secs = secs or SPELLS[spell][31] / 1000 or 10.0
    fight.auras.start_buff(spell, secs)
    for e in auras.aura_effects(spell):
        if e[7] == 3:                           # Purple Flame Spirits: nothing hurts
            fight.auras.reduce[spell] = (time.monotonic() + secs, -100)
        elif e[7] in (40, 41) and e[4] in GROUP:                       # Cheese of Defense
            fight.auras.reduce[spell] = (time.monotonic() + secs, -e[9])
        elif e[7] == 10 and e[4] == 1 and spell != 16401:              # turned into a dummy: it does not move a finger
            fight.interrupt("turned into something else")
            fight.stunned_until = max(fight.stunned_until, time.monotonic() + secs)
    if keep and secs >= 60:
        usable.remember(fight.s, spell, secs)


def on_enemies(fight, spell, main):
    """The lasting effects on monsters (or rivals): stun, slow, more damage taken, weaker hits, silence."""
    import bosses
    import chase
    import pvp
    r = SPELLS[spell]
    secs = r[31] / 1000 or 5.0
    done = set()
    for e in auras.aura_effects(spell):
        if e[4] not in (2, 3, 4, 14, 16):
            continue
        metres = (e[5] or 0) / 100
        if metres <= 0:
            victims = [main] if main is not None else []
        else:
            mid = main if e[4] in (2, 14, 16) and main is not None else None
            x, _, z = mid.pos if mid is not None else fight.hero["pos"]
            victims = [cr for cr in fight.foes() if (cr.pos[0] - x) ** 2 + (cr.pos[2] - z) ** 2 <= metres ** 2]
        for cr in victims:
            if cr.dead or cr.hp <= 0:
                continue
            rival = isinstance(cr, pvp.Rival)
            if e[7] in STUNS:
                if rival:
                    pvp.stun(fight, cr, spell, secs)
                elif bosses.is_boss(cr):
                    say(fight.s, f"{bosses.name(cr)} is immune.")
                    continue
                else:
                    cr.disabled_until = time.monotonic() + secs
                    chase.halt(cr)
            elif e[7] == 7:
                if rival:
                    pvp.slow(fight, cr, spell, int(e[9] or auras.CHILL_PCT), secs)
                else:
                    cr.slowed = (time.monotonic() + secs, int(e[9] or auras.CHILL_PCT))
            elif e[7] in (40, 41):
                weaken(cr.f if rival else cr, spell, secs, e[9])
            elif e[7] == 14 and e[9] < 0 and e[11] in (29, 30, 38):
                (cr.f if rival else cr).feeble = (time.monotonic() + secs, -e[9])
            elif e[7] == 31 and not (rival and resisted(cr.f, spell)):
                (cr.f if rival else cr).silenced_until = time.monotonic() + secs
            elif e[7] not in (0, 4):
                continue
            if cr not in done and not (rival and e[7] in STUNS + (7,)):
                fight.auras.show_on(cr, spell, secs * 1000)
                fight.auras.spawn(fight.auras.hide_later(cr, spell, secs))
            done.add(cr)
    for cr in done:
        fight.provoke(cr)
    return done


def weaken(unit, spell, secs, pct):
    if not hasattr(unit, "weak"):
        unit.weak = {}
    unit.weak[spell] = (time.monotonic() + secs, pct)


def taken(unit, dmg):
    """Damage on a unit after the items that make it take more."""
    weak = getattr(unit, "weak", None)
    if not weak:
        return dmg
    now = time.monotonic()
    return int(dmg * (100 + sum(p for end, p in weak.values() if end > now)) / 100)


def dealt(unit, dmg):
    """Damage of a unit whose attack power was lowered by an item."""
    end, pct = getattr(unit, "feeble", (0, 0))
    return int(dmg * (100 - pct) / 100) if end > time.monotonic() else dmg


def silenced(unit):
    return getattr(unit, "silenced_until", 0) > time.monotonic()


def peaceful(s):
    fight = getattr(s, "combat", None)
    return fight is not None and any(x in PEACE for x in fight.auras.active_buffs())


def on_buff_changed(s, spell):
    """The other clients must know that this hero cannot be attacked (or can again)."""
    if spell in PEACE:
        import players
        for x in players.seen_by(s):            # who may be attacked is in the data of a player
            players.hide(x, s)
            players.show(x, s)
            players.hide(s, x)
            players.show(s, x)


def resilience(points, buffs):
    """The hero's resilience with the blessings on it (attribute 89: points, then %)."""
    es = [e for sp in buffs for e in auras.aura_effects(sp) if e[11] == 89]
    return (points + sum(e[9] for e in es if e[7] == 4)) * (100 + sum(e[9] for e in es if e[7] == 14)) / 100


def scale(fight):
    """How big the hero is now (1.0 = as always)."""
    pct = 0
    for sp in fight.auras.active_buffs():
        pct += sum(e[9] for e in auras.aura_effects(sp) if e[7] == 46)
    return max(0.2, 1 + pct / 100)


def on_hurt(fight, by):
    """Thor of Electricity: who is hit under its effect is stunned for 2 s, and it ends."""
    if THOR in fight.auras.active_buffs():
        fight.auras.stop_buff(THOR)
        fight.stun(THOR_STUN, by, SPELLS[THOR_STUN][31] / 1000)


def on_fall(fight):
    """Angel Halo: the hero stands up again, once every 20 minutes."""
    if HALO not in fight.auras.active_buffs() or in_match(fight.s):
        return
    now = time.monotonic()
    if getattr(fight, "halo_ready", 0) > now:
        return
    fight.halo_ready = now + SPELLS[HALO_REVIVE][17] / 1000

    async def rise():
        await asyncio.sleep(2.0)
        if fight.dead and getattr(fight.s, "hero", None) is not None:
            fight.auras.stop_buff(HALO)
            fight.revive(1.0)
            show(fight, HALO_REVIVE)
            log("GS the Angel Halo revives the hero")
    fight.auras.spawn(rise())


def resisted(fight, spell):
    """Not stunned or slowed by the spell. Restraint: 3% more for each one taken in the last minute, up to 5;
    the other buffs (X-11A...): effect 42 "Resist Aura", base %, misc = the kind of effect resisted."""
    end, n = getattr(fight, "restraint", (0, 0))
    pct = 3 * n if end > time.monotonic() else 0
    kinds = {e[7] for e in auras.aura_effects(spell)}
    pct += sum(max((e[9] for e in auras.aura_effects(sp) if e[7] == RESIST and e[11] in kinds), default=0)
               for sp in fight.auras.active_buffs() if type(sp) is int and sp not in (RESTRAINT, RESTRAINT + 1))
    if random.random() * 100 >= pct:
        return False
    log(f"GS {fight.hero['name']} resists {SPELLS[spell][3]}")
    return True


# ---------------------------------------------------------------------- creatures called by an item
def call_foe(fight, entry):
    """A monster for the hero, in front of it: it goes away with its corpse (as the helpers of the bosses)."""
    import bosses
    import players
    c = fight.hero
    if any(cr.entry == entry and not cr.dead for cr in fight.s.creatures.values()):
        return None
    x, y, z = c["pos"]
    o = c.get("facing", 0.0)
    bosses.Fight._next_id += 1
    cr = world.Creature([bosses.Fight._next_id, entry, c.get("map", 1),
                         x + 5 * math.sin(o), y, z - 5 * math.cos(o), o + math.pi])
    cr.temp = True
    players.appear(cr)
    log(f"GS item: {pets.creature_name(entry)} (creature {entry}) appears")
    return cr


def follow(fight, spell, entry):
    """Kites and pets with a time limit: called, and sent away the second time."""
    p = pets.of(fight.s)
    if p.spell == spell:
        p.dismiss("used again")
    else:
        p.dismiss("another pet")
        p.summon(spell, entry)


class Service(objects.StaticObject):
    """A mailbox or a storage box called by a hero."""
    _next_id = 0x7e0000

    def __init__(self, proto, map_id, pos, facing):
        Service._next_id += 1
        super().__init__([Service._next_id, proto, map_id, *pos, 0.0, facing, 0.0, 0, 0, 1.0, 1.0, 1.0])


def on_cast(s, spell):
    """The services learned from Nick's items (Mailbox, Merchant, Chest, Dummy): True if it was one."""
    import gs
    import players
    if spell not in LEARNED or spell not in mounts.learned(s.hero):
        return False
    fight = gs.fight(s)
    if fight.dead:
        return True
    if spell in SERVICES and (in_match(s) or in_dungeon(s)):
        castfx.failed(s, spell, castfx.CANNOT_USE)
        return True
    ok, left = fight.cooldowns.ready(s.hero, spell)
    if not ok:
        fight.refuse(spell, castfx.NOT_READY, f"cooldown, {left:.0f} s left")
        return True
    fight.cooldowns.start(s.hero, spell)
    show(fight, spell)
    if spell == FREE_WILL:                      # "removes" stun, sleep, fear and slows
        fight.stunned_until = 0.0
        fight.auras.free()
        icon = getattr(fight, "stun_icon", None)
        if icon:
            auras.remove(s, s.hero_guid, *icon)
        return True
    if spell == METAMORPHOSIS:
        give_buff(fight, spell, keep=False)
        give_buff(fight, FASTER, keep=False)
        return True
    x, y, z = s.hero["pos"]
    o = s.hero.get("facing", 0.0)
    place = (x + 2.5 * math.sin(o), y, z - 2.5 * math.cos(o))
    loop = asyncio.get_running_loop()
    if spell in (MAILBOX, STORAGE):
        proto = next(p for p, r in objects._PROTO.items() if r[1] == (8 if spell == MAILBOX else 9))
        box = Service(proto, s.hero.get("map", 1), place, o)
        objects._live[box.id] = box
        for x in [s, *players.seen_by(s)]:
            x.objects.add(box.guid)
            x.send(players.CREATE, struct.pack("<Q", box.guid) + box.data(), quiet=True, relay=False)

        def away():
            objects._live.pop(box.id, None)
            players.gone_object(s, box)
        loop.call_later(SERVICE_S, away)
    else:
        import bosses
        entry = SHOPKEEPER if spell == MERCHANT else TRAINING_DUMMY
        bosses.Fight._next_id += 1
        cr = world.Creature([bosses.Fight._next_id, entry, s.hero.get("map", 1), *place, o + math.pi])
        cr.temp = True
        if spell == DUMMY:
            cr.aggressive = False
            cr.dummy = True                     # it does not hit back (combat.provoke)
        players.appear(cr)
        loop.call_later(SERVICE_S, lambda: players.gone(cr))
    log(f"GS service: {SPELLS[spell][3]} for {SERVICE_S:.0f} s")
    return True


SHOPKEEPER = 1945              # a merchant of common goods
TRAINING_DUMMY = 5030


# ---------------------------------------------------------------------- items without a real effect in the tables
def look(spells):
    def fn(fight, spell, on):
        one = random.choice(spells)
        show(fight, spell)
        give_buff(fight, one, keep=False)
        return "now"
    return fn


def crazy_wand(fight, spell, on):
    one = random.choice(STRANGERS)
    show(fight, spell, on)
    show(fight, one, on)
    give_buff(on, one, 30.0, keep=False)
    say(on.s, f"{fight.hero['name']} used a Crazy Wand on you!")
    return "now"


def hand_over(fight, spell, on):
    """The gifts of the guild master: the box and some speed for an hour."""
    real = GIFTS[spell]
    e = next(e for e in effects(real) if e[7] == 20)
    if not items.give(on.s, e[11], e[9]):
        say(fight.s, f"{on.hero['name']}'s bag is full.")
        return False
    show(fight, spell, on)
    give_buff(on, real)
    say(on.s, f"{fight.hero['name']} gave you: {items.name(e[11])}.")
    return "now"


def new_red_envelope(fight, spell, on):
    if not items.give(on.s, 12457, 1):
        say(fight.s, f"{on.hero['name']}'s bag is full.")
        return False
    show(fight, spell, on)
    say(on.s, f"{fight.hero['name']} gave you: {items.name(12457)}.")
    return "now"


def well_packed_gift(fight, spell, on):
    if RECEIVED in on.auras.active_buffs():
        say(fight.s, f"{on.hero['name']} has just received a gift.")
        return False
    if not items.give(on.s, 10024, 1):
        say(fight.s, f"{on.hero['name']}'s bag is full.")
        return False
    show(fight, spell, on)
    give_buff(on, RECEIVED)
    say(on.s, f"{fight.hero['name']} gave you: {items.name(10024)}.")
    return "now"


RECEIVED = 11931


def naughty_ghost(fight, spell, on, hops=1):
    """10% faster for a member of the group, 10% slower for the others, 3 minutes; then once it goes
    to somebody else within 15 m."""
    import pvp
    show(fight, spell, on)
    mate = on.s in pvp.allies(fight.s)
    haunt(on, GHOST_FAST if mate else GHOST_SLOW, fight.hero_guid(), hops)
    return "now"


def haunt(on, aura, by, hops):
    secs = SPELLS[aura][31] / 1000
    pct = next(e[9] for e in effects(aura) if e[7] in (7, 16))
    if aura == GHOST_FAST:
        on.auras.start_buff(aura, secs)
    else:
        on.auras.start_slow(aura, by, pct, secs)

    async def leave():
        await asyncio.sleep(secs)
        if getattr(on.s, "hero", None) is None or not getattr(on, "haunted", 0):
            return
        on.haunted = 0
        others = [f for f in around(on, 15.0) if f is not on]
        if hops and others:
            haunt(random.choice(others), aura, by, hops - 1)
    on.haunted = 1
    on.auras.spawn(leave())


def nectar(fight, spell, on):
    """Nectar of the Spring: 60% faster, and the Naughty Ghost goes."""
    fight.haunted = 0
    fight.auras.stop_buff(GHOST_FAST)
    if fight.auras.slows.pop(GHOST_SLOW, None):
        auras.remove(fight.s, fight.hero_guid(), fight.hero_guid(), GHOST_SLOW)
    show(fight, spell)
    give_buff(fight, spell)
    return "now"


def sulphur_egg(fight, spell, on):
    who = pets.creature_name(getattr(on, "entry", 0))
    if who not in (AKAONI, SON_OF_AKAONI):
        say(fight.s, f"This works on {AKAONI} and {SON_OF_AKAONI} only.")
        return False
    show(fight, spell, on)
    fight.hit(on, on.hp if who == SON_OF_AKAONI else max(1, on.max_hp * 3 // 100), magic=True)
    return "now"


def pumpkin_virus(fight, spell, on):
    if DULLAHAN not in pets.creature_name(getattr(on, "entry", 0)):
        say(fight.s, f"This works on the Pumpkin Knight, {DULLAHAN}, only.")
        return False
    show(fight, spell, on)
    end, pct = getattr(on, "weak", {}).get(spell, (0, 0))
    weaken(on, spell, 3600, pct + 3)
    return "now"


def firecracker(fight, spell, on):
    if "Nian" not in pets.creature_name(getattr(on, "entry", 0)):
        say(fight.s, "Throw it at Nian or Baby Nian.")
        return False
    return None                                 # as any other damage


def scalpel(fight, spell, on):
    if fight.aggro:
        castfx.failed(fight.s, spell, castfx.CANNOT_USE)
        return False
    show(fight, spell, on)
    on.revive(0.5)
    say(on.s, f"{fight.hero['name']} revived you.")
    return "now"


def bonfire(fight, spell, on):
    show(fight, spell)
    for f in {fight, *touched(fight, effects(BONFIRE)[0], fight)}:
        give_buff(f, BONFIRE, keep=False)
    return "now"


def launcher(fight, spell, on):
    async def run():
        for _ in range(4):
            show(fight, random.choice(LAUNCHER))
            await asyncio.sleep(2.0)
    fight.auras.spawn(run())
    return "now"


def lantern(fight, spell, on):
    show(fight, random.choice(LANTERNS))
    return "now"


def bandage(fight, spell, on):
    """5 s of care for a friend, as long as the hero stands still."""
    aura = BANDAGES[spell]
    r = SPELLS[aura]
    amount = effects(aura)[0][11]
    usable_of(fight.s).channel(fight, aura, on, r[31] / 1000, r[32] / 1000, lambda: on.heal(amount))
    return "now"


def usable_of(s):
    import usable
    return usable.of(s)


def by_own_life(fight, spell, on):
    """Consuming Plague, Waffle: the target and the hero both lose a part of the hero's life."""
    show(fight, spell, on)
    loss = {1: 0, 2: 0}
    for e in effects(spell):
        n = e[9] + random.randint(0, e[10] or 0)
        # "15%-20%" is 15 + 5, "1-50%" is 0 + 500
        loss[e[4]] += n if e[7] == 68 else fight.max_hp * n // (1000 if e[10] > 100 else 100)
    fight.hit(on, max(1, loss[2]), magic=True)
    fight.set_hp(max(1, fight.hp - loss[1]))
    return "now"


def restraint(fight, spell, on):
    end, n = getattr(fight, "restraint", (0, 0))
    now = time.monotonic()
    fight.restraint = (now + SPELLS[spell][31] / 1000, min(RESTRAINT_MOST, (n if end > now else 0) + 1))
    show(fight, spell)
    give_buff(fight, spell, keep=False)
    return "now"


def big_king(fight, spell, on):
    show(fight, spell)
    follow(fight, spell, 5941)
    p = pets.of(fight.s)
    cr = p.cr
    if cr is not None:
        asyncio.get_running_loop().call_later(BIG_BOSS_SECONDS, lambda: p.cr is cr and p.dismiss("the time is over"))
    return "now"


def titehelm(fight, spell, on):
    """Resonance Mixtures: Titehelm's Storm Shell goes away."""
    boss = next((b for g, b in fight.bosses.items() if pets.creature_name(b.cr.entry) == "Titehelm"), None)
    if boss is None:
        say(fight.s, "Throw it into Titehelm's face, during the fight.")
        return False
    show(fight, spell, boss.cr)
    boss.calm(effects(spell)[0][11])
    return "now"


def calls(entry):
    """An item of a quest that calls the monster of the quest."""
    def fn(fight, spell, on):
        show(fight, spell)
        if call_foe(fight, entry) is None:
            say(fight.s, f"{pets.creature_name(entry)} is already here.")
        return "keep"
    return fn


def goblin(fight, spell, on):
    """The look goes to the friend who is selected, without one to the hero."""
    show(fight, spell, on)
    give_buff(on, spell)
    return "now"


def made(entry):
    """An item of a quest that turns into another one (the bottle is filled...)."""
    def fn(fight, spell, on):
        if items.count_of(fight.hero, entry) == 0 and not items.give(fight.s, entry, 1):
            say(fight.s, "Your bag is full.")
            return False
        show(fight, spell)
        return "used up"
    return fn


MAKES = {7315: 8206, 12305: 10440}         # Empty Alchemy Bottle, Lu Gong's Spell


def quest_item(fight, spell, on, entry):
    """The items of the quests stay in the bag. The ones that destroy a monster only work on the monsters
    of the hero's quests, or on the helpers of a boss, never on a boss or a player."""
    import bosses
    import pvp
    import quests
    s = fight.s
    if any(e[7] == 20 for e in effects(spell)):
        return "used up" if play(fight, spell, on) else False
    show(fight, spell, on)
    if on is not fight and not hasattr(on, "hero_guid"):
        if isinstance(on, pvp.Rival) or bosses.is_boss(on) or not (
                getattr(on, "temp", False) or quests.of(s).wants(on.entry)):
            say(s, f"{items.name(entry)} has no effect on this target.")
            return False
        if any(e[7] == 1 for e in effects(spell)):
            fight.hit(on, max(e[9] for e in effects(spell) if e[7] == 1), magic=True)
        on_enemies(fight, spell, on)
        return "keep"
    say(s, f"You used {items.name(entry)}.")
    return "keep"


def altar(fight, spell, on):
    import teleport
    return teleport.sacrifice(fight, spell, on)


SCRIPTS = {
    16718: altar, 16719: altar, 16720: altar,
    13433: look(LOLLIPOP), 16488: look(STRANGERS), 17937: look(TRANSFORMATRON), 16828: look(HAMSTER_BALLS),
    12249: crazy_wand, 20464: new_red_envelope, 11847: well_packed_gift, 16027: naughty_ghost, 16041: nectar,
    15871: sulphur_egg, 13795: pumpkin_virus, 14436: firecracker, 14437: firecracker, 16487: scalpel, 16489: bonfire,
    16402: launcher, 16827: lantern, 13007: by_own_life, 17772: by_own_life, 20640: restraint, 17068: big_king,
    GOBLIN: goblin, 6557: titehelm, 6566: titehelm, 12267: calls(4502), 7565: calls(3623), 13193: calls(4665),
    **{sp: made(e) for sp, e in MAKES.items()},
    **{x: bandage for x in BANDAGES}, **{x: hand_over for x in GIFTS}}


# ---------------------------------------------------------------------- the effects of the tables
def level_up(fight, to):
    import combat
    c = fight.hero
    if c.get("level", 1) >= to:
        say(fight.s, f"You have already reached level {to}.")
        return False
    fight.give_xp(sum(combat.xp_next(n) for n in range(c.get("level", 1), to)) - c.get("xp", 0))
    return True


def forget_profession(s):
    """Potion of Forgetting: ranks, recipes and points."""
    import characters
    import combat
    import crafting
    import skills
    c = s.hero
    gone = [x for x in c.get("learned", []) if SPELLS[x][1] in crafting.SKILLSETS or x in crafting.RECIPES]
    if not gone:
        say(s, "You have no profession to forget.")
        return False
    c["learned"] = [x for x in c["learned"] if x not in gone]
    c["craft_points"] = {}
    characters.update(c["id"], learned=c["learned"], craft_points={})
    s.send(0x246, skills.spell_init(c))
    s.send(0x9e, combat.value_update(s.hero_guid, {crafting.F_POINTS: 0, crafting.F_RANK: 0}))
    say(s, "You have forgotten your profession.")
    return True


def profession_points(s, prof, tenths):
    import characters
    import combat
    import crafting
    c = s.hero
    cp = dict(c.get("craft_points", {}))
    now = cp.get(str(prof), 0)
    most = max(now, crafting.most_points(c, prof))
    if now >= most:
        say(s, "Your profession cannot grow any more at this rank.")
        return False
    cp[str(prof)] = min(most, now + tenths)
    c["craft_points"] = cp
    characters.update(c["id"], craft_points=cp)
    if crafting.fields(c):
        s.send(0x9e, combat.value_update(s.hero_guid, crafting.fields(c)))
    log(f"GS profession {prof}: {cp[str(prof)] / 10:.1f} points")
    return True


def currency(s, kind, amount):
    import currency as cur
    if kind in (1, 2, 3):
        return profession_points(s, kind, amount)
    if kind == 9:
        kind = cur.HONOR
    if kind not in cur.FIELDS:
        say(s, "This is no longer used in this version of the game.")
        return False
    cur.give(s, kind, amount, "item used")
    return True


def play(fight, spell, on, depth=0):
    """Every effect of the spell: True if there was something to do, False if it cannot be done now."""
    import spells
    s = fight.s
    r = SPELLS[spell]
    es = effects(spell)
    # what can fail comes first
    made = [(e, touched(fight, e, on)) for e in es if e[6] != 1 and e[7] == 20 and e[11] in items.ITEMS]
    for e, who in made:
        for f in who:
            if items.free_slots(f.hero, e[11]) * (items.ITEMS[e[11]][items.C_STACK] or 1) \
                    + items.stack_room(f.hero, e[11]) < e[9]:
                say(s, "Your bag is full." if f is fight else f"{f.hero['name']}'s bag is full.")
                return False
    for e in es:
        if e[6] == 1:
            continue
        if e[7] == 54 and not level_up(fight, e[9]):
            return False
        if e[7] == 34 and not forget_profession(s):
            return False
        if e[7] == 41 and not currency(s, e[11], e[9]):
            return False
    if depth == 0:
        show(fight, spell, on)
    for e, who in made:
        for f in who:
            items.give(f.s, e[11], e[9])
            if f is not fight:
                say(f.s, f"{fight.hero['name']} gave you: {items.name(e[11])}.")
    foe = on if not hasattr(on, "hero_guid") else None
    if spells.immediate_damage(spell) or any(e[7] in (3, 26, 6, 32) and e[6] != 1 for e in es):
        spells.Cast(fight, spell).run(foe)      # damage, life; also the spells of effect 9
    else:
        for e in es:
            if e[6] != 1 and e[7] in (9, 30, 40) and e[11] in SPELLS and depth < 3 \
                    and (e[7] == 30 or random.random() * 100 < (e[9] or 100)):
                for f in ([fight] if e[4] in (1, 16) or not hasattr(on, "hero_guid") else touched(fight, e, on)):
                    play(f, e[11], f if e[4] != 2 else on, depth + 1)
    for e in es:
        if e[6] == 1:
            continue
        if e[7] == 8 and e[11] in world._appearance:
            follow(fight, spell, e[11])
        elif e[7] == 12 and e[4] == 1:
            fight.auras.stop_buff(e[11])
        elif e[7] == 69:
            fight.heal(e[9] + level(fight) * e[11])
        elif e[7] == 70:
            import power
            pw = fight.power
            if pw.kind == power.MANA:
                pw.set(pw.cur + e[9] + level(fight) * e[11])
    if foe is not None:
        on_enemies(fight, spell, foe)
    lasting(fight, spell, on, r)
    return True


def lasting(fight, spell, on, r):
    """The auras of the spell on the heroes it reaches."""
    import pvp
    heroes = []
    for e in auras.aura_effects(spell):
        if e[7] == 37 and e[11] in SPELLS and spell not in LOW_LIFE and e[9]:
            fight.auras.spawn(again(fight, spell, e[11]))
    if any(e[7] in (5, 6) for e in auras.aura_effects(spell)):
        return                                  # food: usable.py
    for e in auras.aura_effects(spell):
        if e[4] in (2, 3, 4, 14, 16) or r[31] <= 0:
            continue
        for f in touched(fight, e, on):
            if e[7] in STUNS and e[4] != 1:                        # Freeze Dust, Playful Fireworks, Snowball
                if f is not fight and not resisted(f, spell):
                    f.stun(spell, pvp.of(fight.s), r[31] / 1000)
            elif e[7] == 7:
                if not resisted(f, spell):
                    f.auras.start_slow(spell, fight.hero_guid(), e[9], r[31] / 1000)
            elif f not in heroes:
                heroes.append(f)
    for f in heroes:
        give_buff(f, spell)


async def again(fight, spell, trigger):
    """A spell that casts another one every col 32 ms: the Mist Traders' food (its buff comes with the first
    bite), Hot Pepper, Melon Seed."""
    import usable
    r = SPELLS[spell]
    meal = any(e[7] in (5, 6) for e in effects(spell))
    for _ in range(1 if meal else max(1, r[31] // (r[32] or r[31]))):
        await asyncio.sleep((r[32] or r[31]) / 1000)
        if fight.dead or getattr(fight.s, "hero", None) is None or meal and usable.of(fight.s).over_time is None:
            return
        play(fight, trigger, fight)


def on_buff(fight, spell):
    """A buff begins (also after a new login): Angel's Chorale and the Melodious Emblem give life every
    second while the hero has less than 25% of it."""
    if spell not in LOW_LIFE:
        return
    part = next(e[9] for e in effects(LOW_LIFE[spell]) if e[7] == 26)

    async def watch():
        while spell in fight.auras.active_buffs():
            await asyncio.sleep(1.0)
            if not fight.dead and 4 * fight.hp < fight.max_hp:
                fight.heal(fight.max_hp * part // 10000)
    fight.auras.spawn(watch())


def handled(spell):
    """Is there something to see or to get from this spell?"""
    return bool(castfx.visual(spell)) or any(e[7] not in (0, 18, 4) or (e[7] == 4 and e[9]) for e in effects(spell))


def still_there(fight, spell, on):
    """The target after the cast bar."""
    if on.dead != (kind_of(spell) == FALLEN):
        castfx.failed(fight.s, spell, castfx.TARGET_DEAD)
    elif not near(fight, pos_of(on), reach(spell) + 5.0):
        castfx.failed(fight.s, spell, castfx.TOO_FAR)
    else:
        return True
    castfx.stop(fight.s, fight.hero_guid(), spell)
    return False


def use(fight, spell, on, entry):
    """"now": done, use the item up; "used up": also the ones that usually stay; "keep": done, the item stays; False: not possible now; None: nothing
    to do."""
    if spell in mounts.MOUNT_SPELLS:
        return "keep" if mounts.of(fight.s).use(spell) else False
    if spell in SCRIPTS:
        got = SCRIPTS[spell](fight, spell, on)
        if got is not None:
            return got
    if items.ITEMS[entry][items.C_CLASS] == 10:
        return quest_item(fight, spell, on, entry)
    if not handled(spell):
        return None
    return "now" if play(fight, spell, on) else False
