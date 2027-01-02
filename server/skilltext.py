"""Skills whose text promises other numbers than their row in spell_effect: here the text wins.

The text is what the player reads in the game, and what the wikis of the players' skills copy. All the skills of the
five classes were compared (tools/check_skills.py -t shows both): most differences are only words (two hands at 393 for
"786 damage", 60..66% for "63%"), these are not. Left as in the table, where the text is the one of the rank before or
was never updated: Flame Unfurled 6, Tiger Claw Strike 10, Mega Crush 6, Earthquake 2-6, Phoenix Storm 6-7, and Toxic
Trap, whose own effect says 40% and 4 s.
"""
BASE, RANDOM, MISC = 9, 10, 11             # spell_effect


def _ranks(ids, effect, col, values):
    return {s: {effect: {col: v}} for s, v in zip(ids, values)}


# spell -> {effect 0..4: {column: value}}
NUMBERS = {
    16336: {1: {BASE: 0, RANDOM: 0, MISC: 175}, 2: {BASE: 0, RANDOM: 0, MISC: 175}},       # Fierce Dragon
    17618: {0: {BASE: 100}, 1: {BASE: 1400}},                                              # ... its special effect
    16306: {0: {BASE: 160}},                                                               # Mega Crush 1
    16307: {0: {BASE: 187, MISC: 125}},                                                    # Starcrusher 1
    **_ranks((16334, 18235, 18236, 18237, 18238, 18239, 18645), 0, MISC, [175] * 7),       # Soul Leech
    17857: {0: {BASE: 320, RANDOM: 40}},                                                   # Phoenix Storm 1 (Divine)
    **_ranks((18048, 18608), 0, RANDOM, (299, 478)),                                       # Rapid Healing 10, 11
    # Restore: the text has the sum, here it is one of the 6 times; Fire of Faith: of the 3
    **_ranks((17894, 18049, 18050, 18051, 18052, 18053, 18054, 18055, 18056, 18057, 18607), 0, BASE,
             [round(n / 6) for n in (200, 215, 245, 295, 370, 500, 660, 860, 1100, 1505, 2408)]),
    **_ranks((17856, 18127, 18128, 18129, 18130, 18131, 18619), 1, BASE,
             [round(n / 3) for n in (189, 294, 420, 582, 780, 1110, 1760)]),
    **_ranks((16776, 16777), 0, BASE, (228, 272)),                                         # Decapitate 3, 4
    17158: {0: {MISC: 48}},                                                                # Fireball 2
    18650: {1: {BASE: 35}, 3: {BASE: 35}},                                                 # Einherjar Possessed 2
    18697: {1: {BASE: 35}, 3: {BASE: 35}},
    18701: {1: {MISC: 30}},                                                                # Retaliate
    18706: {0: {BASE: 200}},                                                               # Kindness Flame
    18807: {0: {BASE: 450}, 1: {BASE: 10}, 2: {BASE: 10}},                                 # Power Infusion
    18811: {0: {BASE: 550}, 1: {BASE: 10}, 2: {BASE: 10}},                                 # Angel's Wing
    18810: {0: {BASE: 8000}},                                                              # Divine Cure
    17670: {0: {BASE: 20}}, 19180: {0: {BASE: 20}},                                        # Khalin's Blessing
    17660: {1: {BASE: 50}},                                                                # Light Hook
    # Shadow Brace casts the blast of the plain Smoke Vortex (225%): its own, 287% of the attack power within 6 m
    17976: {4: {4: 4, 5: 600.0, 7: 22, 8: 0, BASE: 287, MISC: 29}},
}
LASTS = {16808: 3000, 16952: 3000}         # ms: the silence of Sonic Slash, Nightmare


def correct(spells, effects):
    """Changes the rows in place: every module has the same ones (tables.load)."""
    for s, changes in NUMBERS.items():
        for i, cols in changes.items():
            row = effects[spells[s][33 + i]]
            for col, v in cols.items():
                row[col] = v
    for s, ms in LASTS.items():
        spells[s][31] = ms
