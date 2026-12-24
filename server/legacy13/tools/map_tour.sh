#!/bin/bash
# Tour of the maps for the tests: for every line "name map x y z" it writes "go" in data/cmd.txt,
# waits for the map to load and captures the screen in logs/tour_<name>.png.
# Usage: tools/map_tour.sh LIST_FILE
cd "$(dirname "$0")/.."
while read -r name m x y z; do
  [ -z "$name" ] && continue
  echo "go $m $x $y $z" > data/cmd.txt
  sleep 16
  powershell -File tools/game.ps1 shot "$(cygpath -w "$PWD")\logs\tour_$name.png" >/dev/null
  echo "$name: done"
done < "$1"
