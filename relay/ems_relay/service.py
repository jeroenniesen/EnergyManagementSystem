"""Relay core: enrolment, invites, Mini revocation and tunnel authentication.

Every rejection returns the same opaque reason. Details go to the log (never keys, signatures,
invite codes or tokens).
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import time
from typing import TYPE_CHECKING, Any

from . import crypto
from .config import RelayConfig
from .ratelimit import RateLimiter
from .store import AuditEvent, Invite, Mini, MiniIdTaken, Store, StoreError
from .tunnel import TunnelDenied

if TYPE_CHECKING:
    from .tunnel import TunnelHub

log = logging.getLogger(__name__)

NONCE_TTL_S = 2 * crypto.SIGNATURE_WINDOW_S
TUNNEL_PURPOSE = "tunnel"
_AUTH_PARAM = re.compile(r"\s*([a-z_]+)=([A-Za-z0-9_-]{1,128})\s*")


class EnrollError(Exception):
    """Uniform enrolment failure (bad, used, expired or revoked code; bad proof)."""


class RateLimited(Exception):
    pass


class Unavailable(Exception):
    """The store is unreachable; the caller fails closed (503)."""


def parse_tunnel_auth(header: str) -> dict[str, str] | None:
    """``EMS-Ed25519 mini_id=…, ts=…, nonce=…, sig=…`` → its fields, or None if malformed."""
    scheme, _, rest = (header or "").partition(" ")
    if scheme != "EMS-Ed25519" or len(rest) > 512:
        return None
    out: dict[str, str] = {}
    for part in rest.split(","):
        m = _AUTH_PARAM.fullmatch(part)
        if m is None or m.group(1) in out:
            return None
        out[m.group(1)] = m.group(2)
    return out if set(out) == {"mini_id", "ts", "nonce", "sig"} else None


def ip_key(address: str | None) -> str:
    """Rate-limit key for a client address: the IPv4 address, or the IPv6 /64."""
    if not address:
        return "?"
    host = address
    if address.count(":") == 1 or (address.startswith("[") and "]:" in address):
        host = address.rsplit(":", 1)[0]
    host = host.strip("[]")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return host[:64]
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return str(ip)


class RelayService:
    def __init__(
        self,
        cfg: RelayConfig,
        store: Store,
        clock=time.time,
    ):
        self.cfg = cfg
        self.store = store
        self.clock = clock
        self.hub: TunnelHub | None = None  # set by ``serve``; closes tunnels on revocation
        self._minis: dict[str, Mini] = {}
        self._lock = asyncio.Lock()  # enrol, revoke and refresh see a consistent Mini list
        self._seen: dict[str, float] = {}
        self.enroll_ip = RateLimiter(10, 3600)
        self.enroll_fail_ip = RateLimiter(5, 3600)
        self.enroll_global = RateLimiter(100, 3600)  # counts verified attempts only
        self.login_fail_ip = RateLimiter(30, 600)
        self.login_mini = RateLimiter(20, 600)

    # cache ------------------------------------------------------------------------------

    async def refresh_minis(self) -> None:
        """Reload Minis from the store; tunnels of Minis revoked elsewhere (CLI) are closed.

        On a store failure the previous list stays in use, so connected Minis keep working
        through a short outage; new logins still need the store (nonces).
        """
        async with self._lock:
            try:
                minis = await self.store.list_minis()
            except StoreError:
                log.warning("store unavailable; using cached minis")
                minis = None
            if minis is not None:
                self._minis = {m.mini_id: m for m in minis}
            if self.hub is not None:
                for mini_id in self.hub.connected():
                    if self.active_mini(mini_id) is None:
                        self.hub.drop(mini_id)

    def active_mini(self, mini_id: str) -> Mini | None:
        m = self._minis.get(mini_id)
        return m if m is not None and m.active else None

    async def _get_mini(self, mini_id: str) -> Mini | None:
        """Any known Mini, revoked ones included."""
        if not crypto.MINI_ID_RE.fullmatch(mini_id or ""):
            return None
        m = self._minis.get(mini_id)
        if m is None:
            try:
                m = await self.store.get_mini(mini_id)
            except StoreError as exc:
                raise Unavailable from exc
            if m is not None:
                self._minis.setdefault(mini_id, m)
        return m

    async def _audit(self, actor: str, action: str, target: str = "", detail: str = "") -> None:
        try:
            await self.store.append_audit(AuditEvent(self.clock(), actor, action, target, detail))
        except StoreError:
            log.error("audit write failed", extra={"action": action, "target": target})

    # invites ------------------------------------------------------------------------------

    async def create_invite(self, note: str = "", hours: int | None = None,
                            actor: str = "cli") -> tuple[str, Invite]:
        hours = hours or self.cfg.invite_ttl_hours
        if not 1 <= hours <= 168:
            raise ValueError("hours must be 1..168")
        code = crypto.new_invite_code()
        now = self.clock()
        inv = Invite(crypto.invite_hash(code), now, now + hours * 3600, note[:200], actor)
        await self.store.create_invite(inv)
        await self._audit(actor, "invite.created", inv.code_hash[:12], note[:200])
        return code, inv

    async def revoke_invite(self, hash_prefix: str, actor: str = "cli") -> bool:
        prefix = hash_prefix.lower()
        if len(prefix) < 8:
            raise ValueError("give at least 8 characters of the invite id")
        matches = [i for i in await self.store.list_invites() if i.code_hash.startswith(prefix)]
        if len(matches) != 1:
            return False
        ok = await self.store.revoke_invite(matches[0].code_hash, self.clock())
        if ok:
            await self._audit(actor, "invite.revoked", matches[0].code_hash[:12])
        return ok

    # enrolment ----------------------------------------------------------------------------

    async def enroll(self, *, invite: str, public_key: str, ts: Any, nonce: str, signature: str,
                     client_ip: str) -> dict[str, Any]:
        key = ip_key(client_ip)
        if self.enroll_fail_ip.blocked(key) or not self.enroll_ip.hit(key):
            raise RateLimited
        code_hash = crypto.invite_hash(invite)
        # Proof of possession: the Mini signs the invite hash with the key it enrols.
        try:
            req = crypto.SignedRequest("enroll", "-", crypto.parse_ts(ts), nonce, signature,
                                       digest=code_hash)
            crypto.verify(req, public_key, now=self.clock())
        except (ValueError, crypto.SignatureError):
            self.enroll_fail_ip.hit(key)
            log.info("enroll rejected: proof", extra={"ip": key})
            raise EnrollError from None
        if not self.enroll_global.hit("*"):
            raise RateLimited
        async with self._lock:
            try:
                if not await self.store.use_nonce("enroll", nonce, self.clock() + NONCE_TTL_S):
                    self.enroll_fail_ip.hit(key)
                    raise EnrollError
                active = sum(1 for m in await self.store.list_minis() if m.active)
                if active >= self.cfg.max_minis:
                    log.warning("enroll rejected: max minis reached", extra={"max": active})
                    raise EnrollError
                now = self.clock()
                for _ in range(3):
                    mini = Mini(crypto.new_mini_id(), public_key, now)
                    try:
                        claimed = await self.store.claim_invite(code_hash, mini, now)
                        break
                    except MiniIdTaken:
                        continue
                else:
                    raise Unavailable
            except StoreError as exc:
                raise Unavailable from exc
            if not claimed:
                self.enroll_fail_ip.hit(key)
                log.info("enroll rejected: invite", extra={"ip": key})
                raise EnrollError
            self._minis[mini.mini_id] = mini
        await self._audit("enroll", "mini.enrolled", mini.mini_id, f"invite {code_hash[:12]}")
        log.info("mini enrolled", extra={"mini_id": mini.mini_id})
        return {
            "mini_id": mini.mini_id,
            "hostname": self.cfg.mini_hostname(mini.mini_id),
            "relay": {"hostname": self.cfg.relay_hostname},
        }

    # revocation ---------------------------------------------------------------------------

    async def revoke_mini(self, mini_id: str, actor: str = "cli") -> bool:
        async with self._lock:
            ok = await self.store.revoke_mini(mini_id, self.clock())
            if ok:
                m = self._minis.get(mini_id)
                if m is not None:
                    m.revoked_at = self.clock()
                if self.hub is not None:
                    self.hub.drop(mini_id)
        if ok:
            await self._audit(actor, "mini.revoked", mini_id)
        return ok

    # tunnel ---------------------------------------------------------------------------

    async def authenticate_tunnel(self, header: str, client_ip: str) -> str:
        """The Mini id of a signed control connection, or ``TunnelDenied``.

        401 for anything unproven; 403 ``revoked`` only after a valid signature of a revoked
        Mini, so nobody but that Mini can make it believe it was removed.
        """
        ip = ip_key(client_ip)
        now = self.clock()
        if self.login_fail_ip.blocked(ip):
            raise TunnelDenied(429, "rate_limited")
        fields = parse_tunnel_auth(header)
        mini_id = fields["mini_id"] if fields else ""

        def fail(why: str) -> TunnelDenied:
            self.login_fail_ip.hit(ip)
            log.info("tunnel login rejected", extra={"why": why, "ip": ip,
                                                     "mini_id": mini_id[:12]})
            return TunnelDenied(401, "bad_signature", relay_time=int(now))

        if fields is None:
            raise fail("header")
        try:
            mini = await self._get_mini(mini_id)
        except Unavailable:
            raise TunnelDenied(503, "unavailable") from None
        if mini is None:
            raise fail("unknown")
        try:
            req = crypto.SignedRequest(TUNNEL_PURPOSE, mini_id, crypto.parse_ts(fields["ts"]),
                                       fields["nonce"], fields["sig"])
            crypto.verify(req, mini.public_key, now=now)
        except (ValueError, crypto.SignatureError) as exc:
            raise fail(str(exc)) from None
        # Counted only for valid signatures: forged attempts in a Mini's name must not lock
        # that Mini out (they count against the sender's IP above).
        if not self.login_mini.hit(mini_id):
            raise TunnelDenied(429, "rate_limited")
        if not mini.active:
            log.info("tunnel login of a revoked mini", extra={"mini_id": mini_id})
            raise TunnelDenied(403, "revoked")
        try:
            fresh = await self.store.use_nonce(mini_id, req.nonce, now + NONCE_TTL_S)
        except StoreError:
            raise TunnelDenied(503, "unavailable") from None
        if not fresh:
            raise fail("nonce replay")
        self._seen[mini_id] = now
        return mini_id

    # housekeeping -------------------------------------------------------------------------

    async def flush_last_seen(self) -> None:
        if self.hub is not None:
            now = self.clock()
            for mini_id in self.hub.connected():
                self._seen[mini_id] = now
        seen, self._seen = self._seen, {}
        try:
            await self.store.set_last_seen(seen)
        except StoreError:
            for k, v in seen.items():
                self._seen.setdefault(k, v)

    def online(self) -> dict[str, float]:
        """mini_id → last seen: the store's value, or a tunnel login or flush of this process."""
        out = {m.mini_id: m.last_seen_at or 0.0 for m in self._minis.values()}
        out.update(self._seen)
        return out
