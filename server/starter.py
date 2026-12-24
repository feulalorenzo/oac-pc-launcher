"""Where a new hero begins and what it wears.

Place: in front of the character who gives the first quest of its race (quests.tbl col 7 = races, level 1),
next to the training dummies: the villages are those of the wiki (Fallen Leaf in the Arcadian Forest for
Humans and Elves, the Roar Military School in the Tanned Land for Orcs and Undead, the Mendel Village).
Clothes: no table and no page says which ones a new hero had. The items table has four sets of level 1 that
nobody sells, drops or gives, two of cloth and two of leather, as many as the first four classes: these are
the ones used here, with the weapons of level 1 the class can hold (our choice).
"""
import math

import items
import world

NEAR = 2.5              # m from the character with the quest
GURU, RHAL, REX = 771, 1630, 3257
FIRST_QUEST = {0: GURU, 1: GURU, 2: RHAL, 3: RHAL, 7: REX}      # race -> character (creature_spawns col 1)

ROOKIE_LEATHER, VENTURER = (3070, 3007, 3071), (1053, 1060, 1063)
ROOKIE_CLOTH, FRIAR = (1109, 1234, 3068), (4966, 1104, 1064)
KNIFE, SWORD, STAFF, LONG_STAFF, CROSSBOW = items.STARTER_WEAPON, 6288, 5007, 4099, 5177
CHEST, LEGS, FEET, MAIN_HAND, RANGED = 4, 5, 6, 13, 15
OUTFIT = {                                       # class -> clothes, main hand, ranged weapon
    1: (ROOKIE_LEATHER, SWORD, 0),               # Warrior
    2: (ROOKIE_CLOTH, STAFF, 0),                 # Mage
    3: (VENTURER, KNIFE, CROSSBOW),              # Ranger
    4: (FRIAR, LONG_STAFF, 0),                   # Monk
    5: (ROOKIE_LEATHER, SWORD, 0),               # Flame Knight
}


def place(race):
    """map, position and direction of a new hero of this race: near the quest giver, looking at it."""
    r = next(r for r in world._spawns if r[1] == FIRST_QUEST.get(race, GURU))
    x, y, z, o = r[3:7]
    return {"map": r[2], "pos": [x + NEAR * math.sin(o), y, z - NEAR * math.cos(o)],
            "facing": (o + math.pi) % (2 * math.pi)}


def outfit(kind):
    """What it has on, as the fields of the character."""
    clothes, weapon, ranged = OUTFIT.get(kind, OUTFIT[1])
    worn = [*zip(clothes, (CHEST, LEGS, FEET)), (weapon, MAIN_HAND), (ranged, RANGED)]
    bag = [{"id": i, "entry": e, "count": 1, "slot": slot} for i, (e, slot) in enumerate((w for w in worn if w[0]), 1)]
    return {"bag": bag, "next_item": len(bag) + 1}
