"""Characters saved in data/characters.json (a list of dictionaries, one per character).

Fields: id, account (uid of the owner), name, kind (class), race, sex, looks, level, creation.
"""
import datetime
import json
import os
import threading

from common import DATA_DIR

PATH = os.path.join(DATA_DIR, "characters.json")
_lock = threading.Lock()


def _load():
    try:
        with open(PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def _save(chars):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(chars, f, indent=1, ensure_ascii=False)
    os.replace(tmp, PATH)


def of_account(uid):
    return [c for c in _load() if str(c.get("account")) == str(uid)]


def name_taken(name):
    return any(c["name"].lower() == name.lower() for c in _load())


def by_ids(ids):
    """The characters with these ids, in this order."""
    have = {c["id"]: c for c in _load()}
    return [have[i] for i in ids if i in have]


def by_name(name):
    name = name.strip().lower()
    return next((c for c in _load() if c["name"].lower() == name), None)


def create(uid, name, **fields):
    with _lock:
        chars = _load()
        cid = max([c["id"] for c in chars] + [1000]) + 1
        c = {"id": cid, "account": int(uid), "name": name, "level": 1,
             "creation": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), **fields}
        chars.append(c)
        _save(chars)
        return c


def delete(uid, cid):
    with _lock:
        chars = _load()
        left = [c for c in chars if not (c["id"] == cid and str(c.get("account")) == str(uid))]
        if len(left) == len(chars):
            return None
        _save(left)
        return next(c for c in chars if c["id"] == cid)


def update(cid, **fields):
    """Updates and saves the fields of a character (e.g. its position)."""
    with _lock:
        chars = _load()
        for c in chars:
            if c["id"] == cid:
                c.update(fields)
                _save(chars)
                return c
        return None
