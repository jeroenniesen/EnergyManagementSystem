"""In-app go-live gate (replaces the config.yaml edit; ems/control/go_live.py)."""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from ems.authn import hash_password
from ems.connection import _seed_from_config
from ems.control import go_live
from ems.sources.mock import MockSource
from ems.storage.audit import AuditStore
from ems.storage.auth import AuthStore
from ems.storage.settings import SettingsStore
from ems.web.api import create_app

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)


def _inputs(**kw) -> go_live.GoLiveInputs:
    base = dict(
        host_locked=False, disk_host_locked=False, live_devices=True, live_prices=True,
        battery_reachable=True, data_quality="ok",
        watch_since=NOW - timedelta(hours=30), now=NOW,
    )
    base.update(kw)
    return go_live.GoLiveInputs(**base)


# ---------------------------------------------------------------- pure logic


def test_ready_when_every_check_passes():
    r = go_live.evaluate(_inputs())
    assert r.ready and r.blocking() == []
    assert r.watched_hours == 30.0


@pytest.mark.parametrize("kw, check", [
    ({"host_locked": True}, "host_unlocked"),
    ({"disk_host_locked": True}, "host_unlocked"),
    ({"live_devices": False}, "live_devices"),
    ({"live_prices": False}, "live_prices"),
    ({"battery_reachable": None}, "battery_reachable"),
    ({"battery_reachable": False}, "battery_reachable"),
    ({"data_quality": "unsafe"}, "data_ok"),
    ({"data_quality": None}, "data_ok"),
    ({"watch_since": None}, "watched_long_enough"),
    ({"watch_since": NOW - timedelta(hours=23, minutes=59)}, "watched_long_enough"),
])
def test_each_check_blocks(kw, check):
    r = go_live.evaluate(_inputs(**kw))
    assert not r.ready
    assert [c.id for c in r.blocking()] == [check]


def test_degraded_data_does_not_block():
    assert go_live.evaluate(_inputs(data_quality="degraded")).ready


def test_lift_detection_only_in_unsafe_direction():
    saved = {"control.dry_run": True, "control.operational": False}
    assert go_live.is_go_live_lift(saved, {"control.dry_run": False})
    assert go_live.is_go_live_lift(saved, {"control.operational": True})
    assert not go_live.is_go_live_lift(saved, {"control.dry_run": True})
    assert not go_live.is_go_live_lift(saved, {"control.operational": False})
    assert not go_live.is_go_live_lift(saved, {"ui.theme": "dark"})
    live = {"control.dry_run": False, "control.operational": True}
    assert not go_live.is_go_live_lift(live, {"control.operational": True})  # re-post is no lift
    assert go_live.is_go_live_lift({}, {"control.operational": True})  # missing = not armed


def test_actor_rules():
    admin = SimpleNamespace(kind="session", role="admin")
    assert go_live.actor_may_go_live(admin, admin_rank=2, rank=2)
    assert not go_live.actor_may_go_live(admin, admin_rank=2, rank=1)
    token = SimpleNamespace(kind="access", role="admin")
    assert not go_live.actor_may_go_live(token, admin_rank=2, rank=2)
    device = SimpleNamespace(kind="device", role="admin")
    assert not go_live.actor_may_go_live(device, admin_rank=2, rank=0)
    assert go_live.actor_may_go_live(None, admin_rank=2, rank=None)  # legacy, no identity system


def test_watch_clock():
    assert go_live.next_watch_since(None, live_capable=True, now=NOW) == (NOW.isoformat(), True)
    kept = (NOW - timedelta(days=2)).isoformat()
    assert go_live.next_watch_since(kept, live_capable=True, now=NOW) == (kept, False)
    assert go_live.next_watch_since(kept, live_capable=False, now=NOW) == (None, True)
    assert go_live.next_watch_since(None, live_capable=False, now=NOW) == (None, False)
    # Garbage never ages: the clock restarts.
    assert go_live.next_watch_since("nope", live_capable=True, now=NOW) == (NOW.isoformat(), True)


# ---------------------------------------------------------------- first-boot seeding


def _cfg(**kw):
    base = dict(sources_mode="mock", prices_provider="mock", p1_ip="", solar_ip="", car_ip="",
                indevolt_ip="", indevolt_ips_extra="", indevolt_port=8080)
    base.update(kw)
    return SimpleNamespace(**base)


def test_starter_without_yaml_dry_run_does_not_seed_watch_only():
    seed = _seed_from_config(_cfg(dry_run=False, yaml_dry_run=None))
    assert "control.dry_run" not in seed  # Settings default (Watch only ON) applies


def test_explicit_yaml_false_still_seeds_for_existing_live_hosts():
    seed = _seed_from_config(_cfg(dry_run=False, yaml_dry_run=False))
    assert seed["control.dry_run"] is False


# ---------------------------------------------------------------- API


def _seed_user(db: str, username: str, password: str, role: str) -> None:
    s = AuthStore(db)

    async def run():
        await s.init()
        await s.create_user(username, hash_password(password), role)
        await s.close()

    asyncio.run(run())


def _app(db: str, *, with_auth: bool = True):
    return create_app(
        MockSource(), dry_run=True, dev_mode="mock",
        settings_store=SettingsStore(db),
        override_store=SettingsStore(db, table="runtime_state"),
        auth_store=AuthStore(db) if with_auth else None,
        audit_store=AuditStore(db),
    )


def _login(c: TestClient, username: str, password: str) -> dict:
    r = c.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture
def ready(monkeypatch):
    monkeypatch.setattr(go_live, "evaluate", lambda _inp: go_live.GoLiveReadiness(ready=True))


def test_readiness_endpoint_on_a_demo_install(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    _seed_user(db, "admin", "pw12345678", "admin")
    with TestClient(_app(db)) as c:
        h = _login(c, "admin", "pw12345678")
        body = c.get("/api/control/go-live", headers=h).json()
    assert body["ready"] is False
    assert {"live_devices", "live_prices", "watched_long_enough"} <= set(body["blocking"])
    assert body["min_watch_hours"] == go_live.MIN_WATCH_HOURS


def test_admin_lift_refused_until_ready(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    _seed_user(db, "admin", "pw12345678", "admin")
    with TestClient(_app(db)) as c:
        h = _login(c, "admin", "pw12345678")
        r = c.post("/api/settings", json={"control.dry_run": False}, headers=h)
        assert r.status_code == 409
        assert r.json()["detail"] == "go_live_not_ready"
        assert "live_devices" in r.json()["go_live"]["blocking"]
        r = c.post("/api/settings", json={"control.operational": True}, headers=h)
        assert r.status_code == 409
        vals = c.get("/api/settings", headers=h).json()["values"]
        assert vals["control.dry_run"] is True and vals["control.operational"] is False


def test_plain_user_cannot_go_live_even_when_ready(tmp_path, ready):
    db = str(tmp_path / "ems.sqlite")
    _seed_user(db, "admin", "pw12345678", "admin")
    _seed_user(db, "bob", "pw12345678", "user")
    with TestClient(_app(db)) as c:
        h = _login(c, "bob", "pw12345678")
        r = c.post("/api/settings", json={"control.dry_run": False}, headers=h)
        assert r.status_code == 403
        assert r.json()["detail"] == "go_live_admin_only"
        # Whole payload refused: other keys in the same save are not half-applied.
        r = c.post("/api/settings", json={"control.operational": True, "ui.theme": "dark"},
                   headers=h)
        assert r.status_code == 403
        # The safe direction stays open to any operator.
        assert c.post("/api/settings", json={"control.dry_run": True}, headers=h).status_code == 200


def test_admin_access_token_cannot_go_live(tmp_path, ready):
    db = str(tmp_path / "ems.sqlite")
    _seed_user(db, "admin", "pw12345678", "admin")
    with TestClient(_app(db)) as c:
        h = _login(c, "admin", "pw12345678")
        minted = c.post("/api/auth/tokens", json={"name": "script", "tier": "admin"}, headers=h)
        assert minted.status_code == 200, minted.text
        th = {"Authorization": f"Bearer {minted.json()['token']}"}
        r = c.post("/api/settings", json={"control.operational": True}, headers=th)
        assert r.status_code == 403


def test_admin_session_goes_live_when_ready_and_it_is_audited(tmp_path, ready):
    db = str(tmp_path / "ems.sqlite")
    _seed_user(db, "admin", "pw12345678", "admin")
    with TestClient(_app(db)) as c:
        h = _login(c, "admin", "pw12345678")
        r = c.post("/api/settings",
                   json={"control.dry_run": False, "control.operational": True}, headers=h)
        assert r.status_code == 200, r.text
        assert r.json()["restart_required"] is True
        entries = c.get("/api/audit", headers=h).json()["entries"]
    go = [e for e in entries if (e.get("detail") or {}).get("event") == "go_live"]
    assert go and go[0]["detail"]["actor"] == "admin"


def test_live_capable_boot_starts_the_watch_clock(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    app = create_app(
        MockSource(), dry_run=True, dev_mode="mock",
        settings_store=SettingsStore(db),
        override_store=SettingsStore(db, table="runtime_state"),
        live_watch_capable=True,
    )
    with TestClient(app) as c:
        body = c.get("/api/control/go-live").json()
    assert body["watched_hours"] == 0.0
    assert "watched_long_enough" in body["blocking"]

    async def stored():
        s = SettingsStore(db, table="runtime_state")
        await s.init()
        v = await s.all()
        await s.close()
        return v

    assert go_live.LIVE_WATCH_SINCE_KEY in asyncio.run(stored())
    # A non-live boot clears it, so the clock restarts on the next live boot.
    app2 = create_app(
        MockSource(), dry_run=True, dev_mode="mock",
        settings_store=SettingsStore(db),
        override_store=SettingsStore(db, table="runtime_state"),
        live_watch_capable=False,
    )
    with TestClient(app2):
        pass
    assert go_live.LIVE_WATCH_SINCE_KEY not in asyncio.run(stored())


# ---------------------------------------------------------------- boot: go-live stamp


@pytest.mark.parametrize("kw, expected", [
    ({"settings_dry_run": True, "stamp": None, "yaml_dry_run": None, "host_locked": False}, "ok"),
    ({"settings_dry_run": "x", "stamp": None, "yaml_dry_run": None, "host_locked": False}, "ok"),
    ({"settings_dry_run": False, "stamp": "2026-12-11T00:00:00+00:00", "yaml_dry_run": None,
      "host_locked": False}, "ok"),
    # The review's case: Watch only OFF set while yaml locked; lock removed → never confirmed.
    ({"settings_dry_run": False, "stamp": None, "yaml_dry_run": None, "host_locked": False},
     "revert"),
    ({"settings_dry_run": False, "stamp": None, "yaml_dry_run": True, "host_locked": True},
     "revert"),
    # Explicit yaml false but dev.mode mock → still locked → not a pre-gate live install.
    ({"settings_dry_run": False, "stamp": None, "yaml_dry_run": False, "host_locked": True},
     "revert"),
    ({"settings_dry_run": False, "stamp": None, "yaml_dry_run": False, "host_locked": False},
     "grandfather"),
])
def test_boot_stamp_action(kw, expected):
    assert go_live.boot_stamp_action(**kw) == expected


def _seed_rows(db: str, settings: dict, runtime: dict | None = None) -> None:
    import json
    import sqlite3

    con = sqlite3.connect(db)
    con.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    con.execute(
        "CREATE TABLE IF NOT EXISTS runtime_state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    for k, v in settings.items():
        con.execute("INSERT INTO settings VALUES (?, ?)", (k, json.dumps(v)))
    for k, v in (runtime or {}).items():
        con.execute("INSERT INTO runtime_state VALUES (?, ?)", (k, json.dumps(v)))
    con.commit()
    con.close()


def _rows(db: str, table: str) -> dict:
    import json
    import sqlite3

    con = sqlite3.connect(db)
    out = {k: json.loads(v) for k, v in con.execute(f"SELECT key, value FROM {table}")}
    con.close()
    return out


def test_boot_reverts_unconfirmed_watch_only_off(tmp_path):
    from ems.connection import enforce_go_live_stamp

    db = str(tmp_path / "ems.sqlite")
    _seed_rows(db, {"control.dry_run": False, "control.operational": True})
    cfg = SimpleNamespace(dry_run=False, yaml_dry_run=None)
    assert enforce_go_live_stamp(db, cfg, now_iso=NOW.isoformat()) == "revert"
    assert _rows(db, "settings")["control.dry_run"] is True
    assert go_live.GO_LIVE_STAMP_KEY not in _rows(db, "runtime_state")


def test_boot_grandfathers_explicit_yaml_live_install(tmp_path):
    from ems.connection import enforce_go_live_stamp

    db = str(tmp_path / "ems.sqlite")
    _seed_rows(db, {"control.dry_run": False, "control.operational": True})
    cfg = SimpleNamespace(dry_run=False, yaml_dry_run=False)
    assert enforce_go_live_stamp(db, cfg, now_iso=NOW.isoformat()) == "grandfather"
    assert _rows(db, "settings")["control.dry_run"] is False
    assert _rows(db, "runtime_state")[go_live.GO_LIVE_STAMP_KEY] == NOW.isoformat()
    # Removing the yaml lines afterwards keeps it live: the stamp now exists.
    cfg2 = SimpleNamespace(dry_run=False, yaml_dry_run=None)
    assert enforce_go_live_stamp(db, cfg2, now_iso=NOW.isoformat()) == "ok"
    assert _rows(db, "settings")["control.dry_run"] is False


def test_boot_keeps_stamped_go_live(tmp_path):
    from ems.connection import enforce_go_live_stamp

    db = str(tmp_path / "ems.sqlite")
    _seed_rows(db, {"control.dry_run": False},
               {go_live.GO_LIVE_STAMP_KEY: NOW.isoformat()})
    assert enforce_go_live_stamp(
        db, SimpleNamespace(dry_run=False, yaml_dry_run=None), now_iso=NOW.isoformat(),
    ) == "ok"
    assert _rows(db, "settings")["control.dry_run"] is False


def test_successful_go_live_writes_the_stamp(tmp_path, ready):
    db = str(tmp_path / "ems.sqlite")
    _seed_user(db, "admin", "pw12345678", "admin")
    with TestClient(_app(db)) as c:
        h = _login(c, "admin", "pw12345678")
        r = c.post("/api/settings", json={"control.dry_run": False}, headers=h)
        assert r.status_code == 200, r.text
    assert go_live.GO_LIVE_STAMP_KEY in _rows(db, "runtime_state")


def test_refused_go_live_writes_no_stamp(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    _seed_user(db, "admin", "pw12345678", "admin")
    with TestClient(_app(db)) as c:
        h = _login(c, "admin", "pw12345678")
        assert c.post("/api/settings", json={"control.dry_run": False},
                      headers=h).status_code == 409
    assert go_live.GO_LIVE_STAMP_KEY not in _rows(db, "runtime_state")


def test_boot_revert_is_audited(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    app = create_app(
        MockSource(), dry_run=True, dev_mode="mock",
        settings_store=SettingsStore(db), audit_store=AuditStore(db),
        go_live_boot_action="revert",
    )
    with TestClient(app) as c:
        entries = c.get("/api/audit").json()["entries"]
    assert any((e.get("detail") or {}).get("event") == "go_live_boot_revert" for e in entries)
