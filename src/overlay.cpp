// Rectangles and text over the finished frame. The game keeps its own idea of the GL state, so everything changed
// here is read first and put back.
#include "overlay.h"
#include "font.h"
#include "miniz.h"
#include <SDL.h>
#include <SDL_opengles2_khrplatform.h>
#include <SDL_opengles2_gl2platform.h>
#include <SDL_opengles2_gl2.h>
#include <vector>

#define FN(n) static decltype(&::n) p_##n
FN(glCreateShader); FN(glShaderSource); FN(glCompileShader); FN(glCreateProgram); FN(glAttachShader); FN(glLinkProgram);
FN(glBindAttribLocation); FN(glUseProgram); FN(glGetProgramiv); FN(glGetUniformLocation); FN(glUniform1i); FN(glGenTextures);
FN(glBindTexture); FN(glTexImage2D); FN(glTexParameteri); FN(glActiveTexture); FN(glGetIntegerv); FN(glGetBooleanv); FN(glIsEnabled);
FN(glEnable); FN(glDisable); FN(glBlendFuncSeparate); FN(glBlendEquationSeparate); FN(glColorMask); FN(glViewport); FN(glBindBuffer);
FN(glBindFramebuffer); FN(glGetVertexAttribiv); FN(glGetVertexAttribPointerv); FN(glVertexAttribPointer); FN(glEnableVertexAttribArray);
FN(glDisableVertexAttribArray); FN(glDrawArrays); FN(glPixelStorei); FN(glGetError);
#undef FN

struct Vert { float x, y, u, v; unsigned char c[4]; };
static std::vector<Vert> g_v;
static GLuint g_prog = 0, g_tex = 0;
static int g_ww = 1280, g_wh = 720;
static bool g_ok = false;

static void init() {
#define FN(n) p_##n = (decltype(p_##n))SDL_GL_GetProcAddress(#n); if (!p_##n) { SDL_Log("overlay: no %s", #n); return; }
    FN(glCreateShader) FN(glShaderSource) FN(glCompileShader) FN(glCreateProgram) FN(glAttachShader) FN(glLinkProgram)
    FN(glBindAttribLocation) FN(glUseProgram) FN(glGetProgramiv) FN(glGetUniformLocation) FN(glUniform1i) FN(glGenTextures)
    FN(glBindTexture) FN(glTexImage2D) FN(glTexParameteri) FN(glActiveTexture) FN(glGetIntegerv) FN(glGetBooleanv) FN(glIsEnabled)
    FN(glEnable) FN(glDisable) FN(glBlendFuncSeparate) FN(glBlendEquationSeparate) FN(glColorMask) FN(glViewport) FN(glBindBuffer)
    FN(glBindFramebuffer) FN(glGetVertexAttribiv) FN(glGetVertexAttribPointerv) FN(glVertexAttribPointer) FN(glEnableVertexAttribArray)
    FN(glDisableVertexAttribArray) FN(glDrawArrays) FN(glPixelStorei) FN(glGetError)
#undef FN
    // no #version: GLSL ES 1.00 on an ES context, GLSL 1.10 on desktop GL
    const char* vs = "attribute vec4 a_p; attribute vec4 a_c; varying vec4 v_c; varying vec2 v_t;\n"
                     "void main() { gl_Position = vec4(a_p.xy, 0.0, 1.0); v_t = a_p.zw; v_c = a_c; }\n";
    const char* fs = "#ifdef GL_ES\nprecision mediump float;\n#endif\nuniform sampler2D t; varying vec4 v_c; varying vec2 v_t;\n"
                     "void main() { gl_FragColor = vec4(v_c.rgb, v_c.a * texture2D(t, v_t).a); }\n";
    g_prog = p_glCreateProgram();
    for (auto [type, src] : {std::pair<GLenum, const char*>{GL_VERTEX_SHADER, vs}, {GL_FRAGMENT_SHADER, fs}}) {
        GLuint s = p_glCreateShader(type); p_glShaderSource(s, 1, &src, nullptr); p_glCompileShader(s); p_glAttachShader(g_prog, s);
    }
    p_glBindAttribLocation(g_prog, 0, "a_p"); p_glBindAttribLocation(g_prog, 1, "a_c");
    p_glLinkProgram(g_prog);
    GLint linked = 0; p_glGetProgramiv(g_prog, GL_LINK_STATUS, &linked);
    if (!linked) { SDL_Log("overlay: shader does not link"); return; }
    std::vector<unsigned char> half(kFontW * kFontH / 2), px(kFontW * kFontH);
    mz_ulong n = (mz_ulong)half.size();
    if (mz_uncompress(half.data(), &n, kFontZ, sizeof kFontZ) != MZ_OK) return;
    for (size_t i = 0; i < px.size(); i++) px[i] = (unsigned char)((i & 1 ? half[i / 2] & 15 : half[i / 2] >> 4) * 17);
    for (int y = 0; y < 2; y++) for (int x = kCellW - 2; x < kCellW; x++) px[y * kFontW + x] = 255;   // end of the cell of ' ': full, for the rectangles
    GLint tex, align; p_glGetIntegerv(GL_TEXTURE_BINDING_2D, &tex); p_glGetIntegerv(GL_UNPACK_ALIGNMENT, &align);
    p_glGenTextures(1, &g_tex); p_glBindTexture(GL_TEXTURE_2D, g_tex); p_glPixelStorei(GL_UNPACK_ALIGNMENT, 1);
    p_glTexImage2D(GL_TEXTURE_2D, 0, GL_ALPHA, kFontW, kFontH, 0, GL_ALPHA, GL_UNSIGNED_BYTE, px.data());
    for (GLenum f : {GL_TEXTURE_MIN_FILTER, GL_TEXTURE_MAG_FILTER}) p_glTexParameteri(GL_TEXTURE_2D, f, GL_LINEAR);
    for (GLenum f : {GL_TEXTURE_WRAP_S, GL_TEXTURE_WRAP_T}) p_glTexParameteri(GL_TEXTURE_2D, f, GL_CLAMP_TO_EDGE);
    p_glBindTexture(GL_TEXTURE_2D, tex); p_glPixelStorei(GL_UNPACK_ALIGNMENT, align);
    g_ok = true;
}

void overlay_begin(int win_w, int win_h) { g_ww = win_w; g_wh = win_h; g_v.clear(); }

static void quad(float x, float y, float w, float h, float u0, float v0, float u1, float v1, unsigned rgba) {
    unsigned char r = rgba >> 24, g = rgba >> 16, b = rgba >> 8, a = rgba;
    float x0 = x / 640 - 1, x1 = (x + w) / 640 - 1, y0 = 1 - y / 360, y1 = 1 - (y + h) / 360;
    Vert q[4] = {{x0, y0, u0, v0, {r, g, b, a}}, {x1, y0, u1, v0, {r, g, b, a}}, {x0, y1, u0, v1, {r, g, b, a}}, {x1, y1, u1, v1, {r, g, b, a}}};
    for (int i : {0, 1, 2, 2, 1, 3}) g_v.push_back(q[i]);
}
void overlay_rect(float x, float y, float w, float h, unsigned rgba) {
    float u = (kCellW - 1.f) / kFontW, v = 1.f / kFontH;
    quad(x, y, w, h, u, v, u, v, rgba);
}
template <class F> static void each_glyph(const std::string& s, F f) {
    for (size_t i = 0; i < s.size(); i++) {
        unsigned c = (unsigned char)s[i];
        if (c >= 0xc0 && i + 1 < s.size()) {
            int more = c >= 0xf0 ? 3 : c >= 0xe0 ? 2 : 1; c &= 0x3f >> more;
            while (more-- && i + 1 < s.size()) c = c << 6 | ((unsigned char)s[++i] & 0x3f);
        }
        f(c >= 0x20 && c < 0x7f ? c - 0x20 : c >= 0xa1 && c < 0x100 ? c - 0xa1 + 95 : '?' - 0x20);
    }
}
void overlay_text(float x, float y, float size, unsigned rgba, const std::string& s) {
    float k = size / 22;
    each_glyph(s, [&](int g) {
        if (g) {
            float u = (float)(g % kFontCols * kCellW), v = (float)(g / kFontCols * kCellH);
            quad(x - 2 * k, y, kCellW * k, kCellH * k, u / kFontW, v / kFontH, (u + kCellW) / kFontW, (v + kCellH) / kFontH, rgba);
        }
        x += kFontAdv[g] * k;
    });
}
float overlay_text_width(float size, const std::string& s) { int w = 0; each_glyph(s, [&](int g) { w += kFontAdv[g]; }); return w * size / 22; }

void overlay_end() {
    static bool tried = false;
    if (g_v.empty()) return;
    if (!tried) { tried = true; init(); }
    if (!g_ok) return;
    struct Attr { GLint on, size, type, norm, stride, buf; void* ptr; } at[2];
    GLint prog, tex, unit, vbuf, fb, vp[4], src_rgb, dst_rgb, src_a, dst_a, eq_rgb, eq_a; GLboolean mask[4];
    const GLenum caps[] = {GL_BLEND, GL_DEPTH_TEST, GL_CULL_FACE, GL_SCISSOR_TEST, GL_STENCIL_TEST}; GLboolean on[5];
    p_glGetIntegerv(GL_CURRENT_PROGRAM, &prog); p_glGetIntegerv(GL_ACTIVE_TEXTURE, &unit); p_glGetIntegerv(GL_ARRAY_BUFFER_BINDING, &vbuf);
    p_glGetIntegerv(GL_FRAMEBUFFER_BINDING, &fb); p_glGetIntegerv(GL_VIEWPORT, vp); p_glGetBooleanv(GL_COLOR_WRITEMASK, mask);
    p_glGetIntegerv(GL_BLEND_SRC_RGB, &src_rgb); p_glGetIntegerv(GL_BLEND_DST_RGB, &dst_rgb);
    p_glGetIntegerv(GL_BLEND_SRC_ALPHA, &src_a); p_glGetIntegerv(GL_BLEND_DST_ALPHA, &dst_a);
    p_glGetIntegerv(GL_BLEND_EQUATION_RGB, &eq_rgb); p_glGetIntegerv(GL_BLEND_EQUATION_ALPHA, &eq_a);
    for (int i = 0; i < 5; i++) on[i] = p_glIsEnabled(caps[i]);
    for (GLuint i = 0; i < 2; i++) {
        p_glGetVertexAttribiv(i, GL_VERTEX_ATTRIB_ARRAY_ENABLED, &at[i].on); p_glGetVertexAttribiv(i, GL_VERTEX_ATTRIB_ARRAY_SIZE, &at[i].size);
        p_glGetVertexAttribiv(i, GL_VERTEX_ATTRIB_ARRAY_TYPE, &at[i].type); p_glGetVertexAttribiv(i, GL_VERTEX_ATTRIB_ARRAY_NORMALIZED, &at[i].norm);
        p_glGetVertexAttribiv(i, GL_VERTEX_ATTRIB_ARRAY_STRIDE, &at[i].stride); p_glGetVertexAttribiv(i, GL_VERTEX_ATTRIB_ARRAY_BUFFER_BINDING, &at[i].buf);
        p_glGetVertexAttribPointerv(i, GL_VERTEX_ATTRIB_ARRAY_POINTER, &at[i].ptr);
    }
    p_glActiveTexture(GL_TEXTURE0); p_glGetIntegerv(GL_TEXTURE_BINDING_2D, &tex);

    p_glBindFramebuffer(GL_FRAMEBUFFER, 0); p_glViewport(0, 0, g_ww, g_wh);
    for (GLenum c : caps) if (c == GL_BLEND) p_glEnable(c); else p_glDisable(c);
    p_glBlendFuncSeparate(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA, GL_ZERO, GL_ONE); p_glBlendEquationSeparate(GL_FUNC_ADD, GL_FUNC_ADD);
    p_glColorMask(1, 1, 1, 0);
    p_glUseProgram(g_prog); p_glUniform1i(p_glGetUniformLocation(g_prog, "t"), 0); p_glBindTexture(GL_TEXTURE_2D, g_tex);
    p_glBindBuffer(GL_ARRAY_BUFFER, 0);
    p_glEnableVertexAttribArray(0); p_glEnableVertexAttribArray(1);
    p_glVertexAttribPointer(0, 4, GL_FLOAT, GL_FALSE, sizeof(Vert), &g_v[0].x);
    p_glVertexAttribPointer(1, 4, GL_UNSIGNED_BYTE, GL_TRUE, sizeof(Vert), g_v[0].c);
    p_glDrawArrays(GL_TRIANGLES, 0, (GLsizei)g_v.size());

    for (GLuint i = 0; i < 2; i++) {
        p_glBindBuffer(GL_ARRAY_BUFFER, at[i].buf);
        p_glVertexAttribPointer(i, at[i].size, at[i].type, (GLboolean)at[i].norm, at[i].stride, at[i].ptr);
        if (at[i].on) p_glEnableVertexAttribArray(i); else p_glDisableVertexAttribArray(i);
    }
    p_glBindBuffer(GL_ARRAY_BUFFER, vbuf); p_glBindTexture(GL_TEXTURE_2D, tex); p_glActiveTexture(unit); p_glUseProgram(prog);
    for (int i = 0; i < 5; i++) if (on[i]) p_glEnable(caps[i]); else p_glDisable(caps[i]);
    p_glBlendFuncSeparate(src_rgb, dst_rgb, src_a, dst_a); p_glBlendEquationSeparate(eq_rgb, eq_a);
    p_glColorMask(mask[0], mask[1], mask[2], mask[3]); p_glBindFramebuffer(GL_FRAMEBUFFER, fb); p_glViewport(vp[0], vp[1], vp[2], vp[3]);
}
