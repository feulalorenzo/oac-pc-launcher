"""Who is playing and who came, on a web page for who runs the server: https://ADDRESS:8443/players

Every stay of a hero in the world is a line of data/visits.json, the last KEEP are kept. The page is only for who has
its password. There is none at first: at every start, until one is chosen, the log has the link to choose it, good
once (so there is no moment when anybody could). To choose another, delete data/players_page.json with the server
stopped.
"""
import asyncio
import datetime
import hmac
import secrets
import time
from html import escape

import accounts
import chat
import guard
import web
from common import log
from savefile import SaveFile

PATH = "/players"
KEEP, SHOWN = 5000, 200
SESSION_S = 30 * 86400
PASSWORD_MIN = 8
VISITS = SaveFile("visits.json", list)
PASSWORD = SaveFile("players_page.json", dict)
SETUP = secrets.token_urlsafe(24)
COOKIE = "__Host-players"
_here = {}              # character id -> its line, while it is in the world
_sessions = {}          # cookie -> until when


def enter(s):
    c, acc = s.hero, accounts.by_uid(s.uid) or {}
    v = {"hero": c["name"], "account": acc.get("name", "?"), "level": c.get("level", 1), "in": int(time.time()), "out": None}
    _here[c["id"]] = v
    VISITS.data.append(v)
    del VISITS.data[:-KEEP]
    VISITS.save()


def leave(s):
    v = _here.pop(s.hero["id"], None)
    if v is not None:
        v.update(out=int(time.time()), level=s.hero.get("level", 1))
        VISITS.save()


def announce():
    if not PASSWORD.data:
        log(f"players page: choose its password at https://ADDRESS:{web.HTTPS_PORT}{PATH}?setup={SETUP}")


# ------------------------------------------------------------------ the page
STYLE = """
:root{color-scheme:light dark}
body{font:16px/1.5 system-ui,sans-serif;max-width:60rem;margin:2rem auto;padding:0 1rem}
h1{font-size:1.5rem}h2{font-size:1.15rem;margin-top:2rem}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%}
th,td{text-align:left;padding:.4rem .8rem .4rem 0;border-bottom:1px solid #8884;white-space:nowrap}
input,button{font:inherit;padding:.4rem .6rem}[role=alert]{color:#c33}
"""
HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
           "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'"}


def html(body, status=200, head=""):
    return web.response(status, f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Players</title>'
                        f'<meta name="viewport" content="width=device-width">{head}<style>{STYLE}</style></head>'
                        f"<body><h1>Order &amp; Chaos Online: players</h1>{body}</body></html>",
                        "text/html; charset=utf-8", HEADERS)


def form(button, error="", setup="", status=200):
    return html((f'<p role="alert">{error}</p>' if error else "") + f'<form method="post" action="{PATH}">'
                + (f'<input type="hidden" name="setup" value="{escape(setup)}">' if setup else "")
                + '<label>Password <input type="password" name="password" required autofocus></label> '
                f"<button>{button}</button></form>", status)


def table(titles, rows, empty):
    if not rows:
        return f"<p>{empty}</p>"
    return ('<div class="scroll"><table><tr>' + "".join(f"<th>{t}</th>" for t in titles) + "</tr>"
            + "".join("<tr>" + "".join(f"<td>{escape(str(x))}</td>" for x in r) + "</tr>" for r in rows) + "</table></div>")


def when(t):
    return f"{datetime.datetime.fromtimestamp(t):%d/%m/%Y %H:%M}"


def lasted(seconds):
    m = max(0, int(seconds)) // 60
    return f"{m // 60} h {m % 60:02} min" if m >= 60 else f"{m} min"


def place(c):
    import wildmounts       # the names of the zones, from the game's tables
    x, _, z = c.get("pos", (0.0, 0.0, 0.0))
    return wildmounts.place_name(c.get("map", 1), x, z)


def players_page():
    now = time.time()
    online = []
    for cid, s in list(chat.ONLINE.items()):
        v = _here.get(cid)
        if v is not None:
            online.append((v["hero"], v["account"], s.hero.get("level", 1), place(s.hero), when(v["in"]), lasted(now - v["in"])))
    past = []
    for v in reversed(VISITS.data[-SHOWN:]):
        if v["out"] is not None:
            end = when(v["out"]), lasted(v["out"] - v["in"])
        elif any(v is x for x in _here.values()):
            end = "playing now", lasted(now - v["in"])
        else:                                   # the server fell, or the machine was switched off
            end = "unknown", ""
        past.append((v["hero"], v["account"], v["level"], when(v["in"]), *end))
    return html(f"<h2>Playing now: {len(online)}</h2>"
                + table(("Hero", "Account", "Level", "Place", "Entered", "For"), online, "Nobody is playing.")
                + f"<h2>Who came (last {SHOWN})</h2>"
                + table(("Hero", "Account", "Level", "Entered", "Left", "For"), past, "Nobody yet.")
                + f"<p>Updated {when(now)}, again every 30 seconds.</p>", head='<meta http-equiv="refresh" content="30">')


def signed_in(req):
    for part in req.headers.get("cookie", "").split(";"):
        k, _, v = part.strip().partition("=")
        if k == COOKIE and _sessions.get(v, 0) > time.time():
            return True
    return False


def sign_in():
    now = time.time()
    for k in [k for k, until in _sessions.items() if until < now]:
        del _sessions[k]
    token = secrets.token_urlsafe(32)
    _sessions[token] = now + SESSION_S
    return web.response(302, extra={**HEADERS, "Location": PATH,
                                    "Set-Cookie": f"{COOKIE}={token}; Path=/; Secure; HttpOnly; SameSite=Lax"})


async def hashed(password, salt):
    return await asyncio.get_running_loop().run_in_executor(None, accounts.hash_password, password, salt)


@web.route(PATH)
async def on_page(req):
    if req.scheme != "https":                   # never the password in clear
        return web.response(404, "not found")
    setup, password = str(req.arg("setup")), str(req.arg("password"))
    if not PASSWORD.data:
        if not hmac.compare_digest(setup.encode(), SETUP.encode()):
            return html("<p>This page has no password yet: the link to choose it is in the log of the server.</p>", 403)
        if req.method != "POST":
            return form("Choose this password", setup=setup)
        if not PASSWORD_MIN <= len(password) <= accounts.PASSWORD_MAX:
            return form("Choose this password", f"From {PASSWORD_MIN} to {accounts.PASSWORD_MAX} characters.", setup, 400)
        salt = secrets.token_hex(16)
        pw = await hashed(password, salt)
        if PASSWORD.data:                       # somebody else used the link in the meantime
            return form("Sign in", "The password is already chosen.", status=403)
        PASSWORD.data.update(salt=salt, pw=pw)
        PASSWORD.save()
        log(f"players page: password chosen from {req.ip}")
        return sign_in()
    if req.method == "POST":
        if not guard.may_login(req.ip, False):
            return form("Sign in", "Too many attempts: wait 10 minutes.", status=403)
        if len(password) <= accounts.PASSWORD_MAX and hmac.compare_digest(
                await hashed(password, PASSWORD.data["salt"]), PASSWORD.data["pw"]):
            return sign_in()
        guard.note("failed", req.ip)
        log(f"players page: wrong password from {req.ip}")
        return form("Sign in", "Wrong password.", status=403)
    return players_page() if signed_in(req) else form("Sign in")
