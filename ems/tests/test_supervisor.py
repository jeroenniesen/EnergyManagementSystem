"""No launchctl operations, user profiles, real meters or internet access."""

from __future__ import annotations

import asyncio
import os
import plistlib
import socket
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from ems.runtime.supervisor_probe import check_copy
from ems.storage.history import HistoryStore
from ems.storage.settings import SettingsStore
from ems.supervisor.mac import LABEL, build_zip, revert, validate
from ems.supervisor.native import Native, digest, snapshot
from ems.supervisor.protocol import Channel, claim, valid_start
from ems.supervisor.service import Supervisor, admit, initialize, read_status, record


@pytest.fixture
def site(tmp_path, monkeypatch):
    for key in ("EMS_DB_PATH", "EMS_OWNER_FD", "EMS_EVENT_FD", "EMS_SECRET_KEY"):
        monkeypatch.delenv(key, raising=False)
    host = Native(tmp_path / "Mac Mini", tmp_path / "core")
    host.database.parent.mkdir(parents=True)
    (host.root / "config.yaml").write_text("dev: {mode: mock}\ncontrol: {dry_run: true}\n")
    host.slot.mkdir()
    (host.slot / "example").write_text("ok")

    async def seed():
        store = HistoryStore(str(host.database))
        await store.init()
        await store.close()
        settings = SettingsStore(str(host.database))
        await settings.init()
        await settings.set_many(
            {"ev.circuit_a": 16, "ev.tibber_smart_charging": True, "prices.tibber_token": "fixture"}
        )
        await settings.close()

    asyncio.run(seed())
    return host


def test_snapshot_includes_wal_and_matches_key(site, tmp_path):
    with closing(sqlite3.connect(site.database)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("UPDATE settings SET value='13' WHERE key='ev.circuit_a'")
        db.commit()
        snapshot(site.root, tmp_path / "copy")
    copy = tmp_path / "copy"
    check_copy(copy)
    with closing(sqlite3.connect(copy / "ems.sqlite")) as db:
        assert (
            db.execute("SELECT value FROM settings WHERE key='ev.circuit_a'").fetchone()[0] == "13"
        )
    (copy / "secrets/settings.key").unlink()
    with pytest.raises(RuntimeError, match="missing"):
        check_copy(copy)


def test_claim_survives_parent_close(tmp_path, monkeypatch):
    db = tmp_path / "a.sqlite"
    fd = claim(db)
    monkeypatch.setenv("EMS_OWNER_FD", str(os.dup(fd)))
    inherited = claim(db)
    os.close(fd)
    try:
        with pytest.raises(BlockingIOError):
            claim(db)
    finally:
        os.close(inherited)
    os.close(claim(db))


def test_channel_rejects_stale_boot_and_detects_detach(monkeypatch):
    parent, child = socket.socketpair()
    monkeypatch.setenv("EMS_EVENT_FD", str(child.detach()))
    monkeypatch.setenv("EMS_BOOT_EPOCH", "23")
    channel = Channel()
    channel.started("a" * 32)
    message = parent.recv(512)
    assert valid_start(message, 23)
    assert not valid_start(message, 22)
    assert not valid_start(b"not-json", 23)
    assert channel.status() == "managed"
    parent.close()
    assert channel.status() == "detached"
    channel.socket.close()


@pytest.mark.parametrize("fail", [False, True])
def test_precommit_rollback_and_relogin(site, tmp_path, fail, monkeypatch):
    home = tmp_path / "state"
    home.mkdir()
    initialize(home, digest(site.slot))
    trials = []

    def probe(_host):
        trials.append(True)
        if fail:
            raise subprocess.CalledProcessError(1, ["trial"])

    monkeypatch.setattr(Native, "probe", probe)
    monkeypatch.setattr(Native, "verify_original", lambda self: None)
    monkeypatch.setattr(Native, "_trial", lambda self, path: check_copy(Path(path)))
    with closing(sqlite3.connect(home / "state.sqlite")) as db:
        expected = "legacy" if fail else "native"
        assert admit(home, site, db) == expected
        assert admit(home, site, db) == expected
        assert trials == [True]
        assert read_status(home)["slot"] == expected
        if not fail:
            (site.slot / "example").write_text("different")
            assert admit(home, site, db) == "legacy"


def test_block_restore_then_recover_from_interrupted_checkpoint(site, tmp_path, monkeypatch):
    initialize(tmp_path, digest(site.slot))
    staged = Path(str(site.database) + ".restore")
    staged.touch()
    with closing(sqlite3.connect(tmp_path / "state.sqlite")) as db:
        with pytest.raises(ValueError, match="restore"):
            admit(tmp_path, site, db)
        staged.unlink()
        record(db, "checkpoint")
        (tmp_path / "leftover").mkdir()
        monkeypatch.setattr(Native, "_trial", lambda *args: None)
        monkeypatch.setattr(Native, "probe", lambda self: None)
        assert admit(tmp_path, site, db) == "native"
        check_copy(tmp_path / "checkpoint")


def test_budget_survives_supervisor_restart(site, tmp_path):
    initialize(tmp_path, digest(site.slot))
    with closing(sqlite3.connect(tmp_path / "state.sqlite")) as db:
        record(db, "activated", slot="native")
        for _ in range(3):
            record(db, "starting", start=True)
    Supervisor().run(tmp_path, site)
    assert read_status(tmp_path)["last_event"] == "recovery_required"


def test_installer_refuses_custom_agent_and_revert_conflict(site, tmp_path):
    service = {
        "Label": LABEL,
        "KeepAlive": True,
        "WorkingDirectory": str(site.root),
        "EnvironmentVariables": {"EMS_SUPERVISED": "1"},
        "ProgramArguments": ["uv", "run", "python", "-m", "ems.main"],
    }
    wd = plistlib.dumps(
        {
            "Label": LABEL + ".watchdog",
            "WorkingDirectory": str(site.root),
            "ProgramArguments": [
                "uv",
                "run",
                "--no-sync",
                "--frozen",
                "python",
                "-m",
                "ems.watchdog",
                "--once",
            ],
        }
    )
    original = plistlib.dumps(service)
    validate(site.root, original, wd)
    service["EnvironmentVariables"]["EMS_DB_PATH"] = "elsewhere"
    with pytest.raises(ValueError):
        validate(site.root, plistlib.dumps(service), wd)
    agent = tmp_path / "agent"
    agent.write_bytes(b"edited")
    (tmp_path / "previous.plist").write_bytes(original)
    (tmp_path / "managed.plist").write_bytes(b"installed")
    with pytest.raises(ValueError):
        revert(tmp_path, agent)
    agent.write_bytes(b"installed")
    revert(tmp_path, agent)
    assert agent.read_bytes() == original


def test_zip_runs_without_site_packages(tmp_path):
    archive = tmp_path / "manager.pyz"
    build_zip(archive)
    subprocess.run([sys.executable, "-I", "-S", str(archive), "self-test"], check=True, timeout=10)


def test_checkpoint_error_falls_back_only_to_verified_original(site, tmp_path, monkeypatch):
    initialize(tmp_path, digest(site.slot))

    def fail(_host, _folder):
        raise OSError("no space")

    monkeypatch.setattr(Native, "checkpoint", fail)
    with closing(sqlite3.connect(tmp_path / "state.sqlite")) as db:
        with pytest.raises(FileNotFoundError):
            admit(tmp_path, site, db)
        assert read_status(tmp_path)["slot"] == "pending"
        monkeypatch.setattr(Native, "verify_original", lambda self: None)
        assert admit(tmp_path, site, db) == "legacy"
        assert read_status(tmp_path)["last_event"] == "checkpoint_failed"


def test_invalid_database_does_not_restart_forever(site, tmp_path):
    initialize(tmp_path, digest(site.slot))
    site.database.unlink()
    Supervisor().run(tmp_path, site)
    assert read_status(tmp_path)["last_event"] == "handover_blocked"
    assert not site.database.exists()


def test_staging_excludes_runtime_data_but_not_modules(site, tmp_path):
    from ems.supervisor.mac import stage
    from ems.supervisor.native import original_id

    packages = tmp_path / "packages"
    packages.mkdir()
    module = site.root / "ems/presets/data/secrets.py"
    module.parent.mkdir(parents=True)
    module.write_text("pass")
    staged = tmp_path / "build"
    stage(site.root, staged, packages)
    assert original_id(staged) == original_id(site.root)
    assert (staged / "ems/presets/data/secrets.py").is_file()
    assert not (staged / "ems/data").exists()


def test_upgrade_clones_wal_settings_and_matching_secrets(site, tmp_path):
    from ems.runtime.update_trial import clone

    copy = tmp_path / "candidate"
    copy.mkdir()
    with closing(sqlite3.connect(site.database)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("UPDATE settings SET value='13' WHERE key='ev.circuit_a'")
        db.commit()
        clone(site.database.parent, copy, site.root / "config.yaml")
    with closing(sqlite3.connect(copy / "ems.sqlite")) as db:
        assert db.execute("SELECT value FROM settings WHERE key='ev.circuit_a'").fetchone() == (
            "13",
        )
    assert (copy / "secrets/settings.key").is_file()
    assert not (site.database.parent / ".verified.sqlite").exists()


@pytest.mark.parametrize("defect", ["key", "restore", "link"])
def test_upgrade_refuses_damaged_or_pending_state(site, tmp_path, defect):
    from ems.runtime.update_trial import clone

    source = site.database.parent
    if defect == "key":
        (source / "secrets/settings.key").unlink()
    if defect == "restore":
        (source / "ems.sqlite.restore").touch()
    if defect == "link":
        (source / "link").symlink_to(tmp_path)
    dest = tmp_path / "candidate"
    dest.mkdir()
    with pytest.raises(RuntimeError):
        clone(source, dest, site.root / "config.yaml")


def test_maintenance_listener_is_watch_only_and_respects_veto(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from ems.runtime import maintenance

    async def verify():
        server = AsyncMock()
        monkeypatch.setattr(maintenance.asyncio, "start_unix_server", server)
        monkeypatch.setenv("EMS_CONTAINER_MANAGED", "1")
        control = Mock()
        state = SimpleNamespace(_restart_requested=False)
        db_path = str(tmp_path / "db")
        assert await maintenance.listen(control, state, db_path, locked=False) is None
        server.assert_not_awaited()
        await maintenance.listen(control, state, db_path, locked=True)
        request = server.await_args.args[0]
        reader = AsyncMock()
        reader.readline.return_value = b"drain-v1\n"
        writer = Mock()
        control.idle_for_restart.return_value = (False, "outstanding_write")
        await request(reader, writer)
        control.idle_for_restart.return_value = (True, "idle")
        monkeypatch.setenv("EMS_MINI_HANDOVER", "1")
        monkeypatch.setattr(maintenance, "mini_is_watching", lambda _: False)
        await request(reader, writer)
        control.mark_draining.assert_not_called()
        monkeypatch.delenv("EMS_MINI_HANDOVER")
        Path(db_path + ".restore").touch()
        await request(reader, writer)
        control.mark_draining.assert_not_called()
        writer.write.assert_not_called()
        assert not state._restart_requested

    asyncio.run(verify())


def test_recovery_portability_and_authentication(site, tmp_path, monkeypatch):
    from io import BytesIO

    from cryptography.exceptions import InvalidTag

    from ems.consumers.plug_history import PlugStore
    from ems.consumers.plug_model import Reading
    from ems.roles import CONFIG_KEY, EVIDENCE_KEY, Config, State
    from ems.runtime import recovery

    plugs = PlugStore(str(site.database))
    plugs.init()
    uid = plugs.save(("Charge", "other", "", ""), "ha", "car", None, Reading(500),
                     100, purpose="car", switching=True)
    choice = Config(leading=True, ev=("plug:" + uid,)).dump()
    state = State(str(site.database))
    state.put(CONFIG_KEY, choice)
    state.put(EVIDENCE_KEY, {"hours": 200})

    monkeypatch.setattr(recovery, "CONFIG", site.root / "config.yaml")
    work, restored = tmp_path / "scratch", tmp_path / "restored"
    work.mkdir()
    restored.mkdir()
    with closing(sqlite3.connect(site.database)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executemany(
            "INSERT OR REPLACE INTO settings(key,value) VALUES (?,?)",
            [
                ("control.operational", "true"),
                ("web.auth_token", '"discard"'),
                ("ev.circuit_a", "13"),
                ("strategy.nightly_full", "true"),
            ],
        )
        db.commit()
        info = recovery.snapshot(site.database.parent, work)
        assert db.execute("SELECT value FROM settings WHERE key='web.auth_token'").fetchone()
    key, stream = os.urandom(32), BytesIO()
    recovery.seal(work, info, key, stream)
    data = stream.getvalue()
    assert b"SQLite format" not in data and b"ev.circuit_a" not in data
    for invalid, wrong in (
        (data, os.urandom(32)),
        (data[:-1], key),
        (data + b"x", key),
        (data[:90] + bytes([data[90] ^ 1]) + data[91:], key),
    ):
        with pytest.raises(InvalidTag):
            recovery.restore(BytesIO(invalid), wrong, restored)
        assert not list(restored.iterdir())
    assert recovery.restore(BytesIO(data), key, restored) == info
    recovered = State(str(restored / recovery.DB))
    assert recovered.get(CONFIG_KEY) == dict(choice, leading=False)
    assert recovered.get(EVIDENCE_KEY) is None
    assert not PlugStore(recovered.db_path).targets()[0]["switching"]
    assert plugs.targets()[0]["switching"]
    with closing(sqlite3.connect(restored / recovery.DB)) as db:
        settings = dict(db.execute("SELECT key,value FROM settings"))
        assert settings["ev.circuit_a"] == "13"
        assert settings["strategy.nightly_full"] == settings["ev.tibber_smart_charging"] == "true"
        assert settings["control.dry_run"] == "true" and settings["control.operational"] == "false"
        assert "web.auth_token" not in settings
    with pytest.raises(ValueError, match="empty"):
        recovery.restore(BytesIO(data), key, restored)
    (site.database.parent / "ems.sqlite.restore").touch()
    with pytest.raises(ValueError, match="consistent"):
        recovery.snapshot(site.database.parent, tmp_path)
