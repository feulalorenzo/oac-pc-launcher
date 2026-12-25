"""Packages and boxes of the bag (item class 5): "use" opens them, C->S 0x31b like any other item.

The game files have no table of their contents (it was on the original server). The ones here say exactly what
is inside in their own description; the others only say "may contain..." or nothing: they are not opened, and stay
in the bag. The Mystery Bag also had "a small chance of rare items", which ones is not known.
"""
import random

import items
from common import log

BOX = 5

# item -> [(item inside, least, most)]
INSIDE = {
    7587: [(7534, 5, 5), (7536, 5, 5)],                     # Arena Life Box
    7588: [(7535, 5, 5), (7536, 5, 5)],                     # Arena Magic Box
    9035: [(7534, 20, 20), (7536, 20, 20)],
    9036: [(7535, 20, 20), (7536, 20, 20)],
    11369: [(11366, 5, 5), (11368, 5, 5)],                  # League Life Box
    11370: [(11367, 5, 5), (11368, 5, 5)],                  # League Magic Box
    8361: [(8328, 5, 5)],                                   # Bond Stone Toolkit
    8403: [(8329, 3, 3), (8330, 3, 3)],                     # Trap Toolkits
    8404: [(8329, 2, 2), (8330, 2, 2), (8331, 1, 1)],
    9026: [(5927, 1, 1), (5928, 1, 1), (5930, 1, 1), (9051, 1, 1)],     # Power Package
    9027: [(5927, 1, 1), (5928, 1, 1), (5934, 1, 1), (9051, 1, 1)],     # Agility Package
    9028: [(5927, 1, 1), (5928, 1, 1), (5932, 1, 1), (9051, 1, 1)],     # Magic Package
    9787: [(6520, 3, 5)],                                   # Energy Tablets Pack
    9790: [(8764, 3, 5), (8765, 3, 5)],                     # Dungeon Potions Pack
    10407: [(7538, 2, 2)],                                  # Honor packages
    10408: [(9700, 1, 1), (9688, 1, 1)],
    10409: [(5934, 1, 1), (5928, 1, 1)],
    10410: [(5930, 1, 1), (5928, 1, 1)],
    10411: [(5932, 1, 1), (5928, 1, 1)],
    10412: [(9700, 1, 1), (9051, 1, 1)],
    10413: [(6712, 1, 1), (6709, 1, 1)],
    10414: [(6710, 1, 1), (6709, 1, 1)],
    10416: [(6711, 1, 1), (6709, 1, 1)],
    10417: [(9677, 1, 1), (9674, 1, 1)],
    10418: [(9675, 1, 1), (9674, 1, 1)],
    10419: [(9676, 1, 1), (9674, 1, 1)],
    10439: [(10025, 4, 7)],                                 # Star Package
    11268: [(11264, 1, 1)],                                 # Hero's Wonderful Reward
    11405: [(11316, 3, 5)],                                 # Living Tablets Pack
    11764: [(11724, 1, 3)],                                 # Small Bat Coin Package
    13583: [(6520, 3, 3), (11316, 2, 2), (11369, 1, 1), (10267, 2, 2), (8325, 1, 1)],   # Mystery Bag
}


SCROLL_BOX = 7612                       # "This gift box includes 5 random buff scrolls."


def scrolls(c):
    """Five of the Scrolls of Wisdom, Agility, Strength, Stamina and Protection; their rank is a guess, the best
    one for the level of the hero."""
    got = {}
    for kind in random.choices(("Wisdom", "Agility", "Strength", "Stamina", "Protection"), k=5):
        best = max((r[items.C_LEVEL], e) for e, r in items.ITEMS.items()
                   if items.name(e).startswith(f"Scroll of {kind} ") and r[items.C_LEVEL] <= max(1, c.get("level", 1)))[1]
        got[best] = got.get(best, 0) + 1
    return [(e, n, n) for e, n in got.items()]


def cells(c, entry, n):
    """Free cells that n more pieces take."""
    stack = items.ITEMS[entry][items.C_STACK] or 1
    return -(-max(0, n - items.stack_room(c, entry)) // stack)


def open_box(s, it):
    import itemfx
    c, name = s.hero, items.name(it["entry"])
    inside = scrolls(c) if it["entry"] == SCROLL_BOX else INSIDE.get(it["entry"])
    if inside is None:
        log(f"GS {name}: its contents are not known")
        itemfx.say(s, f"{name}: what was inside is no longer known, it stays in your bag.")
        return
    if not items.fits(c, [e for e, _, most in inside for _ in range(cells(c, e, most))]):
        itemfx.say(s, "Your bag is full.")
        return
    items.take(s, it, 1)
    for entry, least, most in inside:
        n = random.randint(least, most)
        items.give(s, entry, n)
        itemfx.say(s, f"You get {items.name(entry)} x{n}.")
    log(f"GS opened {name}")
