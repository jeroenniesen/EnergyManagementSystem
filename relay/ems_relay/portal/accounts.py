"""Portal logic: self sign-up, logins, a household's homes and connection codes, and the admin
actions on accounts. The web layer (``web.py``) only parses forms and renders pages.

A household account makes its own **connection codes**: the same single-use invite codes the CLI
makes, tied to the account (``Invite.account_id``). A Mini enrolled with one belongs to that
account. An account holds at most ``minis_per_account`` homes (enrolled Minis plus open codes).
"""

from __future__ import annotations

import asyncio
import logging
import re
import secrets
from dataclasses import dataclass

from ..ratelimit import RateLimiter, ip_key
from ..service import RelayService
from ..store import Account, AccountExists, Invite, Mini, StoreError
from . import auth

log = logging.getLogger(__name__)

_EMAIL_RE = re.compile(r"[^@\s<>\"']{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,63}")
_ACCOUNT_ID_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"


class PortalError(Exception):
    """A refused portal action; ``code`` is a key of the page texts."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def valid_email(email: str) -> bool:
    return len(email) <= 254 and _EMAIL_RE.fullmatch(email) is not None


# The CLI acts as this admin (``docker exec … ems-relay account …``).
CLI_ADMIN = Account("-", "cli", "admin", "", 0.0, "active")


def new_account_id() -> str:
    return "".join(secrets.choice(_ACCOUNT_ID_ALPHABET) for _ in range(16))


@dataclass
class Home:
    mini: Mini
    online: bool
    last_seen: float | None


class Portal:
    def __init__(self, service: RelayService) -> None:
        self.service = service
        self.store = service.store
        self.cfg = service.cfg
        self.clock = service.clock
        self.sessions = auth.Sessions(clock=service.clock)
        self.signup_ip = RateLimiter(5, 3600)
        self.signup_global = RateLimiter(50, 86400)
        self.login_fail_ip = RateLimiter(20, 900)
        self.login_fail_account = RateLimiter(5, 900)
        self.setup_fail = RateLimiter(5, 3600)

    def actor(self, account: Account) -> str:
        return f"{account.role}:{account.email}"

    async def _audit(self, actor: str, action: str, target: str = "", detail: str = "") -> None:
        await self.service._audit(actor, action, target, detail)

    # sign-up and login ---------------------------------------------------------------------

    async def signup(self, email: str, password: str, name: str, client_ip: str) -> str:
        """Create a household account. Returns ``"active"`` or ``"pending"``.

        An address that already has an account gets the same answer as a new one, so the page
        cannot be used to find out who has an account.
        """
        if self.cfg.signup_mode == "off":
            raise PortalError("signup_closed")
        email = normalize_email(email)
        if not valid_email(email):
            raise PortalError("invalid_email")
        problem = auth.password_problem(password)
        if problem:
            raise PortalError(problem)
        key = ip_key(client_ip)
        if not self.signup_ip.hit(key) or not self.signup_global.hit("*"):
            raise PortalError("rate_limited")
        status = "active" if self.cfg.signup_mode == "open" else "pending"
        now = self.clock()
        password_hash = await asyncio.to_thread(auth.hash_password, password)
        account = Account(new_account_id(), email, "user", password_hash, now, status,
                          name=name.strip()[:100], approved_at=now if status == "active" else None)
        try:
            await self.store.create_account(account)
        except AccountExists:
            log.info("sign-up for an existing address")
            return status
        except StoreError:
            raise PortalError("unavailable") from None
        await self._audit(self.actor(account), "account.signed_up", account.account_id, status)
        return status

    async def login(self, email: str, password: str, code: str, client_ip: str) -> auth.Session:
        """A new session, or ``PortalError("login_failed")`` for every wrong combination."""
        key = ip_key(client_ip)
        email = normalize_email(email)
        if self.login_fail_ip.blocked(key) or self.login_fail_account.blocked(email):
            raise PortalError("rate_limited")
        try:
            account = await self.store.get_account_by_email(email) if valid_email(email) else None
        except StoreError:
            raise PortalError("unavailable") from None
        stored = account.password_hash if account else auth.dummy_hash()
        ok = await asyncio.to_thread(auth.verify_password, password, stored)
        if ok and account is not None and account.role == "admin":
            ok = await self._use_totp(account, code)
        if not ok or account is None:
            self.login_fail_ip.hit(key)
            self.login_fail_account.hit(email)
            raise PortalError("login_failed")
        if account.status == "disabled":
            raise PortalError("account_disabled")
        self.login_fail_account.reset(email)
        await self._audit(self.actor(account), "account.login", account.account_id)
        return self.sessions.create(account.account_id, account.role)

    async def _use_totp(self, account: Account, code: str) -> bool:
        step = auth.totp_match(account.totp_secret, code, now=self.clock())
        if step is None:
            return False
        try:  # one code works once
            return await self.store.use_nonce(f"totp:{account.account_id}", str(step),
                                              self.clock() + 3 * auth.TOTP_STEP)
        except StoreError:
            raise PortalError("unavailable") from None

    async def session_account(self, token: str | None) -> tuple[auth.Session, Account] | None:
        s = self.sessions.get(token)
        if s is None:
            return None
        try:
            account = await self.store.get_account(s.account_id)
        except StoreError:
            raise PortalError("unavailable") from None
        if account is None or account.status == "disabled" or account.role != s.role:
            self.sessions.drop(s.token)
            return None
        return s, account

    async def change_password(self, account: Account, old: str, new: str, again: str,
                              code: str = "", keep_session: str | None = None) -> None:
        """Change the caller's own password. Admins also give a current authenticator code, so
        a stolen admin session plus a leaked password cannot take the account over. A wrong
        password or code counts as a failed login for the account, so a stolen session cannot
        guess them. Other sessions end."""
        if self.login_fail_account.blocked(account.email):
            raise PortalError("rate_limited")
        # The new password first: a typo there must not use up the one-time code.
        if new != again:
            raise PortalError("mismatch")
        problem = auth.password_problem(new)
        if problem:
            raise PortalError(problem)
        ok = await asyncio.to_thread(auth.verify_password, old, account.password_hash)
        if ok and account.role == "admin":
            ok = await self._use_totp(account, code)
        if not ok:
            self.login_fail_account.hit(account.email)
            raise PortalError("wrong_password" if account.role != "admin" else
                              "wrong_password_or_code")
        account.password_hash = await asyncio.to_thread(auth.hash_password, new)
        await self.store.update_account(account)
        self.sessions.drop_account(account.account_id, keep=keep_session)
        self.login_fail_account.reset(account.email)
        await self._audit(self.actor(account), "account.password_changed", account.account_id)

    # first admin ---------------------------------------------------------------------------

    async def admin_exists(self) -> bool:
        return any(a.role == "admin" for a in await self.store.list_accounts())

    async def setup_admin(self, token: str, email: str, password: str, totp_secret: str,
                          code: str, client_ip: str) -> Account:
        """Create the first admin with the one-time setup token. Closed once an admin exists."""
        key = ip_key(client_ip)
        if not self.cfg.admin_setup_token or await self.admin_exists():
            raise PortalError("setup_closed")
        if self.setup_fail.blocked(key):
            raise PortalError("rate_limited")
        if not secrets.compare_digest(token.encode(), self.cfg.admin_setup_token.encode()):
            self.setup_fail.hit(key)
            raise PortalError("setup_failed")
        return await self.create_admin(email, password, totp_secret, code=code, actor="setup")

    async def create_admin(self, email: str, password: str, totp_secret: str,
                           code: str | None = None, actor: str = "cli") -> Account:
        email = normalize_email(email)
        if not valid_email(email):
            raise PortalError("invalid_email")
        problem = auth.password_problem(password)
        if problem:
            raise PortalError(problem)
        if code is not None and auth.totp_match(totp_secret, code, now=self.clock()) is None:
            raise PortalError("bad_code")
        now = self.clock()
        account = Account(new_account_id(), email, "admin",
                          await asyncio.to_thread(auth.hash_password, password), now, "active",
                          totp_secret=totp_secret, approved_at=now)
        try:
            await self.store.create_account(account)
        except AccountExists:
            raise PortalError("account_exists") from None
        await self._audit(actor, "admin.created", account.account_id, email)
        return account

    # a household's homes -------------------------------------------------------------------

    async def _invites_of(self, account: Account) -> list[Invite]:
        return [i for i in await self.store.list_invites() if i.account_id == account.account_id]

    async def homes(self, account: Account) -> tuple[list[Home], list[Invite]]:
        """(the account's enrolled, not revoked Minis; its open codes)."""
        now = self.clock()
        invites = await self._invites_of(account)
        hashes = {i.code_hash for i in invites if i.used_at is not None}
        minis = [m for m in await self.store.list_minis()
                 if m.invite_hash in hashes and m.active]
        connected = set(self.service.hub.connected()) if self.service.hub is not None else set()
        seen = self.service.online()
        homes = [Home(m, m.mini_id in connected, seen.get(m.mini_id) or m.last_seen_at)
                 for m in minis]
        return homes, [i for i in invites if i.usable(now)]

    async def create_code(self, account: Account) -> tuple[str, Invite]:
        if not account.active or account.role != "user":
            raise PortalError("not_active")
        homes, open_codes = await self.homes(account)
        if len(homes) + len(open_codes) >= self.cfg.minis_per_account:
            raise PortalError("limit_reached")
        return await self.service.create_invite(
            note=account.email, actor=self.actor(account), account_id=account.account_id)

    async def remove_home(self, account: Account, mini_id: str) -> None:
        homes, _ = await self.homes(account)
        if mini_id not in {h.mini.mini_id for h in homes}:
            raise PortalError("not_found")
        await self.service.revoke_mini(mini_id, actor=self.actor(account))

    async def revoke_code(self, account: Account, code_hash: str) -> None:
        _, open_codes = await self.homes(account)
        if code_hash not in {i.code_hash for i in open_codes}:
            raise PortalError("not_found")
        await self.service.revoke_invite(code_hash, actor=self.actor(account))

    # admin actions -------------------------------------------------------------------------

    async def _target(self, account_id: str) -> Account:
        account = await self.store.get_account(account_id)
        if account is None:
            raise PortalError("not_found")
        return account

    async def approve(self, admin: Account, account_id: str) -> None:
        a = await self._target(account_id)
        if a.status != "pending":
            raise PortalError("not_pending")
        a.status, a.approved_at = "active", self.clock()
        await self.store.update_account(a)
        await self._audit(self.actor(admin), "account.approved", a.account_id, a.email)

    async def reject(self, admin: Account, account_id: str) -> None:
        """Turn down a pending sign-up. Stored like a disabled account that was never approved
        (``status="disabled"``, ``approved_at=None``), so no new status reaches the store and an
        older relay reads it the same way; the admin pages show it as "rejected"."""
        a = await self._target(account_id)
        if a.status != "pending":
            raise PortalError("not_pending")
        a.status, a.disabled_at = "disabled", self.clock()
        await self.store.update_account(a)
        self.sessions.drop_account(a.account_id)
        await self._audit(self.actor(admin), "account.rejected", a.account_id, a.email)

    async def disable(self, admin: Account, account_id: str) -> int:
        """Disable an account (or reject a pending sign-up): its sessions end, its open codes
        are revoked and its homes lose remote access at once. Returns the homes revoked."""
        a = await self._target(account_id)
        if a.account_id == admin.account_id:
            raise PortalError("not_yourself")
        if a.status == "disabled":
            raise PortalError("not_found")
        homes, open_codes = await self.homes(a)
        a.status, a.disabled_at = "disabled", self.clock()
        await self.store.update_account(a)
        self.sessions.drop_account(a.account_id)
        for inv in open_codes:
            await self.service.revoke_invite(inv.code_hash, actor=self.actor(admin))
        for h in homes:
            await self.service.revoke_mini(h.mini.mini_id, actor=self.actor(admin))
        await self._audit(self.actor(admin), "account.disabled", a.account_id,
                          f"{a.email}; {len(homes)} homes revoked")
        return len(homes)

    async def enable(self, admin: Account, account_id: str) -> None:
        """Let a disabled account log in again. Its revoked homes stay revoked: it makes new
        codes and enrols again."""
        a = await self._target(account_id)
        if a.status != "disabled":
            raise PortalError("not_found")
        a.status, a.disabled_at = "active", None
        a.approved_at = a.approved_at or self.clock()
        await self.store.update_account(a)
        await self._audit(self.actor(admin), "account.enabled", a.account_id, a.email)

    async def reset_password(self, admin: Account, account_id: str) -> str:
        """Give an account a new random password, shown once to the admin, who passes it on.
        Its sessions end. (Until the relay sends e-mail, this is the "forgot password" path.)"""
        a = await self._target(account_id)
        if a.account_id == admin.account_id:
            raise PortalError("not_yourself")
        password = secrets.token_urlsafe(12)
        a.password_hash = await asyncio.to_thread(auth.hash_password, password)
        await self.store.update_account(a)
        self.sessions.drop_account(a.account_id)
        await self._audit(self.actor(admin), "account.password_reset", a.account_id, a.email)
        return password

    async def reset_totp(self, admin: Account, account_id: str) -> str:
        """A new TOTP key for an admin who lost theirs. Returns the key."""
        a = await self._target(account_id)
        if a.role != "admin":
            raise PortalError("not_found")
        a.totp_secret = auth.new_totp_secret()
        await self.store.update_account(a)
        self.sessions.drop_account(a.account_id)
        await self._audit(self.actor(admin), "admin.totp_reset", a.account_id, a.email)
        return a.totp_secret

    async def owners(self) -> dict[str, Account]:
        """mini_id → the account it belongs to, for the admin's list of homes."""
        accounts = {a.account_id: a for a in await self.store.list_accounts()}
        by_hash = {i.code_hash: accounts.get(i.account_id)
                   for i in await self.store.list_invites() if i.account_id}
        return {m.mini_id: by_hash[m.invite_hash] for m in await self.store.list_minis()
                if by_hash.get(m.invite_hash) is not None}
