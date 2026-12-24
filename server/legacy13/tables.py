"""Reader of the client's tables (tables.bin = zip of .tbl files in FTABLE format).

FTABLE format (worked out from the files):
  0x00 "FTABLE\0\0", u32 0x100000, u32 rows, u32 columns, u32 offset of the id list (0x2c),
  u32 offset of the column types, u32 offset of the data, u32 row size, u32 file size;
  id list (one u32 per row); string of the types (one letter per column); fixed-size rows.
  Types: u = u32, i = s32, k = 4 bytes (u32), f = float, c = u8, h = u16,
  s = string: u32 absolute offset in the file + u16 length (UTF-8, in the area after the rows).
"""
import os
import struct
import zipfile

TABLES_BIN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tables.bin")
FMT = {"u": "I", "i": "i", "k": "I", "f": "f", "c": "B", "h": "H", "s": "IH"}

_zip = None


def raw(name):
    global _zip
    if _zip is None:
        _zip = zipfile.ZipFile(TABLES_BIN)
    return _zip.read(f"tables/{name}.tbl")


def parse(data):
    assert data[:6] == b"FTABLE", "not an FTABLE table"
    rows, cols, ids_off, types_off, data_off, row_size = struct.unpack_from("<6I", data, 12)
    types = data[types_off:types_off + cols].decode("ascii")
    fmt = "<" + "".join(FMT[t] for t in types)
    if struct.calcsize(fmt) != row_size:
        raise ValueError(f"types {types!r}: {struct.calcsize(fmt)} bytes instead of {row_size}")
    out = []
    for r in range(rows):
        vals = iter(struct.unpack_from(fmt, data, data_off + r * row_size))
        row = []
        for t in types:
            v = next(vals)
            if t == "s":
                n = next(vals)
                v = data[v:v + n].decode("utf-8", "replace")
            row.append(v)
        out.append(row)
    return types, out, data_off + rows * row_size


def load(name):
    """Returns (types, rows) of the table."""
    types, rows, _ = parse(raw(name))
    return types, rows
