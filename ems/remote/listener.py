"""The remote listener: a second uvicorn server on 127.0.0.1 for :class:`RemoteGate`.

Started from the app's lifespan so it runs however EMS is launched. It binds its own socket
first, so a port in use is logged and skipped instead of stopping EMS (fail-safe: remote access
is optional, local control is not). It never installs signal handlers: the LAN server owns
shutdown and stops this one from the lifespan.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import socket

import uvicorn

log = logging.getLogger("ems.remote")

HOST = "127.0.0.1"
DEFAULT_PORT = 8081


class _Server(uvicorn.Server):
    @contextlib.contextmanager
    def capture_signals(self):  # the main server handles signals
        yield


class RemoteListener:
    def __init__(self, app, port: int = DEFAULT_PORT):
        self.app = app
        self.port = port
        self._server: _Server | None = None
        self._task: asyncio.Task | None = None
        self.bound_port: int | None = None

    def start(self) -> bool:
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((HOST, self.port))
            self.bound_port = sock.getsockname()[1]
        except OSError as exc:
            log.error("remote listener not started: %s:%s unavailable (%s)",
                        HOST, self.port, exc)
            return False
        config = uvicorn.Config(
            self.app, lifespan="off", access_log=False, proxy_headers=False,
            server_header=False, log_config=None, timeout_keep_alive=30, ws="none",
            limit_concurrency=64, timeout_graceful_shutdown=5,
        )
        self._server = _Server(config)

        async def run() -> None:
            try:
                await self._server.serve(sockets=[sock])
            except (Exception, SystemExit):
                log.exception("remote listener stopped")
            finally:
                sock.close()

        self._task = asyncio.create_task(run(), name="ems-remote-listener")
        log.info("remote listener on %s:%s", HOST, self.bound_port)
        return True

    async def stop(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
        if self._task is not None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._task, 10)
