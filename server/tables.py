"""Game tables read straight from the client's OBB (no game files in the repo).

main.*.obb is a zip with tables.bin, itself a zip of .tbl files (LZMA) whose local headers
have the signature "GBMP" instead of "PK\\3\\4". Each .tbl is in FTABLE format:
  0x00 "FTABLE\\0\\0", u32 0x100000, u32 rows, u32 columns, u32 offset of the id list, u32 offset of the types,
  u32 offset of the data, u32 row size, u32 file size; types: one letter per column
  (u = u32, i = s32, k = u32, f = float, c = u8, h = u16, s = string: u32 offset + u16 length).

The OBB is searched in $OAC_OBB, then tables.bin alone next to this file (a server without the game,
tools/export_tables.py), then in ../gamedata/ (package) and ../build/linux/gamedata/ (development).
"""
import glob
import io
import os
import struct
import zipfile

from common import HERE

FMT = {"u": "I", "i": "i", "k": "I", "f": "f", "c": "B", "h": "H", "s": "IH"}
_zip = None
_cache = {}


def find_obb():
    if os.environ.get("OAC_OBB"):
        return os.environ["OAC_OBB"]
    if os.path.exists(os.path.join(HERE, "tables.bin")):
        return os.path.join(HERE, "tables.bin")
    for d in ("../gamedata", "../build/linux/gamedata", "../build/windows/gamedata", "../.."):
        for pat in ("main.obb", "main.*.obb", "*.obb"):
            hits = sorted(glob.glob(os.path.join(HERE, d, pat)))
            if hits:
                return hits[0]
    return None


def read_tables():
    """tables.bin as it is in the OBB."""
    obb = find_obb()
    if obb is None:
        raise FileNotFoundError("game OBB not found (set OAC_OBB)")
    if obb.endswith("tables.bin"):
        with open(obb, "rb") as f:
            return f.read()
    with zipfile.ZipFile(obb) as z:
        return z.read("tables.bin")


def _tables_zip():
    global _zip
    if _zip is None:
        _zip = zipfile.ZipFile(io.BytesIO(read_tables().replace(b"GBMP", b"PK\x03\x04")))
    return _zip


def parse(data):
    assert data[:6] == b"FTABLE", "not an FTABLE table"
    rows, cols, ids_off, types_off, data_off, row_size = struct.unpack_from("<6I", data, 12)
    types = data[types_off:types_off + cols].decode("ascii")
    out = []
    for r in range(rows):
        o = data_off + r * row_size
        row = []
        for t in types:
            if t == "s":
                off, n = struct.unpack_from("<IH", data, o)
                row.append(data[off:off + n].decode("utf-8", "replace"))
                o += 6
            else:
                v = struct.unpack_from("<" + FMT[t], data, o)[0]
                row.append(v)
                o += struct.calcsize(FMT[t])
        out.append(row)
    return types, out


def load(name):
    """(types, rows) of the table tables/<name>.tbl."""
    if name not in _cache:
        _cache[name] = parse(_tables_zip().read(f"tables/{name}.tbl"))
    return _cache[name]


def available():
    try:
        _tables_zip()
        return True
    except (OSError, KeyError, zipfile.BadZipFile):
        return False
