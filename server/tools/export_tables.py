#!/usr/bin/env python3
"""Takes the game tables (20 MB) out of your own OBB (2 GB): on a server without the game they are all it needs.

  python3 tools/export_tables.py [tables.bin]      where to write it (server/tables.bin)

The OBB is the one tables.py finds, or $OAC_OBB.

tables.bin is a game file: keep it on your computers, do not publish it.
"""
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "tables.bin")
    sys.path.insert(0, HERE)
    import tables
    if tables.find_obb() is None:
        sys.exit("game OBB not found: set OAC_OBB")
    data = tables.read_tables()
    with open(out, "wb") as f:
        f.write(data)
    print(f"{out}: {len(data) // 1000000} MB")


if __name__ == "__main__":
    main()
