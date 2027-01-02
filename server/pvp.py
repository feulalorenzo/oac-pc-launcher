"""Player against player: what the fight code (combat.py, spells.py, auras.py) needs to hit a hero.

For the attacker another hero looks like a creature: `Rival` wraps the other player's Combat with the
names the code uses for monsters (guid, pos, hp, dead, disabled_until...). Who may be hit is decided in
one place, enemies(): the other team of the same arena match or battlefield while it is being fought (arena.py), and
in the open the members of the Rival Guild (guildrivals.py) and the opponent of a duel (duel.py).

The client lets the hero attack a player whose team, in the 0x94 data (gs.unit_block), is not its own (0):
every client receives its own side as team 0 and the other as 1.

Rules of the original (String_Menu 8312..8318): resilience (item attribute 59) reduces the damage taken
from players; slow, sleep, stun and silence on the same hero within 15 s last less and less, after three
of them the hero is immune until 15 s have passed. Our guesses, the game's files give no numbers:
0.1% per point of resilience as for the other "levels" (at most RESILIENCE_MAX), half the time at each
repeated control effect, and the armor against physical hits: armor / (armor + 400 + 85 x level), as in WoW
(the flat reduction used for the monsters' hits would make a hero in plate immune).
"""
import struct
import time

import duel
import guildrivals
import guildspells
import stats
from common import log

RESILIENCE_MAX = 60             # %
CONTROL_S = 15.0
ARMOR_MAX = 0.75
PLAYER_TYPE = 0x20a


class Rival:
    """The hero of `f` (combat.Combat) as a target."""
    friendly = False
    aggressive = False
    rank = 0
    entry = 0

    def __init__(self, f):
        self.f = f

    @property
    def guid(self):
        return self.f.s.hero_guid

    @property
    def pos(self):
        return tuple(self.f.hero.get("pos", (0.0, 0.0, 0.0)))

    @property
    def map(self):
        return self.f.hero.get("map", 1)

    @property
    def level(self):
        return self.f.hero.get("level", 1)

    @property
    def hp(self):
        return self.f.hp if getattr(self.f.s, "hero", None) is not None else 0

    @property
    def max_hp(self):
        return self.f.max_hp

    @property
    def dead(self):
        return self.hp <= 0


def of(s):
    """The one Rival of a session's hero."""
    import gs
    f = gs.fight(s)
    if getattr(f, "rival", None) is None:
        f.rival = Rival(f)
    return f.rival


def enemies(s):
    """Rivals the hero of `s` may hit now."""
    import arena
    m = arena.match_of(s)
    if m is None:                       # in the open: the members of the Rival Guild
        import players
        foe = duel.opponent(s)
        near = {*players.seen_by(s), *getattr(s, "players", {}).values()}         # one may be invisible to the other
        return [of(x) for x in near if players.in_world(x) and (x is foe or guildrivals.at_war(s, x))]
    if not m.fighting or not m.playing(s):
        return []
    return [of(x) for x in m.sessions(1 - m.team(s)) if m.playing(x)]


def allies(s):
    """The session itself and those on its side: the arena team in a match, else its group."""
    import arena
    import group
    m = arena.match_of(s)
    if m is None:
        return [x for x in group.mates(s) if x is not duel.opponent(s)]
    return [x for x in m.sessions(m.team(s)) if m.playing(x)] or [s]


def target(s, guid):
    import gearfx
    return next((r for r in enemies(s) if r.guid == guid and not gearfx.unseen(r.f)), None) if guid >> 32 == PLAYER_TYPE else None


def team_for(viewer, s):
    """Team of `s` on the screen of `viewer`: 0 its own, 1 a rival."""
    import arena
    m = arena.match_of(viewer)
    if m is None:
        return int(guildrivals.at_war(viewer, s))
    return int( arena.match_of(s) is m and m.team(viewer) != m.team(s))


def reduced(attacker, victim, dmg, magic, blocked=0):
    """Damage left after the victim's armor (physical) or resistance (magic: its school), resilience, block, damage reductions and shield."""
    if not magic:
        a = max(0, victim.armor())
        dmg *= 1 - min(ARMOR_MAX, a / (a + 400 + 85 * attacker.hero.get("level", 1)))
    else:
        import defence
        dmg = defence.resisted(victim, dmg, magic, attacker.hero.get("level", 1))
    res = stats.resilience(victim.hero, victim.auras.active_buffs())
    res *= stats.LEVEL_PCT
    res += guildspells.resilience(victim.auras.active_buffs())
    dmg *= 1 - min(RESILIENCE_MAX, res) / 100
    return min(victim.auras.absorb(max(0 if blocked else 1, int(dmg) - blocked), magic, of(attacker.s)), victim.hp)


_depth = 0          # a talent that answers to damage with damage must not go back and forth for ever


def hit(attacker, rival, dmg, crit, magic, blocked=0, dot=False, shot=False):
    """blocked: the damage that the rival's shield stops, if it blocks (an automatic attack)."""
    import itemfx
    global _depth
    import achievements
    import arena
    import combat
    import procs
    op = combat.RANGED_HIT if shot else combat.MELEE_HIT
    v = rival.f
    if v.dead or target(attacker.s, rival.guid) is None:
        return
    m = arena.match_of(v.s)
    if m is not None and m.immune(attacker.s, v.s):
        attacker.s.send(op, combat.melee_hit(attacker.hero_guid(), rival.guid, 0), quiet=True)
        return
    dmg = reduced(attacker, v, itemfx.taken(v, itemfx.dealt(attacker, dmg)), magic, blocked)
    beaten = duel.opponent(v.s) is attacker.s and dmg >= v.hp
    if beaten:                          # a duel ends before anybody dies
        dmg = v.hp - 1
    v.last_hit = attacker.last_hit = v.rival_hit = attacker.rival_hit = time.monotonic()
    attacker.s.send(op, combat.melee_hit(attacker.hero_guid(), rival.guid, dmg, crit,
                                                  combat.HIT_BLOCK if blocked else None), quiet=True)
    attacker.power.on_hit_dealt()
    v.power.on_hit_taken()
    v.set_hp(v.hp - dmg)
    if dmg:
        v.shaken()
    log(f"GS {attacker.hero['name']} hits {v.hero['name']}: {dmg} (life {v.hp}/{v.max_hp})")
    if m is not None:
        m.count(attacker.s, damage=dmg)
    if beaten:
        duel.of(v.s).finish(v.s)
    elif v.dead:
        guildrivals.on_kill(attacker.s, v.s)
        achievements.on_player_killed(attacker.s, v.s)
        v.say_died(attacker.hero_guid(), slain=True)
        v.fall()
        if attacker.target == rival.guid:
            attacker.stop_auto()
        if m is not None:
            m.on_death(v.s, attacker.s)
    elif _depth < 2:
        _depth += 1
        try:
            how = (procs.SPELL_TAKEN, procs.SPELL_CRIT_TAKEN) if magic or dot else (procs.MELEE_TAKEN, procs.CRIT_TAKEN)
            procs.fire(v, procs.DAMAGE_TAKEN | (procs.BLOCKED if blocked else 0) | how[bool(crit)], of(attacker.s))
            itemfx.on_hurt(v, of(attacker.s))
            if not magic:
                import defence
                defence.reflect(v, of(attacker.s))
        finally:
            _depth -= 1


def control(victim, secs):
    """How long a control effect of `secs` lasts on this hero now (0: immune)."""
    now = time.monotonic()
    start, n = getattr(victim, "controls", (0.0, 0))
    if now - start > CONTROL_S:
        start, n = now, 0
    victim.controls = (start, n + 1)
    return 0 if n >= 3 else secs / 2 ** n


def spared(attacker, rival):
    import arena
    m = arena.match_of(rival.f.s)
    return m is not None and m.immune(attacker.s, rival.f.s)


def stun(attacker, rival, spell, secs):
    """True if the rival is stunned."""
    import classfx
    import itemfx
    if spared(attacker, rival) or itemfx.resisted(rival.f, spell):
        return False
    secs = classfx.control(rival.f, spell, secs)
    secs = control(rival.f, secs) if secs > 0 else 0
    if secs <= 0:
        log(f"GS {rival.f.hero['name']} is immune to control effects")
        return False
    rival.f.stun(spell, of(attacker.s), secs)
    return True


def slow(attacker, rival, spell, pct, secs):
    import classfx
    import itemfx
    if spared(attacker, rival) or itemfx.resisted(rival.f, spell):
        return
    secs = classfx.control(rival.f, spell, secs)
    if secs <= 0:
        return
    secs = control(rival.f, secs)
    if secs > 0:
        rival.f.auras.start_slow(spell, attacker.hero_guid(), pct, secs)


def show_aura(caster_guid, rival, spell, ms):
    """The icon of an aura on a rival: sent to it, which passes it to everyone who sees it."""
    import auras
    auras.add(rival.f.s, rival.guid, caster_guid, spell, ms)


def hide_aura(caster_guid, rival, spell):
    import auras
    if getattr(rival.f.s, "hero", None) is not None:
        auras.remove(rival.f.s, rival.guid, caster_guid, spell)
