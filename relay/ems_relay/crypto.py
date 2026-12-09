"""Identifiers, invite codes and Mini signatures.

Mini authentication uses **Ed25519**, not a shared HMAC secret: the Mini generates its key pair at
enrolment and the relay stores only the public key. A leaked relay database therefore lets nobody
log in as a Mini, and no secret ever crosses the wire (enrolment included).

Signed message (UTF-8, newline separated)::

    ems-relay/v1
    <purpose>          e.g. "frp-login", "enroll", "api POST /v1/push"
    <mini_id>          "-" at enrolment, before the Mini has an id
    <unix timestamp>
    <nonce>
    <sha256 hex of the request body, or "-">
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import re
import secrets
import time
from dataclasses import dataclass

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

SIGNATURE_WINDOW_S = 300
NONCE_RE = re.compile(r"[A-Za-z0-9_-]{16,64}")  # always used with fullmatch
MINI_ID_RE = re.compile(r"[a-z2-9]{12}")
INVITE_RE = re.compile(r"[A-Z2-9]{26}")
TS_MAX = 2**40
_MINI_ID_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # no 0/1/i/l/o: readable, DNS-safe
_INVITE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
_INVITE_LEN = 26  # 26 * log2(31) ≈ 128.9 bits
_DOMAIN = "ems-relay/v1"


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(text: str) -> bytes:
    if not isinstance(text, str) or not re.fullmatch(r"[A-Za-z0-9_-]*", text):
        raise ValueError("not base64url")
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (binascii.Error, ValueError) as exc:
        raise ValueError("not base64url") from exc


def new_mini_id() -> str:
    return "".join(secrets.choice(_MINI_ID_ALPHABET) for _ in range(12))


def new_invite_code() -> str:
    """A ≥128-bit single-use code, shown once, grouped for reading: XXXXX-XXXXX-…"""
    raw = "".join(secrets.choice(_INVITE_ALPHABET) for _ in range(_INVITE_LEN))
    return "-".join(raw[i : i + 5] for i in range(0, _INVITE_LEN, 5))


def normalize_invite(code: str) -> str:
    return re.sub(r"[\s-]", "", code or "").upper()


def invite_hash(code: str) -> str:
    """Stored and looked up instead of the code. A plain SHA-256 is enough for 128-bit codes.
    Anything that is not a well-formed code hashes to a value no invite can have."""
    norm = normalize_invite(code)
    if not INVITE_RE.fullmatch(norm):
        norm = "invalid:" + norm.encode("utf-8", "replace").hex()
    return hashlib.sha256(norm.encode("ascii")).hexdigest()


def parse_ts(value: object) -> int:
    """A unix timestamp from JSON or frp metas: plain ASCII digits only, bounded."""
    if isinstance(value, bool):
        raise ValueError("bad timestamp")
    if isinstance(value, int):
        ts = value
    elif isinstance(value, str) and value.isascii() and value.isdigit() and len(value) <= 12:
        ts = int(value)
    else:
        raise ValueError("bad timestamp")
    if not 0 < ts < TS_MAX:
        raise ValueError("bad timestamp")
    return ts


def body_digest(body: bytes | None) -> str:
    return hashlib.sha256(body).hexdigest() if body else "-"


def signing_message(purpose: str, mini_id: str, ts: int, nonce: str, digest: str = "-") -> bytes:
    return "\n".join([_DOMAIN, purpose, mini_id, str(ts), nonce, digest]).encode("utf-8")


def load_public_key(value: str) -> Ed25519PublicKey:
    raw = b64url_decode(value)
    if len(raw) != 32:
        raise ValueError("Ed25519 public key must be 32 bytes")
    return Ed25519PublicKey.from_public_bytes(raw)


@dataclass(frozen=True)
class SignedRequest:
    purpose: str
    mini_id: str
    ts: int
    nonce: str
    signature: str
    digest: str = "-"


class SignatureError(Exception):
    """Any failed check. Callers return one uniform error, never this message."""


def verify(req: SignedRequest, public_key: str, now: float | None = None) -> None:
    """Check freshness, format and the Ed25519 signature. Nonce reuse is checked by the caller
    (it needs the store), always *after* this succeeds so junk can't fill the nonce table."""
    now = time.time() if now is None else now
    if not (isinstance(req.ts, int) and 0 < req.ts < TS_MAX) \
            or abs(now - req.ts) > SIGNATURE_WINDOW_S:
        raise SignatureError("timestamp outside window")
    if not NONCE_RE.fullmatch(req.nonce):
        raise SignatureError("bad nonce")
    try:
        key = load_public_key(public_key)
        sig = b64url_decode(req.signature)
    except ValueError as exc:
        raise SignatureError("bad key or signature encoding") from exc
    if len(sig) != 64:
        raise SignatureError("bad signature length")
    try:
        key.verify(sig, signing_message(req.purpose, req.mini_id, req.ts, req.nonce, req.digest))
    except InvalidSignature as exc:
        raise SignatureError("bad signature") from exc


def constant_time_equal(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())
