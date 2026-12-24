"""Account locali del server privato (data/accounts.json).

Il primo login con un nome nuovo crea l'account; le password sono salvate solo come hash.
"""
import hashlib
import json
import os
import secrets
import threading

from common import HERE

DATA_DIR = os.path.join(HERE, "data")
PATH = os.path.join(DATA_DIR, "accounts.json")
_lock = threading.Lock()


def _load():
    if not os.path.exists(PATH):
        return {"next_uid": 1000001, "accounts": {}}
    with open(PATH, encoding="utf-8") as f:
        return json.load(f)


def _save(db):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(db, f, indent=2)
    os.replace(tmp, PATH)


def _hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), 200_000).hex()


def login(username, password):
    """Restituisce il dizionario dell'account, oppure None se la password e' sbagliata."""
    key = username.lower()
    with _lock:
        db = _load()
        acc = db["accounts"].get(key)
        if acc is None:
            salt = secrets.token_hex(16)
            acc = {
                "uid": db["next_uid"],
                "name": username,
                "salt": salt,
                "pw": _hash(password, salt),
            }
            db["next_uid"] += 1
            db["accounts"][key] = acc
        elif _hash(password, acc["salt"]) != acc["pw"]:
            return None
        acc["token"] = secrets.token_hex(16)
        acc["tokens"] = (acc.get("tokens", []) + [acc["token"]])[-8:]     # the client can log in more than once
        _save(db)
        return dict(acc)


def update(uid, **fields):
    """Saves fields of an account (e.g. runes)."""
    with _lock:
        db = _load()
        for acc in db["accounts"].values():
            if str(acc["uid"]) == str(uid):
                acc.update(fields)
                _save(db)
                return dict(acc)
    return None


def valid_token(uid, token):
    """Was this token given to this account by login() (that is, by its password)?"""
    acc = by_uid(uid)
    return acc is not None and bool(token) and token in acc.get("tokens", [acc.get("token")])


def by_token(token):
    with _lock:
        for acc in _load()["accounts"].values():
            if acc.get("token") == token:
                return dict(acc)
    return None


def by_uid(uid):
    with _lock:
        for acc in _load()["accounts"].values():
            if str(acc["uid"]) == str(uid):
                return dict(acc)
    return None
