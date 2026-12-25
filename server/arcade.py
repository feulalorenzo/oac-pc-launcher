"""Nick's Arcade (the ARCADE button at the top): bets, and a prize for the 1st, the 10th, the 50th... who bets.

Packets (libGame 4.2.5, class DlgCasino; str = u16 length + UTF-8; currency: 5 runes, 8 Hero Emblems):
  C->S 0xb77                                      -> 0xb78 u8 1 open: the button shines
  C->S 0xb72  the window opens                    -> 0xb73
  S->C 0xb73  u8 0: "Betting is now over", the window closes and the button stops shining; u8 1: the window opens with
              s32 seconds to the next game (0: bet now, -1: "Closed"), u8 currency, u32 price of a bet, u8 seconds
              between two bets, u32 of them left, u8 n (8 at most), n x (u8, u32 prize, u32 place, str winner)
  C->S 0xb74  u32 currency: a bet                 -> 0xb75 u32 result (0, -5 not enough, else "Betting Failed."),
              u8 currency, s32 the prize won, or -1 FAR, -2 NEAR, -3 CLOSE! (how much the chest shakes)
  S->C 0xb76  u8 1, str who, u32 prize, u8 currency: "Player %s has won..."      u8 2, u32 seconds: "will open in
              %d min.", 0 "is now open!". Both make an open window ask 0xb72 again

Original: the rules in the window (client texts 0xb90..0xb95, 0xba3..0xba5): every bet costs something; prizes to the 1st,
10th, 50th, etc. bettor; the nearer the next prize, the more the chest shakes; all that is bet goes into the prizes, Nick
keeps nothing; a new game starts when the prizes of the one before have been given. Once a week, for everybody, no level
needed, "very little cost" (notes of update 3.5.0, oac-head.com). Runes or Hero Emblems: the client has both.
Our guesses, no source tells them: which day and how long (OPEN_DAY, a whole day of the game), the price, the places
after the 50th and how the purse is divided (PRIZES: together exactly what is bet), one game for emblems and one for
runes in turn, PAUSE_S, COOLDOWN_S, WARN_MIN, what is near and what is close. A game not over when Nick closes goes on
the next week: nothing of what was bet is lost.

To change when it is open, also with the server running: tools/admin.py arcade open|closed|weekly, that is the file
data/arcade_mode.
"""
import asyncio
import datetime
import os
import struct
import time

import chat
import currency
from common import DATA_DIR, DAY_STARTS, log
from savefile import SaveFile

OPEN_DAY = 5                            # Monday 0: Saturday, from 3:00 GMT to 3:00 GMT
DAY_S, WEEK_S = 86400, 7 * 86400
PRICE = 1
PRIZES = ((1, 2), (10, 10), (50, 38), (100, 50), (200, 100))      # place, prize: together 200 bets
RUNES, EMBLEMS = 5, 8
GAMES = (EMBLEMS, RUNES)
WALLET = {RUNES: currency.RUNES, EMBLEMS: currency.EMBLEMS}
PAUSE_S, COOLDOWN_S = 60, 3
WARN_MIN = (30, 10, 5)
NEAR, CLOSE = 20, 5                     # bets to the next prize
OK, FAILED, TOO_POOR = 0, 1, -5
MODE_FILE = os.path.join(DATA_DIR, "arcade_mode")

FILE = SaveFile("arcade.json", lambda: {"game": 0, "bets": 0, "winners": {}, "next": 0})
_open = None                            # as last told to the players
_warned = None                          # the last warning given: (opening, minutes)
_timer = None


# ---------------------------------------------------------------------------------- when it is open
def mode():
    try:
        with open(MODE_FILE, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return "weekly"


def opening(now=None):
    """The start of this week's opening, or of the next one if that is over."""
    t = datetime.datetime.fromtimestamp(time.time() if now is None else now, datetime.timezone.utc)
    start = t.replace(hour=DAY_STARTS, minute=0, second=0, microsecond=0)
    start += datetime.timedelta(days=OPEN_DAY - t.weekday())
    start = start.timestamp()
    while start + DAY_S <= t.timestamp():
        start += WEEK_S
    while start - WEEK_S + DAY_S > t.timestamp():
        start -= WEEK_S
    return start


def is_open(now=None):
    m = mode()
    if m in ("open", "closed"):
        return m == "open"
    now = time.time() if now is None else now
    return opening(now) <= now


def wait():
    """Seconds to the next bet anybody can make: 0 now, -1 not known."""
    now = time.time()
    if not is_open(now):
        return -1 if mode() == "closed" else max(1, int(opening(now) - now + 0.99))
    return max(0, int(FILE.data["next"] - now + 0.99))


# ---------------------------------------------------------------------------------- the game
def game():
    """The game being played; a new one when the pause after the last prize is over."""
    d = FILE.data
    if d["next"] and time.time() >= d["next"]:
        d.update(game=d["game"] + 1, bets=0, winners={}, next=0)
        FILE.save()
        log(f"arcade: game {d['game']} starts")
    return d


def coin():
    return GAMES[FILE.data["game"] % len(GAMES)]


def cooldown(s):
    return max(0.0, getattr(s, "arcade_bet", 0.0) + COOLDOWN_S - time.monotonic())


def on_bet(s, p):
    cur = struct.unpack_from("<I", p)[0]
    settle()
    d, c = game(), s.hero
    # the client counts whole seconds: it can be early by one
    if wait() or cur != coin() or cooldown(s) > 1:
        s.send(0xb75, struct.pack("<i", FAILED))
        return
    if currency.get(c, WALLET[cur]) < PRICE:
        s.send(0xb75, struct.pack("<i", TOO_POOR))
        return
    s.arcade_bet = time.monotonic()
    currency.give(s, WALLET[cur], -PRICE, "arcade")
    d["bets"] += 1
    n = d["bets"]
    won = dict(PRIZES).get(n, 0)
    if won:
        currency.give(s, WALLET[cur], won, "arcade prize")
        d["winners"][str(n)] = c["name"]
        if n >= PRIZES[-1][0]:
            d["next"] = time.time() + PAUSE_S
        said = won
    else:
        left = next(place for place, _ in PRIZES if place > n) - n
        said = -3 if left <= CLOSE else -2 if left <= NEAR else -1
    FILE.save()
    s.send(0xb75, struct.pack("<iBi", OK, cur, said))
    log(f"arcade: {c['name']} bets, number {n} of game {d['game']}" + (f": wins {won}" if won else ""))
    import events
    events.add(s, events.ARCADE)
    if won:
        name = c["name"].encode("utf-8")
        tell(0xb76, struct.pack("<BH", 1, len(name)) + name + struct.pack("<IB", won, cur))
        if d["next"]:
            settle()


# ---------------------------------------------------------------------------------- the players are told
def tell(op, data):
    for s in list(chat.ONLINE.values()):
        s.send(op, data, relay=False)


def on_window(s, p):
    settle()
    d = game()
    s.arcade_seen = is_open()
    data = struct.pack("<BiBIBIB", 1, wait(), coin(), PRICE, COOLDOWN_S, int(cooldown(s) + 0.99), len(PRIZES))
    for k, (place, prize) in enumerate(PRIZES):
        name = d["winners"].get(str(place), "").encode("utf-8")
        data += struct.pack("<BIIH", k, prize, place, len(name)) + name
    s.send(0xb73, data)


def on_button(s, p):
    s.send(0xb78, struct.pack("<B", is_open()), relay=False)


def settle():
    """Every minute, and when something is due: opening, closing, a new game, the warnings before the opening."""
    global _open, _warned, _timer
    now, there = time.time(), is_open()
    was, _open = _open, there
    d = FILE.data
    started = bool(d["next"]) and now >= d["next"]
    if started:
        game()
    if was is not None and was != there:
        log(f"arcade: {'open' if there else 'closed'}")
        # "Betting is now over" is a notice over the whole screen: only for who has looked at the bets
        for s in list(chat.ONLINE.values()):
            if there or not getattr(s, "arcade_seen", False):
                on_button(s, b"")
            else:
                s.arcade_seen = False
                s.send(0xb73, b"\0", relay=False)
    if there and (started or was is False):
        tell(0xb76, struct.pack("<BI", 2, 0))
    due = [d["next"]] if d["next"] else []
    if mode() == "weekly":
        start = opening(now)
        due += [start, start + DAY_S] + [start - 60 * m for m in WARN_MIN]
        left = start - now
        m = min((m for m in WARN_MIN if 0 < left <= 60 * m), default=None)
        if m is not None and _warned != (start, m):
            _warned = (start, m)
            tell(0xb76, struct.pack("<BI", 2, 60 * max(1, round(left / 60))))
    due = [t - now for t in due if t > now]
    if _timer is not None:
        _timer.cancel()
        _timer = None
    if due and min(due) < 60:           # else the next round of gs.run_seasons is soon enough
        _timer = asyncio.get_running_loop().call_later(min(due) + 0.05, settle)


HANDLERS = ((0xb72, on_window, 0), (0xb74, on_bet, 4), (0xb77, on_button, 0))
