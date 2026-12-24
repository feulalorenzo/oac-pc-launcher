// Runs inside the launcher like the game does (oac --selftest libselftest.so): an ARM64 library for Android's libc.
// It tries what the game needs from the machine: translated code, threads, files, network, OpenGL ES 2.
//   clang --target=aarch64-linux-gnu -mno-outline-atomics -O2 -fPIC -ffreestanding -fno-math-errno -nostdlib -shared
//         -fuse-ld=lld -Wl,--hash-style=sysv -o libselftest.so selftest.c
#include <arm_neon.h>
#include <stdarg.h>
#include <stddef.h>
#include <stdint.h>
typedef uint8_t u8; typedef uint16_t u16; typedef uint32_t u32; typedef uint64_t u64; typedef int64_t i64;

// bionic (LP64)
extern void syslog(int, const char*, ...);
extern int snprintf(char*, size_t, const char*, ...), sscanf(const char*, const char*, ...);
extern void* malloc(size_t); extern void free(void*);
extern int memcmp(const void*, const void*, size_t), strcmp(const char*, const char*); extern size_t strlen(const char*);
extern int* __errno(void);
#define errno (*__errno())
extern void qsort(void*, size_t, size_t, int (*)(const void*, const void*));
extern int setjmp(u64*) __attribute__((returns_twice)); extern void longjmp(u64*, int) __attribute__((noreturn));
extern int pthread_create(u64*, const void*, void* (*)(void*), void*), pthread_join(u64, void**);
extern int pthread_mutex_lock(u64*), pthread_mutex_unlock(u64*), pthread_cond_wait(u64*, u64*), pthread_cond_broadcast(u64*);
extern int pthread_key_create(u32*, void*), pthread_setspecific(u32, void*); extern void* pthread_getspecific(u32);
extern void* fopen(const char*, const char*); extern int fclose(void*); extern size_t fread(void*, size_t, size_t, void*), fwrite(const void*, size_t, size_t, void*);
extern int open(const char*, int, ...), close(int), stat(const char*, void*), unlink(const char*);
extern i64 read(int, void*, size_t), write(int, const void*, size_t);
extern void* mmap(void*, size_t, int, int, int, i64); extern int munmap(void*, size_t);
extern int socket(int, int, int), bind(int, const void*, u32), listen(int, int), accept(int, void*, u32*), connect(int, const void*, u32);
extern int getsockname(int, void*, u32*), getsockopt(int, int, int, void*, u32*), setsockopt(int, int, int, const void*, u32), fcntl(int, int, ...);
extern i64 send(int, const void*, size_t, int), recv(int, void*, size_t, int);
struct pollfd { int fd; short events, revents; }; extern int poll(struct pollfd*, u64, int);
extern int select(int, u64*, u64*, u64*, i64*);
struct epoll_event { u32 events, pad; u64 data; };
extern int epoll_create1(int), epoll_ctl(int, int, int, struct epoll_event*), epoll_wait(int, struct epoll_event*, int, int), eventfd(u32, int);
struct addrinfo { int flags, family, socktype, protocol; u32 addrlen; char* canon; u16* addr; struct addrinfo* next; };
extern int getaddrinfo(const char*, const char*, const struct addrinfo*, struct addrinfo**); extern void freeaddrinfo(struct addrinfo*);
extern int usleep(u32), clock_gettime(int, i64*);
extern double pow(double, double), sin(double);

static int bad;
#define CHECK(x) do { if (!(x)) { bad++; syslog(3, "FAILED line %d: %s (errno %d)", __LINE__, #x, errno); } } while (0)
#define PART(n) syslog(6, "selftest: %s", n)

// ------------------------------------------------------------------ code
static volatile float vf = 2.0f; static volatile double vd = 10.0; static volatile u64 vu = 1000003;
static int cmp_int(const void* a, const void* b) { int x = *(const int*)a, y = *(const int*)b; return x < y ? -1 : x > y; }
static u64 crc_like(const u8* p, size_t n) { u64 h = 14695981039346656037ull; while (n--) { h ^= *p++; h *= 1099511628211ull; } return h; }
static void test_code(void) {
    PART("code");
    CHECK(__builtin_sqrtf(vf) > 1.41421f && __builtin_sqrtf(vf) < 1.41422f);
    CHECK((int)(vd / 3.0 * 1000) == 3333 && (i64)(-vd * 1.55) == -15 && (u32)(vd * 1e8) == 1000000000u);
    CHECK(vu * vu % 1000 == 9 && (vu << 13 | vu >> 51) == 8192024576ull && __builtin_clzll(vu) == 44);
    CHECK((u64)((unsigned __int128)(vu << 40) * (vu << 40) >> 64) == 65536393216589824ull);
    CHECK(crc_like((const u8*)"hello", 5) == 0xa430d84680aabd0bull);
    float a[4] = {1, 2, 3, 4}, r[4]; float32x4_t q = vld1q_f32(a);
    vst1q_f32(r, vmlaq_n_f32(vrev64q_f32(q), q, vf)); CHECK(r[0] == 4 && r[1] == 5 && r[2] == 10 && r[3] == 11);
    u8 t[16], idx[16]; for (int i = 0; i < 16; i++) { t[i] = (u8)(i * 7); idx[i] = (u8)(15 - i); }
    vst1q_u8(t, vqtbl1q_u8(vld1q_u8(t), vld1q_u8(idx))); CHECK(t[0] == 105 && t[15] == 0);
    u64 g[2] = {5, ~0ull}, h[2] = {vu, 7}, m[2];
    vst1q_u64(m, vcgtq_u64(vld1q_u64(g), vld1q_u64(h))); CHECK(m[0] == 0 && m[1] == ~0ull);     // CMHI .2D
    vst1q_u64(m, (uint64x2_t)vcgtq_s64(vld1q_s64((i64*)g), vld1q_s64((i64*)h))); CHECK(m[0] == 0 && m[1] == 0);
    static int v[2000]; u32 s = 1; for (int i = 0; i < 2000; i++) { s = s * 1103515245 + 12345; v[i] = (int)(s >> 8) - (1 << 22); }
    qsort(v, 2000, 4, cmp_int);         // calls this code back from the host
    int ok = 1; for (int i = 1; i < 2000; i++) ok &= v[i - 1] <= v[i]; CHECK(ok);
    static u64 jb[64]; volatile int n = 0; if (setjmp(jb) < 3) { n++; longjmp(jb, n); } CHECK(n == 3);
    CHECK(pow(2, 10) == 1024 && sin(0) == 0);
    char b[128]; snprintf(b, sizeof b, "%d %s %.3f %llx %5.1f|%-4d|", -7, "abc", vd / 4, 0xfeedfacecafeull, 2.25, 9);
    CHECK(!strcmp(b, "-7 abc 2.500 feedfacecafe   2.2|9   |"));
    int x; float f; char w[16]; CHECK(sscanf("12 3.5 word", "%d %f %15s", &x, &f, w) == 3 && x == 12 && f == 3.5f && !strcmp(w, "word"));
}

// ------------------------------------------------------------------ threads
// (aligned to 4 bytes only and across 16, as some of the game's are)
static u32 locks[32] __attribute__((aligned(16)));
#define mtx (*(u64*)(locks + 3))
#define cnd (*(u64*)(locks + 19))
static u32 key; static int atomic_n, plain_n, ready, go; static unsigned __int128 wide __attribute__((aligned(16)));
static void* worker(void* arg) {
    pthread_setspecific(key, arg);
    pthread_mutex_lock(&mtx); ready++; pthread_cond_broadcast(&cnd); while (!go) pthread_cond_wait(&cnd, &mtx); pthread_mutex_unlock(&mtx);
    for (int i = 0; i < 20000; i++) {
        __atomic_fetch_add(&atomic_n, 1, __ATOMIC_SEQ_CST);
        if (i % 20 == 0) { pthread_mutex_lock(&mtx); plain_n++; pthread_mutex_unlock(&mtx); }
        if (i % 50 == 0) {              // LDXP/STXP
            u64 lo, hi; u32 fail;
            do __asm__ volatile("ldaxp %0, %1, [%3]\n adds %0, %0, #1\n adc %1, %1, xzr\n stlxp %w2, %0, %1, [%3]" : "=&r"(lo), "=&r"(hi), "=&r"(fail) : "r"(&wide) : "cc", "memory"); while (fail);
        }
    }
    return (void*)((u64)pthread_getspecific(key) * 2);
}
static void test_threads(void) {
    PART("threads");
    u64 t[6]; pthread_key_create(&key, 0); wide = ~0ull;
    for (u64 i = 0; i < 6; i++) CHECK(pthread_create(&t[i], 0, worker, (void*)(i + 1)) == 0);
    pthread_mutex_lock(&mtx); while (ready < 6) pthread_cond_wait(&cnd, &mtx); go = 1; pthread_cond_broadcast(&cnd); pthread_mutex_unlock(&mtx);
    for (u64 i = 0; i < 6; i++) { void* r = 0; pthread_join(t[i], &r); CHECK((u64)r == (i + 1) * 2); }
    CHECK(atomic_n == 120000); CHECK(plain_n == 6000); CHECK((u64)wide == 2399 && (u64)(wide >> 64) == 1);
}
static void* short_thread(void* p) { return p; }
static void test_many_threads(void) {       // each one makes and frees its own code cache
    PART("many threads");
    for (int i = 0; i < 300; i++) { u64 t; void* r = 0; if (pthread_create(&t, 0, short_thread, (void*)7) || pthread_join(t, &r) || r != (void*)7) { CHECK(!"thread"); break; } }
}

// ------------------------------------------------------------------ files and memory
static void test_files(void) {
    PART("files");
    const char* p = "/data/selftest/a/b.bin"; static u8 d[40000], e[40000]; for (int i = 0; i < 40000; i++) d[i] = (u8)(i * 31 >> 3);
    void* f = fopen(p, "wb"); CHECK(f); if (!f) return;
    CHECK(fwrite(d, 1, 40000, f) == 40000); fclose(f);
    u64 st[16]; CHECK(stat(p, st) == 0 && st[6] == 40000 && (((u32*)st)[4] & 0170000) == 0100000);
    f = fopen(p, "rb"); CHECK(f && fread(e, 1, 40000, f) == 40000 && !memcmp(d, e, 40000)); if (f) fclose(f);
    int fd = open(p, 0); CHECK(fd >= 0);
    u8* m = mmap(0, 8192, 1, 2, fd, 4096); CHECK(m != (u8*)-1 && !memcmp(m, d + 4096, 8192)); CHECK(munmap(m, 8192) == 0);
    m = mmap(0, 12345, 3, 0x22, -1, 0); CHECK(m != (u8*)-1); m[0] = m[12344] = 1; CHECK(munmap(m, 12345) == 0);
    close(fd); CHECK(unlink(p) == 0);
    errno = 0; CHECK(open(p, 0) == -1 && errno == 2);
    fd = open("/dev/urandom", 0); u64 r[2] = {0, 0}; CHECK(fd >= 0 && read(fd, r, 16) == 16 && r[0] != r[1]); close(fd);
}

// ------------------------------------------------------------------ network (Linux numbers: what the game has)
enum { EAGAIN = 11, ECONNREFUSED = 111, EINPROGRESS = 115, NONBLOCK = 04000 };
struct sin { u16 family, port; u32 addr; u8 zero[8]; };
static struct sin loop_addr(u16 port) { struct sin s = {2, port, 0x0100007f, {0}}; return s; }
static void* wake(void* p) { usleep(150000); u64 one = 1; write(*(int*)p, &one, 8); return 0; }
static int so_error(int fd) { int e = -1; u32 n = 4; getsockopt(fd, 1, 4, &e, &n); return e; }
static void test_net(void) {
    PART("network");
    int l = socket(2, 1, 6), one = 1; struct sin a = loop_addr(0); u32 n = sizeof a;
    CHECK(l >= 0 && setsockopt(l, 1, 2, &one, 4) == 0 && bind(l, &a, sizeof a) == 0 && listen(l, 4) == 0);
    CHECK(getsockname(l, &a, &n) == 0 && a.family == 2 && a.port && a.addr == 0x0100007f && n == 16);
    int c = socket(2, 1 | NONBLOCK, 6); CHECK((fcntl(c, 3) & NONBLOCK) != 0);
    int r = connect(c, &a, sizeof a); CHECK(r == 0 || errno == EINPROGRESS);
    struct pollfd p = {c, 4, 0}; CHECK(poll(&p, 1, 2000) == 1 && (p.revents & 4)); CHECK(so_error(c) == 0);
    struct sin peer = {0}; n = sizeof peer; int s = accept(l, &peer, &n); CHECK(s >= 0 && peer.family == 2 && peer.addr == 0x0100007f);
    CHECK(!(fcntl(s, 3) & NONBLOCK));
    char b[64]; errno = 0; CHECK(recv(c, b, 64, 0) == -1 && errno == EAGAIN);
    int ep = epoll_create1(0), ev = eventfd(0, NONBLOCK); struct epoll_event e = {1, 0, 0x1122334455667788ull}, o[4];
    CHECK(ep >= 0 && ev >= 0 && epoll_ctl(ep, 1, c, &e) == 0); e.data = 42; CHECK(epoll_ctl(ep, 1, ev, &e) == 0);
    CHECK(epoll_wait(ep, o, 4, 20) == 0);
    CHECK(send(s, "ping", 4, 0x4000) == 4); CHECK(epoll_wait(ep, o, 4, 2000) == 1 && o[0].data == 0x1122334455667788ull && (o[0].events & 1));
    CHECK(recv(c, b, 64, 2) == 4 && recv(c, b, 64, 0) == 4 && !memcmp(b, "ping", 4));
    u64 t, v = 0; pthread_create(&t, 0, wake, &ev); CHECK(epoll_wait(ep, o, 4, 3000) == 1 && o[0].data == 42); pthread_join(t, 0);
    CHECK(read(ev, &v, 8) == 8 && v == 1); errno = 0; CHECK(read(ev, &v, 8) == -1 && errno == EAGAIN);
    u64 rs[16] = {0}; rs[s / 64] |= 1ull << s % 64; i64 tv[2] = {0, 30000}; CHECK(select(s + 1, rs, 0, 0, tv) == 0);
    send(c, "x", 1, 0); rs[s / 64] = 1ull << s % 64; tv[0] = 2; CHECK(select(s + 1, rs, 0, 0, tv) == 1 && rs[s / 64] == 1ull << s % 64);
    i64 to[2] = {0, 100000}; CHECK(recv(s, b, 1, 0) == 1 && setsockopt(s, 1, 20, to, 16) == 0); errno = 0; CHECK(recv(s, b, 1, 0) == -1 && errno == EAGAIN);
    close(s); p.events = 1; CHECK(poll(&p, 1, 2000) == 1 && (p.revents & 1) && recv(c, b, 64, 0) == 0);
    usleep(20000); send(c, "y", 1, 0x4000); usleep(20000); CHECK(send(c, "y", 1, 0x4000) == -1);      // no SIGPIPE
    close(c); close(l); close(ev); close(ep);
    c = socket(2, 1 | NONBLOCK, 6); r = connect(c, &a, sizeof a);     // nobody listens there any more
    if (r && errno == EINPROGRESS) { p.fd = c; p.events = 4; poll(&p, 1, 2000); CHECK(so_error(c) == ECONNREFUSED); } else CHECK(errno == ECONNREFUSED);
    close(c);
    struct addrinfo h = {0}, *res = 0; h.family = 2; h.socktype = 1;
    CHECK(getaddrinfo("127.0.0.1", "80", &h, &res) == 0 && res && res->family == 2 && res->addr[0] == 2 && res->addr[1] == 0x5000); if (res) freeaddrinfo(res);
}

int selftest_cpu(void) {
    i64 a[2], b[2]; clock_gettime(1, a);
    test_code(); test_threads(); test_many_threads(); test_files(); test_net();
    clock_gettime(1, b); syslog(6, "selftest: %d failed, %lld ms", bad, (long long)((b[0] - a[0]) * 1000 + (b[1] - a[1]) / 1000000));
    return bad;
}

// ------------------------------------------------------------------ OpenGL ES 2
extern u32 glCreateShader(u32), glCreateProgram(void), glCheckFramebufferStatus(u32), glGetError(void); extern const char* glGetString(u32);
extern void glShaderSource(u32, int, const char* const*, const int*), glCompileShader(u32), glGetShaderiv(u32, u32, int*), glGetShaderInfoLog(u32, int, int*, char*);
extern void glAttachShader(u32, u32), glLinkProgram(u32), glGetProgramiv(u32, u32, int*), glUseProgram(u32), glUniform1i(int, int), glUniform4f(int, float, float, float, float);
extern int glGetUniformLocation(u32, const char*), glGetAttribLocation(u32, const char*);
extern void glGenBuffers(int, u32*), glBindBuffer(u32, u32), glBufferData(u32, i64, const void*, u32); extern void* glMapBufferOES(u32, u32); extern u8 glUnmapBufferOES(u32);
extern void glGenTextures(int, u32*), glBindTexture(u32, u32), glTexImage2D(u32, int, int, int, int, int, u32, u32, const void*), glTexParameteri(u32, u32, int);
extern void glCompressedTexImage2D(u32, int, u32, int, int, int, int, const void*), glGenerateMipmap(u32);
extern void glGenFramebuffers(int, u32*), glBindFramebuffer(u32, u32), glFramebufferTexture2D(u32, u32, u32, u32, int);
extern void glGenRenderbuffers(int, u32*), glBindRenderbuffer(u32, u32), glRenderbufferStorage(u32, u32, int, int), glFramebufferRenderbuffer(u32, u32, u32, u32);
extern void glViewport(int, int, int, int), glClearColor(float, float, float, float), glClearDepthf(float), glClear(u32), glEnable(u32), glDepthFunc(u32), glDepthRangef(float, float);
extern void glEnableVertexAttribArray(u32), glVertexAttribPointer(u32, int, u32, u8, int, const void*), glDrawArrays(u32, int, int), glReadPixels(int, int, int, int, u32, u32, void*);

static u32 shader(u32 kind, const char* src) {
    u32 s = glCreateShader(kind); int ok = 0; glShaderSource(s, 1, &src, 0); glCompileShader(s); glGetShaderiv(s, 0x8B81, &ok);
    if (!ok) { static char log[1000]; glGetShaderInfoLog(s, 1000, 0, log); syslog(3, "shader: %s", log); bad++; }
    return s;
}
static int near(const u8* p, int r, int g, int b) { int d = 0, w[3] = {r, g, b}; for (int i = 0; i < 3; i++) { int k = p[i] - w[i]; if (k < 0) k = -k; if (k > d) d = k; } return d <= 9; }
int selftest_gl(void) {
    bad = 0; PART("OpenGL"); syslog(6, "%s / %s", glGetString(0x1F01), glGetString(0x1F02)); CHECK(strlen(glGetString(0x1F01)) < 48);
    u32 p = glCreateProgram();
    glAttachShader(p, shader(0x8B31, "attribute highp vec4 pos; varying mediump vec2 uv; uniform lowp float unused;\nvoid main() { uv = pos.xy * 0.5 + 0.5; gl_Position = pos; gl_PointSize = 1.0; }"));
    glAttachShader(p, shader(0x8B30, "#extension GL_OES_standard_derivatives : enable\n#ifdef GL_ES\nprecision mediump float;\nprecision lowp sampler2D ;\n#endif\n// precision of this comment: none;\n"
                                     "varying vec2 uv; uniform sampler2D tex; uniform vec4 tint;\nvoid main() { highp vec4 c = texture2D(tex, uv); gl_FragColor = c * tint; }"));
    glLinkProgram(p); int ok = 0; glGetProgramiv(p, 0x8B82, &ok); CHECK(ok); glUseProgram(p);
    glUniform1i(glGetUniformLocation(p, "tex"), 0);
    u32 vb; glGenBuffers(1, &vb); glBindBuffer(0x8892, vb); glBufferData(0x8892, 96, 0, 0x88E8);
    float* v = glMapBufferOES(0x8892, 0x88B9); CHECK(v);
    static const float quad[] = {-1, -1, .5f, 1, 1, -1, .5f, 1, -1, 1, .5f, 1, 1, 1, .5f, 1};
    if (v) { for (int i = 0; i < 16; i++) v[i] = quad[i]; CHECK(glUnmapBufferOES(0x8892)); }
    int loc = glGetAttribLocation(p, "pos"); glEnableVertexAttribArray((u32)loc); glVertexAttribPointer((u32)loc, 4, 0x1406, 0, 16, 0);
    u32 t[4]; glGenTextures(4, t);
    // off-screen: a colour texture with a depth buffer, then the same with 16-bit colours
    static u8 px[64 * 64 * 4]; u32 fb[2], rb[2]; glGenFramebuffers(2, fb); glGenRenderbuffers(2, rb);
    static const u8 etc[8] = {0x80, 0x40, 0x20, 0x02, 0, 0, 0, 0};      // one ETC1 block: (132+2, 66+2, 33+2)
    glBindTexture(0x0DE1, t[0]); glCompressedTexImage2D(0x0DE1, 0, 0x8D64, 4, 4, 0, 8, etc);
    glTexParameteri(0x0DE1, 0x2801, 0x2600); glTexParameteri(0x0DE1, 0x2800, 0x2600);
    static u8 rgba[16 * 16 * 4]; for (int i = 0; i < 256; i++) { rgba[i * 4] = 200; rgba[i * 4 + 1] = 100; rgba[i * 4 + 2] = 50; rgba[i * 4 + 3] = 255; }
    glBindTexture(0x0DE1, t[1]); glTexImage2D(0x0DE1, 0, 0x1908, 16, 16, 0, 0x1908, 0x1401, rgba); glTexParameteri(0x0DE1, 0x2801, 0x2703); glGenerateMipmap(0x0DE1);
    glBindTexture(0x0DE1, t[2]); glTexImage2D(0x0DE1, 0, 0x1908, 64, 64, 0, 0x1908, 0x1401, 0); glTexParameteri(0x0DE1, 0x2801, 0x2601);
    glBindFramebuffer(0x8D40, fb[0]); glFramebufferTexture2D(0x8D40, 0x8CE0, 0x0DE1, t[2], 0);
    glBindRenderbuffer(0x8D41, rb[0]); glRenderbufferStorage(0x8D41, 0x81A5, 64, 64); glFramebufferRenderbuffer(0x8D40, 0x8D00, 0x8D41, rb[0]);
    CHECK(glCheckFramebufferStatus(0x8D40) == 0x8CD5);
    glViewport(0, 0, 64, 64); glClearColor(0, 0, 1, 1); glDepthRangef(0, 1); glEnable(0x0B71); glDepthFunc(0x0201);
    int tint = glGetUniformLocation(p, "tint"); glUniform4f(tint, 1, 1, 1, 1);
    glClearDepthf(1); glClear(0x4100); glBindTexture(0x0DE1, t[0]); glDrawArrays(5, 0, 4);
    glReadPixels(0, 0, 64, 64, 0x1908, 0x1401, px); CHECK(near(px, 134, 68, 35)); CHECK(near(px + 64 * 40 * 4 + 160, 134, 68, 35));
    syslog(6, "ETC1 pixel %d %d %d", px[0], px[1], px[2]);
    glClear(0x4100); glBindTexture(0x0DE1, t[1]); glUniform4f(tint, .5f, 1, 1, 1); glDrawArrays(5, 0, 4);
    glReadPixels(0, 0, 64, 64, 0x1908, 0x1401, px); CHECK(near(px, 100, 100, 50));
    glClearDepthf(0); glClear(0x4100); glDrawArrays(5, 0, 4);           // everything is behind the depth buffer
    glReadPixels(0, 0, 64, 64, 0x1908, 0x1401, px); CHECK(near(px, 0, 0, 255));
    glBindFramebuffer(0x8D40, fb[1]); glBindRenderbuffer(0x8D41, rb[1]); glRenderbufferStorage(0x8D41, 0x8D62, 64, 64);
    glFramebufferRenderbuffer(0x8D40, 0x8CE0, 0x8D41, rb[1]); CHECK(glCheckFramebufferStatus(0x8D40) == 0x8CD5);
    // the window
    glBindFramebuffer(0x8D40, 0); glClearDepthf(1); glViewport(0, 0, 1280, 720); glClear(0x4100); glUniform4f(tint, 1, 1, 1, 1); glDrawArrays(5, 0, 4);
    glReadPixels(5, 5, 1, 1, 0x1908, 0x1401, px); CHECK(near(px, 200, 100, 50));
    u32 e = glGetError(); CHECK(e == 0); if (e) syslog(3, "GL error %x", e);
    syslog(6, "selftest: OpenGL, %d failed", bad);
    return bad;
}
