"""Sending to Apple (APNs) for #502 (docs/relay-push.md §4 and §6).

The provider token (an ES256 JWT) is signed **inside Azure Key Vault** with the non-exportable APNs
key (``KeyVaultSigner``); the key never enters this process. ``LocalSigner`` (a PEM file) exists
for development and hosting outside Azure only.

Pushes carry no readable content: an encrypted blob from the Mini plus a neutral text the phone
localizes (loc-keys), or the relay's own neutral offline / online notice.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol

log = logging.getLogger(__name__)

HOSTS = {
    "production": "https://api.push.apple.com",
    "sandbox": "https://api.sandbox.push.apple.com",
}
# Apple: a provider token is valid for an hour and must not be refreshed more often than every
# 20 minutes.
JWT_MAX_AGE_S = 45 * 60
EXPIRY_S = 24 * 3600
# Apple's answers that mean the token will never work again: the handle is deleted.
GONE_REASONS = frozenset({"BadDeviceToken", "DeviceTokenNotForTopic", "Unregistered"})


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


class Signer(Protocol):
    key_id: str

    async def sign_es256(self, data: bytes) -> bytes:
        """ECDSA P-256 over SHA-256(data), as 64 raw bytes r ‖ s (JWS)."""
        ...

    async def close(self) -> None: ...


class KeyVaultSigner:
    """Signs in Key Vault through the VM's managed identity (Key Vault Crypto User)."""

    def __init__(self, vault_url: str, key_name: str, key_id: str):
        from azure.identity.aio import ManagedIdentityCredential
        from azure.keyvault.keys.crypto.aio import CryptographyClient

        self.key_id = key_id
        self._cred = ManagedIdentityCredential()
        self._client = CryptographyClient(f"{vault_url.rstrip('/')}/keys/{key_name}", self._cred)

    async def sign_es256(self, data: bytes) -> bytes:
        from azure.keyvault.keys.crypto import SignatureAlgorithm

        result = await self._client.sign(SignatureAlgorithm.es256, hashlib.sha256(data).digest())
        return result.signature  # Key Vault returns EC signatures as raw r ‖ s

    async def close(self) -> None:
        await self._client.close()
        await self._cred.close()


class LocalSigner:
    """Development only: the ``.p8`` as a file. Production uses Key Vault."""

    def __init__(self, pem: bytes, key_id: str):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec

        key = serialization.load_pem_private_key(pem, password=None)
        if not isinstance(key, ec.EllipticCurvePrivateKey):
            raise ValueError("APNs key is not an EC private key")
        self._key = key
        self.key_id = key_id

    async def sign_es256(self, data: bytes) -> bytes:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

        r, s = decode_dss_signature(self._key.sign(data, ec.ECDSA(hashes.SHA256())))
        return r.to_bytes(32, "big") + s.to_bytes(32, "big")

    async def close(self) -> None:
        return None


# (url, headers, body) -> (status, Apple's reason or None)
PostFn = Callable[[str, dict[str, str], bytes], Awaitable[tuple[int, str | None]]]


@dataclass(frozen=True)
class Result:
    status: int
    reason: str | None

    @property
    def ok(self) -> bool:
        return self.status == 200

    @property
    def gone(self) -> bool:
        return self.status == 410 or (self.status == 400 and self.reason in GONE_REASONS)


class Apns:
    def __init__(self, signer: Signer, team_id: str, *, post: PostFn | None = None,
                 clock=time.time):
        self._signer = signer
        self._team_id = team_id
        self._post = post
        self._client: Any = None
        self._clock = clock
        self._jwt: tuple[str, float] | None = None
        self._lock = asyncio.Lock()

    async def _token(self) -> str:
        async with self._lock:
            now = self._clock()
            if self._jwt is None or now - self._jwt[1] > JWT_MAX_AGE_S:
                header = _b64(json.dumps({"alg": "ES256", "kid": self._signer.key_id},
                                         separators=(",", ":")).encode())
                claims = _b64(json.dumps({"iss": self._team_id, "iat": int(now)},
                                         separators=(",", ":")).encode())
                signing_input = f"{header}.{claims}"
                sig = await self._signer.sign_es256(signing_input.encode())
                self._jwt = (f"{signing_input}.{_b64(sig)}", now)
            return self._jwt[0]

    async def _http_post(self, url: str, headers: dict[str, str],
                         body: bytes) -> tuple[int, str | None]:
        import httpx

        if self._client is None:
            self._client = httpx.AsyncClient(http2=True, timeout=10.0)
        r = await self._client.post(url, headers=headers, content=body)
        reason = None
        if r.status_code != 200:
            try:
                reason = r.json().get("reason")
            except ValueError:
                reason = None
        return r.status_code, reason

    async def send(self, *, token: str, env: str, topic: str, payload: dict[str, Any],
                   priority: str = "high", collapse_id: str | None = None) -> Result:
        """One push. Never raises: Apple's answers are results, and network or Key Vault trouble
        is status 0. An expired provider token is re-signed and the push tried once more."""
        for attempt in (1, 2):
            try:
                jwt = await self._token()
            except Exception as exc:  # noqa: BLE001 - Key Vault down: a result, not a crash
                log.warning("apns token signing failed", extra={"error": type(exc).__name__})
                return Result(0, None)
            result = await self._send_once(jwt, token=token, env=env, topic=topic,
                                           payload=payload, priority=priority,
                                           collapse_id=collapse_id)
            if not (result.status == 403
                    and result.reason in ("ExpiredProviderToken", "InvalidProviderToken")):
                return result
            async with self._lock:
                if self._jwt is not None and self._jwt[0] == jwt:
                    self._jwt = None  # sign a fresh one (unless another send already did)
            if attempt == 2 or result.reason == "InvalidProviderToken":
                return result
        return result  # pragma: no cover

    async def _send_once(self, jwt: str, *, token: str, env: str, topic: str,
                         payload: dict[str, Any], priority: str,
                         collapse_id: str | None) -> Result:
        headers = {
            "authorization": f"bearer {jwt}",
            "apns-push-type": "alert",
            "apns-topic": topic,
            "apns-priority": "10" if priority == "high" else "5",
            "apns-expiration": str(int(self._clock()) + EXPIRY_S),
        }
        if collapse_id:
            headers["apns-collapse-id"] = collapse_id
        body = json.dumps(payload, separators=(",", ":")).encode()
        url = f"{HOSTS[env]}/3/device/{token}"
        try:
            status, reason = await (self._post or self._http_post)(url, headers, body)
        except Exception as exc:  # noqa: BLE001 - network trouble is a result, not a crash
            log.warning("apns post failed", extra={"error": type(exc).__name__})
            return Result(0, None)
        return Result(status, reason)

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
        await self._signer.close()


def encrypted_alert(handle: str, payload: str) -> dict[str, Any]:
    """§4: the Mini's blob plus a neutral fallback the phone localizes."""
    return {
        "aps": {"alert": {"title-loc-key": "EMS_PUSH_TITLE", "loc-key": "EMS_PUSH_BODY"},
                "mutable-content": 1, "sound": "default", "thread-id": "ems"},
        "ems": {"v": 1, "h": handle, "p": payload},
    }


def presence_alert(kind: str) -> dict[str, Any]:
    """§6: the relay's own notice; neutral text, nothing to decrypt."""
    word = {"offline": "OFFLINE", "online": "ONLINE"}[kind]
    return {
        "aps": {"alert": {"title-loc-key": f"EMS_{word}_TITLE", "loc-key": f"EMS_{word}_BODY"},
                "sound": "default", "thread-id": "ems"},
        "ems": {"v": 1, "kind": kind},
    }
