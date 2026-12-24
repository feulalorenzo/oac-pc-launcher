"""Lists the units the client knows (map guid -> object in [0x140af8130]+0x20) with their position.
Usage: python units.py [guid_hex ...]   (with guids it also prints the state of the movement object +0x5d0)"""
import struct, sys
sys.argv, args = sys.argv[:1], sys.argv[1:]
import mem
mgr = mem.q(mem.ev("0x140af8130"))
def walk(n, out):
    if n == 0 or n == mgr + 0x20 or len(out) > 5000: return
    k, v = mem.q(n + 0x20), mem.q(n + 0x28)
    out.append((k, v)); walk(mem.q(n + 0x10), out); walk(mem.q(n + 0x18), out)
out = []; walk(mem.q(mgr + 0x28), out)
f = lambda a, n=1: struct.unpack(f"<{n}f", mem.rd(a, 4 * n))
for k, v in sorted(out):
    if args and f"{k:x}" not in args: continue
    print(f"{k:x}  pos {f(v + 0x100, 3)}")
    if args:
        m = mem.q(v + 0x5d0)
        print(f"  mover {m:x}  n={struct.unpack('<ii', mem.rd(m + 8, 8))}  dest {f(m + 0x1a0, 3)} "
              f"moving={mem.rd(m + 0x19c, 1)[0]} mode={struct.unpack('<i', mem.rd(m + 0x1ac, 4))[0]}")
        print(f"  points {f(m + 0x10, 6)}")
