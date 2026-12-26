"""Using items from the bag for the 4.2.5 client (ported from the 1.3 server).

The item tip's Use button (0x40f788 -> 0x4103d4) sends
  C->S 0x31b (0x592b68): u32 bag position, u64 item, then the target (0x33b090).
items col 58 = spell cast by the item, col 59 = when (1 = on use), col 16 = required level,
col 19/20 = spells the hero must know. The spell (spell_new) says what it does: col 16 casting time
(ms), col 17 cooldown (ms), col 31 duration (ms), col 32 tick interval (ms), effects col 33..37.
spell_effect: col 9 base value, col 10 random extra, col 11 misc, col 22 kind:
  "Health"                heals base + rand(0..extra)                       (healing potions)
  "Health by PCT"         heals base / 100 % of the max life (1500 = 15%: the texts of the items)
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
Every other kind (fireworks, balls, change wands, kites, mounts for some days, gifts for a friend, damage...)
is in itemfx.py. What an item needs: its level, the spell of col 19, its days (col 86, counted from the first
use for the items that did nothing before), its cooldowns (col 61 its own, col 62/63 the one of its group, in s).
The 1.3 sitting animation while eating (S->C 0x252 / 0x253) has no known 4.2.5 opcode yet.
"""
import asyncio
import random
import struct
import time

import castfx
import characters
import items
import racial
import tables
from common import log

SPELLS = {r[0]: r for r in tables.load("spell_new")[1]}
EFFECTS = {r[0]: r for r in tables.load("spell_effect")[1]}
ON_USE = 1
CAPTURE = "Capture mount"
TICKS = (2, 5, 6, 21, 22, 74, 75)      # spell_effect col 7 of the auras that give life or mana again and again
BUFF_KINDS = (4, 14)        # spell_effect col 7: attribute modifier flat / PCT
CHANGE_CAP = 38             # spell_effect col 7
TOOL = 12                   # items col 1: reusable (Combatant's Truncheon, Teleport: Greenmont (Permanent))
KEPT = (TOOL, 10, 14)       # not used up: also the items of the quests and the mounts for some days
OWN_AURAS = (*TICKS, *BUFF_KINDS, 17, CHANGE_CAP)


def effects(spell):
    r = SPELLS.get(spell)
    return [EFFECTS[e] for e in (r[33:38] if r else []) if e in EFFECTS]


def item_effects(entry):
    r = items.ITEMS.get(entry)
    if r is None or r[59] != ON_USE:
        return []
    return effects(r[58])


def own(e):
    """An effect that apply() does."""
    desc = str(e[22])
    if e[4] not in (0, 1, 6):                                # somebody else (a group, an enemy)
        return desc.startswith(("Capture", "Product"))
    if desc.startswith(("Power Recover by", "META")) and e[6] != 1:
        return False
    return e[7] in OWN_AURAS if e[6] == 1 else \
        desc.startswith(("Health", "Power Recover", "Product", "Mod Currency", "Teleport Spot", "Reset Talent", "Capture",
                         "Change"))


def knows(c, spell):
    """Has the hero this spell, of any rank (spell_new col 29 = the first one)?"""
    import mounts
    import skills
    import talents
    have = {*mounts.learned(c), *skills.known(c), *talents.spells(c)}
    first = {SPELLS[x][29] or x for x in have if x in SPELLS}
    return spell in have or (SPELLS[spell][29] or spell) in first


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
        self.watch = None        # what the cast being done is on (channel)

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
        import itemfx
        import packages
        if row[items.C_CLASS] == packages.BOX and spell not in SPELLS:
            why = self.refused(fight, it, row, spell)
            if why:
                itemfx.say(s, why)
            elif not fight.dead:
                packages.open_box(s, it)
            return
        import quests
        if it["entry"] in quests.START_ITEMS and not fight.dead and quests.of(s).read_item(it["entry"]):
            return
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
        if fight.dead:
            return
        if quests.of(s).uses(spell) and (row[items.C_CLASS] == items.C_QUEST or spell in itemfx.CLOSED) \
                and not itemfx.in_match(s):
            self.for_quest(fight, it, spell)
            return
        why = self.refused(fight, it, row, spell) or itemfx.refused(s, spell)
        if why:
            log(f"GS use {name}: {why}")
            itemfx.say(s, why)
            return
        left = self.wait(row, spell)
        if left > 0:
            log(f"GS use {name}: cooldown, {left:.0f} s left")
            castfx.failed(s, spell, castfx.NOT_READY)
            return
        if self.casting is not None:
            return
        on = fight if self.simple(spell) else itemfx.aim(fight, spell, target)
        if on is None:
            return
        ms = SPELLS[spell][16]
        if ms and not any(e[7] == 17 and e[6] != 1 for e in effects(spell)) and spell not in mounts.MOUNT_SPELLS:
            self.start_cast(fight, spell, on, ms / 1000, lambda: self.finish(fight, it, spell, on, target))
        else:
            self.finish(fight, it, spell, on, target)

    def refused(self, fight, it, row, spell):
        """Why this item cannot be used by this hero (a text), "" if it can."""
        import mounts
        c = self.s.hero
        if row[items.C_LEVEL] > c.get("level", 1):
            return f"You need to be level {row[items.C_LEVEL]}."
        if fight.stunned:
            return "You cannot do that now."
        if row[19] in SPELLS and not knows(c, row[19]):
            return f"You need {mounts.spell_title(row[19])} first."
        if it.get("until", float("inf")) < time.time() and it.get("used"):
            return "This item has expired."
        return ""

    def wait(self, row, spell):
        """Seconds before this item can be used again."""
        ends = [self.cooldown.get(k, 0) for k in (spell, ("item", row[0]), ("group", row[62] or -row[0]))]
        return max(ends) - time.monotonic()

    def start_cooldown(self, row, spell):
        now = time.monotonic()
        longest = 0
        for key, secs in ((spell, SPELLS[spell][17] / 1000), (("item", row[0]), row[61]), (("group", row[62]), row[63])):
            if secs and key != ("group", 0):
                self.cooldown[key] = now + secs
                longest = max(longest, secs)
        if longest:
            castfx.cooldown(self.s, spell, int(longest * 1000))

    def simple(self, spell):
        """Only effects of apply(), on the hero: the others are in itemfx.py."""
        import itemfx
        import mounts
        if spell in itemfx.SCRIPTS or spell in mounts.MOUNT_SPELLS:
            return False
        real = [e for e in effects(spell) if e[7] and not (e[7] in BUFF_KINDS and not e[9])]
        return bool(real) and all(own(e) for e in real)

    def for_quest(self, fight, it, spell):
        """The item of a running quest: it does what the quest says and stays in the bag."""
        import itemfx
        import quests

        def done():
            itemfx.show(fight, spell)
            quests.of(self.s).on_use(spell)
        ms = SPELLS[spell][16]
        if ms and self.casting is None:
            self.start_cast(fight, spell, fight, ms / 1000, done)
        elif not ms:
            done()

    def finish(self, fight, it, spell, on, target):
        """The item does what it has to do; then it is used up, unless it is one that stays."""
        import itemfx
        s = self.s
        if fight.dead or not any(x is it for x in items.carried(s.hero)):
            return
        entry = it["entry"]
        row = items.ITEMS[entry]
        name = items.name(entry)
        if self.simple(spell):
            used = self.apply(fight, spell, it, target)
            if used == "now":
                itemfx.show(fight, spell)
        else:
            if on is not fight and not itemfx.still_there(fight, spell, on):
                return
            used = itemfx.use(fight, spell, on, entry)
            if used == "now":
                self.apply_ticks(fight, spell)
        if used is None:
            log(f"GS use {name}: spell {spell} {[e[22] for e in effects(spell)]} not handled")
            itemfx.say(s, f"{name}: nothing happens here.")
            return
        if not used:
            return
        self.start_cooldown(row, spell)
        if row[items.C_DURATION] and it.get("until") and not it.get("used"):
            if it["until"] < time.time():            # its days went by when it could not be used yet
                it["until"] = time.time() + row[items.C_DURATION]
            it["used"] = True
            items.save(s.hero)
        if used == "used up" or used == "now" and row[items.C_CLASS] not in KEPT:
            items.take(s, it, 1)
        import achievements
        import quests
        quests.of(s).on_use(spell)
        achievements.on_use(s, entry)
        log(f"GS used {name} (spell {spell} {SPELLS[spell][3]})")

    def apply(self, fight, spell, it, target):
        """The spell's effects on the hero. "now": done, use the item up; "later": it is used up
        later (teleport) or already (gift bag); False: it cannot be used now; None: not handled."""
        import itemfx
        s = self.s
        r = SPELLS[spell]
        done = None
        buff = False
        for e in effects(spell):
            desc, base, rnd, misc = str(e[22]), e[9], e[10], e[11]
            if not isinstance(base, int):
                continue
            if desc == "Health":
                got = fight.heal(base + random.randint(0, max(rnd, 0)))
                log(f"GS   life +{got}")
                done = "now"
            elif desc.startswith("Health by PCT"):
                got = fight.heal(fight.max_hp * base // 10000)
                log(f"GS   life +{got} ({base / 100:g}%)")
                done = "now"
            elif desc.startswith("Power Recover") and not desc.startswith("Power Recover by"):
                import power
                pw = fight.power
                if pw.kind != power.MANA:
                    log("GS   mana potion: this class has no mana")
                    itemfx.say(s, "Your class does not use mana.")
                    return False
                pw.set(pw.cur + base + random.randint(0, max(rnd, 0)))
                done = "now"
            elif e[6] == 1 and e[7] in TICKS:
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
                if not itemfx.currency(s, misc, base):
                    return False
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
            remember(s, spell, secs)
        if done == "now":
            self.apply_ticks(fight, spell)
        return done

    def apply_ticks(self, fight, spell):
        """Food, drinks, ciders: life and mana again and again. The % are in hundredths."""
        r = SPELLS[spell]
        level = self.s.hero.get("level", 1)
        life = life_pct = mana = mana_pct = 0
        eat = False
        for e in effects(spell):
            if e[6] != 1 or e[7] not in TICKS:
                continue
            if e[7] == 21:
                life_pct += e[9]
            elif e[7] == 22:
                mana_pct += e[9]
            elif e[7] == 6:
                mana += e[9]
            elif e[7] == 74:
                life += e[9] + level * e[11]
            elif e[7] == 75:
                mana += e[9] + level * e[11]
            else:
                life += e[9]
            eat = eat or e[7] in (5, 6)
        if life or life_pct or mana or mana_pct:
            self.start_over_time(fight, life, life_pct, mana, mana_pct, (r[32] or 2000) / 1000,
                                 (r[31] or 10000) / 1000, eat)

    def produce(self, it, materials, products):
        """Gift bags (no materials: the bag is used up) and synthesis books (the materials are used
        up, the book stays)."""
        import itemfx
        s, c = self.s, self.s.hero
        missing = [(e, n) for e, n in materials if items.count_of(c, e) < n]
        if missing:
            log(f"GS   missing: {', '.join(f'{items.name(e)} x{n}' for e, n in missing)}")
            itemfx.say(s, "You still need: " + ", ".join(f"{items.name(e)} x{n}" for e, n in missing) + ".")
            return False
        got = [(e, n) for e, n, chance in products if random.randrange(10000) < (chance or 10000)]
        leaving = [it["entry"]] if not materials and it.get("count", 1) == 1 else []
        if not items.fits(c, [e for e, _ in got], leaving):
            log(f"GS   {len(got)} free bag cells needed")
            itemfx.say(s, "Your bag is full.")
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

    # ------------------------------------------------------------------ cast bars
    def start_cast(self, fight, spell, on, secs, done):
        """The cast bar of an item (bandages: the time of the care); moving cancels it."""
        import combat
        import itemfx
        s = self.s
        castfx.start(s, s.hero_guid, spell, int(secs * 1000), combat.target_struct(itemfx.guid_of(on), itemfx.pos_of(on)))
        x, _, z = s.hero["pos"]
        self.cast_pos, self.cast_spell = (x, z), spell

        async def run():
            try:
                await asyncio.sleep(secs)
            except asyncio.CancelledError:
                return
            self.casting = None
            if fight.dead or fight.stunned:
                castfx.stop(s, s.hero_guid, spell)
                return
            done()
        self.casting = asyncio.ensure_future(run())

    def channel(self, fight, spell, on, secs, interval, tick):
        """Something done again and again while the hero stands still."""
        async def ticks():
            for _ in range(max(1, round(secs / interval))):
                await asyncio.sleep(interval)
                if self.watch is not on or on.dead:
                    return
                tick()
        self.watch = on
        on.auras.show(on.hero_guid(), spell, secs * 1000)

        def end():
            self.watch = None
            castfx.stop(self.s, self.s.hero_guid, spell)
            on.auras.hide(on.hero_guid(), spell)
        self.channel_end = end
        self.start_cast(fight, spell, on, secs, end)
        fight.auras.spawn(ticks())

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
                if self.watch is not None:
                    self.channel_end()
                log("GS use of an item cancelled (the hero moved)")
        if self.over_time is not None and getattr(self.over_time, "eat", False) and self.eat_pos:
            if (x - self.eat_pos[0]) ** 2 + (z - self.eat_pos[1]) ** 2 > 1.0:
                self.stop_over_time("the hero moved")

    # ------------------------------------------------------------------ food
    def start_over_time(self, fight, per_tick, pct_tick, mana_tick, mana_pct, interval, secs, eat):
        self.stop_over_time()
        if eat:
            part = racial.time(self.s.hero, racial.FOOD)
            interval, secs = interval * part, secs * part
        x, _, z = self.s.hero["pos"]
        self.eat_pos = (x, z)
        self.over_time = asyncio.ensure_future(
            self._over_time(fight, per_tick, pct_tick, mana_tick, mana_pct, interval, secs))
        self.over_time.eat = eat

    def stop_over_time(self, why=""):
        if self.over_time is not None and not self.over_time.done():
            self.over_time.cancel()
            if why:
                log(f"GS   food stopped ({why})")
        self.over_time = None

    async def _over_time(self, fight, per_tick, pct_tick, mana_tick, mana_pct, interval, secs):
        import power
        eat = getattr(asyncio.current_task(), "eat", False)
        try:
            for _ in range(max(1, int(secs / interval))):
                await asyncio.sleep(interval)
                if fight.dead or (eat and fight.aggro):
                    log("GS   food stopped (fight)")
                    break
                pw = fight.power
                if (mana_tick or mana_pct) and pw.kind == power.MANA and pw.cur < power.max_of(self.s.hero):
                    pw.set(pw.cur + mana_tick + power.max_of(self.s.hero) * mana_pct // 10000)
                if fight.hp < fight.max_hp and (per_tick or pct_tick):
                    fight.heal(per_tick + fight.max_hp * pct_tick // 10000)
        except asyncio.CancelledError:
            pass
        finally:
            if self.over_time is asyncio.current_task():
                self.over_time = None


# ---------------------------------------------------------------------- saved buffs
def remember(s, spell, secs):
    """The buff of an item is still there after a new login."""
    c = s.hero
    c["buffs"] = [b for b in saved_buffs(c) if b["spell"] != spell] + [{"spell": spell, "until": time.time() + secs}]
    characters.update(c["id"], buffs=c["buffs"])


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
