# Playing

How to install, start, update and remove the game on Windows, Linux and Mac. To run a server of your own, see
[HOSTING.md](HOSTING.md).

## What you need

- **Your own copy of the game, version 4.2.5**, in two files. They are not here and are not given on request:
  - the APK (any name ending in `.apk`);
  - the OBB, `main.42321.com.gameloft.android.ANMP.GloftMMHM.obb` (1,976,542,673 bytes).

  The installer checks both and refuses any other version.
- 2.2 GB of free space.
- The installer, from whoever runs the server you play on: it already has the address of that server. It is not
  published here.
- An internet connection.
- One of these systems:

| System | Version | Installer |
|---|---|---|
| Windows | 10 or later, 64 bit (x64) | `OaC-Setup-windows-x64.exe` |
| Linux | 64 bit (x86-64), with SDL2 | `OaC-Setup-linux-x64.tar.gz` |
| Mac | Intel with macOS 10.15 or later, Apple Silicon with macOS 11 or later | `OaC-Mac.zip` |

These are 0.x versions, still being tried.

## Windows

1. Open `OaC-Setup-windows-x64.exe`. It is not signed, so Windows may show "Windows protected your PC":
   choose *More info*, then *Run anyway*.
2. Choose your APK, your OBB and the folder to install in, then press **Install**. Copying takes some minutes.
3. Press **Play**. From then on, start the game from the desktop or the Start menu.

**If the antivirus removes the game:** the program is new and not signed, and it translates the game's ARM code while it
runs, so an antivirus can mistake it for something harmful. Do not turn the antivirus off. Open Windows Security > Virus &
threat protection > Protection history and send the name of the threat written there to whoever gave you the installer:
with that name the mistake can be reported to Microsoft. When it is solved open the installer again, with APK and OBB
empty if the game's data are still there: it puts back only the program.

**Update:** close the game, open the new installer, leave APK and OBB empty, keep the same folder and press Install.

**Remove:** Settings > Apps > "Order & Chaos Online for PC".

## Linux

1. Install SDL2 if it is missing. On Ubuntu, Debian and Mint:
   ```sh
   sudo apt install libsdl2-2.0-0
   ```
2. Unpack `OaC-Setup-linux-x64.tar.gz` and start it:
   ```sh
   tar xzf OaC-Setup-linux-x64.tar.gz
   ./OaC-Setup
   ```
   It asks its questions in windows (zenity or kdialog) or, without those, in the terminal.
3. Choose the APK, the OBB and the folder, then **Play**. From then on, start the game from the applications menu.

**Update:** close the game, start the new `OaC-Setup` and choose **Update**. The APK and the OBB are not asked again.

**Remove:** start `uninstall` in the game's folder.

## Mac

1. Open `OaC-Mac.zip` and drag **Order and Chaos** to Applications.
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

**F12 shows all the keys and changes them**: click an action, or a place of the bar on the right, then press the new key.

| Default keys | Effect |
|---|---|
| Mouse click / drag / wheel | tap / swipe, as with a finger; drag turns the camera; the wheel moves it closer or farther, and over a window it scrolls the list under the mouse or turns the pages of the bag and of the shop. On the open map the wheel zooms the map: the icons of merchants, teleporters and others near you show when it is close, and only if the round map at the top right is open (its + button) |
| WASD, Space | move the hero (it closes the loot window), jump |
| Arrow keys | turn the camera, also while you walk |
| R | walk by itself, where the camera looks; R, W or S stops |
| C, I, L, K, O, H, P, Shift+F12 | character, bag, quests, spells, social, activities, team, options |
| M, G, U, J, Y, N, T | map, guild, dungeons, league, events, daily bonus, shop |
| Tab, Shift+Tab, X, E | nearest enemy (again: the next one farther away), next friend, no target, talk to or loot the target |
| 1-6 | the spells of the wheel |
| V, Shift+V | opens the bar on the right (drag spells and items there), turns its page |
| 7 8 9 0 - =, Shift+1 to Shift+=, F1-F10 | the 28 places of that bar, also while it is closed |
| Enter | chat: write at once, Enter sends |
| Esc | closes the window on top |
| F11 | full screen, and back to the window |

Where the game asks for text a box shows what you write: Enter confirms, Esc cancels, Tab shows the password.

### With a trackpad

Many systems switch the trackpad off while a key is held down, so that the palm does not move the pointer. The game cannot
change that: while you hold W the pointer may not move or click. There are three ways to turn while walking:

- hold W and turn with the **arrow keys**;
- press **R** once: the hero walks by itself with no key held, and the trackpad moves, clicks and drags as usual;
- allow the trackpad in the system's settings. Windows: Settings > Bluetooth & devices > Touchpad > Taps > touchpad
  sensitivity, "Most sensitive". Ubuntu: Settings > Mouse & Touchpad > Touchpad, "Disable Touchpad While Typing" off, where
  it is shown, or in a terminal
  `gsettings set org.gnome.desktop.peripherals.touchpad disable-while-typing false`.

## If something goes wrong

| Problem | What to do |
|---|---|
| "The server does not answer" | It may be closed for a moment: try again later. |
| "The server was not found" | Check the internet connection. |
| "This APK is of another version" / "This is not the OBB file of version 4.2.5" | Only version 4.2.5 works. If yours is that one, its download is not complete. |
| "Could not write..." while updating | Close the game and try again. |
| It does not start on Linux | Start `./oac` from a terminal in the game's folder and read what it prints. |

In the game, **Options > Gameloft Connect** has the quickest ways to say what does not work:

- **Report to GM**: write what happened (250 letters) and press Send. It goes to who runs the server, with your character's
  name and place. No other account is needed.
- **Customer Care**: opens a new issue on GitHub in your browser, with version and system already written. You need a GitHub account.
- **Forum** opens the list of the problems already known, **News** the latest changes.

If something does not work, please [open an issue](https://github.com/feulalorenzo/oac-pc-launcher/issues): it is how I
find out what to fix. Say which version and which system you have, what you were doing and what happened, and add the log:

- Windows: open a Command Prompt in the game's folder and run `set OAC_VERBOSE=1`, then `oac.exe`. The log is `oac.log`,
  in the same folder.
- Linux: `OAC_VERBOSE=1 ./oac 2> oac.log` in the game's folder.
- Mac: `~/Library/Logs/Order and Chaos.log`.

Issues are public. Read a log before you attach it: it can hold the name of your user folder, the server's address and
what you typed in the game, such as your account name. Do not attach game files, passwords or other personal data.

## Another server

The file `gamedata/server.txt` in the game's folder has the address of the server. To play on another one, write its
address or name there in place of the old one. An update writes the installer's own address again. On a Mac the
application rewrites that file at every start, so there you need an application made for that server (see
[HOSTING.md](HOSTING.md)).
