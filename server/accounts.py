"""Accounts of the server (data/accounts.json).

The first login with a new name creates the account; passwords are saved only as hashes. "banned": true
keeps an account out (tools/admin.py).
"""
import asyncio
import hashlib
import hmac
import secrets

from savefile import SaveFile, plain

FILE = SaveFile("accounts.json", lambda: {"next_uid": 1000001, "accounts": {}})
NAME_MAX, PASSWORD_MAX = 64, 128


def hash_password(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8", "replace"), bytes.fromhex(salt), 200_000).hex()


def exists(username):
    return username.lower() in FILE.data["accounts"]


async def login(username, password):
    """The account's dictionary (created if the name is new), None if the password is wrong. The hash takes
    a tenth of a second on purpose: it is worked out in another thread, the world does not stop."""
    key = username.lower()
    if not 0 < len(key) <= NAME_MAX or not key.isprintable() or len(password) > PASSWORD_MAX:
        return None
    acc = FILE.data["accounts"].get(key)
    salt = acc["salt"] if acc else secrets.token_hex(16)
    pw = await asyncio.get_running_loop().run_in_executor(None, hash_password, password, salt)
    acc = FILE.data["accounts"].get(key)
    if acc is None:
        db = FILE.data
        acc = db["accounts"][key] = {"uid": db["next_uid"], "name": username, "salt": salt, "pw": pw}
        db["next_uid"] += 1
    elif acc["salt"] != salt or not hmac.compare_digest(pw, acc["pw"]) or acc.get("banned"):
        return None
    acc["token"] = secrets.token_hex(16)
    acc["tokens"] = (acc.get("tokens", []) + [acc["token"]])[-8:]     # the client can log in more than once
    FILE.save()
    return dict(acc)


def _find(uid):
    return next((a for a in FILE.data["accounts"].values() if str(a["uid"]) == str(uid)), None)


def update(uid, **fields):
    """Saves fields of an account (e.g. runes)."""
    acc = _find(uid)
    if acc is None:
        return None
    acc.update(plain(fields))
    FILE.save()
    return dict(acc)


def valid_token(uid, token):
    """Was this token given to this account by login() (that is, by its password)?"""
    acc = _find(uid)
    return acc is not None and not acc.get("banned") and bool(token) and token in acc.get("tokens", [acc.get("token")])


def by_uid(uid):
    acc = _find(uid)
    return dict(acc) if acc else None
