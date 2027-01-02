"""Watch-only Core owns the decision to drain. No web, relay or host socket."""

import asyncio
import os
import signal
import socket
import sqlite3
from contextlib import closing
from pathlib import Path

SOCKET = "/tmp/ems-maintenance.sock"


def mini_is_watching(database: str) -> bool:
    """A settings change may have armed the next boot while this one still watches."""
    try:
        uri = Path(database).resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=0.1)) as db:
            status = dict(
                db.execute(
                    "SELECT key,value FROM settings "
                    "WHERE key IN ('control.dry_run','control.operational')"
                )
            )
            return status == {"control.dry_run": "true", "control.operational": "false"}
    except (OSError, sqlite3.Error):
        return False


async def listen(control, state, database: str, *, locked: bool):
    if not locked or os.getenv("EMS_CONTAINER_MANAGED") != "1":
        return None

    async def request(reader, writer):
        try:
            if await asyncio.wait_for(reader.readline(), 2) != b"drain-v1\n":
                return
            if os.getenv("EMS_MINI_HANDOVER") == "1" and not await asyncio.to_thread(
                mini_is_watching, database
            ):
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
