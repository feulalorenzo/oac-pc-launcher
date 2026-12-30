"""Monsters as the oac-global.com database shows them (creature pages, read from the logged-in site in
December 2026): coins, damage, the items they drop and those "given on kill" (straight into the bag of
the players near the boss).

creature_loot.txt: one line "id|level|coins min-max|damage min-max|drops|given", ids = creature_proto ids,
item ids (items.tbl) separated by dots; empty fields when the page has nothing. The coins are the game's own when its
table has them (creature_proto col 53/54); the file's are for the others. The lines of 2651, 2654, 2655,
2670, 3651, 3711, 4229 and 4231 are not from there: loot from the wiki, coins ours (lostbosses.py).

boss_loot.txt: the loot of the bosses that the database lacks (Legend mode, the dungeons after the Hall of Nightmares,
World Boss), as haradon-world.com and oac-head.com list it: "creature,creature|names of the items", "=id" the same as
another line, "@name" one of the shared lists, "Name*" every piece to wear whose name begins so (a set). Names because those pages have no item ids: found here in the tables.
"""
import os

import tables

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "creature_loot.txt")


def _range(f):
    if "-" not in f:
        return None
    lo, hi = (int(x) for x in f.split("-")[:2])
    return (min(lo, hi), max(lo, hi))


def _ids(f):
    return [int(x) for x in f.split(".") if x.isdigit()]


DB = {}
if os.path.exists(PATH):
    for _line in open(PATH, encoding="utf-8"):
        _f = _line.rstrip("\n").split("|")
        if len(_f) < 6 or not _f[0].isdigit():
            continue
        DB[int(_f[0])] = {"coins": _range(_f[2]), "damage": _range(_f[3]),
                          "drops": _ids(_f[4]), "given": _ids(_f[5])}


def _table_coins():
    """creature -> copper it leaves (min, max), from the game's table; a few rows have the two swapped."""
    return {r[0]: (min(r[53], r[54]), max(r[53], r[54])) for r in tables.load("creature_proto")[1]
            if r[53] >= 0 and r[54] > 0}


# Bosses that the table leaves without coins, as the wiki of haradon-world.com gives them: Ansurui, Ultanjin and
# Gindular (normal and Legend), Titehelm
COINS = {**{e: (6119, 9177) for e in (2738, 2739, 2740)}, **{e: (18588, 27881) for e in (2764, 2765, 2766)},
         2881: (8812, 13217), **_table_coins()}
for _i, _d in DB.items():
    if _d["coins"] or _d["drops"]:          # the others have the generic loot, with these coins (loot.roll)
        _d["coins"] = COINS.get(_i, _d["coins"])


def _by_name(key):
    """item name -> its rows (weapons, armour, materials, consumables), and key: how the name is written."""
    text = {r[0]: str(r[-1]).rstrip("\x00") for r in tables.load("String_Item_en")[1]}
    out = {}
    for r in tables.load("items")[1]:
        if r[3] in text:
            out.setdefault(key(text[r[3]]), []).append(r)
    return out


def plain(name):
    return "".join(c for c in name.lower() if c.isalnum())


def _boss_loot(path):
    """creature -> item ids. Of several items with the same name: the one that a hero of the boss's level can wear, the
    best of those."""
    found, lists, missing = _by_name(plain), {}, set()
    sets = _by_name(str.lower)
    level = {r[0]: r[4] for r in tables.load("creature_proto")[1]}
    for ln in open(path, encoding="utf-8"):
        if "|" in ln and not ln.startswith("#"):
            who, names = ln.rstrip("\n").split("|", 1)
            for w in who.split(","):
                lists[w] = names.split(";")

    def names_of(key, depth=0):
        for n in lists.get(key, ()) if depth < 5 else ():
            if n[:1] in "@=":
                yield from names_of(n.lstrip("="), depth + 1)
            elif n:
                yield n

    out = {}
    for who in lists:
        if not who.isdigit():
            continue
        lv = max(level.get(int(who), 70), 60)
        its = []
        for n in names_of(who):
            if n.endswith("*"):
                first = n[:-1].lower() + " "
                rows = [r for k, rs in sets.items() if k.startswith(first) for r in rs
                        if r[1] in (2, 4) and (r[16] == 0 or lv - 8 <= r[16] <= lv + 3) and r[5] >= 3]
                its += sorted({r[0] for r in rows} - set(its))
                if not rows:
                    missing.add(n)
                continue
            rows = found.get(plain(n))
            if not rows:
                missing.add(n)
                continue
            r = max(rows, key=lambda r: (r[16] <= lv + 3, r[1] in (2, 4), r[16], r[5]))
            if r[0] not in its:
                its.append(r[0])
        if its:
            out[int(who)] = its
    return out, sorted(missing)


LOOT_PATH = os.path.join(HERE, "boss_loot.txt")
BOSS_LOOT, MISSING = _boss_loot(LOOT_PATH) if os.path.exists(LOOT_PATH) else ({}, [])
for _i, _its in BOSS_LOOT.items():
    _d = DB.setdefault(_i, {"coins": None, "damage": None, "drops": [], "given": []})
    _d["drops"] = _its
    _d["coins"] = COINS.get(_i, _d["coins"])
