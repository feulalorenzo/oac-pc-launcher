import datetime
import os

HERE = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(HERE, "logs")
DATA_DIR = os.path.join(HERE, "data")
CERT = os.path.join(HERE, "certs", "web_chain.crt")
KEY = os.path.join(HERE, "certs", "web.key")


def _listen():
    """Addresses the server listens on: 127.0.0.1 = this computer only. To play with friends put the address
    of the network card they reach (e.g. the VPN one), or 0.0.0.0 for all, in server/listen.txt."""
    addr = os.environ.get("OAC_LISTEN", "")
    try:
        with open(os.path.join(HERE, "listen.txt"), encoding="utf-8") as f:
            lines = [ln.strip() for ln in f]
        addr = addr or next((ln for ln in lines if ln and not ln.startswith("#")), "")
    except OSError:
        pass
    if addr in ("", "127.0.0.1", "0.0.0.0"):
        return [addr or "127.0.0.1"]
    return ["127.0.0.1", addr]            # the host's own game always comes from 127.0.0.1


LISTEN = _listen()
# Name of the lobby and of the game server given to the clients: every launcher turns *.gameloft.com into the
# server's address (gamedata/hosts.txt, or 127.0.0.1 with the bundled server), whatever it is from there.
PUBLIC_HOST = "oac.gameloft.com"


def hexdump(b, width=16):
    out = []
    for i in range(0, len(b), width):
        chunk = b[i:i + width]
        hx = " ".join(f"{c:02x}" for c in chunk)
        asc = "".join(chr(c) if 32 <= c < 127 else "." for c in chunk)
        out.append(f"    {i:04x}  {hx:<{width * 3}} {asc}")
    return "\n".join(out)


class _Log:
    def __init__(self):
        os.makedirs(LOG_DIR, exist_ok=True)
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        self.f = open(os.path.join(LOG_DIR, f"session_{ts}.log"), "a", encoding="utf-8")

    def __call__(self, msg):
        line = f"[{datetime.datetime.now():%H:%M:%S.%f}] {msg}"
        print(line, flush=True)
        self.f.write(line + "\n")
        self.f.flush()


log = _Log()
