#!/bin/sh
# Starts server + client for N seconds and leaves the logs in $OUT (automatic test).
#   tools/run_test.sh [seconds] [log-folder]      (in the background: WINDOW=1 shows the window)
SEC=${1:-70}; OUT=${2:-/tmp/oac-test}
HERE=$(cd "$(dirname "$0")/.." && pwd)
mkdir -p "$OUT"
pkill -f "python3 server.py" 2>/dev/null; sleep 0.5
(cd "$HERE" && exec python3 server.py > "$OUT/srv.out" 2>&1) &
SRV=$!
sleep 1
# memory of the game every 5 s
( while sleep 5; do p=$(pgrep -x oac) && echo "$(date +%T) RSS $(($(awk '/VmRSS/{print $2}' /proc/$p/status)/1024)) MB swap $(($(awk '/VmSwap/{print $2}' /proc/$p/status)/1024)) MB"; done ) > "$OUT/memlog.txt" 2>/dev/null &
MON=$!
# No RAM limit (MEM=1800M to put one back)
# No window and no sound (SDL offscreen + EGL): WINDOW=1 to see the game
[ -z "$WINDOW" ] && export SDL_VIDEODRIVER=offscreen SDL_AUDIODRIVER=dummy
cd "$HERE/../build/linux" && ${SHOT:+env OAC_SHOT_EVERY=$SHOT} env OAC_NETLOG=1 OAC_VERBOSE=1 OAC_NO_VSYNC=1 ${MEM:+systemd-run --user --scope --quiet -p MemoryMax=$MEM} /usr/bin/time -o "$OUT/mem.txt" -f "peak RAM %M KB" timeout "$SEC" ./oac 2>&1 | grep -av "Stream.bin.Async" > "$OUT/client.log"
grep -a "frame [0-9]" "$OUT/client.log" | tail -1
kill $SRV $MON 2>/dev/null; tail -1 "$OUT/memlog.txt"
echo done
