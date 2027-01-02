from __future__ import annotations

from enum import IntEnum

from ems.authn import VALID_TOKEN_TIERS


class Tier(IntEnum):
    VIEW = 0
    OPERATE = 1
    ADMIN = 2


_ROLE_RANK = {"reader": 0, "user": 1, "admin": 2}

# Access-token scope ranks, aligned by position with the role ladder and Tier enum
# (view=0/VIEW, operate=1/OPERATE, admin=2/ADMIN). Single vocabulary source: ems.authn.
_TIER_RANK = {t: i for i, t in enumerate(VALID_TOKEN_TIERS)}
# Legacy access tokens (tier IS NULL, minted before slice 5) cap here — see effective_rank.
_LEGACY_ACCESS_CAP = _TIER_RANK["operate"]

# Writes any 'user' may perform (the old _WRITE_API_PATHS set).
OPERATE_PATHS = frozenset({
    "/api/settings/devices",  # also in ADMIN_PATHS, which wins
    "/api/settings/plugs",
    "/api/settings/plugs/command",  # these are also in ADMIN_PATHS, which wins
    "/api/settings/roles",
    "/api/override",
    "/api/override/must-charge",
    "/api/battery-options",
    "/api/plan-preferences",  # handler also requires a control-enabled admin phone
    "/api/settings",
    "/api/settings/house",
    "/api/settings/tibber-vehicle",
    "/api/settings/house/peblar",
    "/api/setup/settings",
    "/api/ai/validate",
    "/api/chat",
    "/api/car/departure",
    "/api/car/soc",
    "/api/car/next-trip",
    "/api/ev/skip-today",
    "/api/notifications/read",
    # Also in ADMIN_PATHS (two-role model) — listed here too so the legacy shared-token gate,
    # which only knows this set, keeps token-gating them.
    "/api/trading/test-battery",
    "/api/trading/dry-run-reviewed",
    # #263: HA wizard probe/disconnect carry a long-lived token in the body.
    "/api/consumers/ha/test-connection",
    "/api/consumers/ha/disconnect",
    "/api/consumers/advice/accept",
})
# Two-role model (S1, 2026-12): an admin may do everything, including all configuration; a user
# may only USE the app (dashboard, insights, car, chat, overrides) and never anything behind the
# Manage tab. POST /api/settings stays OPERATE at the gate because a few everyday controls outside
# Manage write a setting; the handler (ems/web/api.py `post_settings`) then refuses, below ADMIN,
# any key that is not in this fixed list. Everything else — secrets, endpoints, device addresses,
# planner tuning, control/go-live, trading — needs ADMIN. Keep this list short: it is the whole
# "user may change" surface for settings.
USER_SETTINGS_KEYS = frozenset({
    # Dashboard season switch (StrategyCard).
    "strategy.mode",
    "strategy.summer_grid_topup",
    # Vacation card (web + iOS).
    "away.start",
    "away.end",
    "away.pause_car_advice",
    # Heating-advice "done" ticks (Insights).
    "heating.done",
    # Car tab (web + iOS): what the battery does while the car charges, the car and its schedule.
    "control.hold_battery_when_car_charging",
    "control.car_charging_battery_mode",
    "control.car_discharge_w",
    "ev.car_id",
    "ev.battery_kwh",
    "ev.schedule",
})


# The safe direction of the control floors stays open to anyone who may operate: back to Watch
# only, or operational control off. Never worse than "no EMS" (CLAUDE.md fail safe).
_SAFE_DIRECTION = {"control.dry_run": True, "control.operational": False}


def settings_keys_need_admin(body: dict) -> list[str]:
    """The keys of a settings write that only an admin may change (sorted; empty = user may)."""
    return sorted(
        str(k) for k, v in body.items()
        if k not in USER_SETTINGS_KEYS
        and not (k in _SAFE_DIRECTION and v is _SAFE_DIRECTION[k])
    )
# Mutating HTTP verbs — only these can require OPERATE on an OPERATE_PATHS member; reads (GET/
# HEAD/OPTIONS) of the same path are VIEW (mirrors api.py's own _WRITE_METHODS).
_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
# Admin-only surfaces (prefix match) — ADMIN for every method, reads included (these surfaces are
# admin-only entirely, unlike OPERATE_PATHS where only mutations are gated).
# #501: "/api/remote" — enrolling with the relay and switching remote access on is the owner's
# call, from an interactive admin session (also listed in _SESSION_ONLY_PREFIXES below).
# "/api/backups": the whole database of the household, and replacing it.
_ADMIN_PREFIXES = ("/api/users", "/api/invites", "/api/remote", "/api/backups")
# Admin-only EXACT paths (not prefix) — P2 security review: the support/diagnostics bundle bundles
# the FULL audit trail (every "auth"-category row: usernames, roles, login failures, lockouts,
# role changes, invites, token mint/revoke) plus the server-log tail, so it must never be reachable
# below ADMIN even though it doesn't live under `_ADMIN_PREFIXES`. `/api/audit` deliberately stays
# OUT of this set — reader/user roles legitimately use the Manage → Audit view for transparency
# into decisions/config/overrides; that endpoint instead strips "auth"-category rows for non-admins
# in the handler itself (ems/web/api.py's `audit_endpoint`) rather than losing the whole surface.
# `/api/system/restart` (I2 refuse-when-busy self-restart) is ADMIN — a supervisor-relaunch of the
# whole process is the most privileged mutation there is — AND session-only (below): no machine or
# access token may ever trigger a restart, only an interactive admin.
ADMIN_PATHS = frozenset({
    "/api/settings/devices",
    "/api/settings/plugs",
    "/api/settings/plugs/command",
    "/api/settings/roles",
    "/api/settings/tibber-vehicle",
    "/api/settings/house/peblar",
    "/api/export/package",
    # Two-role model: these sit behind Manage (HA wizard) or arm trading — configuration, so ADMIN.
    "/api/consumers/ha/test-connection",
    "/api/consumers/ha/disconnect",
    "/api/trading/test-battery",
    "/api/trading/dry-run-reviewed",
    "/api/system/software/approval",
    "/api/system/restart",
    "/api/setup/settings",
    # Onboarding LAN sweep: read-only, but it probes the home network — owner only.
    "/api/setup/discover",
})
# Interactive-session-only surfaces (kind == 'session'); no access/machine token allowed.
_SESSION_ONLY_PATHS = frozenset(
    {"/api/auth/password", "/api/auth/logout", "/api/system/restart", "/api/setup/discover"})
_SESSION_ONLY_PREFIXES = (
    "/api/auth/tokens", "/api/users", "/api/invites", "/api/remote", "/api/backups")
# Personal-preference writes (reviewed classification): VIEW tier for ANY authenticated principal
# and any token kind — they only change the caller's own presentation settings (UI language) and
# can never touch control, settings, other users or secrets. Unauthenticated callers still get 401.
# #483: registering / unregistering YOUR OWN phone for push, and a test push to only your own
# devices (rate-limited), are the same class: own-user scoped, no control/settings/secrets.
SELF_PREFERENCE_PATHS = frozenset({
    "/api/auth/me/preferences",
    "/api/push/devices",
    "/api/push/test",
    "/api/push/reminder",
})
# Reachable without any auth (login/onboard/discovery/invite-accept). NOTE: `/api/invites/accept`
# would otherwise fall under `_ADMIN_PREFIXES` (it starts with "/api/invites") — but the identity
# gate in api.py checks `path not in EXEMPT_PATHS` BEFORE consulting `required_tier`, so listing
# the exact path here is what keeps it reachable logged-out despite the prefix match.
EXEMPT_PATHS = frozenset({
    "/api/auth",
    "/api/auth/login",
    "/api/auth/onboard",
    "/api/invites/accept",
})
# #503 (docs/remote-pairing.md): a phone claims its device token with a one-time pairing code — the
# code is the credential, so this one POST needs no Authorization. Only POST: GET on the same path
# is the admin's device list. Never reachable on the remote listener (not on its read allowlist).
PAIR_CLAIM_PATH = "/api/remote/devices"
# #503: a paired phone renews or removes ITSELF with its own signed device token. VIEW tier and not
# session-only (they would otherwise fall under the admin/session-only "/api/remote" prefix); the
# handlers accept only a device principal and act only on that device.
DEVICE_SELF_PATHS = frozenset({"/api/remote/devices/self", "/api/remote/devices/self/renew",
                               "/api/remote/devices/self/push",  # push: #502, LAN only
                               "/api/remote/devices/self/push/test"})
# #503: every user pairs and manages THEIR OWN phones — a pairing code is minted for the caller,
# and /api/remote/phones lists or removes only the caller's devices. VIEW tier (any role), but
# still session-only via the "/api/remote" prefix: a password session on the LAN, never a token.
OWN_PHONE_PATHS = frozenset({"/api/remote/pairing", "/api/remote/phones"})
_OWN_PHONE_PREFIX = "/api/remote/phones/"


def is_own_phone_path(path: str) -> bool:
    """The own-phone routes, and exactly one segment below /api/remote/phones/ (a device id), so
    no future deeper route there lands on VIEW by accident."""
    if path in OWN_PHONE_PATHS:
        return True
    rest = path[len(_OWN_PHONE_PREFIX):] if path.startswith(_OWN_PHONE_PREFIX) else ""
    return bool(rest) and "/" not in rest


def is_exempt(path: str, method: str) -> bool:
    """Reachable without any credential (see EXEMPT_PATHS and PAIR_CLAIM_PATH)."""
    return path in EXEMPT_PATHS or (path == PAIR_CLAIM_PATH and method.upper() == "POST")


def restricted_remote(request) -> bool:
    """Only the access middleware can set this flag, after verifying the signed request."""
    return bool(request.scope.get("ems_remote") and not request.scope.get("ems_phone_management"))


def role_satisfies(role: str, tier: Tier) -> bool:
    return _ROLE_RANK.get(role, -1) >= int(tier)


def role_rank(role: str) -> int:
    return _ROLE_RANK.get(role, -1)


def tier_rank(tier: str | None) -> int:
    """Rank of an EXPLICIT tier request (mint validation). None/unknown -> -1 (invalid)."""
    return -1 if tier is None else _TIER_RANK.get(tier, -1)


def effective_rank(role: str, kind: str, token_tier: str | None) -> int:
    """The privilege rank actually granted this request. Sessions get the owner's full live role;
    access tokens get min(owner, scope). FAILS CLOSED: NULL is the legacy OPERATE cap, any unknown
    non-null tier yields rank -1 (below VIEW) so it denies everything. NEVER index _TIER_RANK
    directly here — this runs at the gate (api.py), OUTSIDE resolve()'s try/except, so a KeyError
    would surface as an uncaught HTTP 500 instead of a 403."""
    owner = _ROLE_RANK.get(role, -1)
    if kind == "session":
        return owner
    cap = _LEGACY_ACCESS_CAP if token_tier is None else _TIER_RANK.get(token_tier, -1)
    return min(owner, cap)


def required_tier(path: str, method: str) -> Tier:
    # Checked first so no future prefix rule can silently re-tier a personal-preference route.
    if path in SELF_PREFERENCE_PATHS or path in DEVICE_SELF_PATHS or is_own_phone_path(path):
        return Tier.VIEW
    if path.startswith(_ADMIN_PREFIXES) or path in ADMIN_PATHS:
        return Tier.ADMIN
    if path == "/api/car/trial-export":
        return Tier.OPERATE
    if path in OPERATE_PATHS and method.upper() in _MUTATING_METHODS:
        return Tier.OPERATE
    return Tier.VIEW


def requires_session(path: str) -> bool:
    if path in DEVICE_SELF_PATHS:
        return False
    return path in _SESSION_ONLY_PATHS or path.startswith(_SESSION_ONLY_PREFIXES)
