"""Dungeon modes (Normal / Legend), ported from 1.3.

In the client: menu, Team, "Dungeon" tab (DlgTeamSetting: btndungeonmodeleft/right, btndungeonsave).
  C->S 0x690  u8 mode (0 Normal, 1 Legend) when saved (sender 0x597dc8; the client keeps it at
              hero+0xa4c0)
  S->C 0x691  u8 mode, u32 result (0x5652ac, as 1.3 0x70a): 0 = done; otherwise the choice goes back
  S->C 0x692  u8 mode (0x56536c, as 1.3 0x70b): the mode at login
  C->S 0x689  empty: "Reset All Dungeons" after its confirmation (instances.py)

Our rules (the real ones lived on Gameloft's server):
- in Legend the dungeons (map_info col 2 = 2) use the legendary version of every monster
  (creature_spawns col 35, level 60-62); Swamp Eye has its own map (15 -> 16);
- the level to enter is map_info col 4, in Legend mode 60 at least;
- every legendary boss killed tires the hero (exhaustion.py);
- a dungeon is finished when all its bosses fell to the same hero (or its team), in any order and also on
  different days; the bosses with no legendary version are left out (guests of the festivals: Nigel, Wukong...).
"""
import struct

import characters
import tables
from common import log

NORMAL, LEGEND = 0, 1
MAP_INFO = {r[0]: r for r in tables.load("map_info")[1]}
DUNGEON_MAPS = {m for m, r in MAP_INFO.items() if r[2] == 2 and m != 9}   # 9 = SandBox
LEGEND_LEVEL = 60                       # map_info col 4 of map 16, and the wiki
LEGEND_MAP = {15: 16}                    # dungeons with a separate legendary map
POLYNIA, WORLD_BOSS_LEVEL = (51, 23), 70      # Polynia Island and Eternal Frostlund; the open world's bosses made for a team


def mode(c):
    return c.get("dungeon_mode", NORMAL)


def legend_here(c):
    """Are the creatures of the current map the legendary ones (creature_spawns col 35)?"""
    return mode(c) == LEGEND and c.get("map", 1) in DUNGEON_MAPS


def target_map(c, map_id):
    """The map to enter: in Legend Swamp Eye leads to its legendary map (and back in Normal)."""
    if mode(c) == LEGEND:
        return LEGEND_MAP.get(map_id, map_id)
    back = {v: k for k, v in LEGEND_MAP.items()}
    return back.get(map_id, map_id)


def entry(c, map_id, pos):
    """(map, pos) to really enter: the legendary Swamp Eye is another map with the same land, so the same
    entrance (map_info col 5..7 of map 16 is the place outside, in the Swamp of Wyrms)."""
    return target_map(c, map_id), pos


def on_loaded(s):
    s.send(0x692, struct.pack("<B", mode(s.hero)))


def on_set_mode(s, new):
    c = s.hero
    if new not in (NORMAL, LEGEND):
        s.send(0x691, struct.pack("<BI", new, 1))
        return
    if c.get("map", 1) in DUNGEON_MAPS and new != mode(c):
        log(f"GS dungeon mode: refused ({new}), the hero is inside a dungeon")
        s.send(0x691, struct.pack("<BI", new, 1))
        return
    if new != mode(c):
        import instances
        instances.forget(s)
    c["dungeon_mode"] = new
    characters.update(c["id"], dungeon_mode=new)
    s.send(0x691, struct.pack("<BI", new, 0))
    log(f"GS dungeon mode: {'Legend' if new == LEGEND else 'Normal'}")


def level_for(c, map_id):
    """The level a dungeon asks for in the mode of the hero (0: not a dungeon)."""
    m = target_map(c, map_id)
    if m not in DUNGEON_MAPS:
        return 0
    return max(MAP_INFO[m][4], LEGEND_LEVEL if is_legend(c, m) else 0)


def too_low(s, map_id):
    """Is the hero, that comes from outside, too low for this dungeon? It is told so."""
    import chat
    c = s.hero
    need = level_for(c, map_id)
    if c.get("map", 1) in DUNGEON_MAPS or c.get("level", 1) >= need:
        return False
    log(f"GS dungeon {map_id}: {c['name']} is level {c.get('level', 1)}, {need} needed")
    chat.system(s, f"You need to reach level {need} to access the dungeon.")        # String_Script 178
    return True


_bosses = {}


def bosses_of(map_id, legend):
    """Names of the bosses to beat to finish a dungeon."""
    import bosses
    import world
    map_id = int(map_id)
    if (map_id, legend) not in _bosses:
        rows = [r for r in world.spawns(map_id) if bosses.is_boss(world.Creature(r, legend))]
        rows = [r for r in rows if len(r) > 35 and r[35] not in (0, r[1])] or rows
        _bosses[map_id, legend] = {bosses.name(world.Creature(r, legend)) for r in rows}
    return _bosses[map_id, legend]


def is_legend(c, map_id):
    return map_id in LEGEND_MAP.values() or mode(c) == LEGEND


def finished(s, cr):
    """A boss of a dungeon fell to the hero or its team: was it the last one?"""
    import bosses
    import chat
    import teleport
    c = s.hero
    legend = is_legend(c, cr.map)
    todo, name = bosses_of(cr.map, legend), bosses.name(cr)
    if name not in todo:
        return False
    key, fallen = f"{cr.map}{'L' if legend else ''}", c.setdefault("bosses_fallen", {})
    have = set(fallen.get(key, ())) & todo | {name}
    if have == todo:
        fallen.pop(key, None)
    else:
        fallen[key] = sorted(have)
    characters.update(c["id"], bosses_fallen=fallen)
    log(f"GS dungeon {cr.map}{' Legend' if legend else ''}: {len(have)}/{len(todo)} bosses")
    if cr.map == 22 and cr.id == teleport.HEALIQUE:
        chat.system(s, "The way to the second part is open: step to the left or to the right of where Healique stood.")
    return have == todo
