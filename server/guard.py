"""Limits for a server open to everybody: how much a single address or a single player can ask for.

They are far above what a client does; the server's own computer (127.0.0.1) has none.
"""
import time

MAX_CONNECTIONS = 1000          # in all
MAX_PER_IP = 60                 # a house or a school behind one address
FAILED, FAILED_S = 15, 600      # wrong passwords from an address, then it waits
NEW, NEW_S = 10, 86400          # accounts created from an address in a day
PACKETS_S, PACKETS_BURST = 200, 1000        # of the game, from one player
CHAT_S, CHAT_BURST = 1, 10

_open = {}
_events = {}


def local(ip):
    return ip.startswith("127.")


def ip_of(writer):
    peer = writer.get_extra_info("peername")
    return peer[0] if peer else "?"


def enter(ip):
    """A new connection: False if it must be refused. leave() when it closes."""
    if not local(ip) and (_open.get(ip, 0) >= MAX_PER_IP or sum(_open.values()) >= MAX_CONNECTIONS):
        return False
    _open[ip] = _open.get(ip, 0) + 1
    return True


def leave(ip):
    n = _open.get(ip, 0) - 1
    if n > 0:
        _open[ip] = n
    else:
        _open.pop(ip, None)


def guarded(fn):
    """fn(reader, writer) of asyncio.start_server, within the limits and always closed at the end."""
    async def run(r, w):
        ip = ip_of(w)
        if not enter(ip):
            w.transport.abort()
            return
        try:
            await fn(r, w)
        finally:
            leave(ip)
            w.close()
    return run


def _recent(kind, ip, seconds):
    now = time.monotonic()
    left = [t for t in _events.get((kind, ip), ()) if now - t < seconds]
    if left:
        _events[kind, ip] = left
    else:
        _events.pop((kind, ip), None)
    return len(left)


def note(kind, ip):
    if len(_events) > 10000:            # forget the old ones of who never came back
        for k, i in list(_events):
            _recent(k, i, NEW_S if k == "new" else FAILED_S)
    _events.setdefault((kind, ip), []).append(time.monotonic())


def may_login(ip, new):
    if local(ip):
        return True
    return _recent("failed", ip, FAILED_S) < FAILED and not (new and _recent("new", ip, NEW_S) >= NEW)


class Bucket:
    """`rate` a second, `burst` at once. take() is how many seconds too early this one comes."""

    def __init__(self, rate, burst):
        self.rate, self.burst = rate, burst
        self.left, self.t = burst, time.monotonic()

    def take(self):
        now = time.monotonic()
        self.left = min(self.burst, self.left + (now - self.t) * self.rate) - 1
        self.t = now
        return max(0.0, -self.left / self.rate)
