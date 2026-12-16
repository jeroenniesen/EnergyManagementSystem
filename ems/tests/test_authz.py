from ems.web.authz import (
    Tier,
    effective_rank,
    required_tier,
    requires_session,
    role_rank,
    role_satisfies,
    tier_rank,
)


def test_role_satisfies():
    assert role_satisfies("reader", Tier.VIEW)
    assert not role_satisfies("reader", Tier.OPERATE)
    assert role_satisfies("user", Tier.OPERATE)
    assert not role_satisfies("user", Tier.ADMIN)
    assert role_satisfies("admin", Tier.ADMIN)
    assert not role_satisfies("bogus", Tier.VIEW)


def test_required_tier():
    assert required_tier("/api/status", "GET") == Tier.VIEW
    assert required_tier("/api/settings", "POST") == Tier.OPERATE
    assert required_tier("/api/setup/settings", "POST") == Tier.ADMIN
    # Review fix: a GET on an OPERATE_PATHS member is a read — readers must not be 403'd on it.
    assert required_tier("/api/settings", "GET") == Tier.VIEW
    assert required_tier("/api/override", "GET") == Tier.VIEW
    assert required_tier("/api/override/must-charge", "GET") == Tier.VIEW
    assert required_tier("/api/override/must-charge", "POST") == Tier.OPERATE
    assert required_tier("/api/override/must-charge", "DELETE") == Tier.OPERATE
    assert not role_satisfies("reader", required_tier("/api/override/must-charge", "POST"))
    assert not role_satisfies("reader", required_tier("/api/override/must-charge", "DELETE"))
    assert role_satisfies("user", required_tier("/api/override/must-charge", "POST"))
    assert required_tier("/api/users", "GET") == Tier.ADMIN
    assert required_tier("/api/users/5", "DELETE") == Tier.ADMIN
    assert required_tier("/api/invites", "POST") == Tier.ADMIN
    # P2 security review: the support/diagnostics bundle bundles the FULL, unfiltered audit trail
    # (every "auth"-category row) + the server-log tail — ADMIN for every method, reads included,
    # via the exact-path ADMIN_PATHS set (it isn't under an _ADMIN_PREFIXES prefix). `/api/export`
    # (the plain single-table CSV/JSON download, a DIFFERENT endpoint) stays VIEW — only the
    # `/package` bundle is gated.
    assert required_tier("/api/export/package", "GET") == Tier.ADMIN
    assert required_tier("/api/export", "GET") == Tier.VIEW
    # /api/audit itself stays VIEW — reader/user roles legitimately use it for transparency into
    # decisions/config/overrides; the "auth"-category filtering is enforced in the handler, not
    # via the tier (see ems.web.api.audit_endpoint).
    assert required_tier("/api/audit", "GET") == Tier.VIEW
    # Two-role model: trading arming + the HA wizard are configuration — ADMIN.
    assert required_tier("/api/trading/dry-run-reviewed", "POST") == Tier.ADMIN
    assert required_tier("/api/trading/test-battery", "POST") == Tier.ADMIN
    assert required_tier("/api/consumers/ha/test-connection", "POST") == Tier.ADMIN
    assert required_tier("/api/consumers/ha/disconnect", "POST") == Tier.ADMIN
    # POST /api/settings stays OPERATE at the gate; the handler limits non-admins to
    # USER_SETTINGS_KEYS (see test_settings_admin_only.py).
    # #334: accept/cancel change the planner load estimate — operate on writes, view on reads.
    assert required_tier("/api/consumers/advice/accept", "POST") == Tier.OPERATE
    assert required_tier("/api/consumers/advice/accept", "DELETE") == Tier.OPERATE
    assert required_tier("/api/consumers/advice/accept", "GET") == Tier.VIEW
    assert not role_satisfies("reader", required_tier("/api/consumers/advice/accept", "POST"))
    assert role_satisfies("user", required_tier("/api/consumers/advice/accept", "DELETE"))
    assert effective_rank("admin", "access", "view") < int(
        required_tier("/api/consumers/advice/accept", "POST")
    )
    assert required_tier("/api/ev/skip-today", "POST") == Tier.OPERATE
    assert required_tier("/api/ev/skip-today", "GET") == Tier.VIEW


def test_requires_session():
    assert requires_session("/api/auth/password")
    assert requires_session("/api/auth/logout")
    assert requires_session("/api/auth/tokens")
    assert requires_session("/api/auth/tokens/3")
    assert not requires_session("/api/settings")


def test_tier_rank_and_role_rank():
    assert tier_rank("view") == 0 and tier_rank("operate") == 1 and tier_rank("admin") == 2
    assert tier_rank(None) == -1 and tier_rank("bogus") == -1
    assert role_rank("reader") == 0 and role_rank("user") == 1 and role_rank("admin") == 2
    assert role_rank("bogus") == -1


def test_effective_rank_session_is_owner_role():
    assert effective_rank("admin", "session", None) == int(Tier.ADMIN)
    assert effective_rank("user", "session", None) == int(Tier.OPERATE)


def test_effective_rank_access_is_min_of_owner_and_scope():
    # admin owner, read-only scope -> VIEW
    assert effective_rank("admin", "access", "view") == int(Tier.VIEW)
    # admin owner, operate scope -> OPERATE
    assert effective_rank("admin", "access", "operate") == int(Tier.OPERATE)
    # user owner, admin scope -> capped at owner (OPERATE)
    assert effective_rank("user", "access", "admin") == int(Tier.OPERATE)


def test_effective_rank_legacy_null_access_caps_at_operate():
    assert effective_rank("admin", "access", None) == int(Tier.OPERATE)
    assert effective_rank("user", "access", None) == int(Tier.OPERATE)


def test_effective_rank_fails_closed_on_garbage_tier():
    # Unknown non-null tier -> rank -1 -> below VIEW -> denies everything. Never KeyError.
    assert effective_rank("admin", "access", "root") == -1


def test_reader_cannot_apply_digest_or_whatif_settings():
    """#337 / F-36+F-38: both one-click buttons POST /api/settings, which stays OPERATE.
    A reader is below that tier, so the API answers 403. There is no separate apply route."""
    assert required_tier("/api/settings", "POST") == Tier.OPERATE
    assert not role_satisfies("reader", required_tier("/api/settings", "POST"))
    assert role_satisfies("user", required_tier("/api/settings", "POST"))


def test_user_and_invite_management_is_session_only():
    assert requires_session("/api/users")
    assert requires_session("/api/users/5")
    assert requires_session("/api/invites")
    assert requires_session("/api/invites/9")
    # accept stays reachable unauthenticated — it's exempt, checked before requires_session.
    from ems.web.authz import EXEMPT_PATHS
    assert "/api/invites/accept" in EXEMPT_PATHS


def test_own_phone_routes_are_view_but_only_one_level_deep():
    from ems.web.authz import Tier, required_tier, requires_session

    for path in ("/api/remote/pairing", "/api/remote/phones", "/api/remote/phones/d_abc"):
        assert required_tier(path, "POST") == Tier.VIEW and requires_session(path)
    for path in ("/api/remote/phones/d_abc/x", "/api/remote/phones/", "/api/remote/phonesx",
                 "/api/remote/devices", "/api/remote/enroll"):
        assert required_tier(path, "GET") == Tier.ADMIN
