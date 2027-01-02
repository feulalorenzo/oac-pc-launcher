"""Combat (client 4.2.5), first version: automatic attack and abilities on the target.

Packets (libGame 4.2.5; the 1.3 number in brackets):
  C->S 0x138 SELECT_TARGET      u64 target, 0 for none: it does not attack, Auto Attack (0x247, ability 5) does
  C->S 0x137 ATTACK_START       u32 0: the client adds it to some touches on a monster; not followed, for the same reason
  C->S 0x139 ATTACK_STOP        u32 0
  C->S 0x247 SPELL_CAST         u32 ability, u64 target (0x243)
  S->C 0x13a..0x143 single handler 0x55534c: u64 attacker, then by kind:
       0x13a MELEE_ATTACK_START u64 target (0x202)
       0x13c RANGED_READY       u64 target, u32 visual: takes the bow in the hands (0x302168)
       0x13d ATTACK_STOP        nothing else (0x204)
       0x13e ATTACK_MELEE_HIT   u64 attacker, u64 victim, u64 victim, u32 kind, u32 damage,
                                u32, u32 (0x206; kind 7 normal, 5 critical, 0 missed)
       0x13f RANGED_SHOOT       u64 target, u32 visual, f32 speed of the arrow: gesture and arrow (0x302464)
       0x140 ATTACK_RANGED_HIT  as 0x13e, without the gesture of the attacker
  S->C 0x93  OBJECT_STATUS      u64 unit (0x20a/0x40a), then vtable+0x2c0 (creature 0x2f1510): u32 level,
                                life, mana, max life, max mana, u32; with life 0 the client makes it die
                                (vtable+0x218: animation die_ground) (0x106)
  S->C 0x9d  REMOVE_OBJECT      u64 object (0x554a20 -> vtable+0x98) (0x10c)
  S->C 0x9e  VALUE_UPDATE       u64 object, u32 number of bits, mask (one u32 every 32 bits), then a u32
                                for each field (0x55b014 -> vtable+0x28 = 0x3055a0; 0x10e). Field 7 is life.
  S->C 0x24a SPELL_START        u64 caster, u32 ability, u32 ms, u32, target (0x246), see castfx.py
  S->C 0x24b SPELL_GO           u64 caster, u32 ability, u32, f32, target, u8 (0x247)
       target (0x33afc0): u32 0, u64 guid, 3f position
"""
import asyncio
import math
import os
import random
import struct
import time

import characters
import auras
import castfx
import chase
import classfx
import defence
import duel
import equipment
import gates
import gearfx
import instances
import lostbosses
import power
import procs
import pvp
import racial
import skills
import spells
import stats
import talents
import world
import worldboss
from common import log

SWING_S = 2.0       # pace of the automatic attack
MELEE_RANGE = 4.0
BOW_RANGE = 25.0    # of the weapon in position 15, for every class; as Split Shot, Rapid Shot...
RANGED_READY, RANGED_SHOOT, MELEE_HIT, RANGED_HIT = 0x13c, 0x13f, 0x13e, 0x140
SHOT_VISUAL = 81    # the client's own number for the plain shot (0x3021b8, 0x302598)
ARROW_SPEED = 30.0  # metres a second, as in the 1.3
SHOT_ECHO_S = 0.5   # how long after a shot the client may answer that it has no target
AIM_S = 0.25        # how often a hero that cannot hit yet (too far, stunned, casting) tries again
# what the client writes (0x3047fc): "Miss", "Dodge", "Parry", "Block"; the damage left goes with a block too
HIT_NORMAL, HIT_CRIT, HIT_BLOCK, HIT_PARRY, HIT_DODGE, HIT_MISS = 7, 5, 4, 2, 1, 0
CORPSE_S, RESPAWN_S = 15, 20
LOOT_TEST = os.environ.get("OAC_LOOT_TEST") == "1"
TEST_DMG = float(os.environ.get("OAC_TEST_DMG", "1"))   # tests: damage multiplier of the hero
MOB_TEST_DMG = float(os.environ.get("OAC_TEST_MOB_DMG", "1"))   # tests: damage multiplier of monsters
TEST_AURA = int(os.environ.get("OAC_TEST_AURA", "0"))   # tests: every cast also applies this spell's auras
TEST_STUN = int(os.environ.get("OAC_TEST_STUN", "0"))   # tests: every monster hit stuns the hero with this spell
CAST_MOVE = 0.5     # a step this long (m) stops the spell being cast
# The client tells where the hero is twice a second, and where it stopped a moment after the button of a skill pressed at the
# end of a run: until then the server believes it further back, and that last step is none
CAST_SETTLE_S = 0.6
TARGET_ALLY = 4                                             # spell_new col 30: an ally (the hero, solo)
FREE_CAST = os.environ.get("OAC_TEST_FREE_CAST") == "1"   # tests: spells cost no rage/mana/energy
if os.environ.get("OAC_TEST_PROC"):                         # tests: chance in % of every talent proc
    procs.TEST_CHANCE = float(os.environ["OAC_TEST_PROC"])


def melee_hit(attacker, victim, dmg, crit=False, kind=None):
    if kind is None:
        kind = HIT_CRIT if crit else HIT_NORMAL
    return struct.pack("<QQQQIIII", attacker, attacker, victim, victim, kind, dmg, 0, 1)


HP, MAXHP = 7, 8


def value_update(guid, fields):
    """fields: {field index: u32 value}"""
    n = max(fields) + 1
    mask = [0] * ((n + 31) // 32)
    for i in fields:
        mask[i // 32] |= 1 << (i % 32)
    d = struct.pack("<QI", guid, n) + struct.pack(f"<{len(mask)}I", *mask)
    return d + b"".join(struct.pack("<I", fields[i] & 0xffffffff) for i in sorted(fields))


def status(cr):
    return struct.pack("<QIIIIII", cr.guid, cr.level, max(cr.hp, 0), 0, cr.max_hp, 0, 0)


def target_struct(guid, pos):
    return struct.pack("<IQ3f", 0, guid, *pos)


# hero fields: 3 level; experience and threshold as in 1.3 (52/53), shifted by one from 32 on
LEVEL, XP, XP_NEXT = 3, 57, 58   # seen on the Attributes page (1.3: 52, 53)
MAX_LEVEL = 75
# experience to the next level: Order & Chaos wiki, "Experience" (levels 1..69); the wiki stops at 70,
# 70..74 are our guess (not found in any source): levels 61..69 grow by a step that rises about 4000 a level
XP_TABLE = [250, 600, 1050, 1600, 2250, 3000, 3850, 4800, 5850, 7000, 8150, 9400, 10750, 12100, 13500,
            14900, 16350, 17800, 19300, 20800, 22250, 23700, 25150, 26600, 27950, 29300, 30650, 31850,
            33050, 34200, 41300, 48700, 56350, 64250, 72450, 80850, 89550, 98500, 107700, 117200, 126900,
            136900, 147150, 157650, 168450, 179450, 190750, 202300, 214100, 226200, 238500, 251100,
            263950, 277050, 290450, 304050, 317950, 332100, 346500, 808000, 883500, 962450, 1044950,
            1131050, 1220850, 1314400, 1411750, 1513000, 1618200]
while len(XP_TABLE) < MAX_LEVEL - 1:
    XP_TABLE.append(2 * XP_TABLE[-1] - XP_TABLE[-2] + 4000)
GRAY_LEVELS = 6        # wiki, Monsters: 6 or more levels below the hero = gray, no experience
HIGHER_XP = 0.05       # more experience for each level the monster is above the hero (our guess)
# training dummies: some have 100000..500000 life, where no blow moves the bar, others fall at the first one. The first
# blow makes the life about this many like it; left alone they are whole again (both our guess)
DUMMY_BLOWS, DUMMY_REST_S = 40, 8.0


def xp_next(level):
    """Experience to go from `level` to the next one (0 at the top level)."""
    return XP_TABLE[level - 1] if 1 <= level < MAX_LEVEL else 0


def kill_xp(hero_level, mob_level, elite=False):
    """Experience of a kill: 50 + 5 x the hero's level, double for elites. It matches the monster tables of
    the wiki (The Great Desert, Sinskaald Rift): 245 at level 39 also from level 43 monsters, 295 at 49,
    320 at 54, 345 at 59 from a level 60 one, elites 500 / 540 / 600 / 640 / 680. Gray monsters give
    nothing (wiki, Monsters). The wiki also says that it depends on the difference of level, without the
    numbers: how much the green ones (3..5 levels below) lose and HIGHER_XP are our guess."""
    diff = mob_level - hero_level
    if diff <= -GRAY_LEVELS:
        return 0
    xp = (50 + 5 * hero_level) * (2 if elite else 1)
    if diff > 0:
        return round(xp * (1 + HIGHER_XP * diff))
    return xp if diff > -3 else xp * (GRAY_LEVELS + diff) // 4


# money lost dying (wiki, Death): nothing up to level 10, then 5 / 15 / 30 / 50 / 80 silver
DEATH_COST = ((10, 0), (20, 500), (30, 1500), (40, 3000), (50, 5000), (999, 8000))


def death_cost(level):
    return next(cost for top, cost in DEATH_COST if level <= top)


REGEN_S, REGEN_PCT, PEACE_S = 3.0, 0.05, 6.0   # out of combat for PEACE_S: +5% life every 3 s
PACK_RANGE = 10.0                                 # mates of a pack this near fight together (our guess)
PACK_STEP, PACK_HEIGHT = 6.0, 4.0                 # dungeon_packs
ANIMAL = 9                                        # creature_proto col 1: rabbits, frogs, snakes
REACH = MELEE_RANGE                               # a monster hits from here, otherwise it comes nearer (chase.py)
CLOSER = 0.5                                      # and between two hits as well, down to chase.STOP and this
UNIT_DIED = 0x507
UNIT_REVIVE = 0x92   # S->C u64 unit -> unit vfunc +0x298 (next to status +0x2c0): guess for 1.3 0x105


_packs = {}


def dungeon_packs(map_id):
    """Spawn id -> number of its pack, on the map of a dungeon ({} elsewhere). In the dungeons monsters stand in groups, and
    many have theirs written in the table (creature_spawns col 34: the leader). Of the others, who stands within PACK_STEP
    of another, step by step, is of the same (our estimate). A boss has only the companions of the table."""
    import dungeon
    if map_id not in dungeon.DUNGEON_MAPS:
        return {}
    map_id = int(map_id)
    if map_id not in _packs:
        rows = [r for r in world.spawns(map_id) if world.hostile(r[1]) and world._proto[r[1]][1] != ANIMAL]
        written = {r[34] for r in rows if r[34]}

        def linked(a, b):
            if {a[34], b[34]} != {0} or a[0] in written or b[0] in written:
                return (a[34] or a[0]) == (b[34] or b[0])
            return max(world._proto[a[1]][3], world._proto[b[1]][3]) < world.BOSS_RANK \
                and (a[3] - b[3]) ** 2 + (a[5] - b[5]) ** 2 <= PACK_STEP ** 2 and abs(a[4] - b[4]) <= PACK_HEIGHT
        left, out = list(rows), {}
        while left:
            todo = [left.pop()]
            n = todo[0][0]
            while todo:
                r = todo.pop()
                out[r[0]] = n
                near = [q for q in left if linked(r, q)]
                left = [q for q in left if q not in near]
                todo += near
        _packs[map_id] = out
    return _packs[map_id]


def pack_mates(creatures, cr):
    """The living monsters of cr's pack near it: in a dungeon dungeon_packs, elsewhere world.Creature.group. Bosses are left out: they start
    their own fight only when somebody hits them."""
    import bosses
    near = [o for o in creatures if o is not cr and o.map == cr.map
            and not (o.dead or o.friendly or o.hp <= 0 or bosses.is_boss(o))]
    pack = dungeon_packs(cr.map)
    if pack:
        return [o for o in near if o.id in pack and pack[o.id] == pack.get(cr.id)]
    return [o for o in near if o.group == cr.group
            and (o.pos[0] - cr.pos[0]) ** 2 + (o.pos[2] - cr.pos[2]) ** 2 <= PACK_RANGE ** 2]


def damage_range(c, m=None, more=0, shot=None):
    """Hit of the hero: our level base + weapon + attack power x swing / 14 (as in WoW: the wiki
    gives what each attribute adds to the attack power, not how it turns into damage). more: attack power added.
    shot: with the attack power of the ranged weapon or of the melee ones (None, the skills: by the mastery)."""
    if shot is None:
        shot = classfx.archer(c)
    lvl = c.get("level", 1)
    lo, hi = 4 + 2 * lvl, 7 + 3 * lvl
    w = equipment.weapon(c)
    if w:
        lo, hi = lo + w[0], hi + w[1]
    a = stats.buffed(c, m)
    ap = a[stats.STR] + a[stats.AGI] if c.get("kind", 1) == 3 else 2 * a[stats.STR]
    ap += a.get(stats.ITEM_AP, 0) + more
    if shot:                                # 2 per agility for a ranger, 1 for the others
        ap = (2 if c.get("kind", 1) == 3 else 1) * a[stats.AGI] + a.get(stats.ITEM_RAP, 0) + more
    bonus = int(ap * SWING_S / 14)
    return lo + bonus, hi + bonus


def stun_secs(spell, most=3.0):
    """How long a monster's stun lasts: its spell's duration (spell_new col 31), at most `most` s."""
    r = talents.SPELLS.get(spell)
    return min(most, max(0.5, (r[31] if r else 1000) / 1000))


class Combat:
    """Also the monsters' side: a monster that is hit fights back (aggro), the hero can die."""

    def __init__(self, s):
        self.s = s
        self.target = 0
        self.task = None
        self.next_swing = 0.0    # when the next automatic hit may fall, also on another target
        self.aggro = {}          # creature guid -> its attack task
        self.bosses = {}         # creature guid -> bosses.Fight
        self.last_hit = 0.0      # when a monster last hit the hero
        self.stunned_until = 0.0  # the hero cannot attack or cast (bosses.py "stun")
        self.regen_task = asyncio.ensure_future(self.regen_loop())
        self.watch_task = asyncio.ensure_future(chase.watch(self))
        self.auras = auras.Auras(s)
        self.auras.spawn(self.auras.worn_loop())
        self.auras.spawn(classfx.loop(self))
        self.auras.spawn(gearfx.footprints(self))
        self.channel_at = 0.0    # when the skill below began
        self.channel = None      # (task, spell, where the hero was, end) of a skill that lasts as long as the hero stands still
        self.cooldowns = spells.Cooldowns(s)
        self.casting = None      # (task, spell, where the hero was) of a spell with a casting time
        self.cast_at = 0.0       # when that began
        self.fell = False        # killed by a fall (falls.py)
        self.rival_hit = -1e9    # when a blow between this hero and another player last fell
        self.power = power.Power(s, lambda: bool(self.aggro) or (self.task is not None and not self.task.done()))

    def close(self):
        for t in [self.task, self.regen_task, self.watch_task, self.casting and self.casting[0], *self.aggro.values()]:
            if t is not None and not t.done():
                t.cancel()
        self.auras.stop()
        self.power.stop()

    # ------------------------------------------------------------------ the hero's life
    def mods(self):
        """Talent and buff modifiers of the hero (talents.mods)."""
        return talents.mods(self.hero, self.auras.active_buffs())

    @property
    def max_hp(self):
        self.last_max = stats.max_hp(self.hero, self.mods())
        return self.last_max

    def on_stats_changed(self):
        """Talents or buffs changed: the life bar (max life) again."""
        self.hero["hp"] = min(self.hp, self.max_hp)
        self.s.send(0x9e, value_update(self.hero_guid(), {HP: self.hero["hp"], MAXHP: self.max_hp,
                                                          **power.fields(self.hero)}), quiet=True)
        self.s.send(0x93, self.hero_status(), quiet=True)

    @property
    def hp(self):
        return self.hero.setdefault("hp", self.max_hp)

    @property
    def dead(self):
        return self.hp <= 0

    def hero_status(self):
        c = self.hero
        # the hero's own version (0x2ca118) reads the experience and its threshold too: with zeros there the yellow
        # bar went empty at every change of life
        lvl = c.get("level", 1)
        return struct.pack("<QIIIIIII", self.hero_guid(), lvl, max(self.hp, 0), c.get("mp", 0), self.max_hp,
                           power.max_of(c), c.get("xp", 0), xp_next(lvl))

    def set_hp(self, hp):
        self.hero["hp"] = max(0, min(int(hp), self.max_hp))
        self.s.send(0x9e, value_update(self.hero_guid(), {HP: self.hero["hp"]}), quiet=True)
        self.s.send(0x93, self.hero_status(), quiet=True)

    def heal(self, amount):
        if self.dead:
            return 0
        import gearfx
        before = self.hp
        amount = gearfx.cursed(self, talents.apply(amount, self.mods(), "healing"), gearfx.HEALING)
        self.set_hp(self.hp + max(0, int(amount)))
        return self.hp - before

    def count_healing(self, amount, to=None):
        """Life given back by the hero's spells (to: the Combat of who got it): a column of the arena's results."""
        import arena
        m = arena.match_of(self.s)
        if m is not None and amount:
            m.count(self.s, healing=amount, healed=(to or self).s)

    async def regen_loop(self):
        """The "health regeneration per 8 sec" of gear and buffs counts in a fight too (our guess)."""
        rest = 0.0
        try:
            while True:
                await asyncio.sleep(REGEN_S)
                if getattr(self.s, "hero", None) is None or self.dead or self.hp >= self.max_hp:
                    continue
                peace = time.monotonic() - self.last_hit >= PEACE_S and not self.aggro
                part = REGEN_S / stats.REGEN_PERIOD
                own = max(1, int(self.max_hp * REGEN_PCT)) / part if peace else 0
                rest += stats.regen(self.hero, self.mods(), "hp_regen", own) * part
                if rest >= 1:
                    self.heal(int(rest))
                    rest %= 1
        except asyncio.CancelledError:
            return

    @property
    def fighting(self):
        """Is the hero in combat? While a monster is after it, in a duel, and PEACE_S after a blow between players."""
        d = duel.of(self.s)
        return bool(self.aggro) or d is not None and d.accepted or time.monotonic() - self.rival_hit < PEACE_S

    def shaken(self):
        """A blow reached the hero: it may fall from its mount (mounts.py)."""
        if getattr(self.s, "mounts", None):
            self.s.mounts.on_hit()

    def provoke(self, cr, pack=True):
        """cr runs to the hero and fights until one of them dies (or the hero gets away), and its pack with it."""
        if isinstance(cr, pvp.Rival):
            return
        if cr.friendly or cr.returning or cr.guid in self.aggro or self.dead or classfx.hidden(self):
            return
        if cr.dummy:
            return                      # a training dummy stays there and takes the blows
        foe = getattr(cr, "foe", None)
        if foe is not None and foe is not self and cr.guid in foe.aggro and not foe.dead:
            cr.hunters.add(self)      # it is busy with another player: this one is next
            return
        cr.foe = self
        cr.hunters = getattr(cr, "hunters", set()) - {self}
        self.aggro[cr.guid] = asyncio.ensure_future(self.monster_loop(cr))
        if getattr(self.s, "mounts", None):
            self.s.mounts.cancel_cast("a fight began")
        if pack:
            for mate in pack_mates(list(getattr(self.s, "creatures", {}).values()), cr):
                self.provoke(mate, pack=False)

    async def monster_loop(self, cr):
        import bosses
        import gearfx
        boss = None
        try:
            self.s.send(0x13a, struct.pack("<QQ", cr.guid, self.hero_guid()))
            swing = time.monotonic() + max(cr.attack_ms, 800) / 1000
            if bosses.is_boss(cr):
                boss = self.bosses[cr.guid] = bosses.Fight(self, cr)
                boss.start()
            while not cr.dead and cr.hp > 0 and not self.dead:
                now = time.monotonic()
                if getattr(cr, "disabled_until", 0) > now or gearfx.unseen(self):       # stunned / asleep / feared (auras.py)
                    await asyncio.sleep(0.2)
                elif not self.in_range(cr, REACH):
                    if not await chase.step(self, cr):
                        break
                elif now < swing:
                    if chase.flat(cr.pos, self.hero["pos"]) > chase.STOP + CLOSER:      # it hits from here, but comes on
                        if not await chase.step(self, cr):
                            break
                    else:
                        await asyncio.sleep(min(0.2, swing - now))
                else:
                    if classfx.charmed(cr) is not None:
                        classfx.turncoat(cr)
                    elif boss is None or classfx.silenced(cr) or not await boss.turn():
                        if self.in_range(cr, REACH) and not self.dead and cr.hp > 0:
                            self.monster_hit(cr)
                    swing = time.monotonic() + max(cr.attack_ms, 800) / 1000 * classfx.pace(cr)
            if not cr.dead:
                self.s.send(0x13d, struct.pack("<Q", cr.guid))
        except asyncio.CancelledError:
            pass
        finally:
            self.aggro.pop(cr.guid, None)
            heir = self.next_foe(cr)
            if boss is not None and self.bosses.pop(cr.guid, None) is boss:
                if cr.dead or cr.hp <= 0:
                    boss.on_death()
                else:
                    if self.dead:
                        boss.on_hero_died()
                    boss.reset()
            if heir is not None:
                heir.provoke(cr, pack=False)
            else:
                chase.go_home(cr)

    def next_foe(self, cr):
        """The monster's hero died or left: another player who hit it and is still near, or None."""
        if getattr(cr, "foe", None) is not self:
            return None
        cr.foe = None
        hunters, cr.hunters = cr.hunters, set()
        if cr.dead or cr.hp <= 0:
            return None
        import players
        near = [h for h in hunters if h is not self and getattr(h.s, "combat", None) is h and players.in_world(h.s)
                and h.creature(cr.guid) is cr and not h.dead and h.in_range(cr, 30.0)]
        if not near:
            return None
        cr.hunters = set(near[1:])
        return near[0]

    def monster_hit(self, cr):
        import itemfx
        if random.random() * 100 < classfx.blind(cr):
            self.s.send(0x13e, melee_hit(cr.guid, self.hero_guid(), 0, kind=HIT_MISS), quiet=True)
            log(f"GS {cr.guid:#x} misses the hero")
            return
        lo, hi = cr.dmg
        dmg = itemfx.dealt(cr, random.randint(min(lo, hi), max(lo, hi))) * classfx.weak(cr)
        dmg = max(1, int(dmg * MOB_TEST_DMG) - self.armor() // 10)
        kind = self.avoid()
        if kind is not None:
            self.s.send(0x13e, melee_hit(cr.guid, self.hero_guid(), 0, kind=kind), quiet=True)
            log(f"GS the hero {({HIT_PARRY: 'parries', HIT_DODGE: 'dodges'}).get(kind, 'is missed by')} {cr.guid:#x}")
            if kind != HIT_MISS:
                procs.fire(self, procs.PARRIED if kind == HIT_PARRY else procs.DODGED, cr)
            return
        blocked = self.block()
        dmg = max(0, dmg - blocked)
        crit = not blocked and random.random() < 0.05
        if crit:
            dmg = int(dmg * stats.CRIT_MULT)
        dmg = min(self.auras.absorb(dmg, by=cr), self.hp)
        self.last_hit = time.monotonic()
        self.s.send(0x13e, melee_hit(cr.guid, self.hero_guid(), dmg, crit, HIT_BLOCK if blocked else None), quiet=True)
        self.power.on_hit_taken()
        self.set_hp(self.hp - dmg)
        if dmg:
            self.shaken()
        shown = f"{dmg}, blocked up to {blocked}" if blocked else dmg
        log(f"GS {cr.guid:#x} hits the hero: {shown} (life {self.hp}/{self.max_hp})")
        if self.dead:
            self.hero_died(cr)
        else:
            if TEST_STUN:
                self.stun(TEST_STUN, cr, stun_secs(TEST_STUN))
            procs.fire(self, (procs.CRIT_TAKEN if crit else procs.MELEE_TAKEN) | procs.DAMAGE_TAKEN
                       | (procs.BLOCKED if blocked else 0), cr)
            itemfx.on_hurt(self, cr)
            defence.reflect(self, cr)

    @property
    def stunned(self):
        return self.stunned_until > time.monotonic()

    def stun(self, spell, by, secs):
        """A monster's spell stuns the hero: the icon of its aura (from the monster), no attacks
        or spells from the hero until it ends; talents that need a stun (procs.py) can trigger."""
        if self.dead:
            return
        end = time.monotonic() + secs
        if end <= self.stunned_until:
            return
        self.stunned_until = end
        self.interrupt("stunned")
        self.stun_icon = (by.guid, spell)
        g = self.hero_guid()
        auras.add(self.s, g, by.guid, spell, secs * 1000)
        log(f"GS the hero is stunned for {secs:.1f} s ({spell})")

        async def wake():
            await asyncio.sleep(secs)
            auras.remove(self.s, g, by.guid, spell)
        self.auras.spawn(wake())

    def hero_died(self, killer=None):
        log("GS the hero is dead" + (f" (killed by {killer.guid:#x})" if killer else ""))
        lost = min(death_cost(self.hero.get("level", 1)), self.hero.get("money", 0))
        if lost:
            import loot
            loot.give_money(self.s, -lost)
            log(f"GS death: {lost} copper lost")
        self.say_died(killer.guid if killer else 0, lost)
        self.fall()

    def say_died(self, killer, lost=0, slain=False):
        """S->C 0x507 (0x55e60c): u64 unit, 3 float position, u64 killer, u32 money lost, u8, u8 (both 1: "SLAIN!" for the
        killer, "BEATEN" for the unit), u32 s. The "You are dead!" window has the killer's name and the money from here."""
        self.s.send(UNIT_DIED, struct.pack("<Q3fQIBBI", self.hero_guid(), *self.hero["pos"], killer, lost, slain, slain, 0))

    def fall(self):
        """The hero is on the ground: its attack and the monsters' ones stop."""
        import itemfx
        self.interrupt("the hero is dead")
        duel.leave(self.s)
        self.stop_auto()
        if getattr(self.s, "mounts", None):
            self.s.mounts.dismount("dead")
        for t in list(self.aggro.values()):
            t.cancel()
        classfx.clear(self, 60)
        itemfx.on_fall(self)

    def revive(self, part=1.0):
        """Stands the hero up again with part of the life."""
        import teleport
        if teleport.lift(self.s, lambda: self.revive(part)):
            return
        self.fell = False
        self.hero["hp"] = max(1, int(self.max_hp * part))
        self.s.send(UNIT_REVIVE, struct.pack("<Q", self.hero_guid()))
        self.set_hp(self.hero["hp"])
        self.power.reset()
        log(f"GS the hero comes back to life ({self.hp}/{self.max_hp})")

    @property
    def hero(self):
        return self.s.hero

    def hero_guid(self):
        return self.s.hero_guid

    def creature(self, guid):
        """The unit the hero can hit: a creature, or a rival in the arena (pvp.py)."""
        return getattr(self.s, "creatures", {}).get(guid) or pvp.target(self.s, guid)

    def foes(self):
        """Everything around that the hero can hit."""
        import arena
        if arena.match_of(self.s) is not None:
            return [r for r in pvp.enemies(self.s) if not r.dead and not classfx.hidden(r.f)]
        return [cr for cr in getattr(self.s, "creatures", {}).values() if not (cr.friendly or cr.dead or cr.hp <= 0)] \
            + [r for r in pvp.enemies(self.s) if not r.dead and not classfx.hidden(r.f)]

    def in_range(self, cr, rng=MELEE_RANGE):
        x, _, z = self.hero["pos"]
        cx, _, cz = cr.pos
        return (x - cx) ** 2 + (z - cz) ** 2 <= rng * rng

    def armor(self):
        import gearfx
        return max(0, int(gearfx.cursed(self, talents.apply(equipment.armor(self.hero), self.mods(), "armor"), gearfx.ARMOR)))

    def damage(self, cr=None, shot=None):
        """A normal hit (on cr: with the attack power against its kind). shot: with the ranged weapon or the melee
        one (None, the skills: by the mastery)."""
        if shot is None:
            shot = classfx.archer(self.hero)
        m = self.mods()
        more = defence.against(self.hero, cr, defence.AP_AGAINST)
        lo, hi = damage_range(self.hero, m, more, shot)
        bow = spells.weapon_at(self.hero, 15) if shot else None
        if bow is not None:
            lo, hi = (v + int(more * SWING_S / 14) for v in spells.combat_range(self.hero, m, bow, shot))
        return talents.apply(talents.apply(random.randint(lo, hi), m, "attack"), m,
                             "ranged_damage" if shot else "damage")

    def crit_chance(self):
        return stats.crit_pct(self.hero, self.mods()) / 100

    def avoid(self):
        """The hero dodges (HIT_DODGE) or parries (HIT_PARRY) an attack, it misses (HIT_MISS), or none of them (None)."""
        m = self.mods()
        if random.random() * 100 < defence.missed_pct(self.hero):
            return HIT_MISS
        roll, dodge = random.random() * 100, stats.dodge_pct(self.hero, m)
        return HIT_DODGE if roll < dodge else HIT_PARRY if roll < dodge + stats.parry_pct(self.hero, m) else None

    def block(self):
        """Damage that the hero's shield stops of an attack, 0 if it does not block."""
        m = self.mods()
        return stats.block_value(self.hero, m) if random.random() * 100 < stats.block_pct(self.hero, m) else 0

    def swing(self, shot=False):
        """Seconds between two hits, with the haste levels of gear and buffs."""
        return SWING_S * 100 / max(20, 100 + stats.haste_pct(self.hero, self.mods()) + classfx.haste(self, shot))

    def misses(self, cr, magic=False, shot=False):
        """The hero's hit on cr misses: 5%, less with the hit levels (stats.miss_pct)."""
        if random.random() * 100 >= stats.miss_pct(self.hero, self.mods(), magic):
            return False
        self.s.send(RANGED_HIT if shot else MELEE_HIT, melee_hit(self.hero_guid(), cr.guid, 0, kind=HIT_MISS), quiet=True)
        log(f"GS the hero misses {cr.guid:#x}")
        self.provoke(cr)
        return True

    # ------------------------------------------------------------------ automatic attack
    def aim(self, cr):
        """The weapon of the next automatic hit on cr, by the distance: False the one in the hands, True the ranged one
        (every class that wears one), None when cr is too far. With nothing in the main hand the ranged one is used
        from near too. Who is hidden does not shoot: a touch on a far monster would give it away."""
        bow = spells.weapon_at(self.hero, 15) is not None and not classfx.hidden(self)
        if self.in_range(cr):
            return bow and equipment.weapon(self.hero) is None
        return True if bow and self.in_range(cr, BOW_RANGE) else None

    was_full = False    # was the resource full when the last class skill left
    drawn = None        # guid of the target the ranged weapon is out for
    shot_at = -1e9      # when the last automatic shot left

    def draw(self, cr, shot):
        """Shows the weapon of the next automatic hit in the hands, and the shot if it is one."""
        me = self.hero_guid()
        if shot:
            if self.drawn != cr.guid:
                self.drawn = cr.guid
                self.s.send(RANGED_READY, struct.pack("<QQI", me, cr.guid, SHOT_VISUAL))
            self.shot_at = time.monotonic()
            self.s.send(RANGED_SHOOT, struct.pack("<QQIf", me, cr.guid, SHOT_VISUAL, ARROW_SPEED), quiet=True)
        elif self.drawn is not None:
            self.drawn = None
            self.s.send(0x13d, struct.pack("<Q", me))       # the only way out of the ranged stance
            self.s.send(0x13a, struct.pack("<QQ", me, cr.guid))

    def select(self, guid):
        """Another target: the automatic attack on the one before ends, and none starts."""
        if guid != self.target:
            if self.task is not None and not self.task.done():
                self.stop_auto()
            self.target = guid

    def deselect(self):
        """C->S 0x138 with 0: the player has no target any more. The client also says so by itself, and keeps its target,
        when it gets a shot that it would not have made (not facing the target, something between: 0x3024dc)."""
        # shortcut: a real one in that half second is lost; tell them apart if players notice
        if time.monotonic() - self.shot_at > SHOT_ECHO_S:
            self.select(0)

    def start_auto(self, guid):
        cr = self.creature(guid)
        if cr is None or cr.hp <= 0 or self.dead or isinstance(cr, pvp.Rival) and classfx.hidden(cr.f):
            return
        self.target = guid
        self.s.send(0x13a, struct.pack("<QQ", self.hero_guid(), guid))
        if self.task is None or self.task.done():
            self.task = asyncio.ensure_future(self.auto_loop())

    def stop_auto(self):
        if self.task and not self.task.done():
            self.task.cancel()
        self.task = None
        self.drawn = None
        self.s.send(0x13d, struct.pack("<Q", self.hero_guid()))

    async def auto_loop(self):
        try:
            while True:
                cr = self.creature(self.target)
                if cr is None or cr.hp <= 0:
                    break
                wait = self.next_swing - time.monotonic()
                if wait > 0:
                    await asyncio.sleep(wait)
                    continue
                shot = self.aim(cr)
                if shot is None or self.stunned or self.casting is not None:
                    await asyncio.sleep(AIM_S)
                    continue
                self.next_swing = time.monotonic() + self.swing(shot)
                self.draw(cr, shot)
                if shot:
                    self.auras.spawn(self.arrow(cr))
                else:
                    self.blow(cr, False)
        except asyncio.CancelledError:
            return
        self.task = None

    async def arrow(self, cr):
        """An automatic shot hits when its arrow arrives, whatever the hero does meanwhile."""
        await asyncio.sleep(math.dist(self.hero["pos"], cr.pos) / ARROW_SPEED)
        cr = self.creature(cr.guid)
        if cr is not None and cr.hp > 0:
            self.blow(cr, True)

    def blow(self, cr, shot):
        """An automatic hit falls on cr."""
        rival = isinstance(cr, pvp.Rival)
        kind = cr.f.avoid() if rival else None
        if kind is not None:
            self.s.send(RANGED_HIT if shot else MELEE_HIT, melee_hit(self.hero_guid(), cr.guid, 0, kind=kind), quiet=True)
            return
        if self.misses(cr, shot=shot):
            return
        blocked = cr.f.block() if rival else 0
        crit = not blocked and random.random() < self.crit_chance()
        self.hit(cr, int(self.damage(cr, shot) * (stats.CRIT_MULT if crit else 1)), crit, blocked=blocked, shot=shot)
        done = 0
        if not shot or classfx.archer(self.hero):
            done = procs.MELEE_CRIT if crit else procs.MELEE_NORMAL
        if shot:
            done |= procs.RANGED_CRIT if crit else procs.RANGED_NORMAL
        procs.fire(self, done, cr)

    def hit(self, cr, dmg, crit=False, magic=False, blocked=0, spell=None, dot=False, shot=False):
        """magic: the school of a spell (1 fire .. 6 shadow), or True for one without a school; spell: the class skill
        that does it; dot: not a blow (an aura, a reflection); shot: of the automatic attack with the ranged weapon."""
        import bosses
        import itemfx
        dmg = classfx.received(self, cr, dmg, magic, spell)
        if isinstance(cr, pvp.Rival):
            pvp.hit(self, cr, int(dmg * TEST_DMG), crit, magic, blocked, dot, shot)
            classfx.after_hit(self, cr, dot)
            return
        if cr.returning:
            return                      # it is going back to its place: nobody can hurt it
        dmg = defence.creature_resisted(cr, int(dmg * TEST_DMG), magic, self.hero.get("level", 1))
        if not magic:
            import gearfx
            dmg = gearfx.bare(cr, dmg)
        dmg = bosses.guarded(cr, itemfx.taken(cr, itemfx.dealt(self, dmg)))
        if cr.dummy:
            self.dummy_hit(cr, dmg)
        dmg = min(dmg, cr.hp)
        cr.hp -= dmg
        cr.tapped = self
        self.s.send(RANGED_HIT if shot else MELEE_HIT, melee_hit(self.hero_guid(), cr.guid, dmg, crit))
        if not dot:
            self.power.on_hit_dealt()
        self.s.send(0x93, status(cr))
        log(f"GS hit on {cr.guid:#x}: {dmg} (life {cr.hp}/{cr.max_hp})")
        if cr.hp <= 0:
            self.kill(cr)
        else:
            self.provoke(cr)
            classfx.after_hit(self, cr, dot)

    def dummy_hit(self, cr, dmg):
        if cr.hp == cr.max_hp and dmg > 0:
            life = max(dmg, 5) * DUMMY_BLOWS
            cr.hp = cr.max_hp = min(cr.max_hp, life) if cr.entry in world.QUEST_DUMMIES else life
        if cr.rest is not None:
            cr.rest.cancel()

        def whole():
            cr.rest = None
            if not cr.dead:
                cr.hp = cr.max_hp = cr.full_hp
                self.s.send(0x93, status(cr))
        cr.rest = asyncio.get_running_loop().call_later(DUMMY_REST_S, whole)

    def kill(self, cr):
        log(f"GS creature {cr.guid:#x} dead")
        cr.dead = True
        classfx.clear(cr)
        if self.target == cr.guid:
            self.stop_auto()
        import achievements
        import bosses
        import currency
        import daily
        import exhaustion
        import group
        import gs
        import loot
        import quests
        import tournament
        team = group.sharing(self.s, cr)         # the hero and the group members around
        if bosses.is_boss(cr):
            for x in team:
                tournament.on_boss_killed(x, cr)
                daily.on_boss_killed(x, cr)
                exhaustion.on_boss_killed(x, cr)
        gates.on_kill(cr)
        stay = loot.on_kill(team, cr, LOOT_TEST)
        asyncio.ensure_future(self.corpse(cr, stay or CORPSE_S))
        for x in team:
            gs.fight(x).share_kill(cr, group.XP_PART[len(team)])
            quests.on_kill(x, cr)
            achievements.on_kill(x, cr)
            currency.on_kill(x)

    def share_kill(self, cr, part=1.0):
        if cr.dummy:
            return                      # training is no fight: no experience (our guess)
        xp = kill_xp(self.hero.get("level", 1), cr.level, getattr(cr, "rank", 0) >= 1)
        xp = talents.apply(xp, talents.mods(self.hero, self.auras.active_buffs()), "kill_xp")
        self.give_xp(round(xp * part))

    async def corpse(self, cr, stay=CORPSE_S):
        """The corpse stays for `stay` seconds, then disappears; then the monster comes back (world.respawn_s), but not in
        a dungeon: who is dead there stays dead until its run ends (instances.py)."""
        try:
            await asyncio.sleep(stay)
            import players
            players.gone(cr)
            if getattr(cr, "temp", False):
                return                      # wild mount: wildmounts.py brings a new one
            after = lostbosses.on_gone(cr)      # bosses that come one at a time
            if after is not None and not after.dead:
                players.appear(after)
            if instances.run_of(cr.map) and not cr.friendly:
                return
            await worldboss.wait(cr, world.respawn_s(cr, RESPAWN_S))
            if cr.dummy:
                cr.max_hp = cr.full_hp
            cr.hp, cr.dead = cr.max_hp, False
            cr.pos, cr.tapped = cr.home, None
            if not lostbosses.waiting(cr.id, cr.legend, cr.map):
                players.appear(cr)
            log(f"GS creature {cr.guid:#x} is back")
        except Exception as e:  # noqa: BLE001
            log(f"GS respawn error: {e!r}")

    def give_xp(self, amount):
        c = self.hero
        known = skills.known(c)
        lvl, xp = c.get("level", 1), c.get("xp", 0) + amount
        up, was = False, lvl
        while lvl < MAX_LEVEL and xp >= xp_next(lvl):
            xp -= xp_next(lvl)
            lvl += 1
            up = True
        c["level"], c["xp"] = lvl, xp
        characters.update(c["id"], level=lvl, xp=xp)
        self.s.send(0x9e, value_update(self.hero_guid(), {LEVEL: lvl, XP: xp, XP_NEXT: xp_next(lvl)}))
        if up:
            self.hero["hp"] = self.max_hp            # a new level fills the life bar
            self.on_stats_changed()
            self.power.on_level()
            if skills.known(c) != known:             # new skills, or new ranks
                self.s.send(0x246, skills.spell_init(c))
            import events
            events.add(self.s, events.LEVEL_UP, lvl - was)
        log(f"GS experience +{amount}: level {lvl}, {xp}/{xp_next(lvl)}" + (" - LEVEL UP" if up else ""))

    # ---------------------------------------------------------------- abilities
    def nearest_enemy(self, rng=8.0):
        best, bd = None, rng * rng
        x, _, z = self.hero["pos"]
        for cr in self.foes():
            d = (cr.pos[0] - x) ** 2 + (cr.pos[2] - z) ** 2
            if d < bd:
                best, bd = cr, d
        return best

    def ally(self, guid, spell):
        """The fight of the living group (or arena team) member with this guid, if the spell reaches it."""
        import gs
        for s in pvp.allies(self.s):
            if s is self.s or s.hero_guid != guid or not getattr(s, "visible", False):
                continue
            p, q = s.hero["pos"], self.hero["pos"]
            far = spells.spell_range(spell) + 1.5
            f = gs.fight(s)
            if not f.dead and s.hero.get("map", 1) == self.hero.get("map", 1) \
                    and (p[0] - q[0]) ** 2 + (p[2] - q[2]) ** 2 <= far * far:
                return f
        return None

    def refuse(self, spell, reason, why):
        """The cast does not start: the client shows the reason."""
        castfx.failed(self.s, spell, reason)
        log(f"GS {spell}: {why}")

    def cast(self, spell, guid):
        import itemfx
        if self.dead:
            return
        if spell == skills.AUTO_ATTACK:
            cr = self.creature(guid) or self.creature(self.target)
            if cr is not None and not getattr(cr, "friendly", False):
                self.start_auto(cr.guid)
            return
        import guildspells
        if self.stunned and spell not in guildspells.SPELLS[7]:       # Saintly Purification ends the stun
            self.refuse(spell, castfx.CANNOT_USE, "the hero is stunned")
            return
        if itemfx.silenced(self):
            self.refuse(spell, castfx.CANNOT_USE, "the hero is silenced")
            return
        if self.casting is not None:
            self.refuse(spell, castfx.NOT_READY, "another spell is being cast")
            return
        ours = skills.of_class(spell)
        if ours:
            spell = classfx.button(self, spell)
        row = talents.SPELLS.get(spell)
        import gearfx
        if gearfx.is_ability(spell) and spell not in gearfx.abilities(self.hero):
            self.refuse(spell, castfx.WRONG_WEAPON, "the pieces of its set are not worn")
            return
        if row is not None and not equipment.meets(self.hero, row):
            self.refuse(spell, castfx.WRONG_WEAPON, "needs an item that is not worn")
            return
        ready, left = self.cooldowns.ready(self.hero, spell)
        if not ready and not FREE_CAST:
            self.refuse(spell, castfx.NOT_READY, f"cooldown, {left:.1f} s left")
            return
        if not self.can_pay(spell):
            return
        cr = self.enemy_for(row, guid)
        if row is not None and row[30] in (spells.TARGET_ENEMY, *((8,) if ours else ())) and not self.in_reach(spell, cr):
            return
        why = classfx.refused(self, spell, guid, cr) if ours and not FREE_CAST else ""
        if why:
            self.refuse(spell, castfx.CANNOT_USE, why)
            return
        if self.channel is not None:
            classfx.stop_channel(self, "another spell")
        ms = spells.cast_ms(self.hero, self.mods(), spell) if row is not None else 0
        self.cooldowns.start_global(spell)
        if ms <= 0:
            self.launch(spell, guid)
            return
        on = target_struct(cr.guid, cr.pos) if cr else target_struct(self.hero_guid(), tuple(self.hero["pos"]))
        castfx.start(self.s, self.hero_guid(), spell, ms, on)
        self.cast_at = time.monotonic()
        self.casting = (asyncio.ensure_future(self.cast_later(spell, cr.guid if cr else guid, ms)), spell,
                        tuple(self.hero["pos"]))
        log(f"GS {spell}: casting for {ms / 1000:.1f} s")

    def work(self, spell, ob, then):
        """A touch on a ground object: its cast bar ("Gather Normal", 2 s), then then(). Moving stops it."""
        if self.dead or self.stunned:
            self.refuse(spell, castfx.CANNOT_USE, "the hero cannot use it now")
            return
        if self.casting is not None:
            self.refuse(spell, castfx.NOT_READY, "another spell is being cast")
            return
        ms = int(castfx.SPELLS[spell][castfx.C_CAST] or 0) if spell in castfx.SPELLS else 0
        if spell == racial.MINING:
            ms = int(ms * racial.time(self.hero, racial.MINERALS))
        on = target_struct(ob.guid, ob.pos)
        castfx.start(self.s, self.hero_guid(), spell, ms, on)
        self.cast_at = time.monotonic()
        self.casting = asyncio.ensure_future(self.work_later(spell, on, ms, then)), spell, tuple(self.hero["pos"])

    async def work_later(self, spell, on, ms, then):
        try:
            await asyncio.sleep(ms / 1000)
        except asyncio.CancelledError:
            return
        self.casting = None
        castfx.go(self.s, self.hero_guid(), spell, on)
        if not self.dead:
            then()

    async def cast_later(self, spell, guid, ms):
        """The end of the cast bar: the spell leaves, if the hero can still pay it and reach the target."""
        try:
            await asyncio.sleep(ms / 1000)
        except asyncio.CancelledError:
            return
        self.casting = None
        if self.dead or not self.can_pay(spell):
            return
        row = talents.SPELLS[spell]
        if row[30] == spells.TARGET_ENEMY and not self.in_reach(spell, self.enemy_for(row, guid), slack=5.0):
            castfx.stop(self.s, self.hero_guid(), spell)
            return
        self.launch(spell, guid, slack=5.0)

    def in_reach(self, spell, cr, slack=0.0):
        """An attack needs a target near enough: if not, the client says why and it is False. slack: the
        monster may have walked a little during the cast."""
        if cr is None:
            self.refuse(spell, castfx.NEED_TARGET, "no target")
        elif not self.in_range(cr, spells.spell_range(spell) + 1.5 + slack):
            self.refuse(spell, castfx.TOO_FAR, f"target out of range ({spells.spell_range(spell):.0f} m)")
        else:
            return True
        return False

    def enemy_for(self, row, guid):
        """The monster (or rival) an attack spell is for, None for the spells on allies or without a target."""
        if row is None or row[30] == TARGET_ALLY or auras.self_buff(row[0]):
            return None
        cr = self.creature(guid or self.target)
        if (cr is None or cr.dead) and row[30] == spells.TARGET_ENEMY:
            cr = self.nearest_enemy(spells.spell_range(row[0])) if not guid else None
        if isinstance(cr, pvp.Rival) and classfx.hidden(cr.f):
            return None
        return cr if cr is not None and not cr.dead and not getattr(cr, "friendly", False) else None

    def can_pay(self, spell):
        if FREE_CAST or self.power.can_pay(spell, self.hero):
            return True
        kind, amount = power.cost(spell, self.hero)
        why = {power.MANA: castfx.NO_MANA, power.RAGE: castfx.NO_MORALE, power.ENERGY: castfx.NO_VIGOR}.get(kind, castfx.NO_POWER)
        castfx.stop(self.s, self.hero_guid(), spell)
        self.refuse(spell, why, f"not enough {power.NAMES.get(kind)} ({self.power.flame if kind == power.FLAME else self.power.cur}/{amount})")
        return False

    def interrupt(self, why):
        """The spell being cast stops: the hero moved, fell, was stunned."""
        if self.channel is not None:
            classfx.stop_channel(self, why)
        if self.casting is None:
            return
        task, spell, _ = self.casting
        self.casting = None
        task.cancel()
        castfx.stop(self.s, self.hero_guid(), spell)
        self.refuse(spell, castfx.INTERRUPTED, f"cast interrupted ({why})")

    def on_move(self):
        classfx.on_move(self)
        if self.casting is not None and time.monotonic() - self.cast_at < CAST_SETTLE_S:
            self.casting = (*self.casting[:2], tuple(self.hero["pos"]))
        elif self.casting is not None:
            (x, _, z), (a, _, b) = self.hero["pos"], self.casting[2]
            if (x - a) ** 2 + (z - b) ** 2 > CAST_MOVE ** 2:
                self.interrupt("the hero moved")

    def flight(self, spell, cr):
        """Seconds the projectile of a spell takes to reach cr, 0 without one or when it is not worth waiting."""
        v = castfx.speed(spell) if castfx.visual(spell) else 0
        secs = math.dist(self.hero["pos"], classfx.where(cr)) / v if v > 0 else 0
        return secs if secs >= 0.1 else 0

    def launch(self, spell, guid, slack=0.0):
        """The spell takes effect."""
        import guildspells
        cr = self.creature(guid or self.target)
        row = talents.SPELLS.get(spell)
        if skills.of_class(spell):
            self.was_full = self.power.cur >= self.power.max
            if not FREE_CAST and spell not in classfx.SPENDS:
                self.power.pay(spell, self.hero)
            self.cooldowns.start(self.hero, classfx.cools(classfx.stand_in(self, spell)), spell)
            if row[30] in (spells.TARGET_ENEMY, 8):
                cr = self.enemy_for(row, guid)
            elif cr is None or cr.dead or getattr(cr, "friendly", False) or cr.hp <= 0:
                cr = None
            classfx.launch(self, spell, guid, cr)
            return
        if cr is None or cr.dead:
            cr = self.nearest_enemy()     # no target: the nearest monster (as the client's auto target)
        if not FREE_CAST:
            self.power.pay(spell, self.hero)
        self.cooldowns.start(self.hero, spell)
        level = self.hero.get("level", 1)
        import gearfx
        if gearfx.launch(self, spell, guid):
            return
        if guildspells.on_cast(self, spell):
            castfx.go(self.s, self.hero_guid(), spell, target_struct(self.hero_guid(), tuple(self.hero["pos"])),
                      [self.hero_guid()])
            return
        if auras.self_buff(spell) or (row is not None and row[30] == TARGET_ALLY):
            # e.g. Battle Cry, Bottomless Void: on the hero, or on the group member it was cast on
            ally = self.ally(guid or getattr(self.s, "target", 0), spell) if row is not None and row[30] == TARGET_ALLY else None
            on = ally or self
            castfx.go(self.s, self.hero_guid(), spell, target_struct(on.hero_guid(), tuple(on.hero["pos"])),
                      [on.hero_guid()])
            if row is not None:
                spells.Cast(self, spell, ally=ally).run(None)          # heals, resource
            reached = [on]
            for e in auras.aura_effects(spell):
                reached += [f for f in spells.friends_hit(self, e, ally) if f not in reached]
            for f in reached:
                f.auras.apply(spell, None, level)
            procs.fire(self, procs.SPELL_CAST, None, spell)
            return
        tgt = target_struct(cr.guid, cr.pos) if cr else target_struct(self.hero_guid(), tuple(self.hero["pos"]))
        reached = cr is not None and cr.hp > 0 and self.in_range(cr, spells.spell_range(spell) + 1.5 + slack)
        castfx.go(self.s, self.hero_guid(), spell, tgt, [cr.guid] if reached else [])
        spell = TEST_AURA or spell
        if row is None:
            return
        if cr is not None and cr.hp > 0:
            self.target = cr.guid
            if reached:
                act = spells.Cast(self, spell, can_miss=True)
                hit = procs.SPELL_HIT
                act.run(cr)
                missed = act.missed.get(cr.guid, False)
                hit &= ~(procs.SPELL_NORMAL if act.crit else procs.SPELL_CRIT)
                self.auras.apply(spell, cr if cr.hp > 0 and not missed else None, level)
                procs.fire(self, procs.SPELL_CAST | (0 if missed else hit), cr, spell)
            else:
                log(f"GS {spell}: target out of range ({spells.spell_range(spell):.0f} m)")
                procs.fire(self, procs.SPELL_CAST, cr, spell)
            if cr.hp > 0:
                self.start_auto(cr.guid)
        else:
            spells.Cast(self, spell, can_miss=True).run(None)           # heals, areas around the hero
            self.auras.apply(spell, None, level)      # spells on the hero (heal over time, shield)
            procs.fire(self, procs.SPELL_CAST, None, spell)
