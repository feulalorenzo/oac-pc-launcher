// Host implementations of the Java methods that libGame.so calls through JNI.
#include "jni.h"
#include "hle.h"
#include "platform.h"
#include "keys.h"
#include <SDL.h>
#include <chrono>
#include <fstream>
#include <map>
#include <mutex>
#include <random>
#include <sstream>
#include <filesystem>
#include <thread>
#include "miniz.h"

static std::string P(const char* c) { return std::string(kPkg) + "/" + c; }
using A = std::vector<JArg>;
static u64 S(const std::string& s) { return (u64)jstr(s); }
static std::string sarg(const A& a, size_t i) { return i < a.size() ? jstr_val(a[i].i) : std::string(); }

static void set_static(const char* cls, const char* f, u64 v) { jclass_get(cls)->sfields[f] = v; }
static void set_static_str(const char* cls, const char* f, const char* v) { set_static(cls, f, (u64)jstr(v)); }

// any-class registration helper
static void J(const char* name, const char* sig, JavaFn fn) { java_reg("*", name, sig, std::move(fn)); }
static void Jstr(const char* name, std::string v) { J(name, "()Ljava/lang/String;", [v](JObject*, const A&) { return S(v); }); }
static void Jint(const char* name, i64 v) { J(name, "()I", [v](JObject*, const A&) { return (u64)v; }); }
static void Jbool(const char* name, bool v) { J(name, "()Z", [v](JObject*, const A&) { return (u64)v; }); }

// ------------------------------------------------------------- preferences
static std::mutex g_pref_m;
static std::map<std::string, std::string> g_prefs;
static std::string pref_file() { return g_root_dir + "/prefs.txt"; }
static void prefs_load() {
    std::ifstream f(pref_file()); std::string line;
    while (std::getline(f, line)) { auto e = line.find('='); if (e != std::string::npos) g_prefs[line.substr(0, e)] = line.substr(e + 1); }
}
static void prefs_save() {
    std::ofstream f(pref_file());
    for (auto& [k, v] : g_prefs) f << k << '=' << v << '\n';
}
static std::string pref_get(const std::string& file, const std::string& key, const std::string& def) {
    std::lock_guard<std::mutex> lk(g_pref_m);
    auto it = g_prefs.find(file + "/" + key);
    return it == g_prefs.end() ? def : it->second;
}
static void pref_set(const std::string& file, const std::string& key, const std::string& v) {
    std::lock_guard<std::mutex> lk(g_pref_m);
    g_prefs[file + "/" + key] = v; prefs_save();
}

static std::string hdidfv() {
    std::string v = pref_get("device", "hdidfv", "");
    if (v.empty()) {
        std::random_device rd; std::mt19937_64 g(rd());
        char b[40]; snprintf(b, sizeof b, "%08llx-%04llx-%04llx-%04llx-%012llx", (unsigned long long)(g() & 0xffffffff),
                             (unsigned long long)(g() & 0xffff), (unsigned long long)((g() & 0x0fff) | 0x4000), (unsigned long long)((g() & 0x3fff) | 0x8000),
                             (unsigned long long)(g() & 0xffffffffffffull));
        v = b; pref_set("device", "hdidfv", v);
    }
    return v;
}

static u64 bytes(const std::string& s) { auto* a = jarray_new('B', s.size()); memcpy(a->data.data(), s.data(), s.size()); return (u64)a; }
static u64 B64(const std::string& in) {
    static const char* t = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    std::string o; int val = 0, bits = -6;
    for (u8 c : in) { val = (val << 8) + c; bits += 8; while (bits >= 0) { o += t[(val >> bits) & 0x3F]; bits -= 6; } }
    if (bits > -6) o += t[((val << 8) >> (bits + 8)) & 0x3F];
    while (o.size() % 4) o += '=';
    return bytes(o);
}

static const std::string kData = "/sdcard/Android/data/com.gameloft.android.ANMP.GloftMMHM/files";
static const std::string kObbDir = "/sdcard/Android/obb/com.gameloft.android.ANMP.GloftMMHM";
static const std::string kSave = "/data/data/com.gameloft.android.ANMP.GloftMMHM/files";

// ------------------------------------------------------------- APK assets
static bool apk_read(const std::string& name, std::string& out) {
    mz_zip_archive z{}; if (!mz_zip_reader_init_file(&z, g_apk_path.c_str(), 0)) return false;
    size_t n = 0; void* p = mz_zip_reader_extract_file_to_heap(&z, ("assets/" + name).c_str(), &n, 0);
    mz_zip_reader_end(&z); if (!p) return false;
    out.assign((const char*)p, n); mz_free(p); return true;
}
// MainActivity copies every asset (except snsconfig.json / api_key.txt) to the external files dir on start
static void copy_assets(const std::string& dst_guest) {
    namespace fs = std::filesystem;
    std::string dst = map_path(dst_guest.c_str()); fs::create_directories(dst);
    mz_zip_archive z{}; if (!mz_zip_reader_init_file(&z, g_apk_path.c_str(), 0)) { logf("assets: cannot open %s", g_apk_path.c_str()); return; }
    for (mz_uint i = 0; i < mz_zip_reader_get_num_files(&z); i++) {
        char fn[512]; mz_zip_reader_get_filename(&z, i, fn, sizeof fn);
        std::string n = fn; if (n.rfind("assets/", 0) != 0 || n.size() <= 7 || n.back() == '/') continue;
        n = n.substr(7); if (n.find('/') != std::string::npos || n == "snsconfig.json" || n == "api_key.txt") continue;
        std::string out = dst + "/" + n; mz_zip_archive_file_stat st; mz_zip_reader_file_stat(&z, i, &st);
        std::error_code ec; if (fs::exists(out, ec) && fs::file_size(out, ec) == st.m_uncomp_size) continue;
        if (!mz_zip_reader_extract_to_file(&z, i, out.c_str(), 0)) logf("assets: extract %s failed", n.c_str());
        else logf("assets: %s -> %s", n.c_str(), out.c_str());
    }
    mz_zip_reader_end(&z);
}

// ------------------------------------------------------------- in-app billing
// The store library drives Google Play through InAppBilling.getData(Bundle) and gets its answers
// through nativeSendData(Bundle). There is no payment here: every pack costs nothing, a "purchase"
// succeeds at once and the private server credits the content.
static u64 bundle_new() { auto* o = new JObject(); o->cls = jclass_get("android/os/Bundle"); return (u64)o; }
static void bput(u64 b, const char* k, u64 v) { ((JObject*)b)->fields[k] = v; }
static u64 bget(u64 b, const std::string& k) { auto& f = ((JObject*)b)->fields; auto it = f.find(k); return it == f.end() ? 0 : it->second; }
static std::string bstr(u64 b, const char* k) {
    auto* o = (JObject*)bget(b, k);
    if (auto* a = dynamic_cast<JArray*>(o)) return std::string((const char*)a->data.data(), a->len);
    return o ? jstr_val((u64)o) : std::string();
}
static std::string jesc(const std::string& s) { std::string o; for (char c : s) { if (c == '"' || c == '\\') o += '\\'; o += c; } return o; }

static void iab_answer(int op, std::string list, std::string item, std::string chr, std::string region) {
    u64 b = bundle_new();
    bput(b, "LIST", bytes(list)); bput(b, "CHAR_ID", bytes(chr)); bput(b, "REGION_ID", bytes(region));
    if (op == 10) {                                     // product details of {"content_id_list":[...]}
        std::string js; size_t p = list.find('[');
        while (p != std::string::npos && (p = list.find('"', p)) != std::string::npos) {
            size_t e = list.find('"', p + 1); if (e == std::string::npos) break;
            std::string id = jesc(list.substr(p + 1, e - p - 1)); p = e + 1;
            js += (js.empty() ? "" : ",") + ("{\"productId\":\"" + id + "\",\"type\":\"inapp\",\"price\":\"Free\",\"price_amount_micros\":0,"
                  "\"price_currency_code\":\"USD\",\"title\":\"" + id + "\",\"description\":\"" + id + "\"}");
        }
        bput(b, "O", 15); bput(b, "I", 1); bput(b, "R", bytes("{\"store_items\":[" + js + "]}"));
    } else if (op == 11 || op == 12) {                  // no subscriptions
        bput(b, "O", op + 5); bput(b, "I", op == 11 ? 1 : 2); bput(b, "R", bytes("{\"error\":-3}"));
    } else {                                            // op 2: purchase
        u64 now = (u64)std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::system_clock::now().time_since_epoch()).count();
        std::string order = "OAC." + std::to_string(now), token = "oac-" + std::to_string(now);
        std::string js = "{\"orderId\":\"" + order + "\",\"packageName\":\"com.gameloft.android.ANMP.GloftMMHM\",\"productId\":\"" + jesc(item) +
                         "\",\"purchaseTime\":" + std::to_string(now) + ",\"purchaseState\":0,\"purchaseToken\":\"" + token + "\"}";
        bput(b, "O", 6); bput(b, "I", 2); bput(b, "R", 2); bput(b, "TS", now);
        bput(b, "ITEM", bytes(item)); bput(b, "SKU", bytes(item)); bput(b, "SHOP", bytes("googleplay"));
        bput(b, "NTFY_ID", bytes(order + "|" + token)); bput(b, "TPCERT", bytes(js)); bput(b, "TPSIGN", bytes("oac"));
    }
    jni_call_native("Java_com_gameloft_android_ANMP_GloftMMHM_iab_InAppBilling_nativeSendData", (u64)jclass_get(P("iab/InAppBilling")), {b});
}

static void billing_register() {
    const std::string B = "android/os/Bundle", Str = "Ljava/lang/String;";
    auto put = [](JObject* o, const A& a) { o->fields[sarg(a, 0)] = a[1].i; return (u64)0; };
    auto get = [](JObject* o, const A& a) { return bget((u64)o, sarg(a, 0)); };
    for (const char* k : {"<init>", "clear"}) java_reg(B, k, "()V", [](JObject* o, const A&) { o->fields.clear(); return 0; });
    java_reg(B, "containsKey", "(" + Str + ")Z", [](JObject* o, const A& a) { return (u64)o->fields.count(sarg(a, 0)); });
    java_reg(B, "putString", "(" + Str + Str + ")V", put); java_reg(B, "putByteArray", "(" + Str + "[B)V", put);
    java_reg(B, "putInt", "(" + Str + "I)V", put); java_reg(B, "putLong", "(" + Str + "J)V", put);
    java_reg(B, "getString", "(" + Str + ")" + Str, get); java_reg(B, "getByteArray", "(" + Str + ")[B", get);
    java_reg(B, "getInt", "(" + Str + ")I", get); java_reg(B, "getLong", "(" + Str + ")J", get);
    java_reg(P("iab/InAppBilling"), "getData", "(Landroid/os/Bundle;)Landroid/os/Bundle;", [](JObject*, const A& a) {
        u64 in = a[0].i, out = bundle_new(); int op = (int)bget(in, "O");
        if (op == 13) bput(out, "R", 0);                                    // no tampering tools installed
        else if (op == 8) bput(out, "R", bytes(""));
        else if (op == 9) bput(out, "R", bytes("en_US@currency="));
        else if (op == 2 || op == 10 || op == 11 || op == 12)
            std::thread(iab_answer, op, bstr(in, "LIST"), bstr(in, "ITEM"), bstr(in, "CHAR_ID"), bstr(in, "REGION_ID")).detach();
        if (op != 13) logf("billing: op %d %s%s", op, bstr(in, "ITEM").c_str(), bstr(in, "LIST").c_str());
        return out;
    });
}

// What a new issue asks for, with what the launcher knows already filled in.
static std::string problem_report() {
    std::string v = OAC_VERSION;
#if defined(__aarch64__) || defined(_M_ARM64)
    const char* cpu = "ARM64";
#else
    const char* cpu = "x86-64";
#endif
    return "**Version:** " + (v == "0.0.0" ? "development build" : v) + "\n**System:** " + SDL_GetPlatform() + " " + cpu +
        "\n\n**What I was doing** (place, quest, spell or window, and the steps to make it happen again):\n\n\n"
        "**What happened, and what I expected instead:**\n\n\n"
        "<!-- Issues are public: no game files, passwords or other personal data. A screenshot helps. -->\n";
}
static std::string url_text(const std::string& s) {
    std::string out; char b[4];
    for (unsigned char c : s) if (isalnum(c) || strchr("-_.~", c)) out += (char)c; else { snprintf(b, sizeof b, "%%%02X", c); out += b; }
    return out;
}

// The merchant window (libGame 4.2.5) opens when the goods list arrives, but only for a merchant that is in the
// world (0x69294c). For a shop without an NPC the hero stands in: UI manager *0x1644628, selected NPC +0x950,
// window +0x358 with its merchant at +0xd8; world *0x1644638, hero 0x2c3100(world), id at +8.
static bool shop_window_prepare() {
    u64 base = g_modules.empty() ? 0 : (u64)g_modules[0]->base, ui = base ? *(u64*)(base + 0x1644628) : 0;
    u64 win = ui ? *(u64*)(ui + 0x358) : 0, world = base ? *(u64*)(base + 0x1644638) : 0;
    u64 hero = win && world ? call_guest(base + 0x2c3100, {world}) : 0;
    if (!hero) { logf("shop: the merchant window is not ready"); return false; }
    *(u64*)(ui + 0x950) = 0; *(u64*)(win + 0xd8) = *(u64*)(hero + 8);
    return true;
}

static u64 jint_array(std::initializer_list<i32> v) { auto* a = jarray_new('I', v.size()); memcpy(a->data.data(), v.begin(), v.size() * 4); return (u64)a; }

void java_register_all() {
    prefs_load(); billing_register();
    for (auto [f, v] : {std::pair{"MODEL", "PC"}, {"MANUFACTURER", "OaCPort"}, {"DEVICE", "pc"}, {"BRAND", "OaCPort"},
                        {"PRODUCT", "pc"}, {"BOARD", "pc"}, {"HARDWARE", "pc"}, {"FINGERPRINT", "oac/pc/pc:9/OAC/1:user/release-keys"},
                        {"SERIAL", "OACPC0001"}, {"ID", "OAC1"}, {"DISPLAY", "OAC1"}, {"CPU_ABI", "arm64-v8a"}, {"CPU_ABI2", ""},
                        {"HOST", "localhost"}, {"TAGS", "release-keys"}, {"TYPE", "user"}, {"USER", "oac"}})
        set_static_str("android/os/Build", f, v);
    set_static_str("android/os/Build$VERSION", "RELEASE", "9");
    set_static_str("android/os/Build$VERSION", "SDK", "28");
    set_static_str("android/os/Build$VERSION", "INCREMENTAL", "1");
    set_static("android/os/Build$VERSION", "SDK_INT", 28);

    // rendering / keyboard
    J("swapEGLBuffers", "()V", [](JObject*, const A&) { platform_swap(); return 0; });
    J("isKeyboardRequired", "()I", [](JObject*, const A&) { return (u64)platform_kb_active(); });
    J("isReturnkeyboard", "()I", [](JObject*, const A&) { return (u64)platform_kb_returned(); });
    J("getKeyboardText", "()Ljava/lang/String;", [](JObject*, const A&) { return S(platform_kb_text()); });
    J("setKeyboard", "(ILjava/lang/String;IIIIII)V", [](JObject*, const A& a) {
        i32 mode = (i32)a[0].i;
        if (mode != 0) platform_kb_open(keys_report_open() ? 250 : (i32)a[2].i, mode == 2); else platform_kb_close();
        return 0; });
    J("setKeyboardText", "(Ljava/lang/String;)V", [](JObject*, const A& a) { platform_kb_set_text(sarg(a, 0)); return 0; });

    // paths
    J("getObbFileName", "(I)Ljava/lang/String;", [](JObject*, const A& a) {
        const char* n[] = {"main", "patch"}; i64 i = (i64)a[0].i;
        if (i < 0 || i > 1) return (u64)0;
        return S(kObbDir + "/" + n[i] + ".42321.com.gameloft.android.ANMP.GloftMMHM.obb");
    });
    Jstr("getOBBFolder", kObbDir); Jstr("RetrieveObbPath", kObbDir);
    Jstr("getSDFolder", kData); Jstr("RetrieveDataPath", kData); Jstr("RetrieveSDCardPath", "/sdcard");
    Jstr("RetrieveSavePath", kSave); Jstr("RetrieveTempPath", "/data/data/com.gameloft.android.ANMP.GloftMMHM/cache");
    Jstr("RetrieveNativeLibraryPath", "/data/app/com.gameloft.android.ANMP.GloftMMHM/lib/arm64");
    Jstr("GetApkPath", "/data/app/com.gameloft.android.ANMP.GloftMMHM/base.apk");
    Jstr("getVersionGame", "4.2.5"); Jstr("getManifestVersion", "4.2.5a");
    Jint("isZeusDevices", 0); Jint("isNvidiaShield", 0); Jint("isChromebookDevice", 0);

    // device info
    Jstr("GetDeviceLanguage", "en"); Jstr("GetCountry", "US"); Jstr("GetDeviceModel", "PC"); Jstr("GetDeviceManufacturer", "OaCPort");
    Jstr("GetPhoneDevice", "pc"); Jstr("GetPhoneProduct", "pc"); Jstr("GetFirmware", "9"); Jint("GetSDKVersion", 28);
    Jstr("GetCPUAbi", "arm64-v8a"); Jstr("GetCPUSerial", "0"); Jstr("GetCarrierAgent", ""); Jstr("GetUserAgent", "Mozilla/5.0 (Linux; Android 9; PC)");
    Jstr("GetMacAddress", "02:00:00:00:00:00"); Jstr("getMacAddress", "02:00:00:00:00:00"); Jstr("GetDeviceIMEI", "");
    Jstr("GetAndroidID", "a1b2c3d4e5f60718"); Jstr("GetSerial", "OACPC0001"); Jstr("getSerialNo", "OACPC0001");
    J("GetHDIDFV", "()Ljava/lang/String;", [](JObject*, const A&) { return S(hdidfv()); });
    J("getBase64HDIDFV", "()[B", [](JObject*, const A&) { return B64(hdidfv()); });
    J("getBase64IMEI", "()[B", [](JObject*, const A&) { return B64("UNKOWN"); });
    J("getBase64MAC", "()[B", [](JObject*, const A&) { return B64("02:00:00:00:00:00"); });
    J("getBase64", "(Ljava/lang/String;)[B", [](JObject*, const A& a) { std::string s = sarg(a, 0); return B64(a[0].i ? s : "UNKOWN"); });
    J("GenerateUUID", "()Ljava/lang/String;", [](JObject*, const A&) { return S(hdidfv()); });
    Jstr("GetGameName", "MMHM"); Jstr("getHostName", "localhost"); Jstr("getIpAddress", "127.0.0.1");
    Jstr("GetGoogleAdId", ""); Jint("GetGoogleAdIdStatus", 0); Jstr("GetDeviceToken", "");
    J("GetXDpi", "()F", [](JObject*, const A&) { float f = 160; u32 b; memcpy(&b, &f, 4); return (u64)b; });
    J("GetYDpi", "()F", [](JObject*, const A&) { float f = 160; u32 b; memcpy(&b, &f, 4); return (u64)b; });
    J("GetDiskFreeSpace", "()J", [](JObject*, const A&) { return (u64)(8ull << 30); });
    J("GetDiskTotalSpace", "()J", [](JObject*, const A&) { return (u64)(64ull << 30); });
    Jint("IsWifiEnable", 1); Jint("IsWifiEnabled", 1); Jbool("IsWifiEnable", true); Jint("IsSimReady", 0);
    Jint("getNetworkType", 2); /* 2 = Wi-Fi, 1 = mobile */ Jint("IsDeviceInChina", 0); Jint("checkDeviceRooted", 0); Jint("checkAppDescrypted", 0);
    Jint("GetHeadphoneState", 0); Jint("IsMusicActive", 0); Jint("isExternalMusicActive", 0);

    // preferences: (key, file, default)
    J("GetPreferenceString", "(Ljava/lang/String;Ljava/lang/String;Ljava/lang/String;)Ljava/lang/String;", [](JObject*, const A& a) {
        return S(pref_get(sarg(a, 1), sarg(a, 0), sarg(a, 2))); });
    J("GetPreferenceInt", "(Ljava/lang/String;Ljava/lang/String;I)I", [](JObject*, const A& a) {
        return (u64)std::stoll(pref_get(sarg(a, 1), sarg(a, 0), std::to_string((i64)a[2].i))); });
    J("GetPreferenceLong", "(Ljava/lang/String;Ljava/lang/String;J)J", [](JObject*, const A& a) {
        return (u64)std::stoll(pref_get(sarg(a, 1), sarg(a, 0), std::to_string((i64)a[2].i))); });
    J("GetPreferenceBool", "(Ljava/lang/String;Ljava/lang/String;Z)Z", [](JObject*, const A& a) {
        return (u64)std::stoll(pref_get(sarg(a, 1), sarg(a, 0), std::to_string((i64)a[2].i))); });
    J("SavePreferenceString", "(Ljava/lang/String;Ljava/lang/String;Ljava/lang/String;)V", [](JObject*, const A& a) { pref_set(sarg(a, 1), sarg(a, 0), sarg(a, 2)); return 0; });
    J("SavePreferenceInt", "(Ljava/lang/String;Ljava/lang/String;I)V", [](JObject*, const A& a) { pref_set(sarg(a, 1), sarg(a, 0), std::to_string((i64)(i32)a[2].i)); return 0; });
    J("SavePreferenceLong", "(Ljava/lang/String;Ljava/lang/String;J)V", [](JObject*, const A& a) { pref_set(sarg(a, 1), sarg(a, 0), std::to_string((i64)a[2].i)); return 0; });
    J("SavePreferenceBool", "(Ljava/lang/String;Ljava/lang/String;Z)V", [](JObject*, const A& a) { pref_set(sarg(a, 1), sarg(a, 0), std::to_string((i64)a[2].i)); return 0; });

    // assets
    copy_assets(kData);
    J("GetAssetAsString", "(Ljava/lang/String;)[B", [](JObject*, const A& a) {
        std::string n = sarg(a, 0); if (!n.empty() && n[0] == '.') n = n.substr(1);
        std::string d; return apk_read(n, d) ? bytes(d) : (u64)0; });

    // shared values between Gameloft apps -> stored in prefs
    J("getSharedValue", "(Ljava/lang/String;)Ljava/lang/String;", [](JObject*, const A& a) {
        std::string v = pref_get("shared", sarg(a, 0), "\x01"); return S(v == "\x01" ? std::string() : v); });
    J("isSharedValue", "(Ljava/lang/String;)Z", [](JObject*, const A& a) { return (u64)(pref_get("shared", sarg(a, 0), "\x01") != "\x01"); });
    J("setSharedValue", "(Ljava/lang/String;Ljava/lang/String;)V", [](JObject*, const A& a) { pref_set("shared", sarg(a, 0), sarg(a, 1)); return 0; });
    J("deleteSharedValue", "(Ljava/lang/String;)V", [](JObject*, const A& a) { pref_set("shared", sarg(a, 0), "\x01"); return 0; });

    // misc AndroidUtils / MainActivity
    J("getUID", "()[B", [](JObject*, const A&) { std::string s = hdidfv(); return bytes(s); });
    J("retrieveBarrels", "()[I", [](JObject*, const A&) { return jint_array({}); });
    J("GetMetaDataValue", "(Ljava/lang/String;)Ljava/lang/String;", [](JObject*, const A&) { return S(""); });
    Jbool("AreNotificationsEnabled", false);
    J("SetEnable", "(Z)V", [](JObject*, const A&) { return 0; });
    Jstr("GetDefaultIGP", "MMHM"); Jstr("GetInjectedIGP", ""); Jstr("GetInjectedSerialKey", "");
    Jint("initCheckConnectionType", 1);
    J("initBatteryInfo", "()V", [](JObject*, const A&) { return 0; });
    J("showloading", "(I)V", [](JObject*, const A&) { return 0; });
    J("hideloading", "()V", [](JObject*, const A&) { return 0; });
    Jbool("InitPopUps", false);
    J("GetDeviceToken", "(I)I", [](JObject*, const A&) { return (u64)0; });
    Jstr("IsAppLaunchedFromPN", "");
    // Nick's shop was a web page (offline now). The game's own merchant window takes its place: the private
    // server sends the list when it gets the page's purchase message with no item.
    J("openWebShop", "(IIIIII)V", [](JObject*, const A& a) {
        logf("shop: openWebShop %d %d", (int)a[0].i, (int)a[5].i);
        if (!shop_window_prepare()) return 0;
        jni_call_native("Java_com_gameloft_android_ANMP_GloftMMHM_MainActivity_nativeSendNickBuyItem", (u64)jclass_get(P("MainActivity")), {0, 0, 0, 0, 0});
        return 0; });
    // Options > Gameloft Connect: its pages are gone, the buttons open the project's own
    J("OpenAndSendHitLink", "(Ljava/lang/String;)V", [](JObject*, const A& a) {
        std::string what = sarg(a, 0), repo = "https://github.com/feulalorenzo/oac-pc-launcher";
        if (what == "type-news") platform_open_url(repo + "/commits/main");
        else if (what == "forum") platform_open_url(repo + "/issues");
        else if (what == "type-customer-care") platform_open_url(repo + "/issues/new?body=" + url_text(problem_report()));
        else logf("no page for the link \"%s\"", what.c_str());
        return 0; });
    J("isWebShopPromo", "()I", [](JObject*, const A&) { return (u64)0; });
}
