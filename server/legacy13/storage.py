"""Buying bag slots (from the inventory, no merchant needed).

storage_upgrade.tbl: id, kind (0 bag, 1 bank), ?, new capacity, currency (0 = copper, 8 = emblems,
see currency.py), price, ?, starting capacity. Bag: 12 -> 18 -> ... -> 72.

In the cell after the last usable one the client shows the next step (0x140176f10 looks for the
row with kind, col 2 = 0 and starting capacity = current capacity); on tapping it asks to confirm and, if
the money is enough (0x140080be0), sends:
  C->S 0x330 u32 kind, u32 col 2, u32 new capacity         (0x140102c60, called by 0x1402a6f70)
  S->C 0x331 u32 a, u32 kind, u32 capacity  (0x140104ad0): a = 0 writes +0x1048 + kind*4, a = 1 writes
         +0x1050 + kind*4 (the same capacities as the hero's container block); then the client updates
         the grids and shows message 0x4b5 (a = 0) or 0x4b6 (a = 1)
"""
import struct

import currency
import loot
import tables
from common import log

BAG, BANK = 0, 1
ROWS = tables.load("storage_upgrade")[1]


def step(kind, start):
    """Row of storage_upgrade to enlarge the container from its current capacity (None = at the maximum)."""
    return next((r for r in ROWS if r[1] == kind and r[2] == 0 and r[7] == start), None)


class Storage:
    def __init__(self, s):
        self.s = s

    def on_buy(self, kind, col2, new_size):
        c = self.s.hero
        if kind not in (BAG, BANK):
            return
        # the bank's grid shows loot.store_cells (= max(bag, bank)): the client works out the
        # next step from that number
        cur = loot.bag_slots(c) if kind == BAG else loot.store_cells(c)
        r = step(kind, cur)
        if r is None or r[3] != new_size or col2 != 0:
            log(f"slots: request {cur} -> {new_size} not valid")
            return
        cur_type, price = r[4], r[5]
        if cur_type not in currency.FIELDS:
            log(f"slots {cur} -> {new_size}: costs {price} of currency {cur_type}, which the server does not have")
            return
        if currency.get(c, cur_type) < price:
            log(f"slots {cur} -> {new_size}: needs {price} {currency.name(cur_type)}")
            return
        currency.give(self.s, cur_type, -price)
        c["bag_slots" if kind == BAG else "bank_slots"] = new_size
        # a = 0 -> +0x1048, message "Bag Upgrade Successful". With a = 1 (+0x1050, which the merchant's
        # Sell tab uses as the number of cells) the client also shows "Storage Box Upgrade
        # Successful" (the bank): it is not sent, +0x1050 is updated at the next login (hero_data)
        if kind == BAG:
            self.s.send(0x331, struct.pack("<III", 0, BAG, new_size))
        else:
            # a = 1, kind 0 -> +0x1050: cells of the bank's grid, message "Storage Box
            # Upgrade Successful" (see loot.store_cells)
            self.s.send(0x331, struct.pack("<III", 1, 0, loot.store_cells(c)))
        log(f"{'bag' if kind == BAG else 'bank'} enlarged: {cur} -> {new_size} slots for {price} {currency.name(cur_type)}")
        self.s.save()
