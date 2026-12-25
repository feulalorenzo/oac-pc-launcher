#pragma once
#include "cpu.h"
#include <string>
#include <unordered_map>
#include <vector>

// registry used by the ELF import resolver
void hle_reg(const std::string& name, HleFn fn);
void hle_reg_data(const std::string& name, u64 addr);
template <class F> inline void hle_regw(const std::string& name, F* f) { hle_reg(name, wrap(f)); }
u64 hle_resolve(const std::string& name, bool is_func);
void hle_dump_stats();

// libGame's MAC-address lookup opens a UDP socket for SIOCGIFCONF and never closes it, and it
// runs every frame: without help the process runs out of descriptors in about a minute.
// socket(): remember the creating call site; ioctl(SIOCGIFCONF): mark the fd as such a probe;
// the next socket() from the same call site returns the fds to close (the old probes).
std::vector<int> hle_probe_socket_created(int fd, bool dgram);
void hle_probe_ioctl(int fd, unsigned long req);
void hle_probe_closed(int fd);

void hle_register_libc();
void hle_register_pthread();
void hle_register_stdio();
void hle_register_gles();
void hle_register_sles();
void hle_register_android();

// printf family -------------------------------------------------------------
struct VaSource {           // reads variadic args either from regs or a va_list
    virtual u64 next_int() = 0;
    virtual double next_double() = 0;
    virtual ~VaSource() = default;
};
struct RegVa : VaSource {
    ArgReader rd;
    RegVa(JitCtx& c, int fixed_ints, int fixed_floats = 0) : rd(c) { rd.ngrn = fixed_ints; rd.nsrn = fixed_floats; }
    u64 next_int() override { return rd.next_int(); }
    double next_double() override { return rd.next_double(); }
};
struct GuestVaList { u64 stack, gr_top, vr_top; i32 gr_offs, vr_offs; };
struct ListVa : VaSource {
    GuestVaList v;   // copy (callee may modify)
    explicit ListVa(u64 p) { memcpy(&v, (void*)p, sizeof v); }
    u64 next_int() override {
        u64 r;
        if (v.gr_offs < 0) { memcpy(&r, (void*)(v.gr_top + v.gr_offs), 8); v.gr_offs += 8; }
        else { memcpy(&r, (void*)v.stack, 8); v.stack += 8; }
        return r;
    }
    double next_double() override {
        double r;
        if (v.vr_offs < 0) { memcpy(&r, (void*)(v.vr_top + v.vr_offs), 8); v.vr_offs += 16; }
        else { memcpy(&r, (void*)v.stack, 8); v.stack += 8; }
        return r;
    }
};
std::string guest_format(const char* fmt, VaSource& va);
std::wstring guest_wformat(const wchar_t* fmt, VaSource& va);   // Linux only (wchar_t == 4)
int guest_scan(const char* str, const char* fmt, VaSource& va);

// paths ---------------------------------------------------------------------
std::string map_path(const char* guest_path);
constexpr int GUEST_FD_SETSIZE = 1024;     // the places of an fd_set: the game marks sockets there without checking
void paths_init(const std::string& root, const std::string& obb_path);
extern std::string g_root_dir, g_obb_path, g_apk_path;

// errno helper
int* guest_errno_ptr();
