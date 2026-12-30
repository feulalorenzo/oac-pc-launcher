"""A dungeon of its own for each team: monsters, bosses, chests and doors are those of its run, and nobody outside the
team meets them (wiki, "Dungeons": a team explores "without other players' interference"; "Reset All Dungeons" starts
over). Who has no team has its own.

The map of a hero or creature inside a dungeon is a Place: the number of the map, and the run. Two Places are equal
only if both are; next to a plain number only the map counts. So whatever asks "same map?" sees teams apart.

Who is killed in a run stays dead until it ends. Ours: who leaves the team inside a dungeon is taken out of it; a run nobody
is in any more ends after KEEP_S, and one whose bosses are all dead when somebody comes in again from outside.
"""
import itertools
import time

import chat
import dungeon
from common import log

KEEP_S = 30 * 60
_next = itertools.count(1)
RUNS = {}                 # run -> when somebody was last seen in it
OWN = {}                  # character id -> its run without a team


class Place(int):
    def __new__(cls, map_id, run=0):
        p = super().__new__(cls, map_id)
        p.run = run
        return p

    def __eq__(self, other):
        return int(self) == other and (not isinstance(other, Place) or other.run == self.run)

    def __ne__(self, other):
        return not self == other

    __hash__ = int.__hash__


def run_of(place):
    """The run of a map (0: the open world, that everybody shares)."""
    return getattr(place, "run", 0)


def new():
    run = next(_next)
    RUNS[run] = time.monotonic()
    return run


def own(cid):
    if OWN.get(cid) not in RUNS:
        OWN[cid] = new()
    return OWN[cid]


def inside(run):
    """The sessions in a run."""
    return [s for s in list(chat.ONLINE.values())
            if getattr(s, "hero", None) is not None and run_of(s.hero.get("map", 1)) == run]


def done(run, map_id, legend):
    """Are all the bosses of this dungeon dead in this run?"""
    import bosses
    import world
    names = dungeon.bosses_of(map_id, legend)
    dead = {bosses.name(cr) for (_, leg, r), cr in world._live.items()
            if r == run and cr.map == map_id and cr.dead and leg == bool(legend and cr.has_legend)}
    return bool(names) and all(x in dead for x in names)


def place(s, map_id):
    """The map as the hero of `s` enters it, with its run if it is a dungeon."""
    import group
    map_id = int(map_id)
    if map_id not in dungeon.DUNGEON_MAPS:
        return map_id
    run, g = run_of(s.hero.get("map", 1)), group.of(s)
    if run not in RUNS:                    # from outside: a dungeon of more maps is one run
        if g is None:
            run = own(s.hero["id"])
        else:
            if g.run not in RUNS:
                g.run = new()
            run = g.run
        if done(run, map_id, dungeon.is_legend(s.hero, map_id)) and not inside(run):
            run = OWN[s.hero["id"]] = new()
            if g is not None:
                g.run = run
    RUNS[run] = time.monotonic()
    log(f"GS dungeon {map_id}: {s.hero['name']} is in run {run}")
    return Place(map_id, run)


def joined(g, s):
    """A hero enters a team: the dungeon it is already in becomes the team's, if the team is in none."""
    run = run_of(s.hero.get("map", 1))
    if len(g.ids) == 1:
        g.run = run or own(s.hero["id"])
    elif run and not inside(g.run):
        g.run = run


def left(g, cid, s):
    """The hero is out of the team, which keeps the run."""
    import gs
    import teleport
    if OWN.get(cid) == g.run:
        del OWN[cid]
    if len(g.ids) == 1:
        OWN[g.ids[0]] = g.run              # the last one goes on alone
    if s is None or run_of(s.hero.get("map", 1)) != g.run or not [x for x in inside(g.run) if x is not s]:
        return
    out = teleport.way_out(s.hero)
    if out is None or gs.fight(s).dead:    # the dead come back outside
        return
    chat.system(s, "You have left the team: you are taken out of its dungeon.")
    teleport.go(s, out[2], out[3:6])


def reset(s):
    """Team > "Reset All Dungeons"."""
    import group
    g = group.of(s)
    if g is not None and g.leader != s.hero["id"]:
        return chat.system(s, "Only the leader of the team can reset the dungeons.")
    if run_of(s.hero.get("map", 1)) or (g is not None and inside(g.run)):
        return chat.system(s, "Leave the dungeon first: nobody of the team can be inside.")
    if g is not None:
        g.run = 0
    OWN.pop(s.hero["id"], None)
    chat.system(s, "All dungeons have been reset.")


def settle():
    """Every minute: the runs nobody has been in for a while end."""
    import lostbosses
    import objects
    import world
    now = time.monotonic()
    for run in {run_of(s.hero.get("map", 1)) for s in list(chat.ONLINE.values()) if getattr(s, "hero", None)}:
        if run:
            RUNS[run] = now
    over = {run for run, t in RUNS.items() if now - t > KEEP_S}
    if not over:
        return
    for run in over:
        del RUNS[run]
    for cid in [c for c, run in OWN.items() if run in over]:
        del OWN[cid]
    for states in (world._live, objects._live, lostbosses._turn):      # the run is the last part of their keys
        for k in [k for k in states if k[-1] in over]:
            del states[k]
    for cr in [c for c in world.AWAY if run_of(c.map) in over]:
        world.AWAY.discard(cr)
    log(f"GS dungeons: {len(over)} runs over, {len(RUNS)} left")
