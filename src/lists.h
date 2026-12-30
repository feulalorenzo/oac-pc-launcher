#pragma once
#include "elf_loader.h"

// The lists of the game's windows (its class ScrollBase: descriptions, quests, spells, friends, auction...), for the wheel.
void lists_install(LoadedModule& m, u64 area);                       // area: room for the trampolines, kListsArea bytes
static const u64 kListsArea = 0x100;
u64 lists_at(LoadedModule& m, int x, int y, bool& horizontal);       // the list under this point that has something to scroll, or 0
bool lists_move(LoadedModule& m, u64 list, bool horizontal, float points);   // by so many points of the screen; false: gone
void lists_stop(LoadedModule& m, u64 list);                          // as when the finger leaves it
