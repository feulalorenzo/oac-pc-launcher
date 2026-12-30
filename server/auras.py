"""Effects over time of the hero's spells (spell_effect col 6 = 1: aura), as in the 1.3 server.

Duration = spell_new col 31 (ms), tick interval = col 32 (ms, 2000 if missing). Handled effects (by
description, spell_effect col 22):
  on the target creature   "Periodic Damage" (base x (1 + 5% x level) each tick),
                           Stun / Sleep / Fear (the creature does not attack for the duration)
  on the hero              "Periodic Health" (base x (1 + 10% x level) each tick),
                           "Energy Field" (shield: absorbs base x (1 + 10% x level) damage;
                           base 9999999 = no limit, col 11 = PCT of damage taken, e.g. -30),
                           Modifier / Modify ...: icon; attribute modifiers on the hero count
                           while the aura lasts (buffs, talents.mods)
Icons (4.2.5):
  S->C 0x2b6 AURA_ADD (0x557d70 -> 0x3053c0)  u64 unit, u64 caster, u32 spell, u32 visual, u32 ms,
             u32 0, u8 0, u32 1, f32 size of the unit from now on   (1.3 0x291 plus the size)
  S->C 0x2b8 AURA_REMOVE (0x557e70)  u64 caster, u64 unit, u32 spell, u32 visual, f32 size   (1.3 0x293)
             visual: the effect that stays on the unit while the aura lasts (castfx.py)
             the size goes in field 51 (creatures: with 0 they disappear) or 55 (heroes: 0 as in gs.unit_data)
"""
import asyncio
import struct
import time

import castfx
import classfx
import pvp
import tables
import world
from common import log

SPELLS = {r[0]: r for r in tables.load("spell_new")[1]}
EFFECTS = {r[0]: r for r in tables.load("spell_effect")[1]}
AURA_ADD, AURA_REMOVE, MODEL = 0x2b6, 0x2b8, 0x2ba
BUFF_TARGETS = (1, 6, 11)  # spell_effect col 4 of modifiers on the caster (6: item scrolls)
MORPH = 17                # spell_effect col 7: "META: Aura state metamorphoses", col 11 = creaturedisplayinfo
SPEEDUP = 16              # spell_effect col 7: base = % speed
CHILL_PCT = 30            # % slower under a chill (the table gives no number: our guess)
AGAIN = 37                              # spell_effect col 7: "Periodic Trigger Spell", col 9 chance, col 11 spell
OF_ATTRIBUTE, BLOCK_VALUE = 61, 35      # spell_effect col 7: "Energy Field by Attribute", col 11 = attribute
C_STACKS = 67                           # spell_new: how many times the aura adds up ("stacked up to 5 times")
FIELD = 3                               # spell_effect col 7: "Energy Field", col 11 = % of the damage it takes
UNLIMITED = 9999999      # Energy Field base: not a shield, a change of the damage taken


def aura_effects(spell):
    es = getattr(spell, "es", None)         # a classfx.Aura: the effects that are really on the hero
    if es is not None:
        return es
    r = SPELLS.get(spell)
    return [EFFECTS[e] for e in (r[33:38] if r else []) if e in EFFECTS and EFFECTS[e][6] == 1]


def size(s, unit):
    """The size of a unit for the aura packets."""
    import itemfx
    if unit >> 32 != world.CREATURE_TYPE:
        fight = getattr(s, "combat", None)
        big = itemfx.scale(fight) if fight is not None and unit == s.hero_guid else 1.0
        return 0.0 if big == 1.0 else big
    cr = s.creatures.get(unit)
    return cr.size if cr is not None else 1.0


def packet(s, unit, caster, spell, ms):
    return struct.pack("<QQIIIIBIf", unit, caster, spell, castfx.visual(spell), int(ms), 0, 0, 1, size(s, unit))


def add(s, unit, caster, spell, ms):
    s.send(AURA_ADD, packet(s, unit, caster, spell, ms))


def remove(s, unit, caster, spell):
    s.send(AURA_REMOVE, struct.pack("<QQIIf", caster, unit, spell, castfx.visual(spell), size(s, unit)))


def self_buff(spell):
    """Only attribute modifiers on the caster (and allies): a buff, no attack."""
    es = aura_effects(spell)
    r = SPELLS.get(spell)
    others = [e for e in (r[33:38] if r else []) if e in EFFECTS and EFFECTS[e][6] != 1]
    return bool(es) and not others and all(kind(e[22]) == "buff" and e[4] in BUFF_TARGETS for e in es)


def kind(desc):
    d = str(desc).lower()
    if d.startswith("periodic damage"):
        return "dot"
    if d.startswith("periodic health"):
        return "hot"
    if d.startswith("energy field"):
        return "shield"
    if d.startswith(("stun", "sleep", "fear")):
        return "disable"
    if d.startswith(("slow", "chill")):
        return "slow"
    if d.startswith(("modifier", "modify")):
        return "buff"        # stats not changed yet: only the icon
    return None


class Auras:
    def __init__(self, s):
        self.s = s
        self.shield = 0
        self.shield_spell = None
        self.reduce = {}         # spell -> (end, PCT): damage taken changed while it lasts
        self.tasks = []
        self.buffs = {}          # spell -> end (monotonic): modifiers on the hero (talents.mods)
        self.stacks = {}         # spell -> how many times a buff of self.buffs counts, if more than one
        self.slows = {}          # spell -> (end, PCT): another player slowed the hero (mounts.bonus_speed)
        self.active = {}         # spell -> end: every aura on the hero (talent procs that need one)
        self.loops = {}          # spell -> task of its healing (or of what it does again and again) on the hero
        self.fx = {}             # (spell, caster) -> classfx.Aura: those of the classes' skills

    def active_buffs(self):
        now = time.monotonic()
        return [sp for sp, end in self.buffs.items() if end > now for _ in range(self.stacks.get(sp, 1))] \
            + [a for a in list(self.fx.values()) if a.end > now for _ in range(a.n)]

    def morph(self):
        """creaturedisplayinfo id of the hero's transformation (spell_effect col 7 = 17), 0 without one."""
        return next((e[11] for sp in self.active_buffs() for e in aura_effects(sp) if e[7] == MORPH), 0)

    def send_model(self):
        """S->C 0x2ba (0x558068) u64 unit, u32 creaturedisplayinfo, u8 own look (0 = transformed)."""
        import gs
        c = self.s.hero
        morph = self.morph()
        model = morph or gs.race_model(c.get("race", 0), c.get("sex", 0))
        self.s.send(MODEL, struct.pack("<QIB", self.s.hero_guid, model, 0 if morph else 1))

    def show(self, unit, spell, ms):
        add(self.s, unit, self.s.hero_guid, spell, ms)

    def show_on(self, cr, spell, ms):
        if isinstance(cr, pvp.Rival):
            pvp.show_aura(self.s.hero_guid, cr, spell, ms)
        else:
            self.show(cr.guid, spell, ms)

    def hide(self, unit, spell):
        remove(self.s, unit, self.s.hero_guid, spell)

    def apply(self, spell, cr, level):
        """Effects over time of a spell that just landed (cr = its target, if any). level 0: a gear effect, whose
        text gives the numbers as they are."""
        r = SPELLS.get(spell)
        if r is None or r[31] <= 0:
            return
        import chase
        import talents
        hero = self.s.hero
        dur = talents.modify(hero, spell, talents.DURATION, r[31])
        interval = (r[32] or 2000) / 1000
        on_hero = on_cr = buff = False
        for e in aura_effects(spell):
            k, base = kind(e[22]), e[9]
            if k == "dot" and cr is not None and base > 0:
                tick = talents.modify(hero, spell, talents.DAMAGE, int(base * (1 + 0.05 * level)))
                self.spawn(self.dot(cr, spell, tick, interval, dur / 1000, e[8] or True))
                on_cr = True
            elif k in ("disable", "slow") and isinstance(cr, pvp.Rival):
                if k == "disable":
                    pvp.stun(self.s.combat, cr, spell, dur / 1000)
                else:
                    pvp.slow(self.s.combat, cr, spell, int(base or CHILL_PCT), dur / 1000)
            elif k == "slow":
                if cr is not None:
                    cr.slowed = (time.monotonic() + dur / 1000, int(base or CHILL_PCT))      # chase.py
                    on_cr = True
            elif k == "disable" and cr is not None:
                cr.disabled_until = time.monotonic() + dur / 1000
                chase.halt(cr)
                on_cr = True
                log(f"GS   {r[3]}: creature {cr.guid & 0xffffffff} stunned for {dur / 1000:.0f} s")
            elif e[7] == AGAIN and self_buff(e[11]):      # "Every 2 sec., your Block level increases by 40"
                self.loops[spell] = self.spawn(self.again(e[11], base, interval, dur / 1000))
                on_hero = True
            elif k == "hot" and base > 0:
                self.loops[spell] = self.spawn(self.hot(spell, int(base * (1 + 0.1 * level)), interval, dur / 1000))
                on_hero = True
            elif k == "buff" and e[4] == 2:              # "Reduces the Armor Value of your target"
                if cr is not None:
                    import gearfx
                    gearfx.curse(getattr(cr, "f", cr), spell, dur / 1000)
                    on_cr = True
            elif k == "buff":
                on_hero = True
                buff = buff or e[4] in BUFF_TARGETS
            elif k == "shield" and base >= UNLIMITED:    # e.g. Bolstering Charge: 30% less damage
                pct = struct.unpack("<i", struct.pack("<I", e[11] & 0xffffffff))[0]
                self.reduce[spell] = (time.monotonic() + dur / 1000, pct)
                self.spawn(self.hide_hero_later(spell, dur / 1000))
                on_hero = True
                log(f"GS   {r[3]}: damage taken {pct:+d}% for {dur / 1000:.0f} s")
            elif k == "shield" and level == 0 and e[7] == FIELD and 0 < e[11] < 100:     # Repression: 10% of the damage
                self.reduce[spell] = (time.monotonic() + dur / 1000, -e[11])
                self.spawn(self.hide_hero_later(spell, dur / 1000))
                on_hero = True
            elif k == "shield" and base > 0:
                import stats
                size = int(base * (1 + 0.1 * level))
                if e[7] == OF_ATTRIBUTE and e[11] == BLOCK_VALUE:     # "95% of your Block Value" + col 10
                    size = stats.block_value(hero, self.s.combat.mods()) * base // 100 + int(e[10] or 0)
                self.shield = talents.modify(hero, spell, talents.ABSORB, size)
                self.shield_spell = spell
                self.spawn(self.expire_shield(spell, dur / 1000))
                on_hero = True
                log(f"GS   {r[3]}: shield of {self.shield}")
        if buff:                 # attribute modifiers on the hero while the aura lasts
            self.start_buff(spell, dur / 1000)
        elif on_hero:
            self.active[spell] = time.monotonic() + dur / 1000
            self.show(self.s.hero_guid, spell, dur)
        if on_cr:
            self.show_on(cr, spell, dur)
            self.spawn(self.hide_later(cr, spell, dur / 1000))

    def start_buff(self, spell, secs):
        """A buff on the hero for secs (also the ones of used items, saved by usable.py)."""
        import itemfx
        renewed = self.buffs.get(spell, 0) > time.monotonic()
        n = min(max(1, SPELLS[spell][C_STACKS]), self.stacks.get(spell, 1) + 1) if renewed else 1
        more = n > self.stacks.get(spell, 1)
        self.stacks[spell] = n
        self.buffs[spell] = self.active[spell] = time.monotonic() + secs
        self.show(self.s.hero_guid, spell, secs * 1000)
        if more:
            log(f"GS   {SPELLS[spell][3]}: {n} times")
            self.changed(spell)
        if not renewed:
            log(f"GS   {SPELLS[spell][3]}: buff for {secs:.0f} s")
            self.changed(spell)
            itemfx.on_buff(self.s.combat, spell)
        self.spawn(self.end_buff(spell, secs))

    def start_slow(self, spell, caster, pct, secs):
        """Another player slows the hero down (pvp.slow)."""
        import mounts
        self.slows[spell] = (time.monotonic() + secs, pct)
        add(self.s, self.s.hero_guid, caster, spell, secs * 1000)
        mounts.of(self.s).send_speed()

        async def end():
            await asyncio.sleep(secs)
            if self.slows.get(spell, (0,))[0] <= time.monotonic() + 0.05:
                self.slows.pop(spell, None)
                remove(self.s, self.s.hero_guid, caster, spell)
                mounts.of(self.s).send_speed()
        self.spawn(end())

    def slowed(self):
        """% of speed lost now: the strongest slow counts."""
        now = time.monotonic()
        return max((pct for end, pct in self.slows.values() if end > now), default=0)

    def clear(self, shorter=None):
        """Arena: the buffs that end within `shorter` seconds (None: all) and every other aura end now."""
        now = time.monotonic()
        for sp, end in list(self.buffs.items()):
            if shorter is None or end - now < shorter:
                self.stop_buff(sp)
        if self.shield_spell:
            self.drop_shield()
        classfx.clear(self.s.combat, shorter)
        for sp in list(self.reduce):
            del self.reduce[sp]
            self.hide(self.s.hero_guid, sp)
        self.slows.clear()

    def free(self):
        """The slows on the hero end now."""
        import mounts
        self.slows.clear()
        mounts.of(self.s).send_speed()

    def changed(self, spell):
        """A buff came or went: attributes, speed and look again."""
        import itemfx
        kinds = [e[7] for e in aura_effects(spell)]
        self.s.combat.on_stats_changed()
        if SPEEDUP in kinds:
            import mounts
            mounts.of(self.s).send_speed()
        if MORPH in kinds:
            self.send_model()
        itemfx.on_buff_changed(self.s, spell)

    def stop_buff(self, spell):
        """The buff ends now."""
        self.stacks.pop(spell, None)
        if self.buffs.pop(spell, None) is not None:
            self.active.pop(spell, None)
            self.hide(self.s.hero_guid, spell)
            self.changed(spell)

    def cancel(self, spell):
        """The Cancel button of a buff: it ends now, whoever gave it. Not what harms the hero, nor the flag of a battlefield."""
        import battlefield
        import characters
        import gearfx
        s = self.s
        if spell not in SPELLS or spell == battlefield.CARRYING:
            return
        done = False
        for a in [a for a in list(self.fx.values()) if int(a) == spell and not a.bad]:
            classfx.remove(s.combat, a)
            done = True
        if s.hero.get("buffs"):                 # of an item: it would come back at the next login
            left = [b for b in s.hero["buffs"] if b.get("spell") != spell]
            if len(left) != len(s.hero["buffs"]):
                s.hero["buffs"] = left
                characters.update(s.hero["id"], buffs=left)
        if spell in self.buffs:
            self.stop_buff(spell)
            done = True
        if spell == self.shield_spell:
            self.drop_shield()
            done = True
        loop = self.loops.pop(spell, None)
        if self.reduce.pop(spell, None) is not None or (loop is not None and not loop.done()):
            if loop is not None:
                loop.cancel()
            self.active.pop(spell, None)
            self.hide(s.hero_guid, spell)
            done = True
        done = gearfx.show_again(s.combat, spell) or done
        log(f"GS {SPELLS[spell][3]}: " + ("cancelled" if done else "cannot be cancelled"))

    def spawn(self, coro):
        self.tasks = [t for t in self.tasks if not t.done()]
        self.tasks.append(asyncio.ensure_future(coro))
        return self.tasks[-1]

    async def end_buff(self, spell, secs):
        try:
            await asyncio.sleep(secs)
            if spell in self.buffs and self.buffs[spell] <= time.monotonic():
                self.stop_buff(spell)
        except asyncio.CancelledError:
            pass

    async def hide_later(self, cr, spell, secs):
        await asyncio.sleep(secs)
        if isinstance(cr, pvp.Rival):
            pvp.hide_aura(self.s.hero_guid, cr, spell)
        elif not cr.dead:
            self.hide(cr.guid, spell)

    async def dot(self, cr, spell, per_tick, interval, secs, school=True):
        try:
            for _ in range(max(1, int(secs / interval))):
                await asyncio.sleep(interval)
                if cr.dead or cr.hp <= 0 or self.s.combat.creature(cr.guid) is None:
                    return
                self.s.combat.hit(cr, per_tick, magic=school)
        except asyncio.CancelledError:
            pass

    async def worn_loop(self):
        """The passive gear effects that work by themselves ("a 100% chance to trigger the Scalding Malice effect on
        yourself every 4 sec")."""
        import procs
        import talents
        last = {}
        while True:
            await asyncio.sleep(1)
            if getattr(self.s, "hero", None) is None or self.s.combat.dead:
                continue
            now = time.monotonic()
            for sp in talents.gear(self.s.hero):
                for e in aura_effects(sp):
                    if e[7] != AGAIN or not self_buff(e[11]) \
                            or now - last.setdefault(sp, now) < (SPELLS[sp][32] or 2000) / 1000:
                        continue
                    last[sp] = now
                    if procs.roll(e[9]):
                        procs.cast(self.s.combat, e[11], None, worn=True)

    async def again(self, spell, chance, interval, secs):
        import procs
        for _ in range(max(1, int(secs / interval))):
            await asyncio.sleep(interval)
            if self.s.combat.dead:
                return
            if procs.roll(chance):
                procs.cast(self.s.combat, spell, None, worn=True)

    async def hot(self, spell, per_tick, interval, secs):
        cb = self.s.combat
        try:
            for _ in range(max(1, int(secs / interval))):
                await asyncio.sleep(interval)
                if cb.dead:
                    return
                cb.count_healing(cb.heal(per_tick))
            self.hide(self.s.hero_guid, spell)
        except asyncio.CancelledError:
            pass

    async def expire_shield(self, spell, secs):
        await asyncio.sleep(secs)
        if self.shield_spell == spell:
            self.drop_shield(fell=True)

    def on_hero(self, spell):
        """Is this spell's aura on the hero now?"""
        if spell == self.shield_spell and self.shield <= 0:
            return False
        return self.active.get(spell, 0) > time.monotonic()

    def drop_shield(self, fell=False):
        """fell: used up or at its end."""
        spell = self.shield_spell
        self.active.pop(self.shield_spell, None)
        if self.shield_spell:
            self.hide(self.s.hero_guid, self.shield_spell)
        self.shield, self.shield_spell = 0, None
        if fell and spell:
            import gearfx
            gearfx.shield_fell(self.s.combat, spell)

    async def hide_hero_later(self, spell, secs):
        try:
            await asyncio.sleep(secs)
            if self.reduce.get(spell, (0,))[0] <= time.monotonic():
                self.reduce.pop(spell, None)
                self.hide(self.s.hero_guid, spell)
        except asyncio.CancelledError:
            pass

    def absorb(self, dmg, magic=False, by=None):
        """Damage to the hero left after the damage reductions and the shields. by: the unit that does it."""
        import talents
        dmg = talents.apply(dmg, self.s.combat.mods(), "taken")     # e.g. Rock Mass: -30%
        now = time.monotonic()
        import guildspells
        pct = sum(p for end, p in self.reduce.values() if end > now) + guildspells.taken(self.active_buffs())
        if pct:
            dmg = max(0, int(dmg * (100 + pct) / 100))
        dmg = classfx.defend(self.s.combat, dmg, magic, by)
        if self.shield <= 0:
            return dmg
        taken = min(self.shield, dmg)
        self.shield -= taken
        if self.shield <= 0:
            self.drop_shield(fell=True)
        return dmg - taken

    def stop(self):
        for t in self.tasks:
            t.cancel()
        self.tasks = []
