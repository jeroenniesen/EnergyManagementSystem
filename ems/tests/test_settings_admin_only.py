"""Two-role model (security review S1): an admin may change every setting; a user (and any token
below ADMIN) may only change the fixed everyday keys in authz.USER_SETTINGS_KEYS. Everything that
lives behind the Manage tab — secrets, the AI endpoint, device addresses, planner tuning, go-live,
the HA wizard, trading arming — is refused with 403 and left unchanged."""

import asyncio

from fastapi.testclient import TestClient

from ems.settings import SECRET_KEYS, SETTINGS_BY_KEY
from ems.sources.mock import MockSource
from ems.storage.auth import AuthStore
from ems.storage.settings import SettingsStore
from ems.web.api import create_app
from ems.web.authz import USER_SETTINGS_KEYS, settings_keys_need_admin
from ems.web.routes.whatif import WHATIF_APPLY_HEADER

NEW_AI = "https://api.example.org/v1"


def _app(db: str):
    return create_app(
        MockSource(), dry_run=True, dev_mode="mock",
        settings_store=SettingsStore(db), auth_store=AuthStore(db),
    )


def _token(db: str, username: str, role: str, *, kind: str = "session",
           tier: str | None = None) -> dict:
    from ems.authn import hash_password

    store = AuthStore(db)

    async def run():
        await store.init()
        uid = await store.create_user(username, hash_password("pw12345678"), role)
        raw = (await store.create_token(uid, "session")) if kind == "session" \
            else (await store.create_token(uid, "access", name="t", tier=tier))
        await store.close()
        return raw

    return {"Authorization": f"Bearer {asyncio.run(run())}"}


def _setup(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    admin = _token(db, "admin", "admin")
    user = _token(db, "user", "user")
    return db, admin, user


def test_user_cannot_change_the_ai_endpoint(tmp_path):
    db, admin, user = _setup(tmp_path)
    with TestClient(_app(db)) as c:
        before = c.get("/api/settings", headers=user).json()["values"]["explainer.base_url"]
        r = c.post("/api/settings", headers=user, json={"explainer.base_url": NEW_AI})
        assert r.status_code == 403
        assert r.json()["detail"] == "admin_only"
        assert r.json()["keys"] == ["explainer.base_url"]
        after = c.get("/api/settings", headers=user).json()["values"]["explainer.base_url"]
        assert after == before != NEW_AI


def test_user_cannot_sneak_an_admin_key_in_with_an_everyday_key(tmp_path):
    db, admin, user = _setup(tmp_path)
    with TestClient(_app(db)) as c:
        r = c.post("/api/settings", headers=user, json={
            "away.pause_car_advice": False, "explainer.api_key": "sk-stolen",
            "battery.indevolt_ip": "192.168.1.66",
        })
        assert r.status_code == 403
        assert r.json()["keys"] == ["battery.indevolt_ip", "explainer.api_key"]
        values = c.get("/api/settings", headers=admin).json()["values"]
        # The whole payload is refused: the allowed key did not change either.
        assert values["away.pause_car_advice"] is True
        assert values["explainer.api_key.__set"] is False
        assert values["battery.indevolt_ip"] != "192.168.1.66"


def test_admin_can_change_the_ai_endpoint(tmp_path):
    db, admin, user = _setup(tmp_path)
    with TestClient(_app(db)) as c:
        r = c.post("/api/settings", headers=admin, json={"explainer.base_url": NEW_AI})
        assert r.status_code == 200
        assert r.json()["values"]["explainer.base_url"] == NEW_AI


def test_operate_token_of_an_admin_is_held_to_the_user_keys(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    operate = _token(db, "admin", "admin", kind="access", tier="operate")
    with TestClient(_app(db)) as c:
        permissions = c.get("/api/settings", headers=operate).json()
        assert permissions["installation_admin"] is False
        assert permissions["installation_operate"] is True
        assert "away.pause_car_advice" in permissions["user_settings"]
        assert "ev.circuit_a" not in permissions["user_settings"]
        r = c.post("/api/settings", headers=operate, json={"explainer.base_url": NEW_AI})
        assert r.status_code == 403
        assert c.post("/api/settings", headers=operate,
                      json={"away.pause_car_advice": False}).status_code == 200


def test_admin_scoped_token_may_configure(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    tok = _token(db, "admin", "admin", kind="access", tier="admin")
    with TestClient(_app(db)) as c:
        assert c.post("/api/settings", headers=tok,
                      json={"explainer.base_url": NEW_AI}).status_code == 200


def test_user_keeps_the_everyday_controls(tmp_path):
    db, admin, user = _setup(tmp_path)
    with TestClient(_app(db)) as c:
        for body in (
            {"control.car_charging_battery_mode": "hold"},
            {"control.hold_battery_when_car_charging": True},
            {"away.start": "", "away.end": ""},
            {"heating.done": "{}"},
            {"strategy.mode": "auto"},
        ):
            r = c.post("/api/settings", headers=user, json=body)
            assert r.status_code == 200, (body, r.json())


def test_user_cannot_lift_watch_only(tmp_path):
    db, admin, user = _setup(tmp_path)
    with TestClient(_app(db)) as c:
        r = c.post("/api/settings", headers=user, json={"control.dry_run": False})
        assert r.status_code == 403
        assert r.json()["detail"] == "go_live_admin_only"


def test_user_cannot_apply_a_what_if_to_live_settings(tmp_path):
    db, admin, user = _setup(tmp_path)
    with TestClient(_app(db)) as c:
        r = c.post("/api/settings", headers={**user, WHATIF_APPLY_HEADER: "1"},
                   json={"planner.solar_confidence": 0.8})
        assert r.status_code == 403


def test_user_is_refused_on_manage_only_endpoints(tmp_path):
    db, admin, user = _setup(tmp_path)
    with TestClient(_app(db)) as c:
        for path in ("/api/consumers/ha/test-connection", "/api/consumers/ha/disconnect",
                     "/api/trading/test-battery", "/api/trading/dry-run-reviewed",
                     "/api/setup/settings"):
            assert c.post(path, headers=user, json={}).status_code == 403, path
        # Using the app stays open: an override is still a user action.
        assert c.post("/api/override", headers=user, json={"mode": "auto"}).status_code != 403


def test_user_settings_keys_are_real_and_never_secret():
    assert USER_SETTINGS_KEYS <= set(SETTINGS_BY_KEY)
    assert not USER_SETTINGS_KEYS & SECRET_KEYS
    assert settings_keys_need_admin({"away.start": "", "web.auth_token": "x"}) == [
        "web.auth_token"]
