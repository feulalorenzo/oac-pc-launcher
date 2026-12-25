"""Companion pets (client 4.2.5): learn, summon, follow, bonuses, rare drops, wild ones to catch.

How it works in the game (Fandom wiki "Pets", "Trappable Pets"; client tables):
  1. The pet's item casts "Learn Spell": the pet goes on the Spells page and the item is used up. Pets are
     shared by all the characters of the account (since 3.0): accounts.json, "pets".
  2. The learned spell (skillset 140, effect "Summon", misc = the creature) calls it; it follows the hero.
     Cast again: it goes away. One at a time; a load screen or a teleport loses it.
  3. Some pets give a bonus: the "<pet>(trigger)" spells of spell_new cast it every 3..29 s (col 32), so
     the first one comes after that time ("for certain pets it takes 30 seconds"). BONUS links each
     pet to its bonus by the texts of the two spells (the link itself was on the original server).
     The bonus is for the hero and the group members around ("your teammates'", the radius of its effects:
     15..300 m, 0 = the hero only). The same bonus of two pets counts once, different ones add up, also
     the +14 and the +28 of one kind (wiki, Trappable Pets).
  4. Drops: the creatures of a kind can leave its pet (creature_loot.txt, which agrees with the wiki's
     lists; EXTRA adds the ones it misses), the bosses of BOSS only in Legend mode.
     The wiki says "extremely rare" and "the chance is increased by the amount of times that mob has been
     killed", without numbers: CHANCE, BOSS_CHANCE, GROWTH and MAX_GROWTH are OUR GUESS.
  5. Wild pets (creature_spawns variants, like the wild mounts) are caught with traps: wildmounts.py.

Packets: S->C 0x94 creates it, 0x96 moves it (wildmounts.move_packet), 0x9d removes it. The pet is not
in the session's creatures: nothing can attack it or talk to it.
"""
import asyncio
import math
import os
import random
import struct
import time

import accounts
import characters
import creaturedb
import mounts
import tables
import world
from common import log

SKILLSET = 140
SUMMON, SPEEDUP, HEAL_TICK, TRIGGER = 8, 16, 2, 37          # spell_effect col 7
SPELLS, EFFECTS, ITEMS = mounts.SPELLS, mounts.EFFECTS, mounts.ITEMS
_NAMES = {r[0]: str(r[1]).rstrip("\0") for r in tables.load("String_Creature_en")[1]}


def creature_name(entry):
    a = world._appearance.get(entry)
    return _NAMES.get(a[1], "") if a else ""


def _pets():
    """spell -> creature, spell -> item (the first one that teaches it)."""
    out, item = {}, {}
    for iid in sorted(ITEMS):
        if ITEMS[iid][59] != 1:
            continue
        for sp in mounts.learn_spells_of(iid):
            cr = next((e[11] for e in mounts._effects(sp) if e[7] == SUMMON), None)
            if cr in world._appearance:
                out[sp] = cr
                item.setdefault(sp, iid)
    return out, item


PETS, PET_ITEM = _pets()
PET_ITEMS = {i for i in ITEMS if ITEMS[i][59] == 1 and any(sp in PETS for sp in mounts.learn_spells_of(i))}

# pet spell -> its "(trigger)" spell
BONUS = {
    11040: 11093, 11060: 11095, 11061: 11097, 11062: 11099, 11063: 11101, 11064: 11103, 11065: 11105,
    11066: 11107, 11067: 11109, 11389: 11545,                                     # Fox, Vicky, Stan, Petit
    11925: 11852, 11933: 11856, 12274: 11858, 12275: 11860, 12278: 11915, 12279: 11917, 12280: 11919,
    12281: 11921, 12282: 11923, 11932: 11854,                                     # the Enchanted ones
    12307: 12309, 12308: 12311,                                                   # Tiny Core, Tiny Lamiyt
    12458: 12525, 12459: 12527, 12460: 12529, 12461: 12531, 12523: 12533, 12524: 12535, 12521: 12537,
    12522: 12539,                                                                 # Magic Lambs, Elephants
    12719: 12785, 13030: 13188, 13031: 13201, 13766: 14068, 16528: 16577, 16530: 16578, 16613: 16700,
    16614: 16701, 17053: 17069, 17054: 17069, 17693: 17768, 17694: 17766, 17695: 17779, 17696: 17781,
    18338: 19171, 18339: 19172, 19170: 20337, 19867: 20338, 20453: 20458, 20787: 20834, 20777: 20945,
    20778: 20946, 20779: 20947}
NO_TRIGGER = {13029: (13174, 3.0)}          # Cutie Cakes: the bonus has no trigger spell in the tables


# Two texts promise more than the whole numbers of the tables: Enchanted Spirit Fox 3.5% (table 3), X-11A 6%
# (table 5). The hero gets what it reads.
for _e, _v in ((13113, 3.5), (13114, 3.5), (13115, 3.5), (13116, 3.5), (22400, 6)):
    EFFECTS[_e][9] = _v


def bonus(spell):
    """(bonus spell, seconds between two casts) of a pet, None without one."""
    if spell in NO_TRIGGER:
        return NO_TRIGGER[spell]
    t = BONUS.get(spell)
    e = next((e for e in mounts._effects(t) if e[7] == TRIGGER), None) if t else None
    if e is None or e[11] not in SPELLS:
        return None
    return e[11], (SPELLS[t][32] or 5000) / 1000


# ---------------------------------------------------------------------- learning
def known(c):
    acc = accounts.by_uid(c.get("account")) or {}
    return [x for x in acc.get("pets", []) if x in PETS]


def learn(s, spells):
    """The spells of a pet's item: on the account. True if one is new."""
    import chat
    import skills
    c = s.hero
    have = known(c)
    new = [x for x in spells if x in PETS and x not in have]
    if not new:
        chat.system(s, "You already know this pet.")
        return False
    if accounts.update(c.get("account"), pets=have + new) is None:
        log(f"GS pet: account {c.get('account')} not found")
        return False
    s.send(0x246, skills.spell_init(c))
    log("GS pet learned: " + ", ".join(f"{creature_name(PETS[x])} ({x})" for x in new))
    return True


# ---------------------------------------------------------------------- the pet in the world
TICK = 0.4
NEAR, STOP = 3.5, 1.8          # it starts walking beyond NEAR and stops at STOP from the hero
TOO_FAR = 30.0                 # stuck or left behind: it comes back beside the hero
SPEED = 6.0                    # the hero's own speed
ID_BASE = 0x600000             # above the ids of creature_spawns, below the bosses' helpers


class Pets:
    def __init__(self, s):
        self.s = s
        self.spell = 0
        self.cr = None
        self.task = None
        self.bonus = None

    def on_cast(self, spell):
        """True if the spell is a pet's (handled here)."""
        if spell not in PETS:
            return False
        if spell not in known(self.s.hero):
            log(f"GS pet {spell} not known")
        elif self.spell == spell:
            self.dismiss("cast again")
        else:
            self.dismiss("another pet")
            mounts.spell_go(self.s, spell)       # no casting time: gesture and effect at once
            self.summon(spell)
        return True

    def beside(self):
        x, y, z = self.s.hero["pos"]
        o = self.s.hero.get("facing", 0.0)
        return x + STOP * math.cos(o), y, z + STOP * math.sin(o)

    def summon(self, spell, entry=0):
        """entry: a creature called by an item (kites, pets for some days: itemfx.py)."""
        c = self.s.hero
        cr = self.cr = world.Creature([ID_BASE + c["id"] % 0x100000, entry or PETS[spell], c.get("map", 1),
                                       *self.beside(), c.get("facing", 0.0)])
        cr.temp, cr.friendly, cr.aggressive = True, True, False
        cr.team, cr.npc_flags = world.TEAM_FRIEND, 0
        self.spell = spell
        self.show()
        self.task = asyncio.ensure_future(self.follow())
        log(f"GS pet: {creature_name(cr.entry)} summoned (creature {cr.entry}, look {cr.display})")

    def show(self):
        self.s.send(0x94, struct.pack("<Q", self.cr.guid) + self.cr.data())
        import players
        players.show_pet(self.s)

    def dismiss(self, why, gone=False):
        """gone: the client has already dropped its objects (load screen)."""
        if self.cr is None:
            return
        log(f"GS pet: {creature_name(self.cr.entry)} leaves ({why})")
        if not gone:
            self.s.send(0x9d, struct.pack("<Q", self.cr.guid))
        if self.task is not None and self.task is not asyncio.current_task():
            self.task.cancel()
        fight = getattr(self.s, "combat", None)
        if self.bonus and fight is not None:
            fight.auras.stop_buff(self.bonus)
        self.spell, self.cr, self.task, self.bonus = 0, None, None, None

    def close(self):
        """The hero leaves the world."""
        if self.task is not None:
            self.task.cancel()
        self.cr, self.task = None, None

    def give(self, spell, secs):
        """The bonus on the hero and on the group members within its radius."""
        import gs
        import spells
        fight = gs.fight(self.s)
        self.bonus = spell
        widest = max(mounts._effects(spell), key=lambda e: e[5] or 0)
        for f in spells.friends_hit(fight, widest):
            f.auras.start_buff(spell, secs)

    async def follow(self):
        import chat
        import gs
        import wildmounts
        s, cr = self.s, self.cr
        boon = bonus(self.spell)
        next_boon = time.monotonic() + boon[1] if boon else math.inf
        heal = next((e[9] for e in mounts._effects(boon[0]) if e[7] == HEAL_TICK), 0) if boon else 0
        heal_s = (SPELLS[boon[0]][32] or 8000) / 1000 if heal else 0
        next_heal = next_boon
        dest, last, speed = None, time.monotonic(), SPEED
        try:
            while self.cr is cr:
                await asyncio.sleep(TICK)
                if self.cr is not cr or chat.ONLINE.get(s.hero["id"]) is not s:
                    return
                now = time.monotonic()
                if dest is not None:                     # where the client has it now
                    dx, dz = dest[0] - cr.pos[0], dest[2] - cr.pos[2]
                    left = math.hypot(dx, dz)
                    f = min(1.0, speed * (now - last) / left) if left > 0.01 else 1.0
                    cr.pos = tuple(a + (b - a) * f for a, b in zip(cr.pos, dest))
                    if f >= 1.0:
                        dest = None
                last = now
                x, y, z = s.hero["pos"]
                dx, dz = cr.pos[0] - x, cr.pos[2] - z
                dist = math.hypot(dx, dz)
                if dist > TOO_FAR:
                    s.send(0x9d, struct.pack("<Q", cr.guid))
                    cr.pos, dest = self.beside(), None
                    self.show()
                elif dist > NEAR:
                    to = (x + dx / dist * STOP, y, z + dz / dist * STOP)
                    if dest is None or math.hypot(to[0] - dest[0], to[2] - dest[2]) > 0.8:
                        dest = to
                        speed = SPEED * (1 + mounts.of(s).bonus_speed() / 100) * (1.4 if dist > 8 else 1.1)
                        cr.facing = math.atan2(-dx, dz)
                        s.send(wildmounts.MOVE, wildmounts.move_packet(cr.guid, dest, speed), quiet=True)
                fight = gs.fight(s)
                if now >= next_boon and not fight.dead:
                    self.give(boon[0], max(SPELLS[boon[0]][31] / 1000, boon[1] + 1))
                    next_boon = now + boon[1]
                if heal and now >= next_heal and not fight.dead:
                    if fight.hp < fight.max_hp:
                        fight.heal(heal)
                    next_heal = now + heal_s
        except asyncio.CancelledError:
            pass
        except Exception as e:  # noqa: BLE001
            log(f"GS pet error: {e!r}")


def of(s):
    if getattr(s, "pets", None) is None:
        s.pets = Pets(s)
    return s.pets


# ---------------------------------------------------------------------- drops
CHANCE = {3: 1 / 1000, 4: 1 / 2000}            # by items col 5: 3 good (wolf, bear...), 4 rare (demons, pterosaurs)
BOSS_CHANCE = 1 / 50
GROWTH, MAX_GROWTH = 1 / 500, 3.0              # each kill of that creature: +1/500 of the chance, up to 3 x
TEST_DROP = bool(os.environ.get("OAC_TEST_PET_DROP"))         # tests: always

# on the wiki's lists but not in creature_loot.txt: Chasing Black Wolf, Wood Lurker; the tortoises; Angry
# Shadowbringer and Tracker
EXTRA = {1248: (5836,), 1397: (5836,), 2623: (5827,), 2636: (5827,), 1788: (5827,), 1794: (5827,),
         2234: (5827,), 1798: (5827,), 2215: (5833, 5834), 2255: (5833, 5834)}
# bosses in Legend mode: Crystal Guard, Kermode, Kha-Anata, Golden Rooster, Khaphichelur
BOSS = {2757: (6643,), 2654: (6557,), 2872: (7236, 7237), 2879: (7235,), 2761: (6642,)}


def _drops():
    out = {}
    for entry, d in creaturedb.DB.items():
        its = [e for e in d["drops"] if e in PET_ITEMS and entry not in BOSS]
        if its:
            out[entry] = its
    for entry, its in EXTRA.items():
        out[entry] = sorted(set(out.get(entry, [])) | set(its))
    return out


DROPS = _drops()


def chance(item, kills, boss=False):
    first = BOSS_CHANCE if boss else CHANCE.get(ITEMS[item][5], CHANCE[4])
    return first * min(MAX_GROWTH, 1 + kills * GROWTH)


def drop(s, cr):
    """The pet left by a killed creature (item), None nearly always."""
    entry = getattr(cr, "entry", None)
    boss = entry in BOSS
    its = BOSS.get(entry) or DROPS.get(entry)
    if not its:
        return None
    c = s.hero
    kills = dict(c.get("pet_kills", {}))
    n = kills.get(str(entry), 0)
    got = next((e for e in random.sample(list(its), len(its))
                if TEST_DROP or random.random() < chance(e, n, boss)), None)
    kills[str(entry)] = 0 if got else n + 1
    c["pet_kills"] = kills
    characters.update(c["id"], pet_kills=kills)
    if got:
        log(f"GS pet drop: {ITEMS[got][0]} from {creature_name(entry)} after {n + 1} kills")
    return got


# ---------------------------------------------------------------------- wild pets (wildmounts.py, traps)
WILD = {}                      # creature in the world -> pet spell


def _wild():
    by_name = {creature_name(cr): sp for sp, cr in PETS.items() if SPELLS[sp][1] == SKILLSET}
    for r in world._spawns:
        for i in (28, 30, 32):
            sp = by_name.get(creature_name(r[i])) if r[i] and r[i + 1] else None
            if sp and r[i] not in mounts.PROTO_SPELL:
                WILD[r[i]] = sp
    mounts.PROTO_SPELL.update(WILD)
    for sp in WILD.values():
        mounts.BOND_ITEM.setdefault(sp, PET_ITEM[sp])


_wild()
