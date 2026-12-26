#pragma once
#include "elf_loader.h"
int platform_run(LoadedModule& game);
void platform_open_window();             // window and OpenGL context (platform_run does it by itself)
void platform_swap();                    // GameRenderer.swapEGLBuffers
void platform_get_size(int& w, int& h);
void platform_toggle_fullscreen();
extern const char* kPkg;                 // "com/gameloft/android/ANMP/GloftMMHM"

void platform_message(const char* title, const char* text);   // native message box (no window needed)
void platform_open_url(const std::string& url);        // in the player's own browser

// Soft keyboard (GameRenderer.setKeyboard & co.): the PC keyboard types into the game's text fields
#include <string>
void platform_kb_open(int maxlen, bool password);
void platform_kb_close();
void platform_kb_set_text(const std::string& s);
std::string platform_kb_text();
bool platform_kb_active();
bool platform_kb_returned();
