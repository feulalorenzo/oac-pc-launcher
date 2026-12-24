// OpenGL ES 2 pass-through to the host GLES2 context created by SDL.
#include "hle.h"
#include <SDL.h>
#include <SDL_opengles2_khrplatform.h>
#include <SDL_opengles2_gl2platform.h>
#include <SDL_opengles2_gl2.h>
#include <atomic>
#include <set>
#include <mutex>
#include <vector>
#include <string>

// OAC_GLCHECK=1: logs the first error of each OpenGL function (the game does not see the errors then)
static const bool g_glcheck = getenv("OAC_GLCHECK") != nullptr;
static void gl_check(const char* name) {
    static auto ge = (GLenum (*)())SDL_GL_GetProcAddress("glGetError");
    static std::set<std::pair<std::string, GLenum>> seen;
    if (GLenum e = ge(); e && seen.insert({name, e}).second) logf("GL: %s -> error 0x%x", name, e);
}

template <class F> struct GLThunk;
template <class R, class... A> struct GLThunk<R (*)(A...)> {
    static HleFn make(const char* name) {
        return [name, fp = (R(*)(A...)) nullptr](JitCtx& c) mutable {
            if (!fp) {
                fp = (R(*)(A...))SDL_GL_GetProcAddress(name);
                if (!fp) fatal("GL function %s missing on host", name);
            }
            ArgReader rd(c);
            std::tuple<A...> a{rd.template get<A>()...};
            if constexpr (std::is_void_v<R>) std::apply(fp, a);
            else set_ret<R>(c, std::apply(fp, a));
            if (g_glcheck) gl_check(name);
        };
    }
};
#define GL(n) hle_reg(#n, GLThunk<decltype(&::n)>::make(#n))

static void (*p_glCompressedTexImage2D)(GLenum, GLint, GLenum, GLsizei, GLsizei, GLint, GLsizei, const void*);

// ---------------------------------------------------------------- desktop GL fallback
static bool g_desktop = false, g_es2compat = false, g_etc2 = false, g_etc1 = false;
template <class T> static T glp(const char* n) { return (T)SDL_GL_GetProcAddress(n); }
static bool has_ext(const char* e) {
    auto gs = glp<const GLubyte* (*)(GLenum)>("glGetString");
    const char* x = (const char*)gs(GL_EXTENSIONS);
    if (x) return strstr(x, e) != nullptr;
    auto gi = glp<void (*)(GLenum, GLint*)>("glGetIntegerv"); auto gsi = glp<const GLubyte* (*)(GLenum, GLuint)>("glGetStringi");
    GLint n = 0; gi(0x821D /*GL_NUM_EXTENSIONS*/, &n);
    for (GLint i = 0; gsi && i < n; i++) if (strcmp((const char*)gsi(GL_EXTENSIONS, i), e) == 0) return true;
    return false;
}
void gles_set_desktop(bool d) {
    g_desktop = d;
    g_etc1 = has_ext("GL_OES_compressed_ETC1_RGB8_texture");
    if (!d) { logf("GL: native OpenGL ES context (ETC1 %s)", g_etc1 ? "native" : "software"); return; }
    g_es2compat = has_ext("GL_ARB_ES2_compatibility");
    g_etc2 = has_ext("GL_ARB_ES3_compatibility");
    auto en = glp<void (*)(GLenum)>("glEnable");
    en(0x8642);   // GL_VERTEX_PROGRAM_POINT_SIZE
    en(0x8861);   // GL_POINT_SPRITE (compatibility contexts)
    logf("GL: desktop OpenGL fallback (ES2_compatibility %d, ETC1 via %s)", g_es2compat, g_etc1 ? "native" : g_etc2 ? "ETC2" : "software decode");
}

// GLSL 1.20 has no "precision mediump float;" and does not know the extensions of OpenGL ES
static void drop_es_lines(std::string& s) {
    for (size_t p = 0; (p = s.find("precision", p)) != std::string::npos;) {
        char q[16], t[32]; int n = 0;
        bool word = p == 0 || !(isalnum((u8)s[p - 1]) || s[p - 1] == '_');
        if (word && sscanf(s.c_str() + p, "precision %15[a-z] %31[A-Za-z0-9] ;%n", q, t, &n) == 2 && n) s.erase(p, n); else p += 9;
    }
    for (size_t p = 0; (p = s.find("#extension GL_OES_", p)) != std::string::npos;) s.erase(p, std::min(s.find('\n', p), s.size()) - p);
}

// ES 2 shaders on desktop GL: '#version 100' needs ARB_ES2_compatibility, else map to GLSL 1.20
static void hle_glShaderSource(JitCtx& c) {
    static auto fp = glp<void (*)(GLuint, GLsizei, const GLchar* const*, const GLint*)>("glShaderSource");
    GLuint sh = (GLuint)c.x(0); GLsizei n = (GLsizei)c.x(1); auto strs = (const GLchar* const*)c.x(2); auto* lens = (const GLint*)c.x(3);
    if (!g_desktop) { fp(sh, n, strs, lens); return; }
    std::string src;
    for (GLsizei i = 0; i < n; i++) src += (lens && lens[i] >= 0) ? std::string(strs[i], lens[i]) : std::string(strs[i]);
    size_t p = src.find_first_not_of(" \t\r\n");
    bool has_ver = p != std::string::npos && src.compare(p, 8, "#version") == 0;
    std::string head;
    if (g_es2compat) { if (!has_ver) head = "#version 100\n"; }
    else {
        if (has_ver) { size_t e = src.find('\n', p); src.erase(p, e == std::string::npos ? std::string::npos : e - p); }
        drop_es_lines(src);
        head = "#version 120\n#define lowp\n#define mediump\n#define highp\n";
    }
    src = head + src;
    const GLchar* one = src.c_str(); fp(sh, 1, &one, nullptr);
}

// The game copies GL_RENDERER (and others) into a 64-byte stack buffer (0x31a3e0): a long host
// string, e.g. "AMD Radeon Graphics (radeonsi, renoir, ACO, DRM 3.64, 6.17.0-19-generic)", smashes
// its stack. Vendor/renderer/version are cut to 47 characters.
static const GLubyte* short_str(GLenum name, const char* s) {
    static std::string cut[3];
    int i = name == GL_VENDOR ? 0 : name == GL_RENDERER ? 1 : 2;
    cut[i] = s ? s : "";
    if (cut[i].size() > 47) cut[i].resize(47);
    return (const GLubyte*)cut[i].c_str();
}

static const GLubyte* hle_getstring_impl(GLenum name) {
    static auto fp = glp<const GLubyte* (*)(GLenum)>("glGetString");
    bool small = name == GL_VENDOR || name == GL_RENDERER || name == GL_VERSION;
    if (!g_desktop) return small ? short_str(name, (const char*)fp(name)) : fp(name);
    static std::string ext;
    if (name == GL_VERSION) return short_str(name, (std::string("OpenGL ES 2.0 (") + (const char*)fp(GL_VERSION) + ")").c_str());
    if (name == GL_SHADING_LANGUAGE_VERSION) return (const GLubyte*)"OpenGL ES GLSL ES 1.00";
    if (name == GL_EXTENSIONS) {
        if (ext.empty()) {
            const char* x = (const char*)fp(GL_EXTENSIONS);
            ext = x ? x : "";
            ext += " GL_OES_compressed_ETC1_RGB8_texture GL_OES_depth24 GL_OES_rgb8_rgba8 GL_OES_element_index_uint GL_OES_packed_depth_stencil GL_OES_texture_npot GL_OES_mapbuffer";
        }
        return (const GLubyte*)ext.c_str();
    }
    return small ? short_str(name, (const char*)fp(name)) : fp(name);
}
static void hle_glGetString(JitCtx& c) { c.ret((u64)hle_getstring_impl((GLenum)c.x(0))); }

// ETC1 software decoder (to RGB8), used when the host lacks ETC1/ETC2
static void etc1_block(const u8* b, u8* out, int stride) {
    static const int tbl[8][4] = {{2, 8, -2, -8}, {5, 17, -5, -17}, {9, 29, -9, -29}, {13, 42, -13, -42},
                                  {18, 60, -18, -60}, {24, 80, -24, -80}, {33, 106, -33, -106}, {47, 183, -47, -183}};
    u32 hi = (b[0] << 24) | (b[1] << 16) | (b[2] << 8) | b[3];
    u32 lo = (b[4] << 24) | (b[5] << 16) | (b[6] << 8) | b[7];
    bool diff = hi & 2, flip = hi & 1;
    int c[2][3];
    if (diff) {
        int r = (hi >> 27) & 31, g = (hi >> 19) & 31, bl = (hi >> 11) & 31;
        int dr = ((int)(hi >> 24) & 7), dg = ((int)(hi >> 16) & 7), db = ((int)(hi >> 8) & 7);
        if (dr > 3) dr -= 8; if (dg > 3) dg -= 8; if (db > 3) db -= 8;
        int r2 = r + dr, g2 = g + dg, b2 = bl + db;
        auto x5 = [](int v) { return (v << 3) | (v >> 2); };
        c[0][0] = x5(r); c[0][1] = x5(g); c[0][2] = x5(bl); c[1][0] = x5(r2 & 31); c[1][1] = x5(g2 & 31); c[1][2] = x5(b2 & 31);
    } else {
        auto x4 = [](int v) { return (v << 4) | v; };
        c[0][0] = x4((hi >> 28) & 15); c[1][0] = x4((hi >> 24) & 15); c[0][1] = x4((hi >> 20) & 15);
        c[1][1] = x4((hi >> 16) & 15); c[0][2] = x4((hi >> 12) & 15); c[1][2] = x4((hi >> 8) & 15);
    }
    int t[2] = {(int)(hi >> 5) & 7, (int)(hi >> 2) & 7};
    for (int x = 0; x < 4; x++)
        for (int y = 0; y < 4; y++) {
            int i = x * 4 + y;
            int sub = flip ? (y >= 2) : (x >= 2);
            int msb = (lo >> (i + 16)) & 1, lsb = (lo >> i) & 1;
            int idx = (msb << 1) | lsb;   // 0:+small 1:+large 2:-small 3:-large
            int d = tbl[t[sub]][idx == 0 ? 0 : idx == 1 ? 1 : idx == 2 ? 2 : 3];
            u8* px = out + y * stride + x * 3;
            for (int k = 0; k < 3; k++) { int v = c[sub][k] + d; px[k] = (u8)(v < 0 ? 0 : v > 255 ? 255 : v); }
        }
}
static std::vector<u8> etc1_decode(const u8* d, int w, int h) {
    std::vector<u8> out((size_t)w * h * 3);
    int bw = (w + 3) / 4, bh = (h + 3) / 4;
    u8 blk[4 * 4 * 3];
    for (int by = 0; by < bh; by++)
        for (int bx = 0; bx < bw; bx++) {
            etc1_block(d + ((size_t)by * bw + bx) * 8, blk, 12);
            for (int y = 0; y < 4 && by * 4 + y < h; y++)
                for (int x = 0; x < 4 && bx * 4 + x < w; x++) memcpy(&out[((size_t)(by * 4 + y) * w + bx * 4 + x) * 3], &blk[y * 12 + x * 3], 3);
        }
    return out;
}

static void hle_glCompressedTexImage2D(JitCtx& c) {
    ArgReader rd(c);
    GLenum target = rd.get<GLenum>(); GLint level = rd.get<GLint>(); GLenum fmt = rd.get<GLenum>();
    GLsizei w = rd.get<GLsizei>(), h = rd.get<GLsizei>(); GLint border = rd.get<GLint>(); GLsizei sz = rd.get<GLsizei>();
    const void* data = rd.get<const void*>();
    static std::mutex m; static std::set<GLenum> seen;
    { std::lock_guard<std::mutex> lk(m); if (seen.insert(fmt).second) logf("glCompressedTexImage2D: format 0x%x (%dx%d)", fmt, w, h); }
    if (!p_glCompressedTexImage2D) p_glCompressedTexImage2D = (decltype(p_glCompressedTexImage2D))SDL_GL_GetProcAddress("glCompressedTexImage2D");
    if (fmt == 0x8D64 && !g_etc1) {
        if (g_etc2) { p_glCompressedTexImage2D(target, level, 0x9274 /*COMPRESSED_RGB8_ETC2*/, w, h, border, sz, data); return; }
        static auto ps = glp<void (*)(GLenum, GLint)>("glPixelStorei");
        static auto ti = glp<void (*)(GLenum, GLint, GLint, GLsizei, GLsizei, GLint, GLenum, GLenum, const void*)>("glTexImage2D");
        auto rgb = etc1_decode((const u8*)data, w, h);
        ps(GL_UNPACK_ALIGNMENT, 1);
        ti(target, level, GL_RGB, w, h, 0, GL_RGB, GL_UNSIGNED_BYTE, rgb.data());
        ps(GL_UNPACK_ALIGNMENT, 4);
        return;
    }
    p_glCompressedTexImage2D(target, level, fmt, w, h, border, sz, data);
}

// ---------------------------------------------------------------- window stretch
// The game always renders at its start size (1280x720). When the window has another size, the
// viewport and scissor of the default framebuffer are scaled to it, so the picture stretches to
// fill the window instead of keeping a 1280x720 corner (or black bars). Off-screen framebuffers
// keep the game's own coordinates.
static int g_game_w = 1280, g_game_h = 720, g_win_w = 1280, g_win_h = 720;
static bool g_fb0 = true;
static GLint g_vp[4] = {0, 0, 1280, 720}, g_sc[4] = {0, 0, 1280, 720};
static void sx4(const GLint* in, GLint* out, bool scale) {
    if (!scale || (g_win_w == g_game_w && g_win_h == g_game_h)) { memcpy(out, in, 4 * sizeof(GLint)); return; }
    long long x0 = (long long)in[0] * g_win_w / g_game_w, y0 = (long long)in[1] * g_win_h / g_game_h;
    long long x1 = (long long)(in[0] + in[2]) * g_win_w / g_game_w, y1 = (long long)(in[1] + in[3]) * g_win_h / g_game_h;
    out[0] = (GLint)x0; out[1] = (GLint)y0; out[2] = (GLint)(x1 - x0); out[3] = (GLint)(y1 - y0);
}
static void apply_vp() {
    static auto vp = glp<void (*)(GLint, GLint, GLsizei, GLsizei)>("glViewport");
    static auto sc = glp<void (*)(GLint, GLint, GLsizei, GLsizei)>("glScissor");
    GLint v[4], s[4]; sx4(g_vp, v, g_fb0); sx4(g_sc, s, g_fb0);
    vp(v[0], v[1], v[2], v[3]); sc(s[0], s[1], s[2], s[3]);
}
void gles_set_sizes(int game_w, int game_h, int win_w, int win_h) {
    g_game_w = game_w; g_game_h = game_h; g_win_w = win_w; g_win_h = win_h;
    apply_vp();
}

static void* (*p_map)(GLenum, GLintptr, GLsizeiptr, GLbitfield);
static void* (*p_mapoes)(GLenum, GLenum);
static GLboolean (*p_unmap)(GLenum);

void hle_register_gles() {
    GL(glActiveTexture); GL(glAttachShader); GL(glBindBuffer); GL(glBindFramebuffer); GL(glBindRenderbuffer); GL(glBindTexture);
    GL(glBlendColor); GL(glBlendEquation); GL(glBlendFunc); GL(glBufferData); GL(glBufferSubData); GL(glCheckFramebufferStatus);
    GL(glClear); GL(glClearColor); GL(glClearDepthf); GL(glClearStencil); GL(glColorMask); GL(glCompileShader);
    GL(glCompressedTexSubImage2D); GL(glCopyTexSubImage2D); GL(glCreateProgram); GL(glCreateShader); GL(glCullFace);
    GL(glDeleteBuffers); GL(glDeleteFramebuffers); GL(glDeleteProgram); GL(glDeleteRenderbuffers); GL(glDeleteShader);
    GL(glDeleteTextures); GL(glDepthFunc); GL(glDepthMask); GL(glDepthRangef); GL(glDisable); GL(glDisableVertexAttribArray);
    GL(glDrawArrays); GL(glDrawElements); GL(glEnable); GL(glEnableVertexAttribArray); GL(glFlush); GL(glFramebufferRenderbuffer);
    GL(glFramebufferTexture2D); GL(glFrontFace); GL(glGenBuffers); GL(glGenerateMipmap); GL(glGenFramebuffers);
    GL(glGenRenderbuffers); GL(glGenTextures); GL(glGetActiveAttrib); GL(glGetActiveUniform); GL(glGetAttribLocation);
    GL(glGetError); GL(glGetFloatv); GL(glGetIntegerv); GL(glGetProgramInfoLog); GL(glGetProgramiv); GL(glGetShaderInfoLog);
    GL(glGetShaderiv); GL(glGetString); GL(glGetUniformLocation); GL(glGetVertexAttribfv); GL(glGetVertexAttribiv); GL(glHint);
    GL(glLineWidth); GL(glLinkProgram); GL(glPixelStorei); GL(glPolygonOffset); GL(glReadPixels); GL(glRenderbufferStorage);
    GL(glSampleCoverage); GL(glScissor); GL(glShaderSource); GL(glStencilFunc); GL(glStencilMask); GL(glStencilOp);
    GL(glTexImage2D); GL(glTexParameterf); GL(glTexParameteri); GL(glTexSubImage2D); GL(glUniform1f); GL(glUniform1fv);
    GL(glUniform1i); GL(glUniform1iv); GL(glUniform2fv); GL(glUniform2iv); GL(glUniform3fv); GL(glUniform3iv); GL(glUniform4f);
    GL(glUniform4fv); GL(glUniform4iv); GL(glUniformMatrix4fv); GL(glUseProgram); GL(glVertexAttrib4f); GL(glVertexAttribPointer);
    GL(glViewport);
    hle_reg("glViewport", [](JitCtx& c) {
        for (int i = 0; i < 4; i++) g_vp[i] = (GLint)c.x(i);
        static auto vp = glp<void (*)(GLint, GLint, GLsizei, GLsizei)>("glViewport");
        GLint v[4]; sx4(g_vp, v, g_fb0); vp(v[0], v[1], v[2], v[3]);
    });
    hle_reg("glScissor", [](JitCtx& c) {
        for (int i = 0; i < 4; i++) g_sc[i] = (GLint)c.x(i);
        static auto sc = glp<void (*)(GLint, GLint, GLsizei, GLsizei)>("glScissor");
        GLint v[4]; sx4(g_sc, v, g_fb0); sc(v[0], v[1], v[2], v[3]);
    });
    hle_reg("glBindFramebuffer", [](JitCtx& c) {
        static auto bf = glp<void (*)(GLenum, GLuint)>("glBindFramebuffer");
        GLenum target = (GLenum)c.x(0); GLuint fb = (GLuint)c.x(1);
        bf(target, fb);
        bool fb0 = fb == 0;
        if (fb0 != g_fb0) { g_fb0 = fb0; apply_vp(); }
    });
    hle_reg("glGetIntegerv", [](JitCtx& c) {
        static auto gi = glp<void (*)(GLenum, GLint*)>("glGetIntegerv");
        GLenum pname = (GLenum)c.x(0); GLint* out = (GLint*)c.x(1);
        if (pname == GL_VIEWPORT) { memcpy(out, g_vp, sizeof g_vp); return; }
        if (pname == GL_SCISSOR_BOX) { memcpy(out, g_sc, sizeof g_sc); return; }
        gi(pname, out);
    });
    hle_reg("glCompressedTexImage2D", hle_glCompressedTexImage2D);
    hle_reg("glShaderSource", hle_glShaderSource); hle_reg("glGetString", hle_glGetString);
    hle_reg("glClearDepthf", [](JitCtx& c) {
        static auto f = glp<void (*)(GLfloat)>("glClearDepthf"); static auto d = glp<void (*)(double)>("glClearDepth");
        if (f && !g_desktop) f(c.s(0)); else d(c.s(0));     // macOS has the name but not the function
    });
    hle_reg("glDepthRangef", [](JitCtx& c) {
        static auto f = glp<void (*)(GLfloat, GLfloat)>("glDepthRangef"); static auto d = glp<void (*)(double, double)>("glDepthRange");
        if (f && !g_desktop) f(c.s(0), c.s(1)); else d(c.s(0), c.s(1));
    });
    // a shader that desktop OpenGL refuses is a black or missing picture: say which one and why
    hle_reg("glCompileShader", [](JitCtx& c) {
        static auto f = glp<void (*)(GLuint)>("glCompileShader"); static auto iv = glp<void (*)(GLuint, GLenum, GLint*)>("glGetShaderiv");
        static auto il = glp<void (*)(GLuint, GLsizei, GLsizei*, GLchar*)>("glGetShaderInfoLog");
        GLuint sh = (GLuint)c.x(0); GLint ok = 1; f(sh);
        if (g_desktop) iv(sh, GL_COMPILE_STATUS, &ok);
        if (!ok) { char b[1000] = ""; il(sh, sizeof b, nullptr, b); logf("GL: shader %u refused: %s", sh, b); }
    });
    hle_reg("glLinkProgram", [](JitCtx& c) {
        static auto f = glp<void (*)(GLuint)>("glLinkProgram"); static auto iv = glp<void (*)(GLuint, GLenum, GLint*)>("glGetProgramiv");
        static auto il = glp<void (*)(GLuint, GLsizei, GLsizei*, GLchar*)>("glGetProgramInfoLog");
        GLuint pr = (GLuint)c.x(0); GLint ok = 1; f(pr);
        if (g_desktop) iv(pr, GL_LINK_STATUS, &ok);
        if (!ok) { char b[1000] = ""; il(pr, sizeof b, nullptr, b); logf("GL: program %u refused: %s", pr, b); }
    });
    hle_reg("glRenderbufferStorage", [](JitCtx& c) {
        static auto f = glp<void (*)(GLenum, GLenum, GLsizei, GLsizei)>("glRenderbufferStorage");
        GLenum fmt = (GLenum)c.x(1);
        if (g_desktop && !g_es2compat && fmt == GL_RGB565) fmt = 0x8051 /*GL_RGB8*/;
        f((GLenum)c.x(0), fmt, (GLsizei)c.x(2), (GLsizei)c.x(3));
        if (g_glcheck) gl_check("glRenderbufferStorage");
    });
    // GLES1 leftovers: no-ops in a GLES2 context
    hle_reg("glLoadIdentity", [](JitCtx&) {}); hle_reg("glMatrixMode", [](JitCtx&) {}); hle_reg("glShadeModel", [](JitCtx&) {});
    hle_reg("glMapBufferOES", [](JitCtx& c) {
        GLenum target = (GLenum)c.x(0);
        if (!p_mapoes && !p_map) {
            p_mapoes = (decltype(p_mapoes))SDL_GL_GetProcAddress(g_desktop ? "glMapBuffer" : "glMapBufferOES");
            p_map = (decltype(p_map))SDL_GL_GetProcAddress("glMapBufferRange");
        }
        if (p_mapoes) { c.ret((u64)p_mapoes(target, (GLenum)c.x(1))); return; }
        GLint size = 0; auto gbp = (void(*)(GLenum, GLenum, GLint*))SDL_GL_GetProcAddress("glGetBufferParameteriv"); gbp(target, GL_BUFFER_SIZE, &size);
        c.ret((u64)p_map(target, 0, size, 0x0002 /*WRITE*/));
    });
    hle_reg("glUnmapBufferOES", [](JitCtx& c) {
        if (!p_unmap) { if (!g_desktop) p_unmap = (decltype(p_unmap))SDL_GL_GetProcAddress("glUnmapBufferOES"); if (!p_unmap) p_unmap = (decltype(p_unmap))SDL_GL_GetProcAddress("glUnmapBuffer"); }
        c.ret(p_unmap((GLenum)c.x(0)));
    });
}
