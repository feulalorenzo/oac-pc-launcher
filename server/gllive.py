"""Vecchi servizi web XPlayer di Gameloft ("gllive"), gli stessi del client 1.3.

Il client 4.2.5 li usa ancora:
  - <gllive>/ServerConfig.php           (f=1: configurazione / controllo versione)
  - <gllive>/GenericXPlayer_v1.php      (funzioni XPlayer numerate: login, file, notizie, ...)
  - <gllive>/iphone_subscription_player.php?action=...   (lobby / personaggi / messaggi, JSON)
<gllive> e' https://gllive.gameloft.com/ope oppure https://gllive-asa.gameloft.com/ope.
I parametri XPlayer arrivano in b=<blob> (glblob) come testo 'f|<funzione>|chiave|valore|...'.
"""
import datetime
import json
import os
import struct

import accounts
from common import DATA_DIR, PUBLIC_HOST, log
from web import response, route_prefix, xp_fields

GAME_VERSION = "4.2.5"
GGI = "26110"


def xp_ok(func, pairs=()):
    """Risposta di successo XPlayer: f|<func>|r|s|chiave|valore|..."""
    return response(200, f"f|{func}|r|s|" + "".join(f"{k}|{v}|" for k, v in pairs))


def xp_err(func, code=1):
    return response(200, f"f|{func}|r|e|{code}|")


def server_config_pairs(req):
    base = f"https://{req.host.split(':')[0]}/ope"
    return [
        ("type", "2"),
        ("min", GAME_VERSION),
        ("latest", GAME_VERSION),
        ("is_released", "1"),
        ("XplayerURL", f"{base}/GenericXPlayer_v1.php"),
        ("XPPHPVerNo", "4"),
        ("WebAPIURL", f"{base}/iphone_subscription_player.php"),
        ("InAppSSL", "https://iap.gameloft.com/partners/igcontents/index.php"),
        ("InApp", "https://iap.gameloft.com/partners/igcontents/index.php"),
        ("ETSAPI", "https://ets.gameloft.com"),
    ]


XPLAYER_FUNCS = {}


def xpfunc(n):
    def deco(fn):
        XPLAYER_FUNCS[str(n)] = fn
        return fn
    return deco


# File di patch serviti al client ("<versione>_<nome>"): nessun aggiornamento.
PATCH_FILES = {"data_ver.bin": struct.pack("<I", 0), "patch_list.bin": struct.pack("<I", 0)}


def patch_file(name):
    base = name.split("_", 1)[1] if "_" in name else name
    return PATCH_FILES.get(base)


@xpfunc(15)
def xp_login(req, fields):
    acc = accounts.login(fields.get("u", ""), fields.get("p", ""))
    if acc is None:
        log(f"LOGIN rifiutato per {fields.get('u')!r}: password errata")
        return xp_err(15, 3)
    log(f"LOGIN ok: {acc['name']} uid={acc['uid']}")
    return xp_ok(15, [("u", acc["uid"]), ("t", 1), ("un", acc["name"]), ("n", acc["name"]),
                      ("tk", acc["token"]), ("tke", 1440), ("sid", acc["token"][:16])])


@xpfunc(115)
def xp_115(req, fields):
    return xp_ok(115)


@xpfunc(123)
def xp_get_file_info(req, fields):
    name = fields.get("p", "")
    data = patch_file(name)
    if data is None:
        log(f"XPLAYER file sconosciuto richiesto: {name}")
        return xp_err(123)
    # URL completo: il client lo usa cosi' com'e' (anche come riga di richiesta HTTP)
    return response(200, f"f|123|r|s|{len(data)}|https://{req.host.split(':')[0]}/ope/patch/{name}")


@xpfunc(124)
def xp_check_file(req, fields):
    return response(200, "f|124|r|s|")


@xpfunc(81)
def xp_get_user_info(req, fields):
    """GLXPlayerUser::sendGetUserInfo (f=81, u=<uid>). Il parser (libGame 0xe951bc) legge 14 coppie
    chiave|valore e usa solo i valori, in quest'ordine: stringa (32), stringa (32), stringa (128), bool,
    stringa, stringa, stringa, numero (double), stringa, stringa, bool, stringa, int64, int.
    Una risposta vuota lascia i campi NULL e il client va in crash (strlen); un errore mostra un popup vuoto."""
    acc = accounts.by_uid(fields.get("u", ""))
    uid = str(acc["uid"]) if acc else fields.get("u", "0")
    name = acc["name"] if acc else uid
    vals = [uid, name, "", "0", "", "", "", "0", "", "", "0", "", "0", "0"]
    return xp_ok(81, [(f"k{i}", v) for i, v in enumerate(vals)])


@xpfunc(204)
def xp_204(req, fields):
    # Chiesta all'avvio con i=0 y=1 nid=0 l=EN u=<id dispositivo>: probabilmente notizie/messaggi.
    # Nessun dato: successo vuoto.
    return xp_ok(204)


WEBAPI_ACTIONS = {}


def webapi(name):
    def deco(fn):
        WEBAPI_ACTIONS[name] = fn
        return fn
    return deco


@webapi("verifytoken")
def api_verify_token(req):
    """Dopo il login Janus il gioco manda qui il token e riceve gli id e i token per lobby/OSP.
    Campi letti dal client: status ("0" = ok), msg, uuid, id, osptoken, osptoken_valid_minutes, lobbytoken."""
    import services
    info = services.TOKENS.get(req.arg("token"))
    if not info or "uid" not in info:
        log(f"WEBAPI verifytoken: token sconosciuto {req.arg('token')!r}")
        return {"status": "1", "msg": "invalid token"}
    acc = accounts.by_uid(info["uid"])
    if acc is None:
        return {"status": "1", "msg": "unknown account"}
    log(f"WEBAPI verifytoken ok: {acc['name']} uid={acc['uid']}")
    return {"status": "0", "msg": "", "uuid": str(acc["uid"]), "id": str(acc["uid"]), "username": acc["name"],
            "osptoken": acc["token"], "osptoken_valid_minutes": 1440, "lobbytoken": acc["token"]}


@webapi("getmessages")
def api_messages(req):
    return {"status": "0", "msg": "", "messages": []}


# La quinta classe (Knight) si sceglie solo se max_user_chars_level >= 70 (libGame 0x3c1f60):
# con True e' sempre disponibile.
UNLOCK_ALL_CLASSES = True


@webapi("getconsumedinfo")
def api_consumed_info(req):
    import characters
    acc = accounts.by_uid(req.arg("user")) or {}
    best = max([c.get("level", 1) for c in characters.of_account(req.arg("user"))] + [0])
    if UNLOCK_ALL_CLASSES:
        best = max(best, 70)
    return {"status": "0", "msg": "", "characters": [], "gold_amount": "0", "max_user_chars_level": str(best),
            # parser at libGame 0xdfcbc0: rune and gold are read at the top level, and only when "slots" (the
            # extra character slots) is a non-empty list the rune balance is shown (bag, 0x6c656c)
            # available 0 = already unlocked, 1 = still locked (the plus with the blue gem)
            "slots": [{"id": str(i), "available": "0", "cost": "0", "credit": "rune"} for i in (1, 2, 3)],
            "rune": str(acc.get("runes", 0)), "gold": "0",
            "sub_expired": "2099-12-31 00:00:00", "time": now(), "game_master_level": "0",
            "subscription_status": "1", "rmb_to_runes_rate": "1", "disabled_races": ""}


WORLDS = [{"id": "1", "name": "Local"}]
LOBBY_HOST = PUBLIC_HOST
LOBBY_PORT = 9002


def now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


@webapi("getusercharacter")
def api_user_character(req):
    import characters
    w = WORLDS[0]
    lst = [{"id": str(c["id"]), "vserver": w["id"], "time": now(), "creation": c.get("creation", now()),
            "cname": c["name"], "vsname": w["name"], "vstatus": "1", "creation_room": "1", "last_login_room": "1"}
           for c in characters.of_account(req.arg("user"))[:10]]
    return {"status": "0", "msg": "", "characters": lst, "creation_room": "1", "last_login_room": "1"}


@webapi("getworldsinfo")
def api_worlds_info(req):
    return {"status": "0", "msg": "", "list": [
        {"id": w["id"], "name": w["name"], "load_rate": "0", "multi_lang": [{"EN": w["name"], "en": w["name"]}]}
        for w in WORLDS]}


@webapi("getserverslist")
def api_servers_list(req):
    return {"status": "0", "msg": "", "serverlist": [{"name": w["name"], "id": w["id"]} for w in WORLDS],
            "datacenter": {"name": "local"}}


@webapi("getlobbyinfo")
def api_lobby_info(req):
    return {"status": "0", "msg": "", "domain": LOBBY_HOST, "port": str(LOBBY_PORT), "token": "local", "expire": "86400"}


def gllive(req):
    page = req.path.rstrip("/").rsplit("/", 1)[-1]
    if page == "ServerConfig.php":
        return xp_ok(xp_fields(req.xp).get("f", "1"), server_config_pairs(req))
    if page == "GenericXPlayer_v1.php":
        fields = xp_fields(req.xp)
        f = fields.get("f", "0")
        h = XPLAYER_FUNCS.get(f)
        if h:
            return h(req, fields)
        log(f"XPLAYER funzione {f} non ancora implementata")
        return xp_err(f)
    if page == "iphone_subscription_player.php":
        action = req.arg("action")
        if action == "logConnectStatus":
            return response(200, "OK")
        h = WEBAPI_ACTIONS.get(action)
        if h:
            return response(200, h(req))
        log(f"WEBAPI azione {action!r} non ancora implementata")
        return response(404, "not found")
    data = patch_file(page)
    if data is not None:
        return response(200, data, "application/octet-stream")
    log(f"GLLIVE pagina sconosciuta {req.path}")
    return response(404, "not found")


route_prefix("/ope/")(gllive)
route_prefix("/gllive-asa/")(gllive)
route_prefix("/gllive/")(gllive)
