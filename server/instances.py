"""A dungeon of its own for each team: monsters, bosses, chests and doors are those of its run, and nobody outside the
team meets them (wiki, "Dungeons": a team explores "without other players' interference"; "Reset All Dungeons" starts
over). Who has no team has its own.

The map of a hero or creature inside a dungeon is a Place: the number of the map, and the run. Two Places are equal
only if both are; next to a plain number only the map counts. So whatever asks "same map?" sees teams apart.

Who is killed in a run stays dead until it ends. Ours: who leaves the team or the game inside a dungeon is taken out of
it, and who comes back finds the same run; a run ends when nobody has been in it for KEEP_S, or when the hero or its team
changes the dungeon mode or resets the dungeons.
"""
import itertools
import time

import characters
import chat
import dungeon
from common import log

KEEP_S = 5 * 60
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
            if run and getattr(s, "hero", None) is not None and run_of(s.hero.get("map", 1)) == run]


def seen(s):
    """The hero of `s` is in its run now: who moves or leaves the world calls it just before."""
    run = run_of(s.hero.get("map", 1))
    if run in RUNS:
        RUNS[run] = time.monotonic()


def outside(c):
    """The hero enters the world: who was in a dungeon is at its entrance, and can go back into the same run."""
    import teleport
    out = teleport.way_out(c) if c.get("map", 1) in dungeon.DUNGEON_MAPS else None
    if out is not None:
        c["map"], c["pos"] = out[2], [float(v) for v in out[3:6]]
        characters.update(c["id"], map=c["map"], pos=c["pos"])


def place(s, map_id):
    """The map as the hero of `s` enters it, with its run if it is a dungeon."""
    import group
    map_id = int(map_id)
    seen(s)
    if map_id not in dungeon.DUNGEON_MAPS:
        return map_id
    settle()
    run, g = run_of(s.hero.get("map", 1)), group.of(s)
    if run not in RUNS:                    # from outside: a dungeon of more maps is one run
        if g is None:
            run = own(s.hero["id"])
        else:
            if g.run not in RUNS:
                g.run = new()
            run = g.run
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
    if s is None or not run_of(s.hero.get("map", 1)):
        return
    out = teleport.way_out(s.hero)
    if out is None:
        return
    chat.system(s, "You have left the team: you are taken out of its dungeon.")
    if gs.fight(s).dead:
        return gs.on_revive_cemetery(s, b"")
    teleport.go(s, out[2], out[3:6])


def asleep(g):
    """Nobody of the team is online and it ends: each of them can still go back into its run."""
    if g.run in RUNS:
        OWN.update(dict.fromkeys(g.ids, g.run))


def forget(s):
    """The next dungeon of the hero starts over; that of its team too, unless somebody is still inside."""
    import group
    g = group.of(s)
    if g is not None and not inside(g.run):
        g.run = 0
    OWN.pop(s.hero["id"], None)


def reset(s):
    """Team > "Reset All Dungeons"."""
    import group
    g = group.of(s)
    if g is not None and g.leader != s.hero["id"]:
        return chat.system(s, "Only the leader of the team can reset the dungeons.")
    if run_of(s.hero.get("map", 1)) or (g is not None and inside(g.run)):
        return chat.system(s, "Leave the dungeon first: nobody of the team can be inside.")
    forget(s)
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
