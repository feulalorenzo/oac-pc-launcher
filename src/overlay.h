// What the launcher draws over the game: the text box of the soft keyboard, the keys window, the keys on the spells.
#pragma once
#include <string>
// Coordinates and sizes are those of the game (1280x720), colours 0xRRGGBBAA. Call between overlay_begin and overlay_end.
void overlay_begin(int win_w, int win_h);
void overlay_rect(float x, float y, float w, float h, unsigned rgba);
void overlay_text(float x, float y, float size, unsigned rgba, const std::string& utf8);   // x, y = top left
float overlay_text_width(float size, const std::string& utf8);
void overlay_end();
