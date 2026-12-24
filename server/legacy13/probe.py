"""Probe port: logs everything the client sends (recognises TLS and decrypts it)."""
import asyncio

from common import hexdump, log


async def _handle(reader, writer, name):
    peer = writer.get_extra_info("peername")
    first = await reader.read(1)
    if not first:
        writer.close()
        return
    if first == b"\x16":
        # TLS ClientHello: for now it is only reported.
        rest = first + await reader.read(4096)
        log(f"PROBE {name} {peer}: the client speaks TLS\n{hexdump(rest[:128])}")
        writer.close()
        return
    data = first
    log(f"PROBE {name} {peer}: plain connection")
    try:
        while True:
            log(f"PROBE {name} data ({len(data)}B)\n{hexdump(data[:1024])}")
            data = await asyncio.wait_for(reader.read(65536), 60)
            if not data:
                break
    except Exception as e:  # noqa: BLE001
        log(f"PROBE {name} end: {e!r}")
    writer.close()


async def start_probe(port, name):
    srv = await asyncio.start_server(lambda r, w: _handle(r, w, name), "127.0.0.1", port)
    log(f"probe {name} listening on :{port}")
    return srv
