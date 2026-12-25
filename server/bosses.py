"""Boss mechanics (creature_proto col 3 >= world.BOSS_RANK), ported from the 1.3 server.

The client has no monster logic: only the names and animations of their spells (spell_new, skillset 0)
and their shouts (creature_shout). The rules are ours, built on that data:
- phases at life thresholds: summoned helpers, final rage (hits harder and more often);
- abilities in turn, each with its cooldown:
    cleave  heavy hit on the target at once;
    nova    cast bar, then an explosion around the boss: get out of the radius to dodge it;
    ground  cast bar, then a hit where the hero stood at the start: move to dodge it;
    bolt    cast bar, then a ranged hit (get out of range to avoid it);
    dot     poison/bleeding on the hero (icon on the hero, damage every 2 s);
    stun    a hit that stuns the hero for the spell's duration (at most 3 s): no attacks or spells;
- shouts from creature_shout: col 6-10 on aggro, 11-15 on death, 16-20 during the fight.
Damage is a multiple of the boss's attack (already lowered for solo play in world.py).

4.2.5 packets: shouts on the chat (0x421, Yell), casts (castfx.py),
auras 0x2b6/0x2b8 (auras.py), hits 0x13e, helpers 0x94 / 0x9d.
"""
import asyncio
import math
import random
import struct
import time

import auras
import castfx
import classfx
import defence
import players
import tables
import world
from common import log

YELL = 1
ADD_HP, ADD_DMG = 0.3, 0.25   # the helpers are elite group monsters: for solo play
ABILITY_GAP = 6.0          # minimum s between two abilities (normal attacks in the middle)
CAST_WARN = 0.6          # s of extra margin after the cast bar to dodge
_shouts = {r[0]: r for r in tables.load("creature_shout")[1]}
_shout_text = {r[0]: r[-1] for r in tables.load("String_ShoutContent_en")[1]}
_cname = {r[0]: str(r[-1]).rstrip("\x00") for r in tables.load("String_Creature_en")[1]}

# --- abilities ------------------------------------------------------------------------------
# (kind, spell for animation/name, damage multiplier, cooldown s, cast ms, radius/range)
def A(kind, spell, mult, cd, cast=0, radius=0.0):
    return {"kind": kind, "spell": spell, "mult": mult, "cd": cd, "cast": cast, "radius": radius}


GENERIC = {
    0: [A("cleave", 6045, 2.0, 10),                       # Power Attack
        A("nova", 6649, 2.6, 18, 2500, 8),                # Fury Sweep
        A("dot", 6596, 0.35, 22),                         # Shinbone Fracture
        A("stun", 280, 1.2, 26)],                         # knock down
    1: [A("bolt", 2412, 1.8, 7, 2500, 25),                # shadow punish
        A("ground", 2419, 2.6, 16, 2500, 6),              # multi-water ball
        A("dot", 6069, 0.35, 20),                         # Weak Poison
        A("stun", 1574, 0.8, 28)],                        # Freeze
    2: [A("cleave", 6577, 2.0, 9),                        # Shadow Attack
        A("nova", 6602, 2.4, 17, 2000, 6),                # Fury Storm
        A("dot", 6043, 0.4, 20),                          # Poison Blade
        A("stun", 292, 1.2, 24)],                         # Stun beat
}
ENRAGE = {0: 6572, 1: 7446, 2: 6572}                       # Bloody Fury / Fierce Rage

# Dungeon bosses with abilities chosen among those that carry their name or their theme.
# phases: [(life %, action)], actions "adds:N" (helpers), "stronger" (hits harder from then on) and "enrage"
SCRIPTS = {
    2666: {"abilities": [A("bolt", 2412, 1.8, 8, 3000, 25),          # Executioner of Knahswahs
                         A("nova", 2438, 2.5, 18, 2500, 10),          # deafening roar
                         A("dot", 2406, 0.35, 20)],                   # retard poison
           "phases": [(60, "adds:2"), (25, "enrage")]},
    2668: {"abilities": [A("dot", 5696, 0.45, 14),                    # Ariel: Acute toxicity II
                         A("cleave", 2416, 2.0, 9),                   # claw strike
                         A("nova", 2439, 2.4, 20, 2500, 10)],         # soul growl
           "phases": [(50, "adds:2"), (20, "enrage")]},
    2737: {"abilities": [A("cleave", 3957, 2.2, 9),                   # Barstikar: Claw Attack
                         A("nova", 3958, 2.8, 17, 2500, 10)],         # Fury Thud
           "phases": [(30, "enrage")], "enrage": 3919},               # Crazy
    2738: {"abilities": [A("bolt", 3968, 2.2, 10, 2000, 25),          # Ansurui: Lance Throwing
                         A("dot", 3942, 0.4, 16),                     # Laceration
                         A("cleave", 3956, 1.8, 8)],                  # Tear Attack
           "phases": [(50, "adds:2"), (20, "enrage")]},
    2739: {"abilities": [A("bolt", 3922, 1.8, 7, 2500, 30),           # Ultanjin: Multi Frostbolt
                         A("ground", 3923, 2.6, 14, 3000, 7),         # Multi Fireball
                         A("nova", 3935, 2.2, 22, 2000, 12)],         # Lightning Ball
           "phases": [(30, "enrage")]},
    2740: {"abilities": [A("nova", 3916, 2.4, 14, 2000, 5),           # Gindular: Circled Cut
                         A("dot", 3954, 0.45, 15),                    # Neurotoxin
                         A("cleave", 3956, 1.8, 8)],                  # Tear Attack
           "phases": [(30, "enrage")]},
    2743: {"abilities": [A("cleave", 3927, 2.0, 9),                   # Khaphichelur: Flame Breath
                         A("nova", 3928, 2.8, 18, 2500, 12),          # Burn Out
                         A("ground", 3930, 2.4, 13, 2500, 6),         # Ice Meteor
                         A("nova", 3933, 2.2, 26, 2000, 14)],         # Earthquake
           "phases": [(50, "adds:3"), (20, "enrage")]},
    2530: {"abilities": [A("cleave", 3953, 2.2, 10),                  # The One: The One's Threat
                         A("nova", 3952, 2.6, 16, 2500, 12),          # Electrostatic Field
                         A("ground", 3939, 2.4, 13, 2500, 7)],        # Crystal Missile
           "phases": [(66, "adds:2"), (33, "adds:3"), (15, "enrage")]},
    2881: {"abilities": [A("nova", 6553, 2.6, 16, 2500, 10),          # Titehelm: Storm Shell
                         A("ground", 6554, 2.4, 12, 2000, 6),         # Bug Blast
                         A("dot", 6551, 0.4, 18),                     # Slash Knee
                         A("ground", 6561, 2.2, 20, 2500, 8)],        # Spikeweed
           "phases": [(50, "adds:2"), (30, "enrage")], "enrage": 6556},   # Titehelm's Frenzy
    2852: {"abilities": [A("bolt", 6580, 2.0, 8, 2500, 30),           # Kha-Anata: Poison Fang Attack
                         A("dot", 6655, 0.4, 16),                     # Repugnant Discharge
                         A("ground", 6660, 2.4, 14, 2500, 7)],        # Burning Pool
           "phases": [(60, "adds:2"), (30, "adds:2"), (15, "enrage")]},
    3110: {"abilities": [A("ground", 7438, 2.6, 12, 2000, 6),         # Healique: Dream Shock
                         A("dot", 7429, 0.45, 16),                    # Nightmare
                         A("nova", 7444, 2.4, 22, 3000, 12)],         # Hubris
           "phases": [(50, "adds:2"), (20, "enrage")], "enrage": 7446},
    3129: {"abilities": [A("cleave", 7471, 2.2, 9),                   # Nacher: Flame Breath
                         A("nova", 7505, 2.8, 18, 2500, 12),          # Greedy Fire
                         A("dot", 7440, 0.4, 15)],                    # Whisper Curses
           "phases": [(50, "adds:3"), (20, "enrage")], "enrage": 7446},
    # the bosses of lostbosses.py: what the wiki tells of them, with the spells that carry their name
    2619: {"abilities": [A("bolt", 2417, 1.8, 7, 2500, 30),           # Hathraad: water ball
                         A("nova", 2419, 2.2, 16, 2500, 12)],         # multi-water ball ("Tempest")
           "phases": [(75, "adds:1"), (50, "adds:1"), (25, "adds:2")]},   # he divided himself every 25%
    2620: {"abilities": [A("nova", 2439, 1.8, 15, 2000, 12),          # Kermode: soul growl
                         A("stun", 2438, 1.0, 15)],                   # deafening roar
           "phases": [(20, "enrage")], "enrage": 2440},               # kermode frenzy
    2621: {"abilities": [A("ground", 2444, 2.4, 15, 2000, 10),        # Alr-Rahjil: shadow mire
                         A("bolt", 2441, 1.8, 12, 1500, 30),          # siphon life
                         A("dot", 2670, 0.4, 15),                     # ignite
                         A("nova", 2443, 3.0, 30, 3500, 15)],         # wraith blast
           "phases": [(20, "enrage")]},
    2974: {"abilities": [A("bolt", 6675, 2.0, 9, 2000, 30),           # Crethiyum: Trident Throw
                         A("nova", 6676, 2.6, 17, 2500, 10),          # Transverse Wave
                         A("stun", 6674, 1.2, 24)],                   # Shield Bash
           "phases": [(50, "adds:2"), (20, "enrage")]},
    2975: {"abilities": [A("cleave", 6577, 2.0, 9),                   # Zargis: Shadow Attack
                         A("nova", 6579, 2.4, 17, 2500, 9),           # Power Sweep
                         A("dot", 6662, 0.4, 18)],                    # Feeble Soul
           "phases": [(80, "stronger"), (60, "stronger"), (40, "stronger"), (20, "enrage")]},
    3111: {"abilities": [A("bolt", 7437, 2.0, 12, 1500, 35),          # Wethvive: Dream Charge
                         A("nova", 7441, 2.4, 17, 2500, 9),           # Nightmare Scream
                         A("dot", 7429, 0.45, 16)],                   # Nightmare
           "phases": [(50, "adds:2"), (20, "enrage")], "enrage": 7446},
}


def dist2(a, b):
    return (a[0] - b[0]) ** 2 + (a[2] - b[2]) ** 2


def is_boss(cr):
    return getattr(cr, "rank", 0) >= world.BOSS_RANK and not cr.friendly


def name(cr):
    return _cname.get(cr.name_id, "Boss")


def script(cr):
    s = SCRIPTS.get(cr.entry) or SCRIPTS.get(getattr(cr, "base_entry", cr.entry))
    if s:
        return s
    return {"abilities": GENERIC.get(cr.mob_class, GENERIC[0]), "phases": [(50, "adds:2"), (20, "enrage")]}


def shout_lines(entry, first, last):
    r = _shouts.get(entry)
    if not r:
        return []
    return [_shout_text[r[i]] for i in range(first, last + 1) if r[i] and r[i] in _shout_text]


def shout(s, cr, part):
    """part: "spawn", "aggro", "death", "combat"."""
    a, b = {"spawn": (1, 5), "aggro": (6, 10), "death": (11, 15), "combat": (16, 20)}[part]
    lines = shout_lines(cr.entry, a, b) or shout_lines(getattr(cr, "base_entry", cr.entry), a, b)
    if not lines:
        return
    text = random.choice(lines).replace("\x12fromName\x13", name(cr)).replace("\x12zone\x13", "")
    yell(s, cr, text)


def yell(s, cr, text):
    from chat import MESSAGE, pstr
    s.send(MESSAGE, struct.pack("<QIQI", cr.guid, cr.entry, 0, YELL) + pstr(text))


def school(spell):
    """Of a monster's spell: that of its first effect with one (0 physical)."""
    r = auras.SPELLS.get(spell)
    return next((e[8] for e in (auras.EFFECTS.get(x) for x in (r[33:38] if r else [])) if e and e[8] in defence.SCHOOLS), 0)


class Fight:
    """State of the fight with a boss (one per creature, lives in Combat.bosses)."""

    def __init__(self, combat, cr):
        self.c, self.cr, self.s = combat, cr, combat.s
        sc = script(cr)
        self.abilities = sc["abilities"]
        self.phases = sorted(sc["phases"], key=lambda p: -p[0])
        self.enrage_spell = sc.get("enrage", ENRAGE.get(cr.mob_class, 6572))
        now = time.monotonic()
        self.ready = {i: now + random.uniform(3, 6) + i * 2 for i in range(len(self.abilities))}
        self.done_phases = set()
        self.gap_until = 0.0
        self.enraged = False
        self.adds = []
        self.next_shout = now + random.uniform(20, 35)
        self.base_attack_ms, self.base_dmg = cr.attack_ms, cr.dmg

    # --- start / end -----------------------------------------------------------------------
    def start(self):
        log(f"boss: fight with {name(self.cr)} (creature {self.cr.entry}, life {self.cr.hp}/{self.cr.max_hp})")
        shout(self.s, self.cr, "aggro")

    def reset(self):
        """The hero ran away or died: the boss goes back to normal and the helpers disappear."""
        cr = self.cr
        cr.attack_ms, cr.dmg = self.base_attack_ms, self.base_dmg
        if self.enraged:
            auras.remove(self.s, cr.guid, cr.guid, self.enrage_spell)
        self.despawn_adds()
        log(f"boss: {name(cr)} resets")

    def on_death(self):
        shout(self.s, self.cr, "death")
        if self.enraged:
            auras.remove(self.s, self.cr.guid, self.cr.guid, self.enrage_spell)
        self.despawn_adds()
        self.cr.attack_ms, self.cr.dmg = self.base_attack_ms, self.base_dmg
        log(f"boss: {name(self.cr)} defeated")

    def on_hero_died(self):
        shout(self.s, self.cr, "combat")

    # --- turno ----------------------------------------------------------------------------
    async def turn(self):
        """Called by foe_loop when the boss can act: True if it used an ability."""
        cr = self.cr
        pct = 100 * cr.hp / max(1, cr.max_hp)
        for i, (th, action) in enumerate(self.phases):
            if pct <= th and i not in self.done_phases:
                self.done_phases.add(i)
                self.phase(action)
        now = time.monotonic()
        if now >= self.next_shout:
            self.next_shout = now + random.uniform(25, 40)
            shout(self.s, cr, "combat")
        if now < self.gap_until:
            return False
        d = math.sqrt(self.c_dist())
        for i, ab in enumerate(self.abilities):
            if now < self.ready[i]:
                continue
            reach = {"bolt": ab["radius"], "ground": 30.0, "dot": 25.0}.get(ab["kind"], 6.0)
            if d > reach:
                continue
            self.ready[i] = now + ab["cd"] * random.uniform(0.9, 1.15)
            self.gap_until = now + ABILITY_GAP * random.uniform(0.8, 1.3)
            await getattr(self, "do_" + ab["kind"])(ab)
            return True
        return False

    def c_dist(self):
        return dist2(self.hero_pos(), self.cr.pos)

    def hero_pos(self):
        return tuple(self.c.hero["pos"])

    def hero_target(self):
        from combat import target_struct
        return target_struct(self.c.hero_guid(), self.hero_pos())

    def phase(self, action):
        cr = self.cr
        if action == "enrage":
            self.enraged = True
            cr.attack_ms = max(800, int(cr.attack_ms * 0.7))
            cr.dmg = (int(cr.dmg[0] * 1.3), int(cr.dmg[1] * 1.3))
            auras.add(self.s, cr.guid, cr.guid, self.enrage_spell, 600000)
            yell(self.s, cr, f"{name(cr)} becomes enraged!")
            log(f"boss: {name(cr)} enraged")
        elif action == "stronger":
            cr.dmg = (int(cr.dmg[0] * 1.15), int(cr.dmg[1] * 1.15))
            log(f"boss: {name(cr)} grows stronger")
        elif action.startswith("adds:"):
            self.summon(int(action[5:]))

    def calm(self, spell):
        """An item takes the boss's shield or frenzy away."""
        auras.remove(self.s, self.cr.guid, self.cr.guid, spell)
        if self.enraged:
            self.enraged = False
            self.cr.attack_ms, self.cr.dmg = self.base_attack_ms, self.base_dmg
            auras.remove(self.s, self.cr.guid, self.cr.guid, self.enrage_spell)
        log(f"boss: {name(self.cr)} calmed down by an item")

    # --- abilities ------------------------------------------------------------------------
    def damage(self, ab):
        lo, hi = self.cr.dmg
        return random.randint(lo, hi) * ab["mult"]

    def hit_hero(self, ab, amount, label):
        import equipment
        from combat import MOB_TEST_DMG, melee_hit
        c = self.c
        if c.dead:
            return
        dmg = max(1, int(amount * MOB_TEST_DMG) - equipment.armor(c.hero) // 10)
        magic = school(ab["spell"])
        dmg = defence.resisted(c, dmg, magic, self.cr.level)
        dmg = min(c.auras.absorb(dmg, magic=bool(magic), by=self.cr), c.hp)
        c.last_hit = time.monotonic()
        self.s.send(0x13e, melee_hit(self.cr.guid, c.hero_guid(), dmg))
        c.power.on_hit_taken()
        c.set_hp(c.hp - dmg)
        log(f"boss: {name(self.cr)} {label} -{dmg}, hero {c.hp}/{c.max_hp}")
        if c.dead:
            c.hero_died(self.cr)
        else:
            import procs
            procs.fire(c, procs.DAMAGE_TAKEN | (procs.SPELL_TAKEN if magic else 0), self.cr)

    def anim(self, spell, x=None):
        castfx.go(self.s, self.cr.guid, spell, x if x is not None else self.hero_target(),
                  [self.c.hero_guid()] if x is None else [])

    async def cast_bar(self, ab, tgt):
        cr, secs = self.cr, ab["cast"] / 1000 + CAST_WARN
        castfx.start(self.s, cr.guid, ab["spell"], ab["cast"], tgt)
        began = time.monotonic()
        cr.casting_until = began + secs
        while time.monotonic() < began + secs and getattr(cr, "kicked", 0) < began:
            await asyncio.sleep(min(0.1, max(0.01, began + secs - time.monotonic())))
        cr.casting_until = 0.0
        if getattr(cr, "kicked", 0) >= began:       # a skill of the hero interrupts it
            castfx.stop(self.s, cr.guid, ab["spell"])
            return False
        return not cr.dead and not self.c.dead

    async def do_cleave(self, ab):
        self.anim(ab["spell"])
        self.hit_hero(ab, self.damage(ab), self.sname(ab))

    async def do_bolt(self, ab):
        if not await self.cast_bar(ab, self.hero_target()):
            return
        if self.c_dist() > (ab["radius"] + 3) ** 2:
            castfx.stop(self.s, self.cr.guid, ab["spell"])
            return
        self.anim(ab["spell"])
        self.hit_hero(ab, self.damage(ab), self.sname(ab))

    async def do_nova(self, ab):
        x, y, z = self.cr.pos
        yell(self.s, self.cr, f"{name(self.cr)} is preparing {self.sname(ab)}! Get away!")
        log(f"boss: prepares {self.sname(ab)} (radius {ab['radius']:.0f} m)")
        if not await self.cast_bar(ab, struct.pack("<IQ3f", 0, 0, x, y, z)):
            return
        self.anim(ab["spell"], struct.pack("<IQ3f", 0, 0, x, y, z))
        if self.c_dist() <= ab["radius"] ** 2:
            self.hit_hero(ab, self.damage(ab), self.sname(ab))
        else:
            log(f"boss: {self.sname(ab)} dodged")

    async def do_ground(self, ab):
        spot = self.hero_pos()
        tgt = struct.pack("<IQ3f", 0, 0, *spot)
        if not await self.cast_bar(ab, tgt):
            return
        self.anim(ab["spell"], tgt)
        if dist2(self.hero_pos(), spot) <= ab["radius"] ** 2:
            self.hit_hero(ab, self.damage(ab), self.sname(ab))
        else:
            log(f"boss: {self.sname(ab)} dodged")

    async def do_stun(self, ab):
        import itemfx
        from combat import stun_secs
        self.anim(ab["spell"])
        self.hit_hero(ab, self.damage(ab), self.sname(ab))
        if not self.c.dead and not itemfx.resisted(self.c, ab["spell"]):
            secs = classfx.control(self.c, ab["spell"], stun_secs(ab["spell"]))
            if secs > 0:
                self.c.stun(ab["spell"], self.cr, secs)

    async def do_dot(self, ab):
        self.anim(ab["spell"])
        secs, every = 10, 2
        g = self.c.hero_guid()
        auras.add(self.s, g, self.cr.guid, ab["spell"], secs * 1000)
        log(f"boss: {self.sname(ab)} on the hero")
        asyncio.ensure_future(self.dot_ticks(ab, secs, every))

    async def dot_ticks(self, ab, secs, every):
        g = self.c.hero_guid()
        try:
            for _ in range(secs // every):
                await asyncio.sleep(every)
                if self.c.dead or not self.s.hero or self.cr.dead:
                    return
                self.hit_hero(ab, self.damage(ab), self.sname(ab))
                if self.c.dead:
                    return
        finally:
            auras.remove(self.s, g, g, ab["spell"])

    def sname(self, ab):
        import skills
        return skills.name(ab["spell"])

    # --- helpers -------------------------------------------------------------------------
    def add_entry(self):
        """The most common monster around the boss (same map, not a boss, hostile)."""
        cr = self.cr
        hx, _, hz = cr.home
        count = {}
        for r in world._spawns:
            if r[2] != cr.map or r[1] == cr.entry or (r[3] - hx) ** 2 + (r[5] - hz) ** 2 > 90 ** 2:
                continue
            p = world._proto.get(r[1])
            if p and p[6] != world.FRIENDLY and p[3] < world.BOSS_RANK and p[4] >= cr.level - 15:
                count[r[1]] = count.get(r[1], 0) + 1
        return max(count, key=count.get) if count else None

    def summon(self, n):
        entry = self.add_entry()
        if not entry:
            return
        cr = self.cr
        yell(self.s, cr, f"{name(cr)} calls for help!")
        x, y, z = cr.pos
        for k in range(n):
            a = 2 * math.pi * k / n + random.uniform(-0.3, 0.3)
            Fight._next_id += 1
            add = world.Creature([Fight._next_id, entry, cr.map, x + 7 * math.cos(a), y, z + 7 * math.sin(a), a])
            add.temp = True
            add.legend, add.has_legend = cr.legend, cr.has_legend
            add.max_hp = add.hp = max(1, int(add.max_hp * ADD_HP))      # weaker helpers (solo play)
            add.dmg = (max(1, int(add.dmg[0] * ADD_DMG)), max(1, int(add.dmg[1] * ADD_DMG)))
            add.home = cr.home
            self.adds.append(add)
            players.appear(add)
            self.c.provoke(add, pack=False)
        log(f"boss: {name(cr)} summons {n} x creature {entry}")

    def despawn_adds(self):
        for add in self.adds:
            if not add.dead:
                add.dead = True
                t = self.c.aggro.pop(add.guid, None)
                if t:
                    t.cancel()
                players.gone(add)
        self.adds = []


Fight._next_id = 0x7f0000      # spawn ids of the helpers (far from those of creature_spawns)
