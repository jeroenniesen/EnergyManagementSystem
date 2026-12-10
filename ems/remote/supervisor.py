"""Runs Caddy and the relay tunnel for remote access and keeps them up (#501).

- **Caddy** terminates TLS for ``<mini-id>.<zone>`` on 127.0.0.1 (``CADDY_PORT``), gets and renews
  the certificate itself via ACME TLS-ALPN-01 through the relay's SNI passthrough, always for the
  Mini's own long-lived TLS key (pre-seeded into Caddy's storage, ``reuse_private_keys``), and
  forwards to the EMS remote listener. It is the only downloaded binary.
- **The tunnel** (``tunnel.py``, ADR ``docs/adr/2026-12-10-own-tunnel.md``) runs in-process, in its
  own thread with its own event loop, so a busy or failing tunnel can never delay the control loop
  or the web UI. It dials out to the relay over wss with a fresh Ed25519-signed login per
  connection and splices each client connection to Caddy. The relay answers a revoked Mini with a
  definite ``403 revoked``; the client then rechecks every 6 h and keeps its keys.

Nothing here can affect local control: every failure is logged into ``status`` and retried with
backoff.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import json
import logging
import os
import signal
import threading
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import binaries as bins
from .relay_client import LE_ROOTS, tls_context
from .state import Enrolment, RemoteState
from .tunnel import TunnelClient

log = logging.getLogger("ems.remote")

CADDY_PORT = int(os.environ.get("EMS_REMOTE_CADDY_PORT", "18444"))
LE_PRODUCTION = "https://acme-v02.api.letsencrypt.org/directory"
MAX_BACKOFF_S = 300.0
TUNNEL_CHECK_S = 5.0  # how often the supervisor checks that the tunnel thread still runs


def issuer_dir(acme_ca: str) -> str:
    from urllib.parse import urlsplit

    u = urlsplit(acme_ca)
    return (u.netloc + u.path).replace("/", "-").strip("-")


def render_caddyfile(*, hostname: str, caddy_port: int, remote_port: int, storage: Path,
                     acme_ca: str) -> str:
    if any(c in str(storage) for c in '"\\\n'):
        raise ValueError("unsupported character in the data directory path")
    return f"""{{
\tadmin off
\tpersist_config off
\tskip_install_trust
\tauto_https disable_redirects
\thttps_port {caddy_port}
\thttp_port {caddy_port + 1}
\tstorage file_system "{storage}"
\tlog {{
\t\toutput stderr
\t\tformat json
\t\tlevel WARN
\t}}
}}

{hostname}:{caddy_port} {{
\tbind 127.0.0.1
\ttls {{
\t\tissuer acme {{
\t\t\tdir {acme_ca}
\t\t\tdisable_http_challenge
\t\t}}
\t\treuse_private_keys
\t}}
\theader -Server
\treverse_proxy 127.0.0.1:{remote_port}
}}
"""


def _write(path: Path, text: str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)


class TunnelThread:
    """Runs a tunnel client (anything with ``async run()``) in its own thread and event loop."""

    def __init__(self, client) -> None:
        self.client = client
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task | None = None
        self._lock = threading.Lock()  # orders stop() against the thread creating its task
        self._stopping = False
        self._thread = threading.Thread(target=self._main, name="ems-remote-tunnel", daemon=True)
        self.error: BaseException | None = None

    def start(self) -> None:
        """Start the thread; never waits for it (the caller is the main event loop)."""
        self._thread.start()

    def _main(self) -> None:
        loop = asyncio.new_event_loop()
        try:
            with self._lock:
                if self._stopping:
                    return
                self._loop = loop
                self._task = loop.create_task(self.client.run())
            loop.run_until_complete(self._task)
        except asyncio.CancelledError:
            pass
        except BaseException as exc:  # noqa: BLE001 - reported through alive()/error
            self.error = exc
            log.exception("remote access: tunnel thread stopped")
        finally:
            with contextlib.suppress(Exception):
                loop.run_until_complete(loop.shutdown_asyncgens())
            loop.close()

    def alive(self) -> bool:
        return self._thread.is_alive()

    async def stop(self, timeout: float = 10.0) -> None:
        with self._lock:
            self._stopping = True
            loop, task = self._loop, self._task
        if loop is not None and task is not None:
            with contextlib.suppress(RuntimeError):  # loop closed in the meantime
                loop.call_soon_threadsafe(task.cancel)
        if self._thread.ident is not None:
            await asyncio.to_thread(self._thread.join, timeout)
        if self._thread.is_alive():
            log.warning("remote access: the tunnel thread did not stop within %.0f s", timeout)


class RemoteSupervisor:
    def __init__(self, *, data_dir: str | Path, state: RemoteState, remote_port: int,
                 binaries: bins.Binaries | None = None,
                 tunnel_factory: Callable[[Enrolment, Callable[[str, str], None]], Any]
                 | None = None,
                 acme_ca: str | None = None, caddy_port: int = CADDY_PORT,
                 ca_file: Path | None = None, clock: Callable[[], float] = time.time,
                 min_backoff_s: float = 2.0, term_grace_s: float = 5.0,
                 tunnel_check_s: float = TUNNEL_CHECK_S):
        self.root = Path(data_dir) / "remote"
        self.state = state
        self.remote_port = remote_port
        self.binaries = binaries or bins.Binaries(data_dir)
        self._make_tunnel = tunnel_factory or self._default_tunnel
        self.acme_ca = acme_ca or os.environ.get("EMS_REMOTE_ACME_CA") or LE_PRODUCTION
        self.caddy_port = caddy_port
        self.ca_file = ca_file or LE_ROOTS
        self._clock = clock
        self.min_backoff_s = min_backoff_s
        self.term_grace_s = term_grace_s
        self.tunnel_check_s = tunnel_check_s
        self.tunnel: TunnelThread | None = None
        self._stop = asyncio.Event()
        self._procs: dict[str, asyncio.subprocess.Process] = {}
        self._tasks: list[asyncio.Task] = []
        self.status: dict[str, Any] = {"state": "starting", "detail": None, "since": None,
                                       "connected_since": None, "caddy_error": None}
        self.caddy_log: deque[str] = deque(maxlen=50)

    # status ---------------------------------------------------------------------------------

    def _set(self, state: str, detail: str | None = None) -> None:
        if state != self.status["state"] or detail != self.status["detail"]:
            log.info("remote access: %s%s", state, f" ({detail})" if detail else "")
        self.status.update(state=state, detail=detail,
                           since=dt.datetime.now(dt.UTC).isoformat(timespec="seconds"))
        self.status["connected_since"] = self.status["since"] if state == "connected" else None

    def cert_path(self, hostname: str) -> Path:
        return (self.root / "caddy" / "certificates" / issuer_dir(self.acme_ca) / hostname
                / f"{hostname}.crt")

    def certificate(self, hostname: str) -> dict[str, Any] | None:
        from cryptography import x509

        try:
            cert = x509.load_pem_x509_certificate(self.cert_path(hostname).read_bytes())
        except (OSError, ValueError):
            return None
        from .state import spki_sha256_public

        return {"not_after": cert.not_valid_after_utc.isoformat(timespec="seconds"),
                "issuer": cert.issuer.rfc4514_string(),
                "spki_sha256": spki_sha256_public(cert.public_key())}

    # lifecycle ------------------------------------------------------------------------------

    def _pidfile(self, name: str) -> Path:
        return self.root / f"{name}.pid"

    def _reap_stale(self) -> None:
        """Stop a Caddy left running by an EMS that did not shut down cleanly (it would hold the
        port), and an frpc left by the version before our own tunnel. Only a process whose
        command line is our own binary. Blocking (``ps``, waits up to 3 s per process): run it in
        a thread."""
        for name in ("frpc", "caddy"):
            pidfile = self._pidfile(name)
            try:
                pid = int(pidfile.read_text().strip())
            except (OSError, ValueError):
                continue
            pidfile.unlink(missing_ok=True)
            if _is_ours(pid, self.root / "bin"):
                log.warning("remote access: stopping a leftover %s (pid %s)", name, pid)
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.kill(pid, signal.SIGTERM)
                    for _ in range(30):
                        time.sleep(0.1)
                        os.kill(pid, 0)  # raises ProcessLookupError once it is gone
        # Then the frp version's files: config (it held a relay token) and binary.
        with contextlib.suppress(OSError):
            (self.root / "frpc.toml").unlink(missing_ok=True)
            for old in (self.root / "bin").glob("frpc-*"):
                old.unlink(missing_ok=True)

    def _track(self, name: str, p: asyncio.subprocess.Process) -> None:
        self._procs[name] = p
        _write(self._pidfile(name), str(p.pid))

    def alive(self) -> bool:
        return bool(self._tasks) and not self._tasks[0].done()

    def start(self) -> None:
        self._stop.clear()
        self._tasks = [asyncio.create_task(self._run(), name="ems-remote-supervisor")]

    async def stop(self) -> None:
        self._stop.set()
        if self.tunnel is not None:
            await self.tunnel.stop()
            self.tunnel = None
        # Tasks first, so none of them starts a process while we stop the others.
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t
        self._tasks = []
        for name in list(self._procs):
            await self._end(name)
        self._set("off")

    async def _end(self, name: str) -> None:
        """Terminate a child, kill it after the grace period; never leaves it running.

        The child stays tracked until it is gone: if this is cancelled half-way (``stop()``
        cancels the loop that called it), ``stop()`` still finds it and ends it.
        """
        p = self._procs.get(name)
        if p is not None and p.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                p.terminate()
            try:
                await asyncio.wait_for(p.wait(), self.term_grace_s)
            except TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    p.kill()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(p.wait(), 5)
        if self._procs.get(name) is p:
            self._procs.pop(name)
        self._pidfile(name).unlink(missing_ok=True)

    async def _sleep(self, seconds: float) -> bool:
        """Sleep unless stopped; True when stopping."""
        try:
            await asyncio.wait_for(self._stop.wait(), seconds)
            return True
        except TimeoutError:
            return False

    async def _run(self) -> None:
        try:
            await self._run_inner()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - never silent, never affects local control
            log.exception("remote access supervisor stopped")
            self._set("error", f"internal error: {type(exc).__name__}")
            await self._stop_caddy()

    async def _stop_caddy(self) -> None:
        for t in self._tasks[1:]:
            t.cancel()
        await self._end("caddy")

    async def _run_inner(self) -> None:
        await asyncio.to_thread(self._reap_stale)
        delay = 30.0
        while not self._stop.is_set():
            try:
                arts = bins.artifacts()
                caddy = await asyncio.to_thread(self.binaries.ensure, arts["caddy"])
                break
            except bins.UnsupportedPlatform as exc:
                self._set("error", f"unsupported platform {exc}")
                return
            except Exception as exc:  # noqa: BLE001 - network, checksum: retry later
                self._set("error", f"download failed: {type(exc).__name__}")
                if await self._sleep(delay):
                    return
                delay = min(delay * 2, 3600)
        e = self.state.load()
        if e is None:
            self._set("error", "not enrolled")
            return
        self._prepare_caddy(e)
        self._tasks.append(asyncio.create_task(self._keep_caddy(caddy, e), name="ems-caddy"))
        await self._keep_tunnel(e)

    # caddy ----------------------------------------------------------------------------------

    def _prepare_caddy(self, e: Enrolment) -> Path:
        storage = self.root / "caddy"
        # Pre-seed the Mini's own TLS key so every certificate is issued for it (pinned SPKI).
        key_dst = storage / "certificates" / issuer_dir(self.acme_ca) / e.hostname / \
            f"{e.hostname}.key"
        if not key_dst.exists():
            _write(key_dst, self.state.tls_key_path().read_text())
        conf = self.root / "Caddyfile"
        _write(conf, render_caddyfile(hostname=e.hostname, caddy_port=self.caddy_port,
                                      remote_port=self.remote_port, storage=storage,
                                      acme_ca=self.acme_ca))
        return conf

    def _env(self) -> dict[str, str]:
        home = str(self.root / "home")
        Path(home).mkdir(parents=True, exist_ok=True)
        return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": home,
                "XDG_DATA_HOME": str(self.root / "xdg-data"),
                "XDG_CONFIG_HOME": str(self.root / "xdg-config")}

    async def _keep_caddy(self, binary: Path, e: Enrolment) -> None:
        delay = self.min_backoff_s
        while not self._stop.is_set():
            started = self._clock()
            try:
                p = await asyncio.create_subprocess_exec(
                    str(binary), "run", "--config", str(self.root / "Caddyfile"),
                    "--adapter", "caddyfile", env=self._env(),
                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
            except OSError as exc:
                self._set("error", f"caddy: {exc}")
                if await self._sleep(delay):
                    return
                delay = min(delay * 2, MAX_BACKOFF_S)
                continue
            self._track("caddy", p)
            last = ""
            assert p.stderr is not None
            async for raw in p.stderr:
                last = raw.decode("utf-8", "replace").strip()[-500:]
                self.caddy_log.append(last)
                self.status["caddy_error"] = _caddy_error(last) or self.status["caddy_error"]
            rc = await p.wait()
            if self._stop.is_set():
                return
            log.warning("caddy exited (rc %s): %s", rc, last)
            if self._clock() - started > 60:
                delay = self.min_backoff_s
            if await self._sleep(delay):
                return
            delay = min(delay * 2, MAX_BACKOFF_S)

    # tunnel ---------------------------------------------------------------------------------

    def _default_tunnel(self, e: Enrolment, on_state: Callable[[str, str], None]) -> TunnelClient:
        return TunnelClient(url=f"wss://{e.relay_hostname}", mini_id=e.mini_id,
                            key=self.state.relay_key(), target=("127.0.0.1", self.caddy_port),
                            ssl_context=tls_context(self.ca_file), on_state=on_state)

    async def _keep_tunnel(self, e: Enrolment) -> None:
        """Run the tunnel thread; start it again (with backoff) if it ever dies."""
        loop = asyncio.get_running_loop()

        def report(state: str, detail: str | None) -> None:
            if not self._stop.is_set():  # a late report must not overwrite "off"
                self._set(state, detail)

        def on_state(state: str, detail: str) -> None:  # called in the tunnel thread
            with contextlib.suppress(RuntimeError):  # our loop is closing
                loop.call_soon_threadsafe(report, state, _clean(detail))

        delay = self.min_backoff_s
        while not self._stop.is_set():
            self._set("connecting")
            started = self._clock()
            try:
                self.tunnel = TunnelThread(self._make_tunnel(e, on_state))
                self.tunnel.start()
            except Exception as exc:  # noqa: BLE001 - key unreadable, no thread: retry later
                log.warning("remote access: tunnel did not start (%s)", type(exc).__name__)
                self.tunnel, err = None, exc
            else:
                while self.tunnel.alive():
                    if await self._sleep(self.tunnel_check_s):
                        return
                err = self.tunnel.error
            self._set("error", f"tunnel stopped: {type(err).__name__ if err else 'ended'}")
            if self._clock() - started > 60:
                delay = self.min_backoff_s
            if await self._sleep(delay):
                return
            delay = min(delay * 2, MAX_BACKOFF_S)


def _clean(detail: str | None) -> str | None:
    """A status detail as shown on the page and in the log: printable and short."""
    if not detail:
        return None
    return "".join(c if c.isprintable() else "?" for c in detail)[:200]


def _caddy_error(line: str) -> str | None:
    """The message of a Caddy WARN/ERROR JSON log line, for the status page."""
    try:
        entry = json.loads(line)
    except ValueError:
        return None
    if entry.get("level") not in ("warn", "error"):
        return None
    msg = str(entry.get("msg", ""))
    err = str(entry.get("error", ""))
    return (msg + (": " + err if err else ""))[:300] or None


def _is_ours(pid: int, bin_dir: Path) -> bool:
    import subprocess

    try:
        out = subprocess.run(["ps", "-p", str(pid), "-o", "command="], capture_output=True,
                             text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return False
    return out.startswith(str(bin_dir) + os.sep)
