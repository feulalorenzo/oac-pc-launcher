import datetime
import os

HERE = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(HERE, "logs")
DATA_DIR = os.path.join(HERE, "data")
BACKUP_DIR = os.path.join(HERE, "backups")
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
# The full log has every packet, to study the protocol: good for one's own computer. A server open to others
# writes one line per event ("brief"). OAC_LOG=full / brief to choose.
BRIEF = os.environ.get("OAC_LOG", "full" if LISTEN == ["127.0.0.1"] else "brief") == "brief"
LOG_SIZE, LOG_FILES = 20_000_000, 20
# Name of the lobby and of the game server given to the clients: every launcher turns *.gameloft.com into the
# server's address (gamedata/hosts.txt, or 127.0.0.1 with the bundled server), whatever it is from there.
PUBLIC_HOST = "oac.gameloft.com"


DAY_STARTS = 3          # GMT: "At what time is the daily quest refreshed every day?" (String_Menu 9064)


def game_day(t=None):
    """The day of the daily quests, bonuses and activities: a new one starts at 3:00 GMT."""
    now = datetime.datetime.now(datetime.timezone.utc) if t is None else datetime.datetime.fromtimestamp(t, datetime.timezone.utc)
    return (now - datetime.timedelta(hours=DAY_STARTS)).date()


def hexdump(b, width=16):
    if BRIEF:
        return ""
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
        self.f = None
        self.open()

    def open(self):
        """A new file at the start and every LOG_SIZE; only the last LOG_FILES stay."""
        if self.f:
            self.f.close()
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        self.f = open(os.path.join(LOG_DIR, f"session_{ts}.log"), "a", encoding="utf-8", errors="replace")
        for old in sorted(n for n in os.listdir(LOG_DIR) if n.startswith("session_"))[:-LOG_FILES]:
            try:
                os.remove(os.path.join(LOG_DIR, old))
            except OSError:                     # in use by another server (Windows)
                pass

    def __call__(self, msg):
        msg = msg.rstrip("\n")
        line = f"[{datetime.datetime.now():%Y-%m-%d %H:%M:%S.%f}] {msg}"
        try:
            print(line, flush=True)
        except (OSError, ValueError):           # no terminal, or one that cannot write these letters
            pass
        if self.f.tell() > LOG_SIZE:
            self.open()
        self.f.write(line + "\n")
        self.f.flush()


log = _Log()
