"""Static clickable objects on the ground (crates, ores, flowers, letters...), from the client's
original tables: staticobject_spawns, staticobject_proto, staticobject_displayinfo.

Object type 0x12 (0x1400e5ee0 -> 0x14009fbf0): the client creates the object (0x1400aa5e0) and reads
its data with 0x1400abe90:
  base (0x140096f20): u32 map, u64, 3 floats position, 3 floats direction, u32
  u32 proto (+0x714)          staticobject_proto col 0: compared with the set of the objects
                              useful to the active quests (0x14007f850, hero +0x8970)
  u32 look (+0x700)           staticobject_displayinfo (.bdae model), proto col 3 (col 4 = name,
                              String_StaticObject)
  u32 kind (+0x70c)           proto col 1 (9 = Storage Box: the bank, 8 = mailbox)
  u32 datum (+0x710)          proto col 8
  u8 (+0x768)                 1
  u32 (+0x76c), u32 (+0x770)  proto col 16, col 17 (0 -> 200)
  u32 (field 1 of the object) 1
  u32 state (+0x704)          0
  u8 (+0x709)                 0
  3 floats (+0x134)           scale

staticobject_spawns: id, proto, map, x, y, z, rot x, rot y, rot z, ?, ?, scale x, y, z, ?, ?
"""
import math
import struct
import time

import tables

OBJECT_TYPE = 0x12
STORAGE_BOX = 9      # proto col 1: the bank

_PROTO = {r[0]: r for r in tables.load("staticobject_proto")[1]}
_DISPLAY = {r[0]: r for r in tables.load("staticobject_displayinfo")[1]}
_NAMES = {r[0]: r[-1] for r in tables.load("String_StaticObject_en")[1]}
_SPAWNS = [r for r in tables.load("staticobject_spawns")[1] if r[1] in _PROTO]


class StaticObject:
    def __init__(self, row):
        self.id, self.proto, self.map = row[0], row[1], row[2]
        self.pos = (row[3], row[4], row[5])
        self.rot = (row[6], row[7], row[8])
        self.scale = (row[11] or 1.0, row[12] or 1.0, row[13] or 1.0)
        p = _PROTO[self.proto]
        self.kind, self.display, self.datum = p[1], p[3], p[8]
        self.name = _NAMES.get(p[4], f"object {self.proto}")
        self.used_until = 0.0      # collected: comes back after a while
        self.respawn = max(p[16], 30)   # proto col 16: seconds before it comes back (minimum 30)

    def available(self):
        return time.monotonic() >= self.used_until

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
        d += struct.pack("<BII", 1, p[16], p[17])
        d += struct.pack("<IIB", 1, 0, 0)
        d += struct.pack("<3f", *self.scale)
        return d


_live = {}


def get(guid):
    return _live.get(guid & 0xffffffff)


def near(map_id, pos, radius):
    x0, _, z0 = pos
    r2 = radius * radius
    out = []
    for r in _SPAWNS:
        if r[2] == map_id and (r[3] - x0) ** 2 + (r[5] - z0) ** 2 <= r2:
            o = _live.get(r[0])
            if o is None:
                o = _live[r[0]] = StaticObject(r)
            if o.available():
                out.append(o)
    return out
