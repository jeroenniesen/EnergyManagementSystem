"""Per-user UI language preference (profile) — storage, /api/auth discovery, PATCH endpoint."""
import asyncio
import sqlite3

from fastapi.testclient import TestClient

from ems.authn import hash_password
from ems.sources.mock import MockSource
from ems.storage.auth import AuthStore
from ems.storage.settings import SettingsStore
from ems.web.api import create_app


def _app(db: str):
    return create_app(
        MockSource(), dry_run=True, dev_mode="mock",
        settings_store=SettingsStore(db), auth_store=AuthStore(db),
    )


def _seed(db: str, username: str, role: str) -> None:
    async def run():
        s = AuthStore(db)
        await s.init()
        await s.create_user(username, hash_password("pw12345678"), role)
        await s.close()
    asyncio.run(run())


def _login(c: TestClient, username: str) -> dict:
    r = c.post("/api/auth/login", json={"username": username, "password": "pw12345678"})
    assert r.status_code == 200
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_store_round_trip_and_rejects_unknown(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    _seed(db, "a", "admin")

    async def run():
        s = AuthStore(db)
        await s.init()
        uid = (await s.get_user_by_username("a"))["id"]
        assert await s.get_language(uid) is None
        await s.set_language(uid, "en")
        assert await s.get_language(uid) == "en"
        await s.set_language(uid, None)
        assert await s.get_language(uid) is None
        try:
            await s.set_language(uid, "de")
        except ValueError:
            pass
        else:
            raise AssertionError("expected ValueError")
        await s.close()
    asyncio.run(run())


def test_init_migrates_pre_language_users_table(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    con = sqlite3.connect(db)
    con.execute(
        "CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE COLLATE NOCASE,"
        " password_hash TEXT NOT NULL, role TEXT NOT NULL, disabled INTEGER NOT NULL DEFAULT 0,"
        " created_at TEXT NOT NULL, last_login_at TEXT)"
    )
    con.commit()
    con.close()

    async def run():
        s = AuthStore(db)
        await s.init()
        await s.init()  # idempotent
        await s.close()
    asyncio.run(run())
    cols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(users)")}
    assert "language" in cols


def test_reader_can_set_own_language_and_discovery_reports_it(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    _seed(db, "admin", "admin")
    _seed(db, "kid", "reader")
    with TestClient(_app(db)) as c:
        h = _login(c, "kid")
        assert c.get("/api/auth", headers=h).json()["user"]["language"] is None
        r = c.patch("/api/auth/me/preferences", json={"language": "en"}, headers=h)
        assert r.status_code == 200 and r.json() == {"ok": True, "language": "en"}
        assert c.get("/api/auth", headers=h).json()["user"]["language"] == "en"
        assert c.get("/api/auth/me", headers=h).json()["language"] == "en"
        # another user's preference is untouched
        ha = _login(c, "admin")
        assert c.get("/api/auth", headers=ha).json()["user"]["language"] is None


def test_preferences_validation(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    _seed(db, "u", "user")
    with TestClient(_app(db)) as c:
        h = _login(c, "u")
        assert c.patch("/api/auth/me/preferences", json={"language": "fr"},
                       headers=h).status_code == 422
        assert c.patch("/api/auth/me/preferences", json={}, headers=h).status_code == 422
        assert c.patch("/api/auth/me/preferences", json={"language": None},
                       headers=h).status_code == 200
        assert c.patch("/api/auth/me/preferences", json={"language": "nl"}).status_code == 401


def test_non_string_language_is_422_not_500(tmp_path):
    db = str(tmp_path / "ems.sqlite")
    _seed(db, "u", "user")
    with TestClient(_app(db)) as c:
        h = _login(c, "u")
        for bad in (["en"], {"x": 1}, 3):
            assert c.patch("/api/auth/me/preferences", json={"language": bad},
                           headers=h).status_code == 422


def test_legacy_mode_without_accounts_is_404(tmp_path):
    app = create_app(MockSource(), dry_run=True, dev_mode="mock")
    with TestClient(app) as c:
        assert c.patch("/api/auth/me/preferences", json={"language": "en"}).status_code == 404


def test_discovery_survives_language_lookup_failure(tmp_path, monkeypatch):
    db = str(tmp_path / "ems.sqlite")
    _seed(db, "u", "user")
    store = AuthStore(db)
    app = create_app(MockSource(), dry_run=True, dev_mode="mock",
                     settings_store=SettingsStore(db), auth_store=store)

    async def _boom(_uid):
        raise RuntimeError("db busy")

    with TestClient(app) as c:
        h = _login(c, "u")
        monkeypatch.setattr(store, "get_language", _boom)
        body = c.get("/api/auth", headers=h).json()
        assert body["authenticated"] is True
        assert body["user"]["language"] is None


def test_self_preference_paths_are_explicitly_view_and_not_session_only():
    from ems.web.authz import SELF_PREFERENCE_PATHS, Tier, required_tier, requires_session
    for path in SELF_PREFERENCE_PATHS:
        assert required_tier(path, "PATCH") == Tier.VIEW
        assert requires_session(path) is False
