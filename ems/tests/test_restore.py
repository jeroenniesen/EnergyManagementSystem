"""Backups from the app: download, a second folder, low disk space, and restoring one."""
import asyncio
import json
import os
import shutil
import sqlite3
import threading
import time
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from ems.authn import hash_password
from ems.control.go_live import GO_LIVE_STAMP_KEY, LIVE_WATCH_SINCE_KEY
from ems.control.mode_controller import ModeController
from ems.domain import PhysicalMode
from ems.lifecycle import Lifecycle
from ems.settings import effective_settings
from ems.sources.battery import MockBatteryDriver
from ems.sources.mock import MockSource
from ems.storage import restore
from ems.storage.audit import AuditStore
from ems.storage.auth import AuthStore
from ems.storage.control_state import ControlStateStore
from ems.storage.history import HistoryStore
from ems.storage.settings import SettingsStore
from ems.web import api as api_module
from ems.web.api import _run_backup, _run_disk_check, create_app


class _Notifier:
    def __init__(self):
        self.sent = []

    async def send(self, key, title, body, **kw):
        self.sent.append(key)


def _database(path, *, users=("admin",), price=30.0):
    """An EMS database that is live: control on, stamp set."""
    db = str(path)

    async def fill():
        history = HistoryStore(db)
        await history.init()
        await history.close()
        settings, state = SettingsStore(db), SettingsStore(db, table="runtime_state")
        await settings.init()
        await state.init()
        await settings.set_many({"control.dry_run": False, "control.operational": True,
                                 "battery.purchase_eur": price})
        await state.set_many({GO_LIVE_STAMP_KEY: "2026-01-01T00:00:00+00:00",
                              LIVE_WATCH_SINCE_KEY: "2026-01-01T00:00:00+00:00"})
        await settings.close()
        await state.close()
        auth = AuthStore(db)
        await auth.init()
        for i, name in enumerate(users):
            await auth.create_user(name, hash_password("pw12345678"),
                                   "admin" if i == 0 else "user")
        await auth.close()

    asyncio.run(fill())
    return db


def _rows(db, sql):
    with sqlite3.connect(db) as con:
        rows = con.execute(sql).fetchall()
    con.close()
    return rows


def _settings(db):
    return {k: json.loads(v) for k, v in _rows(db, "SELECT key, value FROM settings")}


def _backup(tmp_path, **kw):
    (tmp_path / "old").mkdir()
    db = _database(tmp_path / "old" / "ems.sqlite", **kw)
    dest = tmp_path / "ems-20261201.sqlite"
    with sqlite3.connect(db) as con:
        con.execute("VACUUM INTO ?", (str(dest),))
    con.close()
    return dest


def test_restore_brings_back_settings_in_watch_only_and_keeps_current_access(tmp_path):
    backup = _backup(tmp_path, users=("admin", "removed"), price=10.0)
    before = backup.read_bytes()
    live = _database(tmp_path / "ems.sqlite", users=("admin", "new"), price=20.0)

    restore.stage(backup, live)
    assert _settings(live)["battery.purchase_eur"] == 20.0  # nothing changes before the restart
    assert restore.apply_pending(live) is True

    settings = _settings(live)
    assert settings["battery.purchase_eur"] == 10.0
    assert settings["control.dry_run"] is True and settings["control.operational"] is False
    assert _rows(live, "SELECT key FROM runtime_state") == []
    assert {u for u, in _rows(live, "SELECT username FROM users")} == {"admin", "new"}
    assert backup.read_bytes() == before
    kept = list((tmp_path / "backups").glob("before-restore-*.sqlite"))
    assert len(kept) == 1 and _settings(kept[0])["battery.purchase_eur"] == 20.0
    assert restore.apply_pending(live) is False  # once


def test_sessions_survive_and_indexes_stay_usable(tmp_path):
    backup = _backup(tmp_path)
    live = _database(tmp_path / "ems.sqlite")
    restore.stage(backup, live)
    restore.apply_pending(live)

    async def reopen():
        auth = AuthStore(live)
        await auth.init()
        await auth.create_user("later", hash_password("pw12345678"), "user")
        await auth.close()

    asyncio.run(reopen())
    assert _rows(live, "PRAGMA integrity_check") == [("ok",)]


def _damage(path):
    with open(path, "r+b") as f:
        f.seek(4096 * 3)
        f.write(b"\xff" * 4096 * 10)


def _newer(path):
    with sqlite3.connect(path) as con:
        con.execute("PRAGMA user_version = 9999")
    con.close()


def _other(path):
    path.unlink()
    with sqlite3.connect(path) as con:
        con.execute("CREATE TABLE x (y)")
    con.close()


def _trigger(path):
    with sqlite3.connect(path) as con:
        con.execute("CREATE TRIGGER t AFTER INSERT ON settings BEGIN DELETE FROM settings; END")
    con.close()


@pytest.mark.parametrize("change, reason", [
    (_damage, "damaged"), (_newer, "newer_version"), (_other, "not_ems"), (_trigger, "not_ems"),
    (lambda p: p.write_bytes(b"hello" * 1000), "damaged"),
])
def test_unusable_files_are_refused_and_nothing_is_staged(tmp_path, change, reason):
    backup = _backup(tmp_path)
    change(backup)
    live = _database(tmp_path / "ems.sqlite")
    with pytest.raises(restore.NotRestorable) as err:
        restore.stage(backup, live)
    assert err.value.reason == reason
    assert restore.apply_pending(live) is False


def test_a_forgotten_restore_expires(tmp_path):
    live = _database(tmp_path / "ems.sqlite", price=20.0)
    restore.stage(_backup(tmp_path, price=10.0), live)
    old = time.time() - restore.MAX_STAGED_SECONDS - 5
    os.utime(live + ".restore", (old, old))
    assert restore.apply_pending(live) is False
    assert not os.path.exists(live + ".restore")
    assert _settings(live)["battery.purchase_eur"] == 20.0


def test_a_failed_swap_keeps_the_current_database(tmp_path, monkeypatch):
    live = _database(tmp_path / "ems.sqlite", price=20.0)
    restore.stage(_backup(tmp_path, price=10.0), live)
    real = os.replace

    def replace(src, dst):
        if str(src).endswith(".restore"):
            raise OSError("disk")
        real(src, dst)

    monkeypatch.setattr(os, "replace", replace)
    assert restore.apply_pending(live) is False
    assert _settings(live)["battery.purchase_eur"] == 20.0


def test_access_revoked_after_preparing_stays_revoked(tmp_path):
    live = _database(tmp_path / "ems.sqlite", users=("admin", "lost"))
    restore.stage(_backup(tmp_path, users=("admin", "lost")), live)
    with sqlite3.connect(live) as con:
        con.execute("DELETE FROM users WHERE username = 'lost'")
    con.close()
    assert restore.apply_pending(live) is True
    assert _rows(live, "SELECT username FROM users") == [("admin",)]


@pytest.mark.parametrize("mode, applied", [(PhysicalMode.CHARGE, False), (PhysicalMode.AUTO, True)])
def test_a_crash_while_charging_cancels_the_restore(tmp_path, mode, applied):
    live = _database(tmp_path / "ems.sqlite", price=20.0)
    restore.stage(_backup(tmp_path, price=10.0), live)
    controller = ModeController(
        MockBatteryDriver(), Lifecycle(dry_run=False), dry_run=False,
        on_state_change=(state := ControlStateStore(live)).save)
    state.init()
    controller.last_confirmed_action = mode
    controller._persist()
    assert restore.apply_pending(live) is applied
    assert _settings(live)["battery.purchase_eur"] == (10.0 if applied else 20.0)
    assert not restore.prepared(live)


# --- API -----------------------------------------------------------------------------------------
@pytest.fixture
def api(tmp_path):
    db = _database(tmp_path / "ems.sqlite", users=("admin", "guest"))
    app = create_app(
        MockSource(), dry_run=True, dev_mode="mock", store=HistoryStore(db),
        settings_store=SettingsStore(db), override_store=SettingsStore(db, table="runtime_state"),
        audit_store=AuditStore(db), auth_store=AuthStore(db), runtime_stall_exit_seconds=0)
    with TestClient(app) as client:
        def headers(name="admin"):
            r = client.post("/api/auth/login", json={"username": name, "password": "pw12345678"})
            return {"Authorization": f"Bearer {r.json()['token']}"}

        yield client, headers, tmp_path


def test_download_then_upload_the_same_file(api):
    client, headers, tmp_path = api
    h = headers()
    r = client.get("/api/backups/download", headers=h)
    assert r.status_code == 200 and r.content.startswith(b"SQLite format 3")
    assert r.headers["cache-control"] == "no-store"
    assert list((tmp_path / "backups").glob(".transfer-*")) == []

    up = client.post("/api/backups/restore/upload", headers=h, content=r.content)
    assert up.status_code == 200 and up.json()["prepared"] is True
    assert client.get("/api/backups", headers=h).json()["prepared"] is True
    assert client.delete("/api/backups/restore", headers=h).status_code == 200
    assert client.get("/api/backups", headers=h).json()["prepared"] is False
    assert list((tmp_path / "backups").glob(".transfer-*")) == []
    bad = client.post("/api/backups/restore/upload", headers=h, content=b"no database")
    assert bad.status_code == 422 and bad.json()["reason"] == "damaged"


def test_only_an_admin_session_reaches_backups(api):
    client, headers, _ = api
    for h, status in (({}, 401), (headers("guest"), 403)):
        assert client.get("/api/backups", headers=h).status_code == status
        assert client.get("/api/backups/download", headers=h).status_code == status
        assert client.post("/api/backups/restore", headers=h, json={}).status_code == status
        assert client.post("/api/backups/restore/upload", headers=h).status_code == status


def test_without_accounts_backups_are_closed(tmp_path):
    store = HistoryStore(str(tmp_path / "ems.sqlite"))
    app = create_app(MockSource(), dry_run=True, dev_mode="mock", store=store,
                     runtime_stall_exit_seconds=0)
    with TestClient(app) as client:
        assert client.get("/api/backups/download").status_code == 403


@pytest.mark.parametrize("name, status", [
    ("../ems.sqlite", 400), ("ems-20260101.sqlite", 404), (None, 400), (["x"], 400)])
def test_only_daily_backups_can_be_named(api, name, status):
    client, headers, _ = api
    r = client.post("/api/backups/restore", headers=headers(), json={"name": name})
    assert r.status_code == status


def test_a_listed_backup_can_be_prepared(api):
    client, headers, tmp_path = api
    h = headers()
    (tmp_path / "backups").mkdir(exist_ok=True)
    shutil.copy(_backup(tmp_path), tmp_path / "backups" / "ems-20261201.sqlite")
    names = [b["name"] for b in client.get("/api/backups", headers=h).json()["backups"]]
    assert "ems-20261201.sqlite" in names
    r = client.post("/api/backups/restore", headers=h, json={"name": "ems-20261201.sqlite"})
    assert r.status_code == 200


# --- second folder and disk space ----------------------------------------------------------------
def _run_daily(store, notifier, folder, keep=2):
    state = {}
    asyncio.run(_run_backup(store, store.db_path, keep, state, notifier, second_folder=folder))
    return state


def test_second_folder_gets_a_copy_and_rotates(tmp_path):
    store, notifier = HistoryStore(str(tmp_path / "ems.sqlite")), _Notifier()
    asyncio.run(store.init())
    second = tmp_path / "usb"
    second.mkdir()
    (second / "photo.jpg").write_text("mine")
    (second / "ems-2024-12-24.sqlite").write_text("a download the owner keeps here")
    for day in ("20250101", "20250102"):
        (second / f"ems-{day}.sqlite").write_text("old")
    assert _run_daily(store, notifier, str(second))["second_ok"] is True
    today = f"ems-{datetime.now(UTC):%Y%m%d}.sqlite"
    assert sorted(p.name for p in second.iterdir()) == [
        "ems-2024-12-24.sqlite", "ems-20250102.sqlite", today, "photo.jpg"]
    assert notifier.sent == []


def test_a_disconnected_drive_is_reported_and_not_recreated(tmp_path):
    store, notifier = HistoryStore(str(tmp_path / "ems.sqlite")), _Notifier()
    asyncio.run(store.init())
    state = _run_daily(store, notifier, str(tmp_path / "gone"))
    assert state["last_backup_ok"] is True and state["second_ok"] is False
    assert notifier.sent == ["backup_failed"] and not (tmp_path / "gone").exists()


def test_a_hanging_drive_is_reported_and_not_tried_again(tmp_path, monkeypatch):
    store, notifier = HistoryStore(str(tmp_path / "ems.sqlite")), _Notifier()
    asyncio.run(store.init())
    release, started = threading.Event(), []
    monkeypatch.setattr(api_module, "_SECOND_COPY_SECONDS", 0.05)
    monkeypatch.setattr(api_module, "_copy_to_second_folder",
                        lambda *a: (started.append(1), release.wait(5)))
    try:
        assert _run_daily(store, notifier, "/nas")["second_ok"] is False
        assert _run_daily(store, notifier, "/nas")["second_ok"] is False
    finally:
        release.set()
    assert started == [1] and notifier.sent == ["backup_failed"] * 2


def test_a_missing_folder_is_refused_on_save_but_stays_configured(api):
    client, headers, tmp_path = api
    key, h = "history.second_backup_folder", headers()
    r = client.post("/api/settings", headers=h, json={key: str(tmp_path / "gone")})
    assert r.status_code == 422 and key in r.json()["errors"]
    assert client.post("/api/settings", headers=h, json={key: str(tmp_path)}).status_code == 200
    assert effective_settings({key: "/Volumes/unplugged"})[key] == "/Volumes/unplugged"


def test_low_disk_space_notifies_once_until_there_is_room_again(tmp_path, monkeypatch):
    db = tmp_path / "ems.sqlite"
    db.write_bytes(b"x")
    notifier, state, gb = _Notifier(), {}, 1024 ** 3
    for free in (5, 0.9, 0.5, 1.1, 0.9, 1.3, 0.9):
        monkeypatch.setattr(shutil, "disk_usage",
                            lambda _p, f=free: SimpleNamespace(free=int(f * gb)))
        asyncio.run(_run_disk_check(str(db), notifier, state))
    assert notifier.sent == ["watchdog_disk_low"] * 2


def test_restore_preserves_role_choices_but_clears_plug_permission_and_proof(tmp_path):
    from ems.consumers.plug_history import PlugStore
    from ems.consumers.plug_model import Reading
    from ems.roles import CONFIG_KEY, EVIDENCE_KEY, Config, State

    backup = _backup(tmp_path)
    plugs = PlugStore(str(backup))
    plugs.init()
    uid = plugs.save(("Garage", "other", "", ""), "ha", "car", None,
                     Reading(500), 100, purpose="car", switching=True)
    choice = Config(leading=True, ev=("plug:" + uid,)).dump()
    state = State(str(backup))
    state.put(CONFIG_KEY, choice)
    state.put(EVIDENCE_KEY, {"hours": 200})
    live = _database(tmp_path / "ems.sqlite")
    restore.stage(backup, live)
    assert restore.apply_pending(live)
    assert not PlugStore(str(live)).targets()[0]["switching"]
    assert State(str(live)).get(CONFIG_KEY) == dict(choice, leading=False)
    assert State(str(live)).get(EVIDENCE_KEY) is None
    assert plugs.targets()[0]["switching"]
