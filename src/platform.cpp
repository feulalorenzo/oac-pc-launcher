// SDL2 window / GLES2 context / input, and the Android lifecycle sequence
// that the Java side normally drives.
#include "platform.h"
#include <algorithm>
#include <atomic>
#include <cmath>
#ifndef _WIN32
#include <sys/mman.h>
#endif
#include "hle.h"
#include "jni.h"
#include "keys.h"
#include "lists.h"
#include "miniz.h"
#include "overlay.h"
#include <SDL.h>
#include <chrono>
#include <mutex>
#include <thread>
#include <vector>

const char* kPkg = "com/gameloft/android/ANMP/GloftMMHM";
static SDL_Window* g_win = nullptr;
static SDL_GLContext g_gl = nullptr;
static int g_w = 1280, g_h = 720;            // window size
static const int g_gw = 1280, g_gh = 720;     // size the game renders at (stretched to the window)
void gles_set_desktop(bool desktop);
void gles_set_sizes(int game_w, int game_h, int win_w, int win_h);
// window pixel -> game pixel
static u64 gx(int x) { return (u64)(g_w ? (long long)x * g_gw / g_w : x); }
static u64 gy(int y) { return (u64)(g_h ? (long long)y * g_gh / g_h : y); }

void platform_message(const char* title, const char* text) { SDL_ShowSimpleMessageBox(SDL_MESSAGEBOX_ERROR, title, text, nullptr); }
void platform_open_url(const std::string& url) {
    logf("open in the browser: %s", url.c_str());
    if (SDL_OpenURL(url.c_str()) != 0) logf("no browser: %s", SDL_GetError());
}
void platform_swap() { SDL_GL_SwapWindow(g_win); }
void platform_get_size(int& w, int& h) { w = g_gw; h = g_gh; }
void platform_toggle_fullscreen() {   // the whole desktop, without changing the resolution of the screen
    bool on = SDL_GetWindowFlags(g_win) & SDL_WINDOW_FULLSCREEN;
    if (SDL_SetWindowFullscreen(g_win, on ? 0 : SDL_WINDOW_FULLSCREEN_DESKTOP) != 0) logf("full screen: %s", SDL_GetError());
    else logf("full screen %s", on ? "off" : "on");
}

// ------------------------------------------------------------- soft keyboard
// Mirrors com.gameloft...GloftMMHM.c: the game opens it with setKeyboard(mode != 0), polls
// isKeyboardRequired / getKeyboardText, and gets onKeyboardFinish(text) on Enter.
static std::mutex g_kb_m;
static bool g_kb_active = false, g_kb_ret = false, g_kb_pw = false, g_kb_finish = false;
static bool g_kb_show = false;   // password in clear (Tab)
static int g_kb_max = 250;
static std::string g_kb_text, g_kb_before;   // the text being written; the one the field had
void platform_kb_open(int maxlen, bool password) {
    std::lock_guard<std::mutex> lk(g_kb_m);
    if (!g_kb_active) { g_kb_active = true; g_kb_ret = false; g_kb_show = false; g_kb_max = maxlen > 0 ? maxlen : 250; g_kb_before = g_kb_text; }
    g_kb_pw = password;
    logf("keyboard open (max %d%s)", g_kb_max, password ? ", password" : "");
    SDL_StartTextInput();
}
void platform_kb_close() {
    std::lock_guard<std::mutex> lk(g_kb_m);
    if (g_kb_active) logf("keyboard closed");
    g_kb_active = false; g_kb_ret = true;
    SDL_StopTextInput();
}
void platform_kb_set_text(const std::string& s) { std::lock_guard<std::mutex> lk(g_kb_m); g_kb_text = s; }
std::string platform_kb_text() {
    std::lock_guard<std::mutex> lk(g_kb_m);
    size_t a = g_kb_text.find_first_not_of(" \t"), b = g_kb_text.find_last_not_of(" \t");
    return a == std::string::npos ? std::string() : g_kb_text.substr(a, b - a + 1);
}
bool platform_kb_active() { std::lock_guard<std::mutex> lk(g_kb_m); return g_kb_active; }
bool platform_kb_returned() { std::lock_guard<std::mutex> lk(g_kb_m); return g_kb_ret; }
static void kb_type(const char* utf8) {
    std::lock_guard<std::mutex> lk(g_kb_m);
    if (!g_kb_active) return;
    for (const char* p = utf8; *p; p++)
        if ((unsigned char)*p >= 0x20 && (unsigned char)*p < 0x7f && (int)g_kb_text.size() < g_kb_max) g_kb_text += *p;
}
static void kb_backspace() { std::lock_guard<std::mutex> lk(g_kb_m); if (g_kb_active && !g_kb_text.empty()) g_kb_text.pop_back(); }
static void kb_cancel() { std::lock_guard<std::mutex> lk(g_kb_m); if (g_kb_active) { g_kb_text = g_kb_before; g_kb_ret = true; g_kb_finish = true; } }
// The game shows the text only when it is finished (Android drew its own box over it): this is that box.
static void kb_draw() {
    std::string t; bool pw, clear; int max;
    { std::lock_guard<std::mutex> lk(g_kb_m); if (!g_kb_active) return; t = g_kb_text; pw = g_kb_pw; clear = g_kb_show; max = g_kb_max; }
    std::string count = std::to_string(t.size()) + " / " + std::to_string(max);
    if (pw && !clear) t.assign(t.size(), '*');
    const float size = 26, w = 900, x = 190;
    std::vector<std::string> rows{""};   // long texts: the last three rows
    for (char ch : t) { if (overlay_text_width(size, rows.back() + ch) > w - 50) rows.push_back(""); rows.back() += ch; }
    if (rows.size() > 3) rows.erase(rows.begin(), rows.end() - 3);
    float h = 34 * (float)rows.size() + 16, y = 672 - h;
    overlay_rect(x - 4, y - 4, w + 8, h + 42, 0x2a1c10f8); overlay_rect(x, y, w, h, 0xf3e6c4ff);
    for (size_t i = 0; i < rows.size(); i++) overlay_text(x + 14, y + 8 + 34 * (float)i, size, 0x2a1408ff, rows[i]);
    if (SDL_GetTicks() / 500 % 2 == 0) overlay_rect(x + 15 + overlay_text_width(size, rows.back()), y + h - 40, 3, 30, 0x2a1408ff);
    overlay_text(x + 8, y + h + 8, 17, 0xe8d8b0ff, std::string("Enter = OK     Esc = cancel     Ctrl+Backspace = delete all") + (pw ? clear ? "     Tab = hide" : "     Tab = show" : ""));
    overlay_text(x + w - 8 - overlay_text_width(17, count), y + h + 8, 17, 0xe8d8b0ff, count);
}
static void kb_enter() { std::lock_guard<std::mutex> lk(g_kb_m); if (g_kb_active) { g_kb_ret = true; g_kb_finish = true; } }

static std::string N(const char* cls, const char* m) {
    std::string s = std::string("Java_") + kPkg + "_" + cls + "_" + m;
    for (auto& ch : s) if (ch == '/') ch = '_';
    return s;
}
static u64 inst(const char* cls) {
    auto* o = new JObject(); o->cls = jclass_get(std::string(kPkg) + "/" + cls); return (u64)o;
}

// Mouse wheel -> camera distance. On a phone two fingers do it: the game (libGame 4.2.5, 0x2d1bd4) reads the camera
// distance, adds the change of the gap between the fingers and hands it to 0x3097b0(camera, distance), which keeps it
// inside its limits. The wheel calls the same function, so it needs no fingers and leaves alone those of the mouse
// (0), WASD (1) and Space (2). Camera: world view *0x1644620, +0x190, +0x30; distance at +0x9c.
static float g_zoom = 0;         // wheel notches not used yet, > 0 = closer
static float g_zoom_to = -1;     // distance the camera is moving to, < 0 = still
static int g_wheel_x = -1, g_wheel_y = -1;      // where the wheel turns, game coordinates (tests; -1 = where the mouse is)

// The windows over which the game itself does not turn the camera (0x2a4848): the wheel does nothing there.
static bool zoom_window_open(u64 base) {
    u64 ui = *(u64*)(base + 0x1644628);
    if (!ui) return true;
    for (int off : {0x518, 0x398, 0x358, 0x360, 0x378, 0x388, 0x4b8, 0x3d0, 0x2d8, 0x428, 0x2e8, 0x330, 0x408, 0x4d0, 0x3f0, 0x570,
                    0x598, 0x2b0, 0x3e8, 0x2c0, 0x2c8, 0x418}) {
        u64 win = *(u64*)(ui + off);
        if (win && (call_guest(*(u64*)(*(u64*)win + 0xa8), {win}) & 1)) { if (g_verbose) logf("zoom: window +%x is open", off); return true; }
    }
    return false;
}

// The two maps, though, get the zoom of two fingers (0x320970: 1 = closer, 0 = farther, one step at a time): the icons of merchants,
// teleporters and the like are on the big map only when it is close enough.
static bool zoom_map(u64 base) {
    u64 ui = *(u64*)(base + 0x1644628);
    if (!ui) return false;
    for (int off : {0x340, 0x338}) {
        u64 win = *(u64*)(ui + off);
        if (!win || !(call_guest(*(u64*)(*(u64*)win + 0xa8), {win}) & 1)) continue;
        int steps = std::clamp((int)std::lround(g_zoom * 2), -20, 20);     // a trackpad sends small fractions: they add up
        for (int i = 0; i < std::abs(steps); i++) call_guest(base + 0x320970, {0, steps > 0 ? 1u : 0u});
        if (steps) g_zoom = 0;
        return true;
    }
    return false;
}

static void zoom_update(LoadedModule& game) {
    if (!g_zoom && g_zoom_to < 0) return;
    if (g_zoom && zoom_map((u64)game.base)) { g_zoom_to = -1; return; }
    u64 base = (u64)game.base, view = *(u64*)(base + 0x1644620), hold = view ? *(u64*)(view + 0x190) : 0;
    u64 cam = hold ? *(u64*)(hold + 0x30) : 0;
    // the test the game makes before it moves the camera (0x30a9c0): it follows the hero, no scene is playing
    if (!cam || *(u32*)(cam + 0x1dc) || !(*(u8*)(cam + 0x24c) & 1)) { g_zoom = 0; g_zoom_to = -1; return; }
    float dist = *(float*)(cam + 0x9c);
    if (g_zoom) {
        if (!zoom_window_open(base)) {
            float low = *(float*)(base + 0x115f42c), high = *(float*)(base + 0x1622ee8), to = g_zoom_to < 0 ? dist : g_zoom_to;
            g_zoom_to = std::clamp(to - g_zoom * std::max(0.5f, to * 0.12f), low, high);
            if (g_verbose) logf("zoom: %.2f notches, distance %.2f -> %.2f", g_zoom, dist, g_zoom_to);
        }
        g_zoom = 0;
        if (g_zoom_to < 0) return;
    }
    float next = dist + (g_zoom_to - dist) * 0.35f;
    bool end = std::abs(g_zoom_to - next) < 0.02f;
    if (end) next = g_zoom_to;
    call_guest(base + 0x3097b0, {cam}, {next});
    if (end) { g_zoom_to = -1; *(u8*)(base + 0x1646f51) = 1; }   // the game saves the distance ("cameraDist")
}

// The wheel over a window. The list under the mouse is moved directly (lists.cpp); the bag and the shop have pages, one for each
// notch; the lists of other kinds only know a finger: it comes down where the mouse is, goes up or down, stops (or the list
// would go on by itself) and leaves far from there, or the button it came down on would take it for a press.
struct Scroll {
    float left = 0;              // points still to go, > 0 = towards the top
    int mx = 0, my = 0, still = 0;
    u64 list = 0; bool sideways = false;
    int x = 0, y = 0;            // the finger
    bool down = false;
    int page = 0, wait = 0;      // the finger turns a page, > 0 = towards the first one
    bool tap = false;
};
static Scroll g_scroll;
template <class Touch> static void scroll_end(LoadedModule& game, Touch touch) {
    Scroll& s = g_scroll;
    if (s.list) lists_stop(game, s.list);
    if (s.down) {
        if (!s.tap && !s.page) { s.x = g_gw - 2; touch("nativeTouchMoved", s.x, s.y); }
        touch("nativeTouchReleased", s.x, s.y);
    }
    s = {};
}
template <class Touch> static void scroll_update(LoadedModule& game, bool mouse_down, Touch touch) {
    static const float kNotch = 80, kStep = 40;              // points for a notch, and at most in a frame
    static const int kPage = 13, kPageStep = 24;             // frames of the finger that turns a page, and points for each
    static const int kPageShake = 12;   // outside of the bag the game (0x517598) only follows a finger that also goes up or down
    Scroll& s = g_scroll;
    u64 base = (u64)game.base;
    if (g_zoom && !mouse_down && (s.list || s.down || s.wait || ((keys_window_open() || zoom_window_open(base)) && !zoom_map(base)))) {
        s.left = std::clamp(s.left + g_zoom * kNotch, -1200.f, 1200.f);
        g_zoom = 0;
        if (!s.list && !s.down) {
            if ((s.mx = g_wheel_x) >= 0) s.my = g_wheel_y;
            else { SDL_GetMouseState(&s.mx, &s.my); s.mx = (int)gx(s.mx); s.my = (int)gy(s.my); }
        }
    }
    if (mouse_down) { if (s.list || s.down) scroll_end(game, touch); s = {}; return; }
    if (s.wait) { s.wait--; return; }
    if (s.page) {                                            // a page is being turned
        if (s.still++ < (s.tap ? 2 : kPage)) { if (!s.tap) touch("nativeTouchMoved", s.x += s.page * kPageStep, s.y + (s.still & 1) * kPageShake); return; }
        touch("nativeTouchReleased", s.x, s.y);
        s.down = false; s.page = 0; s.still = 0; s.wait = 8;
        return;
    }
    if (!s.list && !s.down) {
        if (std::abs(s.left) < 1) return;
        s.still = 0;
        if (!(s.list = lists_at(game, s.mx, s.my, s.sideways))) {
            s.x = s.mx; s.y = s.my;
            WheelHow how = keys_wheel_at(s.x, s.y, s.left > 0);
            if (how == WHEEL_NONE) { s = {}; return; }
            if (how != WHEEL_FINGER) {
                if (std::abs(s.left) < kNotch) return;       // a trackpad sends small fractions: they add up
                s.page = s.left > 0 ? 1 : -1; s.tap = how == WHEEL_TAP;
                s.left -= s.page * kNotch;
                s.left = std::clamp(s.left, -2 * kNotch, 2 * kNotch);
            }
            s.down = true;
            touch("nativeTouchPressed", s.x, s.y);
            return;
        }
    }
    float step = std::clamp(s.left, -kStep, kStep);
    if (!step) { if (++s.still > 6) scroll_end(game, touch); else if (s.down) touch("nativeTouchMoved", s.x, s.y); return; }
    s.still = 0;
    s.left -= step;
    if (s.list) { if (!lists_move(game, s.list, s.sideways, step)) s = {}; return; }
    int to = std::clamp((int)std::lround(s.y + step), 1, g_gh - 2);
    if (to == s.y) { float left = s.left + step; int mx = s.mx, my = s.my; scroll_end(game, touch); s.left = left; s.mx = mx; s.my = my; s.wait = 2; }   // the edge of the screen: from the start again
    else touch("nativeTouchMoved", s.x, s.y = to);
}

// Camera keys: they add to the two angles of the camera (yaw +0x94, pitch +0x98) with the functions that a finger dragged on
// the screen ends up in (0x309778, 0x3096e0; the second one keeps its limits). Not every trackpad works while a key is down.
static void look_update(LoadedModule& game) {
    static float speed = 0;          // 0..1: slow at first, for small corrections
    static Uint32 last = 0;
    Uint32 now = SDL_GetTicks(); float dt = std::min(now - last, 100u) / 1000.f; last = now;
    int x = keys_held(LOOK_RIGHT) - keys_held(LOOK_LEFT), y = keys_held(LOOK_UP) - keys_held(LOOK_DOWN);
    if (!x && !y) { speed = 0; return; }
    u64 base = (u64)game.base, view = *(u64*)(base + 0x1644620), hold = view ? *(u64*)(view + 0x190) : 0;
    u64 cam = hold ? *(u64*)(hold + 0x30) : 0, world = *(u64*)(base + 0x1644638);
    if (!cam || !world || *(u32*)(cam + 0x1dc) || !(*(u8*)(cam + 0x24c) & 1) || zoom_window_open(base)) return;   // as in zoom_update
    speed = std::min(1.f, speed + dt * 3);
    float step = dt * (0.3f + 0.7f * speed);
    if (x) call_guest(base + 0x309778, {cam}, {-x * 130 * step});
    if (y) call_guest(base + 0x3096e0, {cam}, {y * 45 * step});
    if (u64 hero = call_guest(base + 0x2c3100, {world})) *(int*)(hero + 0x98b4) = 3000;   // ms before the camera goes back behind the hero, as after a finger (0x2d2244)
}

// Tests (OAC_LIVE): "u 0" logs the windows of the UI manager (class name, offset, open or not); "c 0:off a b ..." calls the
// function at libGame.so+off; an argument is a number or a path "p0x1644628>0x270" as in OAC_PEEK (value found there).
static void ui_dump(LoadedModule& game) {
    u64 base = (u64)game.base, ui = *(u64*)(base + 0x1644628), end = base + game.size;
    if (!ui) return;
    for (int off = 0x200; off < 0x780; off += 8) {
        u64 win = *(u64*)(ui + off);
        if (win < 0x10000 || (win & 7) || win > 0x7fffffffffffull) continue;
        u64 vt = *(u64*)win;
        if (vt < base || vt >= end || (vt & 7)) continue;
        u64 ti = *(u64*)(vt - 8);
        if (ti < base || ti >= end) continue;
        const char* name = *(const char**)(ti + 8);
        if ((u64)name < base || (u64)name >= end || !strstr(name, "Dlg")) continue;
        logf("[ui] +%x %s %s", off, name, call_guest(*(u64*)(vt + 0xa8), {win}) & 1 ? "OPEN" : "-");
    }
}
static void live_call(LoadedModule& game, const std::string& line) {
    u64 a[7] = {0}; int n = 0; char w[128]; int k = 0; const char* p = line.c_str(); if (*p == ':') p++;
    while (n < 7 && sscanf(p, "%127s%n", w, &k) == 1) {
        p += k;
        if (w[0] == 'p') {
            u64 v = (u64)game.base; char* q = w + 1;
            for (;;) { v = *(u64*)(v + strtoull(q, &q, 0)); if (*q != '>' || !v) break; q++; }
            a[n++] = v;
        } else a[n++] = strtoull(w, nullptr, 0);
    }
    if (!n) return;
    u64 r = call_guest((u64)game.base + a[0], {a[1], a[2], a[3], a[4], a[5], a[6]});
    logf("[call] %llx %llx %llx %llx -> %llx", (unsigned long long)a[0], (unsigned long long)a[1], (unsigned long long)a[2],
         (unsigned long long)a[3], (unsigned long long)r);
}

#ifdef OAC_WINDOW_ICON
asm(".section .rodata\n.balign 16\noac_icon:\n.incbin \"" OAC_WINDOW_ICON "\"\noac_icon_end:\n.previous");
extern "C" const u8 oac_icon[] asm("oac_icon"), oac_icon_end[] asm("oac_icon_end");
static void set_icon() {                        // 128x128 RGBA, compressed (icon/)
    std::vector<u8> px(128 * 128 * 4);
    mz_ulong n = (mz_ulong)px.size();
    if (mz_uncompress(px.data(), &n, oac_icon, (mz_ulong)(oac_icon_end - oac_icon)) != MZ_OK) return;
    if (SDL_Surface* s = SDL_CreateRGBSurfaceWithFormatFrom(px.data(), 128, 128, 32, 128 * 4, SDL_PIXELFORMAT_RGBA32)) {
        SDL_SetWindowIcon(g_win, s);
        SDL_FreeSurface(s);
    }
}
#else
static void set_icon() {}
#endif

void platform_open_window() {
    if (SDL_Init(SDL_INIT_VIDEO | SDL_INIT_AUDIO | SDL_INIT_EVENTS | SDL_INIT_GAMECONTROLLER) != 0) fatal("SDL_Init: %s", SDL_GetError());
    if (const char* ws = getenv("OAC_WINDOW")) sscanf(ws, "%dx%d", &g_w, &g_h);   // initial window size
    if (getenv("OAC_ES_DRIVER")) SDL_SetHint(SDL_HINT_OPENGL_ES_DRIVER, "1");
    // Prefer a real GLES 2 context; fall back to desktop GL (compatibility profile) where the
    // driver offers no ES contexts (some Windows drivers, Wine). hle_gles adapts the calls.
    auto make_window = [&](bool es) -> bool {
        SDL_GL_ResetAttributes();
        if (es) {
            SDL_GL_SetAttribute(SDL_GL_CONTEXT_PROFILE_MASK, SDL_GL_CONTEXT_PROFILE_ES);
            SDL_GL_SetAttribute(SDL_GL_CONTEXT_MAJOR_VERSION, 2);
            SDL_GL_SetAttribute(SDL_GL_CONTEXT_MINOR_VERSION, 0);
        } else {
            SDL_GL_SetAttribute(SDL_GL_CONTEXT_PROFILE_MASK, SDL_GL_CONTEXT_PROFILE_COMPATIBILITY);
            SDL_GL_SetAttribute(SDL_GL_CONTEXT_MAJOR_VERSION, 2);
            SDL_GL_SetAttribute(SDL_GL_CONTEXT_MINOR_VERSION, 1);
        }
        SDL_GL_SetAttribute(SDL_GL_DEPTH_SIZE, 24);
        SDL_GL_SetAttribute(SDL_GL_STENCIL_SIZE, 8);
        SDL_GL_SetAttribute(SDL_GL_DOUBLEBUFFER, 1);
        Uint32 flags = SDL_WINDOW_OPENGL | SDL_WINDOW_RESIZABLE | SDL_WINDOW_SHOWN;
#ifdef __APPLE__
        flags |= SDL_WINDOW_ALLOW_HIGHDPI;      // Retina screens
#endif
        g_win = SDL_CreateWindow("Order & Chaos Online", SDL_WINDOWPOS_CENTERED, SDL_WINDOWPOS_CENTERED, g_w, g_h, flags);
        if (!g_win) { logf("SDL_CreateWindow (%s): %s", es ? "GLES2" : "desktop GL", SDL_GetError()); return false; }
        g_gl = SDL_GL_CreateContext(g_win);
        if (!g_gl) { logf("GL context (%s): %s", es ? "GLES2" : "desktop GL", SDL_GetError()); SDL_DestroyWindow(g_win); g_win = nullptr; return false; }
        return true;
    };
#ifdef __APPLE__   // macOS has no OpenGL ES (unless ANGLE's libraries are there: OAC_ES_DRIVER)
    bool desktop = !getenv("OAC_ES_DRIVER");
#else
    bool desktop = getenv("OAC_DESKTOP_GL") != nullptr;
#endif
    if (desktop || !make_window(true)) {
        if (!make_window(false)) fatal("no usable OpenGL ES 2 or desktop OpenGL context");
        desktop = true;
    }
    set_icon();
    gles_set_desktop(desktop);
    SDL_GL_SetSwapInterval(getenv("OAC_NO_VSYNC") ? 0 : 1);   // test in background: no vsync wait
    auto glGetString_ = (const char* (*)(unsigned))SDL_GL_GetProcAddress("glGetString");
    logf("GL: %s | %s | %s", glGetString_(0x1F00), glGetString_(0x1F01), glGetString_(0x1F02));
}

int platform_run(LoadedModule& game) {
    platform_open_window();
    u64 onload = game.sym("JNI_OnLoad");
    if (onload) { u64 v = call_guest(onload, {jni_vm(), 0}); logf("JNI_OnLoad -> %llx", (unsigned long long)v); }

    u64 activity = inst("MainActivity");
    u64 renderer = inst("GameRenderer");
    u64 cls_main = (u64)jclass_get(std::string(kPkg) + "/MainActivity");
    u64 cls_res = (u64)jclass_get(std::string(kPkg) + "/GLResLoader");
    u64 cls_rend = (u64)jclass_get(std::string(kPkg) + "/GameRenderer");

    // MainActivity.onStart -> JNIBridge
    u64 cls_bridge = (u64)jclass_get(std::string(kPkg) + "/PackageUtils/JNIBridge");
    jni_call_native(N("PackageUtils_JNIBridge", "NativeInit"), cls_bridge);
    jni_call_native(N("PackageUtils_JNIBridge", "SetConnectionType"), cls_bridge, {1});
    jni_call_native(N("PackageUtils_JNIBridge", "SetBatteryInfo"), cls_bridge, {1, 1, 0, 100});
    // AndroidUtils.onResume -> JNIBridge.NativeOnResume (fills device/APK path info)
    jni_call_native(N("PackageUtils_JNIBridge", "NativeOnResume"), cls_bridge);
    logf("JNIBridge init done");
    // onSurfaceCreated
    jni_call_native(N("GameRenderer", "nativeInit"), renderer);
    logf("GameRenderer.nativeInit done");
    jni_call_native(N("GLResLoader", "nativeInit"), cls_res);
    logf("GLResLoader.nativeInit done");
    jni_call_native(N("MainActivity", "nativeInit"), activity);
    logf("MainActivity.nativeInit done");
    jni_call_native(N("GameRenderer", "nativeStart"), cls_rend, {1, (u64)g_gw, (u64)g_gh, 0 /*language*/});
    logf("nativeStart done");
    jni_call_native(N("GameRenderer", "nativeResize"), cls_rend, {(u64)g_gw, (u64)g_gh});
    // MainActivity.onResume
    u64 view = inst("GameGLSurfaceView");
    jni_call_native(N("GameGLSurfaceView", "nativeResume"), view);
    jni_call_native(N("MainActivity", "nativeResumeVoxEngine"), activity);
    jni_call_native(N("MainActivity", "nativeResetActiveInAppBilling"), activity);
    jni_call_native(N("MainActivity", "nativeResetActiveWSCRM"), activity);
    logf("onResume natives done");

    auto glClear_ = (void (*)(unsigned))SDL_GL_GetProcAddress("glClear");
    auto glViewport_ = (void (*)(int, int, int, int))SDL_GL_GetProcAddress("glViewport");
    (void)glViewport_;
    SDL_GetWindowSize(g_win, &g_w, &g_h);
    auto set_sizes = [&] { int dw, dh; SDL_GL_GetDrawableSize(g_win, &dw, &dh); gles_set_sizes(g_gw, g_gh, dw, dh); };
    set_sizes();
    keys_init();
    bool running = true, mouse_down = false;
    auto touch0 = [&](const char* what, int x, int y) { jni_call_native(N("MainActivity", what), activity, {(u64)x, (u64)y, 0}); };
    u64 frame = 0;
    while (running) {
        SDL_Event e;
        while (SDL_PollEvent(&e)) {
            switch (e.type) {
            case SDL_QUIT: running = false; break;
            case SDL_MOUSEBUTTONDOWN:
                if (e.button.button != SDL_BUTTON_LEFT) { if (!platform_kb_active()) keys_press(kMouseKey + e.button.button, SDL_GetModState() & KMOD_SHIFT); }
                else if (keys_mouse((int)gx(e.button.x), (int)gy(e.button.y), true)) {}
                else { scroll_end(game, touch0); mouse_down = true; jni_call_native(N("MainActivity", "nativeTouchPressed"), activity, {gx(e.button.x), gy(e.button.y), 0}); }
                break;
            case SDL_MOUSEMOTION:
                if (mouse_down) jni_call_native(N("MainActivity", "nativeTouchMoved"), activity, {gx(e.motion.x), gy(e.motion.y), 0});
                break;
            case SDL_MOUSEBUTTONUP:
                if (e.button.button == SDL_BUTTON_LEFT && !keys_mouse(0, 0, false) && mouse_down) { mouse_down = false; jni_call_native(N("MainActivity", "nativeTouchReleased"), activity, {gx(e.button.x), gy(e.button.y), 0}); }
                break;
            case SDL_MOUSEWHEEL: g_zoom += e.wheel.preciseY ? e.wheel.preciseY : (float)e.wheel.y; break;
            case SDL_TEXTINPUT: kb_type(e.text.text); break;
            case SDL_KEYDOWN:
                if (!platform_kb_active()) {
                    if (!e.key.repeat && !(e.key.keysym.mod & (KMOD_CTRL | KMOD_ALT | KMOD_GUI)))
                        keys_press(e.key.keysym.scancode == SDL_SCANCODE_KP_ENTER ? SDL_SCANCODE_RETURN : e.key.keysym.scancode, e.key.keysym.mod & KMOD_SHIFT);
                }
                else if (!e.key.repeat && keys_typing(e.key.keysym.scancode, e.key.keysym.mod & KMOD_SHIFT)) {}
                else if (e.key.keysym.sym == SDLK_BACKSPACE) { if (e.key.keysym.mod & KMOD_CTRL) platform_kb_set_text(""); else kb_backspace(); }
                else if (e.key.keysym.sym == SDLK_TAB) { std::lock_guard<std::mutex> lk(g_kb_m); g_kb_show = !g_kb_show; }
                else if (e.key.keysym.sym == SDLK_ESCAPE) kb_cancel();
                else if (e.key.keysym.sym == SDLK_RETURN || e.key.keysym.sym == SDLK_KP_ENTER) kb_enter();
                else if (e.key.keysym.sym == SDLK_v && (e.key.keysym.mod & (KMOD_CTRL | KMOD_GUI)) && SDL_HasClipboardText()) {
                    char* c = SDL_GetClipboardText(); kb_type(c); SDL_free(c); }
                break;
            case SDL_WINDOWEVENT:
                if (e.window.event == SDL_WINDOWEVENT_SIZE_CHANGED) {
                    // the game keeps its 1280x720 layout; the picture is stretched to the window
                    g_w = e.window.data1; g_h = e.window.data2;
                    set_sizes();
                    logf("window resized to %dx%d", g_w, g_h);
                }
                break;
            }
        }
        if (const char* at = getenv("OAC_AUTOTAP")) {
            int every = 0, tx = g_gw / 2, ty = g_gh / 2; sscanf(at, "%d,%d,%d", &every, &tx, &ty);
            if (every > 0 && frame > 0 && frame % every == 0) {
                logf("autotap at frame %llu (%d,%d)", (unsigned long long)frame, tx, ty);
                jni_call_native(N("MainActivity", "nativeTouchPressed"), activity, {(u64)tx, (u64)ty, 0});
            }
            if (every > 0 && frame > 5 && frame % every == 5) {
                jni_call_native(N("MainActivity", "nativeTouchReleased"), activity, {(u64)tx, (u64)ty, 0});
            }
        }
        // OAC_LIVE=file: commands for a running game (tests). The file is read and deleted when it appears;
        // one per line, n = frames from now: "t n:x,y" tap (as OAC_TAPS), "k n:text" keys, "s n" picture; see also below.
        static std::string live_taps, live_keys; static std::vector<unsigned long long> live_shots;
        if (const char* lf = getenv("OAC_LIVE"); lf && frame % 10 == 0) {
            if (FILE* f = fopen(lf, "r")) {
                char ln[256];
                while (fgets(ln, sizeof ln, f)) {
                    unsigned long long d; int n = 0; char what;
                    if (sscanf(ln, "%c %llu%n", &what, &d, &n) != 2) continue;
                    std::string rest(ln + n); while (!rest.empty() && (rest.back() == '\n' || rest.back() == '\r')) rest.pop_back();
                    std::string cmd = std::to_string(frame + 1 + d) + rest + ";";
                    if (what == 't') live_taps += cmd; else if (what == 'k') live_keys += cmd;
                    else if (what == 'u') ui_dump(game);
                    else if (what == 'h') { for (size_t i = 1; i < rest.size(); i++) keys_test_hold(rest[i], (int)d); }   // "h 40:wd" keys held for 40 frames
                    else if (what == 'c') live_call(game, rest);
                    else if (what == 'w') {   // "w 0:-3" the wheel, "w 0:-3@x,y" with the mouse there
                        float v = 0; int wx = -1, wy = -1; sscanf(rest.c_str(), ":%f@%d,%d", &v, &wx, &wy);
                        g_zoom += v; g_wheel_x = wx; g_wheel_y = wy;
                    }
                    else if (what == 'x') {   // "x 0:Shift+V" a key, as from the keyboard
                        std::string k = rest.substr(1); SDL_Event w{}; w.type = SDL_KEYDOWN;
                        if (k.rfind("Ctrl+", 0) == 0) { w.key.keysym.mod = KMOD_LCTRL; k = k.substr(5); }
                        if (k.rfind("Shift+", 0) == 0) { w.key.keysym.mod = KMOD_LSHIFT; k = k.substr(6); }
                        w.key.keysym.scancode = SDL_GetScancodeFromName(k.c_str()); w.key.keysym.sym = SDL_GetKeyFromScancode(w.key.keysym.scancode);
                        SDL_PushEvent(&w); w.type = SDL_KEYUP; SDL_PushEvent(&w);
                    }
                    else if (what == 'i') kb_type(rest.c_str() + 1);   // "i 0:text" typed, without Enter
                    else if (what == 'm') {   // "m 0:x,y" a click, as from the mouse
                        SDL_Event w{}; w.button.button = SDL_BUTTON_LEFT; int mx = 0, my = 0; sscanf(rest.c_str(), ":%d,%d", &mx, &my);
                        w.button.x = mx * g_w / g_gw; w.button.y = my * g_h / g_gh;
                        w.type = SDL_MOUSEBUTTONDOWN; w.button.type = w.type; SDL_PushEvent(&w); w.type = SDL_MOUSEBUTTONUP; SDL_PushEvent(&w);
                    }
                    else live_shots.push_back(frame + 1 + d);
                }
                fclose(f); remove(lf);
            }
        }
        // OAC_TAPS="frame:x,y;frame:x,y;..." taps at given frames (scripted tests)
        for (const char* taps : {(const char*)getenv("OAC_TAPS"), live_taps.c_str()}) {
            if (!taps) continue;
            for (const char* p = taps; *p;) {
                unsigned long long f; int tx, ty, n = 0;
                if (sscanf(p, "%llu:%d,%d%n", &f, &tx, &ty, &n) != 3) break;
                p += n;
                // "f:x,y>x2,y2@len" drags from (x,y) to (x2,y2) and holds until frame f+len (joystick);
                // "@len+wait": it keeps still for `wait` frames first (icons that are dragged after a long press)
                int x2 = tx, y2 = ty; unsigned long long len = 5, wait = 0;
                if (sscanf(p, ">%d,%d@%llu%n", &x2, &y2, &len, &n) == 3) p += n;
                if (n = 0; sscanf(p, "+%llu%n", &wait, &n) == 1) p += n;
                if (frame == f) { logf("tap at frame %llu (%d,%d)", f, tx, ty); jni_call_native(N("MainActivity", "nativeTouchPressed"), activity, {(u64)tx, (u64)ty, 0}); }
                if (frame > f + wait && frame <= f + wait + 10 && frame < f + len && (x2 != tx || y2 != ty)) {
                    int k = (int)(frame - f - wait);
                    jni_call_native(N("MainActivity", "nativeTouchMoved"), activity, {(u64)(tx + (x2 - tx) * k / 10), (u64)(ty + (y2 - ty) * k / 10), 0});
                }
                if (frame == f + len) jni_call_native(N("MainActivity", "nativeTouchReleased"), activity, {(u64)x2, (u64)y2, 0});
                while (*p == ';' || *p == ' ') p++;
            }
        }
        // OAC_PEEK="frame:off>off>...,len;..." logs guest memory (debug): the first offset is relative to
        // the game library, each further ">off" dereferences the pointer so far and adds off.
        if (const char* pk = getenv("OAC_PEEK")) {
            for (const char* p = pk; *p;) {
                unsigned long long f; int n = 0;
                if (sscanf(p, "%llu:%n", &f, &n) != 1 || !n) break;
                p += n;
                const char* end = strchr(p, ';');
                std::string spec(p, end ? end : p + strlen(p));
                p = end ? end + 1 : p + strlen(p);
                if (f != frame) continue;
                size_t comma = spec.find(','); size_t len = comma == std::string::npos ? 16 : strtoul(spec.c_str() + comma + 1, nullptr, 0);
                std::string path = spec.substr(0, comma);
                u64 a = 0; bool first = true, bad = false; size_t i = 0;
                while (i <= path.size()) {
                    size_t j = path.find('>', i); if (j == std::string::npos) j = path.size();
                    u64 off = strtoull(path.substr(i, j - i).c_str(), nullptr, 0);
                    if (first) { a = (u64)game.base + off; first = false; }
                    else { u64 q = a ? *(u64*)a : 0; if (!q) { bad = true; break; } a = q + off; }
                    i = j + 1;
                }
                if (bad || !a) { logf("[peek] %s -> null", spec.c_str()); continue; }
                if (comma != std::string::npos && spec[comma + 1] == 'w') {   // "path,w": watch writes (debug)
                    extern std::atomic<u64> g_watch_addr;
                    g_watch_addr = a;
#ifndef _WIN32
                    mprotect((void*)(a & ~0xfffull), 0x1000, PROT_READ);
#endif
                    logf("[watch] %s @%llx", spec.c_str(), (unsigned long long)a);
                    continue;
                }
                if (comma != std::string::npos && spec[comma + 1] == '=') {   // "path,=0102" writes bytes (debug)
                    std::string hx = spec.substr(comma + 2);
                    for (size_t k = 0; k + 1 < hx.size(); k += 2) ((u8*)a)[k / 2] = (u8)strtoul(hx.substr(k, 2).c_str(), nullptr, 16);
                    logf("[poke] %s @%llx", spec.c_str(), (unsigned long long)a);
                    continue;
                }
                std::string hex; char b[4];
                for (size_t k = 0; k < len; k++) { snprintf(b, sizeof b, "%02x ", ((u8*)a)[k]); hex += b; }
                logf("[peek] %s @%llx: %s", spec.c_str(), (unsigned long long)a, hex.c_str());
            }
        }
        // OAC_KEYS="frame:text;..." types text into the open text field and presses Enter (scripted tests)
        for (const char* keys : {(const char*)getenv("OAC_KEYS"), live_keys.c_str()}) {
            if (!keys) continue;
            for (const char* p = keys; *p;) {
                unsigned long long f; int n = 0;
                if (sscanf(p, "%llu:%n", &f, &n) != 1 || !n) break;
                p += n; const char* e2 = strchr(p, ';'); std::string t(p, e2 ? e2 - p : strlen(p));
                if (frame == f) { logf("keys at frame %llu: %s", f, t.c_str()); platform_kb_set_text(""); kb_type(t.c_str()); kb_enter(); }
                p += t.size(); while (*p == ';' || *p == ' ') p++;
            }
        }
        keys_update(game);
        {   // a key that touches the screen: finger 3
            static int tx = 0, ty = 0, left = 0;
            if (left && !--left) jni_call_native(N("MainActivity", "nativeTouchReleased"), activity, {(u64)tx, (u64)ty, 3});
            else if (!left && keys_tap(tx, ty)) { left = 4; jni_call_native(N("MainActivity", "nativeTouchPressed"), activity, {(u64)tx, (u64)ty, 3}); }
        }
        // Movement keys (WASD / arrows) -> the on-screen movement joystick (lower left), as a second finger
        // (pointer 1) so the mouse can still turn the camera or tap at the same time. Off while a
        // text field is open. OAC_WASD="frame:keys@len;..." holds keys (w/a/s/d) for scripted tests.
        {
            static bool held = false; static int hx = 0, hy = 0, again = 0;
            int dx = 0, dy = 0;
            if (!platform_kb_active()) {
                dy -= keys_held(HOLD_UP); dy += keys_held(HOLD_DOWN); dx -= keys_held(HOLD_LEFT); dx += keys_held(HOLD_RIGHT);
                if (const char* ws = getenv("OAC_WASD")) {
                    for (const char* p = ws; *p;) {
                        unsigned long long f, len = 30; int n = 0; char keys[8] = {0};
                        if (sscanf(p, "%llu:%7[wasd]@%llu%n", &f, keys, &len, &n) != 3 || !n) break;
                        p += n; while (*p == ';' || *p == ' ') p++;
                        if (frame >= f && frame < f + len)
                            for (char* c = keys; *c; c++) { dy -= *c == 'w'; dy += *c == 's'; dx -= *c == 'a'; dx += *c == 'd'; }
                    }
                }
            }
            dx = dx > 0 ? 1 : dx < 0 ? -1 : 0; dy = dy > 0 ? 1 : dy < 0 ? -1 : 0;
            // Game coordinates. The centre of the game's stick follows a finger farther than 50 points of the
            // interface from it (0x53f210): the push stays inside, or the next direction would start from there.
            int cx = 200, cy = 560, r = 50;
            if (dx || dy) {
                int tx = cx + (int)(dx * r * (dy ? 0.7071f : 1.f)), ty = cy + (int)(dy * r * (dx ? 0.7071f : 1.f)) + (dx ? dy : 0);   // at 45 degrees sharp the game wavers between forward and sideways
                if (!held) {   // finger down on the joystick centre; the push follows next frame
                    held = true; hx = cx; hy = cy;
                    jni_call_native(N("MainActivity", "nativeTouchPressed"), activity, {(u64)cx, (u64)cy, 1});
                } else {
                    // When the direction changes the game lets go of the old one one frame later and forgets the
                    // angle of the new one (0x53fbd8): a real finger never keeps still and says it again, this one
                    // has to be moved a little on purpose.
                    if (tx != hx || ty != hy) { hx = tx; hy = ty; again = 12; }
                    if (again && again--) jni_call_native(N("MainActivity", "nativeTouchMoved"), activity, {(u64)tx, (u64)(ty + (dy ? dy : 1) * (again % 2)), 1});
                }
            } else if (held) {
                held = false;
                jni_call_native(N("MainActivity", "nativeTouchReleased"), activity, {(u64)hx, (u64)hy, 1});
            }
        }
        // Jump key (Space) -> the on-screen jump button, as a third finger (pointer 2): it can be held together
        // with WASD (pointer 1) and a mouse drag on the camera (pointer 0). OAC_JUMP_AT="x,y" moves
        // the button, OAC_JUMP="frame@len;..." holds it for scripted tests.
        {
            static bool held = false;
            static int jx = 0, jy = 0;
            if (!jx) { jx = 1225; jy = 668; if (const char* ja = getenv("OAC_JUMP_AT")) sscanf(ja, "%d,%d", &jx, &jy); }
            bool down = false;
            if (!platform_kb_active()) {
                down = keys_held(HOLD_JUMP);
                if (const char* js = getenv("OAC_JUMP")) {
                    for (const char* p = js; *p;) {
                        unsigned long long f, len = 5; int n = 0;
                        if (sscanf(p, "%llu@%llu%n", &f, &len, &n) != 2 || !n) break;
                        p += n; while (*p == ';' || *p == ' ') p++;
                        if (frame >= f && frame < f + len) down = true;
                    }
                }
            }
            if (down != held) {
                static int px = 0, py = 0;
                held = down;
                if (down) { px = jx; py = jy; keys_jump_at(px, py); logf("jump key down (%d,%d)", px, py); }
                jni_call_native(N("MainActivity", down ? "nativeTouchPressed" : "nativeTouchReleased"), activity, {(u64)px, (u64)py, 2});
            }
        }
        // OAC_WHEEL="frame:notches;..." turns the mouse wheel (scripted tests)
        if (const char* ws = getenv("OAC_WHEEL")) {
            for (const char* p = ws; *p;) {
                unsigned long long f; float v; int n = 0;
                if (sscanf(p, "%llu:%f%n", &f, &v, &n) != 2 || !n) break;
                p += n; while (*p == ';' || *p == ' ') p++;
                if (frame == f) { SDL_Event w{}; w.type = SDL_MOUSEWHEEL; w.wheel.y = (int)v; w.wheel.preciseY = v; SDL_PushEvent(&w); }
            }
        }
        scroll_update(game, mouse_down, touch0);
        zoom_update(game);
        look_update(game);
        {
            std::string done; bool fin = false;
            { std::lock_guard<std::mutex> lk(g_kb_m); if (g_kb_finish) { g_kb_finish = false; fin = true; done = g_kb_text; } }
            if (fin) {
                logf("keyboard finish: %s", g_kb_pw ? "(password)" : done.c_str());
                jni_call_native(N("GameRenderer", "onKeyboardFinish"), cls_rend, {(u64)jstr(platform_kb_text())});
                platform_kb_close();
            }
        }
        // OAC_RESIZE="frame:WxH" resizes the window (scripted tests)
        if (const char* rs = getenv("OAC_RESIZE")) {
            unsigned long long f; int w, h;
            if (sscanf(rs, "%llu:%dx%d", &f, &w, &h) == 3 && frame == f) SDL_SetWindowSize(g_win, w, h);
        }
        if (frame == 60) jni_call_native(N("PackageUtils_JNIBridge", "SetConnectionType"), cls_bridge, {1});
        auto t0 = std::chrono::steady_clock::now();
        glClear_(0x4000);
        jni_call_native(N("GameRenderer", "nativeRender"), cls_rend);
        {
            int dw, dh; SDL_GL_GetDrawableSize(g_win, &dw, &dh);
            overlay_begin(dw, dh); keys_draw(game); kb_draw(); overlay_end();
        }
        {
            const char* shot = getenv("OAC_SHOT_EVERY");
            if ((shot && frame % atoi(shot) == 0) || std::count(live_shots.begin(), live_shots.end(), frame)) {
                auto rp = (void (*)(int, int, int, int, unsigned, unsigned, void*))SDL_GL_GetProcAddress("glReadPixels");
                std::vector<u8> px(g_w * g_h * 4);
                rp(0, 0, g_w, g_h, 0x1908, 0x1401, px.data());
                std::string fn = g_root_dir + "/shot_" + std::to_string(frame) + ".rgba";
                FILE* f = fopen(fn.c_str(), "wb"); fwrite(&g_w, 4, 1, f); fwrite(&g_h, 4, 1, f); fwrite(px.data(), 1, px.size(), f); fclose(f);
            }
        }
        SDL_GL_SwapWindow(g_win);
        if (++frame % 300 == 0 && g_verbose) { logf("frame %llu", (unsigned long long)frame); hle_dump_stats(); }
        auto dt = std::chrono::steady_clock::now() - t0;
        auto target = std::chrono::milliseconds(33);
        if (dt < target) std::this_thread::sleep_for(target - dt);
    }
    (void)cls_main;
    SDL_Quit();
    return 0;
}
