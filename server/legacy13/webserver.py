"""Web part of the private server (replaces *.oac-global.cn).

The client uses HTTP/HTTPS for:
  - download.oac-global.cn/manifest.txt   (updates: optional)
  - gllive.oac-global.cn/ope/ServerConfig.php   (config / version check)
  - gllive.oac-global.cn/ope/GenericXPlayer_v1.php   (account login, etc.)
  - gllive.oac-global.cn/ope/iphone_subscription_player.php   (lobby / characters)
Every request is written to the log, so they can be implemented one by one.
"""
import asyncio
import datetime
import json
import ssl
import urllib.parse

import accounts
import glblob
from common import CERT, KEY, hexdump, log

WEB_ROUTES = {}


def route(path):
    def deco(fn):
        WEB_ROUTES[path] = fn
        return fn
    return deco


class Request:
    def __init__(self, method, target, version, headers, body, scheme):
        self.method, self.target, self.version = method, target, version
        self.headers, self.body, self.scheme = headers, body, scheme
        u = urllib.parse.urlsplit(target)
        self.path = u.path
        self.query = urllib.parse.parse_qs(u.query, keep_blank_values=True)
        self.host = headers.get("host", "")


def response(status=200, body=b"", ctype="text/plain", extra=None):
    if isinstance(body, str):
        body = body.encode("utf-8")
    reason = {200: "OK", 404: "Not Found", 500: "Internal Server Error"}.get(status, "OK")
    head = [f"HTTP/1.1 {status} {reason}", f"Content-Type: {ctype}",
            f"Content-Length: {len(body)}", "Connection: close"]
    for k, v in (extra or {}).items():
        head.append(f"{k}: {v}")
    return ("\r\n".join(head) + "\r\n\r\n").encode() + body


async def handle_http(reader, writer, scheme):
    peer = writer.get_extra_info("peername")
    try:
        raw = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 15)
    except Exception as e:
        log(f"WEB {scheme} {peer}: incomplete request ({e!r})")
        writer.close()
        return
    lines = raw.decode("latin1").split("\r\n")
    try:
        method, target, version = lines[0].split(" ", 2)
    except ValueError:
        log(f"WEB {scheme}: invalid first line {lines[0]!r}")
        writer.close()
        return
    headers = {}
    for l in lines[1:]:
        if ":" in l:
            k, v = l.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    body = b""
    n = int(headers.get("content-length", "0") or 0)
    if n:
        body = await reader.readexactly(n)
    req = Request(method, target, version, headers, body, scheme)
    req.xp = decode_xplayer(req)
    quiet = "logConnectStatus" in target  # the client repeats it all the time: do not flood the log
    if quiet:
        pass
    elif req.xp is not None:
        # The raw blob may hold passwords: only the masked version is logged.
        log(f"WEB {scheme} {method} {req.host}{req.path}\n    headers={headers}"
            + f"\n    XPlayer decoded: {mask_secrets(req.xp)!r}")
    else:
        log(f"WEB {scheme} {method} {req.host}{target}\n    headers={headers}"
            + (f"\n    body ({len(body)}B):\n{hexdump(body[:2048])}" if body else ""))
    fn = WEB_ROUTES.get(req.path)
    if fn:
        try:
            out = fn(req)
        except Exception as e:  # noqa: BLE001
            log(f"WEB error in the handler {req.path}: {e!r}")
            out = response(500, "error")
    elif patch_file(req.path.rstrip("|").rsplit("/", 1)[-1]) is not None:
        out = response(200, patch_file(req.path.rstrip("|").rsplit("/", 1)[-1]), "application/octet-stream")
    else:
        out = response(404, "not found")
    if quiet:
        st = req.query.get("status", [""])[0]
        typ = req.query.get("type", [""])[0]
        seen = handle_http.__dict__.setdefault("last_status", {})
        if seen.get(typ) != st:
            seen[typ] = st
            log(f"WEB logConnectStatus status={st} type={typ}")
    else:
        log(f"WEB answer {out.split(b'\r\n', 1)[0].decode()} ({len(out)}B)\n{hexdump(out[:1024])}")
    writer.write(out)
    try:
        await writer.drain()
    finally:
        writer.close()


def decode_xplayer(req):
    """Decodes the parameter b=<blob> (GET or POST) into text 'f|n|key|value|...'."""
    blob = None
    if "b" in req.query:
        blob = req.query["b"][0]
    elif req.body:
        form = urllib.parse.parse_qs(req.body.decode("latin1"), keep_blank_values=True)
        blob = form.get("b", [None])[0]
    if blob is None:
        return None
    try:
        return glblob.decode(blob).decode("latin1")
    except Exception:  # noqa: BLE001
        return None


SECRET_KEYS = {"p", "np", "vp"}


def mask_secrets(text):
    """Hides the passwords in the logs (field p is a file name only for f=123/124)."""
    parts = (text or "").split("|")
    func = parts[1] if len(parts) > 1 and parts[0] == "f" else ""
    for i in range(0, len(parts) - 1, 2):
        if parts[i] in SECRET_KEYS and func not in ("123", "124"):
            parts[i + 1] = "***"
    return "|".join(parts)


def xp_fields(text):
    """'f|1|i|57508|v|1.3|' -> {'f': '1', 'i': '57508', 'v': '1.3'}"""
    parts = (text or "").split("|")
    return {parts[i]: parts[i + 1] for i in range(0, len(parts) - 1, 2)}


def xp_ok(func, pairs=()):
    """XPlayer success answer: f|<func>|r|s|key|value|..."""
    body = f"f|{func}|r|s|" + "".join(f"{k}|{v}|" for k, v in pairs)
    return response(200, body)


def xp_err(func, code=1):
    return response(200, f"f|{func}|r|e|{code}|")


@route("/manifest.txt")
def manifest(req):
    # Empty manifest: no updates to download.
    return response(200, "")


GAME_VERSION = "1.3.0.148"
SERVER_CONFIG = [
    ("type", "2"),
    ("min", GAME_VERSION),
    ("latest", GAME_VERSION),
    ("is_released", "1"),
    ("apk_url", "https://download.oac-global.cn/oac-win-latest"),
    ("XplayerURL", "https://gllive.oac-global.cn/ope/GenericXPlayer_v1.php"),
    ("XPPHPVerNo", "4"),
    ("WebAPIURL", "https://gllive.oac-global.cn/ope/iphone_subscription_player.php"),
    ("InAppSSL", "https://iap.oac-global.cn/partners/igcontents/index.php"),
    ("InApp", "https://iap.oac-global.cn/partners/igcontents/index.php"),
    ("ETSAPI", "https://ets.oac-global.cn"),
]


@route("/ope/ServerConfig.php")
def server_config(req):
    f = xp_fields(req.xp).get("f", "1")
    return xp_ok(f, SERVER_CONFIG)


@route("/ope/GenericXPlayer_v1.php")
def generic_xplayer(req):
    fields = xp_fields(req.xp)
    f = fields.get("f", "0")
    h = XPLAYER_FUNCS.get(f)
    if h:
        return h(req, fields)
    log(f"XPLAYER function {f} not implemented yet")
    return xp_err(f)


XPLAYER_FUNCS = {}


def xpfunc(n):
    def deco(fn):
        XPLAYER_FUNCS[str(n)] = fn
        return fn
    return deco


import struct as _struct

# Patch files served to the client. The game asks for them as "<version>_<name>".
#   data_ver.bin   : u32 version of the data
#   patch_list.bin : u32 number of files to update (0 = no updates)
PATCH_FILES = {
    "data_ver.bin": _struct.pack("<I", 0),
    "patch_list.bin": _struct.pack("<I", 0),
}


def patch_file(name):
    base = name.split("_", 1)[1] if "_" in name else name
    return PATCH_FILES.get(base)


@xpfunc(123)
def xp_get_file_info(req, fields):
    # GLXPlayerFileDownloadMgr::SendGetFileInfo -> answer: <size>|<file name>|
    name = fields.get("p", "")
    data = patch_file(name)
    if data is None:
        log(f"XPLAYER unknown file requested: {name}")
        return xp_err(123)
    # The second field is the URL the client downloads the file from (see 0x140723170).
    # The client reads it to the end of the text (final pipe included) and uses it as the HTTP path.
    return response(200, f"f|123|r|s|{len(data)}|http://gllive.oac-global.cn/patch/{name}")


@xpfunc(15)
def xp_login(req, fields):
    # GLXPlayerLogin (0x140725fd0): keys read u, t, un, n, gct, tk, tke (minutes), sid
    acc = accounts.login(fields.get("u", ""), fields.get("p", ""))
    if acc is None:
        log(f"LOGIN refused for {fields.get('u')!r}: wrong password")
        return xp_err(15, 3)
    log(f"LOGIN ok: {acc['name']} uid={acc['uid']}")
    return xp_ok(15, [
        ("u", acc["uid"]), ("t", 1), ("un", acc["name"]), ("n", acc["name"]),
        ("tk", acc["token"]), ("tke", 1440), ("sid", acc["token"][:16]),
    ])


@xpfunc(115)
def xp_115(req, fields):
    return xp_ok(115)


@xpfunc(124)
def xp_check_file(req, fields):
    # GLXPlayerFileDownloadMgr::SendCheckFile (confirmation with size/CRC)
    return response(200, "f|124|r|s|")


WEBAPI_ACTIONS = {}


def webapi(name):
    def deco(fn):
        WEBAPI_ACTIONS[name] = fn
        return fn
    return deco


@webapi("getconsumedinfo")
def api_consumed_info(req):
    # Parser: 0x140744df0. All the fields are optional and read as strings.
    return {
        "status": "0",
        "msg": "",
        "characters": [],
        "gold_amount": "0",
        "slots": {"available": "4", "cost": "0"},
        "credit": {"gold": "0", "rune": "0"},
        "sub_expired": "2099-12-31 00:00:00",
        "time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "game_master_level": "0",
        "subscription_status": "1",
        "rmb_to_runes_rate": "1",
        "disabled_races": "",
    }


WORLDS = [{"id": "1", "name": "Arcadian Forest"}]
LOBBY_PORT = 9002


@webapi("getusercharacter")
def api_user_character(req):
    # Parser: 0x140743430
    # each entry: vserver, time, creation, cname, vsname, vstatus, creation_room, last_login_room
    import os
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "characters.json"), encoding="utf-8") as f:
            chars = json.load(f)
    except (OSError, ValueError):
        chars = []
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    w = WORLDS[0]
    lst = [{"id": str(c["id"]), "vserver": w["id"], "time": now, "creation": now, "cname": c["name"], "vsname": w["name"],
            "vstatus": "1", "creation_room": "1", "last_login_room": "1"} for c in chars[:10]]
    return {"status": "0", "msg": "", "characters": lst, "creation_room": "1", "last_login_room": "1"}


@webapi("getworldsinfo")
def api_worlds_info(req):
    # Parser: 0x140748a30 -> list[{id, name, load_rate, multi_lang:[{language: name}]}]
    return {"status": "0", "msg": "", "list": [
        {"id": w["id"], "name": w["name"], "load_rate": "0", "multi_lang": [{"EN": w["name"], "en": w["name"]}]}
        for w in WORLDS]}


@webapi("getserverslist")
def api_servers_list(req):
    # Parser: 0x140742c50 -> serverlist / datacenter / name
    return {"status": "0", "msg": "", "serverlist": [{"name": w["name"], "id": w["id"]} for w in WORLDS],
            "datacenter": {"name": "local"}}


@webapi("getlobbyinfo")
def api_lobby_info(req):
    # Parser: 0x14073a680 -> domain, port, token, expire
    return {"status": "0", "msg": "", "domain": "127.0.0.1", "port": str(LOBBY_PORT),
            "token": "local", "expire": "86400"}


@route("/ope/iphone_subscription_player.php")
def web_api(req):
    action = req.query.get("action", [""])[0]
    if action == "logConnectStatus":
        return response(200, "OK")
    h = WEBAPI_ACTIONS.get(action)
    if h:
        body = h(req)
        return response(200, json.dumps(body), "application/json")
    log(f"WEBAPI action {action!r} not implemented yet")
    return response(404, "not found")


async def start_web():
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(CERT, KEY)
    s1 = await asyncio.start_server(lambda r, w: handle_http(r, w, "https"), "127.0.0.1", 443, ssl=ctx)
    s2 = await asyncio.start_server(lambda r, w: handle_http(r, w, "http"), "127.0.0.1", 80)
    log("web listening on :443 (HTTPS) and :80 (HTTP)")
    return s1, s2
