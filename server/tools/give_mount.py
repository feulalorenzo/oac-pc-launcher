#!/usr/bin/env python3
"""Teaches a mount to one hero of an installed server, whatever its level and riding skills, for deploy/mount.sh:

  python3 give_mount.py FOLDER find WHO RACE CLASS MOUNT     says who it would be, changes nothing
  python3 give_mount.py FOLDER give ID MOUNT                 does it (the server must be stopped)

FOLDER: the server, with its data/. WHO: a word in the name of the account or of the hero. Anything but exactly one
hero, or a hero that has the mount already, is an error and nothing is changed. After writing, the saves are read
again: if anything but that mount is different, it is an error (and mount.sh puts them back).
"""
import json
import os
import sys

RACES = {"human": 0, "elf": 1, "orc": 2, "undead": 3, "mendel": 7}
CLASSES = {"warrior": 1, "mage": 2, "ranger": 3, "monk": 4, "flameknight": 5}


def tell(c, accounts):
    race, kind = ({v: k for k, v in d.items()}.get(c.get(f), "?") for d, f in ((RACES, "race"), (CLASSES, "kind")))
    return f"{c['name']}, {race} {kind} of level {c.get('level', 1)}, account {accounts.get(str(c['account']), '?')}"


def read(folder):
    out = {}
    for name in os.listdir(os.path.join(folder, "data")):
        if name.endswith(".json"):
            with open(os.path.join(folder, "data", name), encoding="utf-8") as f:
                out[name] = json.load(f)
    return out


def main():
    if len(sys.argv) not in (5, 7) or sys.argv[2] not in ("find", "give"):
        sys.exit(__doc__)
    folder, what, spell = sys.argv[1], sys.argv[2], sys.argv[-1]
    before = read(folder)
    accounts = {str(a["uid"]): a["name"] for a in before["accounts.json"]["accounts"].values()}
    sys.path.insert(0, folder)
    import mounts
    found = [sp for sp in mounts.BOND_ITEM if sp in mounts.MOUNT_SPELLS and spell in (str(sp), mounts.SPELLS[sp][3])]
    if len(found) != 1:
        sys.exit(f"There are {len(found)} mounts called {spell}.")
    spell = found[0]
    if what == "find":
        who, race, kind = sys.argv[3].lower(), RACES[sys.argv[4].lower()], CLASSES[sys.argv[5].lower()]
        alike = [c for c in before["characters.json"] if c.get("race") == race and c.get("kind") == kind]
        mine = [c for c in alike if who in c["name"].lower() or who in accounts.get(str(c["account"]), "").lower()]
    else:
        alike = mine = [c for c in before["characters.json"] if str(c["id"]) == sys.argv[3]]
    if len(mine) != 1:
        print(f"{len(mine)} heroes fit instead of one. All the {sys.argv[4]}s that are a {sys.argv[5]}:"
              if what == "find" else "No such hero.", file=sys.stderr)
        for c in alike:
            print("  " + tell(c, accounts), file=sys.stderr)
        sys.exit(1)
    c = mine[0]
    if spell in c.get("learned", []):
        sys.exit(f"{tell(c, accounts)}: already has {mounts.SPELLS[spell][3]}.")
    if what == "find":
        print(f"{tell(c, accounts)}: {mounts.SPELLS[spell][3]}", file=sys.stderr)
        print(c["id"])
        return
    import characters
    import savefile
    characters.update(c["id"], learned=[*c.get("learned", []), spell])
    savefile.flush()
    c["learned"] = [*c.get("learned", []), spell]           # in `before`: what must be there now
    if read(folder) != before:
        sys.exit("Something else changed in the saves.")
    print(f"{tell(c, accounts)}: now has {mounts.SPELLS[spell][3]}.")


if __name__ == "__main__":
    main()
