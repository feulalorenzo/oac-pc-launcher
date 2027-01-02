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


# the ranks of a skill share col 29; the hero has the highest one its level reaches (wiki, Warrior: "Skills now upgrade
# automatically as the character levels up"). Rank 0 (other versions for scripts) and rows without a level are not ranks.
C_RANK, C_BASE, C_LEVEL = 6, 29, 73
_RANKS = {}
for _r in SPELLS.values():
    if _r[C_BASE] and _r[C_RANK] and _r[C_LEVEL]:
        _RANKS.setdefault(_r[C_BASE], []).append((_r[C_LEVEL], _r[C_RANK], _r[0]))
# what the talents of the classes give. The first rank often has no level in the table
_TREES = {t for r in _CLASS.values() for t in r[3:5] if t}
_TREE = {r[0]: r[3] for r in tables.load("spell_talent_upgrade")[1]}
TALENTED = {r[2] for r in tables.load("spell_talent_skills")[1] if r[3] == 1 and _TREE.get(r[1]) in _TREES and r[2] in SPELLS}
for _s in TALENTED:
    _r = SPELLS[_s]
    if _r[C_BASE] and _r[C_RANK] and not _r[C_LEVEL]:
        _RANKS.setdefault(_r[C_BASE], []).append((1, _r[C_RANK], _s))
for _v in _RANKS.values():
    _v.sort()
# The ranks of a skill to cast that a talent gives do not come with the level: books teach them (our choice). The books
# of the trainers still teach the spells of an older version: here each is the rank with the same name and number.
BY_BOOK = {SPELLS[s][C_BASE] for s in TALENTED if len(_RANKS.get(SPELLS[s][C_BASE], [])) > 1 and not SPELLS[s][43] & 4}       # not the passive ones
_TITLES = {r[0]: str(r[1]).strip("\0 ") for r in tables.load("String_Spell_en")[1]}


def _title(r):
    return _TITLES.get(r[5]), r[C_RANK]


_RANK_OF = {_title(SPELLS[s]): s for b in BY_BOOK for _, _, s in _RANKS.get(b, []) if _TITLES.get(SPELLS[s][5])}
BOOK_SETS = {111, 112, 114, 115, 117, 118} | _TREES             # skills of the classes, of the older version and of this
BOOKS = {r[0]: _RANK_OF[_title(r)] for r in SPELLS.values() if r[1] in BOOK_SETS and r[C_RANK] > 1 and _title(r) in _RANK_OF}
OURS = {r[2] for rows in _SETS.values() for r in rows} | TALENTED        # every skill of every class
OURS |= {x for s in OURS for _, _, x in _RANKS.get(SPELLS[s][C_BASE] if s in SPELLS else 0, [])}
# not to cast: "Warrior", "Mage"... (marks of the class), Internal Injury and Bruise (what the monk's kicks leave), a
# trigger, and the Flame Knight's skills that take the place of others during Metamorphosis (spell_effect col 7 = 66)
SEANCE = 66
HIDDEN = {18363, 18364, 18365, 18366, 18367, 16291, 16292, 17419, 17929, 17931, 17932, 17652}


def skill_level(c):
    """Flame Knights began at level 65, where their first skills are: here one of level 1 has those."""
    return max(65, c.get("level", 1)) if c.get("kind") == 5 else c.get("level", 1)


def current(level, spell):
    """The rank of `spell` that a hero of this level has."""
    r = SPELLS.get(spell)
    ranks = _RANKS.get(r[C_BASE], []) if r and r[C_BASE] and spell in OURS else []
    if spell not in [x for _, _, x in ranks]:
        return spell
    return next((x for lv, _, x in reversed(ranks) if lv <= level), ranks[0][2])


def rank(c, spell):
    """The rank of `spell` that the hero has: the best one read in a book for what the talents give, else by level."""
    r = SPELLS.get(spell)
    if not r or r[C_BASE] not in BY_BOOK or spell not in OURS:
        return current(skill_level(c), spell)
    read = [s for s in c.get("learned", []) if s in OURS and SPELLS[s][C_BASE] == r[C_BASE]]
    return max(read, key=lambda s: SPELLS[s][C_RANK], default=r[C_BASE])


def same(a, b):
    """Two ranks of one skill?"""
    x, y = SPELLS.get(a), SPELLS.get(b)
    return a == b or bool(x and y and x[C_BASE] and x[C_BASE] == y[C_BASE] and a in OURS and b in OURS)


def spec_set(c):
    """Set of the learned mastery; until then the first one of the class."""
    cl = _CLASS.get(c.get("kind", 1))
    if not cl:
        return 0
    return c["mastery"] if c.get("mastery") in cl[3:5] else cl[3]


def own(c):
    """[(skill at its current rank, button of the bar 1..6 or 0)]: the skills of the mastery that the hero's level
    reaches (spell_new col 73). Before a mastery is learned also the first skills of the other one: col 3 = 0 in a set
    marks what its mastery takes away (Guard: Dragon Eater, Gods Ender and the other Charge)."""
    cl, level = _CLASS.get(c.get("kind", 1)), skill_level(c)
    if not cl:
        return []
    out = [(r[2], r[4]) for r in _SETS.get(spec_set(c), []) if r[3] == 1]
    if c.get("mastery") not in cl[3:5]:
        out += [(r[2], 0) for r in _SETS.get(cl[4], []) if r[3] == 1 and r[2] in SPELLS and SPELLS[r[2]][C_LEVEL] == 1]
    seen, res, instead = set(), [], replaced(c)
    for s, button in out:
        if s in SPELLS and s not in HIDDEN and s not in seen and SPELLS[s][C_LEVEL] <= level:
            seen.add(s)
            s = current(level, s)
            res.append((instead.get(SPELLS[s][C_BASE] or s, s), button))
    return res


_TAKEN = {}               # talent -> the skills it takes away (spell_talent_skills col 3 = 0), in order
for _r in tables.load("spell_talent_skills")[1]:
    if _r[3] == 0:
        _TAKEN.setdefault(_r[1], []).append(_r[2])


def given(up):
    """The skills to cast that a talent gives, without the ones that only those trigger."""
    import classfx
    import talents
    mine = [s for s in talents.SKILLS.get(up, []) if not talents.passive(s)]
    inner = {e[11] for s in mine for _, e in classfx.rows(s)}
    return [s for s in mine if s not in inner]


def replaced(c):
    """{base of a skill: what a talent of the hero puts in its place} (Decapitate -> Shredder)."""
    import talents
    out = {}
    for up in talents.learned(c):
        for old, new in zip(_TAKEN.get(up, []), given(up)):
            out[SPELLS[old][C_BASE] or old] = rank(c, new)
    return out


def of_class(spell):
    """A skill of a class, or one a talent gives (classfx.py)."""
    import classfx
    return spell in classfx.MINE and SPELLS[spell][C_LEVEL] >= 0 and spell not in BASE_SPELLS


def actives(c):
    """The ones to cast."""
    import talents
    return [(s, b) for s, b in own(c) if not talents.passive(s)]


def passives(c):
    """The ones that always work ("Berserk", "Elite Defender")."""
    import talents
    return [s for s, _ in own(c) if talents.passive(s)]


def known(c):
    """The abilities the client gets."""
    import talents
    out = BASE_SPELLS + TOUCH_SPELLS + [s for s, _ in own(c)]
    out += [s for s in bar(c) if s and s not in out]
    import mounts
    out += [s for s in mounts.learned(c) if s not in out and s not in OURS]          # mounts, permits; not the books
    import pets
    out += [s for s in pets.known(c) if s not in out]
    import guildspells
    out += [s for s in guildspells.casts(c) if s not in out]
    import gearfx
    out += [s for s in gearfx.abilities(c) if s not in out]
    import racial
    out += [s for s in racial.known(c) if s not in out]
    ups = [s for s in talents.spells(c) if talents.passive(s)] + from_talents(c)
    return out + [s for s in dict.fromkeys(ups) if s not in out]


def from_talents(c):
    """The skills to cast that the hero's talents give, at the rank the hero has."""
    import talents
    return [rank(c, s) for u in talents.learned(c) for s in given(u)]


def bar(c):
    """6 buttons of the bar: the saved ones, or column 4 of spell_skillset_skills (button 1..6)."""
    mine = actives(c)
    saved = c.get("slots")
    slots = [0] * 6
    if saved:
        have = [s for s, _ in mine] + from_talents(c)
        instead = replaced(c)
        slots = [rank(c, s) for s in saved]
        slots = ([instead.get(SPELLS[s][C_BASE] or s, s) if s in SPELLS else 0 for s in slots] + slots)[:6]
        slots = [0 if s in OURS and s not in have else s for s in slots]      # of the other mastery, or not learned yet
    placed = [s for s in slots if s]
    new = [(s, b) for s, b in mine if s not in placed and (not saved or b)]
    for s, b in sorted(new, key=lambda x: x[1] == 0):
        i = b - 1 if b and not slots[b - 1] else -1 if b else next((i for i, x in enumerate(slots) if not x), -1)
        if i >= 0:
            slots[i] = s
    return slots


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
    for i, (what, item, extra) in (c.get("shortcuts") or {}).items():
        out[int(i)] = (what if item else rank(c, what), item, extra)
    return out


def show_count(s, entry):
    """The bar on the right writes how many of an item are left only when it is told one of its buttons again: S->C 0x243
    (libGame 0x5583b4) u32 button, u32 what, u8 1 = an item, u16."""
    for i, (what, item, extra) in enumerate(shortcuts(s.hero)):
        if item and what == entry:
            s.send(0x243, struct.pack("<IIBH", 6 + i, what, item, extra))
            return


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
