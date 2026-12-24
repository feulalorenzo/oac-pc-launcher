#!/bin/sh
# Downloads everything the build needs into deps/ (nothing here is committed):
#   zig (C/C++ compiler for Linux and Windows-cross), cmake + ninja (if missing),
#   Boost headers, SDL2 headers, SDL2 MinGW dev package, miniz.
# On a Mac only Boost, SDL2 and miniz: compiler, cmake and ninja are the system's (scripts/build-mac.sh).
# Set DL_CACHE=<dir> to reuse already-downloaded archives.
set -e
ROOT=$(cd "$(dirname "$0")/.." && pwd)
. "$ROOT/scripts/env.sh"
DL=${DL_CACHE:-$DEPS/dl}
mkdir -p "$DEPS/bin" "$DL"

ZIG_VER=0.17.1
CMAKE_VER=4.5.1
NINJA_VER=1.13.2
BOOST_VER=1.93.0
SDL2_VER=2.32.10
MINIZ_VER=3.0.2
PYTHON_EMBED_VER=3.14.11

MAC=; [ "$(uname)" = Darwin ] && MAC=1
sha256() { if [ -n "$MAC" ]; then shasum -a 256 -c - >/dev/null; else sha256sum -c --quiet -; fi; }

fetch() { # url file sha256
    f="$DL/$2"
    if [ ! -f "$f" ]; then
        echo "download $1"
        curl -fL --retry 3 -o "$f.part" "$1" && mv "$f.part" "$f"
    fi
    if [ -n "$3" ]; then
        echo "$3  $f" | sha256 || { echo "checksum mismatch: $f" >&2; exit 1; }
    fi
}

if [ -z "$MAC" ]; then
# --- zig (used as cc/c++ for both targets)
ZIG_DIR=$DEPS/zig-x86_64-linux-$ZIG_VER
if [ ! -x "$ZIG_DIR/zig" ]; then
    fetch https://ziglang.org/download/$ZIG_VER/zig-x86_64-linux-$ZIG_VER.tar.xz zig-x86_64-linux-$ZIG_VER.tar.xz \
        3581863e3cbcfd0fce0efc682ce7e9e93da96668a977791d356a26d2a7e9b17a
    tar xf "$DL/zig-x86_64-linux-$ZIG_VER.tar.xz" -C "$DEPS"
fi
wrap() { # name zig-subcommand [args]
    n=$1; shift
    printf '#!/bin/sh\nexec "%s/zig" %s "$@"\n' "$ZIG_DIR" "$*" > "$DEPS/bin/$n"
    chmod +x "$DEPS/bin/$n"
}
wrap zcc      cc  -target x86_64-linux-gnu.2.31 -mcpu=x86_64_v2
wrap zc++     c++ -target x86_64-linux-gnu.2.31 -mcpu=x86_64_v2
wrap zcc-win  cc  -target x86_64-windows-gnu -mcpu=x86_64_v2
wrap zc++-win c++ -target x86_64-windows-gnu -mcpu=x86_64_v2
wrap zar      ar
wrap zranlib  ranlib
wrap zrc      rc

# --- cmake / ninja: use the system ones when present
if ! command -v cmake >/dev/null 2>&1; then
    fetch https://github.com/Kitware/CMake/releases/download/v$CMAKE_VER/cmake-$CMAKE_VER-linux-x86_64.tar.gz cmake-$CMAKE_VER-linux-x86_64.tar.gz \
        83b71181fb62b4fe8f26067a9321448572e7a43bd04ff6c7f54a24c33698f16d
    tar xf "$DL/cmake-$CMAKE_VER-linux-x86_64.tar.gz" -C "$DEPS"
    ln -sf "../cmake-$CMAKE_VER-linux-x86_64/bin/cmake" "$DEPS/bin/cmake"
fi
if ! command -v ninja >/dev/null 2>&1; then
    fetch https://github.com/ninja-build/ninja/releases/download/v$NINJA_VER/ninja-linux.zip ninja-linux-$NINJA_VER.zip ""
    python3 -c "import zipfile,sys; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])" "$DL/ninja-linux-$NINJA_VER.zip" "$DEPS/bin"
    chmod +x "$DEPS/bin/ninja"
fi
fi

# --- Boost (headers only, needed by dynarmic)
if [ ! -d "$DEPS/boost-$BOOST_VER/boost" ]; then
    fetch https://github.com/boostorg/boost/releases/download/boost-$BOOST_VER/boost-$BOOST_VER-b2-nodocs.tar.xz boost-$BOOST_VER-b2-nodocs.tar.xz \
        1baff5ff15cf3a36b09711761b2487bab4ad8a32b752419e60ea0c99ee04320f
    tar xf "$DL/boost-$BOOST_VER-b2-nodocs.tar.xz" -C "$DEPS"
fi

# --- SDL2 headers (Linux build links the system libSDL2) and MinGW dev package (Windows)
if [ ! -d "$DEPS/SDL2-$SDL2_VER/include" ]; then
    fetch https://github.com/libsdl-org/SDL/releases/download/release-$SDL2_VER/SDL2-$SDL2_VER.tar.gz SDL2-$SDL2_VER.tar.gz \
        5f5993c530f084535c65a6879e9b26ad441169b3e25d789d83287040a9ca5165
    tar xf "$DL/SDL2-$SDL2_VER.tar.gz" -C "$DEPS"
fi
if [ -z "$MAC" ] && [ ! -d "$DEPS/sdl2-mingw/SDL2-$SDL2_VER/x86_64-w64-mingw32" ]; then
    fetch https://github.com/libsdl-org/SDL/releases/download/release-$SDL2_VER/SDL2-devel-$SDL2_VER-mingw.tar.gz SDL2-devel-$SDL2_VER-mingw.tar.gz \
        83a5d74012311edc3c0d40ea6faecbe57ad692aa033fa5dc273cc937e3938ff2
    mkdir -p "$DEPS/sdl2-mingw"
    tar xf "$DL/SDL2-devel-$SDL2_VER-mingw.tar.gz" -C "$DEPS/sdl2-mingw"
fi

# --- miniz (single-file zip library, used to read the APK)
if [ ! -f "$DEPS/miniz/miniz.c" ]; then
    fetch https://github.com/richgel999/miniz/releases/download/$MINIZ_VER/miniz-$MINIZ_VER.zip miniz-$MINIZ_VER.zip \
        ada38db0b703a56d3dd6d57bf84a9c5d664921d870d8fea4db153979fb5332c5
    python3 -c "import zipfile,sys; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])" "$DL/miniz-$MINIZ_VER.zip" "$DEPS/miniz"
fi

# --- embeddable Python for Windows (runs the bundled server/ in the Windows package; not used to build)
if [ -z "$MAC" ] && [ ! -f "$DEPS/python-embed-win64/python.exe" ]; then
    fetch https://www.python.org/ftp/python/$PYTHON_EMBED_VER/python-$PYTHON_EMBED_VER-embed-amd64.zip python-$PYTHON_EMBED_VER-embed-amd64.zip \
        52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964
    python3 -c "import zipfile,sys; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])" "$DL/python-$PYTHON_EMBED_VER-embed-amd64.zip" "$DEPS/python-embed-win64"
fi

# --- dynarmic (git submodule, ARM64 -> x86-64 or, on Apple Silicon, ARM64 JIT)
if [ ! -f "$ROOT/external/dynarmic/CMakeLists.txt" ] || [ ! -f "$ROOT/external/dynarmic/externals/fmt/CMakeLists.txt" ]; then
    git -C "$ROOT" submodule update --init --recursive external/dynarmic
fi
echo "deps ready in $DEPS"
