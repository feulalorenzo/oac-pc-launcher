// pthread HLE built on std:: primitives (portable to Windows).
#include "hle.h"
#include "host_thread.h"
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <mutex>
#include <thread>
#include <unordered_map>

// Recursive mutex that ignores an unlock when it is not locked, as bionic does. With
// std::recursive_timed_mutex that extra unlock (the game does it at times during start-up) drove the
// count to -1 and every later lock waited forever: a frozen game.
struct GuestMutex {
    std::mutex g; std::condition_variable cv; size_t count = 0; std::thread::id owner;
    bool take(std::thread::id me) {
        if (count && owner != me) return false;
        owner = me; count++; return true;
    }
    void lock() { auto me = std::this_thread::get_id(); std::unique_lock<std::mutex> lk(g); cv.wait(lk, [&] { return take(me); }); }
    bool try_lock() { std::lock_guard<std::mutex> lk(g); return take(std::this_thread::get_id()); }
    void unlock() {
        std::lock_guard<std::mutex> lk(g);
        if (!count) return;
        if (--count == 0) { owner = {}; cv.notify_one(); }
    }
};
struct HMutex { GuestMutex m; };
struct HCond { std::condition_variable_any cv; };

// Our object's address is kept inside the game's one, which Android aligns to 4 bytes only: an atomic operation on 8
// bytes needs them aligned to 8 (Apple Silicon stops the program). There is room: 40 and 48 bytes.
static std::atomic<u64>* slot_of(u64 p) { return (std::atomic<u64>*)((p + 7) & ~7ull); }

static HMutex* get_mutex(u64 p) {
    auto* slot = slot_of(p);
    u64 v = slot->load(std::memory_order_acquire);
    if (v == 0 || v == 0x4000 || v == 0x8000 || v == 0x2000) {
        auto* m = new HMutex();
        u64 exp = v;
        if (slot->compare_exchange_strong(exp, (u64)m)) return m;
        delete m;
        return (HMutex*)exp;
    }
    return (HMutex*)v;
}
static HCond* get_cond(u64 p) {
    auto* slot = slot_of(p);
    u64 v = slot->load(std::memory_order_acquire);
    if (v == 0) {
        auto* c = new HCond();
        u64 exp = 0;
        if (slot->compare_exchange_strong(exp, (u64)c)) return c;
        delete c;
        return (HCond*)exp;
    }
    return (HCond*)v;
}

struct ThreadRec {
    HostThread th;
    GuestThread* gt = nullptr;
    u64 ret = 0;
    bool detached = false;
    std::atomic<bool> finished{false};
};
static thread_local ThreadRec* tl_rec = nullptr;
static ThreadRec* self_rec() {
    if (!tl_rec) { tl_rec = new ThreadRec(); tl_rec->gt = cur_thread(); }
    return tl_rec;
}

struct BionicAttr { u32 flags, pad; u64 stack_base, stack_size, guard_size; i32 policy, prio; u8 res[16]; };
static_assert(sizeof(BionicAttr) == 56);

// TLS keys
static constexpr int kMaxKeys = 1024;
static std::atomic<bool> g_key_used[kMaxKeys];
static thread_local u64 tl_keys[kMaxKeys];

static void hle_pthread_create(JitCtx& c) {
    u64* out = (u64*)c.x(0); auto* attr = (BionicAttr*)c.x(1); u64 fn = c.x(2), arg = c.x(3);
    auto* rec = new ThreadRec();
    size_t ss = (attr && attr->stack_size) ? attr->stack_size : (1u << 20);
    if (ss < (256u << 10)) ss = 256u << 10;
    rec->detached = attr && (attr->flags & 1);
    *out = (u64)rec;
    rec->th = HostThread([rec, fn, arg, ss]() {
        tl_rec = rec;
        GuestThread* t = cur_thread();
        (void)ss;
        rec->gt = t;
        vlogf("guest thread %d starts fn=%llx", t->id, (unsigned long long)fn);
        u64 r = call_guest(fn, {arg});
        rec->ret = t->exit_requested ? t->retval : r;
        rec->gt = nullptr;
        cpu_thread_exit();
        rec->finished = true;
    });
    if (rec->detached) rec->th.detach();
    vlogf("pthread_create fn=%llx -> %p", (unsigned long long)fn, (void*)rec);
    c.ret(0);
}

void hle_register_pthread() {
    hle_reg("pthread_create", hle_pthread_create);
    hle_regw("pthread_join", +[](ThreadRec* r, u64* ret) { if (r->th.joinable()) r->th.join(); if (ret) *ret = r->ret; return 0; });
    hle_regw("pthread_detach", +[](ThreadRec* r) { if (r->th.joinable()) r->th.detach(); r->detached = true; return 0; });
    hle_regw("pthread_self", +[]() { return self_rec(); });
    hle_regw("pthread_equal", +[](u64 a, u64 b) { return a == b ? 1 : 0; });
    hle_reg("pthread_exit", [](JitCtx& c) { c.t->retval = c.x(0); c.halt_exit(); });
    hle_regw("pthread_kill", +[](ThreadRec* r, int) { return (r && r->finished) ? 3 /*ESRCH*/ : 0; });
    hle_regw("pthread_getschedparam", +[](u64, int* pol, int* prm) { if (pol) *pol = 0; if (prm) *prm = 0; return 0; });
    hle_regw("pthread_setschedparam", +[](u64, int, const int*) { return 0; });

    hle_regw("pthread_attr_init", +[](BionicAttr* a) { memset(a, 0, sizeof *a); a->stack_size = 1u << 20; a->guard_size = 4096; return 0; });
    hle_regw("pthread_attr_destroy", +[](BionicAttr*) { return 0; });
    hle_regw("pthread_attr_setdetachstate", +[](BionicAttr* a, int s) { if (s) a->flags |= 1; else a->flags &= ~1u; return 0; });
    hle_regw("pthread_attr_setstacksize", +[](BionicAttr* a, u64 s) { a->stack_size = s; return 0; });

    hle_regw("pthread_mutexattr_init", +[](i32* a) { *a = 0; return 0; });
    hle_regw("pthread_mutexattr_destroy", +[](i32*) { return 0; });
    hle_regw("pthread_mutexattr_settype", +[](i32* a, int t) { *a = t; return 0; });
    hle_regw("pthread_mutex_init", +[](u64 m, i32*) { *slot_of(m) = (u64) new HMutex(); return 0; });
    hle_regw("pthread_mutex_destroy", +[](u64 m) { u64 v = slot_of(m)->exchange(0); if (v > 0x10000) delete (HMutex*)v; return 0; });
    hle_regw("pthread_mutex_lock", +[](u64 m) { get_mutex(m)->m.lock(); return 0; });
    hle_regw("pthread_mutex_trylock", +[](u64 m) { return get_mutex(m)->m.try_lock() ? 0 : 16 /*EBUSY*/; });
    hle_regw("pthread_mutex_unlock", +[](u64 m) { get_mutex(m)->m.unlock(); return 0; });

    hle_regw("pthread_cond_init", +[](u64 c, void*) { *slot_of(c) = (u64) new HCond(); return 0; });
    hle_regw("pthread_cond_destroy", +[](u64 c) { u64 v = slot_of(c)->exchange(0); if (v) delete (HCond*)v; return 0; });
    hle_regw("pthread_cond_signal", +[](u64 c) { get_cond(c)->cv.notify_one(); return 0; });
    hle_regw("pthread_cond_broadcast", +[](u64 c) { get_cond(c)->cv.notify_all(); return 0; });
    hle_regw("pthread_cond_wait", +[](u64 c, u64 m) { get_cond(c)->cv.wait(get_mutex(m)->m); return 0; });
    hle_regw("pthread_cond_timedwait", +[](u64 c, u64 m, const i64* ts) {
        using namespace std::chrono;
        auto tp = system_clock::time_point(duration_cast<system_clock::duration>(seconds(ts[0]) + nanoseconds(ts[1])));
        auto r = get_cond(c)->cv.wait_until(get_mutex(m)->m, tp);
        return r == std::cv_status::timeout ? 110 /*ETIMEDOUT*/ : 0;
    });

    hle_reg("pthread_once", [](JitCtx& c) {
        static std::recursive_mutex once_m;
        auto* o = (std::atomic<i32>*)c.x(0); u64 fn = c.x(1);
        if (o->load() == 2) { c.ret(0); return; }
        std::lock_guard<std::recursive_mutex> lk(once_m);
        if (o->load() == 0) { o->store(1); call_guest(fn); o->store(2); }
        c.ret(0);
    });
    hle_regw("pthread_key_create", +[](u32* k, u64) {
        for (int i = 1; i < kMaxKeys; i++) { bool f = false; if (g_key_used[i].compare_exchange_strong(f, true)) { *k = i; return 0; } }
        return 11;
    });
    hle_regw("pthread_key_delete", +[](u32 k) { if (k < kMaxKeys) g_key_used[k] = false; return 0; });
    hle_regw("pthread_getspecific", +[](u32 k) { return k < kMaxKeys ? tl_keys[k] : 0; });
    hle_regw("pthread_setspecific", +[](u32 k, u64 v) { if (k < kMaxKeys) tl_keys[k] = v; return 0; });
}
