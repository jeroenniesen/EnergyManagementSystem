"""Container supervisor failure boundaries, without requiring Docker on CI."""

import copy
import os
import plistlib
import runpy
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from ems.supervisor import container, protocol
from ems.supervisor.docker import LABEL, Blocked, Engine, Installation, Offline
from ems.supervisor.launcher import launcher

IMAGE = "sha256:" + "1" * 64
CID = "a" * 64


class FakeEngine(Engine):
    def __init__(self):
        super().__init__(Path("/unused"))
        self.volume = self.item = None
        self.daemon = "first"
        self.users = []
        self.starts = self.stops = 0
        self.offline = False
        self.lose_reply = False

    def request(self, method, path, body=None, *, missing=False):
        if self.offline:
            raise Offline
        if path == "/info":
            return {"ID": self.daemon}
        if path.startswith("/images/"):
            return {
                "Id": IMAGE,
                "Os": "linux",
                "Config": {"Labels": {"org.ems.core.protocol": "1"}},
            }
        if path == "/volumes/create":
            self.volume = body
            return {}
        if path.startswith("/volumes/"):
            return self.volume
        if path.startswith("/containers/json?"):
            return self.users
        if path.startswith("/containers/create?"):
            spec = copy.deepcopy(body)
            host = spec.pop("HostConfig")
            host["Privileged"] = False
            self.item = {
                "NetworkSettings": {"Networks": {host["NetworkMode"]: {}}},
                "Config": spec,
                "HostConfig": host,
                "Image": IMAGE,
                "Id": CID,
                "Mounts": [
                    {
                        "Type": "volume",
                        "Name": self.volume["Name"],
                        "Destination": "/var/lib/ems",
                        "RW": True,
                    }
                ],
                "State": {"Status": "created"},
            }
            return {"Id": CID}
        if path.endswith("/json"):
            return self.item
        if path == f"/containers/{CID}/start":
            self.starts += 1
            self.item["State"] = {
                "Status": "running",
                "StartedAt": str(self.starts),
                "Health": {"Status": "healthy"},
            }
        elif path == f"/containers/{CID}/kill?signal=SIGTERM":
            self.stops += 1
        elif path == f"/containers/{CID}/exec":
            return {"Id": CID}
        elif path == f"/exec/{CID}/start":
            return {}
        else:
            raise AssertionError(path)
        if self.lose_reply:
            raise Offline
        return {}


@pytest.fixture
def pilot(tmp_path):
    home = tmp_path / "pilot"
    engine = FakeEngine()
    adapter = container.prepare(home, engine, IMAGE, "isolated")
    with closing(container.database(home)) as db:
        yield home, engine, db, container.Manager(adapter)


def test_lost_replies_and_manager_recovery(pilot):
    home, engine, db, manager = pilot
    assert manager.tick(db) == "stopped"
    container.command(home, "start")
    engine.offline = True
    assert manager.tick(db) == "engine_offline"
    assert container.status(home)["short_start_budget_used"] == 0
    engine.offline = False
    engine.lose_reply = True
    assert manager.tick(db) == "engine_offline"
    assert container.Manager(manager.adapter).tick(db) == "healthy"
    assert engine.starts == 1
    container.command(home, "restart")
    assert manager.tick(db) == "engine_offline"
    manager = container.Manager(manager.adapter)
    assert manager.tick(db) == "stopping"
    db.execute("UPDATE controller SET sent=unixepoch()-151")
    assert manager.tick(db) == "stop_timeout"
    assert engine.stops == 1
    engine.item["State"]["Status"] = "exited"
    assert manager.tick(db) == "engine_offline"
    assert manager.tick(db) == "healthy"
    assert engine.starts == 2 and engine.stops == 1
    assert container.status(home)["desired"] == "running"


def test_pilot_start_failure_only_reports_known_categories(pilot, monkeypatch, capsys):
    _, engine, _, manager = pilot
    script = Path(__file__).resolve().parents[2] / "scripts/pilot-managed-container.py"
    with monkeypatch.context() as context:
        context.setattr(sys, "path", sys.path.copy())
        failure = runpy.run_path(str(script))["startup_failure"]
    engine.item["State"] = {"Status": "exited", "ExitCode": 1}
    calls = []

    def logs(command, **kwargs):
        calls.append(command)
        return subprocess.CompletedProcess(
            command, 0, stdout=b"private\nPermissionError: [Errno 13] '/app/ems/private'\n"
        )

    monkeypatch.setattr(subprocess, "run", logs)
    assert failure(manager.adapter, CID) == "exit=1 image_permissions"
    assert calls == [["docker", "--host", "unix:///unused", "logs", "--tail", "80", CID]]
    engine.item["State"]["OOMKilled"] = True
    assert failure(manager.adapter, CID) == "out_of_memory"
    engine.item["State"]["OOMKilled"] = False
    engine.item["Config"]["Labels"][LABEL] = "other"
    assert failure(manager.adapter, CID) == "diagnostics_unavailable"
    assert len(calls) == 1
    assert capsys.readouterr() == ("", "")


def test_repeated_crash_requires_operator_retry(pilot):
    home, engine, db, manager = pilot
    container.command(home, "start")
    for _ in range(3):
        assert manager.tick(db) == "starting"
        engine.item["State"] = {"Status": "exited", "ExitCode": 1}
    assert container.Manager(manager.adapter).tick(db) == "start_limit"
    assert engine.starts == 3
    container.command(home, "retry")
    assert manager.tick(db) == "starting"
    engine.item["State"]["Health"]["Status"] = "unhealthy"
    assert manager.tick(db) == "degraded"
    assert engine.stops == 0
    engine.item["State"]["Health"]["Status"] = "healthy"
    assert manager.tick(db) == "healthy"
    manager.healthy_since -= 121
    assert manager.tick(db) == "healthy"
    assert container.status(home)["short_start_budget_used"] == 0


@pytest.mark.parametrize(
    ("field", "value", "expected"),
    [
        ("daemon", "another", "engine_changed"),
        ("volume", None, "volume_mismatch"),
        ("users", [{"Id": "other"}], "volume_conflict"),
        ("item", None, "container_missing"),
    ],
)
def test_conflicts_never_start_or_destroy(pilot, field, value, expected):
    home, engine, db, manager = pilot
    setattr(engine, field, value)
    container.command(home, "start")
    assert manager.tick(db) == expected
    assert engine.starts == engine.stops == 0
    with pytest.raises(Blocked, match="stop_first"):
        container.command(home, "recreate")


@pytest.mark.parametrize(
    "change",
    [
        lambda i: i.update(Id="c" * 64),
        lambda i: i.update(Image="sha256:" + "2" * 64),
        lambda i: i["Config"]["Labels"].pop(LABEL),
        lambda i: i["HostConfig"].update(Privileged=True),
        lambda i: i["HostConfig"].update(NetworkMode="host"),
        lambda i: i["HostConfig"].update(RestartPolicy={"Name": "always"}),
        lambda i: i["Mounts"].append({"Type": "bind"}),
        lambda i: i["Config"].update(Env=[]),
        lambda i: i["Config"]["Env"].append("EMS_WEB_BIND=0.0.0.0"),
        lambda i: i["NetworkSettings"]["Networks"].update(extra={}),
    ],
)
def test_modified_container_not_signalled(pilot, change):
    home, engine, db, manager = pilot
    container.command(home, "start")
    assert manager.tick(db) == "starting"
    change(engine.item)
    container.command(home, "stop")
    assert manager.tick(db) == "container_mismatch"
    assert engine.stops == 0


def test_recreate_requires_exclusive_lock_and_volume(pilot):
    home, engine, db, manager = pilot
    fd = protocol.lock(home / "supervisor.lock")
    try:
        with pytest.raises(BlockingIOError):
            container.command(home, "recreate")
    finally:
        os.close(fd)
    engine.item = engine.volume = None
    with pytest.raises(Blocked, match="volume_mismatch"):
        container.recreate(db, manager.adapter)


def test_watch_profiles_and_packaged_cli(pilot):
    home, engine, db, manager = pilot
    with pytest.raises(Blocked):
        Installation("a" * 32, "latest", "local", "first")
    local = Installation("a" * 32, IMAGE, "local", "first").spec()
    assert local["HostConfig"]["PortBindings"] == {
        "8080/tcp": [{"HostIp": "127.0.0.1", "HostPort": "18080"}]
    }
    assert "EMS_CONFIG_PATH=/app/scripts/container-watch.yaml" in local["Env"]
    assert manager.adapter.install.spec()["HostConfig"]["NetworkMode"] == "none"
    subprocess.run(
        [sys.executable, "-I", "-S", str(home / "supervisor.pyz"), "container", "--help"],
        check=True,
    )


def test_lease_is_required_for_managed_restart(monkeypatch, tmp_path):
    monkeypatch.setenv("EMS_CONTAINER_MANAGED", "1")
    monkeypatch.delenv("EMS_EVENT_FD", raising=False)
    monkeypatch.setattr(protocol, "Path", lambda _: tmp_path / "lease")
    channel = protocol.Channel()
    assert channel.status() == "detached"
    (tmp_path / "lease").touch()
    assert channel.status() == "managed"
    os.utime(tmp_path / "lease", (1, 1))
    assert channel.status() == "detached"


def test_launchers_have_only_isolated_host_command(tmp_path):
    home = tmp_path / "with spaces"
    python = Path("/opt/python3")
    name, data = launcher(home, "darwin", python)
    assert name.endswith(".plist")
    assert plistlib.loads(data)["ProgramArguments"] == [
        str(python),
        "-I",
        "-S",
        str(home / "supervisor.pyz"),
        "container",
        "run",
    ]
    name, data = launcher(home, "linux", python)
    assert name.endswith(".service")
    assert f'"{home}/supervisor.pyz" "container" "run"' in data.decode()
    with pytest.raises(ValueError):
        launcher(tmp_path / "%i", "linux", python)


def test_clean_restarts_and_durable_stop(pilot):
    home, engine, db, manager = pilot
    container.command(home, "start")
    for _ in range(4):
        assert manager.tick(db) == "starting"
        assert manager.tick(db) == "healthy"
        engine.item["State"].update(Status="exited", ExitCode=143)
    container.command(home, "stop")
    assert container.Manager(manager.adapter).tick(db) == "stopped"
    assert engine.starts == 4


def test_both_profiles_have_host_lock():
    from ems.config import load_config

    scripts = Path(__file__).resolve().parents[2] / "scripts"
    for filename in ("pilot.yaml", "container-watch.yaml"):
        cfg = load_config(str(scripts / filename))
        assert cfg.dry_run and cfg.yaml_dry_run


@pytest.mark.skipif(os.getuid() == 0, reason="Host manager refuses root")
def test_standalone_host_manager_without_docker(tmp_path):
    import json
    import time

    home = tmp_path / (
        "Library/Application Support/EMS/Container"
        if sys.platform == "darwin"
        else ".local/share/ems/container"
    )
    engine = FakeEngine()
    engine.path = tmp_path / "offline.sock"
    container.prepare(home, engine, IMAGE, "isolated")
    cmd = [sys.executable, "-I", "-S", str(home / "supervisor.pyz"), "container"]
    env = {"HOME": str(tmp_path)}
    subprocess.run([*cmd, "start"], env=env, check=True, capture_output=True)
    manager = subprocess.Popen([*cmd, "run"], env=env)
    try:
        until = time.monotonic() + 6
        while container.status(home)["last_event"] != "engine_offline":
            assert manager.poll() is None and time.monotonic() < until
            time.sleep(0.05)
        result = json.loads(subprocess.check_output([*cmd, "status"], env=env))
        assert result["desired"] == "running" and result["last_check_unix"]
        assert result["short_start_budget_used"] == 0
        with pytest.raises(BlockingIOError):
            container.command(home, "recreate")
    finally:
        manager.terminate()
        manager.wait(timeout=5)
    assert manager.returncode == 0
    assert container.status(home)["last_event"] == "detached"


@pytest.fixture
def update_site(pilot, monkeypatch):
    from ems.supervisor import updates
    from ems.supervisor.releases import Release

    home, engine, db, manager = pilot
    target = Release(2, "1.0.0", "arm64", IMAGE, "sha256:" + "b" * 64, "sha256:" + "c" * 64, 1)
    monkeypatch.setattr(updates, "fetch", lambda *a, **kw: target)
    container.command(home, "start")
    assert manager.tick(db) == "starting"
    assert manager.tick(db) == "healthy"
    updater = updates.Updater(home)

    def refresh():
        updater.check(db, manager.adapter, True)
        updater.job.result(timeout=3)
        return updater.check(db, manager.adapter, True)

    refresh()
    yield updater, target, manager.adapter, db, refresh
    updater.pool.shutdown()


def test_explicit_version_and_cancellation_during_fetch(update_site):
    from ems.supervisor import updates

    updater, target, old, db, refresh = update_site
    with pytest.raises(Blocked):
        updates.request(db, "schedule", 3)
    updates.request(db, "schedule", 2)
    updater.check(db, old, True)
    updates.request(db, "cancel")
    updater.job.result(timeout=3)
    updater.check(db, old, True)
    assert updates.public(db)["result"] == "cancelled"
    assert old.engine.stops == 0


def test_preflight_veto_and_window(update_site, monkeypatch):
    from ems.supervisor import updates

    updater, target, old, db, refresh = update_site
    monkeypatch.setattr(updates.switch, "drain", lambda *_: False)
    updates.request(db, "schedule", 2)
    refresh()
    refresh()
    assert updates.public(db)["result"] == "busy"
    db.execute("UPDATE updates SET planned=unixepoch()-1801")
    updater.check(db, old, True)
    assert updates.public(db)["result"] == "window_expired"
    assert old.engine.stops == 0


def test_never_change_an_approved_target(update_site, monkeypatch):
    from dataclasses import replace

    from ems.supervisor import updates

    updater, target, old, db, refresh = update_site
    updates.request(db, "schedule", 2)
    refresh()
    monkeypatch.setattr(updates, "fetch", lambda *a, **kw: replace(target, sequence=3))
    refresh()
    assert updates.public(db)["result"] == "release_changed"
    assert updates.public(db)["sequence"] == 3
    assert old.engine.stops == 0


def test_lost_worker_before_commit_returns_to_original(update_site, monkeypatch):
    from ems.supervisor import updates

    updater, target, old, db, refresh = update_site
    updates.request(db, "schedule", 2)
    refresh()
    monkeypatch.setattr(updates.switch, "drain", lambda *_: True)
    assert refresh() == "update_draining"
    with pytest.raises(Blocked):
        updates.request(db, "cancel")
    db.execute("UPDATE updates SET phase='trial'")
    db.commit()
    monkeypatch.setattr(updates.switch, "finish_trial", lambda *_: "missing")
    assert updater.check(db, old, False) == "rolling_back"
    assert updater.check(db, old, False) is None
    assert updates.state(db)["phase"] == "returning"
    updater.observed(db, "healthy")
    assert updates.public(db)["result"] == "rolled_back"
    assert old.install.image == IMAGE
    with pytest.raises(Blocked):
        updates.request(db, "schedule", 2)


def test_post_commit_never_goes_back_on_start_failure(update_site):
    from ems.supervisor import updates

    updater, target, old, db, refresh = update_site
    db.execute("UPDATE updates SET phase='committed',current_key=?,previous='{}'", ("b" * 32,))
    db.execute("UPDATE active SET build=?", (target.image,))
    db.commit()
    updater.observed(db, "start_limit")
    assert updates.public(db)["result"] == "recovery_required"
    assert updates.active(db, old).install.image == target.image


def test_verification_failure_never_stops_core(update_site, monkeypatch):
    from ems.supervisor import updates

    updater, target, old, db, refresh = update_site
    updates.request(db, "schedule", target.sequence)
    refresh()

    def reject(*args, **kwargs):
        raise RuntimeError("sensitive provider details")

    monkeypatch.setattr(updates, "fetch", reject)
    updater.check(db, old, True)
    with pytest.raises(RuntimeError):
        updater.job.result(timeout=3)
    updater.check(db, old, True)
    assert updates.public(db)["result"] == "verification_failed"
    assert updates.public(db)["sequence"] is None
    assert old.engine.stops == 0
    assert updates.state(db)["phase"] == "staged"


def test_reused_sequence_after_error_cannot_change_release(update_site, monkeypatch):
    from dataclasses import replace

    from ems.supervisor import updates

    updater, target, old, db, refresh = update_site
    updates.failed_check(db, "verification_failed")
    updates.request(db, "check")
    monkeypatch.setattr(updates, "fetch", lambda *a, **kw: replace(target, version="1.0.1"))
    refresh()
    assert updates.public(db)["result"] == "outdated_metadata"
    assert updates.public(db)["available"] is None


def test_restore_stale_or_running_never_switches(pilot, monkeypatch, tmp_path):
    from ems.supervisor import recovery

    home, engine, db, manager = pilot
    monkeypatch.setattr(container, "runtime", lambda h: manager.adapter)
    assert manager.tick(db) == "stopped"
    with recovery.maintenance(home) as (_, _, cid, revision):
        assert container.Manager(manager.adapter, home).tick(db) == "maintenance"
    with pytest.raises(Blocked, match="stale_restore"):
        recovery.restore(
            home, tmp_path / "unused", bytes(32), {"cid": cid, "revision": revision + 1}
        )
    container.command(home, "start")
    with pytest.raises(Blocked, match="stop_first"):
        recovery.preview(home, tmp_path / "unused", bytes(32))
    assert db.execute("SELECT cid FROM controller").fetchone()[0] == cid
    assert not engine.starts


@pytest.mark.parametrize("phase", ["returning", "committed", "trial", "rollback", "draining"])
def test_operator_stop_clears_only_post_switch_states(pilot, monkeypatch, phase):
    from ems.supervisor import recovery, recovery_server, updates

    home, engine, db, manager = pilot
    (home / "updates").mkdir()
    monkeypatch.setattr(container, "runtime", lambda h: manager.adapter)
    with db:
        db.execute("UPDATE controller SET desired='running'")
        db.execute("UPDATE updates SET phase=?, installed=5, previous='{}'", (phase,))
    updater = updates.Updater(home)
    updater.observed(db, "stopped")
    assert updates.state(db)["phase"] == phase
    if phase in ("returning", "committed"):
        assert recovery_server.report(home)["can_stop"]
        container.command(home, "stop")
        updater.observed(db, manager.reconcile(db))
        assert updates.state(db)["result"] == "stopped_unverified"
        with recovery.maintenance(home):
            assert updates.state(db)["phase"] == "idle"
    else:
        with pytest.raises(Blocked):
            container.command(home, "stop")
        with pytest.raises(Blocked):
            with recovery.maintenance(home):
                pytest.fail("active trial")
    assert updates.state(db)["installed"] == 5
    assert updates.state(db)["previous"] == "{}"
    assert engine.starts == 0


def test_trial_timeout_requires_new_approval_but_allows_retry(update_site, monkeypatch):
    from ems.supervisor import updates

    updater, _, old, db, refresh = update_site
    updates.request(db, "schedule", 2)
    refresh()
    monkeypatch.setattr(updates.switch, "drain", lambda *_: True)
    assert refresh() == "update_draining"
    with db:
        db.execute("UPDATE updates SET phase='trial', deadline=0, blocked=1")
    assert updater.check(db, old, False) == "rolling_back"
    monkeypatch.setattr(updates.switch, "finish_trial", lambda *_: "running")
    assert updater.check(db, old, False) == "waiting_for_trial_exit"
    monkeypatch.setattr(updates.switch, "finish_trial", lambda *_: "missing")
    assert updater.check(db, old, False) is None
    updater.observed(db, "healthy")
    row = updates.state(db)
    assert row["blocked"] == 1 and not row["selected"] and not row["offered"]
    updates.request(db, "check")
    refresh()
    updates.request(db, "schedule", 2)


def test_manager_skips_maintenance_transaction(pilot, monkeypatch):
    from ems.supervisor import recovery

    home, engine, db, manager = pilot
    manager.home = home
    monkeypatch.setattr(container, "runtime", lambda _: manager.adapter)
    with recovery.maintenance(home):
        assert manager.tick(db) == "maintenance"
        with pytest.raises(Blocked, match="maintenance_in_progress"):
            container.command(home, "start")
    assert manager.tick(db) == "stopped"
    assert not engine.starts


def test_recovery_requires_exact_predecessor_and_boot_support(pilot):
    from dataclasses import asdict, replace

    from ems.supervisor import recovery

    _, _, _, manager = pilot
    old = manager.adapter
    with pytest.raises(Blocked, match="invalid_predecessor"):
        recovery._previous(old, {})
    previous = dict(
        installation=asdict(replace(old.install, key="1" * 32)),
        cid=CID,
        sequence=0,
        version=None,
        replaced_at=42,
        successor="2" * 32,
    )
    with pytest.raises(Blocked, match="invalid_predecessor"):
        recovery._previous(old, previous)
    previous["successor"] = old.install.key
    with pytest.raises(Blocked, match="unsupported_trial"):
        recovery._previous(old, previous)
