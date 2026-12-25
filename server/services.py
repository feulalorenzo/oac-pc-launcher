"""Gameloft web services (Gaia / federation) emulated for the client 4.2.5.

Flow seen from the client:
  1. eve:     GET /config/<client_id>/datacenters?country=..      -> datacenter list
  2. eve:     GET /config/<client_id>/datacenters/<dc>/urls        -> pandora, game_portal, ...
  3. pandora: GET /locate?service=<name>                           -> address of the service (text)
  4. janus:   POST /authorize                                      -> access_token
Each service has its own host name <service>.gaia.gameloft.com (hosts.txt sends it here),
so the paths stay the original ones, at the root.
The old XPlayer (gllive: ServerConfig.php, GenericXPlayer_v1.php, ...) is in gllive.py.
"""
import hashlib
import secrets
import time

import accounts
import guard
import web
from common import log
from savefile import SaveFile
from web import response, route_prefix

GAIA_SUFFIX = ".gaia.gameloft.com"
DATACENTER = "local"
EVE_URLS = ("pandora", "game_portal", "ads_agency", "marketing_site", "ecomm_api_root", "crm_iap", "etsv2")


def svc_host(name):
    return f"{name}{GAIA_SUFFIX}"


def svc_url(name):
    # gllive-asa: the client adds "/GenericXPlayer_v1.php" etc. to it -> it must point to .../ope
    if name.startswith("gllive"):
        return f"https://{name}.gameloft.com/ope"
    if name == "etsv2":     # statistics: the only service that checks the certificate, and it tried again without a pause
        return f"http://{svc_host(name)}"
    return f"https://{svc_host(name)}"


def locate_answer(name):
    """pandora/locate answer: like the real servers, "host:port" without a scheme."""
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
# Credential types that arrive as "type:name" + password (grant_type=password).
ACCOUNT_CREDENTIALS = ("gllive", "gamecenter", "email", "glid")
TOKENS_FILE = SaveFile("tokens.json", dict)


TOKEN_S = 30 * 86400        # the client asks for a new one at every start
MAX_TOKENS = 20000


def tokens():
    return TOKENS_FILE.data


def _drop_old():
    now, db = time.time(), tokens()
    for tok in [t for t, i in db.items() if now - i.get("t", 0) > TOKEN_S]:
        del db[tok]
    # those without an account first: anybody can ask for them
    if len(db) >= MAX_TOKENS:
        for tok in sorted(db, key=lambda t: ("uid" in db[t], db[t].get("t", 0)))[:MAX_TOKENS // 10]:
            del db[tok]


def fed_id_for(credential):
    return hashlib.sha1(credential.encode()).hexdigest()[:24]


_issued = 0


def issue_token(credential, scope, account=None):
    global _issued
    _issued += 1
    if _issued % 100 == 1:
        _drop_old()
    tok = f"local.{secrets.token_hex(16)}"
    info = tokens()[tok] = {"credential": credential, "fed_id": fed_id_for(credential), "scope": scope, "t": int(time.time())}
    if account:
        info.update(uid=account["uid"], name=account["name"])
    TOKENS_FILE.save()
    return tok


def token_info(req):
    tok = req.arg("access_token") or req.headers.get("authorization", "").split(" ")[-1]
    return tokens().get(tok)


async def login(ip, name, password):
    """accounts.login within the limits of guard.py."""
    new = not accounts.exists(name)
    if not guard.may_login(ip, new):
        log(f"LOGIN of {name!r} from {ip}: too many attempts")
        return None
    account = await accounts.login(name, password)
    if account is None:
        guard.note("failed", ip)
        log(f"LOGIN refused for {name!r} from {ip}: wrong password")
        return None
    if new:
        guard.note("new", ip)
    log(f"LOGIN {'new account' if new else 'ok'}: {account['name']!r} uid={account['uid']} from {ip}")
    return account


def token_answer(credential, scope, account=None):
    tok = issue_token(credential, scope[:200], account)
    return response(200, {"access_token": tok, "token_type": "bearer", "expires_in": 31536000, "scope": scope,
                          "refresh_token": tok})


async def password_login(req, kind, name, scope):
    account = await login(req.ip, name, req.arg("password", ""))
    if account is None:
        return response(401, {"error": "invalid_grant", "error_description": "wrong password"})
    return token_answer(f"{kind}:{account['name']}", scope, account)


@service("auth", "janus")
def janus(req, name, rest):
    if rest.startswith("authorize"):
        user = req.arg("username", "") or req.arg("device_id", "") or "player"
        scope = req.arg("scope", "")
        kind, _, name = user.partition(":")
        if req.arg("grant_type") == "password" and kind in ACCOUNT_CREDENTIALS and name:
            # Login with name and password (the game's "Login" button): local account,
            # created automatically at the first login as in the 1.3 server.
            return password_login(req, kind, name, scope)
        credential = f"{req.arg('credential_type', 'anonymous')}:{user}"[:200]
        log(f"JANUS authorize {credential} scope={scope!r}")
        return token_answer(credential, scope)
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
        # The player's CRM configuration: empty for now (the client writes "Config not stored" and goes on)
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


# -------------------------------------------------------------- the rest: empty but valid answer
@service("etsv2")
def statistics(req, name, rest):
    """What the game tells its makers about the play: received, so that it is not sent again, and thrown away."""
    return response(200, {})


def generic_service(req, name, rest):
    log(f"SERVICE {name} not implemented yet: {req.method} /{rest}")
    return response(200, [] if req.method == "GET" and rest.rstrip("/").endswith("s") else {})


import gllive  # noqa: E402,F401  (route XPlayer)
import store   # noqa: E402,F401  (asset, crm_iap)
