#!/bin/sh
# Publishes the players' installers of dist/ as a GitHub release (docs/RELEASING.md):
#   ./release.sh VERSION [--repo OWNER/NAME] [--commit COMMIT] [--stable] [--publish] [FILE...]
# Without --publish it only checks the files and shows the notes. Without FILE it takes the installers in dist/.
# Run again for a version already published it adds the files that are not there yet (the Mac one can come later)
# and renews the notes; it never replaces a published file.
# --repo: where to publish (default: the repository of "origin"). --commit: the commit the files were built from, for
# the tag (default HEAD; only when publishing in the repository of the code). --stable: not marked as a trial version.
set -e
ROOT=$(cd "$(dirname "$0")" && pwd)
die() { echo "$*" >&2; exit 1; }
CODE=$(git -C "$ROOT" remote get-url origin | sed -e 's|^.*github\.com[:/]||' -e 's|\.git$||')
REPO=$CODE COMMIT=HEAD PRE=true GO= V=
[ $# -gt 0 ] || die "Usage: ./release.sh VERSION [--repo OWNER/NAME] [--commit COMMIT] [--stable] [--publish] [FILE...]"
V=${1#v}; shift
echo "$V" | grep -Eqx '0\.[0-9]+\.[0-9]+' || die "The version must be like 0.3.0"
FILES=$(mktemp); NOTES=$(mktemp); trap 'rm -f "$FILES" "$NOTES"' EXIT
while [ $# -gt 0 ]; do
    case "$1" in
        --repo) REPO=${2:?}; shift;;
        --commit) COMMIT=${2:?}; shift;;
        --stable) PRE=false;;
        --publish) GO=1;;
        -*) die "Unknown option $1";;
        *) echo "$1" >> "$FILES";;
    esac
    shift
done
if [ ! -s "$FILES" ]; then
    for f in OaC-Setup-windows-x64.exe OaC-Setup-linux-x64.tar.gz OaC-Mac.zip; do
        [ ! -f "$ROOT/dist/$f" ] || echo "$ROOT/dist/$f" >> "$FILES"
    done
fi
[ -s "$FILES" ] || die "No installers in dist/: make them with package.sh"

# notes: the part of CHANGELOG.md about this version, and what is the same for all
awk -v v="$V" '/^## /{on = ($2 == v); next} on' "$ROOT/CHANGELOG.md" | sed '/./,$!d' > "$NOTES"
[ -s "$NOTES" ] || die "CHANGELOG.md has nothing about $V"
if grep -niE 'claude|anthropic' "$NOTES"; then die "The notes name a tool."; fi
cat >> "$NOTES" <<'N'

### Install

You need your own copy of the game, version 4.2.5 (APK and OBB): no game file is in here. The guide for Windows, Linux
and Mac is `docs/PLAYING.md`. To update, run the new installer on the same folder (on a Mac, replace the application).

Unofficial project, not affiliated with or endorsed by Gameloft.
N
[ "$REPO" != "$CODE" ] || sed -i "s|\`docs/PLAYING.md\`|[docs/PLAYING.md](https://github.com/$CODE/blob/main/docs/PLAYING.md)|" "$NOTES"

IFS='
'
set -f; set -- $(cat "$FILES"); set +f; unset IFS
python3 "$ROOT/tools/check_release.py" "$V" "$@"

if [ "$REPO" = "$CODE" ]; then
    COMMIT=$(git -C "$ROOT" rev-parse --verify "$COMMIT^{commit}")
    git -C "$ROOT" fetch -q origin main
    git -C "$ROOT" merge-base --is-ancestor "$COMMIT" origin/main || die "Commit $COMMIT is not on GitHub: push it first."
else
    COMMIT=
fi
echo "--- $REPO v$V${COMMIT:+ at $COMMIT}, trial version: $PRE"; cat "$NOTES"
[ -n "$GO" ] || { echo "--- Nothing was published: add --publish."; exit 0; }

if gh release view "v$V" -R "$REPO" >/dev/null 2>&1; then
    THERE=$(gh release view "v$V" -R "$REPO" --json assets -q '.assets[].name')
    for f; do
        if echo "$THERE" | grep -Fqx "$(basename "$f")"; then echo "already there, left as it is: $(basename "$f")"
        else gh release upload "v$V" "$f" -R "$REPO"; fi
    done
    gh release edit "v$V" -R "$REPO" --notes-file "$NOTES" --prerelease=$PRE
else
    gh release create "v$V" "$@" -R "$REPO" ${COMMIT:+--target "$COMMIT"} --title "Version $V" --notes-file "$NOTES" --prerelease=$PRE
fi

# what players download is what was checked here
T=$(mktemp -d); trap 'rm -rf "$FILES" "$NOTES" "$T"' EXIT
gh release download "v$V" -R "$REPO" -D "$T"
for f; do cmp "$f" "$T/$(basename "$f")" || die "$(basename "$f") on GitHub is not the file in dist/."; done
echo "Published and downloaded again: the files are the same."
