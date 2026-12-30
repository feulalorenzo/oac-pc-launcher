"""Reviving on the spot: the prices in the "You are dead!" window (client 4.2.5).

  C->S 0x2c (empty, after the login) -> S->C 0x2d (0x563f48)  u32 n, n x (u32 id, u32 price). Ids read
       by the client: 1 / 12 revive outside dungeons for runes / Hero Emblems, 4 / 13 the same in a dungeon
       (map_info col 2 = 2); 3 and 5 belong to other windows (not sent, meaning unknown)
  C->S 0x2a (0x58746c)  u32 2: "Revive here for N rune(s)!"  -> S->C 0x2b (0x563af8) u32 result
       (2 = not enough: the client offers the rune store), u32 2
  C->S 0xaca (0x5875fc)  u32 0: "Revive here for N Hero Emblems!" -> S->C 0xacb (0x563c64) u32 result
       (1 = failed), u32 2 (not enough emblems)
  S->C 0x92 stands the hero up (combat.revive).

Dungeon prices: Fandom wiki, "Death" (10 runes or 30 emblems). Outside dungeons no source gives
them: ESTIMATED as half.
"""
import struct

import currency
import dungeon
import falls
from common import log

PRICES = {False: (5, 15), True: (10, 30)}       # in a dungeon? -> (runes, emblems)


def in_dungeon(c):
    r = dungeon.MAP_INFO.get(c.get("map", 1))
    return bool(r) and r[2] == 2


def send_prices(s):
    (runes, emblems), (d_runes, d_emblems) = PRICES[False], PRICES[True]
    s.send(0x2d, struct.pack("<9I", 4, 1, runes, 12, emblems, 4, d_runes, 13, d_emblems))


def on_revive(s, fight, runes):
    if not fight.dead or falls.on_revive_here(s):
        return
    cur = currency.RUNES if runes else currency.EMBLEMS
    price = PRICES[in_dungeon(s.hero)][0 if runes else 1]
    if currency.get(s.hero, cur) < price:
        log(f"GS revive here: needs {price} {currency.name(cur)}")
        s.send(0x2b if runes else 0xacb, struct.pack("<II", 2 if runes else 1, 2))
        return
    currency.give(s, cur, -price, "revive")
    fight.revive(1.0)
