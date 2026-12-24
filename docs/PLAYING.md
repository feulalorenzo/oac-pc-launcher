# Playing

How to install, start, update and remove the game on Windows, Linux and Mac. To run a server of your own, see
[HOSTING.md](HOSTING.md).

## What you need

- **Your own copy of the game, version 4.2.5**, in two files. They are not here and are not given on request:
  - the APK (any name ending in `.apk`);
  - the OBB, `main.42321.com.gameloft.android.ANMP.GloftMMHM.obb` (1,976,542,673 bytes).

  The installer checks both and refuses any other version.
- 2.2 GB of free space.
- An internet connection: the installers of the [Releases page](https://github.com/feulalorenzo/oac-pc-launcher/releases)
  play on the project's online server.
- One of these systems:

| System | Version | File to download |
|---|---|---|
| Windows | 10 or later, 64 bit (x64) | `OaC-Setup-windows-x64.exe` |
| Linux | 64 bit (x86-64), with SDL2 | `OaC-Setup-linux-x64.tar.gz` |
| Mac | Intel with macOS 10.15 or later, Apple Silicon with macOS 11 or later | `OaC-Mac.zip` |

A release may not have the file of every system. Its notes say which ones have been tried on a real computer and which
are still trial versions.

## Windows

1. Download `OaC-Setup-windows-x64.exe` and open it. It is not signed, so Windows may show "Windows protected your PC":
   choose *More info*, then *Run anyway*.
2. Choose your APK, your OBB and the folder to install in, then press **Install**. Copying takes some minutes.
3. Press **Play**. From then on, start the game from the desktop or the Start menu.

**Update:** close the game, open the new installer, leave APK and OBB empty, keep the same folder and press Install.

**Remove:** Settings > Apps > "Order & Chaos Online for PC".

## Linux

1. Install SDL2 if it is missing. On Ubuntu, Debian and Mint:
   ```sh
   sudo apt install libsdl2-2.0-0
   ```
2. Download `OaC-Setup-linux-x64.tar.gz`, then unpack and start it:
   ```sh
   tar xzf OaC-Setup-linux-x64.tar.gz
   ./OaC-Setup
   ```
   It asks its questions in windows (zenity or kdialog) or, without those, in the terminal.
3. Choose the APK, the OBB and the folder, then **Play**. From then on, start the game from the applications menu.

**Update:** close the game, start the new `OaC-Setup` and choose **Update**. The APK and the OBB are not asked again.

**Remove:** start `uninstall` in the game's folder.

## Mac

1. Download `OaC-Mac.zip`, open it and drag **Order and Chaos** to Applications.
2. Open it. macOS blocks it the first time, because it is not notarized by Apple: go to System Settings > Privacy &
   Security and press **Open Anyway**.
3. Choose your APK and your OBB. They are copied once, then the game starts.

**Update:** close the game and replace the application with the new one. The game files stay.

**Remove:** delete the application and the folder `~/Library/Application Support/Order and Chaos`.

## After installing

The installer (on a Mac, the zip), the APK and the OBB are not needed any more. Nothing deletes them: do it yourself if
you want the space, but keep a copy of the two game files in case you install again.

## First login

Type any name and password on the login screen and press **Login**: a new name creates the account. Use a password that
you use nowhere else: like the original, the game's connection is not encrypted.

## Controls

| Input | Effect |
|---|---|
| Mouse click / drag | tap / swipe, as with a finger; drag turns the camera |
| WASD or arrow keys | move the hero |
| Space | jump |
| Mouse wheel | camera closer or farther |
| Keyboard | types in the game's text fields, Enter confirms |

## If something goes wrong

| Problem | What to do |
|---|---|
| "The server does not answer" | It may be closed for a moment: try again later. |
| "The server was not found" | Check the internet connection. |
| "This APK is of another version" / "This is not the OBB file of version 4.2.5" | Only version 4.2.5 works. If yours is that one, its download is not complete. |
| "Could not write..." while updating | Close the game and try again. |
| It does not start on Linux | Start `./oac` from a terminal in the game's folder and read what it prints. |

When you report a problem, say which system and which release, and add the log:

- Windows: open a Command Prompt in the game's folder and run `set OAC_VERBOSE=1`, then `oac.exe`. The log is `oac.log`,
  in the same folder.
- Linux: `OAC_VERBOSE=1 ./oac 2> oac.log` in the game's folder.
- Mac: `~/Library/Logs/Order and Chaos.log`.

Read a log before you publish it: it can hold the name of your user folder and the server's address.

## Another server

The file `gamedata/server.txt` in the game's folder has the address of the server. To play on another one, write its
address or name there in place of the old one. An update writes the installer's own address again. On a Mac the
application rewrites that file at every start, so there you need an application made for that server (see
[HOSTING.md](HOSTING.md)).
