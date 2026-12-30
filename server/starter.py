"""Where a new hero begins and what it wears.

Place: in front of the character who gives the first quest of its race (quests.tbl col 7 = races, level 1),
next to the training dummies: the villages are those of the wiki (Fallen Leaf in the Arcadian Forest for
Humans and Elves, the Roar Military School in the Tanned Land for Orcs and Undead, the Mendel Village).
Clothes: no table and no page says which ones a new hero had. The items table has four sets of level 1 that
nobody sells, drops or gives, two of cloth and two of leather, as many as the first four classes: these are
the ones used here, with the weapons of level 1 the class can hold (our choice).

The Flame Knight is different, as in the original (wiki, "Flame Knight"): only for an account that has a hero of level
70, it enters the world on Flare Island at level 65, and its own quests (all for level 65 and more, the first one,
"Choose Your Path", in the Boot Camp) bring it to 70. It wears what the tables have for it alone, at level 65, and
nobody sells, drops or gives: the six Squire pieces and the Knight Halberd. No money, as nothing says how much.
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
SQUIRE, HALBERD = (12237, 12238, 12239, 12240, 12241, 12242), 12581
HEAD, SHOULDERS, CHEST, LEGS, FEET, HANDS, MAIN_HAND, RANGED = 0, 2, 4, 5, 6, 7, 13, 15
FLAME_KNIGHT, KNIGHT_LEVEL, KNIGHT_NEEDS = 5, 65, 70
KYRIAN = 5273                                    # who gives "Choose Your Path"
OUTFIT = {                                       # class -> clothes, main hand, ranged weapon
    1: (ROOKIE_LEATHER, SWORD, 0),               # Warrior
    2: (ROOKIE_CLOTH, STAFF, 0),                 # Mage
    3: (VENTURER, KNIFE, CROSSBOW),              # Ranger
    4: (FRIAR, LONG_STAFF, 0),                   # Monk
}


def allowed(kind, others):
    """May an account with these heroes make one of this class?"""
    return kind != FLAME_KNIGHT or any(c.get("level", 1) >= KNIGHT_NEEDS for c in others)


def place(race, kind=0):
    """map, position and direction of a new hero of this race: near the quest giver, looking at it."""
    first = KYRIAN if kind == FLAME_KNIGHT else FIRST_QUEST.get(race, GURU)
    r = next(r for r in world._spawns if r[1] == first)
    x, y, z, o = r[3:7]
    return {"map": r[2], "pos": [x + NEAR * math.sin(o), y, z - NEAR * math.cos(o)],
            "facing": (o + math.pi) % (2 * math.pi)}


def outfit(kind):
    """What it has on and its level, as the fields of the character."""
    if kind == FLAME_KNIGHT:
        level, worn = KNIGHT_LEVEL, [*zip(SQUIRE, (HEAD, SHOULDERS, CHEST, LEGS, FEET, HANDS)), (HALBERD, MAIN_HAND)]
    else:
        clothes, weapon, ranged = OUTFIT.get(kind, OUTFIT[1])
        level, worn = 1, [*zip(clothes, (CHEST, LEGS, FEET)), (weapon, MAIN_HAND), (ranged, RANGED)]
    bag = [{"id": i, "entry": e, "count": 1, "slot": slot} for i, (e, slot) in enumerate((w for w in worn if w[0]), 1)]
    return {"level": level, "bag": bag, "next_item": len(bag) + 1}
