"""Currencies other than money.

The client knows 9 currencies (0x140080be0 reads, 0x140080c90 checks): each is a field of the hero.
  0 money (copper) -> field 54      4 -> field 69 (PvP points?)   8 emblems -> field 72
  1, 2, 3 -> fields 55, 56, 57      6 -> field 58 (blue gems)     5, 7 -> no field
The Bag window shows blue gems (58) and emblems (72) at the bottom, next to gold/silver/copper.

Where they are used:
  - merchants: the kind of the sell program (creature_machant_sell_program col 2) is the currency of the
    tab; the server sends it as the tab's "mode" in 0x315. With mode 1..6 or 8 the client shows
    as the price items col 103 (0x14018afbd reads +0x1d4 of the row) x quantity, instead of col 8.
    E.g. the "Add_value_item" (kind 8): One-Month Teleport Pass 29 emblems, Riding Permit 60.
  - storage_upgrade: the last steps of the bag (66, 72) cost 40 / 80 emblems.

How emblems are earned (the game sold them: here it is our rule for solo players):
  EMBLEMS_PER_QUEST for every quest completed, EMBLEM_DROP_CHANCE of finding 1 on every monster killed.
"""
import random
import struct

import combat
from common import log

COPPER, EMBLEMS = 0, 8
FIELDS = {0: 54, 1: 55, 2: 56, 3: 57, 4: 69, 6: 58, 8: 72}
NAMES = {0: "copper", 6: "blue gems", 8: "emblems"}

EMBLEMS_PER_QUEST = 2
EMBLEM_DROP_CHANCE = 0.05


def name(cur):
    return NAMES.get(cur, f"currency {cur}")


def get(c, cur):
    if cur == COPPER:
        return c.get("money", 0)
    return c.get("currency", {}).get(str(cur), 0)


def hero_fields(c):
    """{field: value} of the currencies other than money, for hero_fields."""
    return {f: get(c, cur) for cur, f in FIELDS.items() if cur != COPPER}


def give(s, cur, amount, why=""):
    """Adds (or removes, if negative) a currency and updates the client."""
    if cur == COPPER:
        s.give_money(amount)
        return
    if cur not in FIELDS:
        log(f"currency {cur}: the client has no field to show it")
        return
    c = s.hero
    bal = c.setdefault("currency", {})
    bal[str(cur)] = bal.get(str(cur), 0) + amount
    s.send(0x10e, combat.value_update(s.hero_guid, {FIELDS[cur]: bal[str(cur)]}))
    log(f"{name(cur)} {amount:+d}{' (' + why + ')' if why else ''}: now {bal[str(cur)]}")


def on_quest_done(s):
    if EMBLEMS_PER_QUEST:
        give(s, EMBLEMS, EMBLEMS_PER_QUEST, "quest completed")


def on_kill(s):
    if random.random() < EMBLEM_DROP_CHANCE:
        give(s, EMBLEMS, 1, "found on the monster")
