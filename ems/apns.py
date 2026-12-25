"""Apple Push Notification service channel (#483).

Sends alert pushes straight from the Mini to Apple, so they reach the iOS app at home and away
(no remote access to the Mini needed). Used by `Notifier` (EMS alerts) and by the external
watchdog (EMS itself down) — the same module, so both send identically.

Auth is APNs **token-based**: a provider JWT (ES256) signed with the team's `.p8` key. The key
file lives in the data dir (default `<db dir>/secrets/apns_key.p8`, `chmod 600`) and is only
ever read here; its contents and the device tokens are never logged.

Fail-safe like the ntfy channel: `deliver()` never raises. Each device gets one HTTP/2 POST;
Apple's "this token is dead" answers (410, or 400 BadDeviceToken / DeviceTokenNotForTopic) are
reported back as `gone` so the caller can drop the token. Pure apart from reading the key file
and the injectable `post`.
"""
from __future__ import annotations

import base64
import json
import logging
import re
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_log = logging.getLogger("ems.apns")

HOSTS = {
    "production": "https://api.push.apple.com",
    "sandbox": "https://api.sandbox.push.apple.com",
}
DEFAULT_KEY_RELPATH = Path("secrets") / "apns_key.p8"
# Apple: a provider token is valid for 1 h and must not be refreshed more than every 20 min.
JWT_MAX_AGE_S = 45 * 60

_TOKEN_RE = re.compile(r"^[0-9a-fA-F]{64,200}$")
_TOPIC_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-]{2,154}$")
_ID_RE = re.compile(r"^[A-Z0-9]{10}$")
_GONE_REASONS = frozenset({"BadDeviceToken", "DeviceTokenNotForTopic", "Unregistered"})

# post(url, headers, body) -> (HTTP status, Apple "reason" or None)
PostFn = Callable[[str, dict[str, str], bytes], tuple[int, str | None]]


def valid_token(token: str) -> bool:
    return bool(_TOKEN_RE.match(token or ""))


def valid_topic(topic: str) -> bool:
    return bool(_TOPIC_RE.match(topic or ""))


def valid_env(env: str) -> bool:
    return env in HOSTS


@dataclass(frozen=True)
class Device:
    token: str
    env: str     # "sandbox" (Xcode build) | "production" (TestFlight / App Store)
    topic: str   # the app's bundle id
    user: str | None = None


@dataclass(frozen=True)
class ApnsConfig:
    key_path: Path
    key_id: str
    team_id: str

    @classmethod
    def from_settings(cls, cfg: dict[str, Any], *, db_path: str | Path | None) -> ApnsConfig | None:
        """None unless key id + team id are set and the key file exists."""
        key_id = str(cfg.get("notify.apns_key_id") or "").strip().upper()
        team_id = str(cfg.get("notify.apns_team_id") or "").strip().upper()
        if not (_ID_RE.match(key_id) and _ID_RE.match(team_id)):
            return None
        raw = str(cfg.get("notify.apns_key_path") or "").strip()
        if raw:
            path = Path(raw).expanduser()
        elif db_path:
            path = Path(db_path).expanduser().parent / DEFAULT_KEY_RELPATH
        else:
            return None
        # A relative path resolves like `history.db_path` does: against the working directory
        # (the repo, for both the LaunchAgent and the watchdog).
        if not path.is_file():
            return None
        return cls(path, key_id, team_id)


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def make_jwt(cfg: ApnsConfig, now: float, key_pem: bytes) -> str:
    """ES256 provider token (header kid = key id, claims iss = team id, iat = now)."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

    key = serialization.load_pem_private_key(key_pem, password=None)
    if not isinstance(key, ec.EllipticCurvePrivateKey):
        raise ValueError("APNs key is not an EC private key")
    header = _b64(json.dumps({"alg": "ES256", "kid": cfg.key_id}, separators=(",", ":")).encode())
    claims = _b64(json.dumps({"iss": cfg.team_id, "iat": int(now)},
                             separators=(",", ":")).encode())
    signing_input = f"{header}.{claims}".encode()
    der = key.sign(signing_input, ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der)
    return f"{header}.{claims}.{_b64(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"


@dataclass
class _JwtCache:
    lock: threading.Lock = field(default_factory=threading.Lock)
    key: tuple | None = None
    token: str | None = None
    at: float = 0.0


_cache = _JwtCache()


def provider_token(cfg: ApnsConfig, now: float | None = None) -> str:
    """Cached JWT; re-signed after `JWT_MAX_AGE_S` or when the key/ids change."""
    now = time.time() if now is None else now
    stat = cfg.key_path.stat()
    ident = (str(cfg.key_path), stat.st_mtime_ns, cfg.key_id, cfg.team_id)
    with _cache.lock:
        if _cache.key == ident and _cache.token and now - _cache.at < JWT_MAX_AGE_S:
            return _cache.token
        token = make_jwt(cfg, now, cfg.key_path.read_bytes())
        _cache.key, _cache.token, _cache.at = ident, token, now
        return token


def payload(title: str, body: str, key: str, *, test_id: str | None = None,
            goal: dict | None = None) -> bytes:
    """Alert payload; `key` (the notification type) lets the app open the right screen."""
    return json.dumps({
        "aps": {"alert": {"title": title, "body": body}, "sound": "default",
                **({"category": "EMS_CABLE" if "reminder" in goal else "EMS_GOAL"} if goal else {}),
                },
        **(goal or {}),
        "key": key,
        **({"test_id": test_id} if test_id is not None else {}),
    }, ensure_ascii=False).encode()


# One delivery round never holds its caller longer than this, however many devices or however
# unreachable Apple is (the Notifier is awaited from the control cycle).
DELIVERY_BUDGET_S = 20.0


def _client_post(client: Any) -> PostFn:
    def post(url: str, headers: dict[str, str], body: bytes) -> tuple[int, str | None]:
        return _status_reason(client.post(url, headers=headers, content=body))
    return post


def _status_reason(r: Any) -> tuple[int, str | None]:
    reason = None
    if r.status_code != 200:
        try:
            reason = r.json().get("reason")
        except ValueError:
            reason = None
    return r.status_code, reason


@dataclass
class DeliveryResult:
    sent: int = 0
    failed: int = 0
    gone: list[str] = field(default_factory=list)  # tokens Apple says are dead → drop them


def deliver(cfg: ApnsConfig | None, devices: Iterable[Device], title: str, body: str, key: str,
            *, post: PostFn | None = None, now: float | None = None,
            test_id: str | None = None,
            goal: Callable[[str, str], dict] | None = None) -> DeliveryResult:
    """Push one alert to every device. Never raises; tokens are never logged."""
    result = DeliveryResult()
    devices = [d for d in devices if valid_token(d.token) and valid_env(d.env)
               and valid_topic(d.topic)]
    if cfg is None or not devices:
        return result
    try:
        jwt = provider_token(cfg, now)
    except Exception as exc:
        _log.warning("APNs key unusable (%s) — no push", type(exc).__name__)
        result.failed = len(devices)
        return result
    if post is not None:
        return _deliver_all(jwt, devices, title, body, key, post, result, test_id, goal)
    import httpx

    # One HTTP/2 connection per round (Apple asks providers not to open one per push).
    with httpx.Client(http2=True, timeout=5.0) as client:
        return _deliver_all(jwt, devices, title, body, key, _client_post(client),
                            result, test_id, goal)


def _deliver_all(jwt: str, devices: list[Device], title: str, body: str, key: str,
                 send: PostFn, result: DeliveryResult, test_id: str | None,
                 goal: Callable[[str, str], dict] | None) -> DeliveryResult:
    deadline = time.monotonic() + DELIVERY_BUDGET_S
    for i, d in enumerate(devices):
        if time.monotonic() > deadline:
            _log.warning("APNs delivery budget spent — %d device(s) skipped", len(devices) - i)
            result.failed += len(devices) - i
            break
        headers = {
            "authorization": f"bearer {jwt}",
            "apns-topic": d.topic,
            "apns-push-type": "alert",
            "apns-priority": "10",
        }
        try:
            body_bytes = payload(title, body, key, test_id=test_id,
                                 goal=goal(d.token, f"user:{d.user}") if goal else None)
            status, reason = send(f"{HOSTS[d.env]}/3/device/{d.token}", headers, body_bytes)
        except Exception as exc:
            _log.warning("APNs push failed (non-fatal): %s", type(exc).__name__)
            result.failed += 1
            continue
        if status == 200:
            result.sent += 1
        elif status == 410 or (status == 400 and reason in _GONE_REASONS):
            result.gone.append(d.token)
        else:
            _log.warning("APNs push rejected: %s %s", status, reason)
            result.failed += 1
    return result


__all__ = [
    "ApnsConfig", "DEFAULT_KEY_RELPATH", "DeliveryResult", "Device", "HOSTS", "deliver",
    "make_jwt", "payload", "provider_token", "valid_env", "valid_token", "valid_topic",
]
