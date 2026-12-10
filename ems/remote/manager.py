"""Remote access as one object for the app (#501): enrolment, the on/off switch, status.

Owned by the app (``app.state.remote_manager``); the routes in ``ems/web/routes/remote.py`` call
it. Enabling starts the supervisor and opens the gate; disabling closes the gate first. Nothing
here blocks start-up or touches control.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import os
from pathlib import Path
from typing import Any

from .relay_client import DEFAULT_RELAY, RelayClient, RelayError
from .state import Enrolment, RemoteState
from .supervisor import RemoteSupervisor

log = logging.getLogger("ems.remote")


class RemoteError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class RemoteManager:
    def __init__(self, app_state: Any, data_dir: str | Path, remote_port: int, *,
                 relay_hostname: str | None = None, client: RelayClient | None = None,
                 supervisor_factory=None):
        self.app_state = app_state
        self.data_dir = Path(data_dir)
        self.remote_port = remote_port
        self.state = RemoteState(self.data_dir)
        self.relay_hostname = relay_hostname or os.environ.get("EMS_RELAY_HOST") or DEFAULT_RELAY
        self._client = client
        self._make_supervisor = supervisor_factory or self._default_supervisor
        self.supervisor: RemoteSupervisor | None = None
        self._lock = asyncio.Lock()

    def _default_supervisor(self) -> RemoteSupervisor:
        return RemoteSupervisor(data_dir=self.data_dir, state=self.state,
                                remote_port=self.remote_port)

    def client(self, hostname: str | None = None) -> RelayClient:
        return self._client or RelayClient(hostname or self.relay_hostname)

    # lifecycle ------------------------------------------------------------------------------

    async def start(self) -> None:
        """At boot: resume when enrolled and switched on."""
        e = self.state.load()
        if e is not None and e.enabled:
            self._open()

    async def stop(self) -> None:
        self.app_state.remote_enabled = False
        if self.supervisor is not None:
            await self.supervisor.stop()
            self.supervisor = None

    def _open(self) -> None:
        if self.supervisor is not None and not self.supervisor.alive():
            # Gave up (unsupported platform, internal error): start afresh. A revoked Mini keeps
            # running (its tunnel asks the relay again every 6 h); enrolling anew needs leave().
            self.supervisor = None
        if self.supervisor is None:
            self.supervisor = self._make_supervisor()
            self.supervisor.start()
        self.app_state.remote_enabled = True

    # actions --------------------------------------------------------------------------------

    async def enroll(self, code: str) -> dict[str, Any]:
        async with self._lock:
            if self.state.load() is not None:
                raise RemoteError("already_enrolled")
            if self.state.damaged():  # leave first, deliberately: enrolling mints a new identity
                raise RemoteError("state_damaged")
            await asyncio.to_thread(self.state.ensure_keys)
            try:
                details = await self.client().enroll(code, self.state.relay_key(),
                                                     self.state.relay_public_key())
            except RelayError as exc:
                raise RemoteError(exc.code) from None
            self.state.save(Enrolment(
                **details, enabled=False,
                enrolled_at=dt.datetime.now(dt.UTC).isoformat(timespec="seconds")))
            log.info("remote access: enrolled as %s", details["hostname"])
            return self.status()

    async def set_enabled(self, enabled: bool) -> dict[str, Any]:
        async with self._lock:
            e = self.state.load()
            if e is None:
                raise RemoteError("not_enrolled")
            e.enabled = enabled
            self.state.save(e)
            if enabled:
                try:
                    self._open()
                except Exception:
                    e.enabled = False
                    self.state.save(e)
                    await self.stop()
                    log.exception("remote access did not start")
                    raise RemoteError("start_failed") from None
            else:
                await self.stop()
            return self.status()

    async def leave(self) -> dict[str, Any]:
        """Forget the enrolment locally (the relay admin revokes the Mini there)."""
        async with self._lock:
            await self.stop()
            self.state.forget()
            return self.status()

    # status ---------------------------------------------------------------------------------

    def status(self) -> dict[str, Any]:
        e = self.state.load()
        if e is None:
            out = {"enrolled": False, "enabled": False, "relay": self.relay_hostname}
            if self.state.damaged():
                out["state_damaged"] = True
            return out
        sup = self.supervisor
        out: dict[str, Any] = {
            "enrolled": True,
            "enabled": e.enabled,
            "relay": e.relay_hostname,
            "mini_id": e.mini_id,
            "url": f"https://{e.hostname}",
            "enrolled_at": e.enrolled_at,
            "tunnel": dict(sup.status) if sup is not None else {"state": "off"},
            "certificate": sup.certificate(e.hostname) if sup is not None else None,
        }
        try:
            out["pins"] = self.state.pins()
        except OSError:
            out["pins"] = None
        cert = out["certificate"]
        out["pin_ok"] = None if not cert or not out["pins"] else \
            cert["spki_sha256"] == out["pins"]["primary"]
        return out
