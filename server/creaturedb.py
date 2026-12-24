"""Monsters as the oac-global.com database shows them (creature pages, read from the logged-in site in
December 2026): coins, damage, the items they drop and those "given on kill" (straight into the bag of
the players near the boss).

creature_loot.txt: one line "id|level|coins min-max|damage min-max|drops|given", ids = creature_proto ids,
item ids (items.tbl) separated by dots; empty fields when the page has nothing. The lines of 2651, 2654, 2655,
2670, 3651, 3711, 4229 and 4231 are not from there: loot from the wiki, coins ours (lostbosses.py).
"""
import os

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
