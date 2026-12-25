// stdio HLE: guest FILE* is a host FILE* except for bionic's __sF[0..2].
#include "hle.h"
#include <cstdio>
#include <algorithm>
#include <filesystem>
#ifdef _WIN32
#include <io.h>
#include <windows.h>
std::wstring win_widen(const std::string& s);
int win_crt_fd(int guest_fd);
#include <bcrypt.h>
static FILE* host_fopen(const std::string& p, const char* m) {
    if (p == "/dev/urandom" || p == "/dev/random") {   // a temp file full of random bytes
        FILE* t = tmpfile(); if (!t) return nullptr;
        static u8 buf[65536]; BCryptGenRandom(nullptr, buf, sizeof buf, BCRYPT_USE_SYSTEM_PREFERRED_RNG);
        fwrite(buf, 1, sizeof buf, t); rewind(t); return t;
    }
    if (p == "/dev/null") return fopen("NUL", m);
    std::string mm = m; if (mm.find('b') == std::string::npos) mm += 'b';   // never translate CRLF
    mm.erase(std::remove(mm.begin(), mm.end(), 'e'), mm.end());              // bionic O_CLOEXEC flag
    return _wfopen(win_widen(p).c_str(), win_widen(mm).c_str());
}
#define NULL_DEV "NUL"
#define fseeko_ _fseeki64
#define ftello_ _ftelli64
#else
#include <fcntl.h>
#include <sys/resource.h>
#include <unistd.h>
// The game keeps more and more files open as the hero changes map, and marks its sockets in fd_sets of 1024 places without
// checking the number: past 1024 it wrote over other data and crashed. So files take the numbers from 1024 up and leave
// the low ones to the sockets.
static FILE* host_fopen(const std::string& p, const char* m) {
    FILE* f = fopen(p.c_str(), m); if (!f) return nullptr;
    int fd = ::fcntl(fileno(f), F_DUPFD_CLOEXEC, GUEST_FD_SETSIZE); if (fd < 0) return f;
    FILE* high = fdopen(fd, m); if (!high) { ::close(fd); return f; }
    fclose(f); return high;
}
#define NULL_DEV "/dev/null"
#define fseeko_ fseeko
#define ftello_ ftello
#endif

static u8 g_sF[3 * 152];
static FILE* hf(u64 p) {
    if (!p) { static FILE* devnull = fopen(NULL_DEV, "r+"); return devnull; }
    u64 b = (u64)g_sF;
    if (p >= b && p < b + sizeof g_sF) { int i = (int)((p - b) / 152); return i == 0 ? stdin : i == 1 ? stdout : stderr; }
    return (FILE*)p;
}
static bool is_std(u64 p) { u64 b = (u64)g_sF; return p >= b && p < b + sizeof g_sF; }

static void hle_fopen(JitCtx& c) {
    const char* p = (const char*)c.x(0); const char* m = (const char*)c.x(1);
    std::string hp = map_path(p);
    if (strchr(m, 'w') || strchr(m, 'a')) { std::error_code ec; std::filesystem::create_directories(std::filesystem::path(hp).parent_path(), ec); }
    FILE* f = host_fopen(hp, m);
    if (!f) { errno_to_guest(c); vlogf("fopen(%s,%s) -> NULL", p, m); }
    else vlogf("fopen(%s,%s) -> %s", p, m, hp.c_str());
    c.ret((u64)f);
}
#ifdef _WIN32
static void hle_fdopen(JitCtx& c) { int crt = win_crt_fd((int)c.x(0)); c.ret(crt < 0 ? 0 : (u64)_fdopen(_dup(crt), (const char*)c.x(1))); }
#else
static void hle_fdopen(JitCtx& c) { c.ret((u64)fdopen((int)c.x(0), (const char*)c.x(1))); }
#endif

#define F1(name, expr) hle_reg(name, [](JitCtx& c) { FILE* f = hf(c.x(0)); (void)f; errno_from_guest(c); auto r = (expr); errno_to_guest(c); set_ret(c, r); })

static void out_fmt(JitCtx& c, FILE* f, const std::string& s) { if ((f == stdout || f == stderr) && !g_verbose) { c.ret(s.size()); return; } fwrite(s.data(), 1, s.size(), f); if (f == stdout || f == stderr) fflush(f); c.ret(s.size()); }

static void copy_out(char* dst, size_t n, const std::string& s) {
    if (!n) return;
    size_t k = std::min(n - 1, s.size()); memcpy(dst, s.data(), k); dst[k] = 0;
}

void hle_register_stdio() {
#ifdef _WIN32
    _setmaxstdio(8192);         // 512 otherwise: the game keeps many files open
#else
    rlimit rl;                  // often 1024 on Linux, 256 from the Mac's Finder
    if (getrlimit(RLIMIT_NOFILE, &rl) == 0 && rl.rlim_cur < 8192) { rl.rlim_cur = std::min<rlim_t>(8192, rl.rlim_max); setrlimit(RLIMIT_NOFILE, &rl); }
#endif
    hle_reg_data("__sF", (u64)g_sF);
    hle_reg("fopen", hle_fopen); hle_reg("fdopen", hle_fdopen);
    hle_reg("fclose", [](JitCtx& c) { if (is_std(c.x(0))) { c.ret(0); return; } c.ret((u64)(i64)fclose(hf(c.x(0)))); });
    F1("feof", feof(f)); F1("ferror", ferror(f)); hle_reg("clearerr", [](JitCtx& c) { clearerr(hf(c.x(0))); });
    F1("fflush", c.x(0) ? fflush(f) : fflush(nullptr)); F1("fgetc", fgetc(f)); F1("getc", getc(f)); F1("fileno", fileno(f));
    F1("ftell", (i64)ftello_(f)); F1("ftello", (i64)ftello_(f));
    hle_reg("fseek", [](JitCtx& c) { set_ret(c, fseeko_(hf(c.x(0)), (i64)c.x(1), (int)c.x(2))); });
    hle_reg("fseeko", [](JitCtx& c) { set_ret(c, fseeko_(hf(c.x(0)), (i64)c.x(1), (int)c.x(2))); });
    hle_reg("rewind", [](JitCtx& c) { rewind(hf(c.x(0))); });
    hle_reg("fread", [](JitCtx& c) { set_ret(c, fread((void*)c.x(0), c.x(1), c.x(2), hf(c.x(3)))); });
    hle_reg("fwrite", [](JitCtx& c) { set_ret(c, fwrite((void*)c.x(0), c.x(1), c.x(2), hf(c.x(3)))); });
    hle_reg("fgets", [](JitCtx& c) { set_ret(c, fgets((char*)c.x(0), (int)c.x(1), hf(c.x(2)))); });
    hle_reg("fputc", [](JitCtx& c) { set_ret(c, fputc((int)c.x(0), hf(c.x(1)))); });
    hle_reg("putc", [](JitCtx& c) { set_ret(c, putc((int)c.x(0), hf(c.x(1)))); });
    hle_reg("fputs", [](JitCtx& c) { set_ret(c, fputs((const char*)c.x(0), hf(c.x(1)))); });
    hle_reg("ungetc", [](JitCtx& c) { set_ret(c, ungetc((int)c.x(0), hf(c.x(1)))); });
    hle_reg("setvbuf", [](JitCtx& c) { c.ret(0); });
    hle_reg("putchar", [](JitCtx& c) { set_ret(c, putchar((int)c.x(0))); });
    hle_reg("puts", [](JitCtx& c) { vlogf("[puts] %s", (const char*)c.x(0)); c.ret(1); });
    hle_reg("perror", [](JitCtx& c) { logf("[perror] %s: %s", (const char*)c.x(0), strerror(c.t->guest_errno)); });

    // printf family
    hle_reg("printf", [](JitCtx& c) { RegVa va(c, 1); out_fmt(c, stdout, guest_format((const char*)c.x(0), va)); });
    hle_reg("fprintf", [](JitCtx& c) { RegVa va(c, 2); out_fmt(c, hf(c.x(0)), guest_format((const char*)c.x(1), va)); });
    hle_reg("vfprintf", [](JitCtx& c) { ListVa va(c.x(2)); out_fmt(c, hf(c.x(0)), guest_format((const char*)c.x(1), va)); });
    hle_reg("sprintf", [](JitCtx& c) { RegVa va(c, 2); auto s = guest_format((const char*)c.x(1), va); memcpy((void*)c.x(0), s.c_str(), s.size() + 1); c.ret(s.size()); });
    hle_reg("vsprintf", [](JitCtx& c) { ListVa va(c.x(2)); auto s = guest_format((const char*)c.x(1), va); memcpy((void*)c.x(0), s.c_str(), s.size() + 1); c.ret(s.size()); });
    hle_reg("snprintf", [](JitCtx& c) { RegVa va(c, 3); auto s = guest_format((const char*)c.x(2), va); copy_out((char*)c.x(0), c.x(1), s); c.ret(s.size()); });
    hle_reg("vsnprintf", [](JitCtx& c) { ListVa va(c.x(3)); auto s = guest_format((const char*)c.x(2), va); copy_out((char*)c.x(0), c.x(1), s); c.ret(s.size()); });
    hle_reg("vasprintf", [](JitCtx& c) { ListVa va(c.x(2)); auto s = guest_format((const char*)c.x(1), va); char* b = (char*)malloc(s.size() + 1); memcpy(b, s.c_str(), s.size() + 1); *(char**)c.x(0) = b; c.ret(s.size()); });
    hle_reg("sscanf", [](JitCtx& c) { RegVa va(c, 2); set_ret(c, guest_scan((const char*)c.x(0), (const char*)c.x(1), va)); });
    hle_reg("vsscanf", [](JitCtx& c) { ListVa va(c.x(2)); set_ret(c, guest_scan((const char*)c.x(0), (const char*)c.x(1), va)); });
    hle_reg("swprintf", [](JitCtx& c) {
        // narrow the format, format, widen back (ASCII-safe)
        const u32* wf = (const u32*)c.x(2); std::string f; for (; *wf; wf++) f += (char)(*wf < 128 ? *wf : '?');
        RegVa va(c, 3); auto s = guest_format(f.c_str(), va);
        u32* d = (u32*)c.x(0); size_t n = c.x(1);
        if (!n) { c.ret((u64)-1); return; }
        size_t k = std::min(n - 1, s.size()); for (size_t i = 0; i < k; i++) d[i] = (u8)s[i]; d[k] = 0;
        set_ret(c, s.size() < n ? (int)s.size() : -1);
    });
}
