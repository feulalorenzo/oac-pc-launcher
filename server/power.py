"""The hero's spell resource, as in the 1.3 server: rage (warrior), mana (mage, priest...), energy (ranger).

character_class col 1 = resource of the class (1 mana, 2 rage, 3 energy); spell_new col 40 = resource a
spell uses, col 41 = how much. The client shows it in the portrait ring: hero fields 10/11 (current /
max, S->C 0x9e) and the status packet 0x93 (level, hp, power, max hp, max power).

Our rules (the client has no tables for them):
  mana    max as stats.max_mana (100 + 60 a level + 15 per wisdom); regenerates 4% a second in a fight, 10% out of it,
          plus the "mana regeneration per 8 sec" of gear and buffs
  rage    max 100, starts at 0; +8 for each hit dealt, +4 for each hit taken; -3 a second out of a fight
  energy  max 100, +10 a second
"""
import asyncio

import tables
from common import log

MANA, RAGE, ENERGY = 1, 2, 3
NAMES = {MANA: "mana", RAGE: "rage", ENERGY: "energy"}
FIELD, FIELD_MAX = 10, 11
CLASS_POWER = {r[0]: r[1] for r in tables.load("character_class")[1]}
SPELLS = {r[0]: r for r in tables.load("spell_new")[1]}

RAGE_HIT, RAGE_HURT, RAGE_DECAY = 8, 4, 3
ENERGY_REGEN = 10


def kind_of(c):
    return CLASS_POWER.get(c.get("kind", 1), MANA)


def max_of(c):
    if kind_of(c) != MANA:
        return 100
    import stats
    return stats.max_mana(c)


def talents_mods(c):
    import stats
    import talents
    return talents.mods(c, stats.combat_buffs(c))


def start_value(c):
    """Entering the world: rage empty, the others full."""
    return 0 if kind_of(c) == RAGE else max_of(c)


def cost(spell, c=None):
    """(resource, amount) a spell uses (c: the hero, for the talents that change it)."""
    r = SPELLS.get(spell)
    if not r:
        return 0, 0
    amount = int(r[41] or 0)
    if c is not None and amount:
        import talents
        amount = talents.modify(c, spell, talents.COST, amount)
    return r[40], amount


class Power:
    def __init__(self, s, in_combat):
        self.s = s
        self.in_combat = in_combat
        c = s.hero
        c["mp"] = min(c.get("mp", start_value(c)), max_of(c))
        self.rest = 0.0          # the part of a point of mana restored so far
        self.task = asyncio.ensure_future(self.loop())

    @property
    def kind(self):
        return kind_of(self.s.hero)

    @property
    def cur(self):
        return self.s.hero.get("mp", 0)

    @property
    def max(self):
        return max_of(self.s.hero)

    def set(self, v, send_max=False):
        import combat
        c = self.s.hero
        old = c.get("mp")
        c["mp"] = max(0, min(int(v), max_of(c)))
        if c["mp"] == old and not send_max:
            return
        fields = {FIELD: c["mp"]}
        if send_max:
            fields[FIELD_MAX] = max_of(c)
        self.s.send(0x9e, combat.value_update(self.s.hero_guid, fields), quiet=True)

    def on_level(self):
        self.set(self.max if self.kind == MANA else self.cur, send_max=True)

    def can_pay(self, spell, c=None):
        kind, amount = cost(spell, c)
        return not amount or kind != self.kind or self.cur >= amount

    def pay(self, spell, c=None):
        kind, amount = cost(spell, c)
        if amount and kind == self.kind:
            self.set(self.cur - amount)

    def on_hit_dealt(self):
        if self.kind == RAGE:
            self.set(self.cur + RAGE_HIT)

    def on_hit_taken(self):
        if self.kind == RAGE:
            self.set(self.cur + RAGE_HURT)

    def regen(self, mx, fight):
        """Mana restored in a second."""
        import stats
        c = self.s.hero
        own = mx * (4 if fight else 10) // 100 * stats.REGEN_PERIOD
        return stats.regen(c, talents_mods(c), "mana_regen", own) / stats.REGEN_PERIOD

    def reset(self):
        self.set(start_value(self.s.hero), send_max=True)

    async def loop(self):
        try:
            while True:
                await asyncio.sleep(1)
                c = getattr(self.s, "hero", None)
                if not c or c.get("hp", 1) <= 0:
                    continue
                cur, mx, fight = self.cur, max_of(c), self.in_combat()
                if self.kind == MANA and cur < mx:
                    self.rest += max(1.0, self.regen(mx, fight))
                    self.set(cur + int(self.rest))
                    self.rest %= 1
                elif self.kind == ENERGY and cur < mx:
                    self.set(cur + ENERGY_REGEN)
                elif self.kind == RAGE and cur > 0 and not fight:
                    self.set(cur - RAGE_DECAY)
        except asyncio.CancelledError:
            pass
        except Exception as e:  # noqa: BLE001
            log(f"GS power error: {e!r}")

    def stop(self):
        self.task.cancel()
