"""Real, disposable test, networkless unless --local is specified."""

import argparse
import http.client
import json
import subprocess
import sys
import time
import uuid
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ems.supervisor.container import (  # noqa: E402
    Manager,
    command,
    database,
    prepare,
    runtime,
    status,
)
from ems.supervisor.container_cli import socket_path  # noqa: E402
from ems.supervisor.docker import ID, LABEL, Blocked, Docker, Engine, Offline  # noqa: E402


def startup_failure(docker: Docker, cid: str) -> str:
    """Classify a failed disposable boot before cleanup. Never forward raw logs."""
    if not cid or not ID.fullmatch(cid) or docker.install.profile != "isolated":
        return "diagnostics_unavailable"
    try:
        item = docker.inspect(cid)
        if not item:
            return "container_missing"
        state = item["State"]
        if state.get("OOMKilled"):
            return "out_of_memory"
        code = state.get("ExitCode")
        summary = f"exit={code}" if type(code) is int else "unknown_exit"
        if state.get("Error"):
            return summary + " engine_error"
        result = subprocess.run(
            ["docker", "--host", "unix://" + str(docker.engine.path), "logs", "--tail", "80", cid],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=5,
        )
        if result.returncode == 0:
            for line in result.stdout.splitlines():
                if line.startswith(b"PermissionError:"):
                    if b"/app/ems/" in line or b"/app/scripts/" in line:
                        return summary + " image_permissions"
                    return summary + " permission_denied"
                for kind in (b"ModuleNotFoundError", b"ImportError", b"sqlite3.OperationalError"):
                    if line.startswith(kind + b":"):
                        return summary + " " + kind.decode()
        return summary
    except (Blocked, Offline, OSError, subprocess.SubprocessError, KeyError, TypeError):
        return "diagnostics_unavailable"


def trial(home: Path, engine: Engine, image: str, profile: str) -> None:
    docker = prepare(home, engine, image, profile)

    def wait_for(phase: str):
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            result = manager.tick(db)
            if result == phase:
                return
            if result == "start_limit":
                cid = db.execute("SELECT cid FROM controller").fetchone()[0]
                raise RuntimeError(f"start_limit ({startup_failure(docker, cid)})")
            if result not in ("starting", "warming", "stopping"):
                raise RuntimeError(result)
            time.sleep(1)
        raise TimeoutError(phase)

    def check(code: str):
        cid = db.execute("SELECT cid FROM controller").fetchone()[0]
        task = engine.request(
            "POST", f"/containers/{cid}/exec", {"Cmd": ["/app/.venv/bin/python", "-c", code]}
        )["Id"]
        engine.request("POST", f"/exec/{task}/start", {"Detach": True})
        for _ in range(50):
            info = engine.request("GET", f"/exec/{task}/json")
            if not info["Running"]:
                assert info["ExitCode"] == 0
                return
            time.sleep(0.2)
        raise TimeoutError("probe")

    with closing(database(home)) as db:
        manager = Manager(docker)
        wait_for("stopped")
        command(home, "start")
        wait_for("healthy")
        check("""from pathlib import Path
import os
from ems.supervisor.protocol import Channel,claim
from ems.config import load_config
assert os.geteuid() == os.getegid() == 65532
assert not Path('/var/run/docker.sock').exists()
assert os.statvfs('/app').f_flag & os.ST_RDONLY
lines = Path('/proc/self/status').read_text().splitlines()
status = dict(line.split(':', 1) for line in lines if ':' in line)
assert int(status['CapEff'],16) == 0 and int(status['NoNewPrivs']) == 1
assert os.environ['EMS_REMOTE_PORT'] == 'off'
assert load_config(Path(os.environ['EMS_CONFIG_PATH'])).dry_run
for root in (Path('/app/ems'),Path('/app/scripts')):
    for pattern in ('*.sqlite*','*.p8','settings.key','.env'):
        assert not any(root.rglob(pattern))
assert Channel().status() == 'managed'
path = Path('/var/lib/ems/ems.sqlite')
assert path.is_file()
try:
    claim(path)
except BlockingIOError:
    path.with_name('pilot').write_text('kept')
else:
    raise RuntimeError('missing owner')
""")
        print("User, caps, rootfs, socket, watch-only and data exclusions passed.", flush=True)
        if profile == "local":
            # Use a random test-only password generated inside the disposable Core.
            check("""from unittest.mock import patch
import secrets, json, http.client
from ems.runtime.container_onboard import main
password = 'Aa1'+secrets.token_hex(20)
with (patch('sys.stdin.isatty',return_value=True),
      patch('builtins.input',return_value='pilot'),
      patch('getpass.getpass',return_value=password)):
    main()
client = http.client.HTTPConnection('127.0.0.1',8080,timeout=5)
client.request("POST","/api/auth/login",json.dumps(dict(username="pilot",password=password)),
               {"Content-Type":"application/json"})
assert client.getresponse().status == 200
client.close()
""")
        before = status(home)["epoch"]
        unavailable = runtime(home)
        unavailable.engine = Engine(home / "unavailable.sock")
        assert Manager(unavailable).tick(db) == "engine_offline"
        manager = Manager(runtime(home))
        wait_for("healthy")
        assert status(home)["epoch"] == before
        print("Healthy. Exclusive owner. Reconnected after unavailable socket, same boot.")
        command(home, "restart")
        wait_for("healthy")
        assert status(home)["epoch"] == before + 1
        if profile == "local":
            with closing(http.client.HTTPConnection("127.0.0.1", 18080, timeout=5)) as client:
                client.request("GET", "/api/auth")
                info = json.load(client.getresponse())
                assert (
                    info["required"] and not info["authenticated"] and not info["onboarding_needed"]
                )
            with closing(http.client.HTTPConnection("127.0.0.1", 18080, timeout=5)) as client:
                client.request("GET", "/api/status")
                assert client.getresponse().status == 401
            print("Local admin enrollment, login and anonymous access rejection passed.")
        command(home, "stop")
        wait_for("stopped")
        old = db.execute("SELECT cid FROM controller").fetchone()[0]
        assert docker.inspect(old)["State"]["Status"] == "exited"
        engine.request("DELETE", f"/containers/{old}")
        assert manager.tick(db) == "container_missing"
        command(home, "recreate")
        assert db.execute("SELECT cid FROM controller").fetchone()[0] != old
        wait_for("stopped")
        command(home, "start")
        wait_for("healthy")
        check("from pathlib import Path; assert Path('/var/lib/ems/pilot').read_text() == 'kept'")
        command(home, "stop")
        wait_for("stopped")
        print("Restart, stop and explicit recreation passed. Volume retained.")


def cleanup(home: Path, engine: Engine, profile: str):
    if not (home / "installation.json").exists():
        return
    i = runtime(home).install
    assert i.profile == profile and engine.request("GET", "/info")["ID"] == i.daemon
    item = engine.request("GET", f"/containers/{i.name}/json", missing=True)
    if item and item["Config"]["Labels"].get(LABEL) == i.key and item["Image"] == i.image:
        engine.request("DELETE", "/containers/" + item["Id"] + "?force=true")
    volume = engine.request("GET", "/volumes/" + i.volume, missing=True)
    if volume and (volume["Labels"] or {}).get(LABEL) == i.key:
        engine.request("DELETE", "/volumes/" + i.volume)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local", action="store_true", help="Test onboarding on 127.0.0.1:18080")
    profile = "local" if parser.parse_args().local else "isolated"
    if not __debug__:
        raise SystemExit("Run without -O")
    subprocess.run(["git", "diff", "--quiet", "HEAD", "--", "config.yaml"], cwd=ROOT, check=True)
    engine = Engine(socket_path())
    engine.request("GET", "/info")
    tag = "ems745-test-" + uuid.uuid4().hex
    with TemporaryDirectory() as tmp:
        home = Path(tmp) / "manager"
        build = ["docker", "--host", "unix://" + str(engine.path)]
        subprocess.run(build + ["build", "-q", "-t", tag, "."], cwd=ROOT, check=True)
        try:
            trial(home, engine, engine.request("GET", f"/images/{tag}/json")["Id"], profile)
        finally:
            cleanup(home, engine, profile)
            subprocess.run(build + ["image", "rm", tag], check=True)
