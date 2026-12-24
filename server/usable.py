"""Using items from the bag for the 4.2.5 client (ported from the 1.3 server).

The item tip's Use button (0x40f788 -> 0x4103d4) sends
  C->S 0x31b (0x592b68): u32 bag position, u64 item, then the target (0x33b090).
items col 58 = spell cast by the item, col 59 = when (1 = on use), col 16 = required level,
col 19/20 = spells the hero must know. The spell (spell_new) says what it does: col 16 casting time
(ms), col 17 cooldown (ms), col 31 duration (ms), col 32 tick interval (ms), effects col 33..37.
spell_effect: col 9 base value, col 10 random extra, col 11 misc, col 22 kind:
  "Health"                heals base + rand(0..extra)                       (healing potions)
  "Health by PCT"         heals base % of the max life
  "Power Recover"         mana potions: base + rand(0..extra) mana (only for the classes with mana)
  "Eat" / "Drink" / "Periodic Health" / "Periodic Health by PCT"   food: life (mana) every col 32 ms
                          for col 31 ms; food stops if the hero moves or fights
  "Modifier Attribute" (col 7 = 4) / "... by PCT" / "Modify Attribute Percent" (col 7 = 14)
                          scrolls and blessings: a buff for col 31 ms (auras.Auras.start_buff; the
                          numbers come from talents.mods). misc 25 strength, 26 agility, 27 stamina,
                          28 wisdom, 0 armor, 77/78 damage... Buffs are saved in hero["buffs"] (end
                          time) and come back after a new login.
  "META..." (col 7 = 17)  transformation (Lord Wardin's Armor): misc = the new look, for col 31 ms
  "Product"               spell_creation row of the spell (crafting.RECIPES): gift bags and Energy
                          Packets (no materials: the products, the bag is used up), synthesis books
                          and recipes (materials -> product; the book stays)
  "Mod Currency"          currency misc + base (currency.py; only the ones the client shows)
  "Teleport Spot"         teleport scrolls: cast bar (col 16, 6 s: S->C 0x24a; moving cancels it with
                          0x24d), then the hero goes to teleport_spot misc. The scroll is used up on arrival.
Items of class 12 (items col 1: Combatant's Truncheon, "(Permanent)" teleports) are not used up.
  "Reset Talent"          talents.on_reset
  "Learn Spell"           bonds, permits, handbooks (mounts.learn_spells_of), pets (pets.learn)
  "Capture mount"         traps, base = % chance, on the targeted wild mount (mounts.capture)
  "ChangeCap..."          tablets: misc 0 exhaustion (exhaustion.py), 2 Honor Points of today (arena.py); 1, the daily
                          arena points of older versions, does nothing: Excited Tablets are exchanged at an NPC
Other kinds (fireworks, change wands, summons, kites...) are not handled: the item stays in the bag.
The 1.3 sitting animation while eating (S->C 0x252 / 0x253) has no known 4.2.5 opcode yet.
"""
import asyncio
import random
import struct
import time

import castfx
import characters
import items
import tables
from common import log

SPELLS = {r[0]: r for r in tables.load("spell_new")[1]}
EFFECTS = {r[0]: r for r in tables.load("spell_effect")[1]}
ON_USE = 1
CAPTURE = "Capture mount"
OVER_TIME = ("Eat", "Drink", "Periodic Health")
BUFF_KINDS = (4, 14)        # spell_effect col 7: attribute modifier flat / PCT
CHANGE_CAP = 38             # spell_effect col 7
TOOL = 12                   # items col 1: reusable (Combatant's Truncheon, Teleport: Greenmont (Permanent))


def effects(spell):
    r = SPELLS.get(spell)
    return [EFFECTS[e] for e in (r[33:38] if r else []) if e in EFFECTS]


def item_effects(entry):
    r = items.ITEMS.get(entry)
    if r is None or r[59] != ON_USE:
        return []
    return effects(r[58])


def recipe(spell):
    """([(material, count)], [(item, count, chance in 10000)]) of a "Product" spell (spell_creation,
    see crafting.py), None without one."""
    import crafting
    return crafting.RECIPES.get(spell)


def of(s):
    if getattr(s, "usable", None) is None:
        s.usable = Usable(s)
    return s.usable


def use(s, fight, pos, item_id, target=0):
    """fight: the session's combat.Combat (the hero's life)."""
    of(s).on_use(fight, pos, item_id, target)


def parse(p):
    """u32 position, u64 item, target (0x33b090: u32, u64 guid, ...)"""
    pos, item = struct.unpack_from("<IQ", p)
    target = struct.unpack_from("<Q", p, 16)[0] if len(p) >= 24 else 0
    return pos, item, target


class Usable:
    def __init__(self, s):
        self.s = s
        self.cooldown = {}       # spell -> when it can be used again (monotonic)
        self.over_time = None    # food task
        self.eat_pos = None
        self.casting = None      # teleport scroll being cast
        self.cast_pos = None
        self.cast_spell = 0

    # ------------------------------------------------------------------ use
    def on_use(self, fight, pos, item_id, target):
        s, c = self.s, self.s.hero
        it = next((x for x in items.carried(c) if items.guid(x) == item_id), None)
        if it is None or it["slot"] != pos:
            log(f"GS use: item {item_id:#x} not at {pos}")
            return
        name = items.name(it["entry"])
        row = items.ITEMS[it["entry"]]
        spell = row[58]
        if row[59] != ON_USE or spell not in SPELLS:
            log(f"GS use {name}: not usable (spell {spell}, when {row[59]})")
            return
        import mounts
        teach = mounts.learn_spells_of(it["entry"])
        if teach:
            import pets
            pet = any(x in pets.PETS for x in teach)
            if pets.learn(s, teach) if pet else mounts.learn(s, teach, it["entry"]):
                items.take(s, it, 1)
            return
        if row[items.C_LEVEL] > c.get("level", 1):
            log(f"GS use {name}: needs level {row[items.C_LEVEL]}")
            return
        if fight.dead:
            return
        now = time.monotonic()
        if self.cooldown.get(spell, 0) > now:
            log(f"GS use {name}: cooldown, {self.cooldown[spell] - now:.0f} s left")
            return
        used = self.apply(fight, spell, it, target)
        if used is None:
            log(f"GS use {name}: spell {spell} {[e[22] for e in effects(spell)]} not handled")
            return
        if not used:
            return
        if SPELLS[spell][17]:
            self.cooldown[spell] = now + SPELLS[spell][17] / 1000
        if used == "now" and row[items.C_CLASS] != TOOL:
            items.take(s, it, 1)
        import achievements
        achievements.on_use(s, it["entry"])
        log(f"GS used {name} (spell {spell} {SPELLS[spell][3]})")

    def apply(self, fight, spell, it, target):
        """The spell's effects on the hero. "now": done, use the item up; "later": it is used up
        later (teleport) or already (gift bag); False: it cannot be used now; None: not handled."""
        s = self.s
        r = SPELLS[spell]
        done = None
        per_tick = pct_tick = mana_tick = 0
        eat = buff = False
        for e in effects(spell):
            desc, base, rnd, misc = str(e[22]), e[9], e[10], e[11]
            if not isinstance(base, int):
                continue
            if desc == "Health":
                got = fight.heal(base + random.randint(0, max(rnd, 0)))
                log(f"GS   life +{got}")
                done = "now"
            elif desc.startswith("Health by PCT"):
                got = fight.heal(fight.max_hp * base // 100)
                log(f"GS   life +{got} ({base}%)")
                done = "now"
            elif desc.startswith("Power Recover") and not desc.startswith("Power Recover by"):
                import power
                pw = fight.power
                if pw.kind != power.MANA:
                    log("GS   mana potion: this class has no mana")
                    return False
                pw.set(pw.cur + base + random.randint(0, max(rnd, 0)))
                done = "now"
            elif desc.startswith(OVER_TIME):
                if desc.startswith("Periodic Health by PCT"):
                    pct_tick += base
                elif desc.startswith("Drink"):
                    mana_tick += base
                else:
                    per_tick += base
                eat = eat or desc.startswith(("Eat", "Drink"))
                done = "now"
            elif desc.startswith("Change") and e[7] == CHANGE_CAP:
                import arena
                import exhaustion
                if misc == 0:
                    ok = exhaustion.change(s, base)
                elif misc == 2 and base < 0:
                    ok = arena.ease_honor(s, -base)
                else:
                    log(f"GS   cap {misc}: not in this version of the game, not used")
                    return False
                if not ok:
                    return False
                done = "now"
            elif e[7] in BUFF_KINDS and r[31] > 0 and base:
                import arena
                if spell == arena.VALOR_TABLETS and arena.honor_bonus(s.hero) > base:
                    return False                    # "cannot be used after using Honor Tablets"
                buff = True
                done = "now"
            elif e[7] == 17 and r[31] > 0:          # transformation (auras.Auras.morph)
                buff = True
                done = "now"
            elif desc.startswith("Product"):
                rec = recipe(spell)
                if rec is None:
                    continue
                if not self.produce(it, *rec):
                    return False
                done = "later"
            elif desc.startswith("Mod Currency"):
                import currency
                if misc not in currency.FIELDS:
                    log(f"GS   {currency.name(misc)}: no field in the client, not used")
                    return False
                currency.give(s, misc, base, "item used")
                done = "now"
            elif desc.startswith("Teleport Spot"):
                import teleport
                spot = teleport.SPOTS.get(misc)
                if spot is None or self.casting is not None:
                    return False
                self.start_teleport(spell, it, spot, r[16])
                done = "later"
            elif desc.startswith("Reset Talent"):
                import talents
                talents.on_reset(s)
                done = "now"
            elif desc == CAPTURE:
                import mounts
                if not mounts.capture(s, target, base):
                    return False
                done = "now"
        if buff:
            secs = r[31] / 1000
            fight.auras.start_buff(spell, secs)
            c = s.hero
            c["buffs"] = [b for b in saved_buffs(c) if b["spell"] != spell] + \
                [{"spell": spell, "until": time.time() + secs}]
            characters.update(c["id"], buffs=c["buffs"])
        if per_tick or pct_tick or mana_tick:
            self.start_over_time(fight, per_tick, pct_tick, mana_tick, (r[32] or 2000) / 1000,
                                 (r[31] or 10000) / 1000, eat)
        return done

    def produce(self, it, materials, products):
        """Gift bags (no materials: the bag is used up) and synthesis books (the materials are used
        up, the book stays)."""
        s, c = self.s, self.s.hero
        missing = [(e, n) for e, n in materials if items.count_of(c, e) < n]
        if missing:
            log(f"GS   missing: {', '.join(f'{items.name(e)} x{n}' for e, n in missing)}")
            return False
        got = [(e, n) for e, n, chance in products if random.randrange(10000) < (chance or 10000)]
        used_cells = {x["slot"] for x in c.get("bag", [])}
        free = sum(1 for i in items.bag_range(c) if i not in used_cells)
        if free + (not materials and it.get("count", 1) == 1) < len(got):
            log(f"GS   {len(got)} free bag cells needed")
            return False
        if not materials:
            items.take(s, it, 1)         # first, so that its cell is free
        for e, n in materials:
            for x in sorted((x for x in items.carried(c) if x["entry"] == e), key=lambda x: x.get("count", 1)):
                k = min(n, x.get("count", 1))
                items.take(s, x, k)
                n -= k
                if not n:
                    break
        for e, n in got:
            items.give(s, e, n)
            log(f"GS   made: {items.name(e)} x{n}")
        return True

    # ------------------------------------------------------------------ teleport scrolls
    def start_teleport(self, spell, it, spot, cast_ms):
        s = self.s
        import combat
        tgt = combat.target_struct(s.hero_guid, tuple(s.hero["pos"]))
        if cast_ms:
            castfx.start(s, s.hero_guid, spell, cast_ms, tgt)
        x, _, z = s.hero["pos"]
        self.cast_pos, self.cast_spell = (x, z), spell
        log(f"GS   teleport to {spot[1]} in {cast_ms / 1000:.0f} s")

        async def run():
            try:
                await asyncio.sleep(cast_ms / 1000)
            except asyncio.CancelledError:
                return
            self.casting = None
            castfx.go(s, s.hero_guid, spell, tgt)
            if it in s.hero.get("bag", []) and items.ITEMS[it["entry"]][items.C_CLASS] != TOOL:
                items.take(s, it, 1)
            import teleport
            teleport.go(s, spot[2], spot[3:6])
            log(f"GS   teleported to {spot[1]} (map {spot[2]})")
        self.casting = asyncio.ensure_future(run())

    def on_move(self):
        """Moving cancels a teleport being cast and stops eating."""
        x, _, z = self.s.hero.get("pos", [0, 0, 0])
        if self.casting is not None and self.cast_pos:
            if (x - self.cast_pos[0]) ** 2 + (z - self.cast_pos[1]) ** 2 > 1.0:
                self.casting.cancel()
                self.casting = None
                castfx.stop(self.s, self.s.hero_guid, self.cast_spell)
                log("GS teleport cancelled (the hero moved)")
        if self.over_time is not None and getattr(self.over_time, "eat", False) and self.eat_pos:
            if (x - self.eat_pos[0]) ** 2 + (z - self.eat_pos[1]) ** 2 > 1.0:
                self.stop_over_time("the hero moved")

    # ------------------------------------------------------------------ food
    def start_over_time(self, fight, per_tick, pct_tick, mana_tick, interval, secs, eat):
        self.stop_over_time()
        x, _, z = self.s.hero["pos"]
        self.eat_pos = (x, z)
        self.over_time = asyncio.ensure_future(
            self._over_time(fight, per_tick, pct_tick, mana_tick, interval, secs))
        self.over_time.eat = eat

    def stop_over_time(self, why=""):
        if self.over_time is not None and not self.over_time.done():
            self.over_time.cancel()
            if why:
                log(f"GS   food stopped ({why})")
        self.over_time = None

    async def _over_time(self, fight, per_tick, pct_tick, mana_tick, interval, secs):
        import power
        eat = getattr(asyncio.current_task(), "eat", False)
        try:
            for _ in range(max(1, int(secs / interval))):
                await asyncio.sleep(interval)
                if fight.dead or (eat and fight.aggro):
                    log("GS   food stopped (fight)")
                    break
                pw = fight.power
                if mana_tick and pw.kind == power.MANA and pw.cur < power.max_of(self.s.hero):
                    pw.set(pw.cur + mana_tick)
                if fight.hp < fight.max_hp and (per_tick or pct_tick):
                    fight.heal(per_tick + fight.max_hp * pct_tick // 100)
        except asyncio.CancelledError:
            pass
        finally:
            if self.over_time is asyncio.current_task():
                self.over_time = None


# ---------------------------------------------------------------------- saved buffs
def saved_buffs(c):
    now = time.time()
    return [b for b in c.get("buffs", []) if isinstance(b, dict) and b.get("until", 0) > now
            and b.get("spell") in SPELLS]


def restore(s, fight):
    """Entering the world: the item buffs still running (icons and numbers) come back."""
    c = s.hero
    left = saved_buffs(c)
    if left != c.get("buffs", []):
        c["buffs"] = left
        characters.update(c["id"], buffs=left)
    now = time.time()
    for b in left:
        if b["spell"] not in fight.auras.buffs:
            fight.auras.start_buff(b["spell"], b["until"] - now)
