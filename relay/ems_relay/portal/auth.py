"""Portal credentials: scrypt password hashes, TOTP (RFC 6238) and in-memory sessions.

Sessions live in the relay process only (one worker): a restart signs everybody out, which is
acceptable for a portal that is used now and then. Nothing here is logged.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from dataclasses import dataclass, field
from urllib.parse import quote

# scrypt: N=2^15, r=8, p=1 costs ~32 MiB and ~50-100 ms; enough for a low-traffic portal.
_N, _R, _P = 2**15, 8, 1
_MAXMEM = 64 * 1024 * 1024
MIN_PASSWORD = 12
MAX_PASSWORD = 256
TOTP_STEP = 30
TOTP_DIGITS = 6


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=_N, r=_R, p=_P, maxmem=_MAXMEM)
    return f"scrypt${_N}${_R}${_P}${salt.hex()}${dk.hex()}"


# A real hash to compare against when the account does not exist, so a login takes the same
# time either way and nobody can probe which addresses have an account.
_DUMMY = None


def dummy_hash() -> str:
    global _DUMMY
    if _DUMMY is None:
        _DUMMY = hash_password(secrets.token_hex(16))
    return _DUMMY


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, dk = stored.split("$")
        if scheme != "scrypt":
            return False
        got = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt), n=int(n),
                             r=int(r), p=int(p), maxmem=_MAXMEM)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got, bytes.fromhex(dk))


def password_problem(password: str) -> str | None:
    """A reason the password is refused, or None."""
    if len(password) < MIN_PASSWORD:
        return "too_short"
    if len(password) > MAX_PASSWORD:
        return "too_long"
    return None


# TOTP ----------------------------------------------------------------------------------------

def new_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def _hotp(secret: str, counter: int) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 10**TOTP_DIGITS
    return f"{code:0{TOTP_DIGITS}d}"


def totp_now(secret: str, now: float | None = None) -> str:
    return _hotp(secret, int((time.time() if now is None else now) // TOTP_STEP))


def totp_match(secret: str, code: str, now: float | None = None) -> int | None:
    """The time step the code belongs to (now ±1 step for clock drift), or None.

    The caller records the step so one code cannot be used twice.
    """
    code = (code or "").replace(" ", "")
    if not secret or len(code) != TOTP_DIGITS or not code.isdigit():
        return None
    step = int((time.time() if now is None else now) // TOTP_STEP)
    for s in (step - 1, step, step + 1):
        if hmac.compare_digest(_hotp(secret, s), code):
            return s
    return None


def totp_uri(secret: str, account: str, issuer: str) -> str:
    return (f"otpauth://totp/{quote(issuer)}:{quote(account)}?secret={secret}"
            f"&issuer={quote(issuer)}&digits={TOTP_DIGITS}&period={TOTP_STEP}")


# sessions ------------------------------------------------------------------------------------

@dataclass
class Session:
    token: str
    account_id: str
    role: str
    created_at: float
    last_seen: float
    csrf: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    flash: dict[str, str] = field(default_factory=dict)  # shown once by the next page


# (absolute lifetime, idle timeout) in seconds
LIFETIMES = {"admin": (12 * 3600, 30 * 60), "user": (30 * 86400, 7 * 86400)}
MAX_SESSIONS = 10_000


class Sessions:
    def __init__(self, clock=time.time) -> None:
        self._s: dict[str, Session] = {}
        self._clock = clock

    def create(self, account_id: str, role: str) -> Session:
        now = self._clock()
        if len(self._s) >= MAX_SESSIONS:
            self.purge()
            while len(self._s) >= MAX_SESSIONS:  # still full: drop the oldest
                self._s.pop(next(iter(self._s)))
        s = Session(secrets.token_urlsafe(32), account_id, role, now, now)
        self._s[s.token] = s
        return s

    def get(self, token: str | None) -> Session | None:
        s = self._s.get(token or "")
        if s is None:
            return None
        now = self._clock()
        absolute, idle = LIFETIMES[s.role]
        if now - s.created_at > absolute or now - s.last_seen > idle:
            self._s.pop(s.token, None)
            return None
        s.last_seen = now
        return s

    def drop(self, token: str | None) -> None:
        self._s.pop(token or "", None)

    def drop_account(self, account_id: str, keep: str | None = None) -> None:
        """End the account's sessions, except ``keep`` (the session that asked, if any)."""
        for t in [t for t, s in self._s.items() if s.account_id == account_id and t != keep]:
            del self._s[t]

    def purge(self) -> None:
        now = self._clock()
        for t, s in list(self._s.items()):
            absolute, idle = LIFETIMES[s.role]
            if now - s.created_at > absolute or now - s.last_seen > idle:
                del self._s[t]
