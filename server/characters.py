"""Characters saved in data/characters.json (a list of dictionaries, one per character).

Fields: id, account (uid of the owner), name, kind (class), race, sex, looks, level, creation.
What these functions return is a copy: a change is kept only through update().
"""
import copy
import datetime
import json

import accounts
from savefile import SaveFile, plain


class _File(SaveFile):
    """In memory: {id: character}. The text of each one is kept too: only those changed are encoded again."""

    def __init__(self):
        super().__init__("characters.json", list)
        self.text = {}

    def decode(self, data):
        return {c["id"]: c for c in data}

    def encode(self):
        for cid, c in self._data.items():
            if cid not in self.text:
                self.text[cid] = json.dumps(c, ensure_ascii=False)
        return "[\n" + ",\n".join(self.text[cid] for cid in self._data) + "\n]\n"

    def changed(self, cid):
        self.text.pop(cid, None)
        self.save()


FILE = _File()
MAX_PER_ACCOUNT = 10          # as many as the client is told about (gllive.py)


def of_account(uid):
    return [copy.deepcopy(c) for c in FILE.data.values() if str(c.get("account")) == str(uid)]


def name_taken(name):
    name = name.lower()
    return any(c["name"].lower() == name for c in FILE.data.values())


def by_ids(ids):
    """The characters with these ids, in this order."""
    return [copy.deepcopy(FILE.data[i]) for i in ids if i in FILE.data]


def by_name(name):
    name = name.strip().lower()
    return copy.deepcopy(next((c for c in FILE.data.values() if c["name"].lower() == name), None))


def create(uid, name, **fields):
    # never the number of a deleted character: its letters, its place in lists of friends... would be the new one's
    ids = accounts.FILE.data
    cid = max(*FILE.data, 1000, ids.get("last_character", 0)) + 1
    ids["last_character"] = cid
    accounts.FILE.save()
    c = {"id": cid, "account": int(uid), "name": name, "level": 1,
         "creation": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), **plain(fields)}
    FILE.data[cid] = c
    FILE.changed(cid)
    return copy.deepcopy(c)


def delete(uid, cid):
    c = FILE.data.get(cid)
    if c is None or str(c.get("account")) != str(uid):
        return None
    ids = accounts.FILE.data
    ids["last_character"] = max(*FILE.data, ids.get("last_character", 0))
    accounts.FILE.save()
    del FILE.data[cid]
    FILE.changed(cid)
    return c


def update(cid, **fields):
    """Updates and saves the fields of a character (e.g. its position)."""
    c = FILE.data.get(cid)
    if c is None:
        return None
    c.update(plain(fields))
    FILE.changed(cid)
    return c
