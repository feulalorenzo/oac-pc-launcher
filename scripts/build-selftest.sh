#!/bin/sh
# Builds the ARM64 library that "oac --selftest <library>" runs (tests/guest/selftest.c): build-selftest.sh <output>
# CC: clang with lld, or "zig cc".
set -e
ROOT=$(cd "$(dirname "$0")/.." && pwd)
${CC:-clang -fuse-ld=lld} -target aarch64-linux-gnu -mno-outline-atomics -O2 -fPIC -ffreestanding -fno-math-errno \
    -nostdlib -shared -Wl,--hash-style=sysv -Wno-builtin-requires-header -o "$1" "$ROOT/tests/guest/selftest.c"
