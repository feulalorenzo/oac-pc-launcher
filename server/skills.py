"""The hero's abilities (client 4.2.5).

spell_new: col 0 id, col 1 set, col 3 name, col 6 rank. character_class col 3..5: sets of the
class (two specialisations). spell_skillset_skills: col 1 set, col 2 ability, col 3 1 = belongs
to the set, col 4 button of the bar (1..6, 0 = none).
"""
import struct

import tables

AUTO_ATTACK = 5      # "Auto Attack(P)"
SWITCH_TARGET = 4    # "Swich Target(P)"
BASE_SPELLS = [AUTO_ATTACK, SWITCH_TARGET]
# The touch on the ground objects of the quests: gather, mine, chest and those of single quests. The client casts only
# what the hero knows, without them a tap on the object does nothing. Those of an item (a key) need no knowing.
TOUCH_SPELLS = [1, 2, 3, 2228, 12582, 15011, 15439, 16492, 16583, 18354, 19165]

SPELLS = {r[0]: r for r in tables.load("spell_new")[1]}
_CLASS = {r[0]: r for r in tables.load("character_class")[1]}
_SETS = {}
for _r in tables.load("spell_skillset_skills")[1]:
    _SETS.setdefault(_r[1], []).append(_r)


def name(spell):
    r = SPELLS.get(spell)
    return r[3] if r else str(spell)


def spec_set(c):
    """Set of the chosen specialisation (for now the first one of the class)."""
    cl = _CLASS.get(c.get("kind", 1))
    return cl[3] if cl else 0


def known(c):
    """For now only the abilities of the bar: with the whole set (passives like "Warrior" or "Berserk(M)")
    the hero's model disappears."""
    import talents
    out = BASE_SPELLS + TOUCH_SPELLS
    out += [s for s in bar(c) if s and s not in out]
    import mounts
    out += [s for s in mounts.learned(c) if s not in out]          # mounts, permits
    import pets
    out += [s for s in pets.known(c) if s not in out]
    import guildspells
    out += [s for s in guildspells.casts(c) if s not in out]
    import gearfx
    out += [s for s in gearfx.abilities(c) if s not in out]
    return out + [s for s in talents.active_spells(c) if s not in out]                # from talents


def bar(c):
    """6 buttons of the bar: from column 4 of spell_skillset_skills (button 1..6)."""
    slots = [0] * 6
    for r in _SETS.get(spec_set(c), []):
        if r[3] == 1 and 1 <= r[4] <= 6 and r[2] in SPELLS:
            slots[r[4] - 1] = r[2]
    saved = c.get("slots")
    return (list(saved) + [0] * 6)[:6] if saved else slots


TUTORIAL_OFF = (0xfffd, 0xfffe)


def tutorial_done(c):
    """Tutorial steps already done (saved from 0x50c) + tutorial off: its hints
    lock the ability wheel until step 14 is reached."""
    return sorted(set(c.get("tutorial", [])) | set(TUTORIAL_OFF))


def spell_init(c):
    """0x246 (libGame 0x5567ac): u16 n + n u32 known abilities; talents (0x59b188): 3 x (u32 tree,
    u32 points, u32 n + n u32), u32, u32 n + n u32; 0x59b780: u32 n + n u32, u32 n + n u8, u32 n + n u8;
    6 buttons (u32 ability, u8, u16); 49 shortcuts (u32, u8, u16)."""
    sp = known(c)
    import talents
    d = struct.pack("<H", len(sp)) + b"".join(struct.pack("<I", x) for x in sp)
    d += talents.block(c)
    # 0x59b780: u32 n + n u32 = tutorial steps completed (set at hero+0xa380, 0x2d9b64):
    #   id 1..N basic tutorial, 0x100+i second list; 0xfffd turns off the basic tutorial, 0xfffe the second
    #   (0x53c5a0). The ability wheel stays hidden until step 0xe is done (0x3fa328).
    # u32 m + m u8 (at +0x1188c); u32 k + k u8: bit k of the global mask 0x1624058 = parts
    # of the interface that are unlocked (0x635e08).
    done = tutorial_done(c)
    d += struct.pack("<I", len(done)) + b"".join(struct.pack("<I", x) for x in done)
    d += struct.pack("<I", 16) + bytes([1]) * 16
    d += struct.pack("<I", 16) + bytes([1]) * 16
    d += b"".join(struct.pack("<IBH", x, 0, 0) for x in bar(c))
    d += b"".join(struct.pack("<IBH", *x) for x in shortcuts(c))
    return d


SHORTCUTS = 49


def shortcuts(c):
    """The bar that opens on the right: 49 x (u32 ability or item, u8 1 = item, u16). A phone layout shows the first 28."""
    out = [(0, 0, 0)] * SHORTCUTS
    for i, x in (c.get("shortcuts") or {}).items():
        out[int(i)] = tuple(x)
    return out


def set_shortcut(c, i, what, item, extra):
    saved = dict(c.get("shortcuts") or {})
    if what and (item or what in SPELLS):
        saved[str(i)] = [what, item, extra]
    elif not what:
        saved.pop(str(i), None)
    else:
        return False
    c["shortcuts"] = saved
    import characters
    characters.update(c["id"], shortcuts=saved)
    return True


def set_button(c, button, spell, item=0, extra=0):
    """C->S 0x242 (0x59a558, from the spell book 0x368xxx): u32 button 0..5, u32 spell (0 = empty),
    u8, u16; button 6..54 = shortcuts of the bar on the right (0x48b0c0, 0x48be98), u8 1 = an item.
    Both are saved and sent back at login (spell_init)."""
    if 6 <= button < 6 + SHORTCUTS:
        return set_shortcut(c, button - 6, spell, item, extra)
    if not 0 <= button < 6 or (spell and spell not in SPELLS):
        return False
    slots = bar(c)
    if spell:   # a spell sits on one button only
        slots = [0 if x == spell else x for x in slots]
    slots[button] = spell
    c["slots"] = slots
    import characters
    characters.update(c["id"], slots=slots)
    return True
