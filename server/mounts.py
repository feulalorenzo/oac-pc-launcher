"""Mounts (as in the 1.3 server): riding permit of the race, bond items, summoning.

How it works in the game:
  1. Permit: "<race>'s Riding Permission" items (class 14/1, e.g. 7518 humans) teach the passive
     "<race>'s Riding Permission" (skillset 102: 6995 humans, 6996 elves, 6997 orcs, 6998 undead,
     7393 Mendel). Every hero is born with the one of its own race; the permits of the other races (Nick's
     shop, Black Market) open their riding skills and their mounts to it (Fandom wiki, "Riding Skill",
     "Mounts" and the pages of the races).
  1b. Riding skill I..IV (levels 20, 40, 60, 70) of a race: needs its permit, then the skill before it
     (items col 19). Each one also teaches "Any one of Riding Skill N", what the mounts of no race ask for.
  2. Bond: "Bond: X" items (class 14/0) cast "Learn X": effect "Learn Spell", misc = the mount's spell
     (skillset 101, Spells -> Mount tab). items col 19 = spell needed first (the riding skill of the
     race, "Human's Riding Skill I" from item 7461, ...).
  3. Summon: casting the mount spell. What the mount needs was asked when it was learned (the prizes of
     the achievements need nothing: wiki, "Mounts"). The items of class 14/2 ("(Limited Time)", arena
     emblems) are the mount themselves: using them summons it, and they last some days.
     Effect "MOUNT: <base..., misc: model" misc = mountprototype, "MOUNT: Speedup" base = % speed.
     The casting time is spell_new col 16: S->C 0x24a (bar and gesture), 0x24b when done, 0x24d if the
     hero moves (castfx.py).
  Casting it again, attacking, dying, any cast bar (gathering, using something...) and any teleport get the hero off:
  the client does it by itself, the server tells everybody (or the others would go on seeing the mount).

  Catching: a "Capture Trap" (effect "Capture mount", base = % chance) used on a wild mount
  ("Trappable Mount", wildmounts.py) puts its bond item in the bag.

Packets (4.2.5):
  S->C 0x900 (0x54f054 -> 0x306824)  u64 unit, u32 mountprototype, 4 x u32 0   on the mount
                                    (1.3 0x750; the model comes from the mountprototype table cache)
  S->C 0x901 (0x54f9a8)              u64 unit: off the mount (unit vtable +0xc0)  (1.3 0x751)
  hero field 20 (S->C 0x9e) = extra speed (float; speed = 6 x (1 + field))
  learned spells: the whole spell list again (0x246)
"""
import asyncio
import os
import random
import struct

import castfx
import arena
import characters
import racial
import tables
from common import log

SPELLS = {r[0]: r for r in tables.load("spell_new")[1]}
EFFECTS = {r[0]: r for r in tables.load("spell_effect")[1]}
ITEMS = {r[0]: r for r in tables.load("items")[1]}
SKILLSET_MOUNT, SKILLSET_RIDING = 101, 102
SPEED_FIELD = 20
SPEEDUP = 16                    # spell_effect col 7
MOUNT, DISMOUNT = 0x900, 0x901
CAST_MS = 16                    # spell_new: casting time (3, 2.5 or 2 s for the mounts)

# race (character_race) -> (permit spell, word in the names)
PERMITS = {0: (6995, "Human"), 1: (6996, "Elf"), 2: (6997, "Orc"), 3: (6998, "Undead"), 7: (7393, "Mendel")}
PERMIT_SPELLS = {v[0]: k for k, v in PERMITS.items()}
MECHANICAL = 11714              # "Mechanical riding skill" (item 9607), in the skill set of nothing else


def _effects(spell):
    r = SPELLS.get(spell)
    return [EFFECTS[e] for e in (r[33:38] if r else []) if e in EFFECTS]


STABILITY = {}          # spell -> % of the blows that do not throw the rider off ("drop resist PCT")


def _mounts():
    """spell -> (mountprototype, % speed)"""
    out = {}
    used = {r[58] for r in ITEMS.values() if r[1] == 14 and r[59] == 1}     # the items that are a mount
    for sid, r in SPELLS.items():
        if r[1] != SKILLSET_MOUNT and sid not in used:
            continue
        proto = speed = None
        for e in _effects(sid):
            if str(e[22]).startswith("MOUNT: <base"):
                proto = e[11]
                STABILITY[sid] = e[9]
            elif str(e[22]).startswith("MOUNT: Speedup"):
                speed = e[9]
        if proto:
            out[sid] = (proto, speed or 0)
    return out


MOUNT_SPELLS = _mounts()
ARENA_MOUNTS = {7078, 11006}    # emblems of the Battlefront Champion: "You can ride it in the Arena"


def learn_spell_of(entry):
    """Spell taught by an item ("Learn Spell" effect), or None."""
    r = ITEMS.get(entry)
    if r is None:
        return None
    for e in _effects(r[58]):
        if str(e[22]).startswith("Learn Spell") and e[11] in SPELLS:
            return e[11]
    return None


def f2u(x):
    return struct.unpack("<I", struct.pack("<f", x))[0]


def rank_of(spell):
    """"Riding Skill II" of "Orc 's Riding Skill II", None for the other spells."""
    r = SPELLS.get(spell)
    if r is None or "Riding Skill" not in r[3] or r[3].startswith("Learn"):
        return None
    return r[3][r[3].index("Riding Skill"):].strip()


ANY_RANK = {rank_of(x): x for x, r in SPELLS.items() if rank_of(x) and r[3].startswith("Any one of")}


def learned(c):
    """The spells the hero learned from items, with the permit it is born with."""
    out = [x for x in c.get("learned", []) if x in SPELLS]
    own = PERMITS.get(c.get("race", 0), (0,))[0]
    more = [own] if own in SPELLS else []
    more += [ANY_RANK[rank_of(x)] for x in out if rank_of(x) in ANY_RANK]      # learned with the skill of a race
    return out + [x for x in dict.fromkeys(more) if x not in out]


def can_learn(c, spell):
    r = SPELLS.get(spell)
    if r is None or spell in learned(c):
        return False
    import crafting
    import itemfx
    import skills
    if r[1] in crafting.SKILLSETS or spell in crafting.RECIPES:
        return True                     # professions and recipes (crafting.py)
    return r[1] in (SKILLSET_MOUNT, SKILLSET_RIDING) or spell in ANY_RANK.values() or spell == MECHANICAL \
        or spell in itemfx.LEARNED or spell in skills.BOOKS.values()


def learn_spells_of(entry):
    """All the spells an item teaches ("Learn Spell" effects; a profession handbook teaches the
    profession and its first recipe)."""
    r = ITEMS.get(entry)
    if r is None:
        return []
    return [e[11] for e in _effects(r[58]) if str(e[22]).startswith("Learn Spell") and e[11] in SPELLS]


def has_required(c, entry):
    """items col 19: spell needed to use the item (e.g. "Human's Riding Skill I" for a horse's bond;
    "Any one of Riding Skill I": the riding skill I of any race)."""
    req = ITEMS.get(entry, [0] * 20)[19]
    return not req or req not in SPELLS or req in learned(c)


def spell_title(spell):
    """The name the client shows ("Riding Permit for Humans")."""
    import itemfx
    r = SPELLS[spell]
    rank = rank_of(spell)
    return (itemfx.TEXTS.get(r[5], "") or r[3]) + (" " + rank.split()[-1] if rank else "")


def learn(s, spells, entry=0):
    """An item taught spells: saved, and the spell list sent again. True if one was learned."""
    import chat
    import skills
    c = s.hero
    if isinstance(spells, int):
        spells = [spells]
    level = ITEMS[entry][16] if entry else 0
    if entry and all(x in skills.BOOKS for x in spells):
        spells = [skills.BOOKS[x] for x in spells]
        level = max(level, *(SPELLS[x][skills.C_LEVEL] for x in spells))
        mine = next((s for s in skills.from_talents(c) if skills.same(s, spells[0])), None)
        if mine is None:                    # the talent gives the first rank, the one that the book asks for
            log(f"GS {items_name(entry)}: the talent is needed")
            chat.system(s, f"You need the talent that gives {spell_title(spells[0])} first.")
            return False
        if SPELLS[mine][skills.C_RANK] >= SPELLS[spells[0]][skills.C_RANK]:
            chat.system(s, f"You already know {spell_title(mine)}, rank {SPELLS[mine][skills.C_RANK]}.")
            return False
    if all(x in learned(c) for x in spells):
        log(f"GS {items_name(entry)}: already known")
        chat.system(s, f"You already know {spell_title(spells[0])}.")
        return False
    if level > c.get("level", 1):
        log(f"GS {items_name(entry)}: level {level} is needed")
        chat.system(s, f"You need to be level {level}.")
        return False
    if entry and spells[0] not in skills.OURS and not has_required(c, entry):
        req = spell_title(ITEMS[entry][19])
        log(f"GS {items_name(entry)}: {req} is needed")
        chat.system(s, f"You need {req} first.")
        return False
    new = [x for x in spells if can_learn(c, x)]
    if not new:
        log(f"GS {items_name(entry)}: cannot be learned ({[SPELLS[x][3] for x in spells]})")
        chat.system(s, "This no longer teaches anything.")
        return False
    c["learned"] = learned(c) + new
    characters.update(c["id"], learned=c["learned"])
    s.send(0x246, skills.spell_init(c))
    import combat
    import crafting
    if crafting.fields(c):
        s.send(0x9e, combat.value_update(s.hero_guid, crafting.fields(c)))
    of_rank = f", rank {SPELLS[new[0]][skills.C_RANK]}" if new[0] in skills.OURS else ""
    chat.system(s, f"You have learned {spell_title(new[0])}{of_rank}.")
    log("GS learned " + ", ".join(f"{SPELLS[x][3]} ({x})" for x in new))
    return True


def items_name(entry):
    import items
    return items.name(entry)


def spell_go(s, spell):
    """The spell is done (its gesture and visual effect, on the hero)."""
    import combat
    g = s.hero_guid
    castfx.go(s, g, spell, combat.target_struct(g, tuple(s.hero["pos"])), [g])


class Mounts:
    def __init__(self, s):
        self.s = s
        self.mounted = None
        self.casting = None      # the mount being summoned: (spell, x, z, task)

    def on_cast(self, spell):
        """True if the spell is a mount (handled here)."""
        if spell not in MOUNT_SPELLS:
            return False
        if self.mounted:
            self.dismount("cast again")
            return True
        if self.casting:
            return True
        if spell not in learned(self.s.hero):
            log(f"GS mount {spell} not known")
        elif arena.match_of(self.s) is not None:
            log("GS mount: not in an arena")
        elif not self.refused():
            self.start_cast(spell)
        return True

    def use(self, spell):
        """An item that is a mount (class 14/2). False: not now."""
        if self.mounted:
            self.dismount("used again")
            return True
        if self.casting or arena.match_of(self.s) is not None and spell not in ARENA_MOUNTS:
            return False
        if self.refused():
            return False
        self.start_cast(spell)
        return True

    def refused(self):
        """No mount in the middle of a fight: the client says so."""
        import gs
        import teleport
        if not gs.fight(self.s).fighting:
            return False
        log("GS mount: not during a fight")
        teleport.in_combat(self.s)
        return True

    def on_hit(self):
        """The hero was hit: the summoning stops, and the mount may throw it off ("the chance of falling from your mount is
        determined by the Stability of the mount", String_Menu 8242: a stability of 30 holds 30 blows out of 100)."""
        self.cancel_cast("the hero was hit")
        if self.mounted and random.random() * 100 >= STABILITY.get(self.mounted, 0):
            self.dismount("thrown off by a blow")

    def start_cast(self, spell):
        """The summoning: cast bar and gesture (0x24a), then the mount. Moving cancels it."""
        x, _, z = self.s.hero["pos"]
        ms = int(SPELLS[spell][CAST_MS] * racial.time(self.s.hero, racial.MOUNTS))
        if not ms:
            spell_go(self.s, spell)
            self.mount(spell)
            return
        import combat
        g = self.s.hero_guid
        castfx.start(self.s, g, spell, ms, combat.target_struct(g, tuple(self.s.hero["pos"])))
        self.casting = (spell, x, z, asyncio.ensure_future(self.finish_cast(spell, ms / 1000)))
        log(f"GS summoning {SPELLS[spell][3]} ({ms / 1000:.1f} s)")

    async def finish_cast(self, spell, secs):
        await asyncio.sleep(secs)
        self.casting = None
        fight = getattr(self.s, "combat", None)
        if fight is not None and (fight.dead or fight.fighting):
            castfx.stop(self.s, self.s.hero_guid, spell)
            return
        spell_go(self.s, spell)
        self.mount(spell)

    def cancel_cast(self, why, tell=True):
        if self.casting is None:
            return
        spell, _, _, task = self.casting
        self.casting = None
        task.cancel()
        if tell:
            castfx.stop(self.s, self.s.hero_guid, spell)
        log(f"GS summoning of {SPELLS[spell][3]} cancelled ({why})")

    def on_move(self):
        if self.casting:
            x, _, z = self.s.hero["pos"]
            if (x - self.casting[1]) ** 2 + (z - self.casting[2]) ** 2 > 1.0:
                self.cancel_cast("the hero moved")

    def bonus_speed(self):
        """% speed of the mount plus the buffs on the hero (pets, blessings)."""
        import auras
        import talents
        fight = getattr(self.s, "combat", None)
        buffs = talents.passives(self.s.hero) + fight.auras.active_buffs() if fight is not None else []
        return (MOUNT_SPELLS[self.mounted][1] if self.mounted else 0) + \
            sum(e[9] for sp in buffs for e in auras.aura_effects(sp) if e[7] == SPEEDUP) - \
            (fight.auras.slowed() if fight is not None else 0)

    def send_speed(self):
        import combat
        self.s.send(0x9e, combat.value_update(self.s.hero_guid, {SPEED_FIELD: f2u(self.bonus_speed() / 100)}))

    def packet(self):
        """The hero on its mount (also for the players who meet it later)."""
        return struct.pack("<QIIIII", self.s.hero_guid, MOUNT_SPELLS[self.mounted][0], 0, 0, 0, 0)

    def mount(self, spell):
        proto, speed = MOUNT_SPELLS[spell]
        self.mounted = spell
        self.s.send(MOUNT, self.packet())
        self.send_speed()
        log(f"GS on {SPELLS[spell][3]} (model {proto}, +{speed}% speed)")

    def dismount(self, why=""):
        self.cancel_cast(why)
        if not self.mounted:
            return
        g = self.s.hero_guid
        spell, self.mounted = self.mounted, None
        self.s.send(DISMOUNT, struct.pack("<Q", g))
        self.send_speed()
        log(f"GS off {SPELLS[spell][3]}" + (f" ({why})" if why else ""))


def of(s):
    if getattr(s, "mounts", None) is None:
        s.mounts = Mounts(s)
    return s.mounts


PROTO_SPELL = {p: s for s, (p, _) in MOUNT_SPELLS.items() if SPELLS[s][1] == SKILLSET_MOUNT}      # mountprototype (= creature) -> spell
BOND_ITEM = {}                                                  # mount spell -> "Bond" item
for _iid in sorted(ITEMS):
    _sp = learn_spell_of(_iid)
    if _sp in MOUNT_SPELLS and ITEMS[_iid][59] == 1:
        BOND_ITEM.setdefault(_sp, _iid)
CAPTURE_RANGE = 25.0


def capture(s, target, chance):
    """Trap ("Capture mount", base = % chance) used on target. False: not usable (the trap stays)."""
    import random
    import chat
    import wildmounts
    cr = s.creatures.get(target) if target else None
    if cr is None or cr.dead or cr.entry not in PROTO_SPELL or getattr(cr, "captured", False):
        log(f"GS trap: the target ({target:#x}) is not a mount that can be caught")
        chat.system(s, "That cannot be caught with a trap.")
        return False
    who = wildmounts.name(cr.entry)
    hx, _, hz = s.hero.get("pos", [0, 0, 0])
    if (cr.pos[0] - hx) ** 2 + (cr.pos[2] - hz) ** 2 > CAPTURE_RANGE ** 2:
        log("GS trap: the mount is too far")
        chat.system(s, f"{who} is too far away.")
        return False
    spell = PROTO_SPELL[cr.entry]
    bond = BOND_ITEM.get(spell)
    if bond is None:
        log(f"GS trap: no bond item for {who}")
        return False
    chance = int(os.environ.get("OAC_TEST_CAPTURE", chance))    # tests: forced % chance
    import items
    if items.free_slot(s.hero) is None:
        log("GS trap: the bag is full")
        chat.system(s, "Your bag is full.")
        return False
    roll = random.randint(1, 100)
    if roll > chance:
        log(f"GS trap: {who} got away ({roll} > {chance}%)")
        chat.system(s, f"{who} broke free!")
        wildmounts.on_escape(cr, (hx, hz))
        return True
    # the 4.2.5 client does not let us loot the friendly mount (1.3: it lay there, sparkling), so
    # the bond goes straight to the bag and the mount goes away
    items.give(s, bond)
    wildmounts.on_captured(cr)
    import events
    import pets
    events.add(s, events.PETS if cr.entry in pets.WILD else events.MOUNTS)
    chat.system(s, f"You caught a {who}! Use the bond in your bag to learn it.")
    log(f"GS trap: caught {who} ({roll} <= {chance}%), bond item {bond}")
    return True
