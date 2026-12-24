"""Class abilities: starting abilities, first ranks unlocked by the level, higher ranks from the books.

Every chain of ranks (spell_new col 29 = base ability) belongs to one of the three sets of the class
(character_class col 3..5). There are three kinds of chain:
  - no book and no talent for rank I: the starting ability (Swift strike, fireball, Rapid shot, Arrow of faith);
  - rank I from a book of the class trainer of level 1 or 3 (Courage, Pounding Glow, Energy Field, Frostbolt,
    Sneak, Shadow strike, Blessing of Vitality, Rapid healing): here they are given at the book's level;
  - rank I from a talent (talents.py).
Ranks II and above are learnt from the books (items: col 13 class mask 1 << class, col 16 level,
col 19 ability required, col 58 ability "Learn X" with effect "Learn Spell" misc = rank taught).
The rank learnt replaces the previous one: hero["ranks"] = {base ability: highest rank}.
"""
import struct

import tables
import talents
from common import log

SPELLS = {r[0]: r for r in tables.load("spell_new")[1]}
_EFFECTS = {r[0]: r for r in tables.load("spell_effect")[1]}
_ITEMS = tables.load("items")[1]


def base(spell):
    r = SPELLS.get(spell)
    return (r[29] or spell) if r else spell


def rank(spell):
    r = SPELLS.get(spell)
    return r[6] if r else 0


# books: rank taught -> level required
BOOK_LEVEL = {}
for _it in _ITEMS:
    _s = SPELLS.get(_it[58])
    if not _s:
        continue
    for _e in _s[33:38]:
        _x = _EFFECTS.get(_e)
        if _x and _x[22].startswith("Learn Spell"):
            BOOK_LEVEL.setdefault(_x[11], _it[16])

_TALENT_SPELLS = {s for t in talents.TALENTS.values() for s in t.spells}


def class_sets(kind):
    return set(talents.CLASS_TREES.get(kind, ()))


def is_class_spell(spell):
    r = SPELLS.get(spell)
    return bool(r) and any(r[1] in sets for sets in talents.CLASS_TREES.values())


def _starting():
    """class -> [(rank I, level)] of the chains that do not come from the talents."""
    out = {}
    for kind, sets in talents.CLASS_TREES.items():
        lst = []
        for r in SPELLS.values():
            if r[1] in sets and r[6] == 1 and base(r[0]) == r[0] and r[0] not in _TALENT_SPELLS:
                lst.append((r[0], BOOK_LEVEL.get(r[0], 1)))
        out[kind] = sorted(lst, key=lambda x: (x[1], x[0]))
    return out


STARTING = _starting()


def level_spells(c):
    """First ranks the hero has by class and level (starting ability and those of the level 1 and 3 books)."""
    lvl = c.get("level", 1)
    return [s for s, need in STARTING.get(c.get("kind", 1), []) if lvl >= need]


def upgrade(c, spell):
    """The highest rank learnt from the books for the chain of spell (or spell itself)."""
    return c.get("ranks", {}).get(str(base(spell)), spell)


def learn(s, spell):
    """Class book: learns the rank spell in place of the previous one. True if learnt."""
    c = s.hero
    r = SPELLS[spell]
    if r[1] not in class_sets(c.get("kind", 1)):
        log(f"{r[3]}: ability of another class")
        return False
    known = s.known_spells()
    if spell in known:
        log(f"{r[3]}: already known")
        return False
    b = base(spell)
    have = next((x for x in known if base(x) == b), None)
    need = BOOK_LEVEL.get(spell, 1)
    if c.get("level", 1) < need:
        log(f"{r[3]}: needs level {need}")
        return False
    if r[6] > 1:
        if have is None:
            log(f"{r[3]}: needs the previous rank first")
            return False
        if rank(have) >= r[6]:
            log(f"{r[3]}: an equal or higher rank is already known")
            return False
        if rank(have) < r[6] - 1:
            log(f"{r[3]}: needs rank {r[6] - 1} first")
            return False
    elif b in _TALENT_SPELLS:
        log(f"{r[3]}: unlocked by the talents")
        return False
    # order: new rank, button, then the old one goes (when it is removed the client empties the buttons that
    # hold it and sends 0x240 with 0: if the button already has the new rank this does not happen)
    s.send(0x297, struct.pack("<I", spell))
    s.place_spell(spell, have)                 # before updating the ranks: finds the button of the old one
    c.setdefault("ranks", {})[str(b)] = spell
    if have is not None:
        s.send(0x298, struct.pack("<I", have))
    log(f"learnt {r[3]} ({spell}){' in place of ' + SPELLS[have][3] if have else ''}")
    s.save()
    return True
