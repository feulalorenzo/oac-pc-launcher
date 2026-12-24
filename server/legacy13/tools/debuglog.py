"""Captures the client's OutputDebugString messages (like DebugView) and saves them in logs/client_debug.log.

Uso:  python tools/debuglog.py
"""
import ctypes
import ctypes.wintypes as wt
import datetime
import os
import struct
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(HERE, "logs", "client_debug.log")

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.CreateEventW.restype = wt.HANDLE
k32.CreateEventW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.BOOL, wt.LPCWSTR]
k32.CreateFileMappingW.restype = wt.HANDLE
k32.CreateFileMappingW.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.DWORD, wt.LPCWSTR]
k32.MapViewOfFile.restype = ctypes.c_void_p
k32.MapViewOfFile.argtypes = [wt.HANDLE, wt.DWORD, wt.DWORD, wt.DWORD, ctypes.c_size_t]
k32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
k32.SetEvent.argtypes = [wt.HANDLE]
k32.OpenProcess.restype = wt.HANDLE
k32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]


def proc_name(pid, cache={}):
    if pid not in cache:
        name = "?"
        h = k32.OpenProcess(0x1000, False, pid)
        if h:
            buf = ctypes.create_unicode_buffer(512)
            n = wt.DWORD(512)
            if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
                name = os.path.basename(buf.value)
            k32.CloseHandle(h)
        cache[pid] = name
    return cache[pid]


def main():
    ready = k32.CreateEventW(None, False, False, "DBWIN_BUFFER_READY")
    data = k32.CreateEventW(None, False, False, "DBWIN_DATA_READY")
    mapping = k32.CreateFileMappingW(wt.HANDLE(-1), None, 4, 0, 4096, "DBWIN_BUFFER")
    view = k32.MapViewOfFile(mapping, 4, 0, 0, 4096)
    if not (ready and data and view):
        print("cannot open the DBWIN buffer (is DebugView open?)", ctypes.get_last_error())
        sys.exit(1)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    f = open(OUT, "a", encoding="utf-8")
    print("debug capture active ->", OUT, flush=True)
    k32.SetEvent(ready)
    while True:
        if k32.WaitForSingleObject(data, 1000) != 0:
            continue
        raw = ctypes.string_at(view, 4096)
        pid = struct.unpack_from("<I", raw)[0]
        msg = raw[4:].split(b"\0", 1)[0].decode("latin1").rstrip()
        k32.SetEvent(ready)
        if proc_name(pid).lower() != "orderandchaos.exe":
            continue
        line = f"[{datetime.datetime.now():%H:%M:%S.%f}] {msg}"
        f.write(line + "\n")
        f.flush()


if __name__ == "__main__":
    main()
