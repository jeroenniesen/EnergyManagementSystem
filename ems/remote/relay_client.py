"""The Mini's client for the relay API (#501): enrolment and session refresh.

Same signing scheme as the relay (``relay/ems_relay/crypto.py``; message lines ``ems-relay/v1``,
purpose, mini id, ts, nonce, digest). TLS to the relay trusts **only the Let's Encrypt roots**
(``letsencrypt-roots.pem``), so a certificate from any other CA cannot impersonate the relay.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import ssl
import time
from pathlib import Path
from typing import Any

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .state import b64url

DEFAULT_RELAY = "relay.smart-energy-manager.com"
LE_ROOTS = Path(__file__).with_name("letsencrypt-roots.pem")
_DOMAIN = "ems-relay/v1"
_INVITE_RE = re.compile(r"[A-Z2-9]{26}")
_MINI_ID_RE = re.compile(r"[a-z2-9]{12}")
_HOST_RE = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+")


class RelayError(Exception):
    """A failed relay call. ``code`` is safe to show: invalid_code, rate_limited, unavailable,
    unauthorized, unreachable or bad_response."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def normalize_invite(code: str) -> str:
    return re.sub(r"[\s-]", "", code or "").upper()


def valid_invite(code: str) -> bool:
    return bool(_INVITE_RE.fullmatch(normalize_invite(code)))


def invite_hash(code: str) -> str:
    return hashlib.sha256(normalize_invite(code).encode("ascii")).hexdigest()


def signing_message(purpose: str, mini_id: str, ts: int, nonce: str, digest: str = "-") -> bytes:
    return "\n".join([_DOMAIN, purpose, mini_id, str(ts), nonce, digest]).encode("utf-8")


def sign(key: Ed25519PrivateKey, purpose: str, mini_id: str,
         digest: str = "-") -> tuple[int, str, str]:
    ts, nonce = int(time.time()), secrets.token_urlsafe(16)
    return ts, nonce, b64url(key.sign(signing_message(purpose, mini_id, ts, nonce, digest)))


def tls_context(ca_file: Path | None = None) -> ssl.SSLContext:
    ctx = ssl.create_default_context(cafile=str(ca_file or LE_ROOTS))
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


def _details(data: Any) -> dict[str, Any]:
    """Validate the relay's answer before anything of it reaches a config file."""
    try:
        relay = data["relay"]
        out = {
            "mini_id": str(data["mini_id"]),
            "hostname": str(data["hostname"]).lower(),
            "relay_hostname": str(relay["hostname"]).lower(),
            "frp_port": int(relay["frp_port"]),
            "frp_token": str(relay["frp_token"]),
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise RelayError("bad_response") from exc
    if not (_MINI_ID_RE.fullmatch(out["mini_id"]) and _HOST_RE.fullmatch(out["hostname"])
            and out["hostname"].startswith(out["mini_id"] + ".")
            and _HOST_RE.fullmatch(out["relay_hostname"]) and 0 < out["frp_port"] < 65536
            and 32 <= len(out["frp_token"]) <= 256 and out["frp_token"].isprintable()
            and '"' not in out["frp_token"] and "\\" not in out["frp_token"]):
        raise RelayError("bad_response")
    return out


class RelayClient:
    def __init__(self, relay_hostname: str = DEFAULT_RELAY, *, port: int = 443,
                 ca_file: Path | None = None, transport: httpx.AsyncBaseTransport | None = None):
        self.base = f"https://{relay_hostname}" + ("" if port == 443 else f":{port}")
        self._verify = tls_context(ca_file)
        self._transport = transport

    async def _post(self, path: str, body: dict[str, Any]) -> Any:
        try:
            async with httpx.AsyncClient(verify=self._verify, timeout=20,
                                         transport=self._transport) as c:
                r = await c.post(self.base + path, json=body)
        except httpx.HTTPError as exc:
            raise RelayError("unreachable") from exc
        if r.status_code in (200, 201):
            try:
                return r.json()
            except ValueError as exc:
                raise RelayError("bad_response") from exc
        raise RelayError({403: "invalid_code" if path == "/v1/enroll" else "unauthorized",
                          429: "rate_limited", 503: "unavailable"}.get(r.status_code,
                                                                       "bad_response"))

    async def enroll(self, code: str, key: Ed25519PrivateKey, public_key: str) -> dict[str, Any]:
        if not valid_invite(code):
            raise RelayError("invalid_code")
        ts, nonce, sig = sign(key, "enroll", "-", invite_hash(code))
        data = await self._post("/v1/enroll", {
            "invite": normalize_invite(code), "public_key": public_key, "ts": ts,
            "nonce": nonce, "signature": sig})
        return _details(data)

    async def session(self, mini_id: str, key: Ed25519PrivateKey) -> dict[str, Any]:
        ts, nonce, sig = sign(key, "session", mini_id)
        data = await self._post("/v1/session", {
            "mini_id": mini_id, "ts": ts, "nonce": nonce, "signature": sig})
        details = _details(data)
        if details["mini_id"] != mini_id:
            raise RelayError("bad_response")
        return details
