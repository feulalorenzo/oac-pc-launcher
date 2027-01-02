"""Private Order & Chaos Online 4.2.5 server (Android client on the PC launcher).

Start:  python3 server.py
The launcher starts it by itself (server/ folder next to oac / oac.exe) and sends the game to it;
to use another server put a gamedata/hosts.txt (see hosts.txt.example).
"""
import asyncio
import os
import signal
import sys

# the portable Python for Windows (._pth) does not add the script's folder to sys.path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import chat  # noqa: E402
import web  # noqa: E402
import lobby  # noqa: E402
import gs  # noqa: E402
import savefile  # noqa: E402
import visits  # noqa: E402
from common import log  # noqa: E402


async def main():
    for f in savefile.FILES:        # a damaged file stops the server here, not in the middle of a game
        f.data
    servers = await web.start_web()
    servers.append(await lobby.start_lobby(lobby.LOBBY_PORT))
    servers.append(await gs.start_gs())
    log("server ready")
    visits.announce()
    work = asyncio.gather(savefile.run(), *(s.serve_forever() for s in servers))
    if sys.platform != "win32":
        for sig in (signal.SIGTERM, signal.SIGINT):
            asyncio.get_running_loop().add_signal_handler(sig, work.cancel)
    try:
        await work
    except asyncio.CancelledError:
        pass
    finally:
        log("server closing")
        for s in list(chat.ONLINE.values()):        # positions, fights, trades
            try:
                gs.leave_world(s)
            except Exception as e:  # noqa: BLE001
                log(f"closing: {e!r}")
        savefile.flush()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
