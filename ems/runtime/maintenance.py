"""Watch-only Core owns the decision to drain. No web, relay or host socket."""

import asyncio
import os
import signal
import socket
from pathlib import Path

SOCKET = "/tmp/ems-maintenance.sock"


async def listen(control, state, database: str, *, locked: bool):
    if not locked or os.getenv("EMS_CONTAINER_MANAGED") != "1":
        return None

    async def request(reader, writer):
        try:
            if await asyncio.wait_for(reader.readline(), 2) != b"drain-v1\n":
                return
            if (
                state._restart_requested
                or Path(database + ".restore").exists()
                or not control.idle_for_restart()[0]
            ):
                return
            control.mark_draining()
            state._restart_requested = True
            asyncio.get_running_loop().call_later(0.5, os.kill, os.getpid(), signal.SIGTERM)
            writer.write(b"accepted\n")
            await writer.drain()
        except (OSError, TimeoutError, ValueError):
            pass
        finally:
            writer.close()

    return await asyncio.start_unix_server(request, SOCKET, limit=64)


if __name__ == "__main__":
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(3)
        client.connect(SOCKET)
        client.sendall(b"drain-v1\n")
        if client.recv(32) != b"accepted\n":
            raise SystemExit(1)
