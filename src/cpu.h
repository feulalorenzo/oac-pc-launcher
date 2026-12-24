// Guest ARM64 CPU layer: runs libGame.so code through dynarmic with identity
// memory mapping (guest address == host address).
#pragma once
#include <cstdint>
#include <cstring>
#include <functional>
#include <memory>
#include <string>
#include <type_traits>
#include <vector>
#include <tuple>

namespace Dynarmic::A64 { class Jit; }

using u8 = uint8_t; using u16 = uint16_t; using u32 = uint32_t; using u64 = uint64_t;
using i8 = int8_t; using i16 = int16_t; using i32 = int32_t; using i64 = int64_t;

struct JitCtx;
struct GuestThread;

// ---------- HLE registry -------------------------------------------------
using HleFn = std::function<void(JitCtx&)>;
struct HleEntry { std::string name; HleFn fn; u64 calls = 0; };

// Returns guest address of a stub that will invoke fn when called.
u64 hle_make_stub(const std::string& name, HleFn fn);
const char* hle_name_of(u64 addr);
extern std::vector<HleEntry> g_hle;

// ---------- guest threads -----------------------------------------------
struct GuestThread {
    int id = 0;
    std::vector<std::unique_ptr<JitCtx>> jits;   // one per nesting depth
    int depth = 0;                                // active jit count
    u8* stack = nullptr; size_t stack_size = 0;
    u64 tpidr = 0; u8* tls = nullptr;
    int guest_errno = 0;
    u64 retval = 0;
    bool exit_requested = false;
    void* user = nullptr;
    volatile u32 last_svc = 0;
    volatile u64 last_lr = 0;
    struct Rec { u32 svc; u64 lr, x0, x1; char s[48]; };
    Rec ring[64]; u32 ring_pos = 0;
};
void cpu_start_watchdog(int seconds);

void cpu_thread_exit();                   // call at the end of a guest thread's host thread
GuestThread* cur_thread();                 // lazily creates for host threads
JitCtx& cur_jit();                         // jit currently executing on this thread

struct JitCtx {
    Dynarmic::A64::Jit* jit = nullptr;
    GuestThread* t = nullptr;
    int depth = 0;
    u64 x(int i) const;
    void set_x(int i, u64 v);
    double d(int i) const;  float s(int i) const;
    void set_d(int i, double v); void set_s(int i, float v);
    u64 sp() const; void set_sp(u64 v);
    u64 pc() const;
    void ret(u64 v) { set_x(0, v); }
    std::array<u64,2> vec(int i) const; void set_vec(int i, std::array<u64,2> v);
    void halt_exit();   // request thread exit (pthread_exit)
    void* impl = nullptr;
};

// Call a guest function from host code (any thread). Integer args only in
// ints, floats in floats (assigned in order to X / V registers).
u64 call_guest(u64 fn, std::initializer_list<u64> ints = {}, std::initializer_list<double> fl = {}, bool fl_single = true);
float call_guest_f(u64 fn, std::initializer_list<u64> ints);   // for functions that return a float

void cpu_init();
void install_crash_handler();
u64 hle_return_sentinel();
void cpu_invalidate(u64 addr, size_t len);

// ---------- argument reading (AAPCS64, Linux/Android variant) -------------
struct ArgReader {
    JitCtx& c; int ngrn = 0, nsrn = 0; u64 nsaa;
    explicit ArgReader(JitCtx& cc) : c(cc) { nsaa = cc.sp(); }
    u64 next_int() { if (ngrn < 8) return c.x(ngrn++); u64 v; memcpy(&v, (void*)nsaa, 8); nsaa += 8; return v; }
    double next_double() { if (nsrn < 8) return c.d(nsrn++); double v; memcpy(&v, (void*)nsaa, 8); nsaa += 8; return v; }
    float next_float() { if (nsrn < 8) return c.s(nsrn++); float v; memcpy(&v, (void*)nsaa, 4); nsaa += 8; return v; }
    template <class T> T get() {
        if constexpr (std::is_same_v<T, float>) return next_float();
        else if constexpr (std::is_same_v<T, double>) return next_double();
        else if constexpr (std::is_pointer_v<T>) return reinterpret_cast<T>(next_int());
        else return static_cast<T>(next_int());
    }
};

template <class R> inline void set_ret(JitCtx& c, R r) {
    if constexpr (std::is_same_v<R, float>) c.set_s(0, r);
    else if constexpr (std::is_same_v<R, double>) c.set_d(0, r);
    else if constexpr (std::is_pointer_v<R>) c.set_x(0, reinterpret_cast<u64>(r));
    else if constexpr (std::is_signed_v<R>) c.set_x(0, static_cast<u64>(static_cast<i64>(r)));
    else c.set_x(0, static_cast<u64>(r));
}

void errno_to_guest(JitCtx& c);
void errno_from_guest(JitCtx& c);

template <class R, class... A> HleFn wrap(R (*f)(A...)) {
    return [f](JitCtx& c) {
        ArgReader rd(c);
        std::tuple<A...> args{rd.template get<A>()...};
        errno_from_guest(c);
        if constexpr (std::is_void_v<R>) { std::apply(f, args); errno_to_guest(c); }
        else { R r = std::apply(f, args); errno_to_guest(c); set_ret<R>(c, r); }
    };
}

void logf(const char* fmt, ...);
extern bool g_verbose;   // OAC_VERBOSE: game logs, file opens, thread starts, stats
#define vlogf(...) do { if (g_verbose) logf(__VA_ARGS__); } while (0)
[[noreturn]] void fatal(const char* fmt, ...);
