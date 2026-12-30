"""Static objects on the ground (crates, ore, flowers, letters, mailboxes...), from the client's own
tables: staticobject_spawns, staticobject_proto, staticobject_displayinfo (as in the 1.3 server).

Object type 0x12: S->C 0x94 (0x5546d0: type & 0x12 == 0x12 -> 0x2e6f44) creates the object (0x2fd054)
and reads its data with vtable +0x20 = 0x2fd7e0:
  base (0x2c6cb0, as creatures): u32 map, u64, 3 float position, 3 float direction, u32
  u32 proto (+0x67c)        staticobject_proto col 0
  u32 look (+0x668)         staticobject_displayinfo (.bdae model), proto col 3
  u32 kind (+0x674)         proto col 1 (9 = storage box, 8 = mailbox)
  u32 datum (+0x678)        proto col 8; on the objects a touch works on (TOUCHED) the spell of that touch, col 12:
                            with 0 there a tap on them sends nothing
  u8 (+0x6a0)               1
  u32 (+0x6a4), u32 (+0x6a8) proto col 16, col 17 (0 -> 200)
  u32 (+0x6ac)              0   (new in 4.2.5)
  u32 (object field 1)      1
  u32 state (+0x66c)        0; doors: 1 = open. S->C 0x305 u64 guid, u8 1 open / 0 close plays the animation
  u8 (+0x671)               1 = solid: the hero walks on it or against it (0x2fdfa0); 0 = it goes through
  3 float                   scale (vtable +0x348)
  u8 (+0x6b0)               0   (new in 4.2.5)

staticobject_spawns: id, proto, map, x, y, z, rot x, rot y, rot z, ?, ?, scale x, y, z, ?, ?
"""
import datetime
import math
import os
import struct
import time

import questdata
import tables

OBJECT_TYPE = 0x12
TOUCHED = (1, 3, 5, 6, 10)      # kinds whose touch casts the datum (0x2d3858): C->S 0x247, or 0x31b with the item it needs

_PROTO = {r[0]: r for r in tables.load("staticobject_proto")[1]}
_SPAWNS = [r for r in tables.load("staticobject_spawns")[1] if r[1] in _PROTO] + questdata.object_rows()

# staticobject_proto col 19: festival decorations (1 Christmas, 9 Easter, 12 Halloween, 20 Thanksgiving,
# 2 anniversary...). Shown only in their season (month, day from, month, day to); OAC_FESTIVAL=n forces one.
SEASONS = {1: ((12, 10), (1, 10)), 9: ((3, 25), (4, 25)), 12: ((10, 20), (11, 5)), 20: ((11, 20), (11, 30))}
# Only the lights of the portals (kind 102), days from the update notes of 2016 (oac-head.com): the Anniversary, the
# Amusement Park, open a few weeks at a time (the notes tell when it was announced or about to close), Spring Festival
LIGHTS = {2: [((6, 29), (7, 27))], 7: [((2, 2), (3, 1))],
          6: [((3, 1), (3, 9)), ((3, 22), (4, 5)), ((5, 17), (5, 31)), ((8, 23), (8, 30))]}


def festival_on(fid, today=None, light=False):
    if not fid:
        return True
    if os.environ.get("OAC_FESTIVAL", "") == str(fid):
        return True
    d = today or datetime.date.today()
    md = (d.month, d.day)
    spans = [SEASONS[fid]] if fid in SEASONS else LIGHTS.get(fid, []) if light else []
    return any(a <= md <= b if a <= b else md >= a or md <= b for a, b in spans)


SHOWN = set()       # protos shown all year: the circles of light on the portals, but the ways into a festival (teleport.py)
SHUT = set()        # spawns of the doors that are shut, and solid, until some bosses are dead (gates.py)
HIDDEN = {621}      # protos never shown: the light of a portal of the Ziggurat that stays shut (teleport.py)


class StaticObject:
    def __init__(self, row):
        self.id, self.proto, self.map = row[0], row[1], row[2]
        self.pos = (row[3], row[4], row[5])
        self.rot = (row[6], row[7], row[8])
        self.scale = (row[11] or 1.0, row[12] or 1.0, row[13] or 1.0)
        p = _PROTO[self.proto]
        self.kind, self.display, self.datum = p[1], p[3], p[8]
        if self.kind in (*TOUCHED, 105) and not self.datum:      # 105: the summoning stones (summons.py)
            self.datum = p[12]
        self.state = 0
        self.solid = self.id in SHUT
        self.hidden = False        # the bridges and the flag of the battlefield
        self.used_until = 0.0      # picked up: back after a while
        self.respawn = max(p[16], 30)   # proto col 16: seconds before it comes back (at least 30)

    def available(self):
        return not self.hidden and time.monotonic() >= self.used_until

    def use(self):
        self.used_until = time.monotonic() + self.respawn

    @property
    def guid(self):
        return (OBJECT_TYPE << 32) | self.id

    def data(self):
        p = _PROTO[self.proto]
        x, y, z = self.pos
        o = self.rot[1]
        d = struct.pack("<IQ6fI", self.map, 0, x, y, z, math.sin(o), 0.0, -math.cos(o), 0)
        d += struct.pack("<4I", self.proto, self.display, self.kind, self.datum)
        d += struct.pack("<BIII", 1, p[16], p[17], 0)
        d += struct.pack("<IIB", 1, self.state, self.solid)
        d += struct.pack("<3fB", *self.scale, 0)
        return d


_live = {}          # (spawn id, run of the dungeon: instances.py) -> StaticObject


def _of(r, place=0):
    run = getattr(place, "run", 0)
    o = _live.get((r[0], run))
    if o is None:
        o = _live[r[0], run] = StaticObject(r)
        if run:
            o.map = place
    return o


def get(guid, place=0):
    """The object with this guid, for a hero on the map `place`."""
    return _live.get((guid & 0xffffffff, getattr(place, "run", 0)))


def all_of(map_id, protos):
    """Every object of these kinds on a map, wherever it is."""
    return [_of(r, map_id) for r in _SPAWNS if r[2] == map_id and r[1] in protos]


def near(map_id, pos, radius):
    x0, _, z0 = pos
    r2 = radius * radius
    out = []
    for r in _SPAWNS:
        if r[2] == map_id and (r[3] - x0) ** 2 + (r[5] - z0) ** 2 <= r2 \
                and r[1] not in HIDDEN and (r[1] in SHOWN or festival_on(_PROTO[r[1]][19], light=_PROTO[r[1]][1] == 102)):
            o = _of(r, map_id)
            if o.available():
                out.append(o)
    return out
