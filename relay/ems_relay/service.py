"""Relay core: enrolment, invites, Mini revocation and the frp plugin decisions.

Every rejection returns the same opaque reason. Details go to the log (never keys, signatures,
invite codes or tokens).
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import secrets
import time
from dataclasses import dataclass, field
from typing import Any

from . import crypto
from .config import RelayConfig
from .nginx_map import MapWriter, render
from .ratelimit import RateLimiter
from .store import AuditEvent, Invite, Mini, MiniIdTaken, Store, StoreError

log = logging.getLogger(__name__)

REJECT = "unauthorized"
NONCE_TTL_S = 2 * crypto.SIGNATURE_WINDOW_S
SESSION_IDLE_S = 5 * 60  # frpc pings every 30 s by default
MAX_SESSIONS_PER_MINI = 4
RUN_ID_RE = re.compile(r"[0-9a-f]{8,64}")

# NewProxy fields that must be empty for a Mini's https proxy. Anything frps adds later and that
# is not listed here is ignored, so pin the frps version in the image (#499 container PR).
_EMPTY_PROXY_FIELDS = (
    "custom_domains", "locations", "group", "group_key", "http_user", "http_pwd",
    "host_header_rewrite", "headers", "remote_port", "sk", "multiplexer",
)


class EnrollError(Exception):
    """Uniform enrolment failure (bad, used, expired or revoked code; bad proof)."""


class RateLimited(Exception):
    pass


class Unavailable(Exception):
    """The store is unreachable; the caller fails closed (503 / frp reject)."""


@dataclass
class Session:
    mini_id: str
    login_at: float
    last_ping: float
    proxies: set[str] = field(default_factory=set)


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
        map_writer: MapWriter | None = None,
        clock=time.time,
        bandwidth_limit: str = "2MB",
    ):
        self.cfg = cfg
        self.store = store
        self.map_writer = map_writer or MapWriter(cfg.nginx_map_path, cfg.nginx_reload_cmd)
        self.clock = clock
        self.bandwidth_limit = bandwidth_limit
        self._minis: dict[str, Mini] = {}
        self._lock = asyncio.Lock()  # enrol, revoke and refresh see a consistent Mini list
        self.sessions: dict[str, Session] = {}
        self._seen: dict[str, float] = {}
        self.enroll_ip = RateLimiter(10, 3600)
        self.enroll_fail_ip = RateLimiter(5, 3600)
        self.enroll_global = RateLimiter(100, 3600)  # counts verified attempts only
        self.login_fail_ip = RateLimiter(30, 600)
        self.login_mini = RateLimiter(20, 600)
        self.session_fail_ip = RateLimiter(20, 600)
        self.session_mini = RateLimiter(30, 3600)

    # cache and nginx map ------------------------------------------------------------------

    async def refresh_minis(self) -> None:
        """Reload Minis from the store (picks up CLI revocations), prune idle sessions and
        rewrite the nginx map.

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
            now = self.clock()
            for run_id, s in list(self.sessions.items()):
                if self._active(s.mini_id) is None or now - s.last_ping > SESSION_IDLE_S:
                    del self.sessions[run_id]
            await self._write_map()

    async def _write_map(self) -> None:
        hosts = [self.cfg.mini_hostname(m.mini_id) for m in self._minis.values() if m.active]
        await self.map_writer.write(render(self.cfg.relay_hostname, hosts))

    def _active(self, mini_id: str) -> Mini | None:
        m = self._minis.get(mini_id)
        return m if m is not None and m.active else None

    async def _lookup(self, mini_id: str) -> Mini | None:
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
        return m if m is not None and m.active else None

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
            await self._write_map()
        await self._audit("enroll", "mini.enrolled", mini.mini_id, f"invite {code_hash[:12]}")
        log.info("mini enrolled", extra={"mini_id": mini.mini_id})
        return {
            "mini_id": mini.mini_id,
            "hostname": self.cfg.mini_hostname(mini.mini_id),
            "relay": {
                "hostname": self.cfg.relay_hostname,
                "frp_port": self.cfg.frp_public_port,
                "frp_token": self.cfg.frp_token,
            },
        }

    async def session(self, *, mini_id: str, ts: Any, nonce: str, signature: str,
                      client_ip: str) -> dict[str, Any]:
        """The current connection details for an enrolled Mini, signed by its own key.

        The frp token is relay-wide and can change (a rebuilt relay host makes a new one). A
        Mini whose login is rejected asks again here instead of enrolling again. Unknown,
        revoked, unsigned, stale and replayed requests all get the same EnrollError.
        """
        key = ip_key(client_ip)
        if self.session_fail_ip.blocked(key):
            raise RateLimited
        mini_id = str(mini_id)[:32]
        mini = await self._lookup(mini_id)
        if mini is None:
            self.session_fail_ip.hit(key)
            raise EnrollError
        try:
            req = crypto.SignedRequest("session", mini_id, crypto.parse_ts(ts), nonce, signature)
            crypto.verify(req, mini.public_key, now=self.clock())
        except (ValueError, crypto.SignatureError):
            self.session_fail_ip.hit(key)
            raise EnrollError from None
        if not self.session_mini.hit(mini_id):
            raise RateLimited
        try:
            if not await self.store.use_nonce(mini_id, nonce, self.clock() + NONCE_TTL_S):
                self.session_fail_ip.hit(key)
                raise EnrollError
        except StoreError as exc:
            raise Unavailable from exc
        return {
            "mini_id": mini_id,
            "hostname": self.cfg.mini_hostname(mini_id),
            "relay": {
                "hostname": self.cfg.relay_hostname,
                "frp_port": self.cfg.frp_public_port,
                "frp_token": self.cfg.frp_token,
            },
        }

    # revocation ---------------------------------------------------------------------------

    async def revoke_mini(self, mini_id: str, actor: str = "cli") -> bool:
        async with self._lock:
            ok = await self.store.revoke_mini(mini_id, self.clock())
            if ok:
                m = self._minis.get(mini_id)
                if m is not None:
                    m.revoked_at = self.clock()
                self.sessions = {r: s for r, s in self.sessions.items() if s.mini_id != mini_id}
                await self._write_map()
        if ok:
            await self._audit(actor, "mini.revoked", mini_id)
        return ok

    # frp server plugin --------------------------------------------------------------------

    async def plugin(self, op: str, content: dict[str, Any]) -> dict[str, Any]:
        handler = {
            "Login": self._login,
            "NewProxy": self._new_proxy,
            "CloseProxy": self._close_proxy,
            "Ping": self._ping,
        }.get(op)
        if handler is None:
            return self._reject()
        try:
            return await handler(content)
        except Unavailable:
            log.warning("plugin rejected: store unavailable", extra={"op": op})
        except Exception:
            log.exception("plugin rejected: error", extra={"op": op})
        return self._reject()

    @staticmethod
    def _allow() -> dict[str, Any]:
        return {"reject": False, "unchange": True}

    @staticmethod
    def _reject() -> dict[str, Any]:
        return {"reject": True, "reject_reason": REJECT}

    async def _login(self, c: dict[str, Any]) -> dict[str, Any]:
        ip = ip_key(str(c.get("client_address") or ""))
        if self.login_fail_ip.blocked(ip):
            return self._reject()
        metas = c.get("metas")
        metas = metas if isinstance(metas, dict) else {}
        mini_id = str(metas.get("mini_id", ""))[:32]

        def fail(why: str) -> dict[str, Any]:
            self.login_fail_ip.hit(ip)
            log.info("login rejected", extra={"why": why, "ip": ip, "mini_id": mini_id[:12]})
            return self._reject()

        # frps calls Login *before* it assigns a run_id: a first login has none, a reconnect
        # brings the one it was given. We assign it ourselves so sessions are keyed by an id we
        # chose, and a run_id can never move to another Mini.
        run_id = str(c.get("run_id") or "")
        if run_id and not RUN_ID_RE.fullmatch(run_id):
            return fail("run_id format")
        if c.get("user") != mini_id:
            return fail("user")
        if run_id in self.sessions and self.sessions[run_id].mini_id != mini_id:
            return fail("run_id of another mini")
        mini = await self._lookup(mini_id)
        if mini is None:
            return fail("unknown or revoked")
        if not self.login_mini.hit(mini_id):
            return fail("login rate")
        try:
            req = crypto.SignedRequest(
                "frp-login", mini_id, crypto.parse_ts(metas.get("ts")),
                str(metas.get("nonce", "")), str(metas.get("sig", "")),
            )
            crypto.verify(req, mini.public_key, now=self.clock())
        except (ValueError, crypto.SignatureError) as exc:
            return fail(str(exc))
        try:
            fresh = await self.store.use_nonce(mini_id, req.nonce, self.clock() + NONCE_TTL_S)
        except StoreError as exc:
            raise Unavailable from exc
        if not fresh:
            return fail("nonce replay")
        now = self.clock()
        mine = sorted((s.login_at, r) for r, s in self.sessions.items() if s.mini_id == mini_id)
        for _, old in mine[: max(0, len(mine) - MAX_SESSIONS_PER_MINI + 1)]:
            if old != run_id:
                del self.sessions[old]
        assigned = run_id or secrets.token_hex(16)
        self.sessions[assigned] = Session(mini_id, now, now)
        self._seen[mini_id] = now
        log.info("mini logged in", extra={"mini_id": mini_id})
        if run_id:
            return self._allow()
        content = dict(c)
        content["run_id"] = assigned
        return {"reject": False, "unchange": False, "content": content}

    def _session(self, c: dict[str, Any]) -> Session | None:
        user = c.get("user") if isinstance(c.get("user"), dict) else {}
        s = self.sessions.get(str(user.get("run_id") or ""))
        if s is None or self._active(s.mini_id) is None or user.get("user") != s.mini_id:
            return None
        return s

    async def _new_proxy(self, c: dict[str, Any]) -> dict[str, Any]:
        s = self._session(c)
        if s is None:
            return self._reject()
        name = str(c.get("proxy_name") or "")
        ok = (
            c.get("proxy_type") == "https"
            and c.get("subdomain") == s.mini_id
            and all(not c.get(f) for f in _EMPTY_PROXY_FIELDS)
            and bool(name)
            and (not s.proxies or s.proxies == {name})
        )
        if not ok:
            log.info("proxy rejected", extra={"mini_id": s.mini_id, "type": c.get("proxy_type")})
            return self._reject()
        s.proxies.add(name)
        if not self.bandwidth_limit:
            return self._allow()
        content = dict(c)
        content["bandwidth_limit"] = self.bandwidth_limit
        content["bandwidth_limit_mode"] = "server"
        return {"reject": False, "unchange": False, "content": content}

    async def _close_proxy(self, c: dict[str, Any]) -> dict[str, Any]:
        s = self._session(c)
        if s is not None:
            s.proxies.discard(str(c.get("proxy_name") or ""))
        return self._allow()

    async def _ping(self, c: dict[str, Any]) -> dict[str, Any]:
        s = self._session(c)
        if s is None:
            # Unknown session (relay restarted) or revoked Mini: frpc must log in again.
            return self._reject()
        s.last_ping = self._seen[s.mini_id] = self.clock()
        return self._allow()

    # housekeeping -------------------------------------------------------------------------

    async def flush_last_seen(self) -> None:
        seen, self._seen = self._seen, {}
        try:
            await self.store.set_last_seen(seen)
        except StoreError:
            for k, v in seen.items():
                self._seen.setdefault(k, v)

    def online(self) -> dict[str, float]:
        """mini_id → time of the last login/ping seen by this process."""
        out = {m.mini_id: m.last_seen_at or 0.0 for m in self._minis.values()}
        out.update(self._seen)
        return out
