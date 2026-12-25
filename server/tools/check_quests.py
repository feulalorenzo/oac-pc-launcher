"""Goes through every quest of the tables and says which ones a hero can do, without a client.

    python3 tools/check_quests.py            the ones that cannot be done, with the reason
    python3 tools/check_quests.py --how      what the server asks for in the objectives that are not kills or items
    python3 tools/check_quests.py 79 443     only these quests

For each race and class a hero of the highest level does everything it can, quest after quest: who gives a quest and
who closes it must be in the world, the quests that come before must be done, and every objective needs something that
completes it (monsters, objects, characters, places, things to use, items that somebody drops, sells or gives). It
does not know whether a place can be walked to, nor how strong a monster is.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import items      # noqa: E402
import loot       # noqa: E402
import merchants  # noqa: E402
import objects    # noqa: E402
import questdata  # noqa: E402
import quests     # noqa: E402
import world      # noqa: E402

RACES = {0: "human", 1: "elf", 2: "orc", 3: "undead", 7: "mendel"}
CLASSES = {1: "warrior", 2: "mage", 3: "ranger", 4: "monk", 5: "flame knight"}
OBJECTS = {r[1] for r in objects._SPAWNS}
SOLD = {r[2] for e in {r[1] for r in world._spawns} for _, rows in merchants.tabs(e) for r in rows}
SOLD |= {r[2] for _, rows in merchants.tabs(merchants.RUNE_SHOP) for r in rows}
DROPPED = {e for m, d in loot.DB.items() if quests.placed(m) for e in d.get("drops", ())}
REWARDS = {}
for _q in quests.QUESTS:
    for _e, _ in quests.fixed_items(_q) + quests.choice_items(_q):
        REWARDS.setdefault(_e, set()).add(_q)


def made():
    import crafting
    return {x[0] for _, products in crafting.RECIPES.values() for x in products}


MADE = made()


def there(entries):
    return [e for e in entries if quests.placed(e)]


def item_from(q, o):
    """Where the item of an objective comes from, "" if nobody knows."""
    if any(e == o.item and n >= o.items for e, n in quests.given_items(q)):
        return "handed over"
    if there(questdata.ITEM_FROM.get(o.item, ())):
        return "given by somebody"
    if (q, o.item) in quests.FROM_OBJECTS:
        return "ground objects"
    if o.creatures:
        if there(o.creatures):
            return "its creatures"
        return "its creatures, called" if quests.summon_zones(q) else ""
    if there(questdata.ITEM_DROPS.get(o.item, ())):
        return "monsters named in the text"
    if o.item in questdata.BOSS_ITEMS or o.item in questdata.MAP_ITEMS:
        return "dungeons"
    if any(o.item in v for v in questdata.START_DROPS.values()):
        return "starts it"
    if any(e == o.item for p in quests.PREV.get(q, ()) for e, _ in quests.given_items(p)):
        return "from the quest before"
    if o.item in DROPPED:
        return "monsters"
    if o.item in SOLD:
        return "merchants"
    if o.item in MADE:
        return "crafting"
    if quests.ring_sources(q, o):
        return "monsters of the zone"
    return "rewards" if o.item in REWARDS else ""


def trouble(q, done=None):
    """Why this quest cannot be done (a list, empty if it can)."""
    out = []
    if q in questdata.CLOSED:
        return [f"closed: {questdata.CLOSED[q]}"]
    if not quests.offered(q):
        out.append("nobody gives it")
    if not (any(q in qs and quests.placed(e) for e, qs in quests.FINISHERS.items())
            or any(q in qs and p in OBJECTS for p, qs in quests.OBJECT_FINISHERS.items())):
        out.append("nobody closes it")
    some = False
    for o in quests.objectives(q):
        r = quests.QUESTS[q]
        if not o:
            some = some or bool(r[quests.C_KILL_COUNTS + o.i] or r[quests.C_ITEMS + o.i])
            continue
        some = True
        if o.item:
            how = item_from(q, o)
            if not how:
                out.append(f"objective {o.i}: nobody has {items.name(o.item)} ({o.item})")
            elif how == "rewards" and done is not None and not REWARDS[o.item] & done:
                out.append(f"objective {o.i}: {items.name(o.item)} is the reward of {sorted(REWARDS[o.item])}")
        if o.how == "kill":
            foes = [e for e in o.creatures if world.hostile(e)]
            if not there(o.creatures) and not (foes and quests.summon_zones(q)):
                out.append(f"objective {o.i}: {[quests.creature_name(e) for e in o.creatures]} not in the world")
        elif o.how == "object" and o.object not in OBJECTS:
            out.append(f"objective {o.i}: object {o.object} not in the world")
        elif o.how in ("cast", "event"):
            t = quests.targets(q, o)
            if (q, o.i) in questdata.AFTER:
                if done is not None and questdata.AFTER[q, o.i] not in done:
                    out.append(f"objective {o.i}: quest {questdata.AFTER[q, o.i]} is not done")
            elif questdata.HAND.get((q, o.i), {}).get("win"):
                pass
            elif not t:
                out.append(f"objective {o.i}: nothing to do for it ({quests.text(q, quests.C_OBJ_NAMES + o.i)})")
            elif t.spells and not (t.talk or t.any_spell or t.reach):
                import pets
                if t.spells & set(pets.PETS):
                    continue
                own = [e for e, _ in quests.given_items(q)] + [x.item for x in quests.objectives(q) if x.item]
                if not any(items.ITEMS[e][58] in t.spells for e in own):
                    out.append(f"objective {o.i}: no item for ability {sorted(t.spells)}")
    if not some and quests.QUESTS[q][3] & ~(8 | 128) and not out:
        out.append("no objective in the tables (done as soon as it is accepted)")
    return out


def play(race, kind):
    """Everything a hero of this race and class can do, and what is left with its reason."""
    class Session:
        hero = {"id": 1, "race": race, "kind": kind, "level": 75, "quests": {}, "quests_done": []}
    q = quests.Quests(Session())
    done = set()
    while True:
        new = [x for x in quests.QUESTS if x not in done and q.available(x)
               and not [t for t in trouble(x, done) if not t.startswith("no objective")]]
        if not new:
            return done
        done.update(new)
        Session.hero["quests_done"] = list(done)


def describe(q):
    out = []
    for o in quests.objectives(q):
        if o.how in ("cast", "event", "object"):
            t = quests.targets(q, o)
            names = lambda es: ", ".join(f"{quests.creature_name(e)} {e}" for e in sorted(es))      # noqa: E731
            out.append(f"  {o.i} {quests.text(q, quests.C_OBJ_NAMES + o.i)[:60]!r} x{o.kills}: " + "; ".join(filter(None, [
                f"object {o.object}" if o.how == "object" else "", f"talk to {names(t.talk)}" if t.talk else "",
                f"use {sorted(t.spells)}" + (f" near {names(t.marks)}" if t.marks else "") if t.spells else "",
                "any ability" if t.any_spell else "", "go there" if t.reach else "",
                f"win a match: {questdata.HAND[q, o.i]['win']}" if "win" in questdata.HAND.get((q, o.i), {}) else "",
                f"quest {questdata.AFTER[q, o.i]}" if (q, o.i) in questdata.AFTER else ""])))
    return out


def label(q):
    r = quests.QUESTS[q]
    return f"{q} level {r[quests.C_LEVEL]} {quests.title(q)!r}"


def main(args):
    only = [int(a) for a in args if a.isdigit()]
    if only or "--how" in args:
        for q in only or quests.QUESTS:
            how = describe(q)
            if only or how:
                print(label(q), *trouble(q), sep=" | ")
                print("\n".join(how))
        return
    could = {(r, k): play(r, k) for r in RACES for k in CLASSES}
    anybody = set().union(*could.values())
    left = [q for q in quests.QUESTS if q not in anybody]
    print(f"{len(anybody)} quests of {len(quests.QUESTS)} can be done, {len(left)} cannot")
    for (r, k), d in could.items():
        print(f"  {RACES[r]} {CLASSES[k]}: {len(d)}")
    for q in left:
        why = trouble(q, anybody)
        if not why:
            before = [p for p in quests.PREV.get(q, []) + quests.ANY_PREV.get(q, []) if p not in anybody]
            why = [f"after {before}"] if before else ["level, race or class out of reach"]
        print(label(q), *why, sep=" | ")


if __name__ == "__main__":
    main(sys.argv[1:])
