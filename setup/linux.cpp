// Linux front end: the desktop's own dialogs (zenity or kdialog), or questions in the terminal.
#include "setup.h"
#include <climits>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <dlfcn.h>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <sys/wait.h>
#include <csignal>
#include <unistd.h>

namespace fs = std::filesystem;
enum class Ui { zenity, kdialog, terminal };
static Ui g_ui = Ui::terminal;

static bool on_path(const std::string& prog) {
    std::string path = getenv("PATH") ? getenv("PATH") : "";
    for (size_t a = 0; a <= path.size();) {
        size_t b = path.find(':', a); if (b == std::string::npos) b = path.size();
        if (access((path.substr(a, b - a) + "/" + prog).c_str(), X_OK) == 0) return true;
        a = b + 1;
    }
    return false;
}
static std::string env(const char* n, const std::string& def = {}) { const char* v = getenv(n); return v && *v ? v : def; }

// ------------------------------------------------------------- dialogs
struct Child { pid_t pid = -1; int fd = -1; };
// out: read what the program prints; otherwise fd writes to its input
static Child spawn(const std::vector<std::string>& cmd, bool out) {
    int p[2]; Child c;
    if (pipe(p) != 0) return c;
    c.pid = fork();
    if (c.pid == 0) {
        dup2(out ? p[1] : p[0], out ? 1 : 0); close(p[0]); close(p[1]);
        std::vector<char*> a; for (auto& s : cmd) a.push_back((char*)s.c_str());
        a.push_back(nullptr); execvp(a[0], a.data()); _exit(127);
    }
    close(out ? p[1] : p[0]); c.fd = out ? p[0] : p[1];
    return c;
}
static int finish(Child& c) { int st = 0; if (c.fd >= 0) close(c.fd); c.fd = -1; waitpid(c.pid, &st, 0); return WIFEXITED(st) ? WEXITSTATUS(st) : 1; }
static bool run(const std::vector<std::string>& cmd, std::string* text = nullptr) {
    Child c = spawn(cmd, true); if (c.pid < 0) return false;
    std::string o; char b[4096]; ssize_t n;
    while ((n = read(c.fd, b, sizeof b)) > 0) o.append(b, n);
    while (!o.empty() && o.back() == '\n') o.pop_back();
    if (text) *text = o;
    return finish(c) == 0;
}
static std::string line(const std::string& ask) {
    std::cout << ask << std::flush; std::string s;
    if (!std::getline(std::cin, s)) { std::cout << "\n"; exit(1); }
    // a file dragged on the terminal comes with quotes
    while (!s.empty() && isspace((unsigned char)s.back())) s.pop_back();
    while (!s.empty() && isspace((unsigned char)s.front())) s.erase(0, 1);
    if (s.size() > 1 && (s[0] == '\'' || s[0] == '"') && s.back() == s[0]) s = s.substr(1, s.size() - 2);
    if (s == "~" || s.rfind("~/", 0) == 0) s = env("HOME") + s.substr(1);
    return s;
}
static void message(const std::string& text, bool error = false) {
    if (g_ui == Ui::zenity) run({"zenity", error ? "--error" : "--info", "--no-markup", "--width=460", "--title", kTitle, "--text", text});
    else if (g_ui == Ui::kdialog) run({"kdialog", "--title", kTitle, error ? "--error" : "--msgbox", text});
    else (error ? std::cerr : std::cout) << text << "\n";
}
static bool question(const std::string& text, const std::string& yes, const std::string& no) {
    if (g_ui == Ui::zenity) return run({"zenity", "--question", "--no-markup", "--width=460", "--title", kTitle, "--text", text, "--ok-label", yes, "--cancel-label", no});
    if (g_ui == Ui::kdialog) return run({"kdialog", "--title", kTitle, "--yes-label", yes, "--no-label", no, "--yesno", text});
    std::string a = line(text + "\n[y] " + yes + "   [n] " + no + ": ");
    return !a.empty() && (a[0] == 'y' || a[0] == 'Y');
}
static bool pick(const std::string& title, const std::string& ext, std::string& out) {
    if (g_ui == Ui::zenity) return run({"zenity", "--file-selection", "--title", title, "--file-filter", ext + " | *." + ext, "--file-filter", "All files | *"}, &out);
    if (g_ui == Ui::kdialog) return run({"kdialog", "--title", title, "--getopenfilename", env("HOME", "/"), "*." + ext}, &out);
    out = line(title + ": "); return !out.empty();
}
static bool pick_dir(const std::string& title, std::string& out) {
    if (g_ui == Ui::zenity) return run({"zenity", "--file-selection", "--directory", "--title", title}, &out);
    if (g_ui == Ui::kdialog) return run({"kdialog", "--title", title, "--getexistingdirectory", env("HOME", "/")}, &out);
    std::string def = env("HOME") + "/" + kFolder;
    out = line(title + " [" + def + "]: "); if (out.empty()) out = def;
    return true;
}

// ------------------------------------------------------------- installed copies
static fs::path share() { return env("XDG_DATA_HOME", env("HOME") + "/.local/share"); }
static fs::path menu_entry() { return share() / "applications" / "oac-pc.desktop"; }

static std::string installed_dir() {                        // from the menu entry
    std::ifstream f(menu_entry()); std::string l;
    while (std::getline(f, l)) if (l.rfind("X-OaC-Folder=", 0) == 0) return l.substr(13);
    return {};
}
static void add_menu_entry(const std::string& dir) {
    std::error_code ec; fs::create_directories(menu_entry().parent_path(), ec);
    std::string q;                                          // Exec quoting rules of the desktop entry format
    for (char c : dir + "/" + kGameExe) {
        if (c == '\\') q += "\\\\\\\\";
        else if (strchr("\"`$", c)) { q += "\\\\"; q += c; }
        else if (c == '%') q += "%%";
        else q += c;
    }
    std::ofstream(menu_entry()) << "[Desktop Entry]\nType=Application\nName=Order & Chaos Online\nComment=Order & Chaos Online 4.2.5 on PC\n"
        "Exec=\"" << q << "\"\nIcon=" << dir << "/" << kIcon << "\nTerminal=false\nCategories=Game;\nStartupWMClass=oac\nX-OaC-Folder=" << dir << "\n";
}

static int do_install(InstallJob& job, bool quiet) {
    Child bar;
    // (kdialog's progress bar needs D-Bus calls: there a message is enough)
    if (!quiet && g_ui == Ui::zenity) bar = spawn({"zenity", "--progress", "--no-markup", "--auto-close", "--width=460", "--title", kTitle, "--text", "Installing"}, false);
    if (!quiet && g_ui == Ui::kdialog) run({"kdialog", "--title", kTitle, "--passivepopup", "Installing: this can take some minutes. A message tells when it is done.", "10"});
    int last = -1; std::string last_what;
    std::string err = install(job, [&](const std::string& what, double done) {
        int pc = (int)(done * 100);
        if (pc == last && what == last_what) return true;
        last = pc; last_what = what;
        if (bar.fd >= 0) { std::string s = std::to_string(pc) + "\n# " + what + "\n"; return write(bar.fd, s.data(), s.size()) == (ssize_t)s.size(); }
        if (g_ui == Ui::terminal && !quiet) std::cout << "\r\033[K" << pc << "%  " << what << std::flush;
        return true;
    });
    if (bar.pid > 0) finish(bar);
    if (g_ui == Ui::terminal && !quiet) std::cout << "\n";
    if (!err.empty()) { message(err, true); return 1; }
    add_menu_entry(job.dir);
    return 0;
}

static int do_uninstall(const std::string& self, bool quiet) {
    std::string dir = fs::path(self).parent_path().string(), kept;
    if (!quiet && !question("Remove Order & Chaos Online from this PC?\n" + dir + "\n\nThe accounts and characters on the online server are not touched.", "Remove", "Cancel")) return 1;
    bool ours = installed_dir() == dir;
    std::string err = uninstall(dir, kept);
    if (!err.empty()) { message(err, true); return 1; }
    std::error_code ec; if (ours) fs::remove(menu_entry(), ec);
    if (!quiet) message(kept.empty() ? "Order & Chaos Online was removed." : "Order & Chaos Online was removed.\nThe accounts and characters of your own server were kept in:\n" + kept);
    return 0;
}

int main(int argc, char** argv) {
    signal(SIGPIPE, SIG_IGN);                               // the progress window closed = cancel
    Args a = parse_args(std::vector<std::string>(argv, argv + argc));
    char self[PATH_MAX]; ssize_t n = readlink("/proc/self/exe", self, sizeof self);
    a.job.self = std::string(self, n > 0 ? n : 0);
    bool screen = !env("DISPLAY").empty() || !env("WAYLAND_DISPLAY").empty();
    if (!a.quiet && screen) {
        bool kde = env("XDG_CURRENT_DESKTOP").find("KDE") != std::string::npos;
        if (on_path("kdialog") && (kde || !on_path("zenity"))) g_ui = Ui::kdialog;
        else if (on_path("zenity")) g_ui = Ui::zenity;
    }
    if (a.quiet || g_ui != Ui::terminal || isatty(0)) {}
    else {                                                  // started with a double click, no dialogs on this system
        if (void* sdl = dlopen("libSDL2-2.0.so.0", RTLD_NOW))
            if (auto box = (int (*)(uint32_t, const char*, const char*, void*))dlsym(sdl, "SDL_ShowSimpleMessageBox"))
                box(0x40, kTitle, "Start this program from a terminal, or install zenity (or kdialog) to have its windows.", nullptr);
        return 1;
    }
    if (a.uninstall || fs::path(a.job.self).filename() == kUninstaller) return do_uninstall(a.job.self, a.quiet);
    if (a.quiet) {
        a.job.dir = target_dir(fs::absolute(a.job.dir.empty() ? env("HOME") + "/" + kFolder : a.job.dir).string());
        return do_install(a.job, true);
    }

    InstallJob& job = a.job;
    std::string old = installed_dir();
    if (is_installed(old) && question("Order & Chaos Online is already installed in:\n" + old + "\n\nUpdate it? The APK and the OBB are not needed.", "Update", "New installation")) {
        job.apk.clear(); job.obb.clear(); job.dir = old;
    } else {
        if (!question("This installs Order & Chaos Online 4.2.5 on your PC.\n\nYou need your own copy of the game's two files:\n  - the APK, version 4.2.5\n"
                      "  - main.42321.com.gameloft.android.ANMP.GloftMMHM.obb\n\nThe next windows ask for the two files and then for the folder to install in. 2.2 GB of free space are needed.",
                      "Continue", "Cancel")) return 1;
        while (job.apk.empty() || !check_apk(job.apk).empty()) {
            if (!job.apk.empty()) message(check_apk(job.apk), true);
            if (!pick("1 of 3: choose the game's APK", "apk", job.apk)) return 1;
        }
        while (job.obb.empty() || !check_obb(job.obb).empty()) {
            if (!job.obb.empty()) message(check_obb(job.obb), true);
            if (!pick("2 of 3: choose the game's OBB file", "obb", job.obb)) return 1;
        }
        for (;;) {
            std::string d;
            if (!pick_dir("3 of 3: choose the folder to install in", d)) return 1;
            job.dir = target_dir(fs::absolute(d).string());
            if (question("The game will be installed in:\n" + job.dir, "Install", "Another folder")) break;
        }
    }
    if (int rc = do_install(job, false)) return rc;
    std::string done = "Order & Chaos Online is installed in:\n" + job.dir + "\n\nYou find it in the applications menu. "
                       "This installer, the APK and the OBB are not needed any more: you can delete them.";
    if (!dlopen("libSDL2-2.0.so.0", RTLD_LAZY)) {
        message(done + "\n\nThe game needs the SDL2 library, which is missing on this system. On Ubuntu and Debian:\nsudo apt install libsdl2-2.0-0");
        return 0;
    }
    if (question(done, "Play", "Close")) {
        std::string exe = job.dir + "/" + kGameExe;
        execl(exe.c_str(), exe.c_str(), (char*)nullptr);
    }
    return 0;
}
