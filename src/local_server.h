#pragma once
#include <string>
// Starts the bundled private server (server/server.py) unless gamedata/hosts.txt exists or
// OAC_NO_SERVER is set; on success the game's Gameloft hosts are redirected to it.
// With gamedata/server.txt (the address of a server on another machine) the game is sent there and nothing
// is started. False only if that server cannot be reached: `error` says why, for the player.
bool remote_server(const std::string& root, bool& used, std::string& error);
bool local_server_start(const std::string& exe_dir, const std::string& root);
void local_server_stop();
