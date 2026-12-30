"""What the others see of a spell being cast: gesture, effects, cast bar (client 4.2.5).

  S->C 0x24a SPELL_START  0x556e28  u64 unit, u32 spell, u32 ms (cast bar), u32 visual, target
  S->C 0x24b SPELL_GO     0x557308  u64 unit, u32 spell, u32 visual, f32 projectile speed, target,
                                    u8 n + n u64 units hit (effect on them), u8 m + m u64 that resisted
  S->C 0x24d SPELL_STOP   0x556d04  u64 unit, u32 spell, u32: bar, gesture and effects end (0x24e does
                                    nothing in this client)
Only to the one who casts (its own buttons):
  S->C 0x24f COOLDOWN    0x5578c0  u32 0, u32 spell, u32 ms, u32 ms, u32 spell, u32 0
                                    / u32 2, u32 ms = global cooldown (col 28), every button
             The last field could be a group, but with spell_new col 29 there the button shows nothing: the
             spells that share a cooldown are sent one by one (spells.Cooldowns)
  S->C 0x250 READY       0x557b94  u32 0, u32 spell: that cooldown is over
  S->C 0x251 CAST_FAILED 0x556a44  u64 unit, u32 spell, u32 reason: ends the cast, red line with the reason
visual = c_spellvisual id = spell_new col 26 (500 "Mount", 259 "Pet(ALL)", 68 "Charge"...). With 0 the
client shows the bar but no gesture and no effect. Projectile speed = spell_new col 21.
"""
import struct

import tables

START, GO, STOP = 0x24a, 0x24b, 0x24d
COOLDOWN, READY, FAILED = 0x24f, 0x250, 0x251
# reasons of 0x251 (texts of the client, table at 0x118decc)
BAD_TARGET, NO_MANA, TARGET_DEAD, INTERRUPTED, NOT_READY, TOO_FAR = 0x8002, 0x8003, 0x8004, 0x8006, 0x8009, 0x800a
NEED_TARGET, WRONG_WEAPON, NO_MORALE, NO_VIGOR, CANNOT_USE, NO_POWER = 0x800e, 0x8017, 0x801e, 0x801f, 0x8020, 0x8022
C_CAST, C_SPEED, C_VISUAL = 16, 21, 26
SPELLS = {r[0]: r for r in tables.load("spell_new")[1]}
VISUALS = {r[0] for r in tables.load("c_spellvisual")[1]}


def visual(spell):
    r = SPELLS.get(spell)
    return r[C_VISUAL] if r and r[C_VISUAL] in VISUALS else 0


def speed(spell):
    r = SPELLS.get(spell)
    return float(r[C_SPEED] or 0) if r else 0.0


def start(s, unit, spell, ms, target):
    if unit == getattr(s, "hero_guid", None):        # the client gets its own hero off the mount for any cast bar
        import mounts
        mounts.of(s).dismount("cast bar")
    s.send(START, struct.pack("<QIII", unit, spell, ms, visual(spell)) + target)


def go(s, unit, spell, target, hit=()):
    s.send(GO, struct.pack("<QIIf", unit, spell, visual(spell), speed(spell)) + target
           + struct.pack(f"<B{len(hit)}QB", len(hit), *hit, 0))


def stop(s, unit, spell):
    s.send(STOP, struct.pack("<QII", unit, spell, 0))


def cooldown(s, spell, ms):
    s.send(COOLDOWN, struct.pack("<6I", 0, spell, ms, ms, spell, 0))


def global_cooldown(s, ms):
    s.send(COOLDOWN, struct.pack("<II", 2, ms))


def ready(s, spell):
    s.send(READY, struct.pack("<II", 0, spell))


def failed(s, spell, reason):
    s.send(FAILED, struct.pack("<QII", s.hero_guid, spell, reason))
