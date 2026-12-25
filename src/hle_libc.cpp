// bionic libc HLE (files and sockets: Linux here, Windows in hle_win.cpp, macOS in hle_mac.cpp)
#include "hle.h"
#include "elf_loader.h"
#include "mem.h"
#include <algorithm>
#include <atomic>
#include <cerrno>
#include <chrono>
#include <cmath>
#include <csetjmp>
#include <cstdio>
#include <cstdlib>
#include <ctime>
#include <cwchar>
#include <cwctype>
#include <filesystem>
#include <mutex>
#include <thread>
#ifdef __linux__
#include <dirent.h>
#include <fcntl.h>
#include <netdb.h>
#include <arpa/inet.h>
#include <netinet/in.h>
#include <poll.h>
#include <pwd.h>
#include <sys/epoll.h>
#include <sys/eventfd.h>
#include <sys/select.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/statfs.h>
#include <sys/time.h>
#include <sys/times.h>
#include <sys/uio.h>
#include <sys/ioctl.h>
#include <sys/utsname.h>
#include <unistd.h>
#elif defined(_WIN32)
#include <process.h>
#else
#include <unistd.h>
#endif

namespace fs = std::filesystem;

// ---------------------------------------------------------------- registry
static std::unordered_map<std::string, HleFn>& funcs() { static std::unordered_map<std::string, HleFn> m; return m; }
static std::unordered_map<std::string, u64>& datas() { static std::unordered_map<std::string, u64> m; return m; }
void hle_reg(const std::string& n, HleFn f) { funcs()[n] = std::move(f); }
void hle_reg_data(const std::string& n, u64 a) { datas()[n] = a; }

u64 hle_resolve(const std::string& full, bool is_func) {
    std::string n = full.substr(0, full.find('@'));
    auto d = datas().find(n);
    if (d != datas().end()) return d->second;
    auto f = funcs().find(n);
    if (f != funcs().end()) return hle_make_stub(n, f->second);
    if (!is_func) logf("hle: unresolved DATA import %s", n.c_str());
    return hle_make_stub(n, [n](JitCtx& c) {
        static std::atomic<int> cnt{0};
        if (cnt++ < 50) logf("hle: UNIMPLEMENTED %s (lr=%llx)", n.c_str(), (unsigned long long)c.x(30));
        c.ret(0);
    });
}
void hle_dump_stats() {
    std::vector<HleEntry*> v;
    for (auto& e : g_hle) if (e.calls) v.push_back(&e);
    std::sort(v.begin(), v.end(), [](auto a, auto b) { return a->calls > b->calls; });
    static size_t lim = getenv("OAC_STATS_ALL") ? 100000 : 40;
    for (size_t i = 0; i < v.size() && i < lim; i++) logf("  %10llu %s", (unsigned long long)v[i]->calls, v[i]->name.c_str());
}

// ---------------------------------------------------------------- paths
std::string g_root_dir, g_obb_path, g_apk_path;
void paths_init(const std::string& root, const std::string& obb) { g_root_dir = root; g_obb_path = obb; g_apk_path = root + "/base.apk"; }

std::string map_path(const char* gp) {
    if (!gp) return {};
    std::string p = gp;
    auto starts = [&](const char* pre) { return p.rfind(pre, 0) == 0; };
    if (p.size() > 4 && p.compare(p.size() - 4, 4, ".obb") == 0 && !g_obb_path.empty() && p.find("/main.") != std::string::npos) return g_obb_path;
    if (p.size() > 4 && p.compare(p.size() - 4, 4, ".apk") == 0 && !g_apk_path.empty()) return g_apk_path;
    if (starts("/data/app/") && p.find("/lib/") != std::string::npos) return g_root_dir + "/lib/" + p.substr(p.rfind('/') + 1);
    if (starts("/sdcard") || starts("/storage") || starts("/mnt/sdcard") || starts("/data") || starts("/mnt"))
        return g_root_dir + p;
    if (starts("/proc") || starts("/dev") || starts("/system") || starts("/sys")) return p;
    if (!p.empty() && p[0] == '/') return g_root_dir + p;
    return p;   // relative
}

int* guest_errno_ptr() { return &cur_thread()->guest_errno; }

// ---------------------------------------------------------------- helpers
static void set_errno(JitCtx& c, int e) { c.t->guest_errno = e; }

#ifdef __linux__
struct BionicStat {
    u64 st_dev, st_ino; u32 st_mode, st_nlink, st_uid, st_gid; u64 st_rdev, pad1; i64 st_size; i32 st_blksize, pad2; i64 st_blocks;
    i64 at_s, at_ns, mt_s, mt_ns, ct_s, ct_ns; u32 u4, u5;
};
static_assert(sizeof(BionicStat) == 128);
static void to_bionic_stat(const struct stat& s, BionicStat* b) {
    memset(b, 0, sizeof *b);
    b->st_dev = s.st_dev; b->st_ino = s.st_ino; b->st_mode = s.st_mode; b->st_nlink = s.st_nlink;
    b->st_uid = s.st_uid; b->st_gid = s.st_gid; b->st_rdev = s.st_rdev; b->st_size = s.st_size;
    b->st_blksize = s.st_blksize; b->st_blocks = s.st_blocks;
    b->at_s = s.st_atim.tv_sec; b->at_ns = s.st_atim.tv_nsec; b->mt_s = s.st_mtim.tv_sec; b->mt_ns = s.st_mtim.tv_nsec;
    b->ct_s = s.st_ctim.tv_sec; b->ct_ns = s.st_ctim.tv_nsec;
}
static int conv_open_flags(int f) {
    int r = f & 3;
    if (f & 0100) r |= O_CREAT; if (f & 0200) r |= O_EXCL; if (f & 01000) r |= O_TRUNC; if (f & 02000) r |= O_APPEND;
    if (f & 04000) r |= O_NONBLOCK; if (f & 040000) r |= O_DIRECTORY; if (f & 02000000) r |= O_CLOEXEC;
    return r;
}
#endif

// long double (IEEE binary128) <-> double
std::array<u64,2> abi_dbl_to_quad(double d);
static std::array<u64,2> dbl_to_quad(double d) { return abi_dbl_to_quad(d); }
std::array<u64,2> abi_dbl_to_quad(double d) {
    u64 b; memcpy(&b, &d, 8);
    u64 sign = b >> 63; i64 exp = (b >> 52) & 0x7ff; u64 man = b & ((1ull << 52) - 1);
    u64 hi, lo;
    if (exp == 0 && man == 0) { hi = sign << 63; lo = 0; }
    else if (exp == 0x7ff) { hi = (sign << 63) | (0x7fffull << 48) | (man >> 4); lo = man << 60; }
    else {
        if (exp == 0) { // subnormal: normalise
            int sh = 0; while (!(man & (1ull << 52))) { man <<= 1; sh++; }
            man &= (1ull << 52) - 1; exp = 1 - sh;
        }
        i64 qe = exp - 1023 + 16383;
        hi = (sign << 63) | ((u64)qe << 48) | (man >> 4); lo = man << 60;
    }
    return {lo, hi};
}
static double quad_to_dbl(u64 lo, u64 hi) {
    u64 sign = hi >> 63; i64 exp = (hi >> 48) & 0x7fff; u64 man = ((hi & ((1ull << 48) - 1)) << 4) | (lo >> 60);
    u64 b;
    if (exp == 0) b = sign << 63;
    else if (exp == 0x7fff) b = (sign << 63) | (0x7ffull << 52) | man;
    else {
        i64 de = exp - 16383 + 1023;
        if (de >= 0x7ff) b = (sign << 63) | (0x7ffull << 52);
        else if (de <= 0) b = sign << 63;
        else b = (sign << 63) | ((u64)de << 52) | man;
    }
    double d; memcpy(&d, &b, 8); return d;
}

// guest jmp_buf layout (ours): x19..x30 (12), sp, d8..d15 (8)
static void hle_setjmp(JitCtx& c) {
    u64* b = (u64*)c.x(0);
    for (int i = 0; i < 12; i++) b[i] = c.x(19 + i);
    b[12] = c.sp();
    for (int i = 0; i < 8; i++) b[13 + i] = c.vec(8 + i)[0];
    c.ret(0);
}
static void hle_longjmp(JitCtx& c) {
    u64* b = (u64*)c.x(0); u64 v = c.x(1);
    for (int i = 0; i < 12; i++) c.set_x(19 + i, b[i]);   // restores x30 -> stub RET goes there
    c.set_sp(b[12]);
    for (int i = 0; i < 8; i++) c.set_vec(8 + i, {b[13 + i], 0});
    c.ret(v ? (u32)v : 1);
}

// ---------------------------------------------------------------- dirs
struct GDir { std::vector<std::pair<std::string, u8>> ents; size_t idx = 0; u8 dent[280]; };
static GDir* my_opendir(const char* p) {
    std::error_code ec;
    std::string hp = map_path(p);
    if (!fs::is_directory(hp, ec)) { errno = ENOENT; return nullptr; }
    auto* d = new GDir();
    d->ents.push_back({".", 4}); d->ents.push_back({"..", 4});
    for (auto& e : fs::directory_iterator(hp, ec)) d->ents.push_back({e.path().filename().string(), (u8)(e.is_directory() ? 4 : 8)});
    return d;
}
static void* my_readdir(GDir* d) {
    if (!d || d->idx >= d->ents.size()) return nullptr;
    auto& e = d->ents[d->idx++];
    memset(d->dent, 0, sizeof d->dent);
    *(u64*)d->dent = d->idx; *(i64*)(d->dent + 8) = d->idx; *(u16*)(d->dent + 16) = 280; d->dent[18] = e.second;
    strncpy((char*)d->dent + 19, e.first.c_str(), 255);
    return d->dent;
}
static int my_closedir(GDir* d) { delete d; return 0; }

// ---------------------------------------------------------------- sockets
// gamedata/hosts.txt: "<hostname-or-*suffix> <ip-or-hostname>" per line, redirects the game's servers
const char* hle_host_redirect(const char* n);
static const char* host_redirect(const char* n) { return hle_host_redirect(n); }
//   "port <from> <to>" lines remap the port of connections to a redirect target (e.g. 443 -> 8443,
//   so the private server needs no root to listen)
static std::vector<std::pair<std::string, std::string>> g_host_map;
static std::vector<std::pair<u16, u16>> g_port_map;
static std::vector<u32> g_redirect_ips;  // network order
static std::vector<std::pair<u32, u32>> g_fake_ips;  // (address shown to the game, real address)
std::string g_default_hosts;   // used when gamedata/hosts.txt is missing (set by local_server.cpp)
static void load_hosts() {
    static std::once_flag once;
    std::call_once(once, [] {
        std::string text, src = "hosts.txt";
        if (FILE* f = fopen((g_root_dir + "/hosts.txt").c_str(), "r")) {
            char buf[4096]; size_t n; while ((n = fread(buf, 1, sizeof buf, f)) > 0) text.append(buf, n); fclose(f);
        } else if (!g_default_hosts.empty()) { text = g_default_hosts; src = "built-in hosts (local or remote server)"; }
        else return;
        char a[256], b[256];
        size_t pos = 0;
        while (pos < text.size()) {
            size_t e = text.find('\n', pos); if (e == std::string::npos) e = text.size();
            std::string ln = text.substr(pos, e - pos); pos = e + 1;
            const char* line = ln.c_str();
            if (line[0] == '#' || sscanf(line, "%255s %255s", a, b) != 2) continue;
            unsigned pf, pt;
            if (!strcmp(a, "port")) { if (sscanf(line, "port %u %u", &pf, &pt) == 2) g_port_map.emplace_back((u16)pf, (u16)pt); continue; }
            unsigned o[4]; char tail;
            if (sscanf(b, "%u.%u.%u.%u%c", &o[0], &o[1], &o[2], &o[3], &tail) == 4) {
                u32 real = o[0] | o[1] << 8 | o[2] << 16 | o[3] << 24;  // network order on a little-endian host
                if (!o[0] || !o[1] || !o[2] || !o[3]) {
                    // The game's curl copies a resolved address only if strlen() of its 4 raw bytes is >= 4,
                    // so an address with a 0 byte (127.0.0.1, 10.0.0.5...) is silently dropped. Hand the
                    // game 198.18.1.N instead and turn it back into the real address in connect().
                    u32 n = 1;
                    for (auto& f : g_fake_ips) if (f.second == real) n = 0;
                    if (n) { n = (u32)g_fake_ips.size() + 1; u32 fake = 198 | 18 << 8 | 1 << 16 | n << 24; g_fake_ips.emplace_back(fake, real); }
                    for (auto& f : g_fake_ips) if (f.second == real) { snprintf(b, sizeof b, "198.18.1.%u", f.first >> 24); g_redirect_ips.push_back(f.first); }
                }
                g_redirect_ips.push_back(real);
            }
            g_host_map.emplace_back(a, b);
        }
        logf("%s: %zu redirects, %zu port remaps", src.c_str(), g_host_map.size(), g_port_map.size());
    });
}
// rewrites the address/port (network order) a connect() really goes to
void hle_connect_redirect(u32* ip_net, u16* port_net) {
    load_hosts();
    if (std::find(g_redirect_ips.begin(), g_redirect_ips.end(), *ip_net) == g_redirect_ips.end()) return;
    for (auto& f : g_fake_ips) if (f.first == *ip_net) { *ip_net = f.second; break; }
    auto sw = [](u16 v) { return (u16)(v >> 8 | v << 8); };
    for (auto& [a, b] : g_port_map) if (a == sw(*port_net)) { *port_net = sw(b); break; }
}
const char* hle_host_redirect(const char* n) {
    load_hosts();
    auto& map = g_host_map;
    if (!n) return n;
    std::string h = n;
    for (auto& [k, v] : map) {
        bool m = k == h || (k[0] == '*' && h.size() >= k.size() - 1 && h.compare(h.size() - (k.size() - 1), k.size() - 1, k, 1) == 0);
        if (m) { logf("redirect %s -> %s", n, v.c_str()); return v.c_str(); }
    }
    return n;
}
#ifdef __linux__
struct BionicAddrinfo { i32 flags, family, socktype, protocol; u32 addrlen; u32 pad; char* canonname; sockaddr* addr; BionicAddrinfo* next; };
static void hle_getaddrinfo(JitCtx& c) {
    const char* node = (const char*)c.x(0); const char* svc = (const char*)c.x(1);
    auto* gh = (BionicAddrinfo*)c.x(2); auto** res = (BionicAddrinfo**)c.x(3);
    addrinfo hints{}, *hr = nullptr;
    if (gh) { hints.ai_flags = gh->flags & 0xff; hints.ai_family = gh->family; hints.ai_socktype = gh->socktype; hints.ai_protocol = gh->protocol; }
    node = host_redirect(node);
    logf("getaddrinfo(%s, %s)", node ? node : "null", svc ? svc : "null");
    int r = getaddrinfo(node, svc, gh ? &hints : nullptr, &hr);
    if (r != 0) { c.ret((u64)(i64)r); return; }
    BionicAddrinfo* head = nullptr; BionicAddrinfo** tail = &head;
    for (addrinfo* a = hr; a; a = a->ai_next) {
        auto* b = (BionicAddrinfo*)calloc(1, sizeof(BionicAddrinfo) + a->ai_addrlen);
        b->flags = a->ai_flags; b->family = a->ai_family; b->socktype = a->ai_socktype; b->protocol = a->ai_protocol;
        b->addrlen = a->ai_addrlen; b->addr = (sockaddr*)(b + 1); memcpy(b->addr, a->ai_addr, a->ai_addrlen);
        b->canonname = a->ai_canonname ? strdup(a->ai_canonname) : nullptr;
        *tail = b; tail = &b->next;
    }
    freeaddrinfo(hr);
    *res = head; c.ret(0);
}
static void my_freeaddrinfo(BionicAddrinfo* a) { while (a) { auto* n = a->next; free(a->canonname); free(a); a = n; } }

struct BionicEpollEvent { u32 events; u32 pad; u64 data; };
static int my_epoll_ctl(int ep, int op, int fd, BionicEpollEvent* e) {
    epoll_event h{}; if (e) { h.events = e->events; h.data.u64 = e->data; }
    return epoll_ctl(ep, op, fd, e ? &h : nullptr);
}
static int my_epoll_wait(int ep, BionicEpollEvent* ev, int n, int to) {
    std::vector<epoll_event> h(std::max(n, 1));
    int r = epoll_wait(ep, h.data(), n, to);
    for (int i = 0; i < r; i++) { ev[i].events = h[i].events; ev[i].pad = 0; ev[i].data = h[i].data.u64; }
    return r;
}
#endif

// ---------------------------------------------------------------- qsort / bsearch
static thread_local u64 tl_cmp = 0;
static void hle_qsort(JitCtx& c) {
    u8* base = (u8*)c.x(0); size_t n = c.x(1), sz = c.x(2); u64 cmp = c.x(3);
    std::vector<u8> tmp(sz);
    // insertion+merge via std::sort on index array (stable enough)
    std::vector<size_t> idx(n); for (size_t i = 0; i < n; i++) idx[i] = i;
    std::vector<u8> copy(base, base + n * sz);
    std::stable_sort(idx.begin(), idx.end(), [&](size_t a, size_t b) {
        return (i32)call_guest(cmp, {(u64)(copy.data() + a * sz), (u64)(copy.data() + b * sz)}) < 0;
    });
    for (size_t i = 0; i < n; i++) memcpy(base + i * sz, copy.data() + idx[i] * sz, sz);
}
static void hle_bsearch(JitCtx& c) {
    u64 key = c.x(0); u8* base = (u8*)c.x(1); size_t n = c.x(2), sz = c.x(3); u64 cmp = c.x(4);
    size_t lo = 0, hi = n;
    while (lo < hi) {
        size_t mid = (lo + hi) / 2;
        i32 r = (i32)call_guest(cmp, {key, (u64)(base + mid * sz)});
        if (r == 0) { c.ret((u64)(base + mid * sz)); return; }
        if (r < 0) hi = mid; else lo = mid + 1;
    }
    c.ret(0);
}

// ---------------------------------------------------------------- cxa / guards
static std::recursive_mutex g_guard_mtx;
static int cxa_guard_acquire(u64* g) {
    if (*(volatile u8*)g) return 0;
    g_guard_mtx.lock();
    if (*(volatile u8*)g) { g_guard_mtx.unlock(); return 0; }
    return 1;
}
static void cxa_guard_release(u64* g) { __atomic_store_n((u8*)g, 1, __ATOMIC_RELEASE); g_guard_mtx.unlock(); }
static void cxa_guard_abort(u64*) { g_guard_mtx.unlock(); }

// dl_iterate_phdr(cb, data): struct dl_phdr_info { addr, name, phdr, phnum(u16) ... }
static void hle_dl_iterate_phdr(JitCtx& c) {
    u64 cb = c.x(0), data = c.x(1);
    for (auto* m : g_modules) {
        struct { u64 addr; const char* name; u64 phdr; u16 phnum; u16 pad[3]; u64 adds, subs, tls_modid, tls_data; } info{};
        info.addr = (u64)m->base; info.name = m->name.c_str(); info.phdr = m->phdr; info.phnum = (u16)m->phnum;
        u64 r = call_guest(cb, {(u64)&info, sizeof(info), data});
        if ((i32)r != 0) { c.ret(r); return; }
    }
    c.ret(0);
}

// ---------------------------------------------------------------- properties
static int sysprop_get(const char* name, char* value) {
    static const std::unordered_map<std::string, std::string> props = {
        {"ro.product.model", "PC"}, {"ro.product.manufacturer", "OaCPort"}, {"ro.product.brand", "OaCPort"},
        {"ro.product.device", "pc"}, {"ro.product.name", "pc"}, {"ro.build.version.release", "9"},
        {"ro.build.version.sdk", "28"}, {"ro.hardware", "pc"}, {"ro.product.cpu.abi", "arm64-v8a"},
        {"ro.board.platform", "pc"}, {"ro.serialno", "OACPC0001"}, {"ro.build.fingerprint", "oac/pc/pc:9/OAC/1:user/release-keys"},
    };
    auto it = props.find(name ? name : "");
    std::string v = it == props.end() ? "" : it->second;
    if (it == props.end()) logf("__system_property_get(%s) -> ''", name);
    memcpy(value, v.c_str(), v.size() + 1);
    return (int)v.size();
}

static long my_sysconf(int n) {
    switch (n) {
    case 0x27: case 0x28: return 4096;                                     // PAGESIZE
    case 0x60: case 0x61: return (long)std::max(1u, std::thread::hardware_concurrency());
    case 0x62: return 2l * 1024 * 1024 * 1024 / 4096;                    // PHYS_PAGES
    case 0x63: return 1l * 1024 * 1024 * 1024 / 4096;
    case 0x06: return 100;                                                 // CLK_TCK
    default: logf("sysconf(%d) unknown", n); return -1;
    }
}


static void* my_getpwuid(unsigned) {
    static struct { const char* name; const char* pw; u32 uid, gid; const char* gecos; const char* dir; const char* shell; } p =
        {"u0_a100", "", 10100, 10100, "", "/data", "/system/bin/sh"};
    return &p;
}

#ifdef __linux__
static int my_stat(const char* p, BionicStat* b) {
    struct stat s; std::string hp = map_path(p);
    int r = ::stat(hp.c_str(), &s);
    if (r == 0) to_bionic_stat(s, b);
    return r;
}
static int my_fstat(int fd, BionicStat* b) { struct stat s; int r = ::fstat(fd, &s); if (r == 0) to_bionic_stat(s, b); return r; }
static int my_access(const char* p, int m) { return ::access(map_path(p).c_str(), m); }
static int my_chdir(const char* p) { return ::chdir(map_path(p).c_str()); }
static int my_rename(const char* a, const char* b) { return ::rename(map_path(a).c_str(), map_path(b).c_str()); }
static int my_remove(const char* a) { return ::remove(map_path(a).c_str()); }
static int my_unlink(const char* a) { return ::unlink(map_path(a).c_str()); }
static int my_mkstemp(char* t) { std::string hp = map_path(t); std::vector<char> b(hp.begin(), hp.end()); b.push_back(0); int fd = ::mkstemp(b.data()); return fd; }
#endif
static int my_statfs(const char*, u64* b) {
    memset(b, 0, 120);
    b[0] = 0xEF53; b[1] = 4096; b[2] = 16ull << 20; b[3] = 8ull << 20; b[4] = 8ull << 20; b[5] = 1 << 20; b[6] = 1 << 19;
    b[8] = 255; b[9] = 4096;
    return 0;
}
static int my_mkdir(const char* p, unsigned m) { std::error_code ec; fs::create_directories(map_path(p), ec); return 0; (void)m; }
static int my_chmod(const char*, unsigned) { return 0; }
static char* my_getcwd(char* b, size_t n) { const char* cwd = "/data/data/com.gameloft.android.ANMP.GloftMMHM"; if (!b) return strdup(cwd); strncpy(b, cwd, n); return b; }

#ifdef __linux__
static void hle_open(JitCtx& c) {
    const char* p = (const char*)c.x(0); int fl = (int)c.x(1); unsigned mode = (unsigned)c.x(2);
    std::string hp = map_path(p);
    if (fl & 0100) { std::error_code ec; fs::create_directories(fs::path(hp).parent_path(), ec); }
    int r = ::open(hp.c_str(), conv_open_flags(fl), mode);
    if (r < 0) { set_errno(c, errno); logf("open(%s) failed", p); }
    c.ret((u64)(i64)r);
}
static void hle_fcntl(JitCtx& c) {
    int fd = (int)c.x(0), cmd = (int)c.x(1); u64 arg = c.x(2);
    int r;
    switch (cmd) {
    case 3: r = ::fcntl(fd, F_GETFL); if (r >= 0) { int g = r & 3; if (r & O_NONBLOCK) g |= 04000; if (r & O_APPEND) g |= 02000; r = g; } break;
    case 4: { int f = 0; if (arg & 04000) f |= O_NONBLOCK; if (arg & 02000) f |= O_APPEND; r = ::fcntl(fd, F_SETFL, f); break; }
    case 1: r = ::fcntl(fd, F_GETFD); break;
    case 2: r = ::fcntl(fd, F_SETFD, (int)arg); break;
    default: logf("fcntl cmd %d", cmd); r = 0;
    }
    if (r < 0) set_errno(c, errno);
    c.ret((u64)(i64)r);
}
static void hle_ioctl(JitCtx& c) {
    int fd = (int)c.x(0); unsigned long req = c.x(1); u64 arg = c.x(2);
    hle_probe_ioctl(fd, req);
    int r = ::ioctl(fd, req, (void*)arg);
    if (r < 0) set_errno(c, errno);
    c.ret((u64)(i64)r);
}
#endif

// time
static void hle_mallinfo(JitCtx& c) { memset((void*)c.x(8), 0, 10 * 8); }
static void hle_div(JitCtx& c) { i32 a = (i32)c.x(0), b = (i32)c.x(1); i32 q = b ? a / b : 0, r = b ? a % b : 0; c.ret((u64)(u32)q | ((u64)(u32)r << 32)); }

static void hle_strtold(JitCtx& c) { double d = strtod((const char*)c.x(0), (char**)c.x(1)); c.set_vec(0, dbl_to_quad(d)); }
static void hle_wcstold(JitCtx& c) { double d = wcstod((const wchar_t*)c.x(0), (wchar_t**)c.x(1)); c.set_vec(0, dbl_to_quad(d)); }

static size_t my_strlcpy(char* d, const char* s, size_t n) { size_t l = strlen(s); if (n) { size_t k = l < n - 1 ? l : n - 1; memcpy(d, s, k); d[k] = 0; } return l; }
static int my_strerror_r(int e, char* b, size_t n) { snprintf(b, n, "%s", strerror(e)); return 0; }
static const char* my_basename(const char* p) { const char* s = strrchr(p, '/'); return s ? s + 1 : p; }

static std::atomic<u64> g_locale_dummy{0x1000};
static void* my_newlocale(int, const char*, void*) { return (void*)&g_locale_dummy; }
static void my_freelocale(void*) {}
static void* my_uselocale(void*) { return (void*)&g_locale_dummy; }

static void hle_log_print(JitCtx& c) {
    int prio = (int)c.x(0); const char* tag = (const char*)c.x(1); const char* fmt = (const char*)c.x(2);
    RegVa va(c, 3);
    std::string s = guest_format(fmt, va);
    vlogf("[log %d %s] %s", prio, tag ? tag : "", s.c_str());
    c.ret(1);
}
static void hle_syslog(JitCtx& c) { RegVa va(c, 2); logf("[syslog] %s", guest_format((const char*)c.x(1), va).c_str()); }

static int my_sigaction(int, const void*, void*) { return 0; }
static u64 my_signal(int, u64) { return 0; }
static void my_abort() { logf("guest abort()"); hle_dump_stats(); fflush(stderr); _exit(134); }
static void my_exit(int c) { logf("guest exit(%d)", c); _exit(c); }
static void stack_chk_fail(JitCtx& c) { fatal("guest __stack_chk_fail (lr=%llx)", (unsigned long long)c.x(30)); }
static void set_abort_msg(const char* m) { logf("abort message: %s", m); }
static void cxa_pure_virtual() { fatal("pure virtual call"); }
static int my_cxa_atexit(u64, u64, u64) { return 0; }
static void my_cxa_finalize(u64) {}
static int my_isinf(double x) { return std::isinf(x); }
static int my_isnan(double x) { return std::isnan(x); }
static int my_isinff(float x) { return std::isinf(x); }
static int my_isnanf(float x) { return std::isnan(x); }
static int my_signbit(double x) { return std::signbit(x); }
static int my_signbitf(float x) { return std::signbit(x); }
static double my_exp2(double x) { return std::exp2(x); }
static char* my_getenv(const char* n) { (void)n; return nullptr; }
static int my_tcget(int, void*) { errno = ENOTTY; return -1; }
static int ret_zero_i() { return 0; }
static u32 my_getuid() { return 10100; }
static int my_gethostname(char* b, size_t n) { strncpy(b, "localhost", n); return 0; }
static size_t mb_cur_max() { return 1; }
static int my_sched_prio_max(int) { return 99; }
static int my_sched_prio_min(int) { return 0; }
static int my_usleep(u32 us) { std::this_thread::sleep_for(std::chrono::microseconds(us)); return 0; }
static u32 my_sleep(u32 s) { std::this_thread::sleep_for(std::chrono::seconds(s)); return 0; }
#ifdef __linux__
static void* my_mmap(void* a, size_t n, int prot, int flags, int fd, i64 off) {
    int hf = (flags & 0x20) ? MAP_ANONYMOUS : 0; hf |= (flags & 1) ? MAP_SHARED : MAP_PRIVATE;
    if (flags & 0x10) hf |= MAP_FIXED;
    void* r = ::mmap(a, n, prot | PROT_READ, hf, fd, off);
    return r;
}
#endif
static void* my_memalign_calloc(size_t n, size_t s) { return calloc(n, s); }
static const char* my_setlocale(int, const char*) { return "C"; }
#ifdef __linux__
static int my_pipe(int* fds) { return ::pipe(fds); }
static int my_eventfd(unsigned v, int fl) { int f = 0; if (fl & 04000) f |= EFD_NONBLOCK; if (fl & 02000000) f |= EFD_CLOEXEC; return ::eventfd(v, f); }
static int my_epoll_create(int n) { return ::epoll_create(n); }
static int my_epoll_create1(int fl) { return ::epoll_create1(fl ? EPOLL_CLOEXEC : 0); }
static bool fdlog() { static bool v = getenv("OAC_FDLOG") != nullptr; return v; }
static int my_socket(int d, int t, int p) {
    int ht = t & 0xf; if (t & 04000) ht |= SOCK_NONBLOCK; if (t & 02000000) ht |= SOCK_CLOEXEC;
    int r = ::socket(d, ht, p); int e = errno;
    if (r >= GUEST_FD_SETSIZE) { ::close(r); r = -1; e = EMFILE; }
    for (int old : hle_probe_socket_created(r, (t & 0xf) == 2)) ::close(old);
    if (fdlog()) { u64 lr = cur_thread()->last_lr; auto* m = elf_module_for(lr); logf("[t%d] socket(%d,%x,%d) -> %d from %s+%llx", cur_thread()->id, d, t, p, r, m ? m->name.c_str() : "?", (unsigned long long)(m ? lr - (u64)m->base : lr)); }
    errno = e; return r;
}
static int my_close(int fd) { hle_probe_closed(fd); int r = ::close(fd); int e = errno; if (fdlog()) logf("[t%d] close(%d) -> %d", cur_thread()->id, fd, r); errno = e; return r; }
static hostent* my_gethostbyname(const char* n) {
    if (getenv("OAC_NETTRACE")) { extern int g_trace_tid; g_trace_tid = cur_thread()->id; }
    n = host_redirect(n);
    // glibc returns one static hostent for the whole process; bionic keeps it per thread. curl resolves
    // on several threads at once, so copy the answer into thread-local storage under a lock.
    struct Copy { hostent h; std::string name; std::vector<std::string> addrs; std::vector<char*> list; char* noalias = nullptr; };
    static thread_local Copy cp; static std::mutex m;
    hostent* r = nullptr; int e;
    {
        std::lock_guard<std::mutex> lk(m);
        hostent* h = ::gethostbyname(n); e = errno;
        if (h) {
            cp.name = h->h_name ? h->h_name : ""; cp.addrs.clear(); cp.list.clear();
            for (char** a = h->h_addr_list; a && *a; a++) cp.addrs.emplace_back(*a, h->h_length);
            for (auto& a : cp.addrs) cp.list.push_back(a.data());
            cp.list.push_back(nullptr);
            cp.h.h_name = cp.name.data(); cp.h.h_aliases = &cp.noalias; cp.h.h_addrtype = h->h_addrtype; cp.h.h_length = h->h_length;
            cp.h.h_addr_list = cp.list.data(); r = &cp.h;
        }
    }
    char ip[64] = "NULL"; if (r && r->h_addr_list[0]) inet_ntop(AF_INET, r->h_addr_list[0], ip, sizeof ip);
    logf("[t%d] gethostbyname(%s) -> %s", cur_thread()->id, n ? n : "null", ip);
    errno = e; return r;
}
static int my_connect(int fd, const sockaddr* a, u32 l) {
    sockaddr_in remap;
    if (a && a->sa_family == AF_INET && l >= sizeof remap) {
        memcpy(&remap, a, sizeof remap);
        hle_connect_redirect(&remap.sin_addr.s_addr, &remap.sin_port);
        a = (const sockaddr*)&remap;
    }
    int r = ::connect(fd, a, l); int e = errno;
    if (a && a->sa_family == AF_INET) { auto* s = (const sockaddr_in*)a; char b[64]; inet_ntop(AF_INET, &s->sin_addr, b, sizeof b); logf("connect(%d, %s:%d) -> %d errno %d", fd, b, ntohs(s->sin_port), r, r ? e : 0); }
    errno = e; return r;
}
static bool netlog() { static bool v = getenv("OAC_NETLOG") != nullptr; return v; }
static i64 my_send(int fd, const void* b, size_t n, int fl) { i64 r = ::send(fd, b, n, fl | MSG_NOSIGNAL); int e = errno; if (netlog()) logf("send(%d,%zu) -> %lld e%d", fd, n, (long long)r, e); errno = e; return r; }
static i64 my_recv(int fd, void* b, size_t n, int fl) { i64 r = ::recv(fd, b, n, fl); int e = errno; if (netlog()) logf("recv(%d,%zu) -> %lld e%d", fd, n, (long long)r, e); errno = e; return r; }
static int my_poll(pollfd* p, nfds_t n, int t) { int r = ::poll(p, n, t); int e = errno; if (netlog() && (r != 0 || t != 0)) logf("poll(n=%d fd0=%d ev=%x t=%d) -> %d re=%x", (int)n, n ? p[0].fd : -1, n ? p[0].events : 0, t, r, n ? p[0].revents : 0); errno = e; return r; }
static i64 my_sendto(int fd, const void* b, size_t n, int fl, const sockaddr* a, u32 l) { return ::sendto(fd, b, n, fl | MSG_NOSIGNAL, a, l); }
static i64 my_sendmsg(int fd, const msghdr* m, int fl) { return ::sendmsg(fd, m, fl | MSG_NOSIGNAL); }

// POSIX host: files, sockets and polling map 1:1 onto the host
static void register_os() {
#define W(n) hle_regw(#n, &::n)
#define WF(n, f) hle_regw(n, f)
    WF("mmap", my_mmap); W(munmap);
    hle_reg("open", hle_open); WF("close", my_close); W(read); W(write); W(lseek); W(pread);
    WF("stat", my_stat); WF("fstat", my_fstat); WF("access", my_access);
    WF("chdir", my_chdir); WF("rename", my_rename); WF("remove", my_remove); WF("unlink", my_unlink); WF("mkstemp", my_mkstemp);
    hle_reg("fcntl", hle_fcntl); hle_reg("ioctl", hle_ioctl);
    WF("pipe", my_pipe); WF("poll", my_poll); W(select); WF("epoll_create", my_epoll_create); WF("epoll_create1", my_epoll_create1);
    WF("epoll_ctl", my_epoll_ctl); WF("epoll_wait", my_epoll_wait); WF("eventfd", my_eventfd);
    W(accept); W(bind); WF("connect", my_connect); W(getpeername); W(getsockname); W(getsockopt); W(listen); WF("recv", my_recv);
    W(recvfrom); W(recvmsg); WF("send", my_send); WF("sendmsg", my_sendmsg); WF("sendto", my_sendto); W(setsockopt); W(shutdown);
    WF("socket", my_socket); hle_reg("getaddrinfo", hle_getaddrinfo); WF("freeaddrinfo", my_freeaddrinfo);
    WF("gethostbyname", my_gethostbyname); WF("gethostname", my_gethostname); W(getprotobyname); W(inet_addr); W(inet_ntoa);
    W(getpid); W(sched_yield); W(umask);
#undef W
#undef WF
}
#elif defined(__APPLE__)
void hle_register_os_mac();
static void register_os() { hle_register_os_mac(); }
#else
void hle_register_os_win();
static void register_os() { hle_register_os_win(); }
#endif
void hle_register_abi();

void hle_register_libc() {
#define W(n) hle_regw(#n, &::n)
#define WF(n, f) hle_regw(n, f)
    // math
#define MD(n) hle_regw(#n, static_cast<double (*)(double)>(&::n))
#define MF(n) hle_regw(#n, static_cast<float (*)(float)>(&::n))
#define MD2(n) hle_regw(#n, static_cast<double (*)(double, double)>(&::n))
#define MF2(n) hle_regw(#n, static_cast<float (*)(float, float)>(&::n))
    MD(acos); MF(acosf); MD(asin); MF(asinf); MD(atan); MD2(atan2); MF2(atan2f); MF(atanf); MD(cos); MF(cosf); MD(exp); MF(expf);
    MD2(fmod); MF2(fmodf); MD(log); MD(log10); MF(log10f); MF(logf); MD2(pow); MF2(powf); MD(sin); MF(sinf); MD(sinh); MD(tan);
    hle_regw("frexp", static_cast<double (*)(double, int*)>(&::frexp));
    hle_regw("ldexp", static_cast<double (*)(double, int)>(&::ldexp));
    hle_regw("modf", static_cast<double (*)(double, double*)>(&::modf));
    WF("exp2", my_exp2); WF("isinf", my_isinf); WF("isnan", my_isnan); WF("__isinff", my_isinff); WF("__isnanf", my_isnanf);
    WF("__signbit", my_signbit); WF("__signbitf", my_signbitf);
    // string / memory
    hle_regw("memchr", static_cast<const void* (*)(const void*, int, size_t)>(&::memchr)); W(memcmp); W(memmove); W(memset); W(strcasecmp); hle_regw("strchr", static_cast<const char* (*)(const char*, int)>(&::strchr)); W(strcmp);
    // The game copies strings onto themselves (libGame 0x5e49d4 strips "group_"/"__SUB_" from control paths
    // with strcpy(buf, buf + k)): bionic copies front to back and that works, glibc's vector copies do not
    // (menu buttons came out as "btn2btn2" and did nothing). So these behave like memmove.
    hle_regw("memcpy", +[](void* d, const void* s, size_t n) { return memmove(d, s, n); });
    hle_regw("strcpy", +[](char* d, const char* s) { memmove(d, s, strlen(s) + 1); return d; });
    hle_regw("strcat", +[](char* d, const char* s) { memmove(d + strlen(d), s, strlen(s) + 1); return d; });
    W(strdup); W(strlen); W(strncasecmp); W(strncmp);
    hle_regw("strncpy", +[](char* d, const char* s, size_t n) { size_t i = 0; for (; i < n && s[i]; i++) d[i] = s[i]; for (; i < n; i++) d[i] = 0; return d; }); hle_regw("strpbrk", static_cast<const char* (*)(const char*, const char*)>(&::strpbrk)); hle_regw("strrchr", static_cast<const char* (*)(const char*, int)>(&::strrchr)); hle_regw("strstr", static_cast<const char* (*)(const char*, const char*)>(&::strstr)); W(strtok); W(strtok_r);
    W(strerror);
    WF("strlcpy", my_strlcpy); WF("strerror_r", my_strerror_r); WF("basename", my_basename);
    hle_regw("strcoll_l", +[](const char* a, const char* b, void*) { return strcmp(a, b); });
    hle_regw("strxfrm_l", +[](char* d, const char* s, size_t n, void*) { return strxfrm(d, s, n); });
    W(atof); W(atoi); W(strtod);
    hle_regw("strtoll_l", +[](const char* s, char** e, int b, void*) { return strtoll(s, e, b); });
    hle_regw("strtoull_l", +[](const char* s, char** e, int b, void*) { return strtoull(s, e, b); });
    hle_reg("strtold", hle_strtold); hle_reg("strtold_l", hle_strtold);
    // ctype
    hle_regw("isalnum", +[](int c) { return isalnum(c); }); hle_regw("isalpha", +[](int c) { return isalpha(c); });
    hle_regw("iscntrl", +[](int c) { return iscntrl(c); }); hle_regw("isspace", +[](int c) { return isspace(c); });
    hle_regw("isupper", +[](int c) { return isupper(c); }); hle_regw("isxdigit", +[](int c) { return isxdigit(c); });
    hle_regw("tolower", +[](int c) { return tolower(c); }); hle_regw("toupper", +[](int c) { return toupper(c); });
    hle_regw("isdigit_l", +[](int c, void*) { return isdigit(c); }); hle_regw("islower_l", +[](int c, void*) { return islower(c); });
    hle_regw("isupper_l", +[](int c, void*) { return isupper(c); }); hle_regw("isxdigit_l", +[](int c, void*) { return isxdigit(c); });
    hle_regw("tolower_l", +[](int c, void*) { return tolower(c); }); hle_regw("toupper_l", +[](int c, void*) { return toupper(c); });
    // memory
    W(malloc); W(calloc); W(realloc); W(free);
    hle_reg("mallinfo", hle_mallinfo); hle_reg("div", hle_div);
    // process / time
    WF("abort", my_abort); WF("exit", my_exit); WF("getuid", my_getuid); WF("geteuid", my_getuid);
    WF("getgid", my_getuid); WF("getegid", my_getuid); WF("getenv", my_getenv); WF("sysconf", my_sysconf);
    WF("getpwuid", my_getpwuid); WF("sleep", my_sleep); WF("usleep", my_usleep);
    WF("sched_get_priority_max", my_sched_prio_max); WF("sched_get_priority_min", my_sched_prio_min);
    WF("signal", my_signal); WF("sigaction", my_sigaction);
    hle_regw("openlog", +[](const char*, int, int) {}); hle_reg("syslog", hle_syslog); hle_regw("closelog", +[]() {});
    // misc
    hle_reg("qsort", hle_qsort); hle_reg("bsearch", hle_bsearch); W(rand); W(srand);
    hle_reg("setjmp", hle_setjmp); hle_reg("longjmp", hle_longjmp); hle_reg("_setjmp", hle_setjmp); hle_reg("_longjmp", hle_longjmp);
    WF("setlocale", my_setlocale); W(localeconv); WF("newlocale", my_newlocale); WF("freelocale", my_freelocale); WF("uselocale", my_uselocale);
    WF("__ctype_get_mb_cur_max", mb_cur_max);
    WF("__cxa_atexit", my_cxa_atexit); WF("__cxa_finalize", my_cxa_finalize);
    WF("__cxa_guard_acquire", cxa_guard_acquire); WF("__cxa_guard_release", cxa_guard_release); WF("__cxa_guard_abort", cxa_guard_abort);
    WF("__cxa_pure_virtual", cxa_pure_virtual);
    hle_reg("dl_iterate_phdr", hle_dl_iterate_phdr);
    hle_regw("__errno", +[]() { return guest_errno_ptr(); });
    hle_reg("__stack_chk_fail", stack_chk_fail);
    {
        static u64 guard = 0x5a5aa5a5deadbeefull;
        hle_reg_data("__stack_chk_guard", (u64)&guard);
    }
    WF("__system_property_get", sysprop_get); WF("android_set_abort_message", set_abort_msg);
    hle_reg("__android_log_print", hle_log_print);
    hle_regw("__android_log_write", +[](int p, const char* t, const char* m) { vlogf("[log %d %s] %s", p, t, m); return 1; });
    WF("tcgetattr", my_tcget); hle_regw("tcsetattr", +[](int, int, void*) { errno = ENOTTY; return -1; });
    WF("statfs", my_statfs); WF("mkdir", my_mkdir); WF("chmod", my_chmod); WF("getcwd", my_getcwd);
    WF("opendir", my_opendir); WF("readdir", my_readdir); WF("closedir", my_closedir);
    register_os();
    hle_register_abi();
    (void)ret_zero_i; (void)my_memalign_calloc;
#undef W
#undef WF
}
