// Installer of the players' version: the user gives their own APK and OBB, the installer checks them, prepares
// the files the launcher needs and copies everything in the chosen folder. Afterwards the installer, the APK and
// the OBB are not needed any more (they are never deleted from here).
#pragma once
#include <functional>
#include <string>
#include <vector>

#ifdef __APPLE__
inline const char* const kTitle = "Order & Chaos Online";
#else
inline const char* const kTitle = "Order & Chaos Online for PC";
#endif
inline const char* const kFolder = "Order and Chaos";       // subfolder used when the chosen folder has other files
#ifdef __APPLE__   // the game is an application that prepares itself (src/mac.mm): here only the game's files, in the Library
inline const char* const kGameExe = "";
inline const char* const kUninstaller = "";
inline const char* const kIcon = "icon.png";
#elif defined(_WIN32)
inline const char* const kGameExe = "oac.exe";
inline const char* const kUninstaller = "uninstall.exe";
inline const char* const kIcon = "icon.ico";
#else
inline const char* const kGameExe = "oac";
inline const char* const kUninstaller = "uninstall";
inline const char* const kIcon = "icon.png";
#endif

// All the paths are UTF-8. The checks return an empty string when the file is good, else what is wrong with it.
std::string check_apk(const std::string& path);
std::string check_obb(const std::string& path);             // size only: the content is checked while it is copied

bool is_installed(const std::string& dir);                  // the game's data are there: it can be updated or repaired without APK and OBB
std::string target_dir(const std::string& chosen);          // the chosen folder, or a new one inside when it has other files

struct InstallJob {
    std::string apk, obb;                                   // both empty: update of an installation that is already there
    std::string dir;                                        // from target_dir()
    std::string self;                                       // this program (Linux: copied as the uninstaller)
};
using Progress = std::function<bool(const std::string& what, double done)>;   // false = the user cancelled
// Empty string = done. A new installation that fails or is cancelled before all the game's data are there leaves nothing behind.
std::string install(const InstallJob& job, const Progress& progress);
// Removes only what the installer and the game wrote. `kept` = folder of the player's own server, if there is one.
std::string uninstall(const std::string& dir, std::string& kept);

struct Args { InstallJob job; bool quiet = false, uninstall = false; };
Args parse_args(const std::vector<std::string>& argv);
