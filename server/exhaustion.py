"""Exhaustion: how many Legend dungeons a hero can do in a day.

The game's own rules (String_Menu 8129, wiki "Dungeons"): every boss killed in Legend mode tires the hero; at 100
no Legend dungeon lets the hero in, and a portal inside one takes the hero out (but who is inside can go on);
at 3:00 GMT it goes back to 0. Energy Tablets take it to 0 at once (items 6520, 14427: "ChangeCap" -200).
In the client: hero fields 71 (now) and 72 (most), the bar of Team > Dungeon and of the dungeons ("Exhaustion: %d / %d").
The guild gets vitality every 50 (text 0x973).

Points per boss: BOSSES and MAPS are on the wiki. The other dungeons are our estimate: SHARE for the whole dungeon,
as in Eidolon's Horizon (10 + 12 + 18) and The Madness in Arcadian Forest (18 + 22), split among its bosses.

To switch it off, also with the server running: tools/admin.py exhaustion off (or on), that is the file
data/exhaustion_off.
"""
import os

import characters
import dungeon
from common import DATA_DIR, game_day, log

FIELD, FIELD_MOST = 71, 72
MOST = 100
GUILD_STEP = 50
BOSSES = {"Healique": 10, "Wethvive": 12, "Nacher": 18, "Arkolian": 18, "Lendoerl": 22}
MAPS = {34: 15}                         # Flame: Rebirth of Faith, each boss
SHARE, ONE_MOST = 40, 20
OFF = os.path.join(DATA_DIR, "exhaustion_off")


def on():
    return not os.path.exists(OFF)


def now(c):
    day, n = c.get("exhaustion", ("", 0))
    return n if on() and day == str(game_day()) else 0


def fields(c):
    return {FIELD: now(c), FIELD_MOST: MOST}


def send(s):
    import arena
    import combat
    s.tired_shown = now(s.hero), arena.honor_today(s.hero)
    s.send(0x9e, combat.value_update(s.hero_guid, {**fields(s.hero), **arena.honor_fields(s.hero)}))


def settle():
    """Every minute: the players in the game see the new day, and the switch turned."""
    import arena
    import chat
    for s in list(chat.ONLINE.values()):
        if getattr(s, "tired_shown", None) != (now(s.hero), arena.honor_today(s.hero)):
            send(s)


def change(s, n):
    """n more (or less) exhaustion. False if nothing changes: a tablet is not wasted."""
    import guild
    c = s.hero
    before = now(c)
    after = max(0, min(MOST, before + n))
    if after == before or not on():
        return False
    c["exhaustion"] = [str(game_day()), after]
    characters.update(c["id"], exhaustion=c["exhaustion"])
    send(s)
    log(f"exhaustion: {c['name']} {before} -> {after}")
    if after // GUILD_STEP > before // GUILD_STEP:
        guild.lively(s, "exhaustion")
    return True


def worth(cr):
    """The exhaustion a legendary boss gives."""
    import bosses
    name = bosses.name(cr).strip()
    if name in BOSSES:
        return BOSSES[name]
    if cr.map in MAPS:
        return MAPS[cr.map]
    return min(ONE_MOST, round(SHARE / max(1, len(dungeon.bosses_of(cr.map, True)))))


def on_boss_killed(s, cr):
    if cr.map not in dungeon.DUNGEON_MAPS or not dungeon.is_legend(s.hero, cr.map):
        return
    if change(s, worth(cr)) and now(s.hero) >= MOST:
        tell(s)


def shut(c, map_id):
    """Is this map a Legend dungeon that does not let the hero in?"""
    return map_id in dungeon.DUNGEON_MAPS and dungeon.is_legend(c, dungeon.target_map(c, map_id)) and now(c) >= MOST


def closed(s, map_id):
    """The same for a hero that wants to go there from outside, who is told why."""
    if dungeon.target_map(s.hero, map_id) == s.hero.get("map", 1) or not shut(s.hero, map_id):
        return False
    log(f"exhaustion: {s.hero['name']} cannot enter map {map_id}")
    tell(s)
    return True


def tell(s):
    import chat
    chat.system(s, "You are exhausted and will no longer be able to access any Legend mode dungeon today.")   # String_Script 179
