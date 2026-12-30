# Order & Chaos Online 4.2.5 — PC launcher (Linux / Windows / Mac)

A launcher that runs the **original Android client** of Order & Chaos Online 4.2.5
(`libGame.so`, ARM64) on a PC, without an Android emulator, together with a **private
server** that replaces Gameloft's dead backend, so the game works standalone:

- ARM64 code is translated at run time with [dynarmic](https://github.com/azahar-emu/dynarmic) (to x86-64, or to ARM64 on Apple Silicon);
- the parts of Android the game uses (bionic libc, pthreads, OpenGL ES 2, OpenSL ES audio,
  JNI and the Java classes it calls) are reimplemented on top of [SDL2](https://libsdl.org);
- `server/` (Python, standard library only) answers the game's online services; the launcher
  starts it by itself and points the game at it.

**This repository contains only source code and build scripts.** It contains no game
files: no APK, no OBB, no `libGame.so`, no textures, fonts or other assets. You need your
own copy of the game (see *Running*).

**Unofficial project.** It is not made, approved or supported by Gameloft. Everybody uses their own copy of the game.

## Play

1. Have your own copy of the game, version **4.2.5**: the APK and the OBB
   (`main.42321.com.gameloft.android.ANMP.GloftMMHM.obb`).
2. Get the installer for your system from whoever runs the server you play on (or make it: see *Building*):

   | System | File | How to start |
   |---|---|---|
   | Windows 10 or later (x64) | `OaC-Setup-windows-x64.exe` | open it |
   | Linux (x86-64, needs SDL2) | `OaC-Setup-linux-x64.tar.gz` | unpack it, start `OaC-Setup` |
   | Mac (Intel or Apple Silicon) | `OaC-Mac.zip` | drag the application to Applications, open it |

3. Give it your APK and OBB when it asks, press Play, and type a new name and password to create your account.

To update, run the new installer (on a Mac, replace the application): the game files are not asked again.
Every step, the warnings of Windows and macOS, controls and problems: **[docs/PLAYING.md](docs/PLAYING.md)**.

These are 0.x versions, still being tried.

## How you can help

**The help I would like most is that you [open an issue](https://github.com/feulalorenzo/oac-pc-launcher/issues) when something does not work.** The game
is large and I cannot test all of it by myself: your reports tell me what to fix. A small bug is worth an issue too.
If there is already one about it, add what you saw there.

In the game, *Options > Gameloft Connect > Customer Care* opens a new issue with version and system already written. Players
without a GitHub account can use *Report to GM* there: it goes to who runs their server.

Please write:

- the version of the launcher (or the commit, if you built it yourself);
- your operating system and its version;
- what you were doing: the place, the quest, the spell or the window, and the steps to make it happen again;
- what happened, and what you expected instead.

A screenshot and the log help a lot: [docs/PLAYING.md](docs/PLAYING.md#if-something-goes-wrong) says where the log is.
Issues are public, so do not attach game files (APK, OBB, `libGame.so`, anything taken from them), passwords or
other personal data, and read a log before you attach it.

## Host a server

To have your own world on a Linux machine that is always on (install, start, update, logs, backups):
**[docs/HOSTING.md](docs/HOSTING.md)**. The rest of this page is for who builds or changes the program.

## Building

Everything but the Mac application is built from Linux x86-64 (the Windows `.exe` is cross-compiled). The scripts
download their own toolchain (zig as C/C++ compiler, cmake/ninja if missing, Boost headers,
SDL2, miniz) into `deps/`, so no compiler or root access is needed. Requirements: `git`,
`curl`, `tar`, `python3`, and for the Linux build the system SDL2 library
(`sudo apt install libsdl2-2.0-0` or `sdl2-compat`).

```sh
git clone --recursive https://github.com/feulalorenzo/oac-pc-launcher.git
cd oac-pc-launcher
./build.sh        # Linux   -> build/linux/oac
./build-win.sh    # Windows -> build/windows/oac.exe + SDL2.dll
./package.sh      # both, stripped, inside the players' installers in dist/
./package-server.sh   # the server alone, for a machine that is always on
```

If you cloned without `--recursive`, the scripts fetch the dynarmic submodule themselves.
`scripts/fetch-deps.sh` verifies every download with SHA-256; set `DL_CACHE=<dir>` to reuse
archives you already have.

Useful options: `BUILD_TYPE=Release ./build.sh`, `./build-win.sh -DOAC_CONSOLE=ON`
(Windows build with a console window showing the log).

## Installer

`./package.sh` makes `dist/OaC-Setup-windows-x64.exe` and `dist/OaC-Setup-linux-x64.tar.gz` (source in `setup/`).
The installer asks for the player's **own** APK and OBB, checks that they are the 4.2.5 ones (`libGame.so` and the
OBB by CRC-32), asks for a folder and puts there a game that needs nothing else: `libGame.so` and the assets taken
from the APK, the OBB, the launcher, shortcuts and an uninstaller. The installer, the APK and the OBB can then be
deleted by the player; the installer never deletes them. Run again on the same folder it updates the launcher
without asking for the game files. The Linux one uses zenity or kdialog, or questions in the terminal.

Without questions: `--quiet --apk <file> --obb <file> --dir <folder>`; `--quiet --dir <folder>` updates.

## Mac

The Mac version is one application for Intel (macOS 10.15 or later) and Apple Silicon (macOS 11 or later). There is no
installer: the player drags `Order and Chaos.app` to Applications, and the first time it asks for the player's own APK
and OBB, checks them and copies the game to `~/Library/Application Support/Order and Chaos`. To update, replace the
application; to remove it, delete the application and that folder. The log is `~/Library/Logs/Order and Chaos.log`.
It has no Apple notarization: the first time macOS blocks it, and it must be allowed in System Settings > Privacy &
Security > "Open Anyway".

It is built on GitHub's Macs by the *Mac* workflow (`gh workflow run mac.yml`), which also runs the self-test there;
`scripts/build-mac.sh` does it on a Mac of your own (Xcode command line tools, cmake, ninja). It has no server of its own,
so it needs the address of one: `mac/package.py <OaC-mac.zip> <address> <output.zip>` writes it in the application, on
any system, and renews its seal.

`oac --selftest <library>` runs `tests/guest/selftest.c` (built by `scripts/build-selftest.sh`) in place of the game: it
tries translated code, threads, files, network and OpenGL without any game file, on every system.

## Running a development build

1. Next to the executable create a folder `gamedata/` and put in it **your own** copy of:
   - the 4.2.5 APK (any file name ending in `.apk`);
   - the OBB `main.42321.com.gameloft.android.ANMP.GloftMMHM.obb`.
2. Start `oac` (Linux) or `oac.exe` (Windows 10+).

On first start the launcher extracts `libGame.so` and the fonts from your APK into
`gamedata/`. Saves and settings also live in `gamedata/` (`data/`, `sdcard/`, `prefs.txt`).

Controls: **every window and spell has a key, and F12 opens the window where they are chosen**
(kept in `gamedata/keys.txt`). The mouse acts as a finger (click = tap, drag = swipe), its **wheel
moves the camera closer and farther**, within the game's own limits, on the open map it zooms the map, and over a window it scrolls the list under the mouse; the other buttons can be
given to an action like keys.

| Default keys | |
|---|---|
| WASD, Space, R | move, jump, walk by itself (W, S or R again stops) |
| Arrows | turn the camera, also while walking: for trackpads, which many systems switch off while a key is down |
| C, I, L, K, O, H, P, Shift+F12 | character, bag, quests, spells, social, activities, team, options |
| M, G, U, J, Y, N, T | map, guild, dungeons, league, events, daily bonus, shop |
| Enter | chat: write at once, Enter sends |
| Esc | closes the window on top (Android's Back button) |
| F11 | full screen, and back to the window |
| Tab, Shift+Tab, X, E | nearest enemy (again: the next one farther away), next friend, no target, talk to / loot the target |
| 1-6 | the six spells of the wheel |
| V, Shift+V | opens the bar on the right (drag spells and items there), turns its page |
| 7 8 9 0 - =, Shift+1..=, F1-F10 | the 28 places of that bar, also while it is closed |

Icons and menu entries show their key. Where the game asks for text a box shows what is being
written (Enter confirms, Esc leaves the field as it was, Tab shows a password).

### Server

Gameloft's official servers no longer accept this client version. The launcher therefore
starts the bundled server (`server/server.py`, next to the executable; in a development
build the repository's `server/`) and redirects every `*.gameloft.com` name to it, on
127.0.0.1 ports 8443/8080. It needs Python 3: on Linux `python3` from the system, on Windows
the embeddable Python that the installer puts in `server/python/` (or an installed `py`/`python`).
The server stops when the game closes.

Accounts are created on first login: type any name and password on the login screen and
press *Login*. They are stored in `server/data/accounts.json` (passwords only as salted
hashes); the TLS certificate is generated at first start in `server/certs/` (the client does
not check it). See [server/README.md](server/README.md) for the protocol notes.

To play on a server that is always on, write its address (or name) in `gamedata/server.txt`: the
launcher then starts none of its own. `./package-server.sh` makes the package for that machine
(any Linux with systemd and Python 3.10, x86 or ARM) and `SERVER=<address> ./package.sh` the players' installers: see
[docs/HOSTING.md](docs/HOSTING.md).

To redirect the hosts by hand instead, put a `gamedata/hosts.txt` (see `dist-files/hosts.txt.example`)
or set `OAC_NO_SERVER=1`.

### Debug environment variables

| Variable | Effect |
|---|---|
| `OAC_VERBOSE=1` | full log (on Windows written to `oac.log` next to `oac.exe`) |
| `OAC_DESKTOP_GL=1` | force desktop OpenGL instead of OpenGL ES |
| `OAC_NETLOG=1` | log network connections |
| `OAC_NETTRACE=1` | trace DNS resolution |
| `OAC_NO_SERVER=1` | do not start the bundled server |
| `OAC_ARENA_SIDE=N` | server: arena matches with N players a side (1 = two friends one against one) |
| `OAC_ARENA_LEVEL=N` | server: level needed for the arena (75) |
| `OAC_TAPS` / `OAC_KEYS` | scripted taps (`frame:x,y;...`) and typing (`frame:text;...`) for tests |
| `OAC_LIVE` | file with commands for a running game (tests): `t n:x,y` tap, `k n:text` typing, `s n` picture, n frames from now; `x n:Shift+V` key, `i n:text` typing without Enter, `m n:x,y` click, `w n:notches` wheel (all at once; `w n:notches@x,y` with the mouse there), `h n:keys` keys held for n frames (w a s d, space, j l i k = camera), `u 0` logs the open windows, `c 0:off args` calls a function of the game |
| `OAC_WASD` | scripted movement keys for tests (`frame:wa@frames;...`) |
| `OAC_JUMP` / `OAC_JUMP_AT` | scripted jump key for tests (`frame@frames;...`) / jump button position (`x,y`, game coordinates) |
| `OAC_WHEEL` | scripted mouse wheel for tests (`frame:notches;...`, more than 0 = closer) |
| `OAC_FDLOG=1` | log `socket()`/`close()` |
| `OAC_JAVALOG=1` | log every call from native code into the emulated Java side |
| `OAC_HOOK="off/rN,..."` | log the calls that pass at `libGame.so+off`, with register N as a number (`/rN`), C string (`/sN`) or libc++ string (`/lN`) |
| `OAC_HOOK_DUMP=<file>` | also append the hooked strings, whole, to a file |
| `OAC_SHOT_EVERY=N` | dump every N-th frame as `.rgba` (convert with `tools/rgba2png.py`) |

## Layout

| Path | Contents |
|---|---|
| `src/` | the launcher: ELF loader, CPU (dynarmic), HLE of libc/pthread/stdio/GLES/OpenSL ES/Android, JNI + Java classes, SDL2 platform layer |
| `gen/` | JNI header and generated JNI function tables |
| `scripts/` | dependency download and dynarmic build |
| `external/dynarmic` | git submodule |
| `server/` | private server for the 4.2.5 client (`legacy13/`: the author's server for the 1.3 client, kept as reference for the lobby and game protocol) |
| `mac/` | the Mac application: bundle, server address |
| `tests/guest/` | self-test library (ARM64) |
| `docs/` | guides: [playing](docs/PLAYING.md), [hosting a server](docs/HOSTING.md) |
| `setup/` | the players' installer (Win32 window, Linux dialogs, common part) |
| `dist-files/` | text files shipped next to the executable (readme, hosts example) |
| `tools/` | small analysis helpers (disassembly, cross-references) that work on your own `libGame.so` |

## License

The launcher's own code is released under the GNU General Public License v3.0
(see `LICENSE`). Copyright (C) 2026 feulalorenzo. The license covers this code only,
not the game.

## Legal

Order & Chaos Online is a trademark of Gameloft. This project is not affiliated with or
endorsed by Gameloft. It does not distribute any part of the game: you must own a copy
of the game files and supply them yourself.

Third-party code is fetched at build time under its own license: dynarmic (0BSD), SDL2
(zlib), miniz (MIT), Boost (BSL-1.0). `gen/jni.h` is the OpenJDK JNI header
(GPL-2.0 with Classpath Exception).
