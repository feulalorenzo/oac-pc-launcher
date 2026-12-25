"""Guild spells (client 4.2.5: DlgGuildSpell, the second page of the guild window).

  C->S 0x8ad UNLOCK    u32 guild, u32 index            -> S->C 0x8ae u32 result, u32 guild, u32 index
  C->S 0x8af UPGRADE   u32 guild, u32 index, u32 rank  -> S->C 0x8b0 u32 result, u32 guild, u32 index, u32 seconds
  C->S 0x8b2 ACTIVATE  u32 guild, u32 index, u32 zone -> S->C 0x8b3 u32 result, u32 guild, u32 index,
                       u32 zone, u32 seconds
  S->C EVENTS (guild.tell, u32 = spell id): 0x8b5 unlocked, 0x8b6 being upgraded, 0x8b7 upgraded,
                       0x8b8 activated, 0x8b9 expired
In the guild data (guild.info): u32 seconds left and i32 index of the upgrade (-1 none), 2 x (i32 index, u32 seconds)
the "Activated Spells" zones (-1 empty), 20 x spell (0x62efb8): u32 spell id (0 = no more), u32 that of the next rank, u32 Hero Emblems
of the upgrade, u32 Guild Vitality of the unlocking, u32 Hero Emblems and u32 Guild Vitality of the activation, u32 ?,
u8 rank, u8 highest rank, u8 unlocked.

From the game: the eight spells and their four ranks (spell_new 13992..14028), what they do, 3 hours of activation,
two zones, one upgrade at a time, no upgrade of an active spell, the rank never above the guild level.
Our guesses: every cost and the time of an upgrade (COSTS, UPGRADE_S): the client gets them from the server.
"""
import asyncio
import struct
import time

import auras
import guild
from common import log

SPELLS = ((13992, 13993, 13994, 13995),     # True Genius: experience from monsters
          (13996, 13997, 13998, 13999),     # Combat Hunger: attack, spell and healing power
          (14000, 14001, 14002, 14005),     # Mystic Regeneration: life every 10 s
          (14006, 14007, 14008, 14009),     # Tempered Armor: less damage taken
          (14010, 14011, 14012, 14013),     # Brisk Pace: speed
          (14014, 14015, 14016, 14017),     # Star of the Arena: resilience
          (14020, 14021, 14022, 14023),     # The Fruits of Friendship: revives the team (cast)
          (14025, 14026, 14027, 14028))     # Saintly Purification: removes control effects (cast)
CASTS = (6, 7)
MAX_RANK = 4
ZONES = 2
ACTIVE_S = 3 * 3600
UPGRADE_S = (1800, 2 * 3600, 6 * 3600, 12 * 3600)       # to rank 1, 2, 3, 4
UNLOCK_VITALITY = 200
UPGRADE_EMBLEMS = (10, 20, 40, 80)
ACTIVE_VITALITY, ACTIVE_EMBLEMS = 50, 5                 # for each rank
OK, _MAX, RIGHTS, VITALITY, EMBLEMS, GUILD_LEVEL, UNLOCKED, LOCKED, TOP, ABOVE, BAD, BUSY, RANK0, FULL, IN_USE = range(15)
E_UNLOCKED, E_UPGRADING, E_UPGRADED, E_ACTIVE, E_EXPIRED = range(0x8b5, 0x8ba)
REVIVE_RANGE = 30.0
PERIODIC_PCT = 21               # spell_effect col 7: base / 10000 of the life each tick
LESS_DAMAGE = 40                # spell_effect col 7: % physical damage taken (41 magical: the same number)


def data(g):
    """{"ranks": {index: rank}, "upgrade": [index, end] or None, "active": [[index, end] or None] x 2}"""
    return g.setdefault("spells", {"ranks": {}, "upgrade": None, "active": [None] * ZONES})


def rank(g, i):
    return data(g)["ranks"].get(str(i), 0)


def spell_id(g, i):
    return SPELLS[i][max(rank(g, i), 1) - 1]


def block(g):
    """The end of the guild data: upgrade, zones, spells."""
    d, now = data(g), time.time()
    up = d["upgrade"]
    out = struct.pack("<Ii", max(0, int(up[1] - now)) if up else 0, up[0] if up else -1)
    for z in d["active"]:
        out += struct.pack("<iI", z[0] if z else -1, max(0, int(z[1] - now)) if z else 0)
    for i in range(20):
        if i >= len(SPELLS):
            out += bytes(31)
            continue
        r = rank(g, i)
        cost = UPGRADE_EMBLEMS[min(r, MAX_RANK - 1)]
        out += struct.pack("<7I3B", spell_id(g, i), SPELLS[i][min(r, MAX_RANK - 1)], cost, UNLOCK_VITALITY, ACTIVE_EMBLEMS * max(r, 1),
                           ACTIVE_VITALITY * max(r, 1), UPGRADE_S[min(r, MAX_RANK - 1)],
                           r, MAX_RANK, str(i) in d["ranks"])
    return out


def pay(g, vitality=0, emblems=0):
    if g["vitality"] < vitality:
        return VITALITY
    if g["emblems"] < emblems:
        return EMBLEMS
    g["vitality"] -= vitality
    g["emblems"] -= emblems
    return OK


def allowed(s, g):
    return guild.rank(g, s.hero["id"]) <= guild.ADMIN


def on_unlock(s, p):
    g, i = guild.of(s), struct.unpack_from("<I", p, 4)[0]
    if g is None:
        return
    if not allowed(s, g):
        result = RIGHTS
    elif i >= len(SPELLS):
        result = BAD
    elif str(i) in data(g)["ranks"]:
        result = UNLOCKED
    else:
        result = pay(g, vitality=UNLOCK_VITALITY)
    if result == OK:
        data(g)["ranks"][str(i)] = 0
        guild.save()
        log(f"guild: {g['name']!r} unlocks {auras.SPELLS[SPELLS[i][0]][3]}")
    s.send(0x8ae, struct.pack("<III", result, g["id"], i))
    if result == OK:
        guild.tell(g, E_UNLOCKED, n=SPELLS[i][0])


def on_upgrade(s, p):
    g = guild.of(s)
    i, new = struct.unpack_from("<II", p, 4)
    if g is None:
        return
    d, secs = data(g), 0
    if not allowed(s, g):
        result = RIGHTS
    elif i >= len(SPELLS):
        result = BAD
    elif str(i) not in d["ranks"]:
        result = LOCKED
    elif rank(g, i) >= MAX_RANK:
        result = TOP
    elif new != rank(g, i) + 1:
        result = BAD
    elif new > g["level"]:
        result = ABOVE
    elif d["upgrade"]:
        result = BUSY
    elif any(z and z[0] == i for z in d["active"]):
        result = IN_USE
    else:
        result = pay(g, emblems=UPGRADE_EMBLEMS[new - 1])
    if result == OK:
        secs = UPGRADE_S[new - 1]
        d["upgrade"] = [i, time.time() + secs]
        guild.save()
        log(f"guild: {g['name']!r} upgrades {auras.SPELLS[SPELLS[i][0]][3]} to rank {new}")
    s.send(0x8b0, struct.pack("<IIII", result, g["id"], i, secs))
    if result == OK:
        guild.tell(g, E_UPGRADING, n=spell_id(g, i))


def on_activate(s, p):
    g = guild.of(s)
    i, zone = struct.unpack_from("<II", p, 4)
    if g is None:
        return
    d = data(g)
    if not allowed(s, g):
        result = RIGHTS
    elif i >= len(SPELLS) or zone >= ZONES:
        result = BAD
    elif str(i) not in d["ranks"]:
        result = LOCKED
    elif rank(g, i) == 0:
        result = RANK0
    elif d["upgrade"] and d["upgrade"][0] == i:
        result = BUSY
    else:
        # again before its end: the same zone, three hours from now
        zone = next((k for k, z in enumerate(d["active"]) if z and z[0] == i), zone)
        if d["active"][zone] and d["active"][zone][0] != i:
            zone = next((k for k, z in enumerate(d["active"]) if z is None), -1)
        result = FULL if zone < 0 else pay(g, ACTIVE_VITALITY * rank(g, i), ACTIVE_EMBLEMS * rank(g, i))
    if result == OK:
        d["active"][zone] = [i, time.time() + ACTIVE_S]
        guild.save()
        log(f"guild: {g['name']!r} activates {auras.SPELLS[spell_id(g, i)][3]}")
    s.send(0x8b3, struct.pack("<IIIII", result, g["id"], i, max(zone, 0), ACTIVE_S))
    if result == OK:
        guild.tell(g, E_ACTIVE, n=spell_id(g, i))
        for x in guild.sessions(g):
            refresh(x)


def settle():
    """Upgrades that are over, activations that end (every minute, also with nobody online)."""
    now = time.time()
    for g in list(guild.db()["guilds"].values()):
        d = data(g)
        up, over = d["upgrade"], [z for z in d["active"] if z and z[1] <= now]
        if up and up[1] <= now:
            d["ranks"][str(up[0])] = min(rank(g, up[0]) + 1, MAX_RANK)
            d["upgrade"] = None
        else:
            up = None
        if not up and not over:
            continue
        d["active"] = [None if z in over else z for z in d["active"]]
        guild.save()
        if up:
            guild.tell(g, E_UPGRADED, n=spell_id(g, up[0]))
        for z in over:
            guild.tell(g, E_EXPIRED, n=spell_id(g, z[0]))
        for x in guild.sessions(g):
            refresh(x)


# ---------------------------------------------------------------------- what they do
def active(c):
    """{spell id: end} of the active spells of the character's guild."""
    g, now = guild.of_id(c["id"]), time.time()
    return {spell_id(g, z[0]): z[1] for z in data(g)["active"] if z and z[1] > now} if g else {}


def casts(c):
    """The active spells to cast: in the spell book while they last."""
    return [sp for sp in active(c) if any(sp in SPELLS[i] for i in CASTS)]


def refresh(s):
    """The member gets the buffs of the active spells, and loses the others (also on leaving the guild)."""
    if getattr(s, "hero", None) is None:
        return
    import gs
    import skills
    fight, now = gs.fight(s), time.time()
    on = active(s.hero)
    mine = {x for i, row in enumerate(SPELLS) if i not in CASTS for x in row}
    for sp in [x for x in fight.auras.buffs if x in mine and x not in on]:
        fight.auras.stop_buff(sp)
    for sp, end in on.items():
        if sp in mine:
            fight.auras.start_buff(sp, end - now)
    if getattr(s, "guild_regen", None) is None or s.guild_regen.done():
        s.guild_regen = asyncio.ensure_future(regen(s, fight))
        fight.auras.tasks.append(s.guild_regen)
    had, s.guild_casts = getattr(s, "guild_casts", []), casts(s.hero)
    if had != s.guild_casts:
        s.send(0x246, skills.spell_init(s.hero))


async def regen(s, fight):
    """Mystic Regeneration: part of the life every 10 s, as long as its buff is there."""
    while True:
        await asyncio.sleep(10)
        if getattr(s, "hero", None) is None:
            return
        part = sum(e[9] for sp in fight.auras.active_buffs() if type(sp) is int
                   for e in auras.aura_effects(sp) if e[7] == PERIODIC_PCT)          # the classes' own: classfx.tick
        if part and not fight.dead and fight.hp < fight.max_hp:
            fight.heal(max(1, fight.max_hp * part // 10000))


def taken(buffs):
    """% of the damage taken changed by the active buffs (Tempered Armor: -1..-4)."""
    import itemfx
    return sum(e[9] for sp in buffs if sp != itemfx.CHEESE and type(sp) is int for e in auras.aura_effects(sp) if e[7] == LESS_DAMAGE)


def resilience(buffs):
    """% less damage from players (Star of the Arena)."""
    return sum(e[9] for sp in buffs if sp in SPELLS[5] for e in auras.aura_effects(sp))


def on_cast(fight, spell):
    """The two spells to cast. True: it was one of them (the cooldown is the caller's)."""
    import arena
    i = next((i for i in CASTS if spell in SPELLS[i]), None)
    if i is None:
        return False
    if i == 7:
        if fight.stunned:
            fight.stunned_until = 0.0
            by, sp = fight.stun_icon
            auras.remove(fight.s, fight.hero_guid(), by, sp)
        fight.auras.free()
        return True
    if arena.match_of(fight.s) is None:
        for f in revivable(fight):
            f.revive(0.3)
            arena.close_death(f.s)
            f.power.set(f.power.max * 30 // 100)
            log(f"guild: {fight.hero['name']} revives {f.hero['name']}")
    return True


def revivable(fight):
    import group
    x, _, z = fight.hero["pos"]
    for s in group.mates(fight.s):
        f = getattr(s, "combat", None)
        if s is not fight.s and f is not None and f.dead and s.hero.get("map", 1) == fight.hero.get("map", 1):
            a, _, b = s.hero["pos"]
            if (a - x) ** 2 + (b - z) ** 2 <= REVIVE_RANGE ** 2:
                yield f


HANDLERS = ((0x8ad, on_unlock, 8), (0x8af, on_upgrade, 12), (0x8b2, on_activate, 12))
