#include "setup.h"
#include "miniz.h"
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <memory>
#include <system_error>

namespace fs = std::filesystem;

// the Windows uninstaller is this file too, without the launcher's files: it only knows their names
#if !defined(__APPLE__) && !defined(OAC_UNINSTALLER)
#define OAC_HAS_PAYLOAD
// payload.S: the launcher's files, as a zip
extern "C" const unsigned char oac_payload[], oac_payload_end[];
#endif

// The only version the launcher can run: it patches libGame.so at fixed offsets.
static const char* const kLib = "lib/arm64-v8a/libGame.so";
static const uint64_t kLibSize = 23274816;
static const uint32_t kLibCrc = 0x8f6ba11e;
static const uint64_t kObbSize = 1976542673;
static const uint32_t kObbCrc = 0x96ab744d;
static const char* const kApkIcon = "res/0E.png";

static fs::path P(const std::string& s) { return fs::u8path(s); }
static std::string U(const fs::path& p) { auto u = p.u8string(); return std::string(u.begin(), u.end()); }
static uint64_t size_of(const fs::path& p) { std::error_code ec; auto n = fs::file_size(p, ec); return ec ? 0 : (uint64_t)n; }
static FILE* open_file(const fs::path& p, bool write) {
#ifdef _WIN32
    return _wfopen(p.c_str(), write ? L"wb" : L"rb");
#else
    return fopen(p.c_str(), write ? "wb" : "rb");
#endif
}

struct ZipReader {
    mz_zip_archive z{}; bool ok = false;
    explicit ZipReader(const std::string& path) { ok = mz_zip_reader_init_file(&z, path.c_str(), 0); }
    ZipReader(const void* p, size_t n) { ok = mz_zip_reader_init_mem(&z, p, n, 0); }
    ~ZipReader() { if (ok) mz_zip_reader_end(&z); }
};
#ifdef OAC_UNINSTALLER
static bool payload_names(std::vector<std::string>& out) {
    out = {
#include OAC_NAMES
    };
    return true;
}
#elif defined(OAC_HAS_PAYLOAD)
static bool payload_names(std::vector<std::string>& out) {
    ZipReader r(oac_payload, oac_payload_end - oac_payload);
    if (!r.ok) return false;
    for (mz_uint i = 0; i < mz_zip_reader_get_num_files(&r.z); i++) {
        mz_zip_archive_file_stat st;
        if (!mz_zip_reader_file_stat(&r.z, i, &st)) return false;
        if (!st.m_is_directory) out.push_back(st.m_filename);
    }
    return true;
}
#endif

std::string check_apk(const std::string& path) {
    if (path.empty()) return "Choose the game's APK.";
    std::error_code ec;
    if (!fs::is_regular_file(P(path), ec)) return "The APK was not found:\n" + path;
    ZipReader r(path);
    mz_zip_archive_file_stat st;
    int i = r.ok ? mz_zip_reader_locate_file(&r.z, kLib, nullptr, 0) : -1;
    if (i < 0 || !mz_zip_reader_file_stat(&r.z, i, &st))
        return "This file is not the APK of Order & Chaos Online, or its download is not complete:\n" + path;
    if (st.m_uncomp_size != kLibSize || st.m_crc32 != kLibCrc)
        return "This APK is of another version of the game. Version 4.2.5 is needed.";
    return {};
}

std::string check_obb(const std::string& path) {
    if (path.empty()) return "Choose the game's OBB file.";
    std::error_code ec;
    if (!fs::is_regular_file(P(path), ec)) return "The OBB file was not found:\n" + path;
    if (size_of(P(path)) != kObbSize)
        return "This is not the OBB file of version 4.2.5 (main.42321.com.gameloft.android.ANMP.GloftMMHM.obb, "
               "1,976,542,673 bytes), or its download is not complete:\n" + path;
    return {};
}

bool is_installed(const std::string& dir) {
    if (dir.empty()) return false;
    std::error_code ec;
    fs::path d = P(dir), g = d / "gamedata";
    // (the program itself may be missing, for example removed by an antivirus: installing again puts it back)
    return size_of(g / "main.obb") == kObbSize && size_of(g / "lib" / "libGame.so") == kLibSize
        && fs::exists(g / "base.apk", ec);
}

std::string target_dir(const std::string& chosen) {
    std::error_code ec;
    fs::path d = P(chosen).lexically_normal();
    if (!d.has_filename()) d = d.parent_path();             // "folder/"
    // (a folder that cannot be read counts as one with files)
    bool free = !fs::exists(d, ec) || (fs::is_directory(d, ec) && fs::is_empty(d, ec) && !ec);
    if (d != d.root_path() && (free || is_installed(U(d)))) return U(d);
    return U(d / kFolder);
}

namespace {
struct Failed { std::string why; };
#ifdef _WIN32
const char* const kBlocked = "The disk may be full, the folder protected, or the antivirus may have stopped it: see Windows Security > "
                             "Virus & threat protection > Protection history, and tell the name written there to who gave you this installer.";
#else
[[maybe_unused]] const char* const kBlocked = "The disk may be full, or the folder protected.";
#endif

struct Installer {
    const InstallJob& job; const Progress& progress;
    fs::path dir, data;

    void step(const std::string& what, double done) { if (!progress(what, done)) throw Failed{"Installation cancelled."}; }

    // written next to the final file and renamed: an interrupted copy never looks like a good file
    void put(const fs::path& to, const std::function<bool(const std::string& part)>& write, const std::string& error) {
        std::error_code ec;
        fs::create_directories(to.parent_path(), ec);
        fs::path part = to; part += ".part";
        bool ok = false;
        try { ok = write(U(part)); } catch (...) { fs::remove(part, ec); throw; }
        if (!ok) { fs::remove(part, ec); throw Failed{error}; }
        fs::rename(part, to, ec);
        if (ec) {
            std::error_code e2; fs::remove(part, e2);
            throw Failed{"Could not write " + U(to) + ".\nIf the game is open, close it and try again. " + kBlocked};
        }
    }

#ifdef OAC_HAS_PAYLOAD
    void payload() {
        ZipReader r(oac_payload, oac_payload_end - oac_payload);
        if (!r.ok) throw Failed{"The installer is damaged: download it again."};
        for (mz_uint i = 0; i < mz_zip_reader_get_num_files(&r.z); i++) {
            mz_zip_archive_file_stat st;
            if (!mz_zip_reader_file_stat(&r.z, i, &st)) throw Failed{"The installer is damaged: download it again."};
            if (st.m_is_directory) continue;
            step("Copying the program", 0.99);
            put(dir / fs::u8path(st.m_filename),
                [&](const std::string& p) { return (bool)mz_zip_reader_extract_to_file(&r.z, i, p.c_str(), 0); },
                "Could not write " + std::string(st.m_filename) + " in " + job.dir + ".\n" + kBlocked);
        }
#ifndef _WIN32
        std::error_code ec;
        fs::permissions(dir / kGameExe, fs::perms(0755), ec);
#endif
#ifndef _WIN32                                              // (there the uninstaller is one of the files above)
        put(dir / kUninstaller, [&](const std::string& p) {
            std::error_code e; return fs::copy_file(P(job.self), P(p), fs::copy_options::overwrite_existing, e) && !e; },
            "Could not write the uninstaller in " + job.dir + ".");
#endif
        // an antivirus acts when the finished file is opened: never say "Done" without the program
        FILE* f = open_file(dir / kGameExe, false);
        if (!f) throw Failed{"The program " + std::string(kGameExe) + " was copied, but it cannot be opened.\n" + kBlocked};
        fclose(f);
    }
#else
    void payload() {}
#endif

    // From the APK the launcher needs the game's library and the assets: the Android part (Java code,
    // resources, 32-bit library) stays out.
    void apk() {
        step("Preparing the game (APK)", 0.02);
        ZipReader r(job.apk);
        if (!r.ok) throw Failed{"The APK cannot be read."};
        const std::string damaged = "The APK is damaged, or the disk is full.";
        put(data / "lib" / "libGame.so",
            [&](const std::string& p) { return (bool)mz_zip_reader_extract_file_to_file(&r.z, kLib, p.c_str(), 0); }, damaged);
        step("Preparing the game (APK)", 0.03);
        put(data / "base.apk", [&](const std::string& p) {
            mz_zip_archive w{};
            if (!mz_zip_writer_init_file(&w, p.c_str(), 0)) return false;
            bool ok = true;
            for (mz_uint i = 0; ok && i < mz_zip_reader_get_num_files(&r.z); i++) {
                char name[512]; mz_zip_reader_get_filename(&r.z, i, name, sizeof name);
                if (strncmp(name, "assets/", 7) != 0) continue;
                // copied as they are, so checked here
                ok = mz_zip_validate_file(&r.z, i, 0) && mz_zip_writer_add_from_zip_reader(&w, &r.z, i);
            }
            ok = ok && mz_zip_writer_finalize_archive(&w);
            return (bool)mz_zip_writer_end(&w) && ok;
        }, damaged);
        icon(r);
    }

    // the game's own icon for the shortcuts; without it the system's one is used
    void icon(ZipReader& r) {
        size_t n = 0;
        std::unique_ptr<void, void (*)(void*)> png(mz_zip_reader_extract_file_to_heap(&r.z, kApkIcon, &n, 0), mz_free);
        auto* b = (const unsigned char*)png.get();
        if (!b || n < 24 || memcmp(b, "\x89PNG", 4) != 0) return;
        std::string head;
#ifdef _WIN32
        // .ico = a small header and the PNG itself
        auto le = [&](uint32_t v, int bytes) { while (bytes--) { head += (char)(v & 255); v >>= 8; } };
        le(0, 2); le(1, 2); le(1, 2);
        head += (char)b[19]; head += (char)b[23];           // width and height (0 = 256)
        le(0, 2); le(1, 2); le(32, 2); le((uint32_t)n, 4); le(22, 4);
#endif
        FILE* f = open_file(dir / kIcon, true);
        if (!f) return;
        fwrite(head.data(), 1, head.size(), f); fwrite(b, 1, n, f); fclose(f);
    }

    void obb() {
        const std::string what = "Copying the game data (OBB)";
        put(data / "main.obb", [&](const std::string& p) {
            std::unique_ptr<FILE, int (*)(FILE*)> in(open_file(P(job.obb), false), fclose);
            if (!in) throw Failed{"The OBB file cannot be read."};
            FILE* out = open_file(P(p), true);
            if (!out) return false;
            setvbuf(in.get(), nullptr, _IONBF, 0); setvbuf(out, nullptr, _IONBF, 0);
            std::vector<unsigned char> buf(4 << 20);
            uint64_t done = 0; mz_ulong crc = MZ_CRC32_INIT; bool ok = true;
            try {
                while (size_t n = fread(buf.data(), 1, buf.size(), in.get())) {
                    crc = mz_crc32(crc, buf.data(), n);
                    if (fwrite(buf.data(), 1, n, out) != n) { ok = false; break; }
                    done += n;
                    step(what, 0.05 + 0.95 * (double)done / (double)kObbSize);
                }
            } catch (...) { fclose(out); throw; }
            if (fclose(out) != 0) ok = false;
            if (ok && (done != kObbSize || crc != kObbCrc)) throw Failed{"The OBB file is damaged: get a new copy of it and try again."};
            return ok;
        }, "Could not copy the game data: the disk may be full.");
    }

    void run() {
        std::error_code ec;
        fs::create_directories(data, ec);
        FILE* f = open_file(dir / "write.test", true);
        if (!f) throw Failed{"It is not possible to write in this folder:\n" + job.dir + "\nChoose another one."};
        fclose(f); fs::remove(dir / "write.test", ec);
        if (!job.obb.empty()) {
            auto sp = fs::space(dir, ec);
            // an OBB already there is replaced only when the new one is complete
            if (!ec && sp.available < kObbSize + (200u << 20)) throw Failed{"There is not enough space on this disk: 2.2 GB are needed."};
        }
        // the game's data first: if the program is then blocked, the data stay and the next attempt takes a moment
        if (!job.apk.empty()) apk();
        if (!job.obb.empty()) obb();
        payload();
        progress("Done", 1.0);
    }
};
}  // namespace

std::string install(const InstallJob& job, const Progress& progress) {
    bool there = is_installed(job.dir);
    if (job.apk.empty() && job.obb.empty()) {
        if (!there) return "Choose the game's APK and OBB file.";
    } else {
        for (auto& e : {check_apk(job.apk), check_obb(job.obb)}) if (!e.empty()) return e;
    }
    std::error_code ec;
#ifndef __APPLE__   // (there the folder is always the game's own)
    if (!there && fs::exists(P(job.dir), ec) && !(fs::is_directory(P(job.dir), ec) && fs::is_empty(P(job.dir), ec)))
        return "This folder has other files in it:\n" + job.dir + "\nChoose another one.";
#endif
    try {
        Installer{job, progress, P(job.dir), P(job.dir) / "gamedata"}.run();
    } catch (const Failed& f) {
        std::string kept;
        if (!is_installed(job.dir)) uninstall(job.dir, kept);
        return f.why;
    } catch (const std::exception& e) {
        std::string kept;
        if (!is_installed(job.dir)) uninstall(job.dir, kept);
        return std::string("Unexpected error: ") + e.what();
    }
    return {};
}

std::string uninstall(const std::string& dir, std::string& kept) {
    std::error_code ec;
    fs::path d = P(dir);
#ifndef __APPLE__
    std::vector<std::string> names;
    if (!payload_names(names)) return "The uninstaller is damaged.";
    fs::remove(d / kGameExe, ec);
    if (ec) return "The game is open: close it and try again.";
    for (auto& n : names) fs::remove(d / fs::u8path(n), ec);
    for (const char* n : {kUninstaller, "oac.log"}) fs::remove(d / n, ec);
#endif
    fs::remove(d / kIcon, ec);
    fs::remove_all(d / "gamedata", ec);
    // packages with a server of their own: its accounts and characters stay
    fs::path server = d / "server";
    for (const char* n : {"__pycache__", "logs", "certs", "python"}) fs::remove_all(server / n, ec);
    if (fs::exists(server / "data", ec)) kept = U(server);
    fs::remove(server, ec);                                 // (these two only when they are empty)
    fs::remove(d, ec);
    return {};
}

Args parse_args(const std::vector<std::string>& v) {
    Args a;
    for (size_t i = 1; i < v.size(); i++) {
        auto next = [&] { return i + 1 < v.size() ? v[++i] : std::string(); };
        if (v[i] == "--apk") a.job.apk = next();
        else if (v[i] == "--obb") a.job.obb = next();
        else if (v[i] == "--dir") a.job.dir = next();
        else if (v[i] == "--quiet") a.quiet = true;
        else if (v[i] == "--uninstall") a.uninstall = true;
    }
    return a;
}
