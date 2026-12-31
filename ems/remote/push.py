"""Push through the relay, end-to-end encrypted (#502, docs/relay-push.md).

Each paired phone registers an APNs token and an X25519 push
key (``POST /api/remote/devices/self/push``). The Mini gets a relay *handle* for the token and from
then on sends each notification as an HPKE blob only that phone can open; the relay and Apple see
a handle and ciphertext, never the text. Nothing here may break a control cycle: ``send`` never
raises.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import time
from collections.abc import Callable
from typing import Any

from cryptography.hazmat.primitives import hpke
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PublicKey

from ems.storage.push_devices import TIP_KEYS

from .devices import DeviceStore
from .relay_client import RelayClient, RelayError
from .state import RemoteState, _write_private, b64url

log = logging.getLogger("ems.remote.push")

SUITE = hpke.Suite(hpke.KEM.X25519, hpke.KDF.HKDF_SHA256, hpke.AEAD.CHACHA20_POLY1305)
COUNTER_FILE = "push_counter"
# The relay takes at most 3 KiB of base64url (2304 bytes): 32 enc + 16 tag leave room for this.
MAX_PLAINTEXT = 2200
MAX_TITLE = 120


def push_info(mini_id: str, handle: str) -> bytes:
    return f"ems-push/v1\n{mini_id}\n{handle}".encode()


def seal(public_key: bytes, *, mini_id: str, handle: str, message: dict[str, Any]) -> str:
    """The payload of one push: b64url(enc ‖ ciphertext) of the JSON message (§5)."""
    plaintext = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode()
    blob = SUITE.encrypt(plaintext, X25519PublicKey.from_public_bytes(public_key),
                         push_info(mini_id, handle))
    return b64url(blob)


def message(*, mini_id: str, n: int, ts: int, key: str, title: str, body: str) -> dict[str, Any]:
    """The plaintext, cut to fit the relay's size limit (the body loses its tail first)."""
    title = title[:MAX_TITLE]
    out = {"v": 1, "mini": mini_id, "n": n, "ts": ts, "key": key, "title": title, "body": body}
    while len(json.dumps(out, ensure_ascii=False, separators=(",", ":")).encode()) > MAX_PLAINTEXT:
        out["body"] = out["body"][: max(0, len(out["body"]) - 64)].rstrip() + "…"
    return out


def decode_push_key(value: Any) -> bytes | None:
    """The phone's X25519 public key: standard base64 of 32 bytes."""
    if not isinstance(value, str) or len(value) > 64:
        return None
    try:
        raw = base64.b64decode(value, validate=True)
        X25519PublicKey.from_public_bytes(raw)
    except ValueError:
        return None
    return raw if len(raw) == 32 else None


class RelayPush:
    """Register phones at the relay and send them encrypted notifications."""

    def __init__(self, state: RemoteState, devices: DeviceStore,
                 client: Callable[[str], RelayClient], *, clock=time.time,
                 allows: Callable[[str, str], bool] | None = None,
                 explicit: Callable[[str, str], bool | None] | None = None):
        self.state = state
        self.devices = devices
        self.client = client  # relay hostname -> client
        self.clock = clock
        # Preferences saved with a LAN login (by APNs token); used only when the phone sent none
        # with its relay registration.
        self.allows = allows or (lambda token, key: True)
        # Newer apps save car / weekly choices at home; they win over the tips choice.
        self.explicit = explicit or (lambda token, key: None)

    def _enrolment(self):
        e = self.state.load()
        if e is None:
            return None
        try:
            return e, self.state.relay_key()
        except (OSError, ValueError):
            return None

    def available(self) -> bool:
        return self._enrolment() is not None

    def wants(self, target: dict[str, Any], key: str) -> bool:
        """A car / weekly choice saved at home (newer apps, which set it there only), else the
        phone's own alerts/tips choice sent with its registration, else the LAN-login one."""
        own = self.explicit(target["token"], key)
        if own is not None:
            return own
        choice = target.get("tips") if key in TIP_KEYS else target.get("alerts")
        if choice is None:
            return self.allows(target["token"], key)
        return choice

    async def register(self, device_id: str, *, token: str, env: str, topic: str,
                       push_key: bytes, alerts: bool | None = None,
                       tips: bool | None = None) -> None:
        """RelayError when not enrolled or the relay refuses; the phone retries later."""
        found = self._enrolment()
        if found is None:
            raise RelayError("not_enrolled")
        e, key = found
        client = self.client(e.relay_hostname)
        handle = await client.register_handle(mini_id=e.mini_id, key=key, token=token.lower(),
                                              env=env, topic=topic)
        old = await self.devices.set_push(device_id, token=token.lower(), env=env, topic=topic,
                                          key=push_key, handle=handle, alerts=alerts,
                                          tips=tips)
        if old:
            with contextlib.suppress(RelayError):
                await client.remove_handle(mini_id=e.mini_id, key=key, handle=old)

    async def unregister(self, device_id: str) -> None:
        """Forget a phone's registration here and (best effort) its handle at the relay."""
        try:
            handle = await self.devices.clear_push(device_id)
            found = self._enrolment()
            if handle and found is not None:
                e, key = found
                await self.client(e.relay_hostname).remove_handle(
                    mini_id=e.mini_id, key=key, handle=handle)
        except Exception as exc:  # never in the way of unpairing
            log.info("relay push: dropping a handle failed: %s", type(exc).__name__)

    def _next_counter(self) -> int:
        """Only goes up, across restarts and even if the file is lost (it starts at the clock in
        milliseconds); the phone refuses anything not above the last one it saw."""
        path = self.state.dir / COUNTER_FILE
        try:
            last = int(path.read_text().strip())
        except (OSError, ValueError):
            last = 0
        n = max(last + 1, int(self.clock() * 1000))
        with contextlib.suppress(OSError):
            _write_private(path, str(n).encode())
        return n

    async def send(self, key: str, title: str, body: str, *,
                   hold: Callable[[str], bool] | None = None,
                   only_tokens: set[str] | None = None,
                   exclude: set[str] | None = None,
                   reserve: Callable[[], bool] | None = None,
                   owner: str | None = None,
                   goal: Callable[[str, str], dict] | None = None) -> int:
        """Push to every registered phone; the number delivered to the relay. Never raises.
        `hold(apns_token)` True keeps a phone out (quiet hours: the caller stored it for later);
        `only_tokens` sends to those phones only (held pushes being released). The choice and
        hold callbacks read SQLite, so they run off the event loop."""
        try:
            found = self._enrolment()
            if found is None:
                return 0
            found_targets = await self.devices.push_targets()

            def pick() -> list[dict[str, Any]]:
                chosen = []
                seen = set(exclude or ())
                for target in found_targets:
                    token = target["token"]
                    if owner is not None and owner != "device:" + target["device_id"]:
                        continue
                    if token in seen or (only_tokens is not None and token not in only_tokens):
                        continue
                    seen.add(token)
                    if self.wants(target, key) and (hold is None or not hold(token)):
                        chosen.append(target)
                return chosen

            targets = await asyncio.to_thread(pick)
            if not targets or (reserve is not None and not reserve()):
                return 0
            sent, _ = await self._deliver(found, targets, key, title, body, goal)
            return sent
        except Exception as exc:
            log.warning("relay push failed (non-fatal): %s", type(exc).__name__)
            return 0

    async def send_test(self, device_id: str, title: str, body: str) -> str | None:
        """One test push to one phone, whatever its preferences: None when the relay took it,
        else why not (not_enrolled, not_registered, or the relay's error code)."""
        found = self._enrolment()
        if found is None:
            return "not_enrolled"
        targets = [t for t in await self.devices.push_targets() if t["device_id"] == device_id]
        if not targets:
            return "not_registered"
        sent, error = await self._deliver(found, targets, "push_test", title, body)
        return None if sent else (error or "unavailable")

    async def _deliver(self, found, targets: list[dict[str, Any]], key: str, title: str,
                       body: str,
                       goal: Callable[[str, str], dict] | None = None) -> tuple[int, str | None]:
        e, sign_key = found
        if not targets:
            return 0, None
        client = self.client(e.relay_hostname)
        sent, error = 0, None
        for t in targets:
            msg = message(mini_id=e.mini_id, n=self._next_counter(), ts=int(self.clock()),
                          key=key, title=title, body=body)
            if goal:
                msg.update(goal(t["token"], "device:" + t["device_id"]))
            payload = seal(t["key"], mini_id=e.mini_id, handle=t["handle"], message=msg)
            try:
                await client.push(mini_id=e.mini_id, key=sign_key, handle=t["handle"],
                                  payload=payload)
                sent += 1
            except RelayError as exc:
                error = exc.code
                if exc.code in ("gone", "unknown_handle"):
                    await self.devices.drop_handle(t["handle"])
                    log.info("relay push: dropped a registration the relay no longer has")
                else:
                    log.warning("relay push failed: %s", exc.code)
                if exc.code in ("unreachable", "unavailable", "revoked", "bad_signature"):
                    break  # the same for every phone: do not hammer the relay
        return sent, error
