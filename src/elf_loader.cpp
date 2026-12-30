#include "elf_loader.h"
#include "mem.h"
#include "lists.h"
#include <tuple>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <vector>

namespace {
struct Ehdr { u8 ident[16]; u16 type, machine; u32 version; u64 entry, phoff, shoff; u32 flags; u16 ehsize, phentsize, phnum, shentsize, shnum, shstrndx; };
struct Phdr { u32 type, flags; u64 offset, vaddr, paddr, filesz, memsz, align; };
struct Dyn { i64 tag; u64 val; };
struct Sym { u32 name; u8 info, other; u16 shndx; u64 value, size; };
struct Rela { u64 offset, info; i64 addend; };
enum { PT_LOAD = 1, PT_DYNAMIC = 2 };
enum { DT_NULL = 0, DT_NEEDED = 1, DT_PLTRELSZ = 2, DT_HASH = 4, DT_STRTAB = 5, DT_SYMTAB = 6, DT_RELA = 7, DT_RELASZ = 8,
       DT_STRSZ = 10, DT_JMPREL = 23, DT_INIT_ARRAY = 25, DT_FINI_ARRAY = 26, DT_INIT_ARRAYSZ = 27, DT_FINI_ARRAYSZ = 28,
       DT_INIT = 12, DT_GNU_HASH = 0x6ffffef5 };
enum { R_AARCH64_NONE = 0, R_AARCH64_ABS64 = 257, R_AARCH64_GLOB_DAT = 1025, R_AARCH64_JUMP_SLOT = 1026, R_AARCH64_RELATIVE = 1027 };
}

std::vector<LoadedModule*> g_modules;

const LoadedModule* elf_module_for(u64 a) {
    for (auto* m : g_modules) if (a >= (u64)m->base && a < (u64)m->base + m->size) return m;
    return nullptr;
}

// OAC_HOOK="off,off,..." (debug; OAC_HOOK_DUMP=<file> keeps the hooked strings): logs every call of the code at these library offsets, with x0..x3
// and the return address. The instruction at each offset is moved to a trampoline (SVC hook; original
// instruction; B back), so it must not be PC-relative: use function entries (stp/sub sp/mov).
static void install_hooks(LoadedModule& m, u64 area) {
    u32* tramp = reinterpret_cast<u32*>(m.base + area);
    for (const char* p = getenv("OAC_HOOK"); p && *p;) {
        char* end; u64 off = strtoull(p, &end, 0);
        if (end == p) break;
        int sreg = -1, rreg = -1, lreg = -1;    // "off/sN": xN points to a C string, "off/lN": to a libc++ std::string
        while (*end == '/' && (end[1] == 's' || end[1] == 'r' || end[1] == 'l')) {   // "off/rN": print xN too
            int& r = end[1] == 's' ? sreg : end[1] == 'l' ? lreg : rreg;
            r = (int)strtol(end + 2, &end, 10);
        }
        p = *end ? end + 1 : end;
        u32* at = reinterpret_cast<u32*>(m.base + off);
        u32 ins = *at;
        bool pcrel = (ins & 0x1f000000u) == 0x10000000u || (ins & 0x7c000000u) == 0x14000000u ||
                     (ins & 0xff000010u) == 0x54000000u || (ins & 0x7e000000u) == 0x34000000u ||
                     (ins & 0x7e000000u) == 0x36000000u || (ins & 0x3b000000u) == 0x18000000u;
        if (pcrel) { logf("[hook] lib+%llx: PC-relative instruction %08x, not hooked", (unsigned long long)off, ins); continue; }
        u64 stub = hle_make_stub("hook", [off, sreg, rreg, lreg, base = (u64)m.base](JitCtx& c) {
            const char* str = sreg >= 0 && c.x(sreg) ? (const char*)c.x(sreg) : "";
            if (lreg >= 0 && c.x(lreg)) { auto* q = (const u8*)c.x(lreg); str = (q[0] & 1) ? *(const char* const*)(q + 16) : (const char*)q + 1; }
            logf("[hook] lib+%llx x0=%llx x1=%llx x2=%llx x3=%llx lr=lib+%llx x%d=%llx %.*s", (unsigned long long)off,
                 (unsigned long long)c.x(0), (unsigned long long)c.x(1), (unsigned long long)c.x(2), (unsigned long long)c.x(3),
                 (unsigned long long)(c.x(30) - base), rreg >= 0 ? rreg : 0,
                 (unsigned long long)(rreg >= 0 ? c.x(rreg) : 0), lreg >= 0 ? 900 : 80, str);
            static const char* dump = getenv("OAC_HOOK_DUMP");       // whole strings, appended to this file
            if (dump && *str) if (FILE* f = fopen(dump, "a")) { fprintf(f, "lib+%llx lr=lib+%llx %s\n", (unsigned long long)off, (unsigned long long)(c.x(30) - base), str); fclose(f); }
        });
        tramp[0] = *reinterpret_cast<u32*>(stub);          // SVC #n of the stub
        tramp[1] = ins;
        i64 back = (i64)((u8*)(at + 1) - (u8*)(tramp + 2)) / 4;
        tramp[2] = 0x14000000u | ((u32)back & 0x3ffffffu);
        i64 there = (i64)((u8*)tramp - (u8*)at) / 4;
        *at = 0x14000000u | ((u32)there & 0x3ffffffu);
        logf("[hook] lib+%llx hooked", (unsigned long long)off);
        tramp += 4;
    }
}

bool elf_load(const std::string& path, LoadedModule& m, const ImportResolver& resolve) {
    std::ifstream f(path, std::ios::binary);
    if (!f) { logf("elf: cannot open %s", path.c_str()); return false; }
    std::vector<u8> file((std::istreambuf_iterator<char>(f)), {});
    auto* eh = reinterpret_cast<Ehdr*>(file.data());
    if (memcmp(eh->ident, "\x7f" "ELF", 4) || eh->machine != 183) { logf("elf: not aarch64 ELF"); return false; }
    auto* ph = reinterpret_cast<Phdr*>(file.data() + eh->phoff);
    u64 maxv = 0;
    for (int i = 0; i < eh->phnum; i++) if (ph[i].type == PT_LOAD) maxv = std::max(maxv, ph[i].vaddr + ph[i].memsz);
    m.size = (maxv + 0xffff) & ~0xffffull;
    const u64 lists_area = m.size;                           // trampolines of lists.cpp
    m.size += 0x10000;
    const u64 hook_area = getenv("OAC_HOOK") ? m.size : 0;   // trampolines for OAC_HOOK (debug)
    if (hook_area) m.size += 0x10000;
    m.base = static_cast<u8*>(mem_alloc(m.size));
    if (!m.base) return false;
    u64 dyn_off = 0;
    for (int i = 0; i < eh->phnum; i++) {
        if (ph[i].type == PT_LOAD) memcpy(m.base + ph[i].vaddr, file.data() + ph[i].offset, ph[i].filesz);
        if (ph[i].type == PT_DYNAMIC) dyn_off = ph[i].vaddr;
    }
    // keep program headers in guest memory for dl_iterate_phdr
    {
        size_t n = sizeof(Phdr) * eh->phnum;
        u8* p = static_cast<u8*>(mem_alloc(4096));
        memcpy(p, ph, n);
        m.phdr = (u64)p; m.phnum = eh->phnum;
    }
    u64 symtab = 0, strtab = 0, rela = 0, relasz = 0, jmprel = 0, pltrelsz = 0, hash = 0, ia = 0, iasz = 0, fa = 0, fasz = 0, init = 0;
    for (auto* d = reinterpret_cast<Dyn*>(m.base + dyn_off); d->tag != DT_NULL; d++) {
        switch (d->tag) {
        case DT_SYMTAB: symtab = d->val; break; case DT_STRTAB: strtab = d->val; break;
        case DT_RELA: rela = d->val; break; case DT_RELASZ: relasz = d->val; break;
        case DT_JMPREL: jmprel = d->val; break; case DT_PLTRELSZ: pltrelsz = d->val; break;
        case DT_HASH: hash = d->val; break;
        case DT_INIT_ARRAY: ia = d->val; break; case DT_INIT_ARRAYSZ: iasz = d->val; break;
        case DT_FINI_ARRAY: fa = d->val; break; case DT_FINI_ARRAYSZ: fasz = d->val; break;
        case DT_INIT: init = d->val; break;
        }
    }
    auto* syms = reinterpret_cast<Sym*>(m.base + symtab);
    const char* strs = reinterpret_cast<const char*>(m.base + strtab);
    u32 nsyms = hash ? reinterpret_cast<u32*>(m.base + hash)[1] : 0;
    for (u32 i = 1; i < nsyms; i++)
        if (syms[i].shndx != 0 && syms[i].value) m.exports[strs + syms[i].name] = (u64)m.base + syms[i].value;

    std::unordered_map<u32, u64> cache;
    auto symaddr = [&](u32 si, bool is_func) -> u64 {
        auto it = cache.find(si);
        if (it != cache.end()) return it->second;
        const Sym& s = syms[si];
        u64 a;
        if (s.shndx != 0) a = (u64)m.base + s.value;
        else {
            std::string n = strs + s.name;
            int type = s.info & 0xf;
            a = resolve(n, is_func || type == 2 /*STT_FUNC*/);
        }
        cache[si] = a;
        return a;
    };
    auto apply = [&](u64 start, u64 size, bool plt) {
        auto* r = reinterpret_cast<Rela*>(m.base + start);
        for (u64 i = 0; i < size / sizeof(Rela); i++) {
            u32 type = (u32)r[i].info, si = (u32)(r[i].info >> 32);
            u64* where = reinterpret_cast<u64*>(m.base + r[i].offset);
            switch (type) {
            case R_AARCH64_NONE: break;
            case R_AARCH64_RELATIVE: *where = (u64)m.base + r[i].addend; break;
            case R_AARCH64_ABS64: *where = symaddr(si, false) + r[i].addend; break;
            case R_AARCH64_GLOB_DAT: *where = symaddr(si, false) + r[i].addend; break;
            case R_AARCH64_JUMP_SLOT: *where = symaddr(si, true) + r[i].addend; break;
            default: logf("elf: unsupported reloc %u", type);
            }
        }
        (void)plt;
    };
    apply(rela, relasz, false);
    apply(jmprel, pltrelsz, true);
    if (init) m.init_array.push_back((u64)m.base + init);
    for (u64 i = 0; i < iasz / 8; i++) {
        u64 fn = reinterpret_cast<u64*>(m.base + ia)[i];
        if (fn && fn != ~0ull) m.init_array.push_back(fn);
    }
    for (u64 i = 0; i < fasz / 8; i++) m.fini_array.push_back(reinterpret_cast<u64*>(m.base + fa)[i]);
    m.name = path;
    // The store library checks the shop server's replies against Gameloft's RSA key (header X-InApp-Hash).
    // The private server cannot have that key: take the "signature valid" branch (cbz w0 -> b).
    if (m.size > 0xc76848) {
        u32* at = reinterpret_cast<u32*>(m.base + 0xc76844);
        if (*at == 0x34000220u) *at = 0x14000011u;
        else logf("elf: store signature check not found, rune purchases will fail");
    }
    // The merchant window shows the rune balance of the last web request (0x165456c), so it did not change after
    // a purchase. S->C 0x23 brings the new balance (w19) but only logs it: store it instead of the printf.
    if (m.size > 0x165456c) {
        static const u32 was[4] = {0xd00060e0u, 0x91163000u, 0x2a1303e1u, 0x97f3441du}, now[4] = {0xb0008788u, 0xb9056d13u, 0xd503201fu, 0xd503201fu};   // adrp x8; str w19; nop; nop
        u32* at = reinterpret_cast<u32*>(m.base + 0x563950);
        if (!memcmp(at, was, sizeof was)) memcpy(at, now, sizeof now);
        else logf("elf: rune balance handler not found");
    }
    // The dot beside the hero's portrait (HUD, 0x691cf4): green up to 500 ms of delay to the server and yellow up to 2000 on
    // the mobile networks of then. Here 80 and 200 (cmp w8, #n).
    for (auto [off, was, now] : {std::tuple<u64, u32, u32>{0x691cf4, 0x7107d11fu, 0x7101411fu}, {0x691d38, 0x711f411fu, 0x7103211fu}})
        if (m.size > off) {
            u32* at = reinterpret_cast<u32*>(m.base + off);
            if (*at == was) *at = now;
            else logf("elf: the delay of the dot not found at %llx", (unsigned long long)off);
        }
    if (path.find("libGame") != std::string::npos) lists_install(m, lists_area);
    if (hook_area) install_hooks(m, hook_area);
    g_modules.push_back(&m);
    logf("elf: loaded %s at %p (size %zx, %zu exports, %zu init)", path.c_str(), m.base, m.size, m.exports.size(), m.init_array.size());
    return true;
}

void elf_run_init(LoadedModule& m) {
    for (u64 fn : m.init_array) call_guest(fn);
}
