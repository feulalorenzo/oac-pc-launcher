Order & Chaos Online 4.2.5 for PC (Linux / Windows)
===================================================

A launcher that runs the original Android client (ARM64 libGame.so) on a PC:
ARM64 code is translated to x86-64 at run time (dynarmic) and Android itself
(libc, OpenGL ES, OpenSL ES audio, JNI/Java) is emulated on top of SDL2.

SETUP
1. Put these two game files in the "gamedata" folder:
     - the 4.2.5 APK (e.g. "Order and Chaos.apk")
     - the OBB: main.42321.com.gameloft.android.ANMP.GloftMMHM.obb
2. Run oac.exe (Windows) or ./oac (Linux, needs SDL2: libsdl2-2.0-0 or sdl2-compat).
libGame.so and the fonts are extracted from the APK on first start.

SERVER
Gameloft's servers no longer accept this client version, so the launcher starts
the bundled server in the "server" folder and sends the game there: nothing to
configure. It stops when the game closes. Windows: Python is included
(server\python). Linux: needs python3.
ACCOUNTS: type any name and password on the login screen and press Login; the
account is created on first login (server/data/accounts.json).
To use another server, copy gamedata/hosts.txt.example to gamedata/hosts.txt.

PLAYING ON A SERVER THAT IS ALWAYS ON
If gamedata/server.txt has the address of a server, the game goes there and starts
none of its own: accounts and characters are on that server, the same world for
everybody. Remove the file to play alone again (packages made for a server have no
server of their own). Setting one up: SERVER.txt in the "dist-files" folder of the
source code.

PLAYING WITH FRIENDS, ONE OF THEM HOSTING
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

CONTROLS
The mouse acts as a finger: click = tap, drag = swipe. WASD or the arrow keys move
the hero (the mouse stays free to turn the camera). The keyboard types into the
game's text fields (Enter confirms).

DEBUG (environment variables)
  OAC_VERBOSE=1      full log (Windows: oac.log next to oac.exe)
  OAC_DESKTOP_GL=1   force desktop OpenGL instead of OpenGL ES
  OAC_NETLOG=1       log network connections
Saves and settings are in gamedata/ (data/, sdcard/, prefs.txt).
