#include <algorithm>
#include "cpu.h"
#include "mem.h"
#include <dynarmic/interface/A64/a64.h>
#include <dynarmic/interface/A64/config.h>
#include <dynarmic/interface/exclusive_monitor.h>
#include <array>
#include <atomic>
#include <cstdarg>
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <mutex>
#include <unordered_map>
#include "elf_loader.h"

using namespace Dynarmic;

std::vector<HleEntry> g_hle;
static u8* g_stub_page = nullptr;
static constexpr u32 kMaxStubs = 0x8000;
static constexpr u32 kSentinel = 0xFFFF;
static std::mutex g_hle_mtx;

static std::mutex g_log_mtx;
bool g_verbose = getenv("OAC_VERBOSE") != nullptr;
void logf(const char* fmt, ...) {
    std::lock_guard<std::mutex> lk(g_log_mtx);
    static auto t0 = std::chrono::steady_clock::now();
    fprintf(stderr, "[%8.3f] ", std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count());
    va_list ap; va_start(ap, fmt); vfprintf(stderr, fmt, ap); va_end(ap);
    fputc('\n', stderr); fflush(stderr);
}
void fatal(const char* fmt, ...) {
    {
        std::lock_guard<std::mutex> lk(g_log_mtx);
        fprintf(stderr, "FATAL: ");
        va_list ap; va_start(ap, fmt); vfprintf(stderr, fmt, ap); va_end(ap);
        fputc('\n', stderr); fflush(stderr);
    }
    abort();
}

static void write_stub(u32 idx, u32 imm) {
    u32* p = reinterpret_cast<u32*>(g_stub_page + idx * 8);
    p[0] = 0xD4000001u | (imm << 5);   // SVC #imm
    p[1] = 0xD65F03C0u;                // RET
}

void cpu_init() {
    if (g_stub_page) return;
    g_stub_page = static_cast<u8*>(mem_alloc((kMaxStubs + 1) * 8));
    write_stub(kMaxStubs, kSentinel);
}
u64 hle_return_sentinel() { return reinterpret_cast<u64>(g_stub_page + kMaxStubs * 8); }

u64 hle_make_stub(const std::string& name, HleFn fn) {
    std::lock_guard<std::mutex> lk(g_hle_mtx);
    cpu_init();
    u32 idx = static_cast<u32>(g_hle.size());
    if (idx >= kMaxStubs) fatal("too many HLE stubs");
    g_hle.push_back({name, std::move(fn)});
    write_stub(idx, idx);
    return reinterpret_cast<u64>(g_stub_page + idx * 8);
}
const char* hle_name_of(u64 addr) {
    u64 base = reinterpret_cast<u64>(g_stub_page);
    if (addr >= base && addr < base + kMaxStubs * 8) {
        u64 i = (addr - base) / 8;
        if (i < g_hle.size()) return g_hle[i].name.c_str();
    }
    return nullptr;
}

// ---------------------------------------------------------------------------
static ExclusiveMonitor* g_monitor = nullptr;
static std::mutex g_proc_mtx;
static std::vector<bool> g_proc_used;
static constexpr size_t kMaxProcs = 256;

static thread_local u32 g_last_svc = 0;
int g_trace_tid = 0;
// Debug write watch (OAC_PEEK "path,w"): the page is made read-only, so dynarmic recompiles the guest
// stores to it as callbacks; a store that changes the watched byte halts the block and logs where.
std::atomic<u64> g_watch_addr{0};
static thread_local bool tl_watch_hit = false;
#ifndef _WIN32
#include <sys/mman.h>
#endif
static void watch_store(u64 a, const void* v, size_t n) {
    u64 w = g_watch_addr.load();
    u64 pg = w & ~0xfffull;
    if (w && a < pg + 0x1000 && a + n > pg) {
#ifndef _WIN32
        mprotect((void*)pg, 0x1000, PROT_READ | PROT_WRITE);
        u8 before = *(u8*)w;
        memcpy((void*)a, v, n);
        u8 after = *(u8*)w;
        mprotect((void*)pg, 0x1000, PROT_READ);
        if (w >= a && w < a + n && before != after) {
            logf("[watch-w] %llx: %02x -> %02x", (unsigned long long)w, before, after);
            tl_watch_hit = true;
        }
        return;
#endif
    }
    memcpy((void*)a, v, n);
}
struct Callbacks final : public A64::UserCallbacks {
    JitCtx* ctx = nullptr;
    template <class T> static T rd(u64 a) { T v; memcpy(&v, reinterpret_cast<void*>(a), sizeof(T)); return v; }
    template <class T> void wr(u64 a, T v) {
        watch_store(a, &v, sizeof(T));
        if (tl_watch_hit) { tl_watch_hit = false; ctx->jit->HaltExecution(HaltReason::UserDefined3); }
    }
    std::optional<u32> MemoryReadCode(u64 a) override { return rd<u32>(a); }
    u8 MemoryRead8(u64 a) override { return rd<u8>(a); }
    u16 MemoryRead16(u64 a) override { return rd<u16>(a); }
    u32 MemoryRead32(u64 a) override { return rd<u32>(a); }
    u64 MemoryRead64(u64 a) override { return rd<u64>(a); }
    A64::Vector MemoryRead128(u64 a) override { return rd<A64::Vector>(a); }
    void MemoryWrite8(u64 a, u8 v) override { wr(a, v); }
    void MemoryWrite16(u64 a, u16 v) override { wr(a, v); }
    void MemoryWrite32(u64 a, u32 v) override { wr(a, v); }
    void MemoryWrite64(u64 a, u64 v) override { wr(a, v); }
    void MemoryWrite128(u64 a, A64::Vector v) override { wr(a, v); }
    template <class T> static bool cas(u64 a, T v, T e) {
        return __atomic_compare_exchange_n(reinterpret_cast<T*>(a), &e, v, false, __ATOMIC_SEQ_CST, __ATOMIC_SEQ_CST);
    }
    bool MemoryWriteExclusive8(u64 a, u8 v, u8 e) override { return cas(a, v, e); }
    bool MemoryWriteExclusive16(u64 a, u16 v, u16 e) override { return cas(a, v, e); }
    bool MemoryWriteExclusive32(u64 a, u32 v, u32 e) override { return cas(a, v, e); }
    bool MemoryWriteExclusive64(u64 a, u64 v, u64 e) override { return cas(a, v, e); }
    bool MemoryWriteExclusive128(u64 a, A64::Vector v, A64::Vector e) override {
        unsigned __int128 vv, ee; memcpy(&vv, &v, 16); memcpy(&ee, &e, 16);
        return __atomic_compare_exchange_n(reinterpret_cast<unsigned __int128*>(a), &ee, vv, false, __ATOMIC_SEQ_CST, __ATOMIC_SEQ_CST);
    }
    void InterpreterFallback(u64 pc, size_t n) override {
        u64 lr = ctx->x(30);
        const char* ln = g_last_svc < g_hle.size() ? g_hle[g_last_svc].name.c_str() : "?";
        u64 base = g_modules.empty() ? 0 : (u64)g_modules[0]->base;
        fatal("interpreter fallback at %llx (%zu instr) lr=%llx (lib+%llx) x0=%llx x1=%llx last_svc=%s thread=%d", (unsigned long long)pc, n,
              (unsigned long long)lr, (unsigned long long)(lr - base), (unsigned long long)ctx->x(0), (unsigned long long)ctx->x(1), ln, ctx->t->id);
    }
    void CallSVC(u32 swi) override {
        g_last_svc = swi; ctx->t->last_svc = swi; ctx->t->last_lr = ctx->x(30);
        {
            auto& r = ctx->t->ring[ctx->t->ring_pos++ & 63];
            r.svc = swi; r.lr = ctx->x(30); r.x0 = ctx->x(0); r.x1 = ctx->x(1); r.s[0] = 0;
            if (swi < g_hle.size()) {
                const std::string& n = g_hle[swi].name;
                u64 sp = 0;
                if (n == "fopen" || n == "open" || n == "stat" || n == "access" || n == "opendir" || n == "strlen") sp = r.x0;
                if (sp) { strncpy(r.s, (const char*)sp, 47); r.s[47] = 0; }
            }
        }
        if (swi == kSentinel) { ctx->jit->HaltExecution(HaltReason::UserDefined1); return; }
        HleEntry& e = g_hle[swi];
        e.calls++;
        if (g_trace_tid && ctx->t->id == g_trace_tid) {
            u64 base = g_modules.empty() ? 0 : (u64)g_modules[0]->base;
            const char* s0 = ""; u64 x0 = ctx->x(0), x1 = ctx->x(1);
            if (e.name == "fopen" || e.name == "open" || e.name == "strlen" || e.name == "strcmp" || e.name == "stat" || e.name == "access") s0 = (const char*)x0;
            logf("[trace %d] %s lr=lib+%llx x0=%llx x1=%llx %s", ctx->t->id, e.name.c_str(), (unsigned long long)(ctx->x(30) - base),
                 (unsigned long long)x0, (unsigned long long)x1, s0);
        }
        e.fn(*ctx);
        if (ctx->t->exit_requested) ctx->jit->HaltExecution(HaltReason::UserDefined2);
    }
    void ExceptionRaised(u64 pc, A64::Exception ex) override {
        if (ex == A64::Exception::Yield || ex == A64::Exception::WaitForEvent || ex == A64::Exception::WaitForInterrupt ||
            ex == A64::Exception::SendEvent || ex == A64::Exception::SendEventLocal) {
            return;
        }
        fatal("guest exception %d at pc=%llx op=%08x", (int)ex, (unsigned long long)pc, rd<u32>(pc));
    }
    void AddTicks(u64) override {}
    u64 GetTicksRemaining() override { return ~0ull >> 2; }
    u64 GetCNTPCT() override {
        auto now = std::chrono::steady_clock::now().time_since_epoch();
        return (u64)std::chrono::duration_cast<std::chrono::nanoseconds>(now).count() * 192 / 10000;  // 19.2 MHz
    }
};

struct JitImpl {
    Callbacks cb;
    std::unique_ptr<A64::Jit> jit;
    size_t proc_id;
};

static size_t alloc_proc() {
    std::lock_guard<std::mutex> lk(g_proc_mtx);
    if (!g_monitor) { g_monitor = new ExclusiveMonitor(kMaxProcs); g_proc_used.assign(kMaxProcs, false); }
    for (size_t i = 0; i < kMaxProcs; i++) if (!g_proc_used[i]) { g_proc_used[i] = true; return i; }
    fatal("out of processor ids");
}

static std::unique_ptr<JitCtx> make_jit(GuestThread* t, int depth) {
    auto ctx = std::make_unique<JitCtx>();
    auto* im = new JitImpl();
    im->cb.ctx = ctx.get();
    im->proc_id = alloc_proc();
    A64::UserConfig cfg;
    cfg.callbacks = &im->cb;
    cfg.processor_id = im->proc_id;
    cfg.global_monitor = g_monitor;
    cfg.tpidr_el0 = &t->tpidr;
    cfg.fastmem_pointer = 0;
    cfg.fastmem_address_space_bits = 48;
    cfg.silently_mirror_fastmem = false;
    cfg.fastmem_exclusive_access = true;
    cfg.recompile_on_fastmem_failure = true;
    cfg.enable_cycle_counting = false;
    cfg.code_cache_size = depth == 0 ? 96u * 1024 * 1024 : 32u * 1024 * 1024;
    cfg.define_unpredictable_behaviour = true;
    cfg.wall_clock_cntpct = true;
    cfg.dczid_el0 = 4;
    cfg.ctr_el0 = 0x8444c004;
    im->jit = std::make_unique<A64::Jit>(cfg);
    ctx->jit = im->jit.get();
    ctx->t = t;
    ctx->depth = depth;
    ctx->impl = im;
    return ctx;
}

// JitCtx accessors -------------------------------------------------------
u64 JitCtx::x(int i) const { return jit->GetRegister(i); }
void JitCtx::set_x(int i, u64 v) { jit->SetRegister(i, v); }
std::array<u64,2> JitCtx::vec(int i) const { return jit->GetVector(i); }
void JitCtx::set_vec(int i, std::array<u64,2> v) { jit->SetVector(i, v); }
double JitCtx::d(int i) const { auto v = jit->GetVector(i); double r; memcpy(&r, &v[0], 8); return r; }
float JitCtx::s(int i) const { auto v = jit->GetVector(i); float r; memcpy(&r, &v[0], 4); return r; }
void JitCtx::set_d(int i, double val) { std::array<u64,2> v{0,0}; memcpy(&v[0], &val, 8); jit->SetVector(i, v); }
void JitCtx::set_s(int i, float val) { std::array<u64,2> v{0,0}; memcpy(&v[0], &val, 4); jit->SetVector(i, v); }
u64 JitCtx::sp() const { return jit->GetSP(); }
void JitCtx::set_sp(u64 v) { jit->SetSP(v); }
u64 JitCtx::pc() const { return jit->GetPC(); }
void JitCtx::halt_exit() { t->exit_requested = true; }

// threads -------------------------------------------------------------------
static thread_local GuestThread* tl_thread = nullptr;
static std::mutex g_threads_m;
static std::vector<GuestThread*> g_threads;
#include <thread>
void cpu_start_watchdog(int secs) {
    std::thread([secs] {
        for (;;) {
            std::this_thread::sleep_for(std::chrono::seconds(secs));
            std::lock_guard<std::mutex> lk(g_threads_m);
            u64 base = g_modules.empty() ? 0 : (u64)g_modules[0]->base;
            for (GuestThread* t : g_threads) {
                u32 s = t->last_svc; u64 lr = t->last_lr;
                logf("[watch] thread %d depth %d last_svc=%s lr=lib+%llx", t->id, t->depth, s < g_hle.size() ? g_hle[s].name.c_str() : "?",
                     (unsigned long long)(lr - base));
            }
        }
    }).detach();
}
static std::atomic<int> g_next_tid{1000};

GuestThread* cur_thread() {
    if (!tl_thread) {
        auto* t = new GuestThread();
        t->id = g_next_tid++;
        t->stack_size = 8u << 20;
        t->stack = static_cast<u8*>(mem_alloc(t->stack_size));
        t->tls = static_cast<u8*>(mem_alloc(4096));
        // bionic TLS slots: [0]=self, [1]=thread id; stack guard lives in slot 5
        reinterpret_cast<u64*>(t->tls)[0] = reinterpret_cast<u64>(t->tls);
        reinterpret_cast<u64*>(t->tls)[1] = t->id;
        reinterpret_cast<u64*>(t->tls)[5] = 0x5a5aa5a5deadbeefull;
        t->tpidr = reinterpret_cast<u64>(t->tls);
        tl_thread = t;
        std::lock_guard<std::mutex> lk(g_threads_m);
        g_threads.push_back(t);
    }
    return tl_thread;
}
// Frees everything a finished guest thread owns (its JITs with their code caches, processor id,
// stack, TLS). Without this every short-lived network thread leaked ~100 MB of address space and
// tens of MB of RAM, and after 256 threads the processor ids ran out.
void cpu_thread_exit() {
    GuestThread* t = tl_thread;
    if (!t || t->depth != 0) return;
    {
        std::lock_guard<std::mutex> lk(g_threads_m);
        g_threads.erase(std::remove(g_threads.begin(), g_threads.end(), t), g_threads.end());
    }
    for (auto& c : t->jits) {
        auto* im = static_cast<JitImpl*>(c->impl);
        size_t id = im->proc_id;
        if (g_monitor) g_monitor->ClearProcessor(id);
        delete im;
        std::lock_guard<std::mutex> lk(g_proc_mtx);
        g_proc_used[id] = false;
    }
    t->jits.clear();
    mem_free(t->stack, t->stack_size);
    mem_free(t->tls, 4096);
    tl_thread = nullptr;
    delete t;
}
JitCtx& cur_jit() {
    GuestThread* t = cur_thread();
    if (t->depth == 0) fatal("cur_jit with no active jit");
    return *t->jits[t->depth - 1];
}

#ifdef __APPLE__   // other numbers; one that no call has changed stays as it was
int errno_host_to_linux(int e);
int errno_linux_to_host(int e);
static thread_local int tl_errno_in = -1;
void errno_to_guest(JitCtx& c) { int e = errno; if (e != tl_errno_in) c.t->guest_errno = errno_host_to_linux(e); tl_errno_in = -1; errno = e; }
void errno_from_guest(JitCtx& c) { errno = tl_errno_in = errno_linux_to_host(c.t->guest_errno); }
#else
void errno_to_guest(JitCtx& c) { c.t->guest_errno = errno; }
void errno_from_guest(JitCtx& c) { errno = c.t->guest_errno; }
#endif

u64 call_guest(u64 fn, std::initializer_list<u64> ints, std::initializer_list<double> fl, bool fl_single) {
    GuestThread* t = cur_thread();
    int d = t->depth;
    if ((int)t->jits.size() <= d) t->jits.push_back(make_jit(t, d));
    JitCtx& c = *t->jits[d];
    u64 sp;
    if (d == 0) sp = reinterpret_cast<u64>(t->stack) + t->stack_size - 64;
    else sp = (t->jits[d - 1]->sp() - 256) & ~15ull;   // below caller's frame
    c.set_sp(sp);
    int i = 0;
    for (u64 v : ints) { if (i >= 8) fatal("call_guest: too many int args"); c.set_x(i++, v); }
    i = 0;
    for (double v : fl) { if (fl_single) c.set_s(i++, (float)v); else c.set_d(i++, v); }
    c.set_x(30, hle_return_sentinel());
    c.jit->SetPC(fn);
    t->depth++;
    for (;;) {
        HaltReason hr = c.jit->Run();
        c.jit->ClearHalt(hr);
        if (Has(hr, HaltReason::UserDefined1)) break;
        if (Has(hr, HaltReason::UserDefined2)) break;  // thread exit
        if (Has(hr, HaltReason::UserDefined3)) {        // debug write watch: where the store was
            u64 base = g_modules.empty() ? 0 : (u64)g_modules[0]->base;
            std::string st; u64 fp = c.x(29);
            for (int k = 0; k < 8 && fp; k++) { char b[32]; snprintf(b, sizeof b, " %llx", (unsigned long long)(*(u64*)(fp + 8) - base)); st += b; fp = *(u64*)fp; }
            logf("[watch-w] pc=lib+%llx lr=lib+%llx frames:%s", (unsigned long long)(c.pc() - base), (unsigned long long)(c.x(30) - base), st.c_str());
        }
        if (Has(hr, HaltReason::MemoryAbort)) fatal("memory abort pc=%llx", (unsigned long long)c.pc());
    }
    t->depth--;
    return c.x(0);
}

float call_guest_f(u64 fn, std::initializer_list<u64> ints) {
    call_guest(fn, ints);
    GuestThread* t = cur_thread();
    return t->jits[t->depth]->s(0);
}

void cpu_invalidate(u64 addr, size_t len) {
    GuestThread* t = cur_thread();
    for (auto& j : t->jits) j->jit->InvalidateCacheRange(addr, len);
}

#include "elf_loader.h"
static void dump_guest_state(const char* what, void* addr) {
    GuestThread* t = tl_thread;
    fprintf(stderr, "\n=== CRASH %s addr %p ===\n", what, addr);
    if (t && t->depth > 0) {
        JitCtx& c = *t->jits[t->depth - 1];
        u64 pc = c.pc(), lr = c.x(30);
        const LoadedModule* m = elf_module_for(pc);
        const LoadedModule* ml = elf_module_for(lr);
        fprintf(stderr, "guest thread %d depth %d pc=%llx (lib+%llx) lr=%llx (lib+%llx) sp=%llx last_svc=%s\n", t->id, t->depth,
                (unsigned long long)pc, m ? (unsigned long long)(pc - (u64)m->base) : 0ull, (unsigned long long)lr,
                ml ? (unsigned long long)(lr - (u64)ml->base) : 0ull, (unsigned long long)c.sp(),
                g_last_svc < g_hle.size() ? g_hle[g_last_svc].name.c_str() : "?");
        u64 base = g_modules.empty() ? 0 : (u64)g_modules[0]->base;
        for (u32 k = 0; k < 64; k++) {
            auto& r = t->ring[(t->ring_pos + k) & 63];
            if (r.svc >= g_hle.size()) continue;
            fprintf(stderr, "  hist: %-24s lr=lib+%llx x0=%llx x1=%llx %s\n", g_hle[r.svc].name.c_str(), (unsigned long long)(r.lr - base),
                    (unsigned long long)r.x0, (unsigned long long)r.x1, r.s);
        }
        for (int i = 0; i < 31; i++) fprintf(stderr, "x%d=%llx%s", i, (unsigned long long)c.x(i), (i % 4 == 3) ? "\n" : " ");
        fprintf(stderr, "\n");
    }
    fflush(stderr);
}
#ifndef _WIN32
#include <signal.h>
static void crash_handler(int sig, siginfo_t* si, void* uc) {
    char w[32]; snprintf(w, sizeof w, "sig %d", sig);
    dump_guest_state(w, si->si_addr);
    signal(sig, SIG_DFL);
    raise(sig);
    (void)uc;
}
void install_crash_handler() {
    struct sigaction sa{};
    sa.sa_sigaction = crash_handler; sa.sa_flags = SA_SIGINFO | SA_ONSTACK;
    sigaction(SIGSEGV, &sa, nullptr); sigaction(SIGBUS, &sa, nullptr); sigaction(SIGILL, &sa, nullptr); sigaction(SIGFPE, &sa, nullptr);
}
#else
#include <windows.h>
static LONG WINAPI crash_filter(EXCEPTION_POINTERS* ep) {
    char w[48]; snprintf(w, sizeof w, "exception %08lx", (unsigned long)ep->ExceptionRecord->ExceptionCode);
    void* addr = ep->ExceptionRecord->NumberParameters >= 2 ? (void*)ep->ExceptionRecord->ExceptionInformation[1] : ep->ExceptionRecord->ExceptionAddress;
    dump_guest_state(w, addr);
    return EXCEPTION_CONTINUE_SEARCH;
}
void install_crash_handler() { SetUnhandledExceptionFilter(crash_filter); }
#endif
