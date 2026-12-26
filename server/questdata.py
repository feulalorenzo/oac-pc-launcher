"""What the client's quest tables do not say, filled in by hand (used by quests.py).

creature_quest_starter / creature_quest_finisher leave some quests without who gives or closes them, creature_spawns
has no place for some characters, and nothing says what an "event" objective (quests.tbl col 117..120) was: the scripts
were on the original server. The texts of the quests do say it. Everything in this file is read from those texts, from
the names and from the zones of quests_zones; positions of characters are the centre of the zone where the quest
sends the hero, so they are ESTIMATES of a metre or two.

tools/check_quests.py goes through every quest and says which ones can be done.
"""
import math

# --- who gives and who closes ---------------------------------------------------------------------------------
# creature, quest. Mostly escorts (the prisoner itself asks for help) and replies of who has just closed the previous one
GIVERS = [
    (738, 16), (2587, 79), (1244, 80), (1000, 127), (1030, 141), (1008, 159), (1009, 160), (1073, 193), (1087, 229),
    (1502, 443), (1610, 488), (1622, 514), (1977, 578), (1699, 628), (2579, 709), (3167, 842), (3169, 846),
    (4002, 1170), (5278, 1496), (5931, 1661), (5931, 1666), (6139, 1712), (6337, 1742), (7095, 1936), (7095, 1937),
    (6143, 1719), (6144, 1720), (6145, 1721), (6146, 1722), (6148, 1724), (6148, 1725), (5996, 1510), (5996, 1511),
    (5074, 1438), (6532, 1775), (6515, 1761), (6408, 1748),
    # who stands exactly where these daily quests are handed in: Arzarany, Kristna and Wendney of the Aryurumoka
    *((2773, q) for q in (737, 738, 739, 780, 781)), *((3059, q) for q in (767, 768, 769, 770)),
    *((2831, q) for q in (810, 811, 812, 813, 814)),
    # the other days of the Spring Festival's daily quests: with who gives the first
    (5424, 1542), (5424, 1543), (5425, 1545), (5425, 1546), (5433, 1561),
    # Killua's parchments: nothing says who drops them, so the bounty hunter hands them out
    *((6639, q) for q in (1804, 1807, 1810, 1813, 1816, 1819))]
CLOSERS = [
    (738, 16), (1009, 159), (5833, 1648), (5996, 1510), (3878, 1077),
    *((2773, q) for q in (737, 738, 739, 780, 781)), *((3059, q) for q in (767, 768, 769, 770)),
    *((2831, q) for q in (810, 811, 812, 813, 814)),
    (5424, 1542), (5424, 1543), (5425, 1545), (5425, 1546), (5433, 1561)]
# the tables name a character that is nowhere, and another one with the same name stands in the hand-in zone
# (Fan Jun has no zone either: his quests are with Fan Li, of the same traders)
SAME_NPC = {4851: 4794, 6482: 6958, 5977: 6042, 6521: 6515}
# ground object, quest: "say hello to..." and other calls written on the bulletin board that already has 782 and 825
OBJECT_GIVERS = [(294, 783), (294, 784), (294, 785), (294, 826)]

# --- characters without a place ----------------------------------------------------------------------------------
# creature: quest whose hand-in zone is its place. (Tommy has to be found there, Temple waits for who Abe sends, ...)
NPCS = {1009: 159, 2587: 70, 3795: 1044, 6140: 1713, 6515: 1761, 6408: 1748, 4382: 1318, 4945: 1425, 4282: 1223,
        5433: 1540, 2808: 766, 2892: 779}

# --- sellers without a place: creature, map, x, height, z, facing. Liu Yao trades Rattle-Drums for what opens the altar of
# the Valley of Dreams (teleport.py); that it stands with the merchants of its entrance is our estimate
# The other two are elsewhere too, but stand also in the hand-in zone of "Final Test" (Roar Military School) and of "Say
# Hello to Brechet Darksear" (Greenmont), where there was nobody.
SELLERS = [(6459, 49, -298.6, 5.0, 314.5, 1.6), (2261, 7, -2730.7, 28.3, 120.7, 1.6), (2480, 13, -170.9, -5.0, 28.8, 0.0)]

# --- ground objects without a place: object, quest, how many around the centre of its first zone -----------------
OBJECTS = [(57, 133, 1), (330, 858, 10), (907, 1750, 6)]
# "Put out all 4 fires": four kinds of fire, only the third is in the world (five of them)
SAME_OBJECT = {194: 196, 195: 196, 197: 196}

# --- items ------------------------------------------------------------------------------------------------------
# item: characters who hand it over when the hero with the quest talks to them
ITEM_FROM = {
    3165: (1075,), 4994: (1078,), 8921: (4034,), 8923: (4126,), 8931: (4033,), 14273: (6763,), 14264: (6709, 6737),
    14266: (6709, 6737), 14274: (5753,), 11181: (4978,)}
# item: monsters that leave it, from the text of its quest
_GIFT_THIEVES, _RISING_FLARE = (4377, 4378, 4379, 4380, 4381), (39, 40, 41, 42)
ITEM_DROPS = {3144: (926,), 10028: _GIFT_THIEVES, 12918: (5762,), 12679: (5692,), 15555: (7261, 7263)}
# "Lava Cores in the dungeons of The Great Desert": item: maps where every monster can leave it
MAP_ITEMS = {7506: (18, 19)}
# "from all of the Bosses in Dungeons": item: (maps or None for every dungeon, only in Legend mode)
BOSS_ITEMS = {10772: (None, False), 10773: (None, False), 10774: (None, False), 10775: (None, False),
              10797: (None, True), 10650: (None, True), 10651: (None, True), 10652: (None, True), 10653: (None, True),
              13335: (_RISING_FLARE, True), 12915: (_RISING_FLARE, True)}
# monsters that leave an item that starts a quest, if the hero can have the quest: the pendants of Nigel, the sigils
# of Nacher's collection
START_DROPS = {5761: (12783, 12784, 12785, 12786, 12787, 12788, 12789, 13516),
               3129: (8372, 8373, 8374, 8375, 8376, 8377, 8378), 3542: (8372, 8373, 8374, 8375, 8376, 8377, 8378)}
# object: [(quest, item)] it gives, missing in staticobject_quest_item_binding: the pot by Li Meng, that in the original
# asked for the ingredients of the quest before
OBJECT_GIVES = {532: [(1349, 10727), (1352, 10727)]}
# items of quests on sale in the rune shop (price in the item's own row)
RUNE_GOODS = (13603,)
# quest: (item, how many) given with the quest, where the tables have only the use (col 67) and not the item (col 17)
GIVE = {886: (7734, 1), 1223: (9080, 10), 1496: (12332, 5), 1559: (12469, 1), 1561: (12384, 10), 1761: (13514, 1),
        1804: (13604, 1), 1807: (13605, 1), 1810: (13606, 1), 1813: (13607, 1), 1816: (13608, 1), 1819: (13609, 1)}

# --- objectives (quest, place 0..3): what completes them ----------------------------------------------------------
#   kill=(creatures)  talk=(creatures)  reach=True: being in the zone  use=True: the quest's item in the zone
#   any=True: any ability in the zone (first lessons)  win="arena"/"battlefield": a match won
HAND = {
    (754, 0): {"kill": (2224,)},                                    # the sword's own ability makes the crabs vanish
    (1094, 0): {"use": True, "near": (3892,)},                      # the antidote, on Annie
    (1202, 0): {"kill": (3832,)}, (1203, 0): {"kill": (3835,)}, (1208, 0): {"kill": (3843,)},
    (1209, 0): {"kill": (3844,)}, (1799, 0): {"kill": (6648,)},
    (1829, 0): {"kill": (6718,)}, (1797, 0): {"kill": (6547, 6548)},
    (1984, 0): {"kill": (7490,)}, (1984, 1): {"kill": (7491,)},     # "put to rest" with a scripture: here, beaten
    (1938, 0): {"kill": (7052,)}, (1939, 0): {"kill": (7053,)},     # the crystals: one for each alchemist of that kind
    (112, 0): {"talk": (994,)}, (231, 0): {"reach": True}, (278, 0): {"talk": (1755,)},
    (839, 0): {"talk": (3164,)}, (839, 1): {"talk": (3165,)}, (839, 2): {"talk": (3166,)}, (839, 3): {"talk": (3216,)},
    (906, 0): {"talk": (3682, 3683, 3684, 3685)}, (911, 0): {"talk": (3420, 3421)},
    (1932, 0): {"talk": (6155, 6156)}, (1932, 1): {"talk": (6166,)}, (1932, 2): {"talk": (6167,)},
    (1950, 1): {"reach": True}, (1783, 0): {"win": "battlefield"}, (1783, 1): {"win": "arena"},
    (443, 0): {"kill": (1502,)}, (1180, 0): {"talk": (4166,)}, (1180, 1): {"talk": (4127, 4166)},
}
# quest: the zone where its enemy appears is the one of this other quest
SAME_ZONE = {1725: 1724}

# (quest, place): the other quest that completes it when it is handed in
AFTER = {(923, 0): 924, (923, 1): 925, (923, 2): 910}

# quests that cannot be done, and why: nobody offers them
CLOSED = {
    1311: "foot race: no races on this server", 1312: "mounted race: no races on this server",
    1436: "Fruit Bomb game: not on this server",
    816: "Sayiddy has no place in the tables, nor has the road to walk with him",
    1615: "nobody has the Halberd of Conflagration", 1616: "after 1615",
    **{q: "the exchange of gifts between players is not on this server" for q in range(1956, 1961)}}


def _zone(q, col):
    import tables
    quest = next(r for r in tables.load("quests")[1] if r[0] == q)
    return next((z for z in tables.load("quests_zones")[1] if z[0] == quest[col] and z[0]), None)


FIRST_NPC, FIRST_OBJECT, SPAWN_COLUMNS, OBJECT_COLUMNS = 5300000, 5300000, 42, 16


def npc_rows():
    """The characters of NPCS as rows of creature_spawns (id, creature, map, x, y, z, facing...)."""
    out = []
    for i, (entry, q) in enumerate(NPCS.items()):
        z = _zone(q, 23)
        r = [0] * SPAWN_COLUMNS
        r[:7] = FIRST_NPC + i, entry, z[1], z[2], z[3], z[4], 0.0
        out.append(r)
    for i, row in enumerate(SELLERS):
        r = [0] * SPAWN_COLUMNS
        r[0], r[1:7] = FIRST_NPC + 1000 + i, row
        out.append(r)
    return out


def object_rows():
    """The objects of OBJECTS as rows of staticobject_spawns, in a small ring around the centre of the zone."""
    out = []
    for proto, q, n in OBJECTS:
        z = _zone(q, 19)
        for k in range(n):
            a, d = 2 * math.pi * k / n, 0.0 if n == 1 else 3.0 + 2.0 * (k % 3)
            r = [0] * OBJECT_COLUMNS
            r[:9] = FIRST_OBJECT + len(out), proto, z[1], z[2] + d * math.cos(a), z[3], z[4] + d * math.sin(a), 0.0, a, 0.0
            r[11:14] = 1.0, 1.0, 1.0
            out.append(r)
    return out
