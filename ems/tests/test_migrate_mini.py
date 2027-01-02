"""No production state. Optional Docker trial runs without a network."""

import asyncio
import io
import json
import os
import plistlib
import shutil
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

import pytest

from ems import migrate_mini as mini
from ems.remote.devices import DeviceStore
from ems.remote.push import COUNTER_FILE, RelayPush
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


@pytest.fixture
def installed_agents(site, tmp_path, monkeypatch):
    """Run the actual Darwin installer with a private HOME and stubbed external commands."""
    root, _ = site
    scripts = root / "scripts"
    scripts.mkdir()
    for name in ("install.sh", "preflight.sh"):
        shutil.copyfile(STARTER.parent / "scripts" / name, scripts / name)
    (root / "ems/web/frontend").mkdir(parents=True)
    tools = tmp_path / "bin"
    tools.mkdir()
    for cmd, body in {
        "uname": "echo Darwin",
        "uv": "exit 0",
        "node": "echo v22.24.0",
        "npm": "exit 0",
        "ipconfig": "exit 1",
        "launchctl": 'if [ "$1" = load ]; then touch "$HOME/loaded"; fi',
        "curl": """if [ -f "$HOME/loaded" ]; then echo '{"boot_id":"test"}'; fi""",
    }.items():
        tool = tools / cmd
        tool.write_text("#!/bin/sh\n" + body + "\n")
        tool.chmod(0o700)
    subprocess.run(
        ["bash", "scripts/install.sh"],
        cwd=root,
        env={"HOME": str(tmp_path), "PATH": f"{tools}:/usr/bin:/bin", "EMS_ALLOW_ROOT": "1"},
        check=True,
        capture_output=True,
        timeout=15,
    )
    for key in list(os.environ):
        if key.startswith("EMS_"):
            monkeypatch.delenv(key)
    monkeypatch.setattr(mini, "__file__", str(root / "ems/migrate_mini.py"))
    agents = tmp_path / "Library/LaunchAgents"
    return root, agents / f"{mini.mac.LABEL}.plist", agents / f"{mini.mac.LABEL}.watchdog.plist"


def test_installed_launchagents_are_valid_plists_and_pass_migration(installed_agents):
    root, agent, watchdog = installed_agents
    assert plistlib.loads(agent.read_bytes())["Label"] == mini.mac.LABEL
    assert plistlib.loads(watchdog.read_bytes())["ProgramArguments"][1:] == [
        "run",
        "--no-sync",
        "--frozen",
        "python",
        "-m",
        "ems.watchdog",
        "--once",
    ]
    mini.check_source(root, agent)


def test_legacy_watchdog_is_read_only_and_arguments_still_checked(installed_agents):
    root, agent, watchdog = installed_agents
    legacy = watchdog.read_bytes().replace(
        b"  <array>\n",
        b"  <array>\n"
        b"    <!-- --no-sync --frozen: a tick must never (re)install packages "
        b"into the venv EMS runs from,\n"
        b"         nor re-lock uv.lock. -->\n",
    )
    watchdog.write_bytes(legacy)
    mini.check_source(root, agent)
    assert watchdog.read_bytes() == legacy
    watchdog.write_bytes(legacy.replace(b"--once", b"--other"))
    with pytest.raises(ValueError, match="nonstandard LaunchAgent"):
        mini.check_source(root, agent)


@pytest.mark.parametrize("target", ["service", "watchdog"])
def test_broken_agent_stops_migration_without_traceback(
    installed_agents, target, monkeypatch, capsys
):
    root, agent, watchdog = installed_agents
    file = watchdog if target == "watchdog" else agent
    file.write_bytes(file.read_bytes().replace(b"<array>", b"<array><!-- bad -- private -->"))
    monkeypatch.chdir(root)
    monkeypatch.setenv("HOME", str(agent.parents[2]))
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(os, "getuid", lambda: 501)
    monkeypatch.setattr(os, "umask", lambda mode: 0o077)
    monkeypatch.setattr(sys, "argv", ["migrate_mini", "check", "--image", IMAGE])
    with pytest.raises(SystemExit) as exc:
        mini.main()
    assert exc.value.code == 2
    error = capsys.readouterr().err
    assert f"invalid_{target}_plist" in error
    assert "private" not in error and "Traceback" not in error


def pause_native(root):
    with closing(sqlite3.connect(root / "ems/data/ems.sqlite")) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS control_state(key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        db.execute(
            "INSERT OR REPLACE INTO control_state VALUES ('controller',?)",
            (json.dumps(dict(last_confirmed_action="auto", last_command_unconfirmed=False)),),
        )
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
        live.execute(
            "CREATE TABLE IF NOT EXISTS plug_details(id TEXT PRIMARY KEY,switching INTEGER)"
        )
        live.execute("INSERT INTO plug_details(id,switching) VALUES ('test',1)")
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
        assert db.execute("SELECT switching FROM plug_details").fetchall() == [(0,)]
        assert db.execute("SELECT management FROM remote_devices").fetchall() == [(1,)]
        assert db.execute("SELECT count(*) FROM remote_pairing_codes").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM auth_tokens").fetchone() == (0,)
        keys = {row[0] for row in db.execute("SELECT key FROM runtime_state")}
        assert keys == {"car.tibber.comparisons.v1"}
    assert mini_is_watching(str(target / worker.DB))
    assert not mini_is_watching(str(source / worker.DB))
    with closing(sqlite3.connect(source / worker.DB)) as db:
        assert dict(db.execute("SELECT key,value FROM settings"))["control.dry_run"] == "false"


def test_live_rehearsal_compares_same_snapshot_during_writes(site, tmp_path, monkeypatch):
    root, _ = site
    source = root / "ems/data" / worker.DB
    connect = sqlite3.connect

    class WriterAfterBackup(sqlite3.Connection):
        def backup(self, target, **kwargs):
            super().backup(target, **kwargs)
            with closing(connect(source)) as live, live:
                live.execute("INSERT INTO settings VALUES ('new_setting', 'true')")

    def connect_live(path, **kwargs):
        if path == source.as_uri() + "?mode=ro":
            kwargs["factory"] = WriterAfterBackup
        return connect(path, **kwargs)

    with closing(connect(source)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        monkeypatch.setattr(sqlite3, "connect", connect_live)
        native.snapshot(root, tmp_path / "copy")
        query = "SELECT count(*) FROM settings WHERE key='new_setting'"
        assert db.execute(query).fetchone() == (1,)
        with closing(connect(tmp_path / "copy" / worker.DB)) as copy:
            assert copy.execute(query).fetchone() == (0,)


def test_relay_push_state_round_trip(site, tmp_path):
    root, _ = site
    pause_native(root)
    source = root / "ems/data"
    target = tmp_path / "volume"
    target.mkdir()

    def next_push(folder):
        # A fixed clock proves the second value comes from persisted relay state.
        return RelayPush(RemoteState(folder), None, None, clock=lambda: 1234)._next_counter()

    sent = next_push(source)
    payload = archive(root, tmp_path / "copy")
    worker.receive_copy(io.BytesIO(payload), target, "test")
    worker.validate(target, STARTER)
    worker.watch_only(target / worker.DB)
    assert (RemoteState(target).dir / COUNTER_FILE).stat().st_mode & 0o777 == 0o600
    assert next_push(target) == sent + 1
    assert (RemoteState(source).dir / COUNTER_FILE).read_text() == str(sent)
    assert worker.return_guard(source) == worker.return_guard(target, frozen=True)


def test_finder_metadata_not_transferred(site, tmp_path):
    root, _ = site
    source = root / "ems/data"
    for parent in (source / "secrets", RemoteState(source).dir):
        (parent / ".DS_Store").write_bytes(b"private-metadata")
    payload = archive(root, tmp_path / "copy")
    assert b".DS_Store" not in payload and b"private-metadata" not in payload


@pytest.mark.parametrize(
    ("issue", "code"),
    [
        ("extra", "source_unexpected_file"),
        ("link", "source_unsafe_entry"),
        ("invalid", "source_invalid_push_counter"),
        ("overflow", "source_invalid_push_counter"),
        ("empty", "source_invalid_file_size"),
    ],
)
def test_incompatible_source_stops_before_docker(installed_agents, issue, code):
    root, agent, _ = installed_agents
    data = root / "ems/data"
    remote = RemoteState(data).dir
    if issue == "extra":
        (remote / "personal").write_bytes(b"private-data")
    elif issue == "link":
        (remote / ".DS_Store").symlink_to(data / worker.DB)
    else:
        counter = {"invalid": b"private-data", "overflow": b"18446744073709551616", "empty": b""}
        (remote / COUNTER_FILE).write_bytes(counter[issue])
    with pytest.raises(worker.TransferInputError) as error:
        mini.check_source(root, agent)
    assert str(error.value) == code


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

    def reject(*args):
        raise Blocked("return_requires_manual_reconciliation")

    monkeypatch.setattr(mini, "run_worker", reject)
    with pytest.raises(Blocked, match="reconciliation"):
        mini.rollback(root, home)
    assert mini.marker_path(root).exists() and engine.item
    monkeypatch.setattr(mini, "run_worker", lambda *args: None)

    def interrupted(*args, **kwargs):
        raise OSError("interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(mini, "watch_only", interrupted)
        with pytest.raises(OSError, match="interrupted"):
            mini.rollback(root, home)
    assert engine.item is None and mini.marker_path(root).exists()
    with pytest.raises(RuntimeError):
        protocol.claim(db)
    mini.rollback(root, home)
    with closing(sqlite3.connect(db)) as source:
        assert not source.execute("SELECT 1 FROM auth_tokens").fetchone()
        assert not source.execute("SELECT 1 FROM remote_pairing_codes").fetchone()
        assert not source.execute(
            "SELECT 1 FROM runtime_state WHERE key='control.go_live_at'"
        ).fetchone()
        assert worker.confirmed_auto(source)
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
    remote = RemoteState(root / "ems/data").dir
    (remote / COUNTER_FILE).write_text("1234567890")
    (remote / ".DS_Store").write_bytes(b"ignored")
    engine = Engine(mini.socket_path())
    image = os.environ["EMS_TEST_MINI_IMAGE"]
    release = mini.tomllib.loads((STARTER.parent / "pyproject.toml").read_text())["project"][
        "version"
    ]
    try:
        with pytest.raises(Blocked, match="transfer_version_mismatch"):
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
                if expected == "healthy":
                    item = container.runtime(home).inspect(None)
                    from ems.supervisor.panel import exchange, snapshot

                    data = snapshot(journal, home)
                    adapter = container.runtime(home)
                    assert not exchange(adapter, item["Id"], data)
                    subprocess.run(
                        [
                            "/usr/local/bin/docker",
                            "--host",
                            "unix://" + str(engine.path),
                            "exec",
                            item["Id"],
                            "/app/.venv/bin/python",
                            "-B",
                            "-c",
                            "from ems.runtime.panel_mail import read, _write; "
                            "assert read()['phase']=='idle'; "
                            "import json,time; _write('pending', json.dumps("
                            "dict(id='test',sent=int(time.time()))).encode())",
                        ],
                        check=True,
                        timeout=15,
                    )
                    assert json.loads(exchange(adapter, item["Id"], data))["id"] == "test"
                    # Verify the LAN listener inside the isolated network namespace.
                    # Never publish a test port on the real host.
                    subprocess.run(
                        [
                            "/usr/local/bin/docker",
                            "--host",
                            "unix://" + str(engine.path),
                            "exec",
                            item["Id"],
                            "/app/.venv/bin/python",
                            "-B",
                            "-c",
                            "assert any(r.split()[1]=='00000000:1F90' and r.split()[3]=='0A' "
                            "for r in open('/proc/net/tcp').readlines()[1:])",
                        ],
                        timeout=15,
                        check=True,
                    )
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


@pytest.mark.parametrize(
    "mode,uncertain", [("discharge", False), ("auto", True), ("auto", 0), (None, False)]
)
def test_transfer_requires_confirmed_auto(site, mode, uncertain):
    root, home = site
    pause_native(root)
    with closing(sqlite3.connect(root / "ems/data/ems.sqlite")) as db, db:
        db.execute(
            "UPDATE control_state SET value=?",
            (json.dumps(dict(last_confirmed_action=mode, last_command_unconfirmed=uncertain)),),
        )
    with pytest.raises(Blocked, match="require_confirmed_auto"):
        mini.transfer(root, home, EngineFixture(), IMAGE, "test")
    assert not home.exists()


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE remote_devices SET management=0",
        "UPDATE users SET disabled=1",
        "DELETE FROM remote_devices",
    ],
)
def test_return_guard_detects_access_change(site, tmp_path, change):
    root, _ = site
    pause_native(root)
    folder = tmp_path / "copy"
    native.snapshot(root, folder)
    worker.watch_only(folder / worker.DB)
    original = worker.return_guard(root / "ems/data")
    assert original == worker.return_guard(folder, frozen=True)
    with closing(sqlite3.connect(folder / worker.DB)) as db, db:
        db.execute(change)
    assert original != worker.return_guard(folder, frozen=True)
    (folder / "ems.sqlite-wal").write_bytes(b"unfinished")
    with pytest.raises(ValueError, match="unsettled"):
        worker.return_guard(folder, frozen=True)


def test_late_autoremove(monkeypatch):
    from types import SimpleNamespace

    name = "test"
    item = dict(Id=CID, Image=IMAGE, Config={"Labels": {"org.ems.worker": name}})
    queue = [item, None]

    def request(method, path, **options):
        assert method == "GET"
        return {"ID": "first"} if path == "/info" else queue.pop(0)

    adapter = SimpleNamespace(
        engine=SimpleNamespace(request=request),
        install=SimpleNamespace(image=IMAGE, daemon="first"),
    )
    monkeypatch.setattr(time, "sleep", lambda delay: None)
    mini.finish_worker(adapter, name)
    assert not queue


def test_reject_wrong_revision(site, monkeypatch):
    root, _ = site
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **kw: "a" * 40)
    with pytest.raises(Blocked, match="revision_mismatch"):
        mini.verify_revision(root, EngineFixture(), IMAGE)


def test_revision_mismatch_with_same_release(site, tmp_path, monkeypatch):
    payload = archive(site[0], tmp_path / "copy")
    target = tmp_path / "image"
    target.mkdir()
    monkeypatch.setattr(worker, "runtime_id", lambda: "0" * 64)
    with pytest.raises(ValueError, match="revision_mismatch"):
        worker.receive_copy(io.BytesIO(payload), target, "test")
    assert not list(target.iterdir())


@pytest.mark.parametrize(
    "reason", ["go_live", "discharge", "uncertain", "control_state", "runtime_state"]
)
def test_return_checks_container_control(site, tmp_path, reason):
    root, _ = site
    pause_native(root)
    folder = tmp_path / "copy"
    native.snapshot(root, folder)
    worker.watch_only(folder / worker.DB)
    with closing(sqlite3.connect(folder / worker.DB)) as db, db:
        if reason in {"control_state", "runtime_state"}:
            db.execute(f"DROP TABLE {reason}")
        elif reason == "go_live":
            db.execute("INSERT INTO runtime_state VALUES ('control.go_live_at','1')")
        else:
            db.execute(
                "INSERT INTO control_state VALUES ('controller',?)",
                (
                    json.dumps(
                        dict(
                            last_confirmed_action="discharge" if reason == "discharge" else "auto",
                            last_command_unconfirmed=reason == "uncertain",
                        )
                    ),
                ),
            )
    with pytest.raises(ValueError, match="control history"):
        worker.return_guard(folder, frozen=True)


def test_real_entrypoint_refuses_handed_over_store(site):
    root, _ = site
    mini.marker_path(root).write_text("handed-over")
    result = subprocess.run(
        [sys.executable, "-B", "-c", "import ems.main"],
        cwd=STARTER.parent,
        env={
            "PATH": os.environ["PATH"],
            "EMS_CONFIG_PATH": str(STARTER),
            "EMS_DB_PATH": str(root / "ems/data/ems.sqlite"),
        },
        timeout=30,
        capture_output=True,
    )
    assert result.returncode and b"Core has moved to the managed container" in result.stderr
