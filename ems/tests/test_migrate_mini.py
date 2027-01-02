"""No production state. Optional Docker trial runs without a network."""

import asyncio
import io
import os
import shutil
import sqlite3
import subprocess
import time
from contextlib import closing
from pathlib import Path

import pytest

from ems import migrate_mini as mini
from ems.remote.devices import DeviceStore
from ems.remote.state import Enrolment, RemoteState
from ems.runtime import mini_transfer as worker
from ems.runtime.maintenance import mini_is_watching
from ems.sources.vehicle_tibber import TibberVehicle
from ems.storage.auth import AuthStore
from ems.storage.history import HistoryStore
from ems.storage.settings import SettingsStore
from ems.supervisor import container, native, protocol
from ems.supervisor.docker import Blocked, Engine
from ems.tests.test_remote_devices import new_key
from ems.tests.test_supervisor_container import CID, IMAGE, FakeEngine

STARTER = Path(__file__).resolve().parents[2] / "config.yaml"


@pytest.fixture
def site(tmp_path):
    root, home = tmp_path / "source", tmp_path / "host/Container"
    data = root / "ems/data"
    data.mkdir(parents=True)
    shutil.copyfile(STARTER, root / "config.yaml")
    db = str(data / worker.DB)

    async def seed():
        store, auth, settings = HistoryStore(db), AuthStore(db), SettingsStore(db)
        for obj in (store, auth, settings):
            await obj.init()
        runtime = SettingsStore(db, table="runtime_state")
        await runtime.init()
        await runtime.set_many(
            {
                "control.go_live_at": "old",
                "control.live_watch_since": "old",
                "override.intent": "hold_reserve",
                "car.tibber.comparisons.v1": [],
            }
        )
        await runtime.close()
        user_id = await auth.create_user("test", "unused", "admin")
        phones = DeviceStore(db)
        code, _ = await phones.create_pairing_code(user_id)
        phone, _ = await phones.claim(code, "Test phone", new_key()[1])
        assert await phones.set_management(phone.id, True)
        await phones.create_pairing_code(user_id)
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute(
                "INSERT INTO auth_tokens(user_id,token_hash,kind,created_at) "
                "VALUES (?, 'test', 'session', 'fixture')",
                (user_id,),
            )
        await settings.set_many(
            {
                "strategy.nightly_full": True,
                "ev.tibber_smart_charging": True,
                "control.dry_run": False,
                "control.operational": True,
                "ev.circuit_a": 16,
            }
        )
        for obj in (store, auth, settings):
            await obj.close()

    asyncio.run(seed())
    remote = RemoteState(data)
    remote.ensure_keys()
    remote.save(Enrolment("test", "example.invalid", "relay.invalid", "test"))
    TibberVehicle(data / "secrets/tibber-vehicle.json", db_path=db).save(
        dict(
            home_id="test",
            device_id="test",
            access_token="test",
            refresh_token="test",
            client_id="test",
            pkce=True,
        )
    )
    return root, home


def pause_native(root):
    with closing(sqlite3.connect(root / "ems/data/ems.sqlite")) as db, db:
        db.executemany(
            "UPDATE settings SET value=? WHERE key=?",
            [("true", "control.dry_run"), ("false", "control.operational")],
        )


class EngineFixture(FakeEngine):
    def request(self, method, path, body=None, *, missing=False):
        if method == "DELETE" and path == "/containers/" + CID:
            self.item = None
            return {}
        reply = super().request(method, path, body, missing=missing)
        if path.startswith("/images/"):
            reply["Config"]["Labels"].update({"org.ems.mini": "1", "org.ems.trial": "full-1"})
        return reply


def archive(root, folder):
    native.snapshot(root, folder)
    stream = io.BytesIO()
    worker.send_copy(folder, stream, "test")
    return stream.getvalue()


def test_transfer_keeps_identity_and_preferences_but_no_control(site, tmp_path):
    root, _ = site
    target = tmp_path / "volume"
    target.mkdir()
    source = root / "ems/data"
    with closing(sqlite3.connect(source / worker.DB)) as live:
        live.execute("PRAGMA journal_mode=WAL")
        live.execute("INSERT OR REPLACE INTO settings VALUES ('ev.circuit_a','13')")
        live.commit()
        payload = archive(root, tmp_path / "copy")
    worker.receive_copy(io.BytesIO(payload), target, "test")
    worker.validate(target, STARTER)
    worker.watch_only(target / worker.DB)
    assert RemoteState(source).pins() == RemoteState(target).pins()
    with closing(sqlite3.connect(target / worker.DB)) as db:
        prefs = dict(db.execute("SELECT key,value FROM settings"))
        assert prefs["ev.circuit_a"] == "13"
        assert prefs["strategy.nightly_full"] == prefs["ev.tibber_smart_charging"] == "true"
        assert prefs["control.dry_run"] == "true" and prefs["control.operational"] == "false"
        assert db.execute("SELECT management FROM remote_devices").fetchall() == [(1,)]
        assert db.execute("SELECT count(*) FROM remote_pairing_codes").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM auth_tokens").fetchone() == (0,)
        keys = {row[0] for row in db.execute("SELECT key FROM runtime_state")}
        assert keys == {"car.tibber.comparisons.v1"}
    assert mini_is_watching(str(target / worker.DB))
    assert not mini_is_watching(str(source / worker.DB))
    with closing(sqlite3.connect(source / worker.DB)) as db:
        assert dict(db.execute("SELECT key,value FROM settings"))["control.dry_run"] == "false"


def test_invalid_transfer_is_never_accepted(site, tmp_path):
    root, _ = site
    payload = archive(root, tmp_path / "copy")
    for n, data in enumerate((payload[:-1], payload + b"x", payload[:-1] + b"!", b"[]\n")):
        target = tmp_path / str(n)
        target.mkdir()
        with pytest.raises(ValueError):
            worker.receive_copy(io.BytesIO(data), target, "test")
    with pytest.raises(ValueError):
        worker.receive_copy(io.BytesIO(payload), tmp_path / "copy", "test")
    target = tmp_path / "other"
    target.mkdir()
    with pytest.raises(ValueError):
        worker.receive_copy(io.BytesIO(payload), target, "other")
    (target / "secrets").symlink_to(tmp_path / "copy/secrets")
    with pytest.raises(ValueError):
        worker.manifest(target)


def test_one_owner_and_only_stopped_rollback(site, monkeypatch):
    root, home = site
    db = root / "ems/data/ems.sqlite"
    pause_native(root)
    engine = EngineFixture()
    with pytest.raises(Blocked):
        container.prepare(home, engine, IMAGE, "mini")
    with mini.exclusive(Path(str(db) + ".owner")), pytest.raises(BlockingIOError):
        mini.transfer(root, home, engine, IMAGE, "test")
    monkeypatch.setattr(container, "Engine", lambda path: engine)
    monkeypatch.setattr(mini, "import_volume", lambda *args: None)
    mini.transfer(root, home, engine, IMAGE, "test")
    assert container.status(home)["desired"] == "stopped" and engine.starts == 0
    with pytest.raises(RuntimeError):
        protocol.claim(db)
    container.command(home, "start")
    with pytest.raises(Blocked):
        mini.rollback(root, home)
    container.command(home, "stop")
    engine.item["State"]["Status"] = "running"
    with pytest.raises(Blocked):
        mini.rollback(root, home)
    engine.item["State"]["Status"] = "exited"
    mini.rollback(root, home)
    os.close(protocol.claim(db))
    with pytest.raises(Blocked):
        container.command(home, "start")
    assert engine.item is None and engine.volume


def test_import_failure_cannot_start(site, monkeypatch):
    root, home = site
    pause_native(root)
    engine = EngineFixture()

    def fail(*args):
        raise Blocked("trial")

    monkeypatch.setattr(mini, "import_volume", fail)
    with pytest.raises(Blocked, match="trial"):
        mini.transfer(root, home, engine, IMAGE, "test")
    assert not mini.marker_path(root).exists() and engine.item is None
    with pytest.raises(Blocked, match="incomplete"):
        container.command(home, "start")


@pytest.mark.skipif(not os.getenv("EMS_TEST_MINI_IMAGE"), reason="explicit local Docker trial")
def test_disposable_mini_container(site, monkeypatch):
    original = mini.Installation.spec

    def networkless(installation):
        spec = original(installation)
        assert installation.profile == "mini"
        assert set(spec["HostConfig"]["PortBindings"]) == {"8080/tcp"}
        spec["HostConfig"].update(NetworkMode="none", PortBindings={})
        return spec

    monkeypatch.setattr(mini.Installation, "spec", networkless)
    root, home = site
    engine = Engine(mini.socket_path())
    image = os.environ["EMS_TEST_MINI_IMAGE"]
    release = mini.tomllib.loads((STARTER.parent / "pyproject.toml").read_text())["project"][
        "version"
    ]
    try:
        with pytest.raises(Blocked, match="transfer_version_space_or_integrity"):
            mini.rehearse(root, engine, image, "wrong-version")
        mini.rehearse(root, engine, image, release)
        assert not home.exists() and not mini.marker_path(root).exists()
        with pytest.raises(Blocked, match="watch_only_first"):
            mini.transfer(root, home, engine, image, release)
        pause_native(root)
        mini.transfer(root, home, engine, image, release)
        assert container.status(home)["desired"] == "stopped"
        assert not container.runtime(home).inspect(None)["State"]["Running"]
        manager = container.Manager(container.runtime(home), home)
        with closing(container.database(home)) as journal:
            for action, expected in (("start", "healthy"), ("stop", "stopped")):
                container.command(home, action)
                until = time.monotonic() + 100
                while (phase := manager.tick(journal)) != expected:
                    assert phase in {"starting", "warming", "stopping", "rechecking"}, phase
                    assert time.monotonic() < until
                    time.sleep(1)
        mini.rollback(root, home)
        adapter = container.runtime(home)
        check = """import sqlite3
with sqlite3.connect('file:/data/ems.sqlite?mode=ro&immutable=1',uri=True) as db:
    s=dict(db.execute('SELECT key,value FROM settings'))
    assert s['ev.tibber_smart_charging']==s['strategy.nightly_full']=='true'
    assert s['control.dry_run']=='true' and s['control.operational']=='false'
    assert s['ev.circuit_a']=='16'
"""
        subprocess.run(
            [
                "/usr/local/bin/docker",
                "--host",
                "unix://" + str(engine.path),
                "run",
                "--rm",
                "--pull=never",
                "--network=none",
                "--read-only",
                "--cap-drop=ALL",
                "--user=65532:65532",
                "--mount",
                f"type=volume,source={adapter.install.volume},target=/data,readonly",
                "--entrypoint",
                "/app/.venv/bin/python",
                image,
                "-c",
                check,
            ],
            check=True,
            timeout=60,
        )
    finally:
        if (home / "installation.json").exists():
            adapter = container.runtime(home)
            item = adapter.inspect(None)
            if item and item["State"]["Status"] == "running":
                adapter.terminate(item["Id"])
                for _ in range(60):
                    time.sleep(1)
                    item = adapter.inspect(item["Id"])
                    if item["State"]["Status"] == "exited":
                        break
            if item and item["State"]["Status"] in ("created", "exited"):
                engine.request("DELETE", "/containers/" + item["Id"])
            if adapter.inspect(None) is None:
                engine.request("DELETE", "/volumes/" + adapter.install.volume)


def test_unloaded_requires_disabled_jobs_and_positive_missing_status(monkeypatch):
    labels = ["com.jeroenniesen.ems", "com.jeroenniesen.ems.watchdog"]
    present = set(labels)
    result = 113

    def launchctl(args, **kw):
        if args[1] == "print-disabled":
            return subprocess.CompletedProcess(
                args, 0, stdout="\n".join(f'    "{name}" => disabled' for name in present)
            )
        assert args[1] == "print"
        return subprocess.CompletedProcess(args, result)

    monkeypatch.setattr(subprocess, "run", launchctl)
    mini.require_unloaded()
    for code in (0, 1, 3):
        result = code
        with pytest.raises(Blocked):
            mini.require_unloaded()
    result = 113
    present.remove(labels[0])
    with pytest.raises(Blocked):
        mini.require_unloaded()


@pytest.mark.parametrize("damage", ["secret", "admin", "lock", "restore", "external_key"])
def test_source_checks_reject_incomplete_or_custom_installation(site, tmp_path, damage):
    root, _ = site
    copy = tmp_path / "copy"
    if damage == "restore":
        (root / "ems/data/ems.sqlite.restore").touch()
        with pytest.raises(ValueError):
            native.snapshot(root, copy)
        return
    native.snapshot(root, copy)
    if damage == "secret":
        (copy / "secrets/settings.key").unlink()
    if damage == "lock":
        (copy / "config.yaml").write_text("control: {dry_run: true}\n")
    with closing(sqlite3.connect(copy / worker.DB)) as db, db:
        if damage == "admin":
            db.execute("UPDATE users SET disabled=1")
        if damage == "external_key":
            db.execute(
                "INSERT OR REPLACE INTO settings(key,value) VALUES (?,?)",
                ("notify.apns_key_path", '"/external"'),
            )
    with pytest.raises((ValueError, RuntimeError, FileNotFoundError)):
        worker.validate(copy, STARTER)


def test_handover_cannot_resume_after_missing_marker_or_engine_change(site, monkeypatch):
    root, home = site
    pause_native(root)
    engine = EngineFixture()
    monkeypatch.setattr(container, "Engine", lambda path: engine)
    monkeypatch.setattr(mini, "import_volume", lambda *args: None)
    mini.transfer(root, home, engine, IMAGE, "test")
    engine.daemon = "other"
    with pytest.raises(Blocked, match="engine_changed"):
        mini.rollback(root, home)
    assert mini.marker_path(root).exists()
    engine.daemon = "first"
    container.command(home, "start")
    mini.marker_path(root).write_text("unrelated")
    manager = container.Manager(container.runtime(home), home)
    with closing(container.database(home)) as db:
        assert manager.tick(db) == "handover_incomplete"
    assert engine.starts == 0
