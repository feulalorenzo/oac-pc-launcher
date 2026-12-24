// macOS host layer for the bionic libc HLE. Files, sockets and descriptors are the host's own; what differs from
// Linux is translated here: errno, address families, socket options and flags, struct layouts. eventfd and epoll,
// which macOS lacks, are made with a socket pair and poll().
#ifdef __APPLE__
#include <algorithm>
#include <arpa/inet.h>
#include <cerrno>
#include <csignal>
#include <fcntl.h>
#include <filesystem>
#include <map>
#include <memory>
#include <mutex>
#include <netdb.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <sched.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <sys/select.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <thread>
#include <unistd.h>
#include "hle.h"

namespace fs = std::filesystem;

// ------------------------------------------------------------------ errno
// 1..34 are the same on both systems, except 11
static const struct { int mac, lin; } kErr[] = {
    {EAGAIN, 11}, {EDEADLK, 35}, {EINPROGRESS, 115}, {EALREADY, 114}, {ENOTSOCK, 88}, {EDESTADDRREQ, 89}, {EMSGSIZE, 90},
    {EPROTOTYPE, 91}, {ENOPROTOOPT, 92}, {EPROTONOSUPPORT, 93}, {ESOCKTNOSUPPORT, 94}, {EOPNOTSUPP, 95}, {ENOTSUP, 95},
    {EPFNOSUPPORT, 96}, {EAFNOSUPPORT, 97}, {EADDRINUSE, 98}, {EADDRNOTAVAIL, 99}, {ENETDOWN, 100}, {ENETUNREACH, 101},
    {ENETRESET, 102}, {ECONNABORTED, 103}, {ECONNRESET, 104}, {ENOBUFS, 105}, {EISCONN, 106}, {ENOTCONN, 107},
    {ESHUTDOWN, 108}, {ETIMEDOUT, 110}, {ECONNREFUSED, 111}, {ELOOP, 40}, {ENAMETOOLONG, 36}, {EHOSTDOWN, 112},
    {EHOSTUNREACH, 113}, {ENOTEMPTY, 39}, {ENOSYS, 38}, {EILSEQ, 84}, {EOVERFLOW, 75}, {ENOLCK, 37}, {ESTALE, 116}, {EDQUOT, 122}};
int errno_host_to_linux(int e) { for (auto& p : kErr) if (p.mac == e) return p.lin; return e; }
int errno_linux_to_host(int e) { for (auto& p : kErr) if (p.lin == e) return p.mac; return e; }
static int fail(int host_errno) { errno = host_errno; return -1; }

// ------------------------------------------------------------------ descriptors that are not only the host's
struct EventFd { int peer; bool semaphore; std::mutex m; u64 counter = 0; bool pending = false; };
struct EpollItem { u32 events; u64 data; bool disabled = false; };
struct EpollSet { std::mutex m; std::map<int, EpollItem> items; };
static std::mutex g_fd_m;
static std::map<int, std::shared_ptr<EventFd>> g_events;
static std::map<int, std::shared_ptr<EpollSet>> g_epolls;
static std::map<int, bool> g_connecting;      // connect() in progress on a non-blocking socket
template <class T> static std::shared_ptr<T> find(std::map<int, std::shared_ptr<T>>& m, int fd) {
    std::lock_guard<std::mutex> lk(g_fd_m);
    auto it = m.find(fd); return it == m.end() ? nullptr : it->second;
}
static bool is_nonblock(int fd) { int f = ::fcntl(fd, F_GETFL); return f >= 0 && (f & O_NONBLOCK); }
static void set_nonblock(int fd, bool on) { int f = ::fcntl(fd, F_GETFL); if (f >= 0) ::fcntl(fd, F_SETFL, on ? f | O_NONBLOCK : f & ~O_NONBLOCK); }
static void set_cloexec(int fd) { ::fcntl(fd, F_SETFD, FD_CLOEXEC); }

static int m_eventfd(unsigned v, int fl) {
    int s[2]; if (::socketpair(AF_UNIX, SOCK_STREAM, 0, s)) return -1;
    set_cloexec(s[0]); set_cloexec(s[1]); set_nonblock(s[1], true);
    if (fl & 04000) set_nonblock(s[0], true);
    auto e = std::make_shared<EventFd>(); e->peer = s[1]; e->semaphore = fl & 1; e->counter = v;
    if (v) { char one = 1; ::write(s[1], &one, 1); e->pending = true; }
    std::lock_guard<std::mutex> lk(g_fd_m);
    g_events[s[0]] = e; return s[0];
}
static i64 event_read(int fd, EventFd& e, void* buf, size_t n) {
    if (n < 8) return fail(EINVAL);
    for (;;) {
        {
            std::lock_guard<std::mutex> lk(e.m);
            if (e.counter) {
                u64 v = e.semaphore ? 1 : e.counter;
                e.counter -= v;
                if (!e.counter && e.pending) { char one; ::recv(fd, &one, 1, MSG_DONTWAIT); e.pending = false; }
                memcpy(buf, &v, 8); return 8;
            }
        }
        if (is_nonblock(fd)) return fail(EAGAIN);
        pollfd p{fd, POLLIN, 0}; ::poll(&p, 1, 100);
    }
}
static i64 event_write(EventFd& e, const void* buf, size_t n) {
    if (n < 8) return fail(EINVAL);
    u64 v; memcpy(&v, buf, 8);
    std::lock_guard<std::mutex> lk(e.m);
    e.counter += v;
    if (e.counter && !e.pending) { char one = 1; ::write(e.peer, &one, 1); e.pending = true; }
    return 8;
}

// ------------------------------------------------------------------ files
struct BionicStat {
    u64 st_dev, st_ino; u32 st_mode, st_nlink, st_uid, st_gid; u64 st_rdev, pad1; i64 st_size; i32 st_blksize, pad2; i64 st_blocks;
    i64 at_s, at_ns, mt_s, mt_ns, ct_s, ct_ns; u32 u4, u5;
};
static_assert(sizeof(BionicStat) == 128);
static void to_bionic(const struct stat& s, BionicStat* b) {
    memset(b, 0, sizeof *b);
    b->st_dev = (u64)s.st_dev; b->st_ino = s.st_ino; b->st_mode = s.st_mode; b->st_nlink = s.st_nlink;
    b->st_uid = s.st_uid; b->st_gid = s.st_gid; b->st_rdev = (u64)s.st_rdev; b->st_size = s.st_size;
    b->st_blksize = s.st_blksize; b->st_blocks = s.st_blocks;
    b->at_s = s.st_atimespec.tv_sec; b->at_ns = s.st_atimespec.tv_nsec; b->mt_s = s.st_mtimespec.tv_sec; b->mt_ns = s.st_mtimespec.tv_nsec;
    b->ct_s = s.st_ctimespec.tv_sec; b->ct_ns = s.st_ctimespec.tv_nsec;
}
static void m_open(JitCtx& c) {
    const char* p = (const char*)c.x(0); int fl = (int)c.x(1);
    std::string hp = map_path(p);
    if (fl & 0100) { std::error_code ec; fs::create_directories(fs::path(hp).parent_path(), ec); }
    int f = (fl & 3) | O_CLOEXEC;
    if (fl & 0100) f |= O_CREAT; if (fl & 0200) f |= O_EXCL; if (fl & 01000) f |= O_TRUNC; if (fl & 02000) f |= O_APPEND;
    if (fl & 04000) f |= O_NONBLOCK; if (fl & 040000) f |= O_DIRECTORY;
    int r = ::open(hp.c_str(), f, (mode_t)c.x(2));
    if (r < 0) { errno_to_guest(c); logf("open(%s) failed", p); }
    c.ret((u64)(i64)r);
}
static int m_close(int fd) {
    hle_probe_closed(fd);
    std::shared_ptr<EventFd> e;
    {
        std::lock_guard<std::mutex> lk(g_fd_m);
        if (auto it = g_events.find(fd); it != g_events.end()) { e = it->second; g_events.erase(it); }
        g_epolls.erase(fd); g_connecting.erase(fd);
        // Linux takes a closed descriptor out of the epoll sets by itself
        for (auto& [k, s] : g_epolls) { std::lock_guard<std::mutex> l2(s->m); s->items.erase(fd); }
    }
    if (e) ::close(e->peer);
    return ::close(fd);
}
static int m_stat(const char* p, BionicStat* b) { struct stat s; int r = ::stat(map_path(p).c_str(), &s); if (r == 0) to_bionic(s, b); return r; }
static int m_fstat(int fd, BionicStat* b) { struct stat s; int r = ::fstat(fd, &s); if (r == 0) to_bionic(s, b); return r; }
static int m_access(const char* p, int m) { return ::access(map_path(p).c_str(), m); }
static int m_chdir(const char* p) { return ::chdir(map_path(p).c_str()); }
static int m_rename(const char* a, const char* b) { return ::rename(map_path(a).c_str(), map_path(b).c_str()); }
static int m_remove(const char* a) { return ::remove(map_path(a).c_str()); }
static int m_unlink(const char* a) { return ::unlink(map_path(a).c_str()); }
static int m_mkstemp(char* t) {
    std::string hp = map_path(t); int fd = ::mkstemp(hp.data());
    size_t n = strlen(t); if (fd >= 0 && n >= 6) memcpy(t + n - 6, hp.data() + hp.size() - 6, 6);
    return fd;
}

// ------------------------------------------------------------------ sockets
static int af_in(int af) { return af == 10 ? AF_INET6 : af; }
static int af_out(int af) { return af == AF_INET6 ? 10 : af; }
// a sockaddr starts with u16 family on Linux, with u8 length and u8 family here
struct Addr {
    sockaddr_storage ss{}; socklen_t len = 0;
    Addr() { len = sizeof ss; }
    Addr(const void* a, u32 l) {
        if (!a) return;
        len = std::min<u32>(l, sizeof ss); memcpy(&ss, a, len);
        u16 fam; memcpy(&fam, a, 2); ss.ss_family = (sa_family_t)af_in(fam); ss.ss_len = (u8)len;
    }
    sockaddr* sa() { return (sockaddr*)&ss; }
    const sockaddr* ptr() const { return len ? (const sockaddr*)&ss : nullptr; }
    void out(void* a, u32* l) const {
        if (!a || !l) return;
        sockaddr_storage t = ss; u16 fam = (u16)af_out(ss.ss_family); memcpy(&t, &fam, 2);
        memcpy(a, &t, std::min<u32>(*l, len)); *l = len;
    }
};
static int msg_flags(int f) {
    int r = f & 7;      // OOB, PEEK, DONTROUTE
    if (f & 0x20) r |= MSG_TRUNC; if (f & 0x40) r |= MSG_DONTWAIT; if (f & 0x100) r |= MSG_WAITALL;
    return r;           // MSG_NOSIGNAL: SIGPIPE is off for the whole program
}
static bool netlog() { static bool v = getenv("OAC_NETLOG") != nullptr; return v; }

static int m_socket(int d, int t, int p) {
    int r = ::socket(af_in(d), t & 0xf, p); int e = errno;
    if (r >= 0) { set_cloexec(r); if (t & 04000) set_nonblock(r, true); }
    for (int old : hle_probe_socket_created(r, (t & 0xf) == 2)) m_close(old);
    errno = e; return r;
}
static int m_connect(int fd, const void* a, u32 l) {
    Addr h(a, l);
    if (h.ss.ss_family == AF_INET) {
        extern void hle_connect_redirect(u32*, u16*);
        auto* s = (sockaddr_in*)&h.ss; u32 ip = s->sin_addr.s_addr; u16 port = s->sin_port;
        hle_connect_redirect(&ip, &port); s->sin_addr.s_addr = ip; s->sin_port = port;
    }
    int r = ::connect(fd, h.sa(), h.len), e = errno;
    if (r && e == EINPROGRESS) { std::lock_guard<std::mutex> lk(g_fd_m); g_connecting[fd] = true; }
    if (h.ss.ss_family == AF_INET) {
        auto* s = (sockaddr_in*)&h.ss; char b[64]; inet_ntop(AF_INET, &s->sin_addr, b, sizeof b);
        logf("connect(%d, %s:%d) -> %d errno %d", fd, b, ntohs(s->sin_port), r, r ? errno_host_to_linux(e) : 0);
    }
    errno = e; return r;
}
static int m_bind(int fd, const void* a, u32 l) { Addr h(a, l); return ::bind(fd, h.sa(), h.len); }
static int m_accept(int fd, void* a, u32* l) {
    Addr h; int r = ::accept(fd, h.sa(), &h.len);
    if (r >= 0) { set_cloexec(r); set_nonblock(r, false); h.out(a, l); }    // (here it takes O_NONBLOCK from the listener)
    return r;
}
static int m_getpeername(int fd, void* a, u32* l) { Addr h; int r = ::getpeername(fd, h.sa(), &h.len); if (!r) h.out(a, l); return r; }
static int m_getsockname(int fd, void* a, u32* l) { Addr h; int r = ::getsockname(fd, h.sa(), &h.len); if (!r) h.out(a, l); return r; }

// Linux answers EAGAIN to a send/recv on a socket that is still connecting, macOS ENOTCONN, which the game's TLS
// code takes for a broken connection. `op` is the call; it is repeated when the connection is ready meanwhile.
template <class F> static i64 sock_io(int fd, F op) {
    for (int turn = 0;; turn++) {
        i64 r = op();
        if (r >= 0 || errno != ENOTCONN) return r;
        { std::lock_guard<std::mutex> lk(g_fd_m); if (!g_connecting.count(fd)) return fail(ENOTCONN); }
        pollfd p{fd, POLLOUT, 0};
        if (::poll(&p, 1, 0) <= 0) return fail(EAGAIN);
        int so = 0; socklen_t n = sizeof so; ::getsockopt(fd, SOL_SOCKET, SO_ERROR, &so, &n);
        if (so || turn) { std::lock_guard<std::mutex> lk(g_fd_m); g_connecting.erase(fd); return fail(so ? so : ENOTCONN); }
    }
}
static i64 m_send(int fd, const void* b, size_t n, int fl) {
    i64 r = sock_io(fd, [&] { return ::send(fd, b, n, msg_flags(fl)); }); int e = errno;
    if (netlog()) logf("send(%d,%zu) -> %lld e%d", fd, n, (long long)r, r < 0 ? errno_host_to_linux(e) : 0);
    errno = e; return r;
}
static i64 m_recv(int fd, void* b, size_t n, int fl) {
    i64 r = sock_io(fd, [&] { return ::recv(fd, b, n, msg_flags(fl)); }); int e = errno;
    if (netlog()) logf("recv(%d,%zu) -> %lld e%d", fd, n, (long long)r, r < 0 ? errno_host_to_linux(e) : 0);
    errno = e; return r;
}
static i64 m_read(int fd, void* b, size_t n) {
    if (auto e = find(g_events, fd)) return event_read(fd, *e, b, n);
    return sock_io(fd, [&] { return ::read(fd, b, n); });
}
static i64 m_write(int fd, const void* b, size_t n) {
    if (auto e = find(g_events, fd)) return event_write(*e, b, n);
    return sock_io(fd, [&] { return ::write(fd, b, n); });
}
static i64 m_sendto(int fd, const void* b, size_t n, int fl, const void* a, u32 l) {
    Addr h(a, l); return ::sendto(fd, b, n, msg_flags(fl), h.ptr(), h.len);
}
static i64 m_recvfrom(int fd, void* b, size_t n, int fl, void* a, u32* l) {
    if (!a) return m_recv(fd, b, n, fl);
    Addr h; i64 r = ::recvfrom(fd, b, n, msg_flags(fl), h.sa(), &h.len); if (r >= 0) h.out(a, l); return r;
}
struct GMsghdr { void* name; u32 namelen, pad; iovec* iov; u64 iovlen; void* control; u64 controllen; i32 flags; };
static i64 m_sendmsg(int fd, const GMsghdr* m, int fl) {
    Addr h(m->name, m->namelen); msghdr k{};
    k.msg_name = (void*)h.ptr(); k.msg_namelen = h.len; k.msg_iov = m->iov; k.msg_iovlen = (int)m->iovlen;
    return ::sendmsg(fd, &k, msg_flags(fl));
}
static i64 m_recvmsg(int fd, GMsghdr* m, int fl) {
    Addr h; msghdr k{};
    if (m->name) { k.msg_name = &h.ss; k.msg_namelen = h.len; }
    k.msg_iov = m->iov; k.msg_iovlen = (int)m->iovlen;
    i64 r = ::recvmsg(fd, &k, msg_flags(fl));
    if (r < 0) return r;
    if (m->name) { h.len = k.msg_namelen; h.out(m->name, &m->namelen); }
    m->controllen = 0; m->flags = (k.msg_flags & MSG_TRUNC) ? 0x20 : 0;
    return r;
}
static bool map_sockopt(int& lvl, int& opt) {
    struct M { int lin, mac; };
    static const M sol[] = {{1, SO_DEBUG}, {2, SO_REUSEADDR}, {3, SO_TYPE}, {4, SO_ERROR}, {5, SO_DONTROUTE}, {6, SO_BROADCAST}, {7, SO_SNDBUF},
                            {8, SO_RCVBUF}, {9, SO_KEEPALIVE}, {10, SO_OOBINLINE}, {13, SO_LINGER}, {15, SO_REUSEPORT}, {18, SO_RCVLOWAT},
                            {19, SO_SNDLOWAT}, {20, SO_RCVTIMEO}, {21, SO_SNDTIMEO}};
    static const M tcp[] = {{1, TCP_NODELAY}, {2, TCP_MAXSEG}, {4, TCP_KEEPALIVE}, {5, TCP_KEEPINTVL}, {6, TCP_KEEPCNT}};
    static const M ip[] = {{1, IP_TOS}, {2, IP_TTL}, {32, IP_MULTICAST_IF}, {33, IP_MULTICAST_TTL}, {34, IP_MULTICAST_LOOP}};
    static const M ip6[] = {{26, IPV6_V6ONLY}};
    auto in = [&](auto& t) { for (auto& m : t) if (m.lin == opt) { opt = m.mac; return true; } return false; };
    if (lvl == 1) { lvl = SOL_SOCKET; return in(sol); }
    if (lvl == IPPROTO_TCP) return in(tcp);
    if (lvl == IPPROTO_IP) return in(ip);
    if (lvl == IPPROTO_IPV6) return in(ip6);
    return false;
}
static bool is_timeo(int lvl, int opt) { return lvl == SOL_SOCKET && (opt == SO_RCVTIMEO || opt == SO_SNDTIMEO); }
static int m_setsockopt(int fd, int lvl, int opt, const void* v, u32 l) {
    if (!map_sockopt(lvl, opt)) return 0;       // unknown options are accepted silently
    if (is_timeo(lvl, opt) && l >= 16) {
        const i64* g = (const i64*)v; timeval tv{(time_t)g[0], (suseconds_t)g[1]};
        return ::setsockopt(fd, lvl, opt, &tv, sizeof tv);
    }
    return ::setsockopt(fd, lvl, opt, v, l);
}
static int m_getsockopt(int fd, int lvl, int opt, void* v, u32* l) {
    if (!map_sockopt(lvl, opt)) { if (v && l && *l >= 4) { *(int*)v = 0; *l = 4; } return 0; }
    if (is_timeo(lvl, opt) && *l >= 16) {
        timeval tv{}; socklen_t n = sizeof tv; if (::getsockopt(fd, lvl, opt, &tv, &n)) return -1;
        ((i64*)v)[0] = tv.tv_sec; ((i64*)v)[1] = tv.tv_usec; *l = 16; return 0;
    }
    if (::getsockopt(fd, lvl, opt, v, l)) return -1;
    if (lvl == SOL_SOCKET && opt == SO_ERROR && *l >= 4) *(int*)v = errno_host_to_linux(*(int*)v);
    return 0;
}

static void m_fcntl(JitCtx& c) {
    int fd = (int)c.x(0), cmd = (int)c.x(1), r = 0; u64 arg = c.x(2);
    switch (cmd) {
    case 1: r = ::fcntl(fd, F_GETFD); break;
    case 2: r = ::fcntl(fd, F_SETFD, (int)arg); break;
    case 3: r = ::fcntl(fd, F_GETFL); if (r >= 0) r = (r & 3) | (r & O_NONBLOCK ? 04000 : 0) | (r & O_APPEND ? 02000 : 0); break;
    case 4: r = ::fcntl(fd, F_SETFL, (arg & 04000 ? O_NONBLOCK : 0) | (arg & 02000 ? O_APPEND : 0)); break;
    default: logf("fcntl cmd %d", cmd);
    }
    if (r < 0) errno_to_guest(c);
    c.ret((u64)(i64)r);
}
static void m_ioctl(JitCtx& c) {
    int fd = (int)c.x(0); u32 req = (u32)c.x(1); void* arg = (void*)c.x(2);
    hle_probe_ioctl(fd, req);
    int r = req == 0x541B ? ::ioctl(fd, FIONREAD, arg) : req == 0x5421 ? ::ioctl(fd, FIONBIO, arg) : fail(EINVAL);
    if (r < 0) errno_to_guest(c);
    c.ret((u64)(i64)r);
}

// ------------------------------------------------------------------ select / poll / epoll
static int m_select(int n, fd_set* r, fd_set* w, fd_set* x, i64* tv) {      // (the sets have the same bits on both systems)
    timeval t; if (tv) { t.tv_sec = (time_t)tv[0]; t.tv_usec = (suseconds_t)tv[1]; }
    return ::select(n, r, w, x, tv ? &t : nullptr);
}
struct GPollfd { i32 fd; i16 events, revents; };
static int m_poll(GPollfd* p, u64 n, int timeout) {
    std::vector<pollfd> h(n);
    for (u64 i = 0; i < n; i++) {
        short e = p[i].events;      // IN, PRI, OUT, RDNORM and RDBAND have the same value
        h[i] = {p[i].fd, (short)((e & 0xc7) | (e & 0x100 ? POLLWRNORM : 0) | (e & 0x200 ? POLLWRBAND : 0)), 0};
    }
    int r = ::poll(h.data(), (nfds_t)n, timeout), e = errno;
    for (u64 i = 0; r >= 0 && i < n; i++) {
        short re = h[i].revents, g = re & (0xc7 | POLLERR | POLLHUP | POLLNVAL);
        if ((re & POLLOUT) && (p[i].events & 0x100)) g |= 0x100;
        if (re & POLLIN) g &= ~POLLHUP;     // the peer has finished sending: for Linux this is only POLLIN
        p[i].revents = g;
    }
    if (netlog() && (r || timeout)) logf("poll(n=%d fd0=%d ev=%x t=%d) -> %d re=%x", (int)n, n ? p[0].fd : -1, n ? p[0].events : 0, timeout, r, n ? p[0].revents : 0);
    errno = e; return r;
}
static int m_epoll_create1(int) {
    int fd = ::open("/dev/null", O_RDONLY | O_CLOEXEC);      // only its number is used
    if (fd < 0) return -1;
    std::lock_guard<std::mutex> lk(g_fd_m);
    g_epolls[fd] = std::make_shared<EpollSet>(); return fd;
}
struct GEpollEvent { u32 events, pad; u64 data; };
static int m_epoll_ctl(int ep, int op, int fd, GEpollEvent* ev) {
    auto s = find(g_epolls, ep); if (!s) return fail(EBADF);
    std::lock_guard<std::mutex> lk(s->m);
    bool there = s->items.count(fd);
    switch (op) {
    case 1: if (there) return fail(EEXIST); s->items[fd] = {ev->events, ev->data}; return 0;
    case 2: if (!there) return fail(ENOENT); s->items[fd] = {ev->events, ev->data}; return 0;
    case 3: if (!there) return fail(ENOENT); s->items.erase(fd); return 0;
    default: return fail(EINVAL);
    }
}
static int m_epoll_wait(int ep, GEpollEvent* out, int maxev, int timeout) {
    auto s = find(g_epolls, ep); if (!s) return fail(EBADF);
    using clk = std::chrono::steady_clock;
    auto end = clk::now() + std::chrono::milliseconds(std::max(timeout, 0));
    for (;;) {
        std::vector<GPollfd> p;
        { std::lock_guard<std::mutex> lk(s->m); for (auto& [fd, it] : s->items) if (!it.disabled) p.push_back({fd, (i16)(it.events & 0x3ff), 0}); }
        // in short turns: another thread may change the set while this one waits
        int left = timeout < 0 ? 50 : (int)std::chrono::duration_cast<std::chrono::milliseconds>(end - clk::now()).count();
        int r = m_poll(p.data(), p.size(), std::clamp(left, 0, 50));
        if (r < 0) return r;
        int n = 0;
        std::lock_guard<std::mutex> lk(s->m);
        for (auto& q : p) {
            if (!q.revents || n >= maxev) continue;
            auto it = s->items.find(q.fd); if (it == s->items.end()) continue;
            out[n++] = {(u32)(u16)q.revents, 0, it->second.data};
            if (it->second.events & (1u << 30)) it->second.disabled = true;     // EPOLLONESHOT
        }
        if (n || (timeout >= 0 && clk::now() >= end)) return n;
    }
}

// ------------------------------------------------------------------ mmap
// The game counts pages of 4 KB, Apple chips have pages of 16 KB: what is not aligned to the host's pages is read
// into memory instead of mapped.
static void* m_mmap(void* a, size_t n, int, int flags, int fd, i64 off) {
    const u64 pg = (u64)getpagesize(); const int rw = PROT_READ | PROT_WRITE; const bool file = !(flags & 0x20) && fd >= 0;
    void* r;
    if ((flags & 0x10) && a) {          // MAP_FIXED, inside memory that is already there
        u64 lo = (u64)a & ~(pg - 1), hi = ((u64)a + n + pg - 1) & ~(pg - 1);
        if (::mprotect((void*)lo, hi - lo, rw) != 0) return MAP_FAILED;
        memset(a, 0, n); r = a;
    } else {
        if (file && off % (i64)pg == 0) return ::mmap(nullptr, n, rw, MAP_PRIVATE, fd, off);
        r = ::mmap(nullptr, n, rw, MAP_PRIVATE | MAP_ANON, -1, 0);
        if (r == MAP_FAILED) return r;
    }
    for (size_t got = 0; file && got < n;) { i64 k = ::pread(fd, (char*)r + got, n - got, off + (i64)got); if (k <= 0) break; got += (size_t)k; }
    return r;
}
static int m_munmap(void* a, size_t n) {        // only the whole pages of the host
    const u64 pg = (u64)getpagesize();
    u64 lo = ((u64)a + pg - 1) & ~(pg - 1), hi = (u64)a % pg == 0 ? (u64)a + n : ((u64)a + n) & ~(pg - 1);
    return hi > lo ? ::munmap((void*)lo, hi - lo) : 0;
}

// ------------------------------------------------------------------ resolver
const char* hle_host_redirect(const char* n);
struct GAddrinfo { i32 flags, family, socktype, protocol; u32 addrlen, pad; char* canonname; void* addr; GAddrinfo* next; };
static void m_getaddrinfo(JitCtx& c) {
    const char* node = hle_host_redirect((const char*)c.x(0)); const char* svc = (const char*)c.x(1);
    auto* gh = (GAddrinfo*)c.x(2); auto** res = (GAddrinfo**)c.x(3);
    addrinfo hints{}, *hr = nullptr;
    if (gh) { hints.ai_flags = gh->flags & 0xf; hints.ai_family = af_in(gh->family); hints.ai_socktype = gh->socktype; hints.ai_protocol = gh->protocol; }
    logf("getaddrinfo(%s, %s)", node ? node : "null", svc ? svc : "null");
    int r = ::getaddrinfo(node, svc, gh ? &hints : nullptr, &hr);
    if (r != 0) { c.ret((u64)(i64)r); return; }     // bionic has the BSD numbers for EAI_*
    GAddrinfo* head = nullptr; GAddrinfo** tail = &head;
    for (addrinfo* a = hr; a; a = a->ai_next) {
        auto* b = (GAddrinfo*)calloc(1, sizeof(GAddrinfo) + a->ai_addrlen);
        b->flags = a->ai_flags; b->family = af_out(a->ai_family); b->socktype = a->ai_socktype; b->protocol = a->ai_protocol;
        b->addrlen = a->ai_addrlen; b->addr = b + 1; memcpy(b->addr, a->ai_addr, a->ai_addrlen);
        u16 fam = (u16)af_out(a->ai_family); memcpy(b->addr, &fam, 2);
        b->canonname = a->ai_canonname ? strdup(a->ai_canonname) : nullptr;
        *tail = b; tail = &b->next;
    }
    ::freeaddrinfo(hr);
    *res = head; c.ret(0);
}
static void m_freeaddrinfo(GAddrinfo* a) { while (a) { auto* n = a->next; free(a->canonname); free(a); a = n; } }
static hostent* m_gethostbyname(const char* n) {        // (bionic: one answer for each thread; same struct)
    struct Copy { hostent h; std::string name; std::vector<std::string> addrs; std::vector<char*> list; char* noalias = nullptr; };
    static thread_local Copy cp; static std::mutex m;
    if (getenv("OAC_NETTRACE")) { extern int g_trace_tid; g_trace_tid = cur_thread()->id; }
    n = hle_host_redirect(n);
    std::lock_guard<std::mutex> lk(m);
    hostent* h = ::gethostbyname(n); char ip[64] = "NULL";
    if (h && h->h_addr_list[0]) inet_ntop(h->h_addrtype, h->h_addr_list[0], ip, sizeof ip);
    logf("[t%d] gethostbyname(%s) -> %s", cur_thread()->id, n ? n : "null", ip);
    if (!h) return nullptr;
    cp.name = h->h_name ? h->h_name : ""; cp.addrs.clear(); cp.list.clear();
    for (char** a = h->h_addr_list; *a; a++) cp.addrs.emplace_back(*a, h->h_length);
    for (auto& a : cp.addrs) cp.list.push_back(a.data());
    cp.list.push_back(nullptr);
    cp.h.h_name = cp.name.data(); cp.h.h_aliases = &cp.noalias; cp.h.h_addrtype = af_out(h->h_addrtype); cp.h.h_length = h->h_length;
    cp.h.h_addr_list = cp.list.data();
    return &cp.h;
}
static_assert(offsetof(hostent, h_addrtype) == 16 && offsetof(hostent, h_addr_list) == 24);
struct GProtoent { char* name; char** aliases; i32 proto; };
static GProtoent* m_getprotobyname(const char* n) {
    static thread_local GProtoent p; static thread_local char* none = nullptr; static thread_local std::string nm;
    int v = !strcmp(n, "tcp") ? 6 : !strcmp(n, "udp") ? 17 : !strcmp(n, "icmp") ? 1 : !strcmp(n, "ip") ? 0 : -1;
    if (v < 0) return nullptr;
    nm = n; p = {nm.data(), &none, v}; return &p;
}

void hle_register_os_mac() {
    ::signal(SIGPIPE, SIG_IGN);
    rlimit rl; if (getrlimit(RLIMIT_NOFILE, &rl) == 0 && rl.rlim_cur < 4096) { rl.rlim_cur = std::min<rlim_t>(4096, rl.rlim_max); setrlimit(RLIMIT_NOFILE, &rl); }  // 256 from the Finder
#define WF(n, f) hle_regw(n, f)
    WF("mmap", m_mmap); WF("munmap", m_munmap);
    hle_reg("open", m_open); WF("close", m_close); WF("read", m_read); WF("write", m_write);
    WF("lseek", +[](int fd, i64 o, int w) -> i64 { return ::lseek(fd, o, w); });
    WF("pread", +[](int fd, void* b, size_t n, i64 o) -> i64 { return ::pread(fd, b, n, o); });
    WF("stat", m_stat); WF("fstat", m_fstat); WF("access", m_access);
    WF("chdir", m_chdir); WF("rename", m_rename); WF("remove", m_remove); WF("unlink", m_unlink); WF("mkstemp", m_mkstemp);
    hle_reg("fcntl", m_fcntl); hle_reg("ioctl", m_ioctl);
    WF("pipe", +[](int* fds) { return ::pipe(fds); }); WF("poll", m_poll); WF("select", m_select);
    WF("epoll_create", m_epoll_create1); WF("epoll_create1", m_epoll_create1); WF("epoll_ctl", m_epoll_ctl); WF("epoll_wait", m_epoll_wait);
    WF("eventfd", m_eventfd);
    WF("socket", m_socket); WF("connect", m_connect); WF("bind", m_bind); WF("listen", +[](int fd, int n) { return ::listen(fd, n); }); WF("accept", m_accept);
    WF("getpeername", m_getpeername); WF("getsockname", m_getsockname); WF("getsockopt", m_getsockopt); WF("setsockopt", m_setsockopt);
    WF("send", m_send); WF("recv", m_recv); WF("sendto", m_sendto); WF("recvfrom", m_recvfrom); WF("sendmsg", m_sendmsg); WF("recvmsg", m_recvmsg);
    WF("shutdown", +[](int fd, int how) { return ::shutdown(fd, how); });
    hle_reg("getaddrinfo", m_getaddrinfo); WF("freeaddrinfo", m_freeaddrinfo); WF("gethostbyname", m_gethostbyname);
    WF("getprotobyname", m_getprotobyname); WF("inet_addr", +[](const char* s) -> u32 { return ::inet_addr(s); });
    WF("inet_ntoa", +[](u32 a) { in_addr i; i.s_addr = a; return ::inet_ntoa(i); });
    WF("gethostname", +[](char* b, size_t n) { strncpy(b, "localhost", n); return 0; });
    WF("getpid", +[]() -> int { return ::getpid(); }); WF("sched_yield", +[]() { return ::sched_yield(); });
    WF("umask", +[](u32 m) -> u32 { return ::umask((mode_t)m); });
    // the game has Linux numbers in hand
    WF("strerror", +[](int e) { return ::strerror(errno_linux_to_host(e)); });
    WF("strerror_r", +[](int e, char* b, size_t n) { snprintf(b, n, "%s", ::strerror(errno_linux_to_host(e))); return 0; });
#undef WF
}
#endif
