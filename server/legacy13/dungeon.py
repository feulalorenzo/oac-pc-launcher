"""Dungeon modes (Normal / Legend) and weekly progress of the legendary dungeons.

In the client (group menu, "Dungeon Setting" tab at the top right):
  C->S 0x709  u8 mode (0 Normal, 1 Legend; 2..5 "Challenge %s", not used) after the confirmation
              "Changing the Dungeon mode will reset all your progress in all Dungeons" (0x14010a870)
  S->C 0x70a  u8 mode, u32 result (0x14010f540): 0 = done, writes "Current Dungeon mode is %s" and
              saves the mode in the hero (+0x9300); otherwise = the choice goes back and the error
              text 0x14016b100(result) appears
  S->C 0x70b  u8 mode (0x14010f600): sets the mode (at login) and writes the same message
  C->S 0x704  empty: "Reset All Dungeons" (confirmation 0x5d4); the answer is not known yet
  "Weekly progress %d/%d" bar (0x1402cd190): hero fields 73 (done) and 74 (limit); with limit 0
              the bar does not appear

Our rules (the real ones were on Gameloft's server):
- in Legend the dungeons use the legendary version of every monster (creature_spawns col 35, level
  60-62); Swamp Eye has a map of its own (15 -> 16);
- every legendary boss killed is worth 1 in the weekly progress (reset on Monday); once the limit is
  reached the legendary bosses drop no more loot until the following week."""
import datetime
import struct

from common import log

NORMAL, LEGEND = 0, 1
DUNGEON_MAPS = {14, 15, 16, 17, 18, 19, 22}
LEGEND_MAP = {15: 16}                    # dungeons with a separate legendary map
WEEKLY_LIMIT = 20
FIELD_DONE, FIELD_LIMIT = 73, 74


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


def exhausted(c):
    return done(c) >= WEEKLY_LIMIT


def target_map(c, map_id):
    """Map to enter: in Legend, Swamp Eye leads to its legendary map (and the other way round)."""
    if mode(c) == LEGEND:
        return LEGEND_MAP.get(map_id, map_id)
    back = {v: k for k, v in LEGEND_MAP.items()}
    return back.get(map_id, map_id)


def send_progress(s):
    import combat
    c = s.hero
    s.send(0x10e, combat.value_update(s.hero_guid, {FIELD_DONE: done(c), FIELD_LIMIT: WEEKLY_LIMIT}))


def on_map_loaded(s):
    s.send(0x70b, struct.pack("<B", mode(s.hero)))
    send_progress(s)


def on_set_mode(s, new):
    c = s.hero
    if new not in (NORMAL, LEGEND):
        s.send(0x70a, struct.pack("<BI", mode(c), 1))
        return
    if c.get("map", 1) in DUNGEON_MAPS and new != mode(c):
        log(f"dungeon mode: refused ({new}), the hero is inside a dungeon")
        s.send(0x70a, struct.pack("<BI", new, 1))
        return
    c["dungeon_mode"] = new
    s.send(0x70a, struct.pack("<BI", new, 0))
    log(f"dungeon mode: {'Legend' if new == LEGEND else 'Normal'}")
    s.save()


def on_boss_killed(s, cr):
    """Legendary boss killed: +1 to the weekly progress. Returns False if the limit has already been
    reached (no loot)."""
    c = s.hero
    if not getattr(cr, "legend", False):
        return True
    if exhausted(c):
        log(f"legendary progress: weekly limit reached ({WEEKLY_LIMIT}), no loot")
        import mail
        mail.notify(s, f"Weekly legend limit reached ({WEEKLY_LIMIT}/{WEEKLY_LIMIT}): no loot until next week.")
        return False
    c["legend_done"] = done(c) + 1
    send_progress(s)
    log(f"legendary progress: {c['legend_done']}/{WEEKLY_LIMIT}")
    return True
