// The parts of the macOS application that need Cocoa (mac.mm).
#pragma once
#include <string>
// Application bundle: finds the player's folder and, the first time, asks for the APK and the OBB and prepares the
// game there. `root` = the gamedata folder. False = the player gave up.
bool mac_prepare(std::string& root);
std::string mac_exe_path();
void mac_log_to_file();                 // started from the Finder: the log goes to ~/Library/Logs
