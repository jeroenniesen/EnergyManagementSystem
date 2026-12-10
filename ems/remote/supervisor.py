"""Runs Caddy and frpc for remote access and keeps them up (#501).

- **Caddy** terminates TLS for ``<mini-id>.<zone>`` on 127.0.0.1 (``CADDY_PORT``), gets and renews
  the certificate itself via ACME TLS-ALPN-01 through the relay's SNI passthrough, always for the
  Mini's own long-lived TLS key (pre-seeded into Caddy's storage, ``reuse_private_keys``), and
  forwards to the EMS remote listener.
- **frpc** dials out to the relay and exposes that Caddy port as the Mini's subdomain. Its login
  carries a fresh Ed25519-signed ``ts``/``nonce`` on every start. frpc re-sends the same login when
  it reconnects, which the relay rejects as a replay, so frpc is restarted with fresh metas whenever
  the connection drops. Repeated login failures refresh the frp token via the signed
  ``/v1/session`` call; a revoked Mini stops trying.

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
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import binaries as bins
from .relay_client import LE_ROOTS, RelayClient, RelayError, sign
from .state import Enrolment, RemoteState

log = logging.getLogger("ems.remote")

CADDY_PORT = int(os.environ.get("EMS_REMOTE_CADDY_PORT", "18444"))
LE_PRODUCTION = "https://acme-v02.api.letsencrypt.org/directory"
# frpc 0.72 log lines (checked against a real frps across a server restart). A reconnect logs the
# same "try to connect" as the first attempt, so after "start proxy success" it means a drop.
CONNECTED = "start proxy success"
CONNECTING = "try to connect to server"
LOGIN_FAILED = "login to the server failed"
PROXY_FAILED = "start error"  # e.g. "[ems] start error: new proxy [..] error" (name in use)
MAX_BACKOFF_S = 300.0
TOKEN_REFRESH_AFTER = 2  # consecutive login failures
# A refused session call can also be clock skew or a relay hiccup: only this many refusals,
# spread over at least REVOKED_MIN_SPAN_S, count as "removed from the relay".
REVOKED_AFTER = 3
REVOKED_MIN_SPAN_S = 600.0
STABLE_CONNECTION_S = 60.0  # a drop after this long restarts the backoff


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


def render_frpc(e: Enrolment, *, key, caddy_port: int, ca_file: Path) -> str:
    """frpc config with a fresh signed login (``ts``, ``nonce``, ``sig``) — one per start."""
    ts, nonce, sig = sign(key, "frp-login", e.mini_id)
    return f"""serverAddr = "{e.relay_hostname}"
serverPort = {e.frp_port}
user = "{e.mini_id}"
loginFailExit = true
auth.method = "token"
auth.token = "{e.frp_token}"
transport.tls.enable = true
transport.tls.serverName = "{e.relay_hostname}"
transport.tls.trustedCaFile = {json.dumps(str(ca_file))}
transport.heartbeatInterval = 30
transport.heartbeatTimeout = 90
log.level = "info"
metadatas.mini_id = "{e.mini_id}"
metadatas.ts = "{ts}"
metadatas.nonce = "{nonce}"
metadatas.sig = "{sig}"

[[proxies]]
name = "ems"
type = "https"
subdomain = "{e.mini_id}"
localIP = "127.0.0.1"
localPort = {caddy_port}
"""


def _write(path: Path, text: str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)


class RemoteSupervisor:
    def __init__(self, *, data_dir: str | Path, state: RemoteState, remote_port: int,
                 binaries: bins.Binaries | None = None,
                 client: Callable[[Enrolment], RelayClient] | None = None,
                 acme_ca: str | None = None, caddy_port: int = CADDY_PORT,
                 ca_file: Path | None = None, clock: Callable[[], float] = time.time,
                 min_backoff_s: float = 2.0, revoked_min_span_s: float = REVOKED_MIN_SPAN_S,
                 term_grace_s: float = 5.0):
        self.root = Path(data_dir) / "remote"
        self.state = state
        self.remote_port = remote_port
        self.binaries = binaries or bins.Binaries(data_dir)
        self._client = client or (lambda e: RelayClient(e.relay_hostname))
        self.acme_ca = acme_ca or os.environ.get("EMS_REMOTE_ACME_CA") or LE_PRODUCTION
        self.caddy_port = caddy_port
        self.ca_file = ca_file or LE_ROOTS
        self._clock = clock
        self.min_backoff_s = min_backoff_s
        self.revoked_min_span_s = revoked_min_span_s
        self.term_grace_s = term_grace_s
        self._connected_at: float | None = None
        self._refused: list[float] = []  # times of refused session calls in a row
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
        """Stop frpc/Caddy left running by an EMS that did not shut down cleanly (they would hold
        the Mini's proxy name and port). Only a process whose command line is our own binary.
        Blocking (``ps``, waits up to 3 s per process): run it in a thread."""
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
                frpc = await asyncio.to_thread(self.binaries.ensure, arts["frpc"])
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
        await self._keep_frpc(frpc)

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

    # frpc -----------------------------------------------------------------------------------

    async def _keep_frpc(self, binary: Path) -> None:
        delay, failures = self.min_backoff_s, 0
        conf = self.root / "frpc.toml"
        while not self._stop.is_set():
            e = self.state.load()
            if e is None:
                self._set("error", "not enrolled")
                return
            _write(conf, render_frpc(e, key=self.state.relay_key(), caddy_port=self.caddy_port,
                                     ca_file=self.ca_file))
            self._set("connecting")
            try:
                p = await asyncio.create_subprocess_exec(
                    str(binary), "-c", str(conf), env=self._env(),
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
            except OSError as exc:
                self._set("error", f"frpc: {exc}")
                if await self._sleep(delay):
                    return
                delay = min(delay * 2, MAX_BACKOFF_S)
                continue
            self._track("frpc", p)
            self._connected_at = None
            outcome = await self._watch_frpc(p)
            await self._end("frpc")
            if self._stop.is_set():
                return
            if outcome == "connected_then_dropped":
                failures = 0
                up = self._clock() - (self._connected_at or self._clock())
                if up >= STABLE_CONNECTION_S:
                    delay = self.min_backoff_s
                self._set("connecting", "connection lost; reconnecting")
            elif outcome == "login_failed":
                failures += 1
                self._set("error", "relay refused the login")
                if failures >= TOKEN_REFRESH_AFTER and await self._refresh(e) == "revoked":
                    self._set("revoked", "this Mini was removed from the relay; enrol again")
                    await self._stop_caddy()
                    return
            else:
                self._set("error", "tunnel stopped")
            if await self._sleep(delay):
                return
            delay = min(delay * 2, MAX_BACKOFF_S)

    async def _watch_frpc(self, p: asyncio.subprocess.Process) -> str:
        connected = False
        assert p.stdout is not None
        async for raw in p.stdout:
            line = raw.decode("utf-8", "replace")
            if CONNECTED in line:
                if not connected:
                    connected, self._connected_at = True, self._clock()
                    self._set("connected")
            elif connected:
                if CONNECTING in line:
                    return "connected_then_dropped"
            elif LOGIN_FAILED in line or PROXY_FAILED in line:
                return "login_failed"
        return "connected_then_dropped" if connected else "exited"

    async def _refresh(self, e: Enrolment) -> str:
        """Fetch the current frp token with a signed session request."""
        try:
            details = await self._client(e).session(e.mini_id, self.state.relay_key())
        except RelayError as exc:
            log.warning("remote access: session refresh failed (%s)", exc.code)
            if exc.code != "unauthorized":
                return "failed"
            self._refused.append(self._clock())
            if len(self._refused) >= REVOKED_AFTER and \
                    self._refused[-1] - self._refused[0] >= self.revoked_min_span_s:
                return "revoked"
            return "refused"
        self._refused.clear()
        if details["frp_token"] != e.frp_token or details["frp_port"] != e.frp_port:
            e.frp_token, e.frp_port = details["frp_token"], details["frp_port"]
            self.state.save(e)
            log.info("remote access: relay connection details refreshed")
        return "ok"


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
