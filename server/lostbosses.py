"""Bosses that a script of the original server called in: they are missing from creature_spawns.

Original: who they are, level, life, damage, look, shouts (creature_proto, creature_shout, the client's spells) and
the loot listed in creature_loot.txt (oac-global.com; the Legend loot of Relic's Key, of Cosmo and all that of the
Abyss of Limitless Gears from the wiki).
Where they stand is worked out from the client's own data, never written there as such:
- a mark of the game: Skale (a hidden creature in the middle of the second boss room, where the teleport
  "boss1_to_boss2" leads), Paullus Stone (the developers' copy of his laboratory, map 0, has the same coordinates),
  Mechanical Origin (the device that led the fight, on its platform, teleport "dungeon_to_boss");
- the room is certain, the exact point is our estimate: Ilystin (the arena closed by the four magic walls), Crethiyum
  (throne room), Zargis (by the last chest), Wethvive (Hall of Throne), Golden Goliath (Gold Dragon's Den),
  Yilhdaan (last room), Surma (the hidden hall of Into the Darkness, teleport "surma_entry_to_boss"; for a quest, she
  does not count to finish the dungeon), Cosmo (the round arena past the cells, a mark on the dungeon's map), Alr-Rahjil (Relic's Key, where the
  wiki puts the last of the 14 waves);
- Hathraad and Kermode: at two of the other three points of the waves; which one was whose is a guess. The waves
  themselves (an altar called them in) are not here.
- the seven of the Seven Pagoda: each floor has a hidden creature (5873) in the middle; the bosses follow each other in
  creature_proto, that they follow each other on the floors in the same order is our estimate. Normal mode has only
  two of them in the tables;
- the World Bosses of Polynia Island: where the hidden creature that called each one in stands ("mangler_main_control",
  "abyssal_main_control"; Rammer's, "dragon_main_control", is told only by the place, the mine where the wiki puts him);
- Wu Kong: his room is certain (teleport "teleport_to_monkey"), the point is that of a sound of the room.
Rebirth of Faith: the five came one at a time, Gunnar-Thyne last, chosen in a dialog; here each one comes when the
one before has fallen (LINES), in a fixed order.
Metal Ziggurat: Emblemach has the same point as Core in creature_spawns, and a hidden "T3_Boss_hider" kept it away
until its time. The quests that ask for it say Legend mode, where it is level 72 like the others: that it comes when
Core has fallen is our estimate.
"""
FIRST = 0x500000            # spawn ids: above creature_spawns, below pets (0x600000)
COLS, GROUP, LEGEND = 42, 34, 35

# id, normal entry, Legend entry (0: none), map, x, height, z, facing (0 looks to -z)
WHERE = [
    (0, 2667, 2670, 14, -547.0, 11.7, -2481.0, 3.1),            # Cosmo
    (1, 2619, 0, 15, -83.0, 39.0, 155.0, 4.7),                  # Hathraad
    (2, 2620, 0, 15, -166.0, 40.2, 92.0, 2.6),                  # Kermode
    (3, 2621, 0, 15, -86.0, 47.0, 94.0, 3.9),                   # Alr-Rahjil
    (4, 2651, 0, 16, -83.0, 39.0, 155.0, 4.7),
    (5, 2654, 0, 16, -166.0, 40.2, 92.0, 2.6),
    (6, 2655, 0, 16, -86.0, 47.0, 94.0, 3.9),
    (7, 2974, 2977, 19, 1408.0, 29.0, -750.0, 0.0),             # Crethiyum
    (8, 2975, 2978, 19, 1091.0, -70.0, -816.0, 0.0),            # Zargis
    (9, 3111, 3541, 22, 224.5, 68.0, 258.5, 3.1),               # Wethvive
    (10, 3651, 4229, 26, -768.0, 41.0, -642.0, 3.1),            # Ilystin
    (11, 3711, 4231, 26, -374.0, 61.0, -642.0, 4.7),            # Mechanical Origin
    (12, 4768, 4761, 34, 52.7, 46.3, 609.0, 1.6),               # Jamnysae
    (13, 4746, 4773, 34, 52.7, 46.3, 609.0, 1.6),               # Usnemor
    (14, 4782, 4731, 34, 52.7, 46.3, 609.0, 1.6),               # Galand
    (15, 4815, 4813, 34, 52.7, 46.3, 609.0, 1.6),               # Gunnar-Thyne
    (16, 6440, 6503, 50, 829.3, 60.0, 83.2, 4.6),               # Skale
    (17, 6777, 7002, 53, 598.0, 10.4, -532.0, 1.6),             # Golden Goliath
    (18, 7049, 7050, 55, 1366.6, -3.2, -1116.0, 0.0),           # Yilhdaan
    (19, 7346, 7354, 59, 1754.6, 10.0, -349.4, 1.6),            # Paullus Stone
    (20, 5873, 5686, 43, 1246.1, 12.9, -353.4, 3.1),            # Seven Pagoda: Wrath Wolf
    (21, 5774, 5687, 43, 929.6, 12.9, -537.9, 3.2),             # Nightmare Beast
    (22, 5873, 5688, 43, 1246.3, 12.9, -537.7, 3.1),            # Gluttonous Lion
    (23, 5873, 5689, 43, 929.9, 12.9, -351.6, 3.1),             # Pride's Blade
    (24, 5873, 5690, 43, 1086.2, 12.9, -608.5, 3.2),            # Slothful Bear
    (25, 5775, 5691, 43, 1087.3, 12.9, -288.9, 3.1),            # Greedy Devil
    (26, 5873, 5692, 43, 1086.6, 5.3, -440.3, 3.1),             # Envy's Tree
    (27, 6404, 6397, 49, -51.9, 6.62, 365.7, 2.0),              # Wu Kong
    (28, 6339, 0, 40, -50.0, 44.6, 353.0, 2.4),                 # Surma
    (29, 6838, 0, 51, 866.92, 0.82, -239.17, 0.0),              # Mangler (Prism Shoal)
    (30, 7320, 0, 51, 1051.24, 11.96, 498.76, 0.0),             # Abyssal Lord (Ice Geyser Marsh)
    (31, 7521, 0, 51, 712.77, 29.9, 283.5, 0.0),                # Rammer (Xenocine Mine)
]
# The World Bosses of Polynia Island -> the hidden creature that called them in: its place is theirs, and its times in
# creature_proto say how long until they come back (10 minutes to 2, 4 and 6 hours)
WORLD_BOSSES = {6838: 7404, 7320: 7405, 7521: 7524}
SHADOW_PRINCE = 28470
CORE, EMBLEMACH = 26530, 28739
# Places that hold one boss at a time: their spawn ids in the order they come, and whether the ones after the first
# come only in Legend mode
LINES = [([SHADOW_PRINCE, FIRST + 12, FIRST + 13, FIRST + 14, FIRST + 15], False),
         ([CORE, EMBLEMACH], True)]
# Rows of creature_spawns that must not be there: the device of Mechanical Origin's fight (hostile, 100 millions of
# life, in the place of the boss); a friendly copy of Core, a prop of its script, standing inside the real one;
# the hidden creatures that called in the World Bosses, in the same place as theirs
OUT = {26657, 26540, 35076, 35077, 35263}
# Their loot comes from the wiki, that lists only the pieces of the boss: one is always there (our estimate)
OWN_LOOT = {2651, 2654, 2655, 2670, 3651, 3711, 4229, 4231}

_turn = {}                  # (place in LINES, Legend or not, run of the dungeon) -> whose turn it is


def rows():
    out = []
    for i, normal, legend, m, x, y, z, o in WHERE:
        r = [0] * COLS
        r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[LEGEND] = FIRST + i, normal, m, x, y, z, o, legend
        out.append(r)
    return out


def _line(spawn_id):
    return next((i for i, (line, _) in enumerate(LINES) if spawn_id in line), None)


def waiting(spawn_id, legend, place=0):
    """Is it not yet the turn of this boss?"""
    i = _line(spawn_id)
    return i is not None and LINES[i][0][_turn.get((i, bool(legend), getattr(place, "run", 0)), 0)] != spawn_id


def on_gone(cr):
    """The corpse of a boss has disappeared: the next of its line comes. None if there is no line."""
    import world
    i, legend = _line(cr.id), cr.legend
    if i is None or waiting(cr.id, legend, cr.map):
        return None
    line, only_legend = LINES[i]
    if only_legend and not legend:
        return None
    if getattr(cr.map, "run", 0) and cr.id == line[-1]:
        return None                 # in a dungeon of one's own nobody comes back
    k = _turn[i, legend, getattr(cr.map, "run", 0)] = (line.index(cr.id) + 1) % len(line)
    return world.get(line[k], legend, cr.map)
