// A list of the game keeps the object it moves (+0x30, the "group"), the mask it is seen through (+0xd8), how long its contents
// are and how much of it is seen (+0x70, +0x74; sideways +0x90, +0x94) and in which directions it goes (+0xcc: 1 = up and down,
// 2 = sideways). A finger on it ends up in four of its methods: down (+0xe8), moved up/down (+0xf0) or sideways (+0xf8) by so
// much since it came down, with the limits already in, and up (+0xd0). The wheel calls those, so that it never presses a button.
#include "lists.h"
#include "cpu.h"
#include "mem.h"
#include <set>

static std::set<u64> g_lists;

void lists_install(LoadedModule& m, u64 area) {
    // where a list gets its contents, and its destructors (three classes, two each)
    static const struct { u64 off; bool born; } kAt[] = {{0x520548, true}, {0x5204bc, false}, {0x520508, false}, {0x522378, false}, {0x5231e4, false}, {0x52327c, false}};
    if (m.size < 0x1600000) return;
    u32* tramp = reinterpret_cast<u32*>(m.base + area);
    for (auto& a : kAt) {
        u32* at = reinterpret_cast<u32*>(m.base + a.off);
        if ((*at & 0xfe000000u) != 0xa8000000u && (*at & 0xfe000000u) != 0x6c000000u) { logf("lists: unexpected code at %llx", (unsigned long long)a.off); continue; }   // stp ..., [sp, #n]!
        u64 stub = hle_make_stub("list", [born = a.born](JitCtx& c) { if (born) g_lists.insert(c.x(0)); else g_lists.erase(c.x(0)); });
        tramp[0] = *reinterpret_cast<u32*>(stub); tramp[1] = *at;
        tramp[2] = 0x14000000u | ((u32)(((u8*)(at + 1) - (u8*)(tramp + 2)) / 4) & 0x3ffffffu);
        *at = 0x14000000u | ((u32)(((u8*)tramp - (u8*)at) / 4) & 0x3ffffffu);
        tramp += 4;
    }
}

template <class T> static T get(u64 p, u64 off) { return *(T*)(p + off); }
static bool is_object(LoadedModule& m, u64 o) { return o && !(o & 7) && get<u64>(o, 0) > (u64)m.base && get<u64>(o, 0) < (u64)m.base + m.size; }
static bool shown(LoadedModule& m, u64 o) {        // it and what it is in: +0x103 = shown, +0x78 = its parent, +0x70 = whether that lives
    for (int i = 0; i < 40; i++) {
        if (!is_object(m, o) || !get<u8>(o, 0x103)) return false;
        u64 up = get<u64>(o, 0x78), alive = get<u64>(o, 0x70);
        if (!up) return true;
        if (!alive || !get<u8>(alive, 4)) return false;
        o = up;
    }
    return false;
}
static u64 method(u64 o, u64 off) { return get<u64>(get<u64>(o, 0), off); }
static float scale(LoadedModule& m, u64 off) { return *(float*)get<u64>((u64)m.base, off); }

u64 lists_at(LoadedModule& m, int x, int y, bool& horizontal) {
    u64 best = 0; float size = 0;
    const float sx = scale(m, 0x1620000), sy = scale(m, 0x1620368);
    for (u64 l : std::set<u64>(g_lists)) {
        int dir = get<int>(l, 0xcc);
        bool v = (dir & 1) && get<float>(l, 0x70) > get<float>(l, 0x74), h = (dir & 2) && get<float>(l, 0x90) > get<float>(l, 0x94);
        u64 mask = get<u64>(l, 0xd8);
        if ((!v && !h) || !shown(m, get<u64>(l, 0x30)) || !is_object(m, mask)) continue;
        u64 at = call_guest((u64)m.base + 0x8a74a4, {mask});      // as in 0x522114: its corner and its size, in twentieths
        if (!at) continue;
        float left = get<float>(at, 8) / 20 * sx, top = get<float>(at, 0x14) / 20 * sy;
        float high = call_guest_f(method(mask, 0x250), {mask}) / 20 * sy, wide = call_guest_f(method(mask, 0x258), {mask}) / 20 * sx;
        if (g_verbose) logf("lists: %llx at %.0f,%.0f, %.0fx%.0f%s", (unsigned long long)l, left, top, wide, high, v ? "" : " sideways");
        if (x < left || y < top || x >= left + wide || y >= top + high) continue;
        if (!best || wide * high < size) { best = l; size = wide * high; horizontal = !v; }   // a window on another one is smaller
    }
    return best;
}
bool lists_move(LoadedModule& m, u64 l, bool horizontal, float points) {
    if (!g_lists.count(l) || !shown(m, get<u64>(l, 0x30))) return false;
    call_guest(method(l, 0xe8), {l}, {0, 0});
    call_guest(method(l, horizontal ? 0xf8 : 0xf0), {l}, {points / scale(m, horizontal ? 0x1620000 : 0x1620368)});
    call_guest(method(l, 0xd8), {l});
    return true;
}
void lists_stop(LoadedModule& m, u64 l) { if (g_lists.count(l) && shown(m, get<u64>(l, 0x30))) call_guest(method(l, 0xd0), {l}); }
