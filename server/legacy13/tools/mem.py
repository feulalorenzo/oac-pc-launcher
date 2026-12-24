"""Reads the client's memory without stopping it.
Usage: python mem.py EXPR [n]   EXPR: address as in the exe file (base 0x140000000), with
  [x] = read pointer, +off; e.g. "[[0x140af8280]+0x260]+0x218"  n = bytes to show (default 64)"""
import ctypes, ctypes.wintypes as W, sys, re, struct
k = ctypes.WinDLL("kernel32", use_last_error=True)
ps = ctypes.WinDLL("psapi")
IMAGE = 0x140000000
def find_pid():
    import subprocess
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq OrderAndChaos.exe", "/FO", "CSV", "/NH"], capture_output=True, text=True).stdout
    return int(out.split(",")[1].strip('"'))
pid = find_pid()
h = k.OpenProcess(0x0410, False, pid)
mods = (W.HMODULE * 1)(); need = W.DWORD()
ps.EnumProcessModulesEx(h, mods, ctypes.sizeof(mods), ctypes.byref(need), 3)
base = mods[0] or IMAGE
def rd(a, n):
    b = ctypes.create_string_buffer(n); got = ctypes.c_size_t()
    if not k.ReadProcessMemory(h, ctypes.c_void_p(a), b, n, ctypes.byref(got)): raise OSError(f"reading {a:x} failed")
    return b.raw
def q(a): return struct.unpack("<Q", rd(a, 8))[0]
def ev(e):
    e = e.strip()
    while True:
        m = re.search(r"\[([^\[\]]+)\]", e)
        if not m: break
        e = e[:m.start()] + hex(q(ev(m.group(1)))) + e[m.end():]
    v = 0
    for t in re.findall(r"[+-]?\s*0x[0-9a-fA-F]+|[+-]?\s*\d+", e):
        x = int(t.replace(" ", ""), 0)
        if IMAGE <= abs(x) < IMAGE + 0x2000000: x = x - IMAGE + base
        v += x
    return v
if __name__ == "__main__":
    a = ev(sys.argv[1]); n = int(sys.argv[2]) if len(sys.argv) > 2 else 64
    d = rd(a, n)
    print(f"{a:x}:")
    for i in range(0, n, 16):
        print(f"  +{i:03x} " + " ".join(f"{c:02x}" for c in d[i:i+16]))
