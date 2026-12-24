// Windows host layer for the bionic libc HLE: a guest file-descriptor table on
// top of CRT files and Winsock sockets, with eventfd/pipe/epoll emulated on
// loopback sockets, plus mmap, stat and the resolver in bionic layouts.
#ifdef _WIN32
#define FD_SETSIZE 1024
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <bcrypt.h>
#include <io.h>
#include <atomic>
#include <fcntl.h>
#include <sys/stat.h>
#include <process.h>
#include <cerrno>
#include <filesystem>
#include <map>
#include <memory>
#include <mutex>
#include <thread>
#include <vector>
#include "hle.h"

namespace fs = std::filesystem;

// ------------------------------------------------------------------ errno (Linux numbering)
enum { L_EPERM = 1, L_ENOENT = 2, L_EINTR = 4, L_EIO = 5, L_EBADF = 9, L_EAGAIN = 11, L_ENOMEM = 12, L_EACCES = 13, L_EEXIST = 17,
       L_ENOTDIR = 20, L_EISDIR = 21, L_EINVAL = 22, L_EMFILE = 24, L_ENOSPC = 28, L_ESPIPE = 29, L_EPIPE = 32, L_ENOSYS = 38,
       L_ENOTSOCK = 88, L_EMSGSIZE = 90, L_ENOPROTOOPT = 92, L_EPROTONOSUPPORT = 93, L_EOPNOTSUPP = 95, L_EAFNOSUPPORT = 97,
       L_EADDRINUSE = 98, L_EADDRNOTAVAIL = 99, L_ENETDOWN = 100, L_ENETUNREACH = 101, L_ECONNABORTED = 103, L_ECONNRESET = 104,
       L_ENOBUFS = 105, L_EISCONN = 106, L_ENOTCONN = 107, L_ETIMEDOUT = 110, L_ECONNREFUSED = 111, L_EHOSTUNREACH = 113,
       L_EALREADY = 114, L_EINPROGRESS = 115 };

static int crt_to_linux(int e) {   // CRT errno 1..34 matches Linux
    if (e > 0 && e <= 34) return e;
    switch (e) { case ENOSYS: return L_ENOSYS; default: return L_EIO; }
}
static int wsa_to_linux(int w) {
    switch (w) {
    case 0: return 0;
    case WSAEWOULDBLOCK: return L_EAGAIN;
    case WSAEINPROGRESS: return L_EINPROGRESS;
    case WSAEALREADY: return L_EALREADY;
    case WSAENOTSOCK: return L_ENOTSOCK;
    case WSAEMSGSIZE: return L_EMSGSIZE;
    case WSAENOPROTOOPT: return L_ENOPROTOOPT;
    case WSAEPROTONOSUPPORT: return L_EPROTONOSUPPORT;
    case WSAEOPNOTSUPP: return L_EOPNOTSUPP;
    case WSAEAFNOSUPPORT: return L_EAFNOSUPPORT;
    case WSAEADDRINUSE: return L_EADDRINUSE;
    case WSAEADDRNOTAVAIL: return L_EADDRNOTAVAIL;
    case WSAENETDOWN: return L_ENETDOWN;
    case WSAENETUNREACH: return L_ENETUNREACH;
    case WSAECONNABORTED: return L_ECONNABORTED;
    case WSAECONNRESET: return L_ECONNRESET;
    case WSAENOBUFS: return L_ENOBUFS;
    case WSAEISCONN: return L_EISCONN;
    case WSAENOTCONN: return L_ENOTCONN;
    case WSAETIMEDOUT: return L_ETIMEDOUT;
    case WSAECONNREFUSED: return L_ECONNREFUSED;
    case WSAEHOSTUNREACH: return L_EHOSTUNREACH;
    case WSAEINTR: return L_EINTR;
    case WSAEINVAL: return L_EINVAL;
    case WSAEFAULT: return L_EINVAL;
    case WSAEMFILE: return L_EMFILE;
    case WSAEACCES: return L_EACCES;
    case WSAESHUTDOWN: return L_EPIPE;
    default: return L_EIO;
    }
}
// (the call wrapper copies the host errno to the game after every function: both must hold it)
static void seterr(int linux_errno) { cur_thread()->guest_errno = linux_errno; errno = linux_errno; }
static int fail(int linux_errno) { seterr(linux_errno); return -1; }
static int wsafail() { return fail(wsa_to_linux(WSAGetLastError())); }

static std::wstring widen(const std::string& s) {
    if (s.empty()) return L"";
    int n = MultiByteToWideChar(CP_UTF8, 0, s.data(), (int)s.size(), nullptr, 0);
    std::wstring w(n, L'\0'); MultiByteToWideChar(CP_UTF8, 0, s.data(), (int)s.size(), w.data(), n);
    return w;
}
std::wstring win_widen(const std::string& s) { return widen(s); }

// ------------------------------------------------------------------ fd table
enum class FK { File, Socket, Event, Epoll, Urandom, Null, Stdio };
struct EpollSet;
struct FdEnt {
    FK kind;
    int crt = -1;                         // File
    SOCKET s = INVALID_SOCKET;            // Socket, Event (read end)
    SOCKET s2 = INVALID_SOCKET;           // Event (write end)
    bool nonblock = false, semaphore = false;
    std::atomic<bool> connecting{false};  // connect() in progress on a non-blocking socket
    std::mutex m;                         // pread / event counter
    u64 counter = 0; bool pending = false;
    std::shared_ptr<EpollSet> ep;
    int std_index = 0;
};
struct EpollItem { u32 events; u64 data; bool disabled = false; };
struct EpollSet { std::mutex m; std::map<int, EpollItem> items; };

static std::mutex g_fd_m;
static std::vector<std::shared_ptr<FdEnt>> g_fds;
static std::shared_ptr<FdEnt> fd_get(int fd) {
    std::lock_guard<std::mutex> lk(g_fd_m);
    if (fd < 0 || fd >= (int)g_fds.size()) return nullptr;
    return g_fds[fd];
}
static int fd_new(std::shared_ptr<FdEnt> e) {
    std::lock_guard<std::mutex> lk(g_fd_m);
    for (size_t i = 3; i < g_fds.size(); i++) if (!g_fds[i]) { g_fds[i] = std::move(e); return (int)i; }
    g_fds.push_back(std::move(e)); return (int)g_fds.size() - 1;
}
static std::shared_ptr<FdEnt> mk(FK k) { auto e = std::make_shared<FdEnt>(); e->kind = k; return e; }
static void fd_init() {
    std::lock_guard<std::mutex> lk(g_fd_m);
    g_fds.resize(3);
    for (int i = 0; i < 3; i++) { g_fds[i] = mk(FK::Stdio); g_fds[i]->std_index = i; }
}
int win_crt_fd(int guest_fd) { auto e = fd_get(guest_fd); return e && e->kind == FK::File ? e->crt : -1; }

static void set_nb(SOCKET s, bool nb) { u_long v = nb ? 1 : 0; ioctlsocket(s, FIONBIO, &v); }

// loopback TCP pair: a is the read end, b the write end
static bool sock_pair(SOCKET& a, SOCKET& b) {
    SOCKET l = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (l == INVALID_SOCKET) return false;
    sockaddr_in sa{}; sa.sin_family = AF_INET; sa.sin_addr.s_addr = htonl(INADDR_LOOPBACK); sa.sin_port = 0;
    int len = sizeof sa;
    if (bind(l, (sockaddr*)&sa, sizeof sa) || listen(l, 1) || getsockname(l, (sockaddr*)&sa, &len)) { closesocket(l); return false; }
    b = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (connect(b, (sockaddr*)&sa, sizeof sa)) { closesocket(l); closesocket(b); return false; }
    a = accept(l, nullptr, nullptr);
    closesocket(l);
    if (a == INVALID_SOCKET) { closesocket(b); return false; }
    BOOL one = TRUE; setsockopt(b, IPPROTO_TCP, TCP_NODELAY, (const char*)&one, sizeof one);
    return true;
}

// ------------------------------------------------------------------ files
struct BionicStat {
    u64 st_dev, st_ino; u32 st_mode, st_nlink, st_uid, st_gid; u64 st_rdev, pad1; i64 st_size; i32 st_blksize, pad2; i64 st_blocks;
    i64 at_s, at_ns, mt_s, mt_ns, ct_s, ct_ns; u32 u4, u5;
};
static_assert(sizeof(BionicStat) == 128);
static void to_bionic(const struct _stat64& s, BionicStat* b) {
    memset(b, 0, sizeof *b);
    b->st_dev = s.st_dev; b->st_ino = s.st_ino; b->st_mode = s.st_mode; b->st_nlink = s.st_nlink ? s.st_nlink : 1;
    b->st_uid = 10100; b->st_gid = 10100; b->st_size = s.st_size; b->st_blksize = 4096; b->st_blocks = (s.st_size + 511) / 512;
    b->at_s = s.st_atime; b->mt_s = s.st_mtime; b->ct_s = s.st_ctime;
}
static bool is_dev(const char* p, const char* d) { return p && strcmp(p, d) == 0; }

static void w_open(JitCtx& c) {
    const char* p = (const char*)c.x(0); int fl = (int)c.x(1);
    if (is_dev(p, "/dev/urandom") || is_dev(p, "/dev/random")) { c.ret((u64)fd_new(mk(FK::Urandom))); return; }
    if (is_dev(p, "/dev/null")) { c.ret((u64)fd_new(mk(FK::Null))); return; }
    std::string hp = map_path(p);
    if (fl & 0100) { std::error_code ec; fs::create_directories(fs::path(hp).parent_path(), ec); }
    std::error_code ec;
    if (fs::is_directory(hp, ec)) {   // directories can be "opened" (fsync / fstat users)
        c.ret((u64)fd_new(mk(FK::Null))); return;
    }
    int f = _O_BINARY | _O_NOINHERIT;
    switch (fl & 3) { case 0: f |= _O_RDONLY; break; case 1: f |= _O_WRONLY; break; default: f |= _O_RDWR; }
    if (fl & 0100) f |= _O_CREAT; if (fl & 0200) f |= _O_EXCL; if (fl & 01000) f |= _O_TRUNC; if (fl & 02000) f |= _O_APPEND;
    int crt = _wopen(widen(hp).c_str(), f, _S_IREAD | _S_IWRITE);
    if (crt < 0) { seterr(crt_to_linux(errno)); logf("open(%s) failed", p); c.ret((u64)-1); return; }
    auto e = mk(FK::File); e->crt = crt;
    c.ret((u64)fd_new(e));
}
static void urandom_fill(void* b, size_t n) { BCryptGenRandom(nullptr, (PUCHAR)b, (ULONG)n, BCRYPT_USE_SYSTEM_PREFERRED_RNG); }

static i64 event_read(FdEnt& e, void* buf, size_t n) {
    if (n < 8) return fail(L_EINVAL);
    for (;;) {
        {
            std::lock_guard<std::mutex> lk(e.m);
            if (e.counter) {
                u64 v = e.semaphore ? 1 : e.counter;
                e.counter -= v;
                if (!e.counter) {   // drain wake bytes
                    char tmp[64]; while (recv(e.s, tmp, sizeof tmp, 0) > 0) {}
                    e.pending = false;
                }
                memcpy(buf, &v, 8); return 8;
            }
        }
        if (e.nonblock) return fail(L_EAGAIN);
        fd_set r; FD_ZERO(&r); FD_SET(e.s, &r); timeval tv{0, 100000};
        select(0, &r, nullptr, nullptr, &tv);
    }
}
static i64 event_write(FdEnt& e, const void* buf, size_t n) {
    if (n < 8) return fail(L_EINVAL);
    u64 v; memcpy(&v, buf, 8);
    std::lock_guard<std::mutex> lk(e.m);
    e.counter += v;
    if (e.counter && !e.pending) { char one = 1; send(e.s2, &one, 1, 0); e.pending = true; }
    return 8;
}

// Linux answers EAGAIN to a send/recv on a socket that is still connecting, Winsock WSAENOTCONN, which the game's
// TLS code takes for a broken connection. `op` is the call; it is repeated when the connection is ready meanwhile.
template <class F> static i64 sock_io(FdEnt& e, F op) {
    for (int turn = 0;; turn++) {
        int r = op();
        if (r != SOCKET_ERROR) { e.connecting = false; return r; }
        int err = WSAGetLastError();
        if (err != WSAENOTCONN || !e.connecting) return fail(wsa_to_linux(err));
        fd_set w, x; FD_ZERO(&w); FD_ZERO(&x); FD_SET(e.s, &w); FD_SET(e.s, &x);
        timeval now{0, 0};
        if (select(0, nullptr, &w, &x, &now) <= 0) return fail(L_EAGAIN);
        if (FD_ISSET(e.s, &x) || turn) {
            int so = 0, n = sizeof so; getsockopt(e.s, SOL_SOCKET, SO_ERROR, (char*)&so, &n);
            e.connecting = false; return fail(wsa_to_linux(so ? so : err));
        }
    }
}

static i64 w_read(int fd, void* b, size_t n) {
    auto e = fd_get(fd); if (!e) return fail(L_EBADF);
    switch (e->kind) {
    case FK::File: { int r = _read(e->crt, b, (unsigned)std::min<size_t>(n, 0x7fffffff)); if (r < 0) return fail(crt_to_linux(errno)); return r; }
    case FK::Socket: return sock_io(*e, [&] { return recv(e->s, (char*)b, (int)std::min<size_t>(n, 0x7fffffff), 0); });
    case FK::Event: return event_read(*e, b, n);
    case FK::Urandom: urandom_fill(b, n); return (i64)n;
    case FK::Null: case FK::Stdio: return 0;
    default: return fail(L_EINVAL);
    }
}
static i64 w_write(int fd, const void* b, size_t n) {
    auto e = fd_get(fd); if (!e) return fail(L_EBADF);
    switch (e->kind) {
    case FK::File: { int r = _write(e->crt, b, (unsigned)std::min<size_t>(n, 0x7fffffff)); if (r < 0) return fail(crt_to_linux(errno)); return r; }
    case FK::Socket: return sock_io(*e, [&] { return send(e->s, (const char*)b, (int)std::min<size_t>(n, 0x7fffffff), 0); });
    case FK::Event: return event_write(*e, b, n);
    case FK::Stdio: { FILE* f = e->std_index == 2 ? stderr : stdout; fwrite(b, 1, n, f); fflush(f); return (i64)n; }
    case FK::Null: case FK::Urandom: return (i64)n;
    default: return fail(L_EINVAL);
    }
}
static int w_close(int fd) {
    hle_probe_closed(fd);
    std::shared_ptr<FdEnt> e;
    { std::lock_guard<std::mutex> lk(g_fd_m); if (fd < 3 || fd >= (int)g_fds.size() || !g_fds[fd]) return fail(L_EBADF); e = std::move(g_fds[fd]); }
    if (e->kind == FK::File) _close(e->crt);
    if (e->s != INVALID_SOCKET) closesocket(e->s);
    if (e->s2 != INVALID_SOCKET) closesocket(e->s2);
    return 0;
}
static i64 w_lseek(int fd, i64 off, int wh) {
    auto e = fd_get(fd); if (!e) return fail(L_EBADF);
    if (e->kind != FK::File) return e->kind == FK::Socket || e->kind == FK::Event ? fail(L_ESPIPE) : 0;
    i64 r = _lseeki64(e->crt, off, wh); if (r < 0) return fail(crt_to_linux(errno)); return r;
}
static i64 w_pread(int fd, void* b, size_t n, i64 off) {
    auto e = fd_get(fd); if (!e) return fail(L_EBADF);
    if (e->kind != FK::File) return w_read(fd, b, n);
    std::lock_guard<std::mutex> lk(e->m);
    i64 cur = _lseeki64(e->crt, 0, SEEK_CUR);
    _lseeki64(e->crt, off, SEEK_SET);
    int r = _read(e->crt, b, (unsigned)std::min<size_t>(n, 0x7fffffff));
    _lseeki64(e->crt, cur, SEEK_SET);
    if (r < 0) return fail(crt_to_linux(errno));
    return r;
}
static int w_stat(const char* p, BionicStat* b) {
    if (is_dev(p, "/dev/urandom") || is_dev(p, "/dev/null")) { memset(b, 0, sizeof *b); b->st_mode = 0020666; return 0; }
    struct _stat64 s;
    std::wstring w = widen(map_path(p));
    while (w.size() > 3 && (w.back() == L'/' || w.back() == L'\\')) w.pop_back();
    if (_wstat64(w.c_str(), &s) != 0) return fail(crt_to_linux(errno));
    to_bionic(s, b); return 0;
}
static int w_fstat(int fd, BionicStat* b) {
    auto e = fd_get(fd); if (!e) return fail(L_EBADF);
    memset(b, 0, sizeof *b);
    switch (e->kind) {
    case FK::File: { struct _stat64 s; if (_fstat64(e->crt, &s) != 0) return fail(crt_to_linux(errno)); to_bionic(s, b); return 0; }
    case FK::Socket: case FK::Event: b->st_mode = 0140777; return 0;
    case FK::Null: b->st_mode = 0040755; return 0;
    default: b->st_mode = 0020666; return 0;
    }
}
static int w_access(const char* p, int m) {
    if (is_dev(p, "/dev/urandom") || is_dev(p, "/dev/null")) return 0;
    if (_waccess(widen(map_path(p)).c_str(), m & 6) != 0) return fail(crt_to_linux(errno));
    return 0;
}
static int w_rename(const char* a, const char* b) {
    if (!MoveFileExW(widen(map_path(a)).c_str(), widen(map_path(b)).c_str(), MOVEFILE_REPLACE_EXISTING | MOVEFILE_COPY_ALLOWED)) return fail(L_ENOENT);
    return 0;
}
static int w_unlink(const char* a) {
    std::error_code ec; fs::path p = fs::u8path(map_path(a));
    if (!fs::exists(p, ec)) return fail(L_ENOENT);
    if (!fs::remove(p, ec)) return fail(L_EACCES);
    return 0;
}
static int w_mkstemp(char* t) {
    size_t n = strlen(t);
    for (int tries = 0; tries < 100; tries++) {
        for (size_t i = n >= 6 ? n - 6 : 0; i < n; i++) { u8 r; urandom_fill(&r, 1); t[i] = "abcdefghijklmnopqrstuvwxyz0123456789"[r % 36]; }
        int crt = _wopen(widen(map_path(t)).c_str(), _O_RDWR | _O_CREAT | _O_EXCL | _O_BINARY | _O_NOINHERIT, _S_IREAD | _S_IWRITE);
        if (crt >= 0) { auto e = mk(FK::File); e->crt = crt; return fd_new(e); }
    }
    return fail(L_EEXIST);
}
static int w_chdir(const char*) { return 0; }

static void w_fcntl(JitCtx& c) {
    int fd = (int)c.x(0), cmd = (int)c.x(1); u64 arg = c.x(2);
    auto e = fd_get(fd); if (!e) { c.ret((u64)(i64)fail(L_EBADF)); return; }
    switch (cmd) {
    case 3: c.ret((u64)(2 | (e->nonblock ? 04000 : 0))); return;                       // F_GETFL
    case 4: e->nonblock = (arg & 04000) != 0;                                          // F_SETFL
        if (e->kind == FK::Socket) set_nb(e->s, e->nonblock);
        c.ret(0); return;
    default: c.ret(0); return;                                                          // F_GETFD/SETFD/...
    }
}
static void w_ioctl(JitCtx& c) {
    int fd = (int)c.x(0); u32 req = (u32)c.x(1); u64 arg = c.x(2);
    hle_probe_ioctl(fd, req);
    auto e = fd_get(fd); if (!e) { c.ret((u64)(i64)fail(L_EBADF)); return; }
    if (req == 0x541B) {   // FIONREAD
        u_long v = 0; if (e->kind == FK::Socket) ioctlsocket(e->s, FIONREAD, &v);
        if (arg) *(int*)arg = (int)v; c.ret(0); return;
    }
    if (req == 0x5421) {   // FIONBIO
        e->nonblock = arg && *(int*)arg; if (e->kind == FK::Socket) set_nb(e->s, e->nonblock); c.ret(0); return;
    }
    c.ret((u64)(i64)fail(L_EINVAL));
}

// ------------------------------------------------------------------ sockets
static int map_af_in(int af) { return af == 10 ? AF_INET6 : af; }
static int map_af_out(int af) { return af == AF_INET6 ? 10 : af; }
struct SockBuf { sockaddr_storage ss{}; int len = 0; };
static SockBuf addr_in(const void* a, u32 l) {
    SockBuf b; if (!a) return b;
    b.len = (int)std::min<u32>(l, sizeof b.ss); memcpy(&b.ss, a, b.len);
    ((sockaddr*)&b.ss)->sa_family = (u16)map_af_in(((const u16*)a)[0]);
    return b;
}
static void addr_out(const sockaddr_storage& ss, int hl, void* a, u32* l) {
    if (!a || !l) return;
    u32 n = std::min<u32>(*l, (u32)hl);
    sockaddr_storage tmp = ss; ((sockaddr*)&tmp)->sa_family = (u16)map_af_out(((sockaddr*)&tmp)->sa_family);
    memcpy(a, &tmp, n); *l = (u32)hl;
}
static SOCKET sock_of(int fd, std::shared_ptr<FdEnt>* out = nullptr) {
    auto e = fd_get(fd); if (out) *out = e;
    if (!e) return INVALID_SOCKET;
    return (e->kind == FK::Socket || e->kind == FK::Event) ? e->s : INVALID_SOCKET;
}
static int w_socket(int d, int t, int p) {
    int ht = t & 0xf;
    SOCKET s = socket(map_af_in(d), ht, p);
    if (s == INVALID_SOCKET) return wsafail();
    auto e = mk(FK::Socket); e->s = s;
    if (t & 04000) { e->nonblock = true; set_nb(s, true); }
    int fd = fd_new(e);
    for (int old : hle_probe_socket_created(fd, ht == 2)) w_close(old);
    return fd;
}
static bool netlog() { static bool v = getenv("OAC_NETLOG") != nullptr; return v; }
static int w_connect(int fd, const void* a, u32 l) {
    std::shared_ptr<FdEnt> e; SOCKET s = sock_of(fd, &e); if (s == INVALID_SOCKET) return fail(L_ENOTSOCK);
    SockBuf b = addr_in(a, l);
    if (b.ss.ss_family == AF_INET) { extern void hle_connect_redirect(u32*, u16*); auto* si = (sockaddr_in*)&b.ss; u32 ip = si->sin_addr.s_addr; u16 pt = si->sin_port; hle_connect_redirect(&ip, &pt); si->sin_addr.s_addr = ip; si->sin_port = pt; }
    int r = connect(s, (sockaddr*)&b.ss, b.len);
    int err = r ? WSAGetLastError() : 0;
    if (netlog() && b.ss.ss_family == AF_INET) { auto* si = (sockaddr_in*)&b.ss; logf("connect(%d, %s:%d) -> %d wsa %d", fd, inet_ntoa(si->sin_addr), ntohs(si->sin_port), r, err); }
    if (err == WSAEWOULDBLOCK) e->connecting = true;
    if (r) return fail(err == WSAEWOULDBLOCK ? L_EINPROGRESS : wsa_to_linux(err));
    return 0;
}
static int w_bind(int fd, const void* a, u32 l) { SOCKET s = sock_of(fd); if (s == INVALID_SOCKET) return fail(L_ENOTSOCK); SockBuf b = addr_in(a, l); return bind(s, (sockaddr*)&b.ss, b.len) ? wsafail() : 0; }
static int w_listen(int fd, int n) { SOCKET s = sock_of(fd); if (s == INVALID_SOCKET) return fail(L_ENOTSOCK); return listen(s, n) ? wsafail() : 0; }
static int w_accept(int fd, void* a, u32* l) {
    SOCKET s = sock_of(fd); if (s == INVALID_SOCKET) return fail(L_ENOTSOCK);
    sockaddr_storage ss{}; int hl = sizeof ss;
    SOCKET n = accept(s, (sockaddr*)&ss, &hl);
    if (n == INVALID_SOCKET) return wsafail();
    addr_out(ss, hl, a, l);
    auto e = mk(FK::Socket); e->s = n; return fd_new(e);
}
static int name_call(int fd, void* a, u32* l, bool peer) {
    SOCKET s = sock_of(fd); if (s == INVALID_SOCKET) return fail(L_ENOTSOCK);
    sockaddr_storage ss{}; int hl = sizeof ss;
    if ((peer ? getpeername : getsockname)(s, (sockaddr*)&ss, &hl)) return wsafail();
    addr_out(ss, hl, a, l); return 0;
}
static int w_getpeername(int fd, void* a, u32* l) { return name_call(fd, a, l, true); }
static int w_getsockname(int fd, void* a, u32* l) { return name_call(fd, a, l, false); }
static int msg_flags(int f) { int r = 0; if (f & 1) r |= MSG_OOB; if (f & 2) r |= MSG_PEEK; if (f & 0x100) r |= MSG_WAITALL; return r; }
static i64 w_send(int fd, const void* b, size_t n, int fl) {
    std::shared_ptr<FdEnt> e; SOCKET s = sock_of(fd, &e);
    if (s == INVALID_SOCKET) return e ? w_write(fd, b, n) : fail(L_EBADF);
    i64 r = sock_io(*e, [&] { return send(s, (const char*)b, (int)std::min<size_t>(n, 0x7fffffff), msg_flags(fl)); });
    if (netlog()) { int e2 = errno; logf("send(%d,%zu) -> %lld e%d", fd, n, (long long)r, r < 0 ? cur_thread()->guest_errno : 0); errno = e2; }
    return r;
}
static i64 w_recv(int fd, void* b, size_t n, int fl) {
    std::shared_ptr<FdEnt> e; SOCKET s = sock_of(fd, &e);
    if (s == INVALID_SOCKET) return e ? w_read(fd, b, n) : fail(L_EBADF);
    i64 r = sock_io(*e, [&] { return recv(s, (char*)b, (int)std::min<size_t>(n, 0x7fffffff), msg_flags(fl)); });
    if (netlog()) { int e2 = errno; logf("recv(%d,%zu) -> %lld e%d", fd, n, (long long)r, r < 0 ? cur_thread()->guest_errno : 0); errno = e2; }
    return r;
}
static i64 w_sendto(int fd, const void* b, size_t n, int fl, const void* a, u32 l) {
    SOCKET s = sock_of(fd); if (s == INVALID_SOCKET) return fail(L_ENOTSOCK);
    SockBuf sb = addr_in(a, l);
    int r = sendto(s, (const char*)b, (int)n, msg_flags(fl), a ? (sockaddr*)&sb.ss : nullptr, a ? sb.len : 0);
    return r == SOCKET_ERROR ? wsafail() : r;
}
static i64 w_recvfrom(int fd, void* b, size_t n, int fl, void* a, u32* l) {
    SOCKET s = sock_of(fd); if (s == INVALID_SOCKET) return fail(L_ENOTSOCK);
    sockaddr_storage ss{}; int hl = sizeof ss;
    int r = recvfrom(s, (char*)b, (int)n, msg_flags(fl), (sockaddr*)&ss, &hl);
    if (r == SOCKET_ERROR) return wsafail();
    if (a && l) addr_out(ss, hl, a, l);
    return r;
}
struct GIovec { void* base; u64 len; };
struct GMsghdr { void* name; u32 namelen; u32 pad; GIovec* iov; u64 iovlen; void* control; u64 controllen; i32 flags; };
static i64 w_sendmsg(int fd, const GMsghdr* m, int fl) {
    std::string buf; for (u64 i = 0; i < m->iovlen; i++) buf.append((const char*)m->iov[i].base, m->iov[i].len);
    return m->name ? w_sendto(fd, buf.data(), buf.size(), fl, m->name, m->namelen) : w_send(fd, buf.data(), buf.size(), fl);
}
static i64 w_recvmsg(int fd, GMsghdr* m, int fl) {
    u64 tot = 0; for (u64 i = 0; i < m->iovlen; i++) tot += m->iov[i].len;
    std::vector<char> buf(tot ? tot : 1);
    u32 nl = m->namelen;
    i64 r = m->name ? w_recvfrom(fd, buf.data(), tot, fl, m->name, &nl) : w_recv(fd, buf.data(), tot, fl);
    if (r < 0) return r;
    m->namelen = nl; m->controllen = 0; m->flags = 0;
    u64 off = 0; for (u64 i = 0; i < m->iovlen && off < (u64)r; i++) { u64 k = std::min<u64>(m->iov[i].len, r - off); memcpy(m->iov[i].base, buf.data() + off, k); off += k; }
    return r;
}
static bool map_sockopt(int& lvl, int& opt) {
    if (lvl == 1) {   // SOL_SOCKET
        lvl = SOL_SOCKET;
        switch (opt) {
        case 1: opt = SO_DEBUG; return true; case 2: opt = SO_REUSEADDR; return true; case 3: opt = SO_TYPE; return true;
        case 4: opt = SO_ERROR; return true; case 5: opt = SO_DONTROUTE; return true; case 6: opt = SO_BROADCAST; return true;
        case 7: opt = SO_SNDBUF; return true; case 8: opt = SO_RCVBUF; return true; case 9: opt = SO_KEEPALIVE; return true;
        case 10: opt = SO_OOBINLINE; return true; case 13: opt = SO_LINGER; return true; case 18: opt = SO_RCVLOWAT; return true;
        case 19: opt = SO_SNDLOWAT; return true; case 20: opt = SO_RCVTIMEO; return true; case 21: opt = SO_SNDTIMEO; return true;
        default: return false;
        }
    }
    if (lvl == IPPROTO_TCP) {
        switch (opt) { case 1: opt = TCP_NODELAY; return true; case 4: opt = 3; return true; case 5: opt = 17; return true; case 6: opt = 16; return true; default: return false; }
    }
    if (lvl == IPPROTO_IP) { switch (opt) { case 1: opt = IP_TOS; return true; case 2: opt = IP_TTL; return true; default: return false; } }
    if (lvl == IPPROTO_IPV6) { if (opt == 26) { opt = IPV6_V6ONLY; return true; } return false; }
    return false;
}
static int w_setsockopt(int fd, int lvl, int opt, const void* v, u32 l) {
    SOCKET s = sock_of(fd); if (s == INVALID_SOCKET) return fail(L_ENOTSOCK);
    int L = lvl, O = opt;
    if (!map_sockopt(L, O)) return 0;   // unknown options are accepted silently
    if (L == SOL_SOCKET && (O == SO_RCVTIMEO || O == SO_SNDTIMEO) && l >= 16) {
        const i64* tv = (const i64*)v; DWORD ms = (DWORD)(tv[0] * 1000 + tv[1] / 1000);
        return setsockopt(s, L, O, (const char*)&ms, sizeof ms) ? wsafail() : 0;
    }
    if (L == SOL_SOCKET && O == SO_LINGER && l >= 8) {
        const i32* li = (const i32*)v; linger lg{(u_short)li[0], (u_short)li[1]};
        return setsockopt(s, L, O, (const char*)&lg, sizeof lg) ? wsafail() : 0;
    }
    return setsockopt(s, L, O, (const char*)v, (int)l) ? wsafail() : 0;
}
static int w_getsockopt(int fd, int lvl, int opt, void* v, u32* l) {
    SOCKET s = sock_of(fd); if (s == INVALID_SOCKET) return fail(L_ENOTSOCK);
    int L = lvl, O = opt;
    if (!map_sockopt(L, O)) { if (v && l && *l >= 4) { *(int*)v = 0; *l = 4; } return 0; }
    if (L == SOL_SOCKET && O == SO_LINGER) {
        linger lg{}; int n = sizeof lg; if (getsockopt(s, L, O, (char*)&lg, &n)) return wsafail();
        if (*l >= 8) { ((i32*)v)[0] = lg.l_onoff; ((i32*)v)[1] = lg.l_linger; *l = 8; } return 0;
    }
    if (L == SOL_SOCKET && (O == SO_RCVTIMEO || O == SO_SNDTIMEO)) {
        DWORD ms = 0; int n = sizeof ms; if (getsockopt(s, L, O, (char*)&ms, &n)) return wsafail();
        if (*l >= 16) { ((i64*)v)[0] = ms / 1000; ((i64*)v)[1] = (ms % 1000) * 1000; *l = 16; } return 0;
    }
    int n = (int)*l; char tmp[64] = {};
    if (getsockopt(s, L, O, tmp, &n)) return wsafail();
    if (L == SOL_SOCKET && O == SO_ERROR) { if (netlog()) logf("getsockopt(%d, SO_ERROR) -> wsa %d", fd, *(int*)tmp); int e = wsa_to_linux(*(int*)tmp); memcpy(tmp, &e, 4); }
    if (L == SOL_SOCKET && O == SO_TYPE) { n = 4; }
    memcpy(v, tmp, std::min<u32>(*l, (u32)n)); *l = (u32)n;
    return 0;
}
static int w_shutdown(int fd, int how) { SOCKET s = sock_of(fd); if (s == INVALID_SOCKET) return fail(L_ENOTSOCK); return shutdown(s, how) ? wsafail() : 0; }

// ------------------------------------------------------------------ select / poll / epoll
static int ready_now(FdEnt& e, bool want_in, bool want_out, bool& in, bool& out) {   // non-socket fds are always ready
    in = want_in && e.kind != FK::Epoll; out = want_out && e.kind != FK::Epoll;
    return (in || out) ? 1 : 0;
}
static void sleep_ms(int ms) { if (ms > 0) std::this_thread::sleep_for(std::chrono::milliseconds(ms)); }

static int w_select(int n, u8* rs, u8* ws, u8* es, i64* tv) {
    fd_set r, w, x; FD_ZERO(&r); FD_ZERO(&w); FD_ZERO(&x);
    auto isset = [](u8* set, int fd) { return set && (set[fd >> 3] >> (fd & 7)) & 1; };
    std::vector<std::pair<int, SOCKET>> socks; std::vector<std::tuple<int, bool, bool>> direct;
    for (int fd = 0; fd < n && fd < 1024; fd++) {
        bool a = isset(rs, fd), b = isset(ws, fd), c2 = isset(es, fd);
        if (!a && !b && !c2) continue;
        auto e = fd_get(fd); if (!e) return fail(L_EBADF);
        if (e->kind == FK::Socket || e->kind == FK::Event) {
            socks.push_back({fd, e->s});
            if (a) FD_SET(e->s, &r); if (b && e->kind == FK::Socket) FD_SET(e->s, &w); if (c2) FD_SET(e->s, &x);
            if (b && e->kind == FK::Event) direct.push_back({fd, false, true});
        } else { bool in, out; ready_now(*e, a, b, in, out); direct.push_back({fd, in, out}); }
    }
    size_t bytes = (n + 7) / 8;
    if (rs) memset(rs, 0, bytes); if (ws) memset(ws, 0, bytes); if (es) memset(es, 0, bytes);
    auto setb = [](u8* set, int fd) { if (set) set[fd >> 3] |= 1 << (fd & 7); };
    int cnt = 0;
    for (auto& [fd, in, out] : direct) { if (in) { setb(rs, fd); cnt++; } if (out) { setb(ws, fd); cnt++; } }
    int ms = tv ? (int)(tv[0] * 1000 + tv[1] / 1000) : -1;
    if (socks.empty()) { if (!cnt) { if (ms < 0) ms = 1000; sleep_ms(ms); } return cnt; }
    timeval t{0, 0}; timeval* tp = &t;
    if (!cnt) { if (ms < 0) tp = nullptr; else { t.tv_sec = ms / 1000; t.tv_usec = (ms % 1000) * 1000; } }
    int rr = select(0, &r, &w, &x, tp);
    if (netlog() && (rr || ms)) { int e2 = rr < 0 ? WSAGetLastError() : 0; logf("select(%zu sockets, first %d, %d ms) -> %d wsa %d", socks.size(), socks[0].first, ms, rr, e2); WSASetLastError(e2); }
    if (rr == SOCKET_ERROR) return wsafail();
    for (auto& [fd, s] : socks) {
        if (FD_ISSET(s, &r)) { setb(rs, fd); cnt++; }
        if (FD_ISSET(s, &w)) { setb(ws, fd); cnt++; }
        if (FD_ISSET(s, &x)) { setb(es, fd); cnt++; }
    }
    return cnt;
}

struct GPollfd { i32 fd; i16 events, revents; };
static short to_wsa_ev(short ev) { short r = 0; if (ev & (1 | 0x40)) r |= POLLRDNORM; if (ev & (4 | 0x100)) r |= POLLWRNORM; return r; }
static short from_wsa_ev(short re) {
    short r = 0;
    if (re & (POLLRDNORM | POLLRDBAND)) r |= 1; if (re & POLLWRNORM) r |= 4;
    if (re & POLLERR) r |= 8; if (re & POLLHUP) r |= 0x10; if (re & POLLNVAL) r |= 0x20;
    return r;
}
static int w_poll(GPollfd* p, u64 n, int timeout) {
    std::vector<WSAPOLLFD> w; std::vector<u64> idx; int cnt = 0;
    for (u64 i = 0; i < n; i++) {
        p[i].revents = 0;
        if (p[i].fd < 0) continue;
        auto e = fd_get(p[i].fd);
        if (!e) { p[i].revents = 0x20; cnt++; continue; }
        if (e->kind == FK::Socket || e->kind == FK::Event) {
            short ev = to_wsa_ev(p[i].events);
            if (e->kind == FK::Event) { if (p[i].events & 4) { p[i].revents |= 4; } ev &= ~POLLWRNORM; }
            if (ev) { w.push_back({e->s, ev, 0}); idx.push_back(i); }
            if (p[i].revents) cnt++;
        } else { bool in, out; ready_now(*e, p[i].events & 1, p[i].events & 4, in, out); p[i].revents = (in ? 1 : 0) | (out ? 4 : 0); if (p[i].revents) cnt++; }
    }
    if (w.empty()) { if (!cnt) sleep_ms(timeout < 0 ? 1000 : timeout); return cnt; }
    int r = WSAPoll(w.data(), (ULONG)w.size(), cnt ? 0 : timeout);
    if (netlog() && (r || timeout)) { int e2 = r < 0 ? WSAGetLastError() : 0; logf("poll(n=%d fd0=%d ev=%x t=%d) -> %d re=%x wsa %d", (int)w.size(), p[idx[0]].fd, w[0].events, timeout, r, w[0].revents, e2); WSASetLastError(e2); }
    if (r == SOCKET_ERROR) return wsafail();
    int extra = 0;
    for (size_t k = 0; k < w.size(); k++) {
        short re = from_wsa_ev(w[k].revents);
        if (re) { bool had = p[idx[k]].revents != 0; p[idx[k]].revents |= re; if (!had) extra++; }
    }
    return cnt + extra;
}

static int w_epoll_create1(int) { auto e = mk(FK::Epoll); e->ep = std::make_shared<EpollSet>(); return fd_new(e); }
static int w_epoll_create(int) { return w_epoll_create1(0); }
struct GEpollEvent { u32 events; u32 pad; u64 data; };
static int w_epoll_ctl(int epfd, int op, int fd, GEpollEvent* ev) {
    auto e = fd_get(epfd); if (!e || e->kind != FK::Epoll) return fail(L_EBADF);
    if (!fd_get(fd)) return fail(L_EBADF);
    std::lock_guard<std::mutex> lk(e->ep->m);
    auto& items = e->ep->items;
    switch (op) {
    case 1: if (items.count(fd)) return fail(L_EEXIST); items[fd] = {ev->events, ev->data}; return 0;
    case 2: if (!items.count(fd)) return fail(L_ENOENT); items[fd] = {ev->events, ev->data}; return 0;
    case 3: if (!items.erase(fd)) return fail(L_ENOENT); return 0;
    default: return fail(L_EINVAL);
    }
}
static int w_epoll_wait(int epfd, GEpollEvent* out, int maxev, int timeout) {
    auto e = fd_get(epfd); if (!e || e->kind != FK::Epoll) return fail(L_EBADF);
    std::vector<std::pair<int, EpollItem>> items;
    { std::lock_guard<std::mutex> lk(e->ep->m); for (auto& [fd, it] : e->ep->items) if (!it.disabled) items.push_back({fd, it}); }
    std::vector<GPollfd> p;
    for (auto& [fd, it] : items) p.push_back({fd, (i16)(it.events & 0xffff), 0});
    int r = p.empty() ? (sleep_ms(timeout < 0 ? 1000 : timeout), 0) : w_poll(p.data(), p.size(), timeout);
    if (r < 0) return r;
    int n = 0;
    std::lock_guard<std::mutex> lk(e->ep->m);
    for (size_t i = 0; i < p.size() && n < maxev; i++) {
        if (!p[i].revents) continue;
        out[n].events = (u32)(u16)p[i].revents; out[n].pad = 0; out[n].data = items[i].second.data; n++;
        if (items[i].second.events & (1u << 30)) { auto it = e->ep->items.find(items[i].first); if (it != e->ep->items.end()) it->second.disabled = true; }   // EPOLLONESHOT
    }
    return n;
}
static int w_eventfd(unsigned v, int fl) {
    auto e = mk(FK::Event);
    if (!sock_pair(e->s, e->s2)) return fail(L_EMFILE);
    set_nb(e->s, true);
    e->counter = v; e->nonblock = (fl & 04000) != 0; e->semaphore = (fl & 1) != 0;
    if (v) { char one = 1; send(e->s2, &one, 1, 0); e->pending = true; }
    return fd_new(e);
}
static int w_pipe(int* fds) {
    SOCKET a, b; if (!sock_pair(a, b)) return fail(L_EMFILE);
    auto r = mk(FK::Socket); r->s = a; auto w = mk(FK::Socket); w->s = b;
    fds[0] = fd_new(r); fds[1] = fd_new(w); return 0;
}

// ------------------------------------------------------------------ mmap
static std::mutex g_map_m;
static std::map<u64, u64> g_maps;   // base -> size (our VirtualAlloc regions)
static void* w_mmap(void* a, size_t n, int prot, int flags, int fd, i64 off) {
    (void)prot;
    void* r = nullptr;
    if ((flags & 0x10) && a) {   // MAP_FIXED: commit inside an existing reservation or allocate exactly there
        r = VirtualAlloc(a, n, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
        if (!r) { r = VirtualAlloc(a, n, MEM_COMMIT, PAGE_READWRITE); if (r) memset(r, 0, n); }
    } else {
        r = VirtualAlloc(nullptr, n, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
    }
    if (!r) { seterr(L_ENOMEM); return (void*)-1; }
    { std::lock_guard<std::mutex> lk(g_map_m); g_maps[(u64)r] = n; }
    if (!(flags & 0x20) && fd >= 0) {   // file mapping: private copy of the contents
        auto e = fd_get(fd);
        if (e && e->kind == FK::File) {
            std::lock_guard<std::mutex> lk(e->m);
            i64 cur = _lseeki64(e->crt, 0, SEEK_CUR); _lseeki64(e->crt, off, SEEK_SET);
            size_t got = 0; while (got < n) { int k = _read(e->crt, (char*)r + got, (unsigned)std::min<size_t>(n - got, 1 << 30)); if (k <= 0) break; got += k; }
            _lseeki64(e->crt, cur, SEEK_SET);
        }
    }
    return r;
}
static int w_munmap(void* a, size_t n) {
    std::lock_guard<std::mutex> lk(g_map_m);
    auto it = g_maps.find((u64)a);
    if (it != g_maps.end() && n >= it->second) { VirtualFree(a, 0, MEM_RELEASE); g_maps.erase(it); return 0; }
    VirtualFree(a, n, MEM_DECOMMIT);
    return 0;
}

// ------------------------------------------------------------------ resolver
const char* hle_host_redirect(const char* n);
struct GHostent { char* name; char** aliases; i32 addrtype, length; char** addr_list; };
struct HostBuf { GHostent h; std::string name; std::vector<std::string> addrs; std::vector<char*> ptrs; char* noalias = nullptr; };
static thread_local HostBuf tl_host;
static GHostent* w_gethostbyname(const char* n) {
    if (getenv("OAC_NETTRACE")) { extern int g_trace_tid; g_trace_tid = cur_thread()->id; }
    n = hle_host_redirect(n);
    hostent* h = gethostbyname(n);
    logf("[t%d] gethostbyname(%s) -> %s", cur_thread()->id, n ? n : "null", h && h->h_addr_list[0] ? inet_ntoa(*(in_addr*)h->h_addr_list[0]) : "NULL");
    if (!h) { seterr(L_ENOENT); return nullptr; }
    HostBuf& b = tl_host;
    b.name = h->h_name ? h->h_name : ""; b.addrs.clear(); b.ptrs.clear();
    for (int i = 0; h->h_addr_list[i]; i++) b.addrs.emplace_back(h->h_addr_list[i], h->h_length);
    for (auto& s : b.addrs) b.ptrs.push_back(s.data());
    b.ptrs.push_back(nullptr);
    b.h.name = b.name.data(); b.h.aliases = &b.noalias; b.h.addrtype = map_af_out(h->h_addrtype); b.h.length = h->h_length; b.h.addr_list = b.ptrs.data();
    return &b.h;
}
struct GAddrinfo { i32 flags, family, socktype, protocol; u32 addrlen; u32 pad; char* canonname; void* addr; GAddrinfo* next; };
static void w_getaddrinfo(JitCtx& c) {
    const char* node = hle_host_redirect((const char*)c.x(0)); const char* svc = (const char*)c.x(1);
    auto* gh = (GAddrinfo*)c.x(2); auto** res = (GAddrinfo**)c.x(3);
    addrinfo hints{}, *hr = nullptr;
    if (gh) { hints.ai_flags = gh->flags & 0xff; hints.ai_family = map_af_in(gh->family); hints.ai_socktype = gh->socktype; hints.ai_protocol = gh->protocol; }
    logf("getaddrinfo(%s, %s)", node ? node : "null", svc ? svc : "null");
    int r = getaddrinfo(node, svc, gh ? &hints : nullptr, &hr);
    if (r != 0) { c.ret((u64)(i64)(r == WSAHOST_NOT_FOUND || r == EAI_NONAME ? -2 : -3)); return; }   // EAI_NONAME / EAI_AGAIN (bionic)
    GAddrinfo* head = nullptr; GAddrinfo** tail = &head;
    for (addrinfo* a = hr; a; a = a->ai_next) {
        auto* b = (GAddrinfo*)calloc(1, sizeof(GAddrinfo) + a->ai_addrlen);
        b->flags = a->ai_flags; b->family = map_af_out(a->ai_family); b->socktype = a->ai_socktype; b->protocol = a->ai_protocol;
        b->addrlen = (u32)a->ai_addrlen; b->addr = (void*)(b + 1); memcpy(b->addr, a->ai_addr, a->ai_addrlen);
        ((u16*)b->addr)[0] = (u16)map_af_out(a->ai_addr->sa_family);
        b->canonname = a->ai_canonname ? _strdup(a->ai_canonname) : nullptr;
        *tail = b; tail = &b->next;
    }
    freeaddrinfo(hr);
    *res = head; c.ret(0);
}
static void w_freeaddrinfo(GAddrinfo* a) { while (a) { auto* n = a->next; free(a->canonname); free(a); a = n; } }
struct GProtoent { char* name; char** aliases; i32 proto; };
static GProtoent* w_getprotobyname(const char* n) {
    static thread_local GProtoent p; static thread_local char* none = nullptr; static thread_local std::string nm;
    int v = strcmp(n, "tcp") == 0 ? 6 : strcmp(n, "udp") == 0 ? 17 : strcmp(n, "icmp") == 0 ? 1 : strcmp(n, "ip") == 0 ? 0 : -1;
    if (v < 0) return nullptr;
    nm = n; p.name = nm.data(); p.aliases = &none; p.proto = v; return &p;
}
static u32 w_inet_addr(const char* s) { return inet_addr(s); }
static char* w_inet_ntoa(u32 a) { in_addr ia; ia.s_addr = a; return inet_ntoa(ia); }

static int w_getpid() { return _getpid(); }
static int w_sched_yield() { SwitchToThread(); return 0; }
static u32 w_umask(u32) { return 022; }

void hle_register_os_win() {
    WSADATA wd; WSAStartup(MAKEWORD(2, 2), &wd);
    fd_init();
#define WF(n, f) hle_regw(n, f)
    WF("mmap", w_mmap); WF("munmap", w_munmap);
    hle_reg("open", w_open); WF("close", w_close); WF("read", w_read); WF("write", w_write); WF("lseek", w_lseek); WF("pread", w_pread);
    WF("stat", w_stat); WF("fstat", w_fstat); WF("access", w_access);
    WF("chdir", w_chdir); WF("rename", w_rename); WF("remove", w_unlink); WF("unlink", w_unlink); WF("mkstemp", w_mkstemp);
    hle_reg("fcntl", w_fcntl); hle_reg("ioctl", w_ioctl);
    WF("pipe", w_pipe); WF("poll", w_poll); WF("select", w_select);
    WF("epoll_create", w_epoll_create); WF("epoll_create1", w_epoll_create1); WF("epoll_ctl", w_epoll_ctl); WF("epoll_wait", w_epoll_wait);
    WF("eventfd", w_eventfd);
    WF("socket", w_socket); WF("connect", w_connect); WF("bind", w_bind); WF("listen", w_listen); WF("accept", w_accept);
    WF("getpeername", w_getpeername); WF("getsockname", w_getsockname); WF("getsockopt", w_getsockopt); WF("setsockopt", w_setsockopt);
    WF("send", w_send); WF("recv", w_recv); WF("sendto", w_sendto); WF("recvfrom", w_recvfrom); WF("sendmsg", w_sendmsg); WF("recvmsg", w_recvmsg);
    WF("shutdown", w_shutdown);
    hle_reg("getaddrinfo", w_getaddrinfo); WF("freeaddrinfo", w_freeaddrinfo); WF("gethostbyname", w_gethostbyname);
    WF("getprotobyname", w_getprotobyname); WF("inet_addr", w_inet_addr); WF("inet_ntoa", w_inet_ntoa);
    hle_regw("gethostname", +[](char* b, size_t n) { strncpy(b, "localhost", n); return 0; });
    WF("getpid", w_getpid); WF("sched_yield", w_sched_yield); WF("umask", w_umask);
#undef WF
}
#endif
