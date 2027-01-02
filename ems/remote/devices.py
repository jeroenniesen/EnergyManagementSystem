"""Paired phones: one-time pairing codes, device tokens and signed requests (#503).

The contract is ``docs/remote-pairing.md``. In short:

- an admin (password session, LAN) creates a **pairing code**: 128-bit, single use, 10 minutes,
  stored hashed;
- the app claims a **device token** with that code over the LAN and registers the public half of a
  P-256 key that lives in its Secure Enclave;
- every request with a device token carries an ECDSA signature over method, path, a timestamp, a
  nonce and the body hash. A token copied off the phone is useless without the key.

Device tokens are VIEW-scoped, expire 90 days after pairing or the last renewal, after 14 days
unused, and are revocable per device; at most five per user. They live in their own tables in the
auth database (next to ``users``, so a disabled user's devices stop working at once).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import re
import secrets
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import aiosqlite
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

from ems.storage.auth import Principal
from ems.storage.sqlite_guard import run_pragma

PAIRING_TTL = timedelta(minutes=10)
DEVICE_TTL = timedelta(days=90)
DEVICE_IDLE = timedelta(days=14)
MAX_DEVICES_PER_USER = 5
SKEW_S = 300
NONCE_TTL_S = 2 * SKEW_S
SIGNATURE_HEADER = "x-ems-signature"
DOMAIN = "ems-device/v1"
DEVICE_KIND = "device"
DEVICE_TIER = "view"
_LAST_USED_THROTTLE = timedelta(minutes=5)
_CODE_RE = re.compile(r"[A-Z2-9]{26}")
_NAME_MAX = 64
# Claim failures (wrong, used or expired codes): a small global budget; the codes are 128-bit, so
# this only keeps a guessing loop from hammering the database.
CLAIM_FAILURES = 20
CLAIM_WINDOW_S = 600.0

_DDL = (
    """
    CREATE TABLE IF NOT EXISTS remote_pairing_codes (
      code_hash  TEXT PRIMARY KEY,
      user_id    INTEGER NOT NULL REFERENCES users(id),
      created_at TEXT NOT NULL,
      expires_at TEXT NOT NULL,
      used_at    TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS remote_devices (
      id           TEXT PRIMARY KEY,
      user_id      INTEGER NOT NULL REFERENCES users(id),
      name         TEXT NOT NULL,
      token_hash   TEXT NOT NULL UNIQUE,
      public_key   BLOB NOT NULL,
      created_at   TEXT NOT NULL,
      renewed_at   TEXT NOT NULL,
      expires_at   TEXT NOT NULL,
      last_used_at TEXT,
      revoked_at   TEXT
    )
    """,
)
# #502 (docs/relay-push.md §2): a paired phone's registration for push through the relay.
_PUSH_COLUMNS = (("push_token", "TEXT"), ("push_env", "TEXT"), ("push_topic", "TEXT"),
                 ("push_key", "BLOB"), ("push_handle", "TEXT"),
                 ("push_alerts", "INTEGER"), ("push_tips", "INTEGER"))
_PUSH_CLEAR = ("push_token = NULL, push_env = NULL, push_topic = NULL, push_key = NULL, "
               "push_handle = NULL, push_alerts = NULL, push_tips = NULL")
# Only these paired-phone POSTs carry a signed body on the LAN.
OPTIONS_PATH = "/api/battery-options"
PREFERENCES_PATH = "/api/plan-preferences"
REMINDER_PATH = "/api/push/reminder"
DEVICE_BODY_PATHS = frozenset({
    "/api/remote/devices/self/push", OPTIONS_PATH, PREFERENCES_PATH, REMINDER_PATH,
})
# Homeowner review gap 2: battery control from a paired phone, away from home. Only these routes,
# only for a phone the admin allowed to control. Plan preferences also require admin. The body
# is signed like DEVICE_BODY_PATHS. POST /api/override is further limited to REMOTE_INTENTS.
REMOTE_CONTROL_ROUTES = frozenset({
    ("POST", PREFERENCES_PATH),
    ("POST", OPTIONS_PATH),
    ("POST", "/api/override"),
    ("POST", "/api/override/must-charge"),
    ("DELETE", "/api/override/must-charge"),
})
REMOTE_CONTROL_BODY_PATHS = frozenset({
    "/api/override", "/api/override/must-charge", OPTIONS_PATH, PREFERENCES_PATH,
})
# POST /api/override from a phone: hold the battery full, or clear (back to the plan). Never
# export, discharge or a raw grid charge; "charge now" is the bounded must-charge route instead
# (target ≥ floor + 5 %, deadline ≤ 24 h, the planner picks the cheapest slots).
REMOTE_INTENTS = frozenset({"hold_reserve"})
MAX_SIGNED_BODY = 2048

# Only calls made by the native app. Never a browser session, a general admin
# token, pairing, token issuance, user management, software updates or backups.
PHONE_READS = frozenset({
    "/api/system/software",
    "/api/settings", "/api/settings/diagnostics", "/api/settings/house",
    "/api/devices", "/api/plugs", "/api/car/trial-export", "/api/car/plan",
    "/api/audit", "/api/sky", "/api/push/status", "/health/ready",
})
PHONE_WRITES = frozenset({
    ("POST", "/api/system/software/approval"),  # signed local admin only, blocked on the relay
    ("POST", "/api/settings"), ("POST", "/api/settings/house"),
    ("POST", "/api/settings/house/peblar"), ("POST", "/api/settings/tibber-vehicle"),
    ("POST", "/api/settings/plugs"), ("POST", "/api/settings/plugs/command"),
    ("POST", "/api/setup/discover"), ("POST", "/api/notifications/read"),
    ("POST", "/api/car/soc"), ("PUT", "/api/car/next-trip"), ("DELETE", "/api/car/next-trip"),
    ("POST", "/api/push/devices"), ("DELETE", "/api/push/devices"), ("POST", "/api/push/test"),
    ("POST", "/api/chat"), ("POST", "/api/remote/devices/self/push"),
    ("DELETE", "/api/remote/devices/self/push"), ("POST", "/api/remote/devices/self/push/test"),
})
PHONE_ROUTES = PHONE_WRITES | frozenset(("GET", path) for path in PHONE_READS)
# Keep bodyless methods bodyless, even on a fully approved phone.
PHONE_BODY_ROUTES = PHONE_WRITES - {
    ("POST", "/api/remote/devices/self/push/test"), ("DELETE", "/api/remote/devices/self/push"),
    ("DELETE", "/api/car/next-trip"), ("POST", "/api/setup/discover"),
}
PHONE_BODY_LIMIT = 65536
LARGE_PHONE_PATHS = frozenset({
    "/api/settings", "/api/settings/house", "/api/settings/house/peblar",
    "/api/settings/tibber-vehicle", "/api/settings/plugs", "/api/chat", "/api/notifications/read",
})
# Corresponds to InstallationField, InstallationChoice, vacation and CarStore.
# Neither credentials nor general server settings can be written through this route.
PHONE_SETTINGS = frozenset({
    "ev.battery_kwh", "ev.car_id", "ev.soc_source", "ev.schedule", "ev.advice_enabled",
    "ev.tibber_smart_charging", "control.car_charging_battery_mode", "control.car_discharge_w",
    "strategy.nightly_full", "battery.usable_kwh", "battery.min_reserve_soc",
    "battery.night_reserve_kwh", "planner.max_daily_grid_charge_kwh",
    "control.operational", "control.dry_run", "site.kwp", "site.tilt", "site.azimuth",
    "prices.supplier_markup_eur_per_kwh", "grid_fees.import_fee_eur_per_kwh",
    "grid_fees.export_fee_eur_per_kwh", "prices.fixed_feed_in_eur_per_kwh",
    "prices.export_price_model", "away.start", "away.end", "away.pause_car_advice",
})
PHONE_LIMITS = ({"control.grid_fuse", "control.grid_limit_w", "ev.circuit_a"},
                {"ev.charger_kw", "house.charger_load_balancing"})


def can_manage_phone(principal) -> bool:
    return bool(principal and getattr(principal, "kind", None) == DEVICE_KIND
                and getattr(principal, "device_id", None)
                and getattr(principal, "role", None) == "admin"
                and getattr(principal, "phone_management", False) is True)


class PairingError(Exception):
    """A refused claim. ``code`` is safe to return: invalid_request, invalid_code,
    too_many_devices or rate_limited."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class DeviceAuthError(Exception):
    """A refused device request; ``detail`` is the contract's 401 code."""

    def __init__(self, detail: str, *, server_time: int | None = None):
        super().__init__(detail)
        self.detail = detail
        self.server_time = server_time

    def body(self) -> dict[str, Any]:
        out: dict[str, Any] = {"detail": self.detail}
        if self.server_time is not None:
            out["server_time"] = self.server_time
        return out


def _hash(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _b64u_decode(s: str) -> bytes:
    if not re.fullmatch(r"[A-Za-z0-9_-]*", s):
        raise ValueError("not base64url")
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def new_pairing_code() -> str:
    """26 characters of RFC 4648 base32 (A-Z, 2-7) over 16 random bytes: 128 bits."""
    return base64.b32encode(secrets.token_bytes(16)).decode("ascii").rstrip("=")


def signing_message(device_id: str, method: str, path: str, ts: int, nonce: str,
                    body: bytes = b"") -> bytes:
    return "\n".join([DOMAIN, device_id, method.upper(), path, str(ts), nonce,
                      hashlib.sha256(body).hexdigest()]).encode("utf-8")


def _flag(value: Any) -> bool | None:
    return None if value is None else bool(value)


def parse_signature_header(value: str) -> tuple[int, str, str]:
    """``v1 ts=<unix>, nonce=<b64url>, sig=<b64url>`` -> (ts, nonce, sig). ValueError otherwise."""
    version, _, rest = value.strip().partition(" ")
    if version != "v1":
        raise ValueError("unsupported signature version")
    fields: dict[str, str] = {}
    for part in rest.split(","):
        key, sep, val = part.strip().partition("=")
        if not sep or key in fields or key not in ("ts", "nonce", "sig"):
            raise ValueError("bad signature header")
        fields[key] = val
    if set(fields) != {"ts", "nonce", "sig"} or not re.fullmatch(r"\d{1,12}", fields["ts"]):
        raise ValueError("bad signature header")
    if len(_b64u_decode(fields["nonce"])) != 16 or not 8 <= len(fields["sig"]) <= 200:
        raise ValueError("bad signature header")
    return int(fields["ts"]), fields["nonce"], fields["sig"]


def load_public_key(x963: bytes) -> ec.EllipticCurvePublicKey:
    if len(x963) != 65 or x963[0] != 4:
        raise ValueError("expected an uncompressed P-256 point")
    return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), x963)


def wire_path(scope: Mapping[str, Any]) -> str:
    """The path and query exactly as they came in (what the app signed)."""
    raw = scope.get("raw_path") or scope.get("path", "").encode("utf-8")
    path = raw.decode("latin-1") if isinstance(raw, bytes) else str(raw)
    query = scope.get("query_string") or b""
    return path + ("?" + query.decode("latin-1") if query else "")


@dataclass(frozen=True)
class Device:
    id: str
    user_id: int
    name: str
    created_at: str
    expires_at: str
    last_used_at: str | None


class _Nonces:
    """Nonces seen in the last ``NONCE_TTL_S`` per device; each works once. In memory: after a
    restart a request captured in the last five minutes could be replayed once — it would still
    need to come through TLS that ends on this Mini."""

    def __init__(self, clock: Callable[[], float]):
        self._clock = clock
        self._seen: dict[tuple[str, str], float] = {}

    def fresh(self, device_id: str, nonce: str) -> bool:
        now = self._clock()
        if len(self._seen) >= 10_000:  # drop what can no longer be replayed
            self._seen = {k: t for k, t in self._seen.items() if now - t < NONCE_TTL_S}
        key = (device_id, nonce)
        t = self._seen.get(key)
        if t is not None and now - t < NONCE_TTL_S:
            return False
        self._seen[key] = now
        return True


class DeviceStore:
    def __init__(self, db_path: str, *, clock: Callable[[], float] = time.time):
        self.db_path = db_path
        self._clock = clock
        self._nonces = _Nonces(clock)
        self._claim_failures: dict[str, list[float]] = {}  # per client address
        self._lock = asyncio.Lock()
        self._ready = False

    def _now(self) -> datetime:
        return datetime.fromtimestamp(self._clock(), UTC)

    async def _connect(self) -> aiosqlite.Connection:
        db = await aiosqlite.connect(self.db_path, isolation_level=None)
        db.row_factory = aiosqlite.Row
        await run_pragma(db, "PRAGMA busy_timeout=5000")
        if not self._ready:
            for ddl in _DDL:
                await db.execute(ddl)
            cur = await db.execute("PRAGMA table_info(remote_devices)")
            have = {r[1] for r in await cur.fetchall()}
            for name, kind in (*_PUSH_COLUMNS, ("control", "INTEGER"), ("management", "INTEGER")):
                if name not in have:
                    await db.execute(f"ALTER TABLE remote_devices ADD COLUMN {name} {kind}")
            # Re-enabling or promoting the owner cannot restore an old grant. This
            # runs in the account update transaction, including during a downgrade.
            await db.execute("""
                CREATE TRIGGER IF NOT EXISTS revoke_phone_management
                AFTER UPDATE OF role, disabled ON users
                WHEN (OLD.role = 'admin' AND NEW.role <> 'admin')
                     OR NEW.role = 'reader' OR NEW.disabled = 1
                BEGIN
                    UPDATE remote_devices SET management = 0, control = NULL
                    WHERE user_id = NEW.id;
                END
            """)
            self._ready = True
        return db

    # pairing codes ----------------------------------------------------------------------------

    async def create_pairing_code(self, user_id: int) -> tuple[str, datetime]:
        code = new_pairing_code()
        now = self._now()
        expires = now + PAIRING_TTL
        async with self._lock:
            db = await self._connect()
            try:
                # Expired codes go, and so does this user's unused one: a new QR replaces the
                # last, so each user has at most one pending code (any user may mint them).
                await db.execute("DELETE FROM remote_pairing_codes WHERE expires_at < ? OR "
                                 "(user_id = ? AND used_at IS NULL)", (now.isoformat(), user_id))
                await db.execute(
                    "INSERT INTO remote_pairing_codes (code_hash, user_id, created_at, expires_at)"
                    " VALUES (?,?,?,?)", (_hash(code), user_id, now.isoformat(),
                                          expires.isoformat()))
            finally:
                await db.close()
        return code, expires

    def _claim_budget_left(self, client: str) -> bool:
        """Failed claims are limited per client address, so one noisy device on the LAN cannot
        block pairing for everyone (the 128-bit code is what stops guessing)."""
        now = self._clock()
        for key in list(self._claim_failures):
            kept = [t for t in self._claim_failures[key] if now - t < CLAIM_WINDOW_S]
            if kept:
                self._claim_failures[key] = kept
            else:
                del self._claim_failures[key]
        return len(self._claim_failures.get(client, ())) < CLAIM_FAILURES

    def _claim_failed(self, client: str) -> None:
        self._claim_failures.setdefault(client, []).append(self._clock())

    async def claim(self, code: Any, name: Any, public_key_b64: Any,
                    client: str = "") -> tuple[Device, str]:
        """Use a pairing code once and register a device. Returns the device and its token.
        ``client`` is the caller's address, for the failure budget."""
        if not self._claim_budget_left(client):
            raise PairingError("rate_limited")
        if not (isinstance(code, str) and isinstance(name, str)
                and isinstance(public_key_b64, str)):
            raise PairingError("invalid_request")
        name = name.strip()
        if not 1 <= len(name) <= _NAME_MAX or not name.isprintable():
            raise PairingError("invalid_request")
        try:
            raw_key = base64.b64decode(public_key_b64, validate=True)
            load_public_key(raw_key)
        except ValueError:
            raise PairingError("invalid_request") from None
        code = re.sub(r"[\s-]", "", code).upper()
        if not _CODE_RE.fullmatch(code):
            self._claim_failed(client)
            raise PairingError("invalid_code")
        now = self._now()
        token = secrets.token_urlsafe(32)
        device_id = "d_" + secrets.token_hex(8)
        async with self._lock:
            db = await self._connect()
            try:
                await db.execute("BEGIN IMMEDIATE")
                try:
                    cur = await db.execute(
                        "SELECT p.user_id, u.disabled FROM remote_pairing_codes p "
                        "JOIN users u ON u.id = p.user_id "
                        "WHERE p.code_hash = ? AND p.used_at IS NULL AND p.expires_at > ?",
                        (_hash(code), now.isoformat()))
                    row = await cur.fetchone()
                    if row is None or row["disabled"]:
                        await db.execute("ROLLBACK")
                        self._claim_failed(client)
                        raise PairingError("invalid_code")
                    user_id = int(row["user_id"])
                    await db.execute("UPDATE remote_pairing_codes SET used_at = ? "
                                     "WHERE code_hash = ?", (now.isoformat(), _hash(code)))
                    cur = await db.execute(
                        "SELECT COUNT(*) FROM remote_devices WHERE user_id = ? AND revoked_at "
                        "IS NULL AND expires_at > ? AND COALESCE(last_used_at, renewed_at) > ?",
                        (user_id, now.isoformat(), (now - DEVICE_IDLE).isoformat()))
                    if (await cur.fetchone())[0] >= MAX_DEVICES_PER_USER:
                        await db.execute("COMMIT")  # the code is spent either way
                        raise PairingError("too_many_devices")
                    expires = now + DEVICE_TTL
                    await db.execute(
                        "INSERT INTO remote_devices (id, user_id, name, token_hash, public_key, "
                        "created_at, renewed_at, expires_at) VALUES (?,?,?,?,?,?,?,?)",
                        (device_id, user_id, name, _hash(token), raw_key, now.isoformat(),
                         now.isoformat(), expires.isoformat()))
                    await db.execute("COMMIT")
                except PairingError:
                    raise
                except BaseException:
                    await db.execute("ROLLBACK")
                    raise
            finally:
                await db.close()
        return Device(device_id, user_id, name, now.isoformat(), expires.isoformat(), None), token

    # signed requests ------------------------------------------------------------------------

    async def authenticate(self, token: str, scope: Mapping[str, Any],
                           headers: Mapping[str, str],
                           body: bytes | None = None) -> Principal | None:
        """The principal for a device token with a valid signature; None when ``token`` is not a
        device token at all (so other credential kinds can be tried); DeviceAuthError when it is
        one but the request must be refused."""
        now = self._now()
        db = await self._connect()
        try:
            cur = await db.execute(
                "SELECT d.*, u.username, u.role, u.disabled FROM remote_devices d "
                "JOIN users u ON u.id = d.user_id WHERE d.token_hash = ?", (_hash(token),))
            row = await cur.fetchone()
            if row is None:
                return None
            if row["revoked_at"] is not None or row["disabled"]:
                raise DeviceAuthError("device_revoked")
            idle_ref = datetime.fromisoformat(row["last_used_at"] or row["renewed_at"])
            if datetime.fromisoformat(row["expires_at"]) <= now or now - idle_ref > DEVICE_IDLE:
                raise DeviceAuthError("device_expired")
            self._verify(row, scope, headers, body)
            if row["last_used_at"] is None or \
                    now - datetime.fromisoformat(row["last_used_at"]) > _LAST_USED_THROTTLE:
                await db.execute("UPDATE remote_devices SET last_used_at = ? WHERE id = ?",
                                 (now.isoformat(), row["id"]))
        finally:
            await db.close()
        return Principal(user_id=row["user_id"], username=row["username"], role=row["role"],
                         token_id=-1, kind=DEVICE_KIND, token_tier=DEVICE_TIER,
                         device_id=row["id"], remote_control=bool(row["control"]) or (
                             row["role"] == "admin" and row["management"] == 1),
                         phone_management=row["role"] == "admin" and row["management"] == 1,
                         device_name=row["name"])

    def _verify(self, row, scope: Mapping[str, Any], headers: Mapping[str, str],
                body: bytes | None = None) -> None:
        server_time = int(self._clock())
        bad = DeviceAuthError("bad_signature", server_time=server_time)
        try:
            ts, nonce, sig = parse_signature_header(headers.get(SIGNATURE_HEADER, ""))
            signature = _b64u_decode(sig)
        except ValueError:
            raise bad from None
        # Device requests carry no body, except on DEVICE_BODY_PATHS, whose body the access
        # middleware has read (capped) and hands over: the signature then covers it.
        if body is None:
            length = headers.get("content-length", "0").strip() or "0"
            if length != "0" or "transfer-encoding" in headers:
                raise bad
        elif (scope.get("path") not in DEVICE_BODY_PATHS | REMOTE_CONTROL_BODY_PATHS
              and (scope.get("method"), scope.get("path")) not in PHONE_BODY_ROUTES):
            raise bad
        if abs(server_time - ts) > SKEW_S:
            raise bad
        msg = signing_message(row["id"], scope.get("method", "GET"), wire_path(scope), ts, nonce,
                              body or b"")
        try:
            load_public_key(bytes(row["public_key"])).verify(signature, msg,
                                                            ec.ECDSA(hashes.SHA256()))
        except (InvalidSignature, ValueError):
            raise bad from None
        if not self._nonces.fresh(row["id"], nonce):
            raise bad

    # push through the relay (#502) ------------------------------------------------------------

    async def set_push(self, device_id: str, *, token: str, env: str, topic: str, key: bytes,
                       handle: str, alerts: bool | None = None,
                       tips: bool | None = None) -> str | None:
        """Store the phone's registration; returns the handle it replaces (to drop at the relay)
        when that differs. The relay has one handle per APNs token, so a re-paired phone's older
        device row (same token or handle) gives its registration up here."""
        db = await self._connect()
        try:
            cur = await db.execute("SELECT push_handle FROM remote_devices WHERE id = ?",
                                   (device_id,))
            row = await cur.fetchone()
            await db.execute(
                f"UPDATE remote_devices SET {_PUSH_CLEAR} "
                "WHERE id <> ? AND (push_token = ? OR push_handle = ?)",
                (device_id, token, handle))
            await db.execute(
                "UPDATE remote_devices SET push_token = ?, push_env = ?, push_topic = ?, "
                "push_key = ?, push_handle = ?, push_alerts = ?, push_tips = ? "
                "WHERE id = ? AND revoked_at IS NULL",
                (token, env, topic, key, handle, None if alerts is None else int(alerts),
                 None if tips is None else int(tips), device_id))
        finally:
            await db.close()
        old = row["push_handle"] if row else None
        return old if old and old != handle else None

    async def clear_push(self, device_id: str) -> str | None:
        """Forget a phone's push registration; returns its relay handle when no other device row
        still uses it (only then may the relay drop it)."""
        db = await self._connect()
        try:
            cur = await db.execute("SELECT push_handle FROM remote_devices WHERE id = ?",
                                   (device_id,))
            row = await cur.fetchone()
            await db.execute(f"UPDATE remote_devices SET {_PUSH_CLEAR} WHERE id = ?",
                             (device_id,))
            handle = row["push_handle"] if row else None
            if handle:
                cur = await db.execute("SELECT 1 FROM remote_devices WHERE push_handle = ?",
                                       (handle,))
                if await cur.fetchone() is not None:
                    handle = None
        finally:
            await db.close()
        return handle

    async def drop_handle(self, handle: str) -> None:
        """The relay says the phone's token is dead: forget that registration."""
        db = await self._connect()
        try:
            await db.execute(f"UPDATE remote_devices SET {_PUSH_CLEAR} WHERE push_handle = ?",
                             (handle,))
        finally:
            await db.close()

    async def push_targets(self) -> list[dict[str, Any]]:
        """Paired phones registered for relay push that may still use their token."""
        now = self._now()
        db = await self._connect()
        try:
            cur = await db.execute(
                "SELECT d.id, d.push_token, d.push_key, d.push_handle, d.push_alerts, "
                "d.push_tips FROM remote_devices d "
                "JOIN users u ON u.id = d.user_id WHERE d.revoked_at IS NULL "
                "AND COALESCE(u.disabled, 0) = 0 "
                "AND d.push_handle IS NOT NULL AND d.push_key IS NOT NULL AND d.expires_at > ? "
                "AND COALESCE(d.last_used_at, d.renewed_at) > ?",
                (now.isoformat(), (now - DEVICE_IDLE).isoformat()))
            rows = await cur.fetchall()
        finally:
            await db.close()
        out: dict[str, dict[str, Any]] = {}
        for r in rows:  # one push per handle, whatever happened to the rows
            out.setdefault(r["push_handle"], {"device_id": r["id"], "token": r["push_token"],
                                              "key": bytes(r["push_key"]),
                                              "handle": r["push_handle"],
                                              "alerts": _flag(r["push_alerts"]),
                                              "tips": _flag(r["push_tips"])})
        return list(out.values())

    # self-service ---------------------------------------------------------------------------

    async def renew(self, device_id: str) -> str:
        now = self._now()
        expires = (now + DEVICE_TTL).isoformat()
        db = await self._connect()
        try:
            await db.execute("UPDATE remote_devices SET renewed_at = ?, expires_at = ? "
                             "WHERE id = ? AND revoked_at IS NULL",
                             (now.isoformat(), expires, device_id))
        finally:
            await db.close()
        return expires

    async def revoke(self, device_id: str, *, user_id: int | None = None) -> bool:
        db = await self._connect()
        try:
            sql = "UPDATE remote_devices SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL"
            args: tuple = (self._now().isoformat(), device_id)
            if user_id is not None:
                sql += " AND user_id = ?"
                args += (user_id,)
            cur = await db.execute(sql, args)
            return cur.rowcount > 0
        finally:
            await db.close()

    async def list_devices(self, user_id: int | None = None) -> list[dict[str, Any]]:
        """Paired phones that are not revoked: all of them, or only ``user_id``'s."""
        db = await self._connect()
        try:
            sql = ("SELECT d.id, d.name, u.username, d.created_at, d.last_used_at, d.expires_at, "
                   "d.renewed_at, d.control, d.management, u.role FROM remote_devices d "
                   "JOIN users u ON u.id = d.user_id "
                   "WHERE d.revoked_at IS NULL")
            args: tuple = ()
            if user_id is not None:
                sql += " AND d.user_id = ?"
                args = (user_id,)
            cur = await db.execute(sql + " ORDER BY d.created_at", args)
            rows = [dict(r) for r in await cur.fetchall()]
        finally:
            await db.close()
        now = self._now()
        for r in rows:
            idle_ref = datetime.fromisoformat(r["last_used_at"] or r["renewed_at"])
            r["expired"] = (datetime.fromisoformat(r["expires_at"]) <= now
                            or now - idle_ref > DEVICE_IDLE)
            r["control"] = bool(r["control"])
            admin = r.pop("role") == "admin"
            grant = r.pop("management")
            if user_id is None and (admin or grant):
                r["management"] = bool(grant)
            del r["renewed_at"]
        return rows

    async def set_management(self, device_id: str, enabled: bool) -> bool:
        """One paired phone only. Re-check the current owner on every signed request."""
        db = await self._connect()
        try:
            now = self._now()
            cur = await db.execute(
                """UPDATE remote_devices SET management = ?
                   WHERE id = ? AND revoked_at IS NULL AND
                   (? = 0 OR (expires_at > ? AND coalesce(last_used_at, renewed_at) >= ?
                   AND user_id IN (SELECT id FROM users
                                   WHERE role='admin' AND coalesce(disabled, 0)=0)))""",
                (int(enabled), device_id, int(enabled), now.isoformat(),
                 (now - DEVICE_IDLE).isoformat()))
            return cur.rowcount == 1
        finally:
            await db.close()

    async def set_control(self, device_id: str, enabled: bool) -> str:
        """Admin: allow (or stop) battery control from this phone away from home. Returns "ok",
        "not_found" (unknown or removed) or "reader" (a reader may not control, so allowing it
        would only produce refusals)."""
        db = await self._connect()
        try:
            cur = await db.execute(
                "SELECT u.role FROM remote_devices d JOIN users u ON u.id = d.user_id "
                "WHERE d.id = ? AND d.revoked_at IS NULL", (device_id,))
            row = await cur.fetchone()
            if row is None:
                return "not_found"
            if enabled and row["role"] == "reader":
                return "reader"
            await db.execute("UPDATE remote_devices SET control = ? WHERE id = ?",
                             (1 if enabled else None, device_id))
            return "ok"
        finally:
            await db.close()
