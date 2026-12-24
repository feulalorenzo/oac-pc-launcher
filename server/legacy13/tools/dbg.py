"""Small debugger for development: attaches to OrderAndChaos.exe and logs
- when the client goes through chosen addresses (breakpoints, addresses as in the exe file, base 0x140000000)
- the C++ exceptions thrown (__cxa_throw) with the address of the code that throws them.

Usage:  python tools/dbg.py 1400e1f90 1400e20d2 ...
      an argument "address:register+offset:bytes" also reads the memory at [register+offset]
      (e.g. 1400f0270:rdx+30:2 = opcode of the packet dispatched); a final "q" = do not print the registers
Writes to logs/dbg.log. It detaches by itself when the game closes.
"""
import ctypes
import ctypes.wintypes as wt
import datetime
import os
import struct
import subprocess
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(HERE, "logs", "dbg.log")
IMAGE = 0x140000000
CXA_THROW = 0x140ab61d0

k32 = ctypes.WinDLL("kernel32", use_last_error=True)

EXCEPTION_DEBUG_EVENT, CREATE_PROCESS_DEBUG_EVENT, EXIT_PROCESS_DEBUG_EVENT = 1, 3, 5
LOAD_DLL_DEBUG_EVENT = 6
DBG_CONTINUE, DBG_EXCEPTION_NOT_HANDLED = 0x00010002, 0x80010001
EXC_BREAKPOINT, EXC_SINGLE_STEP = 0x80000003, 0x80000004
CONTEXT_FULL = 0x10000B


class EXCEPTION_RECORD(ctypes.Structure):
    _fields_ = [("ExceptionCode", wt.DWORD), ("ExceptionFlags", wt.DWORD), ("ExceptionRecord", ctypes.c_void_p),
                ("ExceptionAddress", ctypes.c_void_p), ("NumberParameters", wt.DWORD),
                ("ExceptionInformation", ctypes.c_uint64 * 15)]


class EXCEPTION_DEBUG_INFO(ctypes.Structure):
    _fields_ = [("ExceptionRecord", EXCEPTION_RECORD), ("dwFirstChance", wt.DWORD)]


class CREATE_PROCESS_DEBUG_INFO(ctypes.Structure):
    _fields_ = [("hFile", wt.HANDLE), ("hProcess", wt.HANDLE), ("hThread", wt.HANDLE),
                ("lpBaseOfImage", ctypes.c_void_p), ("dwDebugInfoFileOffset", wt.DWORD),
                ("nDebugInfoSize", wt.DWORD), ("lpThreadLocalBase", ctypes.c_void_p),
                ("lpStartAddress", ctypes.c_void_p), ("lpImageName", ctypes.c_void_p), ("fUnicode", wt.WORD)]


class LOAD_DLL_DEBUG_INFO(ctypes.Structure):
    _fields_ = [("hFile", wt.HANDLE), ("lpBaseOfDll", ctypes.c_void_p), ("dwDebugInfoFileOffset", wt.DWORD),
                ("nDebugInfoSize", wt.DWORD), ("lpImageName", ctypes.c_void_p), ("fUnicode", wt.WORD)]


class U(ctypes.Union):
    _fields_ = [("Exception", EXCEPTION_DEBUG_INFO), ("CreateProcessInfo", CREATE_PROCESS_DEBUG_INFO),
                ("LoadDll", LOAD_DLL_DEBUG_INFO), ("raw", ctypes.c_byte * 160)]


class DEBUG_EVENT(ctypes.Structure):
    _fields_ = [("dwDebugEventCode", wt.DWORD), ("dwProcessId", wt.DWORD), ("dwThreadId", wt.DWORD), ("u", U)]


# CONTEXT x64 (1232 bytes, aligned to 16)
class CONTEXT(ctypes.Structure):
    _pack_ = 16
    _fields_ = [("P1Home", ctypes.c_uint64 * 6), ("ContextFlags", wt.DWORD), ("MxCsr", wt.DWORD),
                ("SegCs", wt.WORD), ("SegDs", wt.WORD), ("SegEs", wt.WORD), ("SegFs", wt.WORD), ("SegGs", wt.WORD),
                ("SegSs", wt.WORD), ("EFlags", wt.DWORD), ("Dr", ctypes.c_uint64 * 6),
                ("Rax", ctypes.c_uint64), ("Rcx", ctypes.c_uint64), ("Rdx", ctypes.c_uint64), ("Rbx", ctypes.c_uint64),
                ("Rsp", ctypes.c_uint64), ("Rbp", ctypes.c_uint64), ("Rsi", ctypes.c_uint64), ("Rdi", ctypes.c_uint64),
                ("R8", ctypes.c_uint64), ("R9", ctypes.c_uint64), ("R10", ctypes.c_uint64), ("R11", ctypes.c_uint64),
                ("R12", ctypes.c_uint64), ("R13", ctypes.c_uint64), ("R14", ctypes.c_uint64), ("R15", ctypes.c_uint64),
                ("Rip", ctypes.c_uint64), ("rest", ctypes.c_byte * (1232 - 256))]


MAX_HITS = int(os.environ.get("DBG_MAX_HITS", "30"))


def log(msg):
    line = f"[{datetime.datetime.now():%H:%M:%S.%f}] {msg}"
    print(line, flush=True)
    with open(OUT, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def find_pid():
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq OrderAndChaos.exe", "/FO", "CSV", "/NH"],
                         capture_output=True, text=True).stdout
    for line in out.splitlines():
        parts = line.strip('"').split('","')
        if len(parts) > 1 and parts[0].lower() == "orderandchaos.exe":
            return int(parts[1])
    return None


class Dbg:
    def __init__(self, pid, addrs, peeks=None):
        self.pid, self.want = pid, addrs
        self.peeks = peeks or {}
        self.hproc = None
        self.base = None
        self.bps = {}       # real address -> original byte
        self.restore = {}   # thread -> address to put back after the single step
        self.threads = {}

    def rd(self, addr, n):
        buf = ctypes.create_string_buffer(n)
        got = ctypes.c_size_t()
        if not k32.ReadProcessMemory(self.hproc, ctypes.c_void_p(addr), buf, n, ctypes.byref(got)):
            return None
        return buf.raw[:got.value]

    def wr(self, addr, data):
        old = wt.DWORD()
        k32.VirtualProtectEx(self.hproc, ctypes.c_void_p(addr), len(data), 0x40, ctypes.byref(old))
        k32.WriteProcessMemory(self.hproc, ctypes.c_void_p(addr), data, len(data), None)
        k32.VirtualProtectEx(self.hproc, ctypes.c_void_p(addr), len(data), old.value, ctypes.byref(old))
        k32.FlushInstructionCache(self.hproc, ctypes.c_void_p(addr), len(data))

    def q(self, addr):
        b = self.rd(addr, 8)
        return struct.unpack("<Q", b)[0] if b and len(b) == 8 else 0

    def dump_tree(self, hdr):
        """std::map (libstdc++): header at hdr, root at hdr+8; node: left +0x10, right +0x18, key int +0x20."""
        keys, stack, seen = [], [self.q(hdr + 8)], set()
        while stack and len(keys) < 5000:
            n = stack.pop()
            if not n or n in seen or n == hdr:
                continue
            seen.add(n)
            k = self.rd(n + 0x20, 4)
            if k:
                keys.append(struct.unpack("<i", k)[0])
            stack += [self.q(n + 0x10), self.q(n + 0x18)]
        log(f"tree at {hdr:x}: {len(keys)} keys: {sorted(keys)}")

    def real(self, a):
        return a - IMAGE + self.base

    def rel(self, a):
        return a - self.base + IMAGE if self.base and self.base <= a < self.base + 0x2000000 else a

    def set_bp(self, a):
        orig = self.rd(a, 1)
        if orig is None:
            log(f"cannot read {a:x}")
            return
        self.bps[a] = orig
        self.wr(a, b"\xcc")

    def ctx(self, tid):
        h = self.threads.get(tid) or k32.OpenThread(0x1FFFFF, False, tid)
        self.threads[tid] = h
        buf = ctypes.create_string_buffer(ctypes.sizeof(CONTEXT) + 16)
        c = CONTEXT.from_address((ctypes.addressof(buf) + 15) & ~15)
        c._buf = buf  # keeps the aligned buffer alive
        c.ContextFlags = CONTEXT_FULL
        k32.GetThreadContext(h, ctypes.byref(c))
        return h, c

    def run(self):
        self.hits = {}
        k32.DebugSetProcessKillOnExit.argtypes = [wt.BOOL]
        if not k32.DebugActiveProcess(self.pid):
            log(f"DebugActiveProcess failed: {ctypes.get_last_error()}")
            return
        k32.DebugSetProcessKillOnExit(False)
        log(f"attached to pid {self.pid}")
        ev = DEBUG_EVENT()
        while True:
            if not k32.WaitForDebugEvent(ctypes.byref(ev), 1000):
                continue
            cont = DBG_CONTINUE
            code = ev.dwDebugEventCode
            if code == CREATE_PROCESS_DEBUG_EVENT:
                ci = ev.u.CreateProcessInfo
                self.hproc = ci.hProcess
                self.base = ci.lpBaseOfImage
                self.threads[ev.dwThreadId] = ci.hThread
                log(f"image base {self.base:x}")
                for a in self.want + [CXA_THROW]:
                    self.set_bp(self.real(a))
            elif code == EXIT_PROCESS_DEBUG_EVENT:
                log("the game has closed")
                break
            elif code == EXCEPTION_DEBUG_EVENT:
                er = ev.u.Exception.ExceptionRecord
                addr = er.ExceptionAddress or 0
                if er.ExceptionCode == EXC_BREAKPOINT and addr in self.bps:
                    h, c = self.ctx(ev.dwThreadId)
                    a = self.rel(addr)
                    if a == CXA_THROW:
                        ret = struct.unpack("<Q", self.rd(c.Rsp, 8))[0]
                        log(f"C++ EXCEPTION thrown by {self.rel(ret):x}")
                    else:
                        extra = ""
                        if a in self.peeks and self.peeks[a][2] == "stack":
                            raw = self.rd(c.Rsp, 0x400) or b""
                            rets = [self.rel(v) for (v,) in struct.iter_unpack("<Q", raw[:len(raw) // 8 * 8])
                                    if self.base <= v < self.base + 0xb00000]
                            log(f"passed through {a:x}  chain: " + " ".join(f"{r:x}" for r in rets[:24]))
                        elif a in self.peeks and self.peeks[a][2] == "tree":
                            reg, off, _, _ = self.peeks[a]
                            self.dump_tree(getattr(c, reg.capitalize()) + off)
                        elif a in self.peeks:
                            reg, off, n, derefs = self.peeks[a]
                            p = getattr(c, reg.capitalize()) + off
                            for d2 in derefs:
                                p = struct.unpack("<Q", self.rd(p, 8) or bytes(8))[0] + d2
                            data = self.rd(p, n) or b""
                            extra = f"  [{reg}+{off:x}]={data[::-1].hex() if n <= 8 else data.hex(' ')}"
                            log(f"passed through {a:x}{extra}")
                        else:
                            log(f"passed through {a:x}  rax={c.Rax:x} rbx={c.Rbx:x} rcx={c.Rcx:x} rdx={c.Rdx:x} rsi={c.Rsi:x} rdi={c.Rdi:x} r8={c.R8:x} r9={c.R9:x}")
                    self.wr(addr, self.bps[addr])
                    c.Rip = addr
                    self.hits[addr] = self.hits.get(addr, 0) + 1
                    if self.hits[addr] >= MAX_HITS:   # called too often: do not arm it again
                        log(f"{a:x}: {MAX_HITS} passes, breakpoint removed")
                        del self.bps[addr]
                    else:
                        c.EFlags |= 0x100
                        self.restore[ev.dwThreadId] = addr
                    k32.SetThreadContext(h, ctypes.byref(c))
                elif er.ExceptionCode == EXC_SINGLE_STEP and ev.dwThreadId in self.restore:
                    a = self.restore.pop(ev.dwThreadId)
                    self.wr(a, b"\xcc")
                elif er.ExceptionCode == EXC_BREAKPOINT:
                    pass  # initial breakpoint of the attach
                else:
                    if er.ExceptionCode not in (0x406D1388,):
                        log(f"exception {er.ExceptionCode:08x} at {self.rel(addr):x} "
                            f"(first chance={ev.u.Exception.dwFirstChance})")
                    cont = DBG_EXCEPTION_NOT_HANDLED
            k32.ContinueDebugEvent(ev.dwProcessId, ev.dwThreadId, cont)
        k32.DebugActiveProcessStop(self.pid)


if __name__ == "__main__":
    pid = find_pid()
    if not pid:
        print("OrderAndChaos.exe is not running")
        sys.exit(1)
    addrs, peeks = [], {}
    for arg in sys.argv[1:]:
        parts = arg.split(":")
        a = int(parts[0], 16)
        addrs.append(a)
        if len(parts) == 3:
            # reg+off or reg+off>off2 (reads a pointer at reg+off and then off2 from there)
            chain = parts[1].split(">")
            reg, off = (chain[0].split("+") + ["0"])[:2]
            derefs = [int(x, 16) for x in chain[1:]]
            peeks[a] = (reg, int(off, 16), parts[2] if parts[2] in ("tree", "stack") else int(parts[2]), derefs)
    Dbg(pid, addrs, peeks).run()
