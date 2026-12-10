"""``ems-relay container``: the image's main process.

Runs the relay app in-process (public API, tunnel WebSockets, SNI listener) and supervises two
children:

- **nginx** (SNI router on :8443) with a fixed map: the relay's name → Caddy, the Mini zone → the
  app's SNI listener, anything else dropped;
- **Caddy** (TLS for ``relay.<domain>`` on :8444, certificate via TLS-ALPN-01).

A child that exits is restarted with backoff. If the relay app or a supervisor task stops
unexpectedly, the container exits non-zero and the host (Podman/systemd) restarts it.

nginx's access log arrives on a unix datagram socket and is printed here: opening /dev/stdout
fails when stdout is a socket (journald log driver).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
import socket
import sys
import urllib.request
from pathlib import Path

from .config import ConfigError, RelayConfig
from .nginx_map import render

log = logging.getLogger("ems_relay.container")

ETC = Path(os.environ.get("RELAY_ETC", "/etc/ems-relay"))
RUN = Path(os.environ.get("RELAY_RUN", "/run/ems-relay"))
NGINX = ["nginx", "-e", "stderr", "-c", str(ETC / "nginx.conf")]
LOG_SOCKET = RUN / "log.sock"
# Only these reach nginx and Caddy; the relay's settings stay in this process.
CHILD_ENV = ("PATH", "HOME", "XDG_DATA_HOME", "XDG_CONFIG_HOME", "TZ", "LANG",
             "RELAY_HOSTNAME", "RELAY_TLS_MODE", "RELAY_ACME_EMAIL", "RELAY_ACME_CA")


def _child_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k in CHILD_ENV}


class Child:
    def __init__(self, name: str, argv: list[str]):
        self.name = name
        self.argv = argv
        self.proc: asyncio.subprocess.Process | None = None
        self._stop = False
        self._planned = False

    async def run(self) -> None:
        delay = 1.0
        while not self._stop:
            log.info("starting", extra={"child": self.name})
            try:
                self.proc = await asyncio.create_subprocess_exec(*self.argv, env=_child_env())
            except OSError as exc:
                log.error("cannot start", extra={"child": self.name, "error": str(exc)})
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30.0)
                continue
            started = asyncio.get_running_loop().time()
            rc = await self.proc.wait()
            if self._stop:
                return
            if self._planned:
                self._planned = False
                delay = 1.0
                continue
            if asyncio.get_running_loop().time() - started > 60:
                delay = 1.0
            log.error("exited; restarting", extra={"child": self.name, "rc": rc,
                                                    "delay_s": delay})
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30.0)

    async def restart(self) -> None:
        if self.proc and self.proc.returncode is None:
            self._planned = True
            self.proc.terminate()  # run() starts it again

    async def stop(self) -> None:
        self._stop = True
        if self.proc and self.proc.returncode is None:
            self.proc.terminate()
            try:
                await asyncio.wait_for(self.proc.wait(), 5)
            except TimeoutError:
                self.proc.kill()


class _LogRelay(asyncio.DatagramProtocol):
    """nginx access log (syslog over a unix datagram socket) → our stdout, one line each."""

    def datagram_received(self, data: bytes, addr) -> None:
        text = data.decode("utf-8", "replace")
        # Strip the syslog header "<pri>timestamp tag: ".
        if text.startswith("<") and ": " in text:
            text = text.split(": ", 1)[1]
        sys.stdout.write(text.rstrip("\n") + "\n")
        sys.stdout.flush()


async def _start_log_relay() -> asyncio.DatagramTransport:
    with contextlib.suppress(FileNotFoundError):
        LOG_SOCKET.unlink()
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    sock.bind(str(LOG_SOCKET))
    transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
        _LogRelay, sock=sock)
    return transport


async def run_container(cfg: RelayConfig) -> int:
    from .cli import serve

    if os.environ.get("RELAY_TLS_MODE", "acme") == "acme" and not os.environ.get(
            "RELAY_ACME_EMAIL"):
        raise ConfigError("RELAY_ACME_EMAIL is required with RELAY_TLS_MODE=acme")
    (RUN / "xdg").mkdir(parents=True, exist_ok=True)
    log_relay = await _start_log_relay()
    if cfg.nginx_map_path is not None:
        cfg.nginx_map_path.write_text(render(cfg.relay_hostname, cfg.mini_zone),
                                      encoding="utf-8")
    children = [
        Child("nginx", [*NGINX, "-g", "daemon off;"]),
        Child("caddy", ["caddy", "run", "--config", str(ETC / "Caddyfile"),
                        "--adapter", "caddyfile"]),
    ]

    stop = asyncio.Event()
    failed: list[str] = []

    def watch(task: asyncio.Task, name: str) -> None:
        def done(t: asyncio.Task) -> None:
            if stop.is_set() or t.cancelled():
                return
            failed.append(name)
            log.error("supervised task ended; stopping the container",
                      extra={"task": name, "error": repr(t.exception())})
            stop.set()

        task.add_done_callback(done)

    tasks = [asyncio.create_task(c.run()) for c in children]
    for t, c in zip(tasks, children, strict=True):
        watch(t, c.name)
    tasks.append(asyncio.create_task(serve(cfg)))
    watch(tasks[-1], "relay-app")

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    await stop.wait()
    stopping = list(children)
    stop.set()
    await asyncio.gather(*(c.stop() for c in stopping), return_exceptions=True)
    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    log_relay.close()
    return 1 if failed else 0


def healthcheck(cfg: RelayConfig) -> int:
    """Container health: the API and the tunnel answer /health, and nginx, Caddy and the SNI
    listener accept connections."""
    try:
        # The API and the tunnel's WebSocket server both answer /health on loopback (a bare
        # connect to the WebSocket port would log a failed handshake every 30 s).
        for host, port in (cfg.public_bind, cfg.tunnel_bind):
            url = f"http://{host}:{port}/health"
            with urllib.request.urlopen(url, timeout=3) as r:  # noqa: S310
                if r.status != 200:
                    return 1
        for h, p in (("127.0.0.1", 8443), ("127.0.0.1", 8444), cfg.sni_bind):
            with socket.create_connection((h, p), timeout=3):
                pass
    except OSError as exc:
        print(f"unhealthy: {exc}", file=sys.stderr)
        return 1
    return 0
