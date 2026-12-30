"""The abilities that belong to each boss (bosses.py plays them).

Who has which one: the pages of haradon-world.com. Spell ids, kinds, cast times and effects: spell_new, whose spells
carry the same names. The tables have no cooldowns, and their damage is meant for a group: those two are ours, and so is
a gentler version of what kills everybody at once (Detonation, Deadly Judgment). What only a script of the original
server knew how to do (Ancient Sacrifice, Sailen Suffer, The Massive Mirage, Sweet Dream...) is left out.
"""


def A(kind, spell, mult, cd, cast=0, radius=0.0):
    """kind, spell for animation/name, damage multiplier, cooldown s, cast ms, radius/range (kinds: bosses.py)"""
    return {"kind": kind, "spell": spell, "mult": mult, "cd": cd, "cast": cast, "radius": radius}


OWN = {
    # Knahswahs Prison: Executioner, Cosmo, Ariel
    "Whirlwind": A("nova", 2675, 2.4, 18, 2000, 9),
    "Osseous Blade Armor": A("shield", 2674, 0.5, 30, 0, 8),
    "Reaping": A("cleave", 2683, 2.2, 9),
    "Cold Curse": A("nova", 2633, 1.8, 18, 3000, 20),
    "Flame Curse": A("ground", 2634, 2.2, 13, 1500, 5),
    "Thunder Curse": A("bolt", 2632, 2.4, 10, 3000, 35),
    "Demon Metamorphosis": A("rage", 2635, 0.3, 60, 0, 20),
    "Shadow Erode": A("dot", 2637, 0.35, 20),
    "Shadow Shield": A("shield", 2638, 0.5, 40, 0, 8),
    "Devour Puppet": A("heal", 2636, 0.06, 45, 3000),
    "Decayed Seed": A("stun", 2652, 1.0, 20),
    "Detonation": A("nova", 2657, 4.0, 40, 6000, 15),       # 30 s of cast, then death for everybody: ours can be dodged
    "Putrefying": A("dot", 2651, 0.35, 14),
    # Trial of the Eristar and its dragon
    "Circled Cut": A("nova", 3916, 2.4, 14, 1500, 5),
    "Fearless": A("shield", 3925, 0.8, 40, 0, 6),
    "Laceration": A("dot", 3942, 0.4, 14),
    "Crazy": A("rage", 3919, 0.5, 40, 0, 12),
    "Multi Frostbolt": A("slow", 3922, 1.6, 9, 3000, 35),
    "Multi Fireball": A("bolt", 3923, 2.2, 12, 3000, 35),
    "Prayer": A("heal", 3924, 0.05, 35, 3000),
    "Group Healing": A("heal", 3926, 0.08, 50, 5000),
    "Flame Breath": A("cleave", 3927, 2.0, 9),
    "Burn Out": A("nova", 3928, 2.8, 24, 2500, 14),
    "Subzero": A("slow", 3929, 0.6, 26, 0, 30),
    "Ice Meteor": A("ground", 3930, 2.4, 13, 2500, 6),
    "Electrostatic Field": A("dot", 3931, 0.35, 28),
    "Earthquake": A("stun", 3933, 1.2, 32),
    "Poison Erosion": A("dot", 3934, 0.3, 22),
    # Kha-Anata, Titehelm
    "Skeleton Spell": A("cleave", 1611, 1.9, 9),
    "Undead the Grudge": A("bolt", 6112, 2.2, 13, 2500, 40),
    "Silent": A("silence", 6036, 0.6, 24, 0, 40),
    "Magic Shield": A("shield", 6037, 0.5, 40, 0, 10),
    "Spikeweed": A("stun", 6561, 1.4, 20),
    "Storm Shell": A("nova", 6552, 2.6, 16, 2500, 10),
    "Bug Blast": A("ground", 6554, 2.4, 12, 2000, 6),
    "Sweep": A("cleave", 6611, 2.0, 9),
    # Sailen temple: Sacharist, Crethiyum, Zargis
    "Disciplinary Lightning": A("bolt", 6735, 2.0, 8, 1500, 40),
    "Consecrated Blood": A("heal", 6673, 0.08, 50, 6000),
    "Consecrated Soul": A("shield", 6672, 0.5, 45, 0, 10),
    "Shield Bash": A("cleave", 6674, 1.8, 10),
    "Trident Throw": A("slow", 6675, 2.0, 12, 1500, 30),
    "Well Power": A("rage", 6677, 0.5, 45, 0, 12),
    "Stun": A("stun", 6663, 1.2, 24),
    "Feeble Soul": A("dot", 6662, 0.4, 18),
    "Fire Ball": A("bolt", 6691, 2.0, 9, 2000, 25),
    "Multiple Water Arrow": A("bolt", 6690, 1.8, 12, 2000, 25),
    "Sacrificial Flame": A("nova", 6664, 2.6, 24, 2500, 14),
    "Rock Shield": A("shield", 6707, 0.4, 40, 0, 10),
    # Hall of Nightmares: Healique, Wethvive, Nacher
    "Nightmare": A("silence", 7099, 1.6, 16, 0, 30),
    "Asphyxia": A("feeble", 7124, 0.8, 24, 0, 30),
    "Lethargy": A("slow", 7129, 0.8, 22, 0, 40),
    "Sleepwalking": A("dot", 7135, 0.4, 18),
    "Courage": A("rage", 7192, 0.25, 40, 0, 10),
    "Hypersomnia": A("stun", 7189, 0.8, 26),
    # Metal Ziggurat: Patridon, X-11A, Core, Emblemach
    "Mangle": A("cleave", 7709, 2.2, 10),
    "Impale": A("dot", 7710, 0.45, 16),
    "Quake": A("stun", 3963, 1.2, 22),                      # Earthquake
    "Brutal Impact": A("stun", 14964, 1.4, 22),
    "Phase Silence": A("silence", 13105, 0.6, 26, 0, 40),
    "Furious Frosts": A("slow", 13107, 1.4, 18, 1500, 40),
    "The Grasping Flames": A("dot", 13110, 0.35, 16),
    "Frost Bolt": A("bolt", 13071, 1.8, 8, 1500, 30),
    "Nightmare Net": A("nova", 13126, 2.4, 28, 3000, 14),
    # Lendoerl, Arkolian
    "Holy Punishment": A("dot", 11927, 0.35, 20),
    "Mind Control": A("stun", 11811, 0.6, 30),
    "Holy Storm": A("stun", 11829, 1.6, 20),
    "Holy Symbol": A("dot", 11830, 0.35, 14),
    "Infect": A("dot", 11926, 0.3, 26),
    "Fire Explosion": A("ground", 11810, 2.4, 12, 2000, 6),
    "Evil Stare": A("stun", 11812, 0.8, 24),
    "Defense Break": A("cleave", 11815, 2.0, 9),
    "Beast Dance": A("nova", 11817, 2.4, 20, 2000, 9),
    # Brand, Teresa, Gunnar-Thyne, Sydell, Ned
    "Shadow Burst": A("nova", 12473, 2.4, 16, 2500, 14),
    "Bloody Contract": A("rage", 12474, 0.2, 35, 0, 10),
    "Deadly Judgment": A("nova", 12476, 3.6, 40, 4500, 15),     # certain death in the tables: ours can be dodged
    "Divine Spring": A("ground", 12479, 2.2, 12, 2000, 8),
    "Divine Arrow": A("bolt", 12480, 2.0, 8, 1500, 25),
    "Holy Fire of Judgment": A("dot", 12482, 0.4, 16),
    "Magma": A("nova", 12483, 2.6, 18, 2500, 10),
    "Divine Heal": A("heal", 12491, 0.05, 40, 3000),            # Immobilizing Strike calls it
    "Insane Erosion": A("rage", 12493, 0.15, 40, 0, 20),
    "Absolute Disability": A("rage", 12494, 0.25, 55, 0, 20),
    "Lightning Flame": A("nova", 12496, 2.2, 22, 2000, 12),
    "Flame Storm": A("ground", 12499, 2.6, 14, 2000, 8),
    "Soul Extraction": A("stun", 12541, 1.2, 24),
    "Power Strike": A("cleave", 12504, 2.4, 10),
    "Deadly Poison": A("dot", 12503, 0.4, 15),
    "Earth Strike": A("nova", 12501, 2.4, 18, 2000, 8),
    "Fist Strike": A("cleave", 12502, 2.2, 9),
    "Fear": A("stun", 12508, 0.8, 26),
    "Summoned Inferno": A("ground", 12510, 2.4, 13, 1500, 5),
    # Killer Crocy, Hellspawn Barbarian, Surma; Zodiac, Crystal Wolf, Annemone
    "Crippler": A("slow", 13324, 1.6, 14, 0, 8),
    "Toxic Bite": A("dot", 13327, 0.4, 14),
    "Killer Crush": A("cleave", 13328, 2.4, 11),
    "Ruthless Roar": A("nova", 13330, 3.0, 26, 4000, 15),
    "The Demon's Touch": A("silence", 14075, 1.4, 20, 0, 40),
    "Diabolical Decree": A("ground", 14073, 2.2, 13, 1500, 8),
    "Demon's Grip": A("stun", 14072, 1.6, 22),
    "Charm": A("stun", 15041, 0.6, 28),
    "Curse of Agony": A("dot", 12698, 0.45, 16),
    "Divine Light": A("bolt", 16580, 2.0, 10, 2000, 30),
    "Vicious Venom": A("feeble", 14491, 0.8, 20, 0, 30),
    "Charred Flesh": A("dot", 14492, 0.4, 13),
    "Toxic Cloud": A("ground", 14500, 2.4, 14, 2000, 8),
    "Mortal Wound": A("cleave", 14428, 2.0, 10),
    "Grim Reaper": A("nova", 14431, 2.6, 20, 2500, 10),
    "Hemorrhage": A("dot", 14433, 0.4, 14),
    "Massacre": A("nova", 14430, 3.0, 32, 4000, 14),
    "Shield of Shadow Blaze": A("shield", 14477, 0.5, 35, 0, 10),
    "Shadow Fog": A("ground", 14481, 2.4, 13, 2000, 6),
    "Arctic Blast": A("slow", 14489, 1.8, 15, 1500, 40),
    # Debronee, Festus, Syphax Zotar
    "Blindness": A("feeble", 14999, 1.0, 20, 0, 30),
    "Flames Unchained": A("dot", 15000, 0.4, 14),
    "Silent Shadow": A("silence", 15004, 1.2, 22, 0, 30),
    "Shadow Barrage": A("bolt", 15006, 2.0, 10, 1500, 25),
    "Shadow Mire": A("ground", 7259, 2.4, 13, 2000, 6),
    "Poison Thorn": A("dot", 14991, 0.4, 14),
    "Wraith Blast": A("dot", 14992, 0.5, 16),
    "Wraith Explosion": A("nova", 2381, 2.8, 24, 4000, 10),     # Wraith Blast too
    # Yilhdaan
    "Shock Wave": A("nova", 18872, 2.6, 20, 2500, 8),           # Shock
    # World Bosses
    "Open Wound": A("dot", 13093, 0.4, 14),
    "Freeze": A("stun", 5187, 1.0, 22),
    "Aquarius": A("nova", 18487, 2.4, 24, 3000, 15),
    "Shock": A("silence", 18483, 1.6, 20, 0, 40),
    "Nerve Poison": A("dot", 20509, 0.4, 16),
    "Slow": A("slow", 20557, 1.6, 15, 1500, 20),
    "Great Freeze": A("nova", 20511, 3.0, 28, 5000, 15),        # Freeze of the Abyssal Lord
    "Great Stun": A("nova", 20912, 3.0, 24, 3000, 10),          # Stun of Rammer
    "Toxic": A("stun", 20508, 0.6, 32),
    "Brutality": A("rage", 20856, 0.4, 35, 0, 8),
}

# What the players read: the names inside spell_new are the developers' ("Pain_Field", "forst blast")
SAME = {"Quake": "Earthquake", "Great Freeze": "Freeze", "Great Stun": "Stun", "Shock Wave": "Shock",
        "Wraith Explosion": "Wraith Blast"}
for _n, _a in OWN.items():
    _a["name"] = SAME.get(_n, _n)


def P(*names, phases=((50, "adds:2"), (20, "enrage")), enrage=0, more=False):
    """more: the pages have others without a name or an effect: the generic ones of its kind fill up to three."""
    out = {"abilities": [OWN[n] for n in names], "phases": list(phases), "more": more}
    if enrage:
        out["enrage"] = enrage
    return out


_DEBRONEE = P("Blindness", "Flames Unchained", "Silent Shadow", "Shadow Barrage")
# normal entry (the Legend one shares it) -> abilities
SCRIPTS = {
    2666: P("Whirlwind", "Osseous Blade Armor", "Reaping", phases=[(60, "adds:2"), (25, "enrage")]),
    2667: P("Cold Curse", "Flame Curse", "Thunder Curse", "Shadow Erode", "Shadow Shield", "Devour Puppet",
            "Demon Metamorphosis"),
    2668: P("Decayed Seed", "Detonation", "Putrefying"),
    2737: P("Circled Cut", "Fearless", phases=[(30, "enrage")], enrage=3919),
    2738: P("Laceration", "Crazy"),
    2739: P("Multi Frostbolt", "Multi Fireball", phases=[(30, "enrage")]),
    2740: P("Prayer", "Group Healing", phases=[(30, "enrage")]),
    2743: P("Flame Breath", "Burn Out", "Subzero", "Ice Meteor", "Electrostatic Field", "Earthquake", "Poison Erosion",
            phases=[(50, "adds:3"), (20, "enrage")]),
    2852: P("Skeleton Spell", "Undead the Grudge", "Silent", "Magic Shield",
            phases=[(60, "adds:2"), (30, "adds:2"), (15, "enrage")]),
    2881: P("Spikeweed", "Storm Shell", "Bug Blast", "Sweep", phases=[(50, "adds:2"), (30, "enrage")],
            enrage=6556),                                                       # Titehelm's Frenzy
    2973: P("Disciplinary Lightning", "Consecrated Blood", "Consecrated Soul"),
    2974: P("Shield Bash", "Trident Throw", "Well Power"),
    2975: P("Stun", "Feeble Soul", "Fire Ball", "Multiple Water Arrow", "Rock Shield", "Sacrificial Flame",
            phases=[(80, "stronger"), (60, "stronger"), (40, "stronger"), (20, "enrage")], enrage=6665),  # Endless Power
    3110: P("Nightmare", enrage=7446, more=True),
    3111: P("Asphyxia", "Lethargy", "Sleepwalking", enrage=7446),
    3129: P("Courage", "Hypersomnia", phases=[(50, "adds:3"), (20, "enrage")], enrage=7446, more=True),
    3680: P("Electrostatic Field", more=True),
    3740: P("Mangle", "Impale", more=True),
    3742: P("Quake", "Electrostatic Field", more=True),
    4929: P("Brutal Impact", "Phase Silence", "Furious Frosts", "The Grasping Flames", "Frost Bolt", "Nightmare Net"),
    4354: P("Holy Punishment", "Mind Control", "Holy Storm", "Holy Symbol", "Infect"),
    4358: P("Fire Explosion", "Mind Control", "Evil Stare", "Defense Break", "Beast Dance"),
    4647: P("Shadow Burst", "Bloody Contract", "Deadly Judgment", "Divine Spring"),
    4648: P("Divine Arrow", "Divine Spring", "Holy Fire of Judgment", "Magma", "Holy Punishment"),
    4649: P("Divine Heal", "Insane Erosion", "Absolute Disability", "Holy Fire of Judgment", "Lightning Flame",
            "Flame Storm", "Soul Extraction"),
    4625: P("Power Strike", "Deadly Poison", "Earth Strike"),
    4626: P("Fist Strike", "Lethargy", "Fear", "Mangle", "Summoned Inferno"),
    5167: P("Crippler", "Toxic Bite", "Killer Crush", "Ruthless Roar"),
    5290: P("The Demon's Touch", "Diabolical Decree", "Demon's Grip"),
    6339: P("Charm", "Curse of Agony", "Divine Light"),
    5458: P("Vicious Venom", "Charred Flesh", "Toxic Cloud", "Stun"),
    5460: P("Mortal Wound", "Grim Reaper", "Hemorrhage", "Massacre"),
    5461: P("Shield of Shadow Blaze", "Shadow Fog", "Arctic Blast"),
    5738: _DEBRONEE,
    5739: _DEBRONEE,
    5743: P("Charm", "Shadow Mire", "Poison Thorn", "Wraith Blast", "Shield Bash"),
    5780: P("Wraith Blast", "Wraith Explosion"),
    7049: P("Shock Wave", more=True),
    7158: P("Stun", more=True),
    7165: P("Shadow Fog", more=True),
    7166: P("Fear", more=True),
    7476: P("Slow", "Brutality", more=True),
    7477: P("Nightmare", "Fear", more=True),
    7492: P("Demon Metamorphosis", "Stun", more=True),
    7346: P("Stun", "Slow", more=True),
    6838: P("Open Wound", "Freeze", "Aquarius", "Shock"),
    7320: P("Nerve Poison", "Slow", "Stun", "Great Freeze", "Toxic"),
    7521: P("Great Stun", "Brutality"),
}
