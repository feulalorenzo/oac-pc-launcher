Order & Chaos Online 4.2.5 for PC (Linux / Windows)
===================================================

A launcher that runs the original Android client (ARM64 libGame.so) on a PC:
ARM64 code is translated to x86-64 at run time (dynarmic) and Android itself
(libc, OpenGL ES, OpenSL ES audio, JNI/Java) is emulated on top of SDL2.

Unofficial project, not made or approved by Gameloft. It uses your own copy of the game.
Source code, license (GPL 3.0) and guides:
  https://github.com/feulalorenzo/oac-pc-launcher

PLAY
Start the game from its shortcut (Windows: desktop or Start menu; Linux:
applications menu), or run oac.exe (Windows) or ./oac (Linux, needs SDL2:
libsdl2-2.0-0 or sdl2-compat) in this folder. This folder has all that the game
needs: the installer, the APK and the OBB can be deleted.

ACCOUNTS
Type any name and password on the login screen and press Login: the account is
created on first login.

UPDATE
Run the new installer and choose this same folder: the APK and the OBB are not
needed again, and the settings stay.

REMOVE
Windows: Settings > Apps, or uninstall.exe in this folder. Linux: ./uninstall in
this folder. Accounts and characters on an online server are not touched.

SERVER
Gameloft's servers no longer accept this client version. If gamedata/server.txt
has the address of a server, the game goes there: the same world for everybody.
Without that file the launcher starts the bundled server in the "server" folder,
when there is one, and stops it when the game closes (Windows: Python is included;
Linux: needs python3). Its accounts are in server/data/accounts.json.
To use another server, copy gamedata/hosts.txt.example to gamedata/hosts.txt.

PLAYING WITH FRIENDS, ONE OF THEM HOSTING (only with the bundled server)
One person hosts the server; the others connect to that PC.
  - Host: create the file server/listen.txt with the address of your PC on the
    network you share (for example the VPN one), or 0.0.0.0 to accept connections
    from any network. Without this file the server only answers its own PC. The
    host's game must stay open: the server closes with it.
  - The others: copy gamedata/hosts.txt.example to gamedata/hosts.txt, remove the #
    from the last four lines and write the host's address in place of 127.0.0.1.
  - Ports used (TCP): 8080, 8443, 9001, 9002, 20001.
  - Over the internet a VPN between friends is the better choice: part of the game's
    traffic is not encrypted and anyone who reaches the server can create an account.

SOMETHING DOES NOT WORK?
In the game: Options > Gameloft Connect.
  Report to GM       write what happened (250 letters): it goes to who runs the server
  Customer Care      opens a new issue on GitHub, version and system already written
  Forum / News       the known problems / the latest changes, on GitHub

CONTROLS
Press F12 in the game to see all the keys and change them: click an action, or a
place of the bar on the right, then press the new key (saved in gamedata/keys.txt).
  WASD  move         Arrows  turn the camera             Space  jump
  R  walk by itself, no key held (R, W or S stops): with a trackpad that does
     not work while a key is down, turn with the arrows or walk with R
  C character   I bag   L quests   K spells   O social   H activities
  P team   Shift+F12 options   M map   G guild   U dungeons   J league
  Y events   N daily bonus   T shop   Enter chat   Esc closes the window on top
  F11 full screen, and back to the window
  Tab next enemy   Shift+Tab next friend   X no target   E talk / loot
  1-6                the spells of the wheel
  V                  opens the bar on the right: drag spells and items there
  7 8 9 0 - =  Shift+1 ... Shift+=  F1-F10      the 28 places of that bar
  Shift+V            other page of the bar
The mouse acts as a finger: click = tap, drag = swipe; the wheel moves the camera
closer and farther, zooms the map while it is open and scrolls the lists of the
windows. Where the game asks for text a box shows what you write:
Enter confirms, Esc cancels, Tab shows the password.

DEBUG (environment variables)
  OAC_VERBOSE=1      full log (Windows: oac.log next to oac.exe)
  OAC_DESKTOP_GL=1   force desktop OpenGL instead of OpenGL ES
  OAC_NETLOG=1       log network connections
Settings are in gamedata/ (data/, sdcard/, prefs.txt).

LICENSES
The launcher is under the GNU General Public License 3.0. It contains dynarmic (0BSD), SDL2 on Windows
(zlib license), parts of Boost (BSL 1.0) and miniz (MIT):
  Copyright 2013-2014 RAD Game Tools and Valve Software
  Copyright 2010-2014 Rich Geldreich and Tenacious Software LLC. All Rights Reserved.
  Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated
  documentation files (the "Software"), to deal in the Software without restriction, including without
  limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the
  Software, and to permit persons to whom the Software is furnished to do so, subject to the following
  conditions: The above copyright notice and this permission notice shall be included in all copies or
  substantial portions of the Software. THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS
  OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE
  AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR
  OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION
  WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
