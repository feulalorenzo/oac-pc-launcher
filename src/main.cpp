#include "local_server.h"
#include "cpu.h"
#include "elf_loader.h"
#include "hle.h"
#include "jni.h"
#include "platform.h"
#include <cstdio>
#include <filesystem>
#ifdef _WIN32
#include <windows.h>
#include <cstdlib>
static void ignore_invalid_param(const wchar_t*, const wchar_t*, const wchar_t*, unsigned, uintptr_t) {}
#endif

#ifdef __APPLE__
#include "mac.h"
#endif

namespace fs = std::filesystem;

#include "miniz.h"

static LoadedModule g_game;

// Look for the user's game files: gamedata/base.apk (or any .apk next to the exe / in
// gamedata) and the main OBB; extract lib/arm64-v8a/libGame.so from the APK on first run.
static std::string find_file(const std::vector<std::string>& dirs, const std::vector<std::string>& names, const char* ext, const char* must) {
    std::error_code ec;
    for (auto& d : dirs) for (auto& n : names) if (fs::exists(fs::u8path(d + "/" + n), ec)) return d + "/" + n;
    for (auto& d : dirs)
        for (auto& e : fs::directory_iterator(fs::u8path(d), ec)) {
            auto u = e.path().filename().u8string(); std::string fn(u.begin(), u.end());
            std::string low = fn; for (auto& ch : low) ch = (char)tolower((unsigned char)ch);
            if (low.size() > strlen(ext) && low.compare(low.size() - strlen(ext), strlen(ext), ext) == 0 && (!must || low.find(must) != std::string::npos))
                return d + "/" + fn;
        }
    return {};
}
static bool extract_lib(const std::string& apk, const std::string& out) {
    mz_zip_archive z{};
    if (!mz_zip_reader_init_file(&z, apk.c_str(), 0)) return false;
    std::error_code ec; fs::create_directories(fs::u8path(out).parent_path(), ec);
    bool ok = mz_zip_reader_extract_file_to_file(&z, "lib/arm64-v8a/libGame.so", out.c_str(), 0);
    mz_zip_reader_end(&z);
    return ok;
}

static std::string exe_dir_of(const char* argv0) {
#ifdef _WIN32
    wchar_t b[MAX_PATH * 2]; DWORD n = GetModuleFileNameW(nullptr, b, MAX_PATH * 2);
    if (n) { auto u = fs::path(std::wstring(b, n)).parent_path().u8string(); return std::string(u.begin(), u.end()); }
#elif defined(__APPLE__)
    if (auto p = mac_exe_path(); !p.empty()) return fs::path(p).parent_path().string();
#endif
    return fs::absolute(fs::path(argv0)).parent_path().string();
}

static void register_all() {
    cpu_init();
    hle_register_libc();
    hle_register_stdio();
    hle_register_pthread();
    hle_register_gles();
    hle_register_sles();
    hle_register_android();
}

// The library built from tests/guest/selftest.c runs like the game: ARM64 code on dynarmic with the emulated libc,
// threads, network, OpenGL and audio. It shows that a machine can run the launcher, without the game's files.
static int run_selftest(const std::string& root, const std::string& lib) {
    std::error_code ec; fs::create_directories(fs::u8path(root), ec);
    paths_init(root, "");
    install_crash_handler();
    register_all();
    if (!elf_load(lib, g_game, hle_resolve)) return 1;
    elf_run_init(g_game);
    int bad = (int)call_guest(g_game.sym("selftest_cpu"));
    if (!getenv("OAC_SELFTEST_NO_GL")) {
        platform_open_window();
        bad += (int)call_guest(g_game.sym("selftest_gl"));
        platform_swap();
    }
    logf("selftest: %d failed", bad);
    return bad ? 1 : 0;
}

int main(int argc, char** argv) {
#ifdef _WIN32
    _set_invalid_parameter_handler(ignore_invalid_param);
    SetConsoleOutputCP(CP_UTF8);
#endif
    std::string exe_dir = exe_dir_of(argv[0]);
#ifdef _WIN32
    // GUI build has no console: log next to the exe
    if (!GetConsoleWindow()) _wfreopen(fs::u8path(exe_dir + "/oac.log").wstring().c_str(), L"w", stderr);
#endif
    std::string root = exe_dir + "/gamedata";
    std::string lib = root + "/lib/libGame.so";
    std::string obb = root + "/main.obb";
#ifdef __APPLE__
    // In an application bundle nothing may be written: the game is in the player's Library. (A development build
    // with a gamedata folder next to it works as on the other systems.)
    if (std::error_code e; (argc < 2 || !strncmp(argv[1], "-psn", 4)) && !fs::exists(root, e)) {
        mac_log_to_file();
        if (!mac_prepare(root)) return 0;
        lib = root + "/lib/libGame.so"; obb = root + "/main.obb";
    }
#endif
    std::string selftest;       // --selftest <library>: runs tests/guest instead of the game
    for (int i = 1; i < argc; i++) {
        std::string a = argv[i];
        if (a == "--selftest" && i + 1 < argc) selftest = argv[++i];
        else if (a == "--root" && i + 1 < argc) root = argv[++i];
        else if (a == "--lib" && i + 1 < argc) lib = argv[++i];
        else if (a == "--obb" && i + 1 < argc) obb = argv[++i];
    }
    if (!selftest.empty()) return run_selftest(root, selftest);
    std::error_code ec;
    fs::create_directories(fs::u8path(root), ec);
    std::vector<std::string> dirs = {root, exe_dir};
    std::string apk = find_file(dirs, {"base.apk"}, ".apk", nullptr);
    if (!fs::exists(fs::u8path(obb), ec)) {
        std::string o = find_file(dirs, {}, ".obb", "main.");
        if (!o.empty()) obb = o;
    }
    if (!fs::exists(fs::u8path(lib), ec) && !apk.empty()) {
        logf("extracting libGame.so from %s", apk.c_str());
        if (!extract_lib(apk, lib)) logf("could not extract lib/arm64-v8a/libGame.so from the APK");
    }
    if (apk.empty() || !fs::exists(fs::u8path(obb), ec) || !fs::exists(fs::u8path(lib), ec)) {
        std::string msg = "Game files missing: install the game again, or put the Order & Chaos Online APK (4.2.5) and its OBB "
                          "(main.42321.com.gameloft.android.ANMP.GloftMMHM.obb) in:\n" + root;
        logf("%s", msg.c_str());
        platform_message("Order & Chaos Online", msg.c_str());
        return 1;
    }
    paths_init(root, obb);
    g_apk_path = apk;
    logf("OaC PC launcher: root=%s lib=%s obb=%s", root.c_str(), lib.c_str(), obb.c_str());

    bool remote; std::string why;
    if (!remote_server(root, remote, why)) {
        logf("%s", why.c_str());
        platform_message("Order & Chaos Online", why.c_str());
        return 1;
    }
    if (!remote) local_server_start(exe_dir, root);
    std::atexit(local_server_stop);

    install_crash_handler();
    { extern int g_trace_tid; if (getenv("OAC_TRACE_TID")) g_trace_tid = atoi(getenv("OAC_TRACE_TID")); }
    register_all();
    jni_init();
    java_register_all();

    if (!elf_load(lib, g_game, hle_resolve)) return 1;
    logf("running %zu initializers", g_game.init_array.size());
    if (!getenv("OAC_SKIP_INIT")) elf_run_init(g_game);
    logf("initializers done");

    if (getenv("OAC_WATCH")) cpu_start_watchdog(atoi(getenv("OAC_WATCH")));
    int rc = platform_run(g_game);
    local_server_stop();
    return rc;
}
