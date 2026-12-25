"""The hero's spell resource, as in the 1.3 server: rage (warrior), mana (mage, priest...), energy (ranger).

character_class col 1 = resource of the class (1 mana, 2 rage, 3 energy); spell_new col 40 = resource a
spell uses, col 41 = how much. The client shows it in the portrait ring: hero fields 10/11 (current /
max, S->C 0x9e) and the status packet 0x93 (level, hp, power, max hp, max power).

Our rules (the client has no tables for them):
  mana    max as stats.max_mana (100 + 60 a level + 15 per wisdom); regenerates as in the original, by wisdom and
          level, in a fight and out of it (stats.mana_regen)
  rage    max 100, starts at 20; +8 for each hit dealt, +4 for each hit taken; -3 a second out of a fight, down to 20
  energy  max 100, +10 a second
  power   the Flame Knight's second one (its skills: Creeping Death +30, Lightbringer +20...): max 100, starts at 0;
          hero fields 83 and 84
"""
import asyncio

import tables
from common import log

MANA, RAGE, ENERGY, FLAME = 1, 2, 3, 4
NAMES = {MANA: "mana", RAGE: "rage", ENERGY: "energy", FLAME: "power"}
FIELD, FIELD_MAX = 10, 11
FLAME_FIELD, FLAME_MAX = 83, 84           # the third bar of a Flame Knight (libGame 0x3f7030 bar, 0x36f044 numbers)
CLASS_POWER = {r[0]: r[1] for r in tables.load("character_class")[1]}
SPELLS = {r[0]: r for r in tables.load("spell_new")[1]}

RAGE_HIT, RAGE_HURT, RAGE_DECAY = 8, 4, 3
ENERGY_REGEN = 10
RAGE_REST = 20                 # out of a fight the morale goes down to 20, not further (wiki, Warrior)


def kind_of(c):
    return CLASS_POWER.get(c.get("kind", 1), MANA)


def max_of(c):
    if kind_of(c) != MANA:
        return 100 + talents_mods(c).get("max_power", (0, 0))[0]        # Berserk: "maximum Morale by 20"
    import stats
    return stats.max_mana(c)


def rage_rest(c):
    return RAGE_REST + talents_mods(c).get("rage_start", (0, 0))[0]     # Berserk: "default Morale by 30"


def flame_max(c):
    """The Flame Knight's second resource, "Power": 100, what the skills give and Corona's start are out of it."""
    return 100 + talents_mods(c).get("flame_max", (0, 0))[0]


def fields(c):
    """The Flame Knight's Power, among the hero's fields."""
    if c.get("kind") != 5:
        return {}
    import chat
    fight = getattr(chat.ONLINE.get(c.get("id")), "combat", None)
    return {FLAME_FIELD: fight.power.flame if fight is not None else flame_start(c), FLAME_MAX: flame_max(c)}


def flame_start(c):
    return talents_mods(c).get("flame_start", (0, 0))[0]            # Corona: "default Power by 30"


def talents_mods(c):
    import stats
    import talents
    return talents.mods(c, stats.combat_buffs(c))


def start_value(c):
    """Entering the world: rage empty, the others full."""
    return rage_rest(c) if kind_of(c) == RAGE else max_of(c)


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
        self.flame = flame_start(c) if c.get("kind") == 5 else 0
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
        if kind == FLAME and self.s.hero.get("kind") == 5:
            return self.flame >= amount
        return not amount or kind != self.kind or self.cur >= amount

    def pay(self, spell, c=None):
        kind, amount = cost(spell, c)
        self.gain(kind, -amount)

    def top(self, kind):
        return flame_max(self.s.hero) if kind == FLAME else self.max

    def gain(self, kind, n):
        """n points more (or less) of a resource, if the hero uses it."""
        c = self.s.hero
        if not n:
            return
        if kind == self.kind:
            self.set(self.cur + n)
        elif kind == FLAME and c.get("kind") == 5:
            was, self.flame = self.flame, max(0, min(int(self.flame + n), flame_max(c)))
            if was != self.flame:
                self.show_flame()

    def show_flame(self):
        import combat
        if self.s.hero.get("kind") == 5:
            self.s.send(0x9e, combat.value_update(self.s.hero_guid, fields(self.s.hero)), quiet=True)

    def on_hit_dealt(self):
        if self.kind == RAGE:
            self.set(self.cur + RAGE_HIT)

    def on_hit_taken(self):
        if self.kind == RAGE:
            self.set(self.cur + RAGE_HURT)

    def regen(self):
        """Mana restored in a second."""
        import stats
        c = self.s.hero
        return max(0, stats.mana_regen(c, talents_mods(c))) / stats.REGEN_PERIOD

    def reset(self):
        self.set(start_value(self.s.hero), send_max=True)
        self.flame = flame_start(self.s.hero) if self.s.hero.get("kind") == 5 else 0
        self.show_flame()

    async def loop(self):
        try:
            while True:
                await asyncio.sleep(1)
                c = getattr(self.s, "hero", None)
                if not c or c.get("hp", 1) <= 0:
                    continue
                cur, mx, fight = self.cur, max_of(c), self.in_combat()
                if c.get("kind") == 5 and not fight and self.flame < flame_start(c):
                    self.gain(FLAME, RAGE_DECAY)
                if self.kind == MANA and cur < mx:
                    self.rest += self.regen()
                    self.set(cur + int(self.rest))
                    self.rest %= 1
                elif self.kind == ENERGY and cur < mx:
                    self.set(cur + int(ENERGY_REGEN * (100 + talents_mods(c).get("vigor_regen", (0, 0))[0] * 10) / 100))
                elif self.kind == RAGE and not fight and cur != rage_rest(c):
                    self.set(max(rage_rest(c), cur - RAGE_DECAY) if cur > rage_rest(c) else cur + RAGE_DECAY)
        except asyncio.CancelledError:
            pass
        except Exception as e:  # noqa: BLE001
            log(f"GS power error: {e!r}")

    def stop(self):
        self.task.cancel()
