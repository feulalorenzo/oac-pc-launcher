"""Private Order & Chaos Online 4.2.5 server (Android client on the PC launcher).

Start:  python3 server.py
The launcher starts it by itself (server/ folder next to oac / oac.exe) and sends the game to it;
to use another server put a gamedata/hosts.txt (see hosts.txt.example).
"""
import asyncio
import os
import sys

# the portable Python for Windows (._pth) does not add the script's folder to sys.path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import web  # noqa: E402
import lobby  # noqa: E402
import gs  # noqa: E402
from common import log  # noqa: E402


async def main():
    servers = await web.start_web()
    servers.append(await lobby.start_lobby(lobby.LOBBY_PORT))
    servers.append(await gs.start_gs())
    log("server ready")
    await asyncio.gather(*(s.serve_forever() for s in servers))


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
