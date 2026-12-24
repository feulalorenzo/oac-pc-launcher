"""Parte web del server privato per il client Android 4.2.5.

Il client parla HTTP/HTTPS con diversi servizi Gameloft (eve, gllive, janus/auth, pandora, ...).
Con gamedata/hosts.txt del launcher tutti i *.gameloft.com puntano a 127.0.0.1 e le porte
80/443 vengono rimappate su HTTP_PORT/HTTPS_PORT (niente root necessario).

Ogni richiesta viene registrata nel log: quelle non ancora gestite rispondono 404 e si
implementano una per una.
"""
import asyncio
import json
import ssl
import urllib.parse
from email.utils import formatdate

import glblob
from common import CERT, KEY, LISTEN, hexdump, log

HTTP_PORT = 8080
HTTPS_PORT = 8443
EXTRA_HTTP_PORTS = [20001]  # eve.gameloft.com:20001 (configurazione)

ROUTES = {}      # path esatto -> fn(req)
HOST_DISPATCH = None  # fn(req) -> gestore o None (servizi Gaia instradati per nome host)
PREFIXES = []    # (prefisso, fn)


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
    def __init__(self, method, target, version, headers, body, scheme, port):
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


async def read_body(reader, headers):
    if headers.get("transfer-encoding", "").lower() == "chunked":
        out = b""
        while True:
            size = int((await reader.readline()).split(b";")[0].strip() or b"0", 16)
            if size == 0:
                await reader.readline()
                return out
            out += await reader.readexactly(size)
            await reader.readline()
    n = int(headers.get("content-length", "0") or 0)
    return await reader.readexactly(n) if n else b""


SECRET_KEYS = ("password", "p", "np", "vp", "secret")


def mask(text):
    import re
    return re.sub(r'(^|[&?|"])(' + "|".join(SECRET_KEYS) + r')([=|]|":")([^&|"]*)', r"\1\2\3***", text or "")


TLS_CTX = None


async def handle_https(reader, writer, port):
    """TLS fatto a mano (start_tls) per poter registrare gli errori di handshake."""
    peer = writer.get_extra_info("peername")
    try:
        await asyncio.wait_for(writer.start_tls(TLS_CTX), 15)
    except Exception as e:  # noqa: BLE001
        log(f"WEB https:{port} {peer}: handshake TLS fallito ({e!r})")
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
                log(f"WEB {scheme}:{port} {peer}: richiesta troncata {e.partial[:200]!r}")
            break
        except (asyncio.TimeoutError, ConnectionError) as e:
            log(f"WEB {scheme}:{port} {peer}: nessuna richiesta ({e!r})")
            break
        except Exception as e:  # noqa: BLE001
            log(f"WEB {scheme}:{port} {peer}: richiesta non valida ({e!r})")
            break
        lines = raw.decode("latin1").split("\r\n")
        try:
            method, target, version = lines[0].split(" ", 2)
        except ValueError:
            log(f"WEB {scheme}:{port}: prima riga non valida {lines[0]!r}")
            break
        headers = {}
        for l in lines[1:]:
            if ":" in l:
                k, v = l.split(":", 1)
                headers[k.strip().lower()] = v.strip()
        body = await read_body(reader, headers)
        req = Request(method, target, version, headers, body, scheme, port)
        req.xp = decode_xplayer(req)
        if req.xp is not None:
            log(f"    XPlayer: {mask(req.xp)}")
        shown = body.decode("latin1") if body and all(32 <= c < 127 or c in (9, 10, 13) for c in body) else None
        log(f"WEB {scheme}:{port} {method} {req.host}{mask(target)}\n    headers={headers}"
            + (f"\n    body: {mask(shown)}" if shown is not None else (f"\n    body ({len(body)}B):\n{hexdump(body[:1024])}" if body else "")))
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
            except Exception as e:  # noqa: BLE001
                import traceback
                log(f"WEB errore nel gestore {req.path}: {e!r}\n{traceback.format_exc()}")
                out = response(500, "error")
        else:
            log(f"WEB *** NON GESTITA: {method} {req.host}{req.path}")
            out = response(404, "not found")
        head, _, rbody = out.partition(b"\r\n\r\n")
        log(f"WEB risposta {head.split(b'\r\n', 1)[0].decode()} body: {rbody[:1500].decode('latin1')}")
        writer.write(out)
        try:
            await writer.drain()
        except ConnectionError:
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
    import services  # noqa: F401  (registra le route)
    import certgen
    if certgen.ensure(CERT, KEY):
        log(f"creato il certificato TLS locale in {CERT}")
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(CERT, KEY)
    ctx.minimum_version = ssl.TLSVersion.TLSv1
    try:
        ctx.set_ciphers("DEFAULT:@SECLEVEL=0")
    except ssl.SSLError:
        pass
    global TLS_CTX
    TLS_CTX = ctx
    servers = [await asyncio.start_server(lambda r, w: handle_https(r, w, HTTPS_PORT), host, HTTPS_PORT),
               await asyncio.start_server(lambda r, w: handle_http(r, w, "http", HTTP_PORT), host, HTTP_PORT)]
    for p in EXTRA_HTTP_PORTS:
        servers.append(await asyncio.start_server(lambda r, w, p=p: handle_http(r, w, "http", p), host, p))
    log(f"web in ascolto su {host}: HTTPS {HTTPS_PORT}, HTTP {HTTP_PORT} {EXTRA_HTTP_PORTS}")
    return servers
