"""Mounts: race permit, catching with the trap, bond, summoning.

How it works in the game:
  1. Permit: Emma (3579, Mount Association, map 13) sells "Riding Permit for <race>" for free
     (items class 14/1). Once used, it teaches the passive ability "<race>'s Riding Permission" (skillset 102:
     6995 humans, 6996 elves, 6997 orcs, 6998 undead, 7393 Mendels). Only the permit of one's
     own race can be learnt.
  2. Catching: the "Capture Trap" (8329, effect "Capture mount" base 30 = 30%) or the "Bond Stone"
     (8328, 5%) used on a "Trappable Mount" creature. The creature's id is the same as the id in
     mountprototype: if it works, the creature disappears and the matching "Bond: X" arrives in the bag.
  3. Bond: "Bond: X" (items class 14/0) casts "Learn X": effect "Learn Spell" misc = ability of the
     mount (skillset 101, Mount tab of the Spells window).
  4. Summoning: Use in the Mount tab -> C->S 0x243 ability. It needs the permit of one's own race and
     the mount must be of the race's kind (horses humans, stags elves, lions orcs, dogs
     undead, chinchillas Mendels; bears, wolves and nightmares for everyone). Cast of col 16 ms (3 s): cancelled if
     the hero moves or fights. Then the hero gets on: effect "MOUNT: <base..., misc: model id" misc =
     mountprototype, "MOUNT: Speedup" base = % of extra speed.
  The hero gets off by casting the ability again, with Cancel on the aura's icon, by attacking, casting
  an ability, dying.

Packets:
  S->C 0x750 (0x14010c800) u64 unit, u32 mountprototype, 4 x u32 0    gets on (SetMount 0x1400b7790)
  S->C 0x751 u64 unit                                                 gets off
  S->C 0x246 SPELL_START u64 caster, u32 ability, u32 ms, u32 0, target (u32 0, u64, 3f)
  S->C 0x247 SPELL_GO    u64 caster, u32 ability, u32 0, f 0, target, u8 0
  S->C 0x297 u32 ability                                              ability learnt
  hero field 20 = extra speed (float, speed = 6 x (1 + field))
"""
import asyncio
import random
import struct
import time

import tables
from common import log

SPELLS = {r[0]: r for r in tables.load("spell_new")[1]}
EFFECTS = {r[0]: r for r in tables.load("spell_effect")[1]}
ITEMS = {r[0]: r for r in tables.load("items")[1]}

SKILLSET_MOUNT = 101
SPEED_FIELD = 20
CAPTURE_RANGE = 10.0
CLAIM_SECONDS = 300             # the caught mount stays there to be collected for 5 minutes
CAPTURE_RESPAWN = 300           # seconds before the caught creature comes back

# race (character_race) -> (ability of the permit, word in the names)
PERMITS = {0: (6995, "Human"), 1: (6996, "Elf"), 2: (6997, "Orc"), 3: (6998, "Undead"), 7: (7393, "Mendel")}
PERMIT_SPELLS = {v[0]: k for k, v in PERMITS.items()}
# kind of mount -> race, from the name of the ability
FAMILY = [(("horse", "destrier"), 0), (("deer", "stag", "buck", "reindeer", "mother tree"), 1),
          (("lion",), 2), (("dog",), 3), (("chinchilla", "eothenomy", "snow ball"), 7)]


def _effects(spell):
    r = SPELLS.get(spell)
    return [EFFECTS[e] for e in (r[33:38] if r else []) if e in EFFECTS]


def _mounts():
    """ability -> (mountprototype, % speed)"""
    out = {}
    for sid, r in SPELLS.items():
        if r[1] != SKILLSET_MOUNT:
            continue
        proto = speed = None
        for e in _effects(sid):
            if e[22].startswith("MOUNT: <base"):
                proto = e[11]
            elif e[22].startswith("MOUNT: Speedup"):
                speed = e[9]
        if proto:
            out[sid] = (proto, speed or 0)
    return out


MOUNT_SPELLS = _mounts()
PROTO_SPELL = {p: s for s, (p, _) in MOUNT_SPELLS.items()}


def _bonds():
    """ability of the mount -> bond item"""
    out = {}
    for iid, r in ITEMS.items():
        for e in _effects(r[58]):
            if e[22].startswith("Learn Spell") and e[11] in MOUNT_SPELLS:
                out.setdefault(e[11], iid)
    return out


BOND_ITEM = _bonds()


def family(spell):
    """Race that can ride this mount (None = all)."""
    n = SPELLS[spell][3].lower()
    return next((race for words, race in FAMILY if any(w in n for w in words)), None)


def f2u(x):
    return struct.unpack("<I", struct.pack("<f", x))[0]


class Mounts:
    def __init__(self, s):
        self.s = s
        self.mounted = None      # ability of the mount the hero is on
        self.casting = None      # task of the current cast
        self.cast_pos = None

    # --- learning ("Learn Spell" items) -----------------------------------------------------
    def can_learn(self, spell):
        race = self.s.hero.get("race", 0)
        r = SPELLS.get(spell)
        if r is None:
            return False
        if spell in PERMIT_SPELLS and PERMIT_SPELLS[spell] != race:
            log(f"{r[3]}: not the permit of the hero's race")
            return False
        if r[1] == 102 and "Riding Skill" in r[3]:
            word = PERMITS.get(race, (0, ""))[1]
            if not r[3].startswith(word):
                log(f"{r[3]}: not the riding skill of the hero's race")
                return False
        return True

    def learn(self, spell):
        import skills
        if skills.is_class_spell(spell):           # books of the class abilities
            return skills.learn(self.s, spell)
        learned = self.s.hero.setdefault("learned", [])
        if spell in learned or spell in self.s.known_spells():
            log(f"{SPELLS[spell][3]}: already known")
            return False
        import crafting
        mine, _ = crafting.profession(self.s.known_spells())
        other = crafting.PROF_OF.get(spell) or (crafting.CREATION.get(spell) or [0] * 42)[41]
        if mine and other and other != mine:
            log(f"{SPELLS[spell][3]}: only one profession is allowed")
            return False
        learned.append(spell)
        self.s.send(0x297, struct.pack("<I", spell))
        log(f"learnt {SPELLS[spell][3]} ({spell})")
        self.s.crafting.send_fields()
        return True

    # --- summoning -------------------------------------------------------------------------
    def on_cast(self, spell):
        """True if the ability is a mount (handled here)."""
        if spell not in MOUNT_SPELLS:
            return False
        if self.mounted:
            self.dismount("cast again")
            return True
        if self.casting:
            return True
        race = self.s.hero.get("race", 0)
        known = self.s.known_spells()
        if spell not in known:
            log(f"mount {spell} not known")
            return True
        if PERMITS.get(race, (None,))[0] not in known:
            log(f"{SPELLS[spell][3]}: needs the riding permit of the race")
            return True
        fam = family(spell)
        if fam is not None and fam != race:
            log(f"{SPELLS[spell][3]}: mount of another race")
            return True
        if self.s.combat.in_combat():
            log(f"{SPELLS[spell][3]}: not in combat")
            return True
        ms = SPELLS[spell][16]
        g = self.s.hero_guid
        x, y, z = self.s.hero.get("pos", [0, 0, 0])
        tgt = struct.pack("<IQ3f", 0, g, x, y, z)
        self.s.send(0x246, struct.pack("<QIII", g, spell, ms, 0) + tgt)
        self.cast_pos = (x, z)
        self.casting_spell = spell
        self.casting = asyncio.ensure_future(self._cast(spell, ms / 1000, tgt))
        log(f"summon {SPELLS[spell][3]}: {ms} ms")
        return True

    async def _cast(self, spell, secs, tgt):
        try:
            await asyncio.sleep(secs)
        except asyncio.CancelledError:
            return
        self.casting = None
        self.s.send(0x247, struct.pack("<QIIf", self.s.hero_guid, spell, 0, 0.0) + tgt + b"\0")
        self.mount(spell)

    def interrupt(self, why):
        if self.casting:
            self.casting.cancel()
            self.casting = None
            self.s.send(0x24d, struct.pack("<QII", self.s.hero_guid, self.casting_spell, 0))
            log(f"summoning interrupted ({why})")

    def mount(self, spell):
        proto, speed = MOUNT_SPELLS[spell]
        g = self.s.hero_guid
        self.mounted = spell
        self.s.send(0x750, struct.pack("<QIIIII", g, proto, 0, 0, 0, 0))
        self.s.send(0x291, struct.pack("<QQIIIIBI", g, g, spell, 0, 0, 0, 0, 1))
        self.set_speed(speed / 100)
        log(f"riding {SPELLS[spell][3]} (model {proto}, +{speed}% speed)")

    def dismount(self, why=""):
        self.interrupt(why)
        if not self.mounted:
            return
        g = self.s.hero_guid
        spell, self.mounted = self.mounted, None
        self.s.send(0x751, struct.pack("<Q", g))
        self.s.send(0x293, struct.pack("<QQII", g, g, spell, 0))
        self.set_speed(0.0)
        log(f"got off {SPELLS[spell][3]}" + (f" ({why})" if why else ""))

    def set_speed(self, bonus):
        import combat
        self.s.send(0x10e, combat.value_update(self.s.hero_guid, {SPEED_FIELD: f2u(bonus)}))

    def on_move(self):
        if self.casting and self.cast_pos:
            x, _, z = self.s.hero.get("pos", [0, 0, 0])
            if (x - self.cast_pos[0]) ** 2 + (z - self.cast_pos[1]) ** 2 > 1.0:
                self.interrupt("the hero moved")

    # --- catching ----------------------------------------------------------------------------
    def capture(self, target, chance, anywhere=False):
        """Trap used on the creature target. Returns False if it cannot be used (the item
        stays), True if used (whether it worked or not)."""
        cr = self.s.creatures.get(target) if target else None
        if cr is None or cr.dead or cr.entry not in PROTO_SPELL or getattr(cr, "captured", False):
            log("trap: needs a mount that can be caught as its target")
            return False
        hx, _, hz = self.s.hero.get("pos", [0, 0, 0])
        if not anywhere and (cr.pos[0] - hx) ** 2 + (cr.pos[2] - hz) ** 2 > CAPTURE_RANGE ** 2:
            log("trap: creature too far away")
            return False
        spell = PROTO_SPELL[cr.entry]
        bond = BOND_ITEM.get(spell)
        if bond is None:
            log(f"trap: no bond for {SPELLS[spell][3]}")
            return False
        roll = random.randint(1, 100)
        if roll > chance:
            log(f"trap: {SPELLS[spell][3]} got away ({roll} > {chance}%)")
            return True
        # as in the original game the item does not go to the bag: the mount stays there, glitters and
        # whoever caught it collects it (loot of their own) within CLAIM_SECONDS, then it disappears
        # the client allows looting only dead creatures (vfunc +0x238 = +0x558 bit 0, checked
        # on the click in 0x14008a410): the caught mount slumps (0x204) and stays there, glittering
        cr.captured = True
        cr.hp = 0
        import wildmounts
        if wildmounts.is_wild(cr):
            wildmounts.on_captured(cr)       # stops and slumps for everyone; disappears once collected or after 5 min
        else:
            import combat
            self.s.send(0x106, combat.status(cr.guid, cr.level, 0, cr.max_hp))   # life 0: it slumps
            self.s.send(0x204, struct.pack("<Q", cr.guid))
            asyncio.get_running_loop().call_later(CLAIM_SECONDS, self.on_claimed, cr)
        # after 0x204 (which clears the glitter, 0x140074540): loot only for whoever caught it
        self.s.loot[cr.guid] = {"money": 0, "items": [{"entry": bond, "count": 1}], "capture": True}
        self.s.send(0x305, struct.pack("<QI", cr.guid, 1))
        log(f"trap: caught {SPELLS[spell][3]} ({roll} <= {chance}%) at {tuple(round(v, 1) for v in cr.pos)}: "
            f"it stays there to be collected (item {bond})")
        return True

    def on_claimed(self, cr):
        """Loot of the catch collected (or time over): the mount disappears."""
        import wildmounts
        if not getattr(cr, "captured", False):
            return
        if wildmounts.is_wild(cr):
            wildmounts.on_claimed(cr)
            return
        cr.captured, cr.dead = False, True
        self.s.loot.pop(cr.guid, None)
        if self.s.creatures.pop(cr.guid, None) is not None:
            self.s.send(0x10c, struct.pack("<Q", cr.guid))
        asyncio.get_running_loop().call_later(CAPTURE_RESPAWN, self._respawn, cr)

    def _respawn(self, cr):
        cr.hp, cr.dead = cr.max_hp, False
        hx, _, hz = self.s.hero.get("pos", [0, 0, 0])
        if (cr.pos[0] - hx) ** 2 + (cr.pos[2] - hz) ** 2 <= 60 ** 2:
            self.s.creatures[cr.guid] = cr
            self.s.send(0x102, struct.pack("<Q", cr.guid) + cr.data())
