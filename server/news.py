"""The two pages the game shows over its title screen: Server News and Update Notes (Update Notes opens by itself,
once, when the title screen appears).

Update Notes are written for the players, not taken from the commits, which speak of packets and tables: a commit that
changes something a player can notice adds its line here, under the date of the day, and goes out with the server's
next update. No new client is needed. Plain ASCII, without the signs the client reads as markup: < > [ ] ^ ~ \\
(tools/check_news.py).
"""

GAME_VERSION = "0.4.8"      # the last installer handed out

SERVER_NEWS = f"""Welcome to the server!

Latest version of the game: {GAME_VERSION}. To update, run the new installer on the same folder: your settings stay.

Stuck somewhere? Options, Help, Break Away takes you to the nearest cemetery.

Something does not work? Options, Gameloft Connect, Report to GM: write what happened, and it reaches who runs the server.
"""

# (date, lines), the latest first
UPDATES = [
    ("January 2, 2027 - game version 0.4.8", [
        "New installer: the key that clears the target also stops your attack at once.",
        "The automatic attack uses the weapon for the distance: the one in hand up to 4 metres, the bow or crossbow up to 25.",
        "Selecting an enemy no longer attacks it: start with Auto Attack or an attack skill. Clearing the target stops the attack.",
        "Arrows, bolts and spells that fly take effect when they reach the enemy.",
        "Skills from talents (Split Shot, Scatter Shot, Blade Blast, Iron Smite...) grow with your level, up to their last rank.",
        "The trainers no longer sell the old skill books, which taught nothing: every rank comes with your level.",
        "All class skills were checked against their descriptions: wrong damage, healing and durations were corrected.",
        "Pick All takes everything in the window, also from the other corpses around.",
        "Dungeons: who leaves the team or the game is taken out, and can go back into the same run if still in the team.",
        "A dungeon starts over 5 minutes after the last player has left it, or when you change its difficulty.",
        "These notes: what is new, every time you start the game.",
    ]),
    ("December 30, 2026 - game version 0.4.7", [
        "New installer: the mouse wheel scrolls lists and turns the pages of bag and shop, and the game has a new icon.",
        "Bosses use their own abilities: silence, slowing, shields, and healing you can interrupt. Their loot was redone.",
        "The three World Bosses of Polynia Island are there. Rare monsters take their original time to come back.",
        "Dungeons: who is killed stays dead until the run ends, and the monsters of a group attack together.",
        "Falling from high up hurts. Nobody can call a mount with monsters after them.",
        "Team quests: what one member gathers or loots counts for everybody who needs it.",
        "Buyback Merchant: the last 12 items you sold, at the price you got.",
        "Flame Knight as in the original: you need another hero of level 70, and it starts at level 65.",
        "Hide Helmet, deleting a character and cancelling your own buffs work.",
    ]),
    ("December 26, 2026 - game version 0.4.6", [
        "New installer: F11 full screen, F12 keys, Shift+F12 options. The wheel zooms the open map and shows its icons.",
        "Whispers, team chat and guild chat work. Guilds from level 15.",
        "Every team has a dungeon of its own, and the stones near the dungeons call the team there.",
        "Every race has its own active skill and masteries.",
        "Rangers draw the bow. Training dummies stay in place and do not fight back.",
    ]),
]

UPDATE_NOTES = "\n\n".join("\n".join([date] + ["- " + line for line in lines]) for date, lines in UPDATES)

# "type" of getmessages -> page (libGame 0x6c9704 and 0x6c92d4). The others are left without an answer on purpose:
# 3 and 4 lobby, 5 notifications, 7 maintenance, 8 shop offers, 9 "a new version is out".
PAGES = {"1": SERVER_NEWS, "6": UPDATE_NOTES}


def messages(kind):
    """The client shows the "description" of the first message (libGame 0xdf9a34)."""
    return [{"description": PAGES[kind].strip()}] if kind in PAGES else []
