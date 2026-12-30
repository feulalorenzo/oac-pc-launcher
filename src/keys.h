// Keyboard control of the whole game: windows, spells, targets, and the window where the keys are chosen.
#pragma once
#include "elf_loader.h"
void keys_init();                                      // reads gamedata/keys.txt (written with the defaults if missing)
bool keys_press(int key, bool shift);                  // a key or mouse button went down; true = used
bool keys_typing(int key, bool shift);                 // the same while a text is written: only full screen, on a function key
bool keys_mouse(int x, int y, bool down);              // left button, game coordinates; true = the keys window took it
void keys_update(LoadedModule& game);                  // once a frame, before the game draws
void keys_draw(LoadedModule& game);                    // once a frame, between overlay_begin and overlay_end
enum KeyHold { HOLD_UP, HOLD_DOWN, HOLD_LEFT, HOLD_RIGHT, HOLD_JUMP, LOOK_LEFT, LOOK_RIGHT, LOOK_UP, LOOK_DOWN, HOLD_COUNT };
void keys_test_hold(char key, int frames);           // tests: w, a, s, d, space or j, l, i, k (camera) is down for some frames
bool keys_held(KeyHold what);                          // a movement or camera key is down (or the hero walks by itself)
bool keys_window_open();                               // a window of the game is open (or the hero is not in the world yet)
enum WheelHow { WHEEL_NONE, WHEEL_FINGER, WHEEL_PAGE, WHEEL_TAP };  // the window under the mouse wants a drag, one sideways, or its arrow pressed
WheelHow keys_wheel_at(int& x, int& y, bool up);       // where the finger of the wheel comes down, if not under the mouse
bool keys_report_open();                               // "Report to GM": its field asks for a name, here it takes a whole message
bool keys_jump_at(int& x, int& y);                     // the bar on the right is open: the jump button is there
static const int kMouseKey = 1000;                     // key number of mouse button n = kMouseKey + n
// Taps asked for by a key (the field of the chat); platform.cpp gives them to the game as a finger. False = none.
bool keys_tap(int& x, int& y);
