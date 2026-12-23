"""Servizi web Gameloft (Gaia / federazione) emulati per il client 4.2.5.

Flusso visto dal client:
  1. eve:     GET /config/<client_id>/datacenters?country=..      -> elenco datacenter
  2. eve:     GET /config/<client_id>/datacenters/<dc>/urls        -> pandora, game_portal, ...
  3. pandora: GET /locate?service=<nome>                           -> indirizzo del servizio (testo)
  4. janus:   POST /authorize                                      -> access_token
Ogni servizio ha un suo nome host <servizio>.gaia.gameloft.com (hosts.txt lo manda qui),
cosi' i percorsi restano quelli originali, alla radice.
Il vecchio XPlayer (gllive: ServerConfig.php, GenericXPlayer_v1.php, ...) sta in gllive.py.
"""
import hashlib
import json
import os
import secrets
import time

import accounts
import web
from common import DATA_DIR, log
from web import response, route_prefix

GAIA_SUFFIX = ".gaia.gameloft.com"
DATACENTER = "local"
EVE_URLS = ("pandora", "game_portal", "ads_agency", "marketing_site", "ecomm_api_root", "crm_iap", "etsv2")


def svc_host(name):
    return f"{name}{GAIA_SUFFIX}"


def svc_url(name):
    # gllive-asa: il client ci aggiunge "/GenericXPlayer_v1.php" ecc. -> deve puntare a .../ope
    if name.startswith("gllive"):
        return f"https://{name}.gameloft.com/ope"
    return f"https://{svc_host(name)}"


def locate_answer(name):
    """Risposta di pandora/locate: come i server veri, "host:porta" senza schema."""
    if name.startswith("gllive"):
        return svc_url(name)
    if name == "online_connectivity":   # the client asks it in plain HTTP: port 80 (-> 8080)
        return f"{svc_host(name)}:80"
    return f"{svc_host(name)}:443"


SERVICE_HANDLERS = {}


def service(*names):
    def deco(fn):
        for n in names:
            SERVICE_HANDLERS[n] = fn
        return fn
    return deco


def host_dispatch(req):
    host = req.host.split(":")[0].lower()
    if not host.endswith(GAIA_SUFFIX):
        return None
    name = host[: -len(GAIA_SUFFIX)]
    fn = SERVICE_HANDLERS.get(name, generic_service)
    return lambda r: fn(r, name, r.path.lstrip("/"))


web.HOST_DISPATCH = host_dispatch


# ------------------------------------------------------------------ eve
@route_prefix("/config/")
def eve_config(req):
    parts = req.path.split("/")  # ['', 'config', <client_id>, 'datacenters', <dc>, 'urls']
    if len(parts) == 4 and parts[3] == "datacenters":
        return response(200, [{"name": DATACENTER, "status": "active", "preferred": True,
                               "_datacenter_id": DATACENTER, "country_code": req.arg("country", "US").upper()}])
    if len(parts) == 6 and parts[3] == "datacenters" and parts[5] == "urls":
        return response(200, {k: svc_url(k) for k in EVE_URLS})
    return response(404, {"error": "not_found"})


# ------------------------------------------------------------------ pandora
@service("pandora")
def pandora(req, name, rest):
    rest = rest.lstrip("/")
    if rest.startswith("locate"):
        svc = rest[len("locate"):].strip("/") or req.arg("service")
        return response(200, locate_answer(svc), "text/plain; charset=utf-8")
    return response(200, {})


# ------------------------------------------------------------------ janus (auth)
# Tipi di credenziale che arrivano come "tipo:nome" + password (grant_type=password).
ACCOUNT_CREDENTIALS = ("gllive", "gamecenter", "email", "glid")
TOKENS_FILE = os.path.join(DATA_DIR, "tokens.json")


def _load_tokens():
    try:
        with open(TOKENS_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


TOKENS = _load_tokens()


def _save_tokens():
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(TOKENS_FILE, "w", encoding="utf-8") as f:
        json.dump(TOKENS, f, indent=1)


def fed_id_for(credential):
    return hashlib.sha1(credential.encode()).hexdigest()[:24]


def issue_token(credential, scope, account=None):
    tok = f"local.{secrets.token_hex(16)}"
    TOKENS[tok] = {"credential": credential, "fed_id": fed_id_for(credential), "scope": scope, "t": int(time.time())}
    if account:
        TOKENS[tok].update(uid=account["uid"], name=account["name"])
    _save_tokens()
    return tok


def token_info(req):
    tok = req.arg("access_token") or req.headers.get("authorization", "").split(" ")[-1]
    return TOKENS.get(tok)


@service("auth", "janus")
def janus(req, name, rest):
    if rest.startswith("authorize"):
        user = req.arg("username", "") or req.arg("device_id", "") or "player"
        scope = req.arg("scope", "")
        account = None
        kind, _, name = user.partition(":")
        if req.arg("grant_type") == "password" and kind in ACCOUNT_CREDENTIALS and name:
            # Login con nome e password (pulsante "Login" del gioco): account locale,
            # creato automaticamente al primo accesso come nel server della 1.3.
            account = accounts.login(name, req.arg("password", ""))
            if account is None:
                log(f"JANUS login rifiutato per {name!r}: password errata")
                return response(401, {"error": "invalid_grant", "error_description": "wrong password"})
            credential = f"{kind}:{account['name']}"
            log(f"JANUS login ok: {account['name']} uid={account['uid']} scope={scope!r}")
        else:
            credential = f"{req.arg('credential_type', 'anonymous')}:{user}"
            log(f"JANUS authorize {credential} scope={scope!r}")
        tok = issue_token(credential, scope, account)
        return response(200, {"access_token": tok, "token_type": "bearer", "expires_in": 31536000, "scope": scope,
                              "refresh_token": tok})
    if rest.startswith("users/me"):
        info = token_info(req)
        if not info:
            return response(401, {"error": "invalid_token"})
        return response(200, {"account": info["fed_id"], "credentials": [info["credential"], "fed_id:" + info["fed_id"]]})
    if rest.startswith("games/") and "/alias" in rest:
        info = token_info(req) or {"fed_id": "0"}
        return response(200, {"alias": str(int(info["fed_id"], 16) % 900000000 + 100000000)})
    if rest.startswith("devices/"):
        return response(200, {})
    if rest.startswith("encrypt_token"):
        return response(200, req.arg("access_token"), "text/plain; charset=utf-8")
    if rest.startswith("verify"):
        info = token_info(req)
        if not info:
            return response(401, {"error": "invalid_token"})
        return response(200, {"credential": info["credential"], "account": info["fed_id"], "client_id": req.arg("client_id"),
                              "scope": info["scope"]})
    return generic_service(req, name, rest)


# ------------------------------------------------------------------ config (CRM "hestia")
@service("config")
def config_service(req, name, rest):
    if rest.startswith("configs/users/me"):
        # Configurazione CRM del giocatore: per ora vuota (il client scrive "Config not stored" e va avanti)
        return response(200, {})
    return generic_service(req, name, rest)


# ------------------------------------------------------------------ storage (Seshat profile)
# The character select screen reads "birthdate" (u-u-u) from the player's profile and compares it with
# today's date (libGame 0x611a5c, 0x319264): without it the client shows the age group popup and the
# legal terms every time. A fixed adult birthdate answers the check.
PROFILE = {"birthdate": "1990-01-01"}


@service("storage")
def storage_service(req, name, rest):
    if rest.startswith("profiles/me/myprofile"):
        return response(200, PROFILE)
    return generic_service(req, name, rest)


# ------------------------------------------------------------------ message (Gaia inbox)
# The inbox is a JSON list of messages: an empty object was read as one message with no body, saved as
# "remote_msg_..._content" and shown at every character select screen as an empty "!" popup
# (libGame 0x57a4fc stores them, 0x6116d8 shows them).
@service("message")
def message_service(req, name, rest):
    if rest.startswith("messages/inbox"):
        return response(200, [])
    return generic_service(req, name, rest)


# ------------------------------------------------------------------ resto: risposta vuota ma valida
def generic_service(req, name, rest):
    log(f"SERVIZIO {name} non ancora implementato: {req.method} /{rest}")
    return response(200, [] if req.method == "GET" and rest.rstrip("/").endswith("s") else {})


import gllive  # noqa: E402,F401  (route XPlayer)
import store   # noqa: E402,F401  (asset, crm_iap)
