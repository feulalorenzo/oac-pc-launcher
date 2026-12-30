// Windows front end: one window with the two game files, the folder and the progress. The uninstaller (uninstall.exe,
// with OAC_UNINSTALLER) is this file too, with only the removal.
#include "setup.h"
#include <windows.h>
#include <commctrl.h>
#include <shlobj.h>
#include <shobjidl.h>
#include <shellapi.h>
#include <atomic>
#include <filesystem>
#include <thread>

namespace fs = std::filesystem;
static const wchar_t* const kRegKey = L"Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\OrderAndChaosPC";
static const wchar_t* const kShortcut = L"Order & Chaos Online.lnk";
enum { ID_APK = 100, ID_APK_BTN, ID_OBB, ID_OBB_BTN, ID_DIR, ID_DIR_BTN, ID_DESKTOP, ID_BAR, ID_STATUS, ID_WHERE, ID_GO = IDOK, ID_CLOSE = IDCANCEL };
enum { WM_STEP = WM_APP + 1, WM_FINISHED };

static std::wstring W(const std::string& s) { return fs::u8path(s).wstring(); }
static std::string U(const std::wstring& s) { auto u = fs::path(s).u8string(); return std::string(u.begin(), u.end()); }
static std::wstring text_of(HWND h) { std::wstring s(GetWindowTextLengthW(h) + 1, 0); s.resize(GetWindowTextW(h, s.data(), (int)s.size())); return s; }

static HWND g_wnd;
static HFONT g_font, g_big;
static InstallJob g_job;
static std::atomic<bool> g_cancel{false};
static bool g_busy = false, g_done = false;
static std::string g_error;
static std::thread g_worker;

static int box(const std::string& text, UINT flags) { return MessageBoxW(g_wnd, W(text).c_str(), W(kTitle).c_str(), flags); }
static HWND item(int id) { return GetDlgItem(g_wnd, id); }

// ------------------------------------------------------------- shortcuts and the list of installed programs
static std::wstring known_folder(REFKNOWNFOLDERID id) {
    PWSTR p = nullptr; std::wstring s;
    if (SUCCEEDED(SHGetKnownFolderPath(id, KF_FLAG_CREATE, nullptr, &p))) s = p;
    CoTaskMemFree(p); return s;
}
#ifndef OAC_UNINSTALLER
static void shortcut(const std::wstring& at, const std::wstring& dir) {
    IShellLinkW* l = nullptr; IPersistFile* f = nullptr;
    if (FAILED(CoCreateInstance(CLSID_ShellLink, nullptr, CLSCTX_INPROC_SERVER, IID_IShellLinkW, (void**)&l))) return;
    l->SetPath((dir + L"\\" + W(kGameExe)).c_str());
    l->SetWorkingDirectory(dir.c_str());
    std::error_code ec;
    if (fs::exists(dir + L"\\" + W(kIcon), ec)) l->SetIconLocation((dir + L"\\" + W(kIcon)).c_str(), 0);
    if (SUCCEEDED(l->QueryInterface(IID_IPersistFile, (void**)&f))) { f->Save(at.c_str(), TRUE); f->Release(); }
    l->Release();
}
#endif
static std::vector<std::wstring> shortcuts() { return {known_folder(FOLDERID_Programs) + L"\\" + kShortcut, known_folder(FOLDERID_Desktop) + L"\\" + kShortcut}; }

static std::wstring reg_dir() {
    wchar_t b[1024]; DWORD n = sizeof b;
    return RegGetValueW(HKEY_CURRENT_USER, kRegKey, L"InstallLocation", RRF_RT_REG_SZ, nullptr, b, &n) == ERROR_SUCCESS ? b : L"";
}
#ifndef OAC_UNINSTALLER
static void register_app(const std::wstring& dir, bool desktop) {
    HKEY k;
    if (RegCreateKeyExW(HKEY_CURRENT_USER, kRegKey, 0, nullptr, 0, KEY_WRITE, nullptr, &k, nullptr) == ERROR_SUCCESS) {
        auto str = [&](const wchar_t* n, const std::wstring& v) { RegSetValueExW(k, n, 0, REG_SZ, (const BYTE*)v.c_str(), (DWORD)((v.size() + 1) * 2)); };
        auto num = [&](const wchar_t* n, DWORD v) { RegSetValueExW(k, n, 0, REG_DWORD, (const BYTE*)&v, sizeof v); };
        str(L"DisplayName", W(kTitle)); str(L"DisplayVersion", L"" OAC_VERSION); str(L"Publisher", L"oac-pc-launcher (unofficial)"); str(L"InstallLocation", dir);
        str(L"DisplayIcon", dir + L"\\" + W(kIcon));
        str(L"UninstallString", L"\"" + dir + L"\\" + W(kUninstaller) + L"\" --uninstall");
        num(L"NoModify", 1); num(L"NoRepair", 1); num(L"EstimatedSize", 1980000);
        RegCloseKey(k);
    }
    auto s = shortcuts();
    shortcut(s[0], dir);
    if (desktop) shortcut(s[1], dir);
    SHChangeNotify(SHCNE_ASSOCCHANGED, SHCNF_IDLIST, nullptr, nullptr);     // the icon may be new: draw it again
}

// ------------------------------------------------------------- the window
static std::wstring browse(bool folder, const wchar_t* title, const wchar_t* ext) {
    IFileOpenDialog* d = nullptr; std::wstring out;
    if (FAILED(CoCreateInstance(CLSID_FileOpenDialog, nullptr, CLSCTX_INPROC_SERVER, IID_IFileOpenDialog, (void**)&d))) return out;
    d->SetTitle(title);
    DWORD o = 0; d->GetOptions(&o);
    d->SetOptions(o | FOS_FORCEFILESYSTEM | (folder ? FOS_PICKFOLDERS : FOS_FILEMUSTEXIST));
    std::wstring pat = std::wstring(L"*.") + (ext ? ext : L"*");
    COMDLG_FILTERSPEC f[] = {{pat.c_str(), pat.c_str()}, {L"All files", L"*.*"}};
    if (!folder) d->SetFileTypes(2, f);
    IShellItem* it = nullptr;
    if (SUCCEEDED(d->Show(g_wnd)) && SUCCEEDED(d->GetResult(&it))) {
        PWSTR p = nullptr;
        if (SUCCEEDED(it->GetDisplayName(SIGDN_FILESYSPATH, &p))) out = p;
        CoTaskMemFree(p); it->Release();
    }
    d->Release(); return out;
}

// what will happen with the folder that is written now
static void show_target() {
    if (g_busy || g_done) return;
    std::wstring d = text_of(item(ID_DIR)), t;
    if (!d.empty()) {
        std::string dir = target_dir(U(d));
        t = is_installed(dir) ? L"Already installed here: to update it, leave the two files above empty." : L"It will be installed in: " + W(dir);
    }
    SetWindowTextW(item(ID_WHERE), t.c_str());
}

static void set_busy(bool on) {
    g_busy = on;
    for (auto id : {ID_APK, ID_APK_BTN, ID_OBB, ID_OBB_BTN, ID_DIR, ID_DIR_BTN, ID_DESKTOP, ID_GO}) EnableWindow(item(id), !on);
    SetWindowTextW(item(ID_CLOSE), on ? L"Cancel" : L"Close");
}

static void start() {
    g_job.apk = U(text_of(item(ID_APK))); g_job.obb = U(text_of(item(ID_OBB)));
    std::wstring d = text_of(item(ID_DIR));
    if (d.empty() || !fs::path(d).is_absolute()) { box("Choose the folder to install in.", MB_ICONWARNING); return; }
    g_job.dir = target_dir(U(d));
    if (!(g_job.apk.empty() && g_job.obb.empty() && is_installed(g_job.dir)))
        for (auto& e : {check_apk(g_job.apk), check_obb(g_job.obb)})
            if (!e.empty()) { box(e, MB_ICONWARNING); return; }
    set_busy(true); g_cancel = false;
    if (g_worker.joinable()) g_worker.join();
    g_worker = std::thread([] {
        int last = -1;
        g_error = install(g_job, [&](const std::string& what, double done) {
            int pc = (int)(done * 1000);
            if (pc != last) { last = pc; PostMessageW(g_wnd, WM_STEP, (WPARAM)pc, (LPARAM) new std::wstring(W(what))); }
            return !g_cancel;
        });
        PostMessageW(g_wnd, WM_FINISHED, 0, 0);
    });
}

static void finished() {
    g_worker.join(); set_busy(false);
    if (!g_error.empty()) {
        SendMessageW(item(ID_BAR), PBM_SETPOS, 0, 0); SetWindowTextW(item(ID_STATUS), L"");
        box(g_error, g_cancel ? MB_ICONINFORMATION : MB_ICONERROR); show_target(); return;
    }
    register_app(W(g_job.dir), SendMessageW(item(ID_DESKTOP), BM_GETCHECK, 0, 0) == BST_CHECKED);
    g_done = true;
    for (int id : {ID_APK, ID_APK_BTN, ID_OBB, ID_OBB_BTN, ID_DIR, ID_DIR_BTN, ID_DESKTOP}) EnableWindow(item(id), FALSE);
    SetWindowTextW(item(ID_WHERE), (L"Installed in: " + W(g_job.dir)).c_str());
    SetWindowTextW(item(ID_STATUS), L"Done. This installer, the APK and the OBB are not needed any more: you can delete them.");
    SetWindowTextW(item(ID_GO), L"Play"); SetFocus(item(ID_GO));
}

static void create_controls(HWND w, int dpi) {
    auto px = [&](int v) { return MulDiv(v, dpi, 96); };
    LOGFONTW lf{}; NONCLIENTMETRICSW m{}; m.cbSize = sizeof m;
    if (SystemParametersInfoW(SPI_GETNONCLIENTMETRICS, sizeof m, &m, 0)) lf = m.lfMessageFont; else { lf.lfHeight = -px(12); wcscpy(lf.lfFaceName, L"Segoe UI"); }
    g_font = CreateFontIndirectW(&lf); lf.lfHeight = -px(20); lf.lfWeight = FW_SEMIBOLD; g_big = CreateFontIndirectW(&lf);
    auto add = [&](const wchar_t* cls, const wchar_t* text, DWORD style, int id, int x, int y, int cx, int cy, DWORD ex = 0) {
        HWND h = CreateWindowExW(ex, cls, text, WS_CHILD | WS_VISIBLE | style, px(x), px(y), px(cx), px(cy), w, (HMENU)(INT_PTR)id, nullptr, nullptr);
        SendMessageW(h, WM_SETFONT, (WPARAM)g_font, TRUE); return h;
    };
    auto label = [&](const wchar_t* t, int x, int y, int cx, int cy = 18, int id = -1) { return add(L"STATIC", t, SS_NOPREFIX | (id > 0 ? SS_PATHELLIPSIS : 0), id, x, y, cx, cy); };
    auto row = [&](const wchar_t* t, int id, int y) {
        label(t, 20, y + 4, 50);
        add(L"EDIT", L"", WS_TABSTOP | ES_AUTOHSCROLL, id, 72, y, 412, 24, WS_EX_CLIENTEDGE);
        add(L"BUTTON", L"Browse...", WS_TABSTOP, id + 1, 492, y - 1, 88, 26);
    };
    SendMessageW(label(L"Order & Chaos Online for PC", 20, 14, 560, 30), WM_SETFONT, (WPARAM)g_big, TRUE);
    label(L"1.  Your copy of the game, version 4.2.5: the APK, and the OBB file whose name starts with \"main.42321\"", 20, 56, 565);
    row(L"APK", ID_APK, 80); row(L"OBB", ID_OBB, 112);
    label(L"2.  Where to install it (2.2 GB of free space)", 20, 154, 560);
    row(L"Folder", ID_DIR, 178); label(L"", 72, 208, 508, 18, ID_WHERE);
    add(L"BUTTON", L"Shortcut on the desktop", WS_TABSTOP | BS_AUTOCHECKBOX, ID_DESKTOP, 72, 232, 300, 22);
    SendMessageW(item(ID_DESKTOP), BM_SETCHECK, BST_CHECKED, 0);
    SendMessageW(add(PROGRESS_CLASSW, L"", 0, ID_BAR, 20, 270, 560, 18), PBM_SETRANGE32, 0, 1000);
    label(L"", 20, 294, 560, 18, ID_STATUS);
    add(L"BUTTON", L"Install", WS_TABSTOP | BS_DEFPUSHBUTTON, ID_GO, 380, 326, 96, 28);
    add(L"BUTTON", L"Close", WS_TABSTOP, ID_CLOSE, 484, 326, 96, 28);
}

static LRESULT CALLBACK proc(HWND w, UINT msg, WPARAM wp, LPARAM lp) {
    switch (msg) {
    case WM_CREATE: {
        g_wnd = w; HDC dc = GetDC(w); int dpi = GetDeviceCaps(dc, LOGPIXELSX); ReleaseDC(w, dc);
        create_controls(w, dpi); return 0;
    }
    case WM_COMMAND: {
        int id = LOWORD(wp);
        if (id == ID_DIR && HIWORD(wp) == EN_CHANGE) show_target();
        if (HIWORD(wp) != BN_CLICKED) break;
        std::wstring p;
        if (id == ID_APK_BTN && !(p = browse(false, L"Choose the game's APK", L"apk")).empty()) SetWindowTextW(item(ID_APK), p.c_str());
        if (id == ID_OBB_BTN && !(p = browse(false, L"Choose the game's OBB file", L"obb")).empty()) SetWindowTextW(item(ID_OBB), p.c_str());
        if (id == ID_DIR_BTN && !(p = browse(true, L"Choose the folder to install in", nullptr)).empty()) SetWindowTextW(item(ID_DIR), p.c_str());
        if (id == ID_GO && g_done) {
            ShellExecuteW(nullptr, L"open", W(g_job.dir + "/" + kGameExe).c_str(), nullptr, W(g_job.dir).c_str(), SW_SHOWNORMAL);
            DestroyWindow(w);
        } else if (id == ID_GO && !g_busy) start();
        if (id == ID_CLOSE) SendMessageW(w, WM_CLOSE, 0, 0);
        return 0;
    }
    case WM_STEP: {
        auto* s = (std::wstring*)lp; SendMessageW(item(ID_BAR), PBM_SETPOS, wp, 0);
        SetWindowTextW(item(ID_STATUS), s->c_str()); delete s; return 0;
    }
    case WM_FINISHED: finished(); return 0;
    case WM_CTLCOLORSTATIC: SetBkColor((HDC)wp, GetSysColor(COLOR_WINDOW)); return (LRESULT)GetSysColorBrush(COLOR_WINDOW);
    case WM_CLOSE: if (g_busy) g_cancel = true; else DestroyWindow(w); return 0;
    case WM_DESTROY: PostQuitMessage(0); return 0;
    }
    return DefWindowProcW(w, msg, wp, lp);
}

static int window() {
    INITCOMMONCONTROLSEX ic{sizeof ic, ICC_PROGRESS_CLASS | ICC_STANDARD_CLASSES}; InitCommonControlsEx(&ic);
    WNDCLASSW c{}; c.lpfnWndProc = proc; c.hInstance = GetModuleHandleW(nullptr); c.lpszClassName = L"OacSetup";
    c.hCursor = LoadCursorW(nullptr, (LPCWSTR)IDC_ARROW); c.hbrBackground = GetSysColorBrush(COLOR_WINDOW); c.hIcon = LoadIconW(c.hInstance, MAKEINTRESOURCEW(1));
    RegisterClassW(&c);
    HDC dc = GetDC(nullptr); int dpi = GetDeviceCaps(dc, LOGPIXELSX); ReleaseDC(nullptr, dc);
    DWORD style = WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_MINIMIZEBOX;
    RECT r{0, 0, MulDiv(600, dpi, 96), MulDiv(370, dpi, 96)}; AdjustWindowRect(&r, style, FALSE);
    int cx = r.right - r.left, cy = r.bottom - r.top;
    HWND w = CreateWindowW(c.lpszClassName, W(kTitle).c_str(), style, (GetSystemMetrics(SM_CXSCREEN) - cx) / 2, (GetSystemMetrics(SM_CYSCREEN) - cy) / 2, cx, cy, nullptr, nullptr, c.hInstance, nullptr);
    std::wstring old = reg_dir();
    // a folder of the user's own: no administrator rights, and the game can write its settings there
    std::wstring dir = !old.empty() && is_installed(U(old)) ? old : known_folder(FOLDERID_LocalAppData) + L"\\Programs\\" + W(kFolder);
    SetWindowTextW(item(ID_DIR), dir.c_str());
    ShowWindow(w, SW_SHOW); SetFocus(item(ID_APK_BTN));
    MSG m;
    while (GetMessageW(&m, nullptr, 0, 0) > 0) if (!IsDialogMessageW(w, &m)) { TranslateMessage(&m); DispatchMessageW(&m); }
    if (g_worker.joinable()) g_worker.join();
    return g_done ? 0 : 1;
}

#endif

#ifdef OAC_UNINSTALLER
// ------------------------------------------------------------- removal
// A running program cannot delete itself: a copy in the temporary folder does the work.
static int remove_app(const Args& a) {
    std::wstring self = W(a.job.self), dir = a.job.dir.empty() ? fs::path(self).parent_path().wstring() : W(a.job.dir);
    if (a.job.dir.empty()) {
        if (!a.quiet && box("Remove Order & Chaos Online from this PC?\n" + U(dir) + "\n\nThe accounts and characters on the online server are not touched.", MB_YESNO | MB_ICONQUESTION) != IDYES) return 1;
        std::error_code ec;
        fs::path tmp = fs::temp_directory_path(ec) / (L"oac-uninstall-" + std::to_wstring(GetCurrentProcessId()) + L".exe");
        fs::copy_file(self, tmp, fs::copy_options::overwrite_existing, ec);
        if (ec) { box("Could not start the removal.", MB_ICONERROR); return 1; }
        std::wstring cmd = L"\"" + tmp.wstring() + L"\" --uninstall --dir \"" + dir + L"\"" + (a.quiet ? L" --quiet" : L"");
        STARTUPINFOW si{}; si.cb = sizeof si; PROCESS_INFORMATION pi{};
        if (!CreateProcessW(nullptr, cmd.data(), nullptr, nullptr, FALSE, 0, nullptr, tmp.parent_path().c_str(), &si, &pi)) return 1;
        CloseHandle(pi.hThread); CloseHandle(pi.hProcess); return 0;
    }
    // the first program needs a moment to close
    for (int i = 0; i < 50; i++) {
        HANDLE h = CreateFileW((dir + L"\\" + W(kUninstaller)).c_str(), DELETE, 0, nullptr, OPEN_EXISTING, 0, nullptr);
        if (h != INVALID_HANDLE_VALUE) { CloseHandle(h); break; }
        Sleep(100);
    }
    bool ours = lstrcmpiW(reg_dir().c_str(), dir.c_str()) == 0;
    std::string kept, err = uninstall(U(dir), kept);
    if (!err.empty()) { if (!a.quiet) box(err, MB_ICONERROR); return 1; }
    if (ours) {
        for (auto& s : shortcuts()) DeleteFileW(s.c_str());
        RegDeleteKeyW(HKEY_CURRENT_USER, kRegKey);
    }
    if (!a.quiet) box(kept.empty() ? "Order & Chaos Online was removed." : "Order & Chaos Online was removed.\nThe accounts and characters of your own server were kept in:\n" + kept, MB_ICONINFORMATION);
    return 0;
}

#endif

int WINAPI wWinMain(HINSTANCE, HINSTANCE, PWSTR, int) {
    CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED);
    int n = 0; wchar_t** v = CommandLineToArgvW(GetCommandLineW(), &n);
    std::vector<std::string> argv; for (int i = 0; i < n; i++) argv.push_back(U(v[i]));
    Args a = parse_args(argv);
    wchar_t self[2048]; GetModuleFileNameW(nullptr, self, 2048);
    a.job.self = g_job.self = U(self);
#ifdef OAC_UNINSTALLER
    return remove_app(a);
#else
    if (a.uninstall) return 1;                              // (uninstall.exe does it)
    if (!a.quiet) return window();
    if (a.job.dir.empty()) a.job.dir = U(known_folder(FOLDERID_LocalAppData) + L"\\Programs\\" + W(kFolder));
    a.job.dir = target_dir(U(fs::absolute(W(a.job.dir)).wstring()));
    std::string err = install(a.job, [](const std::string&, double) { return true; });
    if (!err.empty()) { fprintf(stderr, "%s\n", err.c_str()); return 1; }
    register_app(W(a.job.dir), true);
    return 0;
#endif
}
