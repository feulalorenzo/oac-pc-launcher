"""Combat: automatic attack, abilities, damage, death and respawn of the creatures.

Packets (worked out from OrderAndChaos.exe):
  C->S 0x201 CMSG_CHANGE_TARGET   u64 target (0 = none)
  C->S 0x243 CMSG_SPELL_CAST      u32 ability, u64 target (108 = automatic attack)
  S->C 0x202 MELEE_ATTACK_START   u64 attacker, u64 target                (0x1400e8870)
  S->C 0x204 ATTACK_STOP          u64 attacker                            (0x1400e8910)
  S->C 0x206 ATTACK_MELEE_HIT     u64 attacker, u64 attacker, u64 victim, u64 victim,
                                  u32 kind (0 missed, 1 dodged, 2 parried, 7 normal; 5 critical?), u32 damage, u32, u32 (>0)
                                                                          (0x1400e8920)
  S->C 0x10e VALUE_UPDATE         u64 object, u32 number of bits, mask (one u32 every 32 bits),
                                  then a u32 for each field marked        (0x140097410)
  S->C 0x10c REMOVE_OBJECT        u64 object
  S->C 0x106 UPDATE_OBJECT_STATUS u64 object, u32 level, u32 life, u32 mana, u32 max life,
                                  u32 max mana (0x1400b0890): with life 0 the client makes the
                                  unit die (it slumps to the ground)
  S->C 0x150 MOVE_START / 0x151 MOVE_STOP are valid only for players (movement queue at
                                  +0x720): sent for a creature they crash the client.
  S->C 0x104 UPDATE_POSITION      u64 unit, then (0x1400be5d0, movement object at unit+0x5d0):
                                  u8, u8, i32 mode (<0 stopped; 5 = flag at +0x2b5), f speed
                                  (field 0x13), f bonus (field 0x14), 3f current position,
                                  i32 n points (-1 = stopped in position, >32 clears); n times 3f
                                  point; i32 index of the current point; u8 (+0x1b0); 3f (+0x1a0);
                                  i32 k (if k >= 0: u8; with k = 1 and u8 != 0 more follows).
                                  With n = -1 (0x1400bdcc0) the creature walks to the position
                                  given: this is what we use. With n = 1 the client does not move it.
Chase: the creature that was hit runs towards the hero (CHASE_SPEED) and attacks when in range; if
the hero gets further than LEASH from the creature's starting point, it goes back home and heals.
"""
import asyncio
import math
import random
import time
import struct

import bosses
import equipment
import loot
import power
import spells
import talents
import world
from common import log

AUTO_ATTACK = 108
# automatic shot (spell_new 58 physical: bow/rifle for warrior and ranger; 89 magic: wand for
# mage and monk): range 4..25 m (col 20/21), uses the weapon in slot 15 (items col 48/49/55)
AUTO_SHOOT = {1: 58, 3: 58, 2: 89, 4: 89}
SHOOT_RANGE = 25.0
ARROW_SPEED = 30.0       # m/s: delay between the shot and the hit
HERO_ATTACK_MS = 2000
UNARMED = (3, 6)          # bare-handed damage; with a weapon its own damage is used (items col 48/49)
MELEE_RANGE = 5.0
CHASE_SPEED = 5.0      # m/s
CHASE_TICK = 0.4       # s between two updates of the run
LEASH = 35.0           # m from the starting point beyond which the creature gives up
# attacks from a distance (our rule: the client's tables have no radius): a hostile monster
# attacks the hero within AGGRO_RADIUS m, one metre more or less for each level of difference
# (between AGGRO_MIN and AGGRO_MAX); if the hero is GRAY_LEVELS levels or more above it, it ignores them
AGGRO_RADIUS, AGGRO_MIN, AGGRO_MAX = 7.0, 3.0, 12.0
GRAY_LEVELS = 5
AGGRO_TICK = 0.5
# monster abilities (our rule, see foe_loop): animations taken from real abilities of the game
CASTER_RANGE = 18.0
CASTER_SPELL, CASTER_CAST_MS, CASTER_MULT = 5121, 2000, 1.4   # Frostbolt I
SPECIAL_EVERY, SPECIAL_MULT = 9.0, 1.8
SPECIAL_SPELL = {0: 5233, 2: 5815}                            # Swift strike I, Shadow strike I


def aggro_radius(cr_level, hero_level):
    if hero_level - cr_level >= GRAY_LEVELS:
        return 0.0
    return max(AGGRO_MIN, min(AGGRO_MAX, AGGRO_RADIUS + cr_level - hero_level))


def move_packet(guid, dest, speed=CHASE_SPEED):
    """S->C 0x104 with n points = -1: the client makes the creature walk from where it is to dest
    at the given speed (it gets the height from the terrain). With dest = current position it stops."""
    x, y, z = dest
    return 0x104, struct.pack("<QBBIff3fi", guid, 0, 0, 1, speed, 0.0, x, y, z, -1)


CORPSE_SECONDS = 60     # the corpse stays on the ground, then disappears
RESPAWN_SECONDS = 30    # how long until it comes back
# the abilities (damage, healing, area) are worked out from the client's tables: see spells.py
HP, MAXHP = 7, 8
HIT_MISS, HIT_DODGE, HIT_PARRY, HIT_CRIT, HIT_NORMAL = 0, 1, 2, 5, 7   # kind in packet 0x206
LEVEL, XP, XP_NEXT = 3, 52, 53
MAX_LEVEL = 60     # maximum level of the 1.3 client ("Only level 60 players can join the arena", 56 talent points)


def xp_next(level):
    """Experience needed for the next level (the client has no table: our formula)."""
    return int(100 + 80 * (level - 1) ** 1.6)


def hero_max_hp(c):
    """Maximum life: grows with the level and with the equipment's stamina."""
    st = equipment.stats(c)
    return 200 + 20 * (c.get("level", 1) - 1) + 10 * st[equipment.STA]   # base stamina is worth 5 + 2/level


def weapon_roll(c):
    """Roll of the hero's base damage: weapon (or bare hands) + level + strength/agility."""
    st = equipment.stats(c)
    lo, hi = (st["min"], st["max"]) if st["max"] else UNARMED
    bonus = attack_power(c, st)
    return random.randint(lo, max(lo, hi)) + bonus


def attack_power(c, st=None):
    """Damage added to every hit (base strength+agility are worth 10 + 2/level: see equipment.base_stats)."""
    st = st or equipment.stats(c)
    return 10 + 2 * (c.get("level", 1) - 1) + (st[equipment.STR] + st[equipment.AGI]) // 2


def attack_ms(c):
    return equipment.stats(c)["speed"] or HERO_ATTACK_MS


def armor_factor(c, mob_level):
    """How much damage gets through the armour (1.0 = all)."""
    a = equipment.stats(c)["armor"]
    return 1 - a / (a + 40 * mob_level + 150)


def kill_xp(hero_level, mob_level):
    """Experience for a kill: grows with the monster's level, drops if it is much weaker."""
    base = 20 + 10 * mob_level
    diff = mob_level - hero_level
    mult = max(0.0, min(1.5, 1 + 0.1 * diff)) if diff > -5 else 0.0
    return max(1 if diff > -8 else 0, int(base * mult))


def value_update(guid, fields):
    """fields: {field index: u32 value}"""
    n = max(fields) + 1
    mask = [0] * ((n + 31) // 32)
    for i in fields:
        mask[i // 32] |= 1 << (i % 32)
    d = struct.pack("<QI", guid, n) + struct.pack(f"<{len(mask)}I", *mask)
    return d + b"".join(struct.pack("<I", fields[i] & 0xffffffff) for i in sorted(fields))


def status(guid, level, hp, max_hp, mp=0, max_mp=0):
    return struct.pack("<QIIIII", guid, level, hp, mp, max_hp, max_mp)


def melee_hit(attacker, victim, dmg, crit=False):
    return struct.pack("<QQQQIIII", attacker, attacker, victim, victim, HIT_CRIT if crit else HIT_NORMAL, dmg, 0, 1)


def dist2(a, b):
    return (a[0] - b[0]) ** 2 + (a[2] - b[2]) ** 2


class Combat:
    """Combat state of a session."""

    def __init__(self, s):
        self.s = s
        self.target = 0
        self.auto = None          # automatic attack of the hero
        self.foes = {}            # creature guid -> task of its attack on the hero
        self.bosses = {}          # boss guid -> bosses.Fight of the current fight
        self.regen = asyncio.ensure_future(self.regen_loop())
        self.watch = asyncio.ensure_future(self.aggro_loop())
        self.power = power.Power(s, self.in_combat)
        self.ready_at = {}        # ability -> instant (loop time) when the cooldown ends
        self.gcd_until = 0.0
        self.casting = None       # (task, ability, position) of the current cast

    # --- hero ---------------------------------------------------------------------------------
    @property
    def hero(self):
        return self.s.hero

    def hero_guid(self):
        return self.s.hero_guid

    def hero_pos(self):
        return tuple(self.hero.get("pos", (0.0, 0.0, 0.0)))

    def set_hero_hp(self, hp):
        self.hero["hp"] = max(0, min(hp, self.hero_max()))
        self.s.send(0x10e, value_update(self.hero_guid(), {HP: self.hero["hp"]}))

    def hero_max(self):
        return self.hero.get("max_hp", 250)

    def on_gear_change(self):
        """Equipment changed: works out the maximum life again."""
        c = self.hero
        old = c.get("max_hp", 250)
        c["max_hp"] = hero_max_hp(c)
        fields = equipment.visible_fields(c)        # the hero's look
        # 0x323: the client rewrites the look fields and rebuilds the model (VALUE_UPDATE is not enough)
        self.s.send(0x323, equipment.visible_packet(self.hero_guid(), c))
        if c["max_hp"] != old:
            c["hp"] = max(1, min(c.get("hp", old) + c["max_hp"] - old, c["max_hp"]))
            fields.update({HP: c["hp"], MAXHP: c["max_hp"]})
        self.s.send(0x10e, value_update(self.hero_guid(), fields))
        self.send_stats()

    def send_stats(self):
        """Attributes tab (stats.py): the client reads the values when it opens the tab, so we keep
        them up to date instead of waiting for its request (0x108)."""
        import stats
        self.s.send(0x109, stats.packet(self.hero))

    def on_stats_change(self):
        """Statistics changed without touching the look (buffs): only works out the maximum life again."""
        c = self.hero
        old = c.get("max_hp", 250)
        c["max_hp"] = hero_max_hp(c)
        if c["max_hp"] != old:
            c["hp"] = max(1, min(c.get("hp", old) + c["max_hp"] - old, c["max_hp"]))
            self.s.send(0x10e, value_update(self.hero_guid(), {HP: c["hp"], MAXHP: c["max_hp"]}))
        self.send_stats()

    # --- client commands -------------------------------------------------------------------
    def on_change_target(self, guid):
        self.target = guid

    def on_cast(self, spell, guid):
        if self.dead:
            return
        if spell == AUTO_ATTACK or spell in AUTO_SHOOT.values():
            cr = self.creature(guid or self.target)
            if cr:
                self.target = cr.guid
                self.start_auto(cr)
            return
        if spell not in self.s.known_spells():
            log(f"ability {spell} not known")
            return
        info = spells.info(spell)
        if info is None or spells.passive(spell):
            return
        now = asyncio.get_running_loop().time()
        if self.casting:
            log(f"{info.name}: already casting")
            return
        if now < self.ready_at.get(spell, 0) - 0.1 or now < self.gcd_until - 0.1:
            log(f"{info.name}: on cooldown")
            return
        if not self.power.can_pay(info.power, info.cost):
            log(f"{info.name}: not enough {power.NAMES.get(info.power)} ({self.power.cur}/{info.cost})")
            return
        cr = self.creature(guid or self.target)
        if info.damaging and info.target == spells.TARGET_ENEMY:
            if cr is None or dist2(self.hero_pos(), cr.pos) > (info.range + 1) ** 2:
                return
        self.gcd_until = now + info.gcd
        if info.gcd:
            self.s.send(0x24b, struct.pack("<II", 2, int(info.gcd * 1000)))
        if info.cast_ms:
            tgt = self.target_struct(cr)
            self.s.send(0x246, struct.pack("<QIII", self.hero_guid(), spell, info.cast_ms, 0) + tgt)
            task = asyncio.ensure_future(self.finish_cast(info, cr, tgt))
            self.casting = (task, spell, self.hero_pos())
            log(f"{info.name}: casting for {info.cast_ms} ms")
        else:
            self.resolve(info, cr)

    def target_struct(self, cr):
        g, (x, y, z) = (cr.guid, cr.pos) if cr else (self.hero_guid(), self.hero_pos())
        return struct.pack("<IQ3f", 0, g, x, y, z)

    async def finish_cast(self, info, cr, tgt):
        try:
            await asyncio.sleep(info.cast_ms / 1000)
        except asyncio.CancelledError:
            return
        self.casting = None
        if self.dead or (cr is not None and cr.dead):
            return
        if info.damaging and info.target == spells.TARGET_ENEMY and cr is not None \
                and dist2(self.hero_pos(), cr.pos) > (info.range + 3) ** 2:
            log(f"{info.name}: target out of range")
            return
        self.s.send(0x247, struct.pack("<QIIf", self.hero_guid(), info.spell, 0, 0.0) + tgt + b"\0")
        self.resolve(info, cr)

    def interrupt(self, why):
        if self.casting:
            task, spell, _ = self.casting
            task.cancel()
            self.casting = None
            # SMSG_SPELL_CAST_FAILED 0x24d (0x140116810): u64 caster, u32 ability, u32 reason
            # (0 = no message); for the hero it closes the cast bar. 0x249 (same format)
            # stops the animation but leaves the bar.
            self.s.send(0x24d, struct.pack("<QII", self.hero_guid(), spell, 0))
            log(f"cast interrupted ({why})")

    def on_move(self):
        if self.casting:
            x, _, z = self.hero_pos()
            ox, _, oz = self.casting[2]
            if (x - ox) ** 2 + (z - oz) ** 2 > 0.5 ** 2:
                self.interrupt("the hero moved")

    def resolve(self, info, cr):
        """Effect of the ability: pays the resource, starts the cooldown, applies damage or healing."""
        spell = info.spell
        au = getattr(self.s, "auras", None)
        if au:
            au.break_stealth()
        self.power.pay(info.power, info.cost)
        if info.cooldown:
            self.ready_at[spell] = asyncio.get_running_loop().time() + info.cooldown
            ms = int(info.cooldown * 1000)
            # SMSG_SPELL_COOLDOWN 0x24b (0x140117aa0): u32 kind (0 ability, 2 global: only u32 ms),
            # u32 ability, u32 ms left, u32 ms in all, u32 ability, u32 0
            self.s.send(0x24b, struct.pack("<IIIIII", 0, spell, ms, ms, spell, 0))
        level = self.hero.get("level", 1)
        if info.heal:
            self.set_hero_hp(self.hero.get("hp", self.hero_max()) + info.heal_amount(level))
            log(f"{info.name}: life {self.hero['hp']}/{self.hero_max()}")
        if au:
            au.apply(spell, cr if info.target == spells.TARGET_ENEMY else None, level)
        if not info.damaging:
            return
        if info.target == spells.TARGET_ENEMY:
            if cr is None or cr.dead:
                return
            center, victims = cr.pos, [cr]
        else:
            center, victims = self.hero_pos(), []      # area hit around the hero
        if info.radius:
            r2 = (info.radius + 1) ** 2
            victims += [c for c in list(self.s.creatures.values())
                        if c not in victims and not c.dead and not c.friendly and dist2(center, c.pos) <= r2]
        for v in victims:
            if info.direct:
                self.hit(v, dmg=info.damage(weapon_roll(self.hero), level), what=info.name)
            elif v is not cr and au:
                au.apply(spell, v, level)                 # area damage over time
            else:
                self.aggro(v)
        if cr is not None and not cr.dead:
            self.target = cr.guid
            self.start_auto(cr)

    def creature(self, guid):
        cr = self.s.creatures.get(guid) if guid else None
        return cr if cr and not cr.dead and not cr.friendly else None

    # --- the hero's attack --------------------------------------------------------------------
    def start_auto(self, cr):
        if self.auto and not self.auto.done() and self.auto_target == cr.guid:
            return
        self.stop_auto()
        self.auto_target = cr.guid
        self.s.send(0x202, struct.pack("<QQ", self.hero_guid(), cr.guid))
        self.auto = asyncio.ensure_future(self.auto_loop(cr))

    def stop_auto(self):
        if self.auto and not self.auto.done():
            self.auto.cancel()
            self.s.send(0x204, struct.pack("<Q", self.hero_guid()))
        self.auto = None

    async def auto_loop(self, cr):
        try:
            while not cr.dead and self.hero.get("hp", 1) > 0:
                d2 = dist2(self.hero_pos(), cr.pos)
                ranged = equipment.ranged(self.hero)
                if d2 <= MELEE_RANGE ** 2:
                    if getattr(self.s, "auras", None):
                        self.s.auras.break_stealth()
                    self.hit(cr, 1.0)
                    self.power.on_hit_dealt()
                elif ranged and d2 <= SHOOT_RANGE ** 2:
                    if getattr(self.s, "auras", None):
                        self.s.auras.break_stealth()
                    asyncio.ensure_future(self.shoot(cr, ranged, math.sqrt(d2)))
                    await asyncio.sleep((ranged[2] or HERO_ATTACK_MS) / 1000)
                    continue
                await asyncio.sleep(attack_ms(self.hero) / 1000)
        except asyncio.CancelledError:
            pass
        except Exception as e:  # noqa: BLE001
            log(f"automatic attack error: {e!r}")

    async def shoot(self, cr, ranged, d):
        """Automatic shot: SPELL_GO with the projectile, then the hit when it arrives."""
        spell = AUTO_SHOOT.get(self.hero.get("kind", 1), 58)
        tgt = struct.pack("<IQfff", 0, cr.guid, *cr.pos)
        self.s.send(0x247, struct.pack("<QIIf", self.hero_guid(), spell, 0, 0.0) + tgt + b"\0")
        await asyncio.sleep(d / ARROW_SPEED)
        if cr.dead or self.dead:
            return
        lo, hi = ranged[0], ranged[1]
        st = equipment.stats(self.hero)
        bonus = attack_power(self.hero, st)
        self.hit(cr, dmg=random.randint(lo, max(lo, hi)) + bonus, what="shot")
        self.power.on_hit_dealt()

    def hit(self, cr, mult=1.0, dmg=None, what="attack", crit_ok=True):
        crit = crit_ok and random.random() < 0.15
        if dmg is None:
            dmg = weapon_roll(self.hero) * mult
        dmg = int(dmg * (1.5 if crit else 1))
        cr.hp = max(0, cr.hp - dmg)
        self.s.send(0x206, melee_hit(self.hero_guid(), cr.guid, dmg, crit))
        self.s.send(0x106, status(cr.guid, cr.level, cr.hp, cr.max_hp))
        log(f"{what}: hit {cr.guid & 0xffffffff} (entry {cr.entry}): -{dmg}{' critical' if crit else ''}, life {cr.hp}/{cr.max_hp}")
        if cr.hp <= 0:
            self.kill(cr)
        else:
            self.aggro(cr)

    # --- the creatures' attack ----------------------------------------------------------------
    def aggro(self, cr):
        t = self.foes.get(cr.guid)
        if t and not t.done():
            return
        self.s.send(0x202, struct.pack("<QQ", cr.guid, self.hero_guid()))
        if getattr(self.s, "mounts", None):
            self.s.mounts.dismount("attacked")
        self.foes[cr.guid] = asyncio.ensure_future(self.foe_loop(cr))

    async def foe_loop(self, cr):
        """The creature's attack on the hero. Abilities by kind (world.Creature.mob_class, our rule):
        casters: stay at CASTER_RANGE and cast a bolt (CASTER_SPELL, cast time CASTER_CAST_MS,
        damage x CASTER_MULT) instead of the attack; agile ones and fighters: normal attack and every
        SPECIAL_EVERY s a special hit (x SPECIAL_MULT) with the animation of a real ability."""
        home = getattr(cr, "home", None) or cr.pos
        cr.home = home
        caster = cr.mob_class == 1 and not bosses.is_boss(cr)   # bosses come into contact
        reach = CASTER_RANGE if caster else MELEE_RANGE
        fight = None
        if bosses.is_boss(cr):
            fight = self.bosses.get(cr.guid)
            if fight is None:
                fight = self.bosses[cr.guid] = bosses.Fight(self, cr)
                fight.start()
        try:
            await asyncio.sleep(0.5)
            loop = asyncio.get_running_loop()
            next_hit = 0.0
            next_special = loop.time() + random.uniform(3, SPECIAL_EVERY)
            while not cr.dead and self.hero.get("hp", 1) > 0:
                hero = self.hero_pos()
                if dist2(hero, home) > LEASH ** 2:
                    break   # the hero ran away: back home
                if dist2(hero, cr.pos) > reach ** 2 and time.monotonic() >= getattr(cr, "disabled_until", 0):
                    await self.run_to(cr, lambda: self.hero_pos(), reach * 0.7,
                                      stop=lambda: dist2(self.hero_pos(), home) > LEASH ** 2)
                    continue
                now = loop.time()
                if time.monotonic() < getattr(cr, "disabled_until", 0):
                    await asyncio.sleep(CHASE_TICK)          # stunned / asleep
                    continue
                if now < next_hit:
                    await asyncio.sleep(min(next_hit - now, CHASE_TICK))
                    continue
                if fight and await fight.turn():          # ability of the boss (bosses.py)
                    next_hit = loop.time() + cr.attack_ms / 1000
                    if self.hero.get("hp", 1) <= 0:
                        self.hero_died()
                        break
                    continue
                if caster:
                    await self.foe_cast(cr)
                    next_hit = loop.time() + cr.attack_ms / 1000
                else:
                    special = now >= next_special
                    if special:
                        next_special = now + SPECIAL_EVERY * random.uniform(0.8, 1.2)
                    next_hit = now + cr.attack_ms / 1000
                    self.foe_hit(cr, SPECIAL_MULT if special else 1.0,
                                 SPECIAL_SPELL.get(cr.mob_class) if special else None)
                if self.hero.get("hp", 1) <= 0:
                    self.hero_died()
                    break
            self.s.send(0x204, struct.pack("<Q", cr.guid))
            if fight and not cr.dead:
                if self.dead:
                    fight.on_hero_died()
                self.bosses.pop(cr.guid, None)
                fight.reset()
            if not cr.dead and cr.temp:   # helper of a boss: disappears instead of going back home
                return
            if not cr.dead:            # hero gone or dead
                await self.go_home(cr)
        except asyncio.CancelledError:
            pass
        except Exception as e:  # noqa: BLE001
            log(f"creature attack error: {e!r}")

    def foe_hit(self, cr, mult=1.0, spell=None):
        dmg = max(1, int(random.randint(*cr.dmg) * mult * armor_factor(self.hero, cr.level)))
        if getattr(self.s, "auras", None):
            dmg = self.s.auras.absorb(dmg)
        if spell:
            self.s.send(0x247, struct.pack("<QIIf", cr.guid, spell, 0, 0.0) + self.hero_target() + b"\0")
            log(f"creature {cr.guid & 0xffffffff}: {spells.name(spell)} -{dmg}")
        self.s.send(0x206, melee_hit(cr.guid, self.hero_guid(), dmg))
        self.set_hero_hp(self.hero.get("hp", self.hero_max()) - dmg)
        self.power.on_hit_taken()

    def hero_target(self):
        x, y, z = self.hero_pos()
        return struct.pack("<IQ3f", 0, self.hero_guid(), x, y, z)

    async def foe_cast(self, cr):
        """The caster casts the bolt: cast bar, then damage if the hero is still in range."""
        tgt = self.hero_target()
        self.s.send(0x246, struct.pack("<QIII", cr.guid, CASTER_SPELL, CASTER_CAST_MS, 0) + tgt)
        await asyncio.sleep(CASTER_CAST_MS / 1000)
        if cr.dead or self.dead:
            return
        if dist2(self.hero_pos(), cr.pos) > (CASTER_RANGE + 3) ** 2:
            self.s.send(0x24d, struct.pack("<QII", cr.guid, CASTER_SPELL, 0))
            return
        self.foe_hit(cr, CASTER_MULT, CASTER_SPELL)

    async def run_to(self, cr, target, near, stop=lambda: False):
        """Makes the creature run towards target() until it is less than near metres away (or stop())."""
        moved = False
        while not cr.dead and not stop():
            t = target()
            d = math.sqrt(dist2(t, cr.pos))
            if d <= near:
                break
            x, y, z = cr.pos
            f = (d - near * 0.8) / d                  # arrival point: just inside the range
            dest = (x + (t[0] - x) * f, y + (t[1] - y) * f, z + (t[2] - z) * f)
            sp = CHASE_SPEED * (1 - cr.slow_pct / 100) if time.monotonic() < getattr(cr, "slow_until", 0) else CHASE_SPEED
            self.s.send(*move_packet(cr.guid, dest, sp))
            moved = True
            await asyncio.sleep(CHASE_TICK)
            speed = CHASE_SPEED
            if time.monotonic() < getattr(cr, "slow_until", 0):
                speed *= 1 - cr.slow_pct / 100              # slowed (Frostbolt, ...)
            if time.monotonic() < getattr(cr, "disabled_until", 0):
                break
            step = min(speed * CHASE_TICK, d - near * 0.8)
            cr.pos = (x + (t[0] - x) * step / d, y + (t[1] - y) * step / d, z + (t[2] - z) * step / d)
        if moved and not cr.dead:
            self.s.send(*move_packet(cr.guid, cr.pos))

    async def go_home(self, cr):
        """The creature gives up: it goes back to its starting point and heals completely."""
        log(f"creature {cr.guid & 0xffffffff} goes back home")
        self.foes.pop(cr.guid, None)
        cr.returning = True
        try:
            await self.run_to(cr, lambda: cr.home, 0.5)
        finally:
            cr.returning = False
        if not cr.dead:
            cr.pos = cr.home
            cr.hp = cr.max_hp
            self.s.send(0x106, status(cr.guid, cr.level, cr.hp, cr.max_hp))

    def in_combat(self):
        return any(not t.done() for t in self.foes.values())

    async def aggro_loop(self):
        """Every AGGRO_TICK s the hostile monsters near the hero attack on their own."""
        try:
            while True:
                await asyncio.sleep(AGGRO_TICK)
                if self.dead or getattr(self.s, "map_loading", False) or not self.s.hero:
                    continue
                if getattr(self.s, "auras", None) and self.s.auras.stealthed:
                    continue                                 # invisible (Sneak)
                hero, lvl = self.hero_pos(), self.hero.get("level", 1)
                for cr in list(getattr(self.s, "creatures", {}).values()):
                    if cr.dead or not getattr(cr, "aggressive", False) or cr.returning:
                        continue
                    t = self.foes.get(cr.guid)
                    if t and not t.done():
                        continue
                    r = aggro_radius(cr.level, lvl)
                    if r and dist2(hero, cr.pos) <= r * r:
                        log(f"aggro: {cr.guid & 0xffffffff} (entry {cr.entry}, lvl {cr.level}) "
                            f"a {dist2(hero, cr.pos) ** 0.5:.1f} m")
                        self.aggro(cr)
        except asyncio.CancelledError:
            pass
        except Exception as e:  # noqa: BLE001
            log(f"aggro error: {e!r}")

    async def regen_loop(self):
        # out of combat the hero recovers 5% of the life every 2 seconds
        try:
            while True:
                await asyncio.sleep(2)
                hp = self.hero.get("hp", self.hero_max())
                if 0 < hp < self.hero_max() and not self.in_combat():
                    self.set_hero_hp(hp + max(1, self.hero_max() // 20))
        except asyncio.CancelledError:
            pass
        except Exception as e:  # noqa: BLE001
            log(f"regeneration error: {e!r}")

    # --- death of the hero (see death.py) -------------------------------------------------------
    @property
    def dead(self):
        return self.hero.get("hp", 1) <= 0

    def hero_died(self):
        """Life at 0: 0x106 with life 0 makes the hero fall; after a few seconds the client opens by itself
        the "You are dead!" window (revival at the graveyard or on the spot with the emblems)."""
        log("the hero is dead")
        self.interrupt("death")
        if getattr(self.s, "mounts", None):
            self.s.mounts.dismount("death")
        self.stop_auto()       # the creatures stop by themselves (life 0) and go back home
        self.hero["hp"] = 0
        self.s.send(0x106, status(self.hero_guid(), self.hero.get("level", 1), 0, self.hero_max()))

    def revive(self, hp):
        """S->C 0x105 SMSG_OBJECT_REVIVE u64 unit: the hero gets up again."""
        self.set_hero_hp(max(1, hp))
        self.s.send(0x105, struct.pack("<Q", self.hero_guid()))
        self.power.set(power.start_value(self.hero), send_max=True)
        log(f"the hero came back to life with {self.hero['hp']}/{self.hero_max()} life")

    # --- death and respawn -------------------------------------------------------------------
    def kill(self, cr):
        cr.dead = True
        fight = self.bosses.pop(cr.guid, None)
        if fight:
            fight.on_death()
        import dungeon
        reward = not bosses.is_boss(cr) or dungeon.on_boss_killed(self.s, cr)
        log(f"creature {cr.guid & 0xffffffff} killed")
        xp = kill_xp(self.hero.get("level", 1), cr.level)
        if xp:
            self.give_xp(xp)
        self.stop_auto()
        t = self.foes.pop(cr.guid, None)
        if t:
            t.cancel()
        self.s.send(0x204, struct.pack("<Q", cr.guid))
        if getattr(self.s, "quests", None):
            self.s.quests.on_kill(cr.entry)
        money, items = loot.roll(cr.level) if reward else (0, [])
        import currency
        currency.on_kill(self.s)
        if getattr(self.s, "quests", None):
            items += self.s.quests.extra_loot(cr)     # items of the active quests
        self.s.loot[cr.guid] = {"money": money, "items": [{"entry": e, "count": n} for e, n in items]}
        log(f"loot: {money} copper, {[(loot.name(e), n) for e, n in items]}")
        self.s.send(0x305, struct.pack("<QI", cr.guid, 1))   # the corpse glitters: it can be looted
        asyncio.ensure_future(self.corpse(cr))

    async def corpse(self, cr):
        try:
            await asyncio.sleep(CORPSE_SECONDS)
            self.s.loot.pop(cr.guid, None)
            self.s.send(0x10c, struct.pack("<Q", cr.guid))
            self.s.creatures.pop(cr.guid, None)
            if cr.temp:
                return                 # helper summoned by a boss: does not respawn
            await asyncio.sleep(RESPAWN_SECONDS)
            cr.hp, cr.dead = cr.max_hp, False
            cr.pos = getattr(cr, "home", None) or cr.pos
            if dist2(self.hero_pos(), cr.pos) <= 60 ** 2:
                self.s.creatures[cr.guid] = cr
                self.s.send(0x102, struct.pack("<Q", cr.guid) + cr.data())
                log(f"creature {cr.guid & 0xffffffff} is back")
        except Exception as e:  # noqa: BLE001
            log(f"respawn error: {e!r}")

    # --- experience --------------------------------------------------------------------------
    def give_xp(self, amount):
        c = self.hero
        lvl, xp = c.get("level", 1), c.get("xp", 0) + amount
        before = set(self.s.known_spells())
        up = False
        while lvl < MAX_LEVEL and xp >= xp_next(lvl):
            xp -= xp_next(lvl)
            lvl += 1
            up = True
        if lvl >= MAX_LEVEL:
            xp = 0
        c["level"], c["xp"] = lvl, xp
        fields = {LEVEL: lvl, XP: xp, XP_NEXT: xp_next(lvl)}
        if up:
            c["max_hp"] = hero_max_hp(c)
            c["hp"] = c["max_hp"]
            fields.update({HP: c["hp"], MAXHP: c["max_hp"], talents.FIELD_POINTS: talents.free_points(c)})
        self.s.send(0x10e, value_update(self.hero_guid(), fields))
        # SMSG_PLAYER_GET_EXP 0x110 (0x1400e64d0): u32 experience earned (message),
        # u8 level up (effect and notice)
        if up:
            self.power.on_level()
            self.send_stats()
            for sp in self.s.known_spells():          # abilities unlocked by the level (skills.py)
                if sp not in before:
                    self.s.send(0x297, struct.pack("<I", sp))
                    self.s.place_spell(sp)
        self.s.send(0x110, struct.pack("<IB", amount, 1 if up else 0))
        log(f"experience +{amount}: level {lvl}, {xp}/{xp_next(lvl)}" + (" - LEVEL UP" if up else ""))

    def stop_all(self):
        self.regen.cancel()
        if getattr(self.s, "auras", None):
            self.s.auras.stop()
        self.power.stop()
        if self.casting:
            self.casting[0].cancel()
        self.watch.cancel()
        self.stop_auto()
        for t in self.foes.values():
            t.cancel()
