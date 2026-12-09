"""``ems-relay container``: the image's main process.

Runs the relay app in-process and supervises three children:

- **nginx** (SNI router on :8443), started first with a map that holds only the relay's name;
- **Caddy** (TLS for ``relay.<domain>`` on :8444, certificate via TLS-ALPN-01);
- **frps** (tunnels, :7000), started once Caddy has a certificate for the relay name — frpc
  verifies that certificate — and restarted when the certificate is renewed.

A child that exits is restarted with backoff. If the relay app or a supervisor task stops
unexpectedly, the container exits non-zero and the host (Podman/systemd) restarts it.

nginx's access log arrives on a unix datagram socket and is printed here: opening /dev/stdout
fails when stdout is a socket (journald log driver).
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import logging
import os
import signal
import socket
import sys
import urllib.parse
import urllib.request
from pathlib import Path

from .config import ConfigError, RelayConfig
from .nginx_map import render

log = logging.getLogger("ems_relay.container")

ETC = Path(os.environ.get("RELAY_ETC", "/etc/ems-relay"))
RUN = Path(os.environ.get("RELAY_RUN", "/run/ems-relay"))
NGINX = ["nginx", "-e", "stderr", "-c", str(ETC / "nginx.conf")]
LOG_SOCKET = RUN / "log.sock"
CERT_POLL_S = 60
LE_PRODUCTION = "https://acme-v02.api.letsencrypt.org/directory"
# Only these reach nginx, Caddy and frps; relay secrets stay in this process.
CHILD_ENV = ("PATH", "HOME", "XDG_DATA_HOME", "XDG_CONFIG_HOME", "TZ", "LANG",
             "RELAY_HOSTNAME", "RELAY_TLS_MODE", "RELAY_ACME_EMAIL", "RELAY_ACME_CA")


def _issuer_dir() -> str:
    """Caddy's storage folder for the configured issuer (certmagic's issuer key)."""
    if os.environ.get("RELAY_TLS_MODE", "acme") == "internal":
        return "local"
    url = urllib.parse.urlsplit(os.environ.get("RELAY_ACME_CA") or LE_PRODUCTION)
    return (url.netloc + url.path).replace("/", "-").strip("-")


def caddy_cert(hostname: str) -> tuple[Path, Path] | None:
    """The certificate Caddy keeps for ``hostname`` from the *configured* issuer, if it exists
    and has not expired. Certificates left by another issuer (e.g. staging) are ignored."""
    base = Path(os.environ.get("XDG_DATA_HOME", "/data")) / "caddy" / "certificates"
    crt = base / _issuer_dir() / hostname / f"{hostname}.crt"
    key = crt.with_suffix(".key")
    if not (crt.exists() and key.exists()):
        return None
    try:
        from cryptography import x509

        cert = x509.load_pem_x509_certificate(crt.read_bytes())
        if cert.not_valid_after_utc <= dt.datetime.now(dt.UTC):
            return None
    except (OSError, ValueError):
        return None
    return crt, key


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


def _token_file(cfg: RelayConfig) -> Path:
    given = os.environ.get("RELAY_FRP_TOKEN_FILE")
    if given:
        return Path(given)
    path = RUN / "frp.token"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(cfg.frp_token)
    return path


def _render_frps(cfg: RelayConfig, cert: Path, key: Path, token: Path) -> Path:
    text = (ETC / "frps.toml.tmpl").read_text(encoding="utf-8").format(
        mini_zone=cfg.mini_zone, token_file=token, cert_file=cert, key_file=key,
        plugin_port=cfg.plugin_bind[1],
    )
    out = RUN / "frps.toml"
    out.write_text(text, encoding="utf-8")
    return out


def _stamp(found: tuple[Path, Path]) -> tuple[float, float]:
    return found[0].stat().st_mtime, found[1].stat().st_mtime


async def _frps(cfg: RelayConfig, token: Path, children: list[Child]) -> None:
    """Start frps once the relay certificate exists; restart it when the certificate changes.

    A changed certificate must look the same on two polls before frps restarts, so it never
    starts between Caddy writing the new .crt and the new .key.
    """
    found = caddy_cert(cfg.relay_hostname)
    while found is None:
        log.info("waiting for the relay certificate before starting frps")
        await asyncio.sleep(5)
        found = caddy_cert(cfg.relay_hostname)
    child = Child("frps", ["frps", "-c", str(_render_frps(cfg, *found, token))])
    children.append(child)
    task = asyncio.create_task(child.run())
    current = (found, _stamp(found))
    pending: tuple | None = None
    while not task.done():
        await asyncio.sleep(CERT_POLL_S)
        try:
            now = caddy_cert(cfg.relay_hostname)
            if now is None:
                continue
            seen = (now, _stamp(now))
            if seen == current:
                pending = None
            elif seen != pending:
                pending = seen  # changed: confirm on the next poll
            else:
                log.info("relay certificate renewed; restarting frps (Minis reconnect)")
                _render_frps(cfg, *now, token)
                current, pending = seen, None
                await child.restart()
        except OSError as exc:
            log.warning("certificate check failed", extra={"error": str(exc)})
    raise RuntimeError("frps supervisor ended")


async def run_container(cfg: RelayConfig) -> int:
    from .cli import serve

    if os.environ.get("RELAY_TLS_MODE", "acme") == "acme" and not os.environ.get(
            "RELAY_ACME_EMAIL"):
        raise ConfigError("RELAY_ACME_EMAIL is required with RELAY_TLS_MODE=acme")
    (RUN / "xdg").mkdir(parents=True, exist_ok=True)
    log_relay = await _start_log_relay()
    if cfg.nginx_map_path is not None:
        cfg.nginx_map_path.write_text(render(cfg.relay_hostname, []), encoding="utf-8")
    token = _token_file(cfg)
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
    tasks.append(asyncio.create_task(_frps(cfg, token, children)))
    watch(tasks[-1], "frps-supervisor")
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
    """Container health: the app answers, nginx and Caddy listen, and frps listens once a
    certificate exists (so a first issuance or a Let's Encrypt outage does not fail it)."""
    try:
        host, port = cfg.public_bind
        with urllib.request.urlopen(f"http://{host}:{port}/health", timeout=3) as r:  # noqa: S310
            if r.status != 200:
                return 1
        ports = [8443, 8444]
        if caddy_cert(cfg.relay_hostname) is not None:
            ports.append(7000)
        for p in ports:
            with socket.create_connection(("127.0.0.1", p), timeout=3):
                pass
    except OSError as exc:
        print(f"unhealthy: {exc}", file=sys.stderr)
        return 1
    return 0
