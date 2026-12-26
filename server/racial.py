"""Race masteries (spell_new category 11): one active skill and passive ones for each race, all from level 1.

  Human   Traveler's Campfire        +5% experience of kills      +1% spell critical and parry
  Elf     Nocturne of the Forest     mounts called in half time   +1% hit and spell hit
  Orc     Edification of the Clan    food eaten in half time      +1% critical and parry
  Undead  Sight of Pretender         crafts done in half time     +1% critical and spell critical
  Mendel  Harvest of the Mendel Tree minerals dug in half time    +1% hit and dodge

The active ones are cast by classfx.py like the class skills (10 minutes of cooldown, not during a fight). The numbers
are those of the tables; only how much nearer Sight of Pretender lets the hero go is our guess (SNEAK)."""

RACES = {0: 3000, 1: 3004, 2: 3008, 3: 3012, 7: 3016}        # race -> active skill; +2 and +3 are its passive ones
ACTIVE = tuple(RACES.values())
CAMPFIRE, NOCTURNE, EDIFICATION, PRETENDER, HARVEST = ACTIVE
MOUNTS, FOOD, CRAFTS, MINERALS = 1, 2, 3, 7                  # the race that does it in half the time
MINING = 2                                                   # spell_new: "Gather Mine"
SNEAK = 0.5            # part of the distance at which monsters notice a hero under Sight of Pretender


def active(c):
    first = RACES.get(c.get("race", 0))
    return [first] if first else []


def passives(c):
    return [s + n for s in active(c) for n in (2, 3)]


def known(c):
    return active(c) + passives(c)


def time(c, what):
    """Part of the time it takes the hero to do `what`."""
    return 0.5 if c.get("race", 0) == what else 1
