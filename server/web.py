"""Web part of the private server for the Android client 4.2.5.

The client speaks HTTP/HTTPS with several Gameloft services (eve, gllive, janus/auth, pandora, ...).
With the launcher's gamedata/hosts.txt every *.gameloft.com points to 127.0.0.1 and ports
80/443 are remapped to HTTP_PORT/HTTPS_PORT (no root needed).

Every request is written to the log: those not handled yet answer 404 and are
implemented one by one.
"""
import asyncio
import inspect
import json
import ssl
import urllib.parse
from email.utils import formatdate

import glblob
import guard
from common import BRIEF, CERT, KEY, LISTEN, hexdump, log

HTTP_PORT = 8080
HTTPS_PORT = 8443
EXTRA_HTTP_PORTS = [20001]  # eve.gameloft.com:20001 (configuration)

ROUTES = {}      # exact path -> fn(req)
HOST_DISPATCH = None  # fn(req) -> handler or None (Gaia services routed by host name)
PREFIXES = []    # (prefix, fn)


def route(path):
    def deco(fn):
        ROUTES[path] = fn
        return fn
    return deco


def route_prefix(prefix):
    def deco(fn):
        PREFIXES.append((prefix, fn))
        return fn
    return deco


class Request:
    def __init__(self, method, target, version, headers, body, scheme, port, ip="127.0.0.1"):
        self.ip = ip
        self.method, self.target, self.version = method, target, version
        self.headers, self.body, self.scheme, self.port = headers, body, scheme, port
        u = urllib.parse.urlsplit(target)
        self.path = u.path
        self.query = urllib.parse.parse_qs(u.query, keep_blank_values=True)
        self.host = headers.get("host", "")

    def form(self):
        ct = self.headers.get("content-type", "")
        if self.body and ("json" in ct or self.body[:1] in (b"{", b"[")):
            try:
                return json.loads(self.body)
            except ValueError:
                pass
        q = urllib.parse.parse_qs(self.body.decode("latin1"), keep_blank_values=True)
        return {k: v[0] for k, v in q.items()}

    def arg(self, name, default=""):
        if name in self.query:
            return self.query[name][0]
        f = self.form()
        if isinstance(f, dict) and name in f:
            return f[name]
        return default


REASONS = {200: "OK", 201: "Created", 202: "Accepted", 204: "No Content", 302: "Found", 400: "Bad Request",
           401: "Unauthorized", 403: "Forbidden", 404: "Not Found", 500: "Internal Server Error"}


def response(status=200, body=b"", ctype="text/plain", extra=None):
    if isinstance(body, (dict, list)):
        body = json.dumps(body, separators=(",", ":"))
        ctype = "application/json"
    if isinstance(body, str):
        body = body.encode("utf-8")
    # Date: Gaia takes the server time from the "locate?service=auth" answer (libGame 0x102efd0,
    # "%a, %d %b %Y %H:%M:%S"); without it the time is -1 (1969), the age check of the character select
    # screen fails (legal terms popup every time) and the client keeps asking pandora again.
    head = [f"HTTP/1.1 {status} {REASONS.get(status, 'OK')}", f"Date: {formatdate(usegmt=True)}",
            f"Content-Type: {ctype}", f"Content-Length: {len(body)}", "Connection: close"]
    for k, v in (extra or {}).items():
        head.append(f"{k}: {v}")
    return ("\r\n".join(head) + "\r\n\r\n").encode() + body


def json_ok(obj, status=200):
    return response(status, obj)


MAX_BODY = 1 << 20


async def read_body(reader, headers):
    if headers.get("transfer-encoding", "").lower() == "chunked":
        out = b""
        while True:
            size = int((await reader.readline()).split(b";")[0].strip() or b"0", 16)
            if size == 0:
                await reader.readline()
                return out
            if size < 0 or len(out) + size > MAX_BODY:
                raise ValueError("body too long")
            out += await reader.readexactly(size)
            await reader.readline()
    n = int(headers.get("content-length", "0") or 0)
    if not 0 <= n <= MAX_BODY:
        raise ValueError("body too long")
    return await reader.readexactly(n) if n else b""


SECRET_KEYS = ("password", "p", "np", "vp", "secret")


def mask(text):
    import re
    return re.sub(r'(^|[&?|"])(' + "|".join(SECRET_KEYS) + r')([=|]|":")([^&|"]*)', r"\1\2\3***", text or "")


def log_request(req, headers, body):
    shown = body.decode("latin1") if body and all(32 <= c < 127 or c in (9, 10, 13) for c in body) else None
    log(f"WEB {req.scheme}:{req.port} {req.method} {req.host}{mask(req.target)}\n    headers={headers}"
        + (f"\n    body: {mask(shown)}" if shown is not None else (f"\n    body ({len(body)}B):\n{hexdump(body[:1024])}" if body else "")))


TLS_CTX = None
START_TLS = hasattr(asyncio.StreamWriter, "start_tls")       # Python 3.11; before, start_server does it


async def handle_https(reader, writer, port):
    """TLS done by hand (start_tls) so that handshake errors can be logged."""
    peer = writer.get_extra_info("peername")
    try:
        if START_TLS:
            await asyncio.wait_for(writer.start_tls(TLS_CTX), 15)
    except Exception as e:  # noqa: BLE001
        log(f"WEB https:{port} {peer}: TLS handshake failed ({e!r})")
        try:
            writer.close()
        except Exception:  # noqa: BLE001
            pass
        return
    await handle_http(reader, writer, "https", port)


async def handle_http(reader, writer, scheme, port):
    peer = writer.get_extra_info("peername")
    while True:
        try:
            raw = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 30)
        except asyncio.IncompleteReadError as e:
            if e.partial:
                log(f"WEB {scheme}:{port} {peer}: truncated request {e.partial[:200]!r}")
            break
        except (asyncio.TimeoutError, ConnectionError) as e:
            log(f"WEB {scheme}:{port} {peer}: no request ({e!r})")
            break
        except Exception as e:  # noqa: BLE001
            log(f"WEB {scheme}:{port} {peer}: invalid request ({e!r})")
            break
        lines = raw.decode("latin1").split("\r\n")
        try:
            method, target, version = lines[0].split(" ", 2)
        except ValueError:
            log(f"WEB {scheme}:{port}: invalid first line {lines[0]!r}")
            break
        headers = {}
        for l in lines[1:]:
            if ":" in l:
                k, v = l.split(":", 1)
                headers[k.strip().lower()] = v.strip()
        try:
            body = await asyncio.wait_for(read_body(reader, headers), 30)
            req = Request(method, target, version, headers, body, scheme, port, guard.ip_of(writer))
        except Exception as e:  # noqa: BLE001
            log(f"WEB {scheme}:{port} {peer}: invalid request ({e!r})")
            break
        req.xp = decode_xplayer(req)
        if req.xp is not None and not BRIEF:
            log(f"    XPlayer: {mask(req.xp)}")
        if not BRIEF:
            log_request(req, headers, body)
        fn = HOST_DISPATCH(req) if HOST_DISPATCH else None
        fn = fn or ROUTES.get(req.path)
        if fn is None:
            for pre, f in PREFIXES:
                if req.path.startswith(pre):
                    fn = f
                    break
        if fn:
            try:
                out = fn(req)
                if inspect.isawaitable(out):        # a login: the hash is worked out elsewhere
                    out = await out
            except Exception as e:  # noqa: BLE001
                import traceback
                log(f"WEB error in the handler {req.path}: {e!r}\n{traceback.format_exc()}")
                out = response(500, "error")
        else:
            log(f"WEB *** NOT HANDLED: {method} {req.host}{req.path}")
            out = response(404, "not found")
        head, _, rbody = out.partition(b"\r\n\r\n")
        if not BRIEF:
            status = head.split(b"\r\n", 1)[0].decode()
            log(f"WEB answer {status} body: {rbody[:1500].decode('latin1')}")
        writer.write(out)
        try:
            await asyncio.wait_for(writer.drain(), 30)
        except (ConnectionError, asyncio.TimeoutError):
            break
        break  # Connection: close
    try:
        writer.close()
    except Exception:  # noqa: BLE001
        pass


def xp_fields(text):
    """'f|1|i|57508|v|1.3|' -> {'f': '1', 'i': '57508', 'v': '1.3'}"""
    parts = (text or "").split("|")
    return {parts[i]: parts[i + 1] for i in range(0, len(parts) - 1, 2)}


def decode_xplayer(req):
    blob = req.arg("b", None)
    if blob is None:
        return None
    try:
        return glblob.decode(blob).decode("latin1")
    except Exception:  # noqa: BLE001
        return None


async def start_web(host=LISTEN):
    import services  # noqa: F401  (registers the routes)
    import certgen
    if certgen.ensure(CERT, KEY):
        log(f"created the local TLS certificate in {CERT}")
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(CERT, KEY)
    ctx.minimum_version = ssl.TLSVersion.TLSv1
    try:
        ctx.set_ciphers("DEFAULT:@SECLEVEL=0")
    except ssl.SSLError:
        pass
    global TLS_CTX
    TLS_CTX = ctx
    servers = [await asyncio.start_server(guard.guarded(lambda r, w: handle_https(r, w, HTTPS_PORT)), host, HTTPS_PORT,
                                          ssl=None if START_TLS else ctx),
               await asyncio.start_server(guard.guarded(lambda r, w: handle_http(r, w, "http", HTTP_PORT)), host, HTTP_PORT)]
    for p in EXTRA_HTTP_PORTS:
        servers.append(await asyncio.start_server(guard.guarded(lambda r, w, p=p: handle_http(r, w, "http", p)), host, p))
    log(f"web listening on {host}: HTTPS {HTTPS_PORT}, HTTP {HTTP_PORT} {EXTRA_HTTP_PORTS}")
    return servers
