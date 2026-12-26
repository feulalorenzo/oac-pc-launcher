#!/bin/sh
# Build for the Mac it runs on (Intel or Apple Silicon), or for ARCH=arm64 / ARCH=x86_64 -> build/mac/oac
# Needs Xcode's command line tools, cmake and ninja. mac/bundle.sh joins the two builds in one application.
set -e
ROOT=$(cd "$(dirname "$0")/.." && pwd)
. "$ROOT/scripts/env.sh"
"$ROOT/scripts/fetch-deps.sh"
# the oldest macOS that can run the result
ARCH=${ARCH:-$(uname -m)}
case $ARCH in arm64) MIN=11.0 ;; *) MIN=10.15 ;; esac
export MACOSX_DEPLOYMENT_TARGET=$MIN
A=-DCMAKE_OSX_ARCHITECTURES=$ARCH
B=$ROOT/build

# the operations on 64-bit lanes that dynarmic does not have for ARM machines and the game uses
D=$ROOT/external/dynarmic; P=$ROOT/scripts/patches/dynarmic-arm64-minmax64.patch
git -C "$D" apply --reverse --check "$P" 2>/dev/null || git -C "$D" apply "$P"

if [ ! -f "$B/sdl2-mac/install/lib/libSDL2.a" ]; then
    cmake -S "$DEPS/SDL2-2.32.10" -B "$B/sdl2-mac" -G Ninja $A -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$B/sdl2-mac/install" \
        -DSDL_SHARED=OFF -DSDL_STATIC=ON -DSDL_TEST=OFF >/dev/null
    ninja -C "$B/sdl2-mac" install >/dev/null
fi
if [ ! -f "$B/dynarmic-mac/src/dynarmic/libdynarmic.a" ]; then
    cmake -S "$D" -B "$B/dynarmic-mac" -G Ninja $A -DCMAKE_BUILD_TYPE=Release -DCMAKE_POLICY_VERSION_MINIMUM=3.5 \
        -DCMAKE_CXX_FLAGS="-include cstdlib -include cstring -include cstdio" \
        -DBoost_INCLUDE_DIR="$DEPS/boost-1.93.0" -DDYNARMIC_FRONTENDS=A64 -DDYNARMIC_TESTS=OFF -DDYNARMIC_USE_BUNDLED_EXTERNALS=ON \
        -DDYNARMIC_WARNINGS_AS_ERRORS=OFF -DDYNARMIC_USE_PRECOMPILED_HEADERS=OFF
    ninja -C "$B/dynarmic-mac" dynarmic
fi
cmake -S "$ROOT" -B "$B/mac" -G Ninja $A -DCMAKE_BUILD_TYPE=${BUILD_TYPE:-Release} -DOAC_VERSION="${VER:-0.4.6}" "$@"
ninja -C "$B/mac"
