"""Dungeon modes (Normal / Legend) and the weekly progress of Legend dungeons, ported from 1.3.

In the client: menu, Team, "Dungeon" tab (DlgTeamSetting: btndungeonmodeleft/right, btndungeonsave).
  C->S 0x690  u8 mode (0 Normal, 1 Legend) when saved (sender 0x597dc8; the client keeps it at
              hero+0xa4c0)
  S->C 0x691  u8 mode, u32 result (0x5652ac, as 1.3 0x70a): 0 = done; otherwise the choice goes back
  S->C 0x692  u8 mode (0x56536c, as 1.3 0x70b): the mode at login
  C->S 0x689  empty: "Reset All Dungeons" after its confirmation (nothing to reset here)

Our rules (the real ones lived on Gameloft's server):
- in Legend the dungeons (map_info col 2 = 2) use the legendary version of every monster
  (creature_spawns col 35, level 60-62); Swamp Eye has its own map (15 -> 16);
- every legendary boss killed counts 1 in the weekly progress (reset on Monday); at the limit the
  legendary bosses drop no loot until the next week;
- a dungeon is finished when all its bosses fell to the same hero (or its team), in any order and also on
  different days; the bosses with no legendary version are left out (guests of the festivals: Nigel, Wukong...).
"""
import datetime
import struct

import characters
import tables
from common import log

NORMAL, LEGEND = 0, 1
MAP_INFO = {r[0]: r for r in tables.load("map_info")[1]}
DUNGEON_MAPS = {m for m, r in MAP_INFO.items() if r[2] == 2 and m != 9}   # 9 = SandBox
LEGEND_MAP = {15: 16}                    # dungeons with a separate legendary map
WEEKLY_LIMIT = 20
POLYNIA, WORLD_BOSS_LEVEL = 23, 70      # Polynia Island; the open world's bosses made for a team


def week():
    y, w, _ = datetime.date.today().isocalendar()
    return f"{y}-{w}"


def mode(c):
    return c.get("dungeon_mode", NORMAL)


def legend_here(c):
    """Are the creatures of the current map the legendary ones (creature_spawns col 35)?"""
    return mode(c) == LEGEND and c.get("map", 1) in DUNGEON_MAPS


def done(c):
    if c.get("legend_week") != week():
        c["legend_week"], c["legend_done"] = week(), 0
    return c.get("legend_done", 0)


def target_map(c, map_id):
    """The map to enter: in Legend Swamp Eye leads to its legendary map (and back in Normal)."""
    if mode(c) == LEGEND:
        return LEGEND_MAP.get(map_id, map_id)
    back = {v: k for k, v in LEGEND_MAP.items()}
    return back.get(map_id, map_id)


def entry(c, map_id, pos):
    """(map, pos) to really enter: the legendary Swamp Eye is another map with its own entrance
    (map_info col 5..7)."""
    new = target_map(c, map_id)
    if new == map_id:
        return map_id, pos
    return new, list(MAP_INFO[new][5:8])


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
    c["dungeon_mode"] = new
    characters.update(c["id"], dungeon_mode=new)
    s.send(0x691, struct.pack("<BI", new, 0))
    log(f"GS dungeon mode: {'Legend' if new == LEGEND else 'Normal'}")


def on_boss_killed(s, cr):
    """A boss died: a legendary one counts in the weekly progress. False if the limit is already
    reached (no loot)."""
    import chat
    c = s.hero
    if not getattr(cr, "legend", False):
        return True
    if done(c) >= WEEKLY_LIMIT:
        log(f"GS legend progress: weekly limit reached ({WEEKLY_LIMIT}), no loot")
        chat.system(s, f"Weekly Legend limit reached ({WEEKLY_LIMIT}/{WEEKLY_LIMIT}): no loot until next week.")
        return False
    c["legend_done"] = done(c) + 1
    characters.update(c["id"], legend_week=c["legend_week"], legend_done=c["legend_done"])
    chat.system(s, f"Weekly Legend progress: {c['legend_done']}/{WEEKLY_LIMIT}")
    log(f"GS legend progress: {c['legend_done']}/{WEEKLY_LIMIT}")
    return True


_bosses = {}


def bosses_of(map_id, legend):
    """Names of the bosses to beat to finish a dungeon."""
    import bosses
    import world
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
    return have == todo
