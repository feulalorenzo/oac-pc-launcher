// Keyboard control. The game was made for fingers, but every window has a method that shows it and the game kept the
// code for its gamepad: the keys call those functions (offsets of libGame 4.2.5) on the game's own thread.
#include "keys.h"
#include "hle.h"
#include "overlay.h"
#include "platform.h"
#include <SDL.h>
#include <algorithm>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <set>
#include <vector>

enum Kind { AUTOWALK = -1, TAB, TOP, MAP, CHAT, GUILD, CALL, ENEMY, INTERACT, BAR, PAGE, WHEEL, SLOT, HOLD, KEYS, FULL };
struct Action { const char* id; const char* label; Kind kind; int arg; const char* def; int key; };
static const int SHIFT = 0x10000;
struct Group { const char* title; int first, count; };

// arg: TAB = page of the main menu; TOP = button of the banner at the top (field of DlgOnlineBonusHints); CALL = function
// of the gamepad code (hero in x1); WHEEL = place on the wheel; SLOT = place on the bar on the right.
static std::vector<Action> g_a = {
    {"character", "Character", TAB, 1, "C"}, {"bag", "Bag (inventory)", TAB, 0, "I"}, {"quests", "Quests", TAB, 2, "L"},
    {"spells", "Spells and talents", TAB, 3, "K"}, {"social", "Social (friends)", TAB, 4, "O"}, {"activities", "Activities", TAB, 5, "H"},
    {"team", "Team", TAB, 6, "P"}, {"options", "Options", TAB, 7, "Shift+F12"}, {"map", "Map", MAP, 0, "M"}, {"chat", "Chat", CHAT, 0, "Return"},
    {"guild", "Guild", GUILD, 0, "G"}, {"dungeons", "Dungeons", TOP, 0x2b0, "U"}, {"league", "League", TOP, 0x2a0, "J"},
    {"events", "Events", TOP, 0x2b8, "Y"}, {"daily", "Daily bonus", TOP, 0x298, "N"}, {"shop", "Shop", TOP, 0x2c0, "T"},
    {"lotto", "Lotto", TOP, 0x290, ""}, {"arcade", "Arcade", TOP, 0x2a8, ""},
    {"forward", "Move forward", HOLD, HOLD_UP, "W"}, {"back", "Move back", HOLD, HOLD_DOWN, "S"}, {"left", "Move left", HOLD, HOLD_LEFT, "A"},
    {"right", "Move right", HOLD, HOLD_RIGHT, "D"}, {"jump", "Jump", HOLD, HOLD_JUMP, "Space"},
    {"look_left", "Turn left", HOLD, LOOK_LEFT, "Left"}, {"look_right", "Turn right", HOLD, LOOK_RIGHT, "Right"},
    {"look_up", "Look up", HOLD, LOOK_UP, "Up"}, {"look_down", "Look down", HOLD, LOOK_DOWN, "Down"},
    {"target", "Nearest enemy", ENEMY, 0, "Tab"}, {"target_friend", "Next friend", CALL, 0x2bba58, "Shift+Tab"},
    {"target_none", "Clear target", CALL, 0x2bc05c, "X"}, {"interact", "Talk / loot the target", INTERACT, 0, "E"},
    {"autowalk", "Walk by itself", AUTOWALK, 0, "R"}, {"spell_bar", "Open / close spell bar", BAR, 0, "V"},
    {"spell_bar_page", "Other page of the bar", PAGE, 0, "Shift+V"}, {"keys", "This window", KEYS, 0, "F12"},
    {"fullscreen", "Full screen", FULL, 0, "F11"},
    {"spell1", "Wheel 1", WHEEL, 0, "1"}, {"spell2", "Wheel 2", WHEEL, 1, "2"}, {"spell3", "Wheel 3", WHEEL, 2, "3"},
    {"spell4", "Wheel 4", WHEEL, 3, "4"}, {"spell5", "Wheel 5", WHEEL, 4, "5"}, {"spell6", "Wheel 6", WHEEL, 5, "6"},
};
static std::vector<Group> g_groups;
static const int kSlots = 28, kPage = 14;

static LoadedModule* g_game = nullptr;
static bool g_open = false;          // the keys window
static int g_pick = -1;              // action that waits for its key
static int g_first_slot = 0;
static int g_wait = -1, g_wait_tries = 0, g_wait_frames = 0;   // action that waits for another window to close
static bool hold_down(KeyHold what);
// "Walk by itself": as if the forward key were down. Systems switch a trackpad off while a key is down (palm rejection), so
// this is how the hero walks while the trackpad turns the camera. The game's own switch (0x2bc370) does nothing when still.
static bool g_autowalk = false;
static u64 g_talk = 0; static int g_talk_frames = 0;           // character to talk to on arrival
static std::vector<int> g_pressed;   // actions to run this frame
static bool g_back = false;          // Esc
static int g_tap_x = 0, g_tap_y = 0, g_tap_in = -1;
static int g_hint = 900;             // frames the reminder of the keys window stays (30 s)

// ---------------------------------------------------------------- names and file
static int key_from_name(std::string s) {
    int mod = 0;
    if (s.rfind("Shift+", 0) == 0) { mod = SHIFT; s = s.substr(6); }
    if (s.rfind("Mouse ", 0) == 0) return mod | (kMouseKey + atoi(s.c_str() + 6));
    int sc = SDL_GetScancodeFromName(s.c_str());
    return sc ? mod | sc : 0;
}
static std::string key_name(int key, bool shown) {   // shown: as printed on this keyboard; else the name for the file
    if (!key) return "";
    int k = key & (SHIFT - 1);
    std::string s = key & SHIFT ? "Shift+" : "";
    if (k >= kMouseKey) return s + "Mouse " + std::to_string(k - kMouseKey);
    std::string n = shown ? SDL_GetKeyName(SDL_GetKeyFromScancode((SDL_Scancode)k)) : "";
    if (n.empty()) n = SDL_GetScancodeName((SDL_Scancode)k);
    return shown && n == "Return" ? s + "Enter" : s + n;
}
static std::string short_name(int key) {             // for the corner of an icon
    std::string s = key_name(key, true);
    if (s.rfind("Shift+", 0) == 0) s = "S+" + s.substr(6);
    size_t m = s.find("Mouse "); if (m != std::string::npos) s.replace(m, 6, "M");
    return s;
}
static std::filesystem::path file() { return std::filesystem::u8path(g_root_dir + "/keys.txt"); }
static void save() {
    std::ofstream f(file(), std::ios::trunc);
    f << "# Keys of the game: change them in the game (F12) or here, one \"action = key\" a line; nothing after = is no key.\n"
         "# Names are those of a US keyboard; Shift+key and Mouse 2 (middle), Mouse 4, Mouse 5 can be used too.\n";
    for (auto& a : g_a) f << a.id << " = " << key_name(a.key, false) << "\n";
}
static void defaults() { for (auto& a : g_a) a.key = key_from_name(a.def); }
void keys_init() {
    static const char* const slot_keys[kSlots] = {"7", "8", "9", "0", "-", "=", "Shift+1", "Shift+2", "Shift+3", "Shift+4", "Shift+5", "Shift+6",
        "Shift+7", "Shift+8", "Shift+9", "Shift+0", "Shift+-", "Shift+=", "F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8", "F9", "F10"};
    g_first_slot = (int)g_a.size();
    for (int i = 0; i < kSlots; i++) {
        std::string id = "bar" + std::to_string(i + 1), label = "Bar " + std::to_string(i + 1);
        g_a.push_back({strdup(id.c_str()), strdup(label.c_str()), SLOT, i, slot_keys[i], 0});
    }
    g_groups = {{"Windows", 0, 18}, {"Movement", 18, 5}, {"Camera", 23, 4}, {"Actions", 27, 9}, {"Spells: wheel", 36, 6}, {"Spells: bar on the right", g_first_slot, kSlots}};
    defaults();
    std::ifstream f(file()); std::string line;
    if (!f) { save(); return; }
    std::set<const Action*> read;
    while (std::getline(f, line)) {
        size_t eq = line.find('='); if (line.empty() || line[0] == '#' || eq == std::string::npos) continue;
        auto trim = [](std::string s) { size_t a = s.find_first_not_of(" \t\r"), b = s.find_last_not_of(" \t\r"); return a == std::string::npos ? std::string() : s.substr(a, b - a + 1); };
        std::string id = trim(line.substr(0, eq)), key = trim(line.substr(eq + 1));
        for (auto& a : g_a) if (id == a.id) {
            a.key = key_from_name(key); read.insert(&a);
            if (!key.empty() && !a.key) logf("keys.txt: unknown key \"%s\" for %s", key.c_str(), a.id);
        }
    }
    auto action = [&](const char* id) { return &*std::find_if(g_a.begin(), g_a.end(), [&](auto& a) { return !strcmp(a.id, id); }); };
    bool old = !read.count(action("fullscreen"));
    if (old && action("keys")->key == SDL_SCANCODE_F11) {   // up to 0.4.5 this window was on F11 and the options on F12
        if (action("options")->key == SDL_SCANCODE_F12) action("options")->key = SHIFT | SDL_SCANCODE_F12;
        bool taken = std::any_of(g_a.begin(), g_a.end(), [](auto& a) { return a.key == SDL_SCANCODE_F12; });
        if (!taken) action("keys")->key = SDL_SCANCODE_F12;
    }
    for (auto& a : g_a) if (a.key && !read.count(&a))      // an action newer than the file: its key may be taken there
        for (auto& b : g_a) if (read.count(&b) && b.key == a.key) { a.key = 0; break; }
    if (old) save();
}
static void bind(int i, int key) {
    if (key) for (auto& a : g_a) if (a.key == key) a.key = 0;   // a key does one thing
    g_a[i].key = key;
    logf("keys: %s = %s", g_a[i].id, key ? key_name(key, false).c_str() : "none");
    save();
}

// ---------------------------------------------------------------- the game's windows
static u64 at(u64 off) { return *(u64*)((u64)g_game->base + off); }
static u64 fn(u64 off) { return (u64)g_game->base + off; }
static u64 ui() { return at(0x1644628); }
static u64 win(int off) { u64 u = ui(); return u ? *(u64*)(u + off) : 0; }
static bool vis(int off) { u64 w = win(off); return w && (call_guest(*(u64*)(*(u64*)w + 0xa8), {w}) & 1); }
static void show(int off, bool on) { u64 w = win(off); if (w) call_guest(*(u64*)(*(u64*)w + 0x90), {w, on, 1}); }
static u64 hero() { u64 world = at(0x1644638); return world && ui() ? call_guest(fn(0x2c3100), {world}) : 0; }
enum { W_HUD = 0x200, W_WHEEL = 0x218, W_CHAT = 0x258, W_BAR = 0x270, W_BASE = 0x290, W_LOOT = 0x298, W_MENU = 0x2d0, W_MAP = 0x338 };
static bool in_world() { return ui() && hero() && vis(W_HUD); }
static int menu_tab() { u64 m = win(W_MENU); return m && (*(u8*)(m + 0x438) & 1) ? *(int*)(m + 0x430) : -1; }
// DlgBase is the parent of most windows (its children: +0x40..+0x48) and is shown with any of them, also with the small
// ones that stay on the screen while playing: the frames of the group (as long as one is in a group), the dice for an
// item, the offer icon, the animation of a new spell. Those do not count.
static bool base_covers() {
    if (!vis(W_BASE)) return false;
    u64 b = win(W_BASE);
    for (u64* c = *(u64**)(b + 0x40); c != *(u64**)(b + 0x48); c++) {
        if (!*c || !(call_guest(*(u64*)(*(u64*)*c + 0xa8), {*c}) & 1)) continue;
        bool small = false;
        for (int w : {0x328, 0x2a8, 0x750, 0x3e0}) small |= *c == win(w);
        if (!small) return true;
    }
    return false;
}
// a window over the whole screen (the main menu leaves the right side free and does not count)
static bool covered() {
    if (menu_tab() >= 0) return false;
    if (base_covers() || vis(W_CHAT)) return true;
    for (int w : {0x338, 0x340, 0x248, 0x358, 0x5c0, 0x5c8, 0x5d8, 0x640, 0x648, 0x6d8, 0x710}) if (vis(w)) return true;
    return false;
}
bool keys_window_open() { return g_game && ui() && (!in_world() || menu_tab() >= 0 || covered() || vis(W_LOOT)); }
WheelHow keys_wheel_at(int& x, int& y, bool up) {
    bool side = x > 290 && x < 912;
    if (menu_tab() >= 0 && x >= 912) return WHEEL_NONE;                                      // beside the menu: the world
    if (vis(0x358) && !vis(0x378)) { x = up ? 320 : 524; y = 674; return WHEEL_TAP; }       // the shop: its two arrows
    if (vis(0x360) && x >= 440 && x < 850) { x = up ? 446 : 712; y = 375; return WHEEL_PAGE; }        // the bag beside a merchant's Sell
    if (menu_tab() == 0 && vis(0x2b0) && side) { x = up ? 370 : 668; y = 294; return WHEEL_PAGE; }   // the bag: between its cells
    // In the options a finger on a slider moves it (camera sensitivity, volume): it comes down lower, where there are none.
    if (vis(0x408) && side) y = up ? 440 : 640;
    return WHEEL_FINGER;
}
static void back() {   // what the Back button of a phone does: closes the window on top, or opens the menu
    if (vis(W_CHAT)) { show(W_CHAT, false); return; }
    call_guest(fn(0x288c74), {4}); call_guest(fn(0x288e4c), {4});
}
bool keys_report_open() { return g_game && vis(0x4c8); }
static bool bar_open() { u64 b = win(W_BAR); return b && *(u8*)(b + 0x8f8); }
static void toggle_bar() {   // as a touch on its arrow: the one that opens (+0x288) or the one that closes (+0x280)
    if (u64 b = win(W_BAR)) call_guest(fn(0x4873d4), {b, fn(0x11a0836), *(u64*)(b + (bar_open() ? 0x280 : 0x288)), 0, 0});
}
static int bar_page() { u64 b = win(W_BAR); return b && *(u8*)(b + 0x846) ? 1 : 0; }

// Uses a place of the bar. The gamepad code (0x48c334) reaches 8 places a page: it is given place 0 with the arrays
// of contents (+0x980, 16 bytes each) and of icons (+0x968, 0x60 each) moved forward, so every place works.
static void use_slot(int i) {
    u64 b = win(W_BAR); if (!b) return;
    if (!bar_open()) call_guest(fn(0x485cb4), {b});   // reads the contents, as when it opens
    u64 data = *(u64*)(b + 0x980), icons = *(u64*)(b + 0x968); u8 page = *(u8*)(b + 0x846);
    if (!data || !icons) return;
    *(u64*)(b + 0x980) = data + 16 * i; *(u64*)(b + 0x968) = icons + 0x60 * i; *(u8*)(b + 0x846) = 0;
    u64 r = call_guest(fn(0x48c334), {b, 0, 0});
    *(u64*)(b + 0x980) = data; *(u64*)(b + 0x968) = icons; *(u8*)(b + 0x846) = page;
    if (g_verbose) logf("keys: bar %d (%s %u) -> %d", i + 1, *(u32*)(data + 16 * i) ? "spell" : "item", *(u32*)(data + 16 * i + 8), (int)(r & 1));
}

static bool toggled_off(const Action& a) {   // the key of the window that is open closes it
    switch (a.kind) {
    case TAB: return menu_tab() == a.arg;
    case MAP: return vis(W_MAP) || vis(0x340);
    case CHAT: return false;
    case GUILD: return vis(0x5c8) || vis(0x5d8);
    case TOP:
        switch (a.arg) {
        case 0x298: return vis(0x240) || vis(0x248);
        case 0x2a0: return vis(0x640) || vis(0x648);
        case 0x2b0: case 0x2b8: return vis(0x5c0);
        case 0x2c0: return vis(0x358);
        case 0x290: return vis(0x6d8);
        default: return vis(0x710);
        }
    default: return false;
    }
}

static void close_menu() {   // as its X (0x507a54): the page, then the menu if it is still there
    static const int pages[] = {0x2b0, 0x2d8, 0x2c8, 0x388, 0x3f0, 0x580, 0x330, 0x408};
    int t = menu_tab(); if (t < 0) return;
    if (t < 8 && vis(pages[t])) show(pages[t], false);
    if (menu_tab() >= 0) show(W_MENU, false);
}

// The game's own "next enemy" (0x2bb9a4) takes friends too when there is no target, and only what the camera sees. Here: the
// nearest living enemy, also behind the hero; pressed again within a few seconds, the next one farther away.
static void nearest_enemy(u64 h) {
    static std::set<u64> seen; static Uint32 last = 0;
    static const float kRange = 64;                          // as in 0x2bb9a4
    u64 world = at(0x1644638), old = call_guest(fn(0x2fb658), {h}), best = 0;
    if (Uint32 now = SDL_GetTicks(); now - last > 4000) { seen.clear(); last = now; } else last = now;
    if (old) seen.insert(*(u64*)(old + 8));
    auto method = [](u64 obj, int offset) { return *(u64*)(*(u64*)obj + offset); };
    std::vector<u64> all;                                    // the units around: a std::map, walked as in 0x2d2db0
    for (u64 n = *(u64*)(world + 0x30), end = world + 0x38; n != end;) {
        all.push_back(*(u64*)(n + 0x28));
        if (u64 r = *(u64*)(n + 8)) { n = r; while (*(u64*)n) n = *(u64*)n; }
        else { u64 c = n; n = *(u64*)(c + 0x10); while (*(u64*)n != c) { c = n; n = *(u64*)(c + 0x10); } }
    }
    for (int turn = 0; turn < 2 && !best; turn++) {
        float near = kRange;
        for (u64 o : all) {
            if (!o || o == h || o == old || !*(u64*)(o + 0x98) || !*(u8*)(o + 0x68) || seen.count(*(u64*)(o + 8))) continue;
            if (call_guest(method(o, 0x240), {o}) & 1) continue;             // dead
            if (!(call_guest(method(h, 0x148), {h, o}) & 1)) continue;       // not an enemy
            float d = call_guest_f(fn(0x2d2fdc), {h, o});
            if (d < near) { near = d; best = o; }
        }
        if (!best) seen.clear();                             // all of them had their turn: from the nearest again
        else if (g_verbose) logf("keys: enemy %llx at %.1f m", (unsigned long long)*(u64*)(best + 8), near);
    }
    if (!best) return;
    if (old && (**(u32**)(old + 0x28) & 0x12) != 0x12) call_guest(method(h, 0x268), {h, old});   // as in 0x2dc56c
    call_guest(method(h, 0x200), {h, best});
    call_guest(fn(0x57c960), {at(0x1644630), best});         // the server is told
}

static void run(int i, bool retry) {
    Action& a = g_a[i]; u64 h = hero();
    bool window = a.kind >= TAB && a.kind <= GUILD;
    if (g_verbose) logf("keys: %s", a.id);
    if (window && !(a.kind == CHAT && vis(W_CHAT))) {
        if (!retry && toggled_off(a)) { if (a.kind == TAB) close_menu(); else back(); return; }
        bool other = a.kind == TAB ? covered() : covered() || menu_tab() >= 0;
        if (other) {   // one window at a time: first the one that is open goes away
            if (retry && --g_wait_tries <= 0) { g_wait = -1; return; }
            if (!retry) g_wait_tries = 5;
            back(); g_wait = i; g_wait_frames = 8; return;
        }
    }
    g_wait = -1;
    switch (a.kind) {
    case TAB:
        if (menu_tab() >= 0) call_guest(fn(0x507068), {win(W_MENU), (u64)a.arg, 0});
        else if (u64 m = win(W_MENU)) { *(int*)(m + 0x430) = a.arg; show(W_MENU, true); }   // it opens on the page it was left
        break;
    case TOP: if (u64 w = win(0x660)) call_guest(fn(0x463bb0), {w, fn(0x11a0836), *(u64*)(w + a.arg), 0, 0}); break;
    case GUILD: if (u64 w = win(0x5d0)) call_guest(fn(0x3ed000), {w, fn(0x11a0836), *(u64*)(w + 0x258), 0, 0}); break;
    case MAP: {   // as a touch on the compass (0x450e34)
        u64 zone = at(0x1646c48), m = win(W_MAP);
        if (!zone || !*(u64*)(zone + 0x38) || !m) break;
        *(u32*)(m + 0x500) = 0; call_guest(fn(0x5f91a4), {m}); show(W_MAP, true);
        break; }
    case CHAT:   // the chat, then its first button ("Speak"), which opens the text field
        if (!vis(W_CHAT)) { show(W_CHAT, true); g_tap_in = 12; } else g_tap_in = 0;
        g_tap_x = 125; g_tap_y = 342;
        break;
    case AUTOWALK: g_autowalk = !g_autowalk && !covered() && menu_tab() < 0; break;
    case INTERACT: g_autowalk = false; call_guest(fn(0x2bbb24), {0, h}); g_talk = *(u64*)(h + 0x520); g_talk_frames = 0; break;
    case CALL:
        call_guest(fn(a.arg), {0, h});
        if (a.arg == 0x2bc05c && !*(u64*)(h + 0x520)) call_guest(fn(0x54edec), {at(0x1644630)});   // the server is told: no more attack
        break;
    case ENEMY: if (!covered()) nearest_enemy(h); break;
    case BAR: toggle_bar(); break;
    case PAGE: if (u64 b = win(W_BAR); b && bar_open()) call_guest(fn(0x48c1cc), {b}); break;
    case WHEEL: {
        if (covered()) break;
        u32 spell = (u32)call_guest(fn(0x2cfaac), {h, (u64)a.arg});
        if (g_verbose) logf("keys: wheel %d = spell %u", a.arg + 1, spell);
        if (spell && spell != ~0u) call_guest(fn(0x2cf730), {h, spell, 0});
        break; }
    case SLOT: if (!covered()) use_slot(a.arg); break;
    default: break;
    }
}

// The key above walks to the target and touches it: loot, merchants and the like open by themselves. A character that only
// has something to say waits for the speech bubble at the top (0x678da8, button 7): it is pressed here on arrival.
static void talk_on_arrival() {
    u64 h = hero(), t = h ? call_guest(fn(0x2fb658), {h}) : 0; int n = ++g_talk_frames;
    bool moved = hold_down(HOLD_UP) || hold_down(HOLD_DOWN) || hold_down(HOLD_LEFT) || hold_down(HOLD_RIGHT);
    if (!t || *(u64*)(h + 0x520) != g_talk || n > 450 || moved || covered() || menu_tab() >= 0) { g_talk = 0; return; }
    if (n < 20 || *(int*)(h + 0x9838)) return;   // still walking
    g_talk = 0;
    if ((**(u32**)(t + 0x28) & 0x40a) != 0x40a) return;                          // not a creature
    if (call_guest(*(u64*)(*(u64*)h + 0x148), {h, t}) & 1) return;               // an enemy
    if (g_verbose) logf("keys: talk after %d frames", n);
    if (u64 w = win(0x3e8)) *(u64*)(w + 0xd8) = *(u64*)(t + 8);
    call_guest(fn(0x596d44), {at(0x1644630), *(u64*)(t + 8)});
}

static void open_keys(bool on) {
    g_open = on; g_pick = -1; g_hint = 0;
    if (on && !bar_open() && !covered()) toggle_bar();   // to choose the keys on the bar itself
}

// ---------------------------------------------------------------- input
bool keys_press(int key, bool shift) {
    if (key == SDL_SCANCODE_LSHIFT || key == SDL_SCANCODE_RSHIFT || !key) return false;
    int k = key | (shift ? SHIFT : 0);
    if (g_open && g_pick >= 0) {
        if (key == SDL_SCANCODE_ESCAPE) { g_pick = -1; return true; }
        if (key == SDL_SCANCODE_DELETE || key == SDL_SCANCODE_BACKSPACE) k = 0;
        if (g_a[g_pick].kind == HOLD && k) k &= SHIFT - 1;
        bind(g_pick, k); g_pick = -1; return true;
    }
    if (key == SDL_SCANCODE_ESCAPE) { if (g_open) g_open = false; else g_back = true; return true; }
    for (size_t i = 0; i < g_a.size(); i++) if (g_a[i].key == k && g_a[i].kind != HOLD) {
        if (g_a[i].kind == FULL) platform_toggle_fullscreen();      // also before the hero is in the world
        else if (!g_open || g_a[i].kind == KEYS) g_pressed.push_back((int)i);
        return true;
    }
    return false;
}
bool keys_typing(int key, bool shift) {
    if (key < SDL_SCANCODE_F1 || key > SDL_SCANCODE_F12) return false;
    for (auto& a : g_a) if (a.kind == FULL && a.key == (key | (shift ? SHIFT : 0))) { platform_toggle_fullscreen(); return true; }
    return false;
}
static int g_test_hold[HOLD_COUNT];
void keys_test_hold(char key, int frames) { for (int i = 0; i < HOLD_COUNT; i++) if ("wsad jlik"[i] == key) g_test_hold[i] = frames; }
static bool hold_down(KeyHold what) {
    if (g_test_hold[what] > 0) return true;
    if (g_open || platform_kb_active() || (SDL_GetModState() & (KMOD_CTRL | KMOD_ALT | KMOD_GUI))) return false;
    const Uint8* k = SDL_GetKeyboardState(nullptr);
    static const int arrows[] = {SDL_SCANCODE_UP, SDL_SCANCODE_DOWN, SDL_SCANCODE_LEFT, SDL_SCANCODE_RIGHT};
    if (what < HOLD_JUMP && k[arrows[what]] && std::none_of(g_a.begin(), g_a.end(), [&](auto& a) { return a.key == arrows[what]; })) return true;
    for (auto& a : g_a) if (a.kind == HOLD && a.arg == what && a.key)
        return a.key >= kMouseKey ? SDL_GetMouseState(nullptr, nullptr) & SDL_BUTTON(a.key - kMouseKey) : k[a.key];
    return false;
}
// Movement is a finger on the lower corners of the screen: under a window it would press the buttons of the window.
// The loot window keeps the hero still: walking away closes it.
static bool g_leave_loot = false;
bool keys_held(KeyHold what) {
    if (!g_game || !(hold_down(what) || (what == HOLD_UP && g_autowalk)) || !in_world() || menu_tab() >= 0) return false;
    if (what < HOLD_JUMP && vis(W_LOOT) && !vis(W_CHAT)) { g_leave_loot = true; return false; }
    return !covered();
}
bool keys_jump_at(int& x, int& y) {
    u64 b = g_game && in_world() && bar_open() ? win(W_BAR) : 0, button = b ? *(u64*)(b + 0x6d0) : 0;
    if (!button) return false;
    u64 m = call_guest(fn(0x8a74a4), {button});   // its corner, 1/20 of a point, and the scale of the interface (as in 0x4c7d24)
    if (!m) return false;
    x = (int)(*(float*)(m + 8) / 20 * *(float*)at(0x1620000)) + 52; y = (int)(*(float*)(m + 0x14) / 20 * *(float*)at(0x1620368)) + 50;
    if (g_verbose) logf("keys: jump button of the bar at %d,%d", x, y);
    return true;
}
bool keys_tap(int& x, int& y) {
    if (g_tap_in < 0 || g_tap_in-- > 0) return false;
    x = g_tap_x; y = g_tap_y; return true;
}

void keys_update(LoadedModule& game) {
    g_game = &game;
    for (int& n : g_test_hold) if (n > 0) n--;
    std::vector<int> now; now.swap(g_pressed);
    bool esc = g_back; g_back = false;
    // a window, the loot or the forward / back key end the walk
    if (g_autowalk && (hold_down(HOLD_UP) || hold_down(HOLD_DOWN) || !in_world() || menu_tab() >= 0 || vis(W_LOOT) || covered())) g_autowalk = false;
    if (g_leave_loot) { g_leave_loot = false; if (in_world() && vis(W_LOOT)) back(); }
    if (g_talk && now.empty() && !esc) { if (in_world()) talk_on_arrival(); else g_talk = 0; }
    if (!esc && now.empty() && g_wait < 0) return;
    if (!in_world()) { g_talk = 0; g_wait = -1; if (esc && ui()) back(); return; }
    if (esc) { g_wait = -1; back(); return; }
    if (g_wait >= 0 && now.empty()) { if (--g_wait_frames <= 0) run(g_wait, true); return; }
    for (int i : now) {
        if (g_a[i].kind == KEYS) { open_keys(!g_open); continue; }
        run(i, false);
    }
}

// ---------------------------------------------------------------- picture
static const float X0 = 16, Y0 = 12, PW = 1066, PH = 696, COL = 350, ROW = 23.5f;
struct Cell { float x, y, w, h; int action; };   // action < 0: buttons -1 defaults, -2 close
static std::vector<Cell> g_cells;

// Middle of the places of the bar on the 1280x720 screen, 7 rows of 2 a page
static void slot_pos(int in_page, float& x, float& y) { x = in_page & 1 ? 1238 : 1148; y = (bar_page() ? 90 : 60) + 94.f * (in_page / 2); }
static const float kWheelPos[3][2] = {{1096, 672}, {1148, 584}, {1232, 532}};

static void tag(float cx, float y, int key, unsigned bg = 0x000000b0, unsigned fg = 0xffe9a8ff) {
    std::string s = short_name(key); if (s.empty()) return;
    float w = overlay_text_width(17, s);
    overlay_rect(cx - w / 2 - 4, y, w + 8, 20, bg); overlay_text(cx - w / 2, y - 1, 17, fg, s);
}
static void draw_bar_tags() {
    for (int i = 0; i < kPage; i++) {
        int a = g_first_slot + bar_page() * kPage + i; float x, y; slot_pos(i, x, y);
        if (g_open) g_cells.push_back({x - 42, y - 42, 84, 84, a});
        if (g_open && a == g_pick) overlay_rect(x - 42, y - 42, 84, 84, 0xffd04060);
        tag(x, y + 20, g_a[a].key);
    }
}
static void draw_window() {
    overlay_rect(X0, Y0, PW, PH, 0x1c130cf4); overlay_rect(X0, Y0, PW, 44, 0x3a2614ff);
    overlay_text(X0 + 16, Y0 + 9, 22, 0xffe9a8ff, "Keys");
    overlay_text(X0 + 90, Y0 + 13, 16, 0xd8c8a8ff, g_pick >= 0 ? "Press the new key for \"" + std::string(g_a[g_pick].label) + "\"  (Esc = leave it, Del = no key)"
                                                              : "Click an action, or a place of the bar on the right, then press the key");
    float bx = X0 + PW - 200;
    for (auto [label, w, id] : {std::tuple<const char*, float, int>{"Defaults", 100, -1}, {"Close", 76, -2}}) {
        overlay_rect(bx, Y0 + 7, w, 30, 0x6b4a26ff); overlay_text(bx + (w - overlay_text_width(16, label)) / 2, Y0 + 12, 16, 0xffffffff, label);
        g_cells.push_back({bx, Y0 + 7, w, 30, id}); bx += w + 10;
    }
    float x = X0 + 12, y = Y0 + 54;
    for (auto& g : g_groups) {
        if (y + ROW * 3 > Y0 + PH) { x += COL; y = Y0 + 54; }
        overlay_text(x + 4, y + 1, 17, 0xffb84dff, g.title); y += ROW;
        for (int i = g.first; i < g.first + g.count; i++) {
            if (y + ROW > Y0 + PH) { x += COL; y = Y0 + 54; }
            bool pick = i == g_pick;
            overlay_rect(x, y, COL - 14, ROW - 2, pick ? 0x8a6420ff : 0xffffff12);
            overlay_text(x + 8, y + 1, 16, 0xf4ead4ff, g_a[i].label);
            std::string k = pick ? "..." : g_a[i].key ? key_name(g_a[i].key, true) : "none";
            overlay_text(x + COL - 24 - overlay_text_width(16, k), y + 1, 16, g_a[i].key || pick ? 0xffe9a8ff : 0x9a8a74ff, k);
            g_cells.push_back({x, y, COL - 14, ROW - 2, i}); y += ROW;
        }
        y += 6;
    }
}
bool keys_mouse(int x, int y, bool down) {
    static bool took = false;
    if (!down) { bool t = took; took = false; return t; }
    if (!g_open) return false;
    took = true; g_pick = -1;
    for (auto& c : g_cells) if (x >= c.x && x < c.x + c.w && y >= c.y && y < c.y + c.h) {
        if (c.action == -2) g_open = false;
        else if (c.action == -1) { defaults(); save(); }
        else g_pick = c.action;
        break;
    }
    return true;
}

void keys_draw(LoadedModule& game) {
    g_game = &game; g_cells.clear();
    if (!in_world()) { g_open = false; return; }
    if (!covered()) {
        if (bar_open()) draw_bar_tags();
        else if (vis(W_WHEEL) && (menu_tab() < 0 || menu_tab() == 3)) {   // (of the menu only the spells show it)
            // the turn of the wheel in twelfths, cut and not rounded: a quarter turn, the second page, gives 2 and not 3
            int first = (int)call_guest(fn(0x692384), {ui()}) >= 2 ? 3 : 0;
            for (int i = 0; i < 3; i++) tag(kWheelPos[i][0], kWheelPos[i][1] + 20, g_a[g_first_slot - 6 + first + i].key);
        }
        if (menu_tab() >= 0) for (int i = 0; i < 8; i++) for (auto& a : g_a) if (a.kind == TAB && a.arg == i) tag(238, 124 + 75.f * i, a.key, 0x3a2614c0);
    }
    if (g_open) draw_window();
    else if (g_hint > 0 && !covered()) {
        g_hint--;
        for (auto& a : g_a) if (a.kind == KEYS && a.key) {
            std::string s = key_name(a.key, true) + ": all the keys"; float w = overlay_text_width(18, s);
            overlay_rect(640 - w / 2 - 12, 130, w + 24, 30, 0x000000a0); overlay_text(640 - w / 2, 134, 18, 0xffe9a8ff, s);
        }
    }
}
