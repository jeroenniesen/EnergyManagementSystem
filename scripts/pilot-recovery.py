"""Rehearse loss of an installation with two disposable networkless Docker volumes."""

import secrets
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ems.supervisor import container, recovery  # noqa: E402
from ems.supervisor.container_cli import socket_path  # noqa: E402
from ems.supervisor.docker import LABEL, Engine  # noqa: E402

SEED = """
import json,secrets,sqlite3,urllib.request
data=json.dumps(dict(username='pilot',password='Pilot1'+secrets.token_hex(18))).encode()
req=urllib.request.Request('http://127.0.0.1:8080/api/auth/onboard',data,
                           {'Content-Type':'application/json'})
assert urllib.request.urlopen(req,timeout=10).status==200
with sqlite3.connect('/var/lib/ems/ems.sqlite') as db:
    assert db.execute('SELECT count(*) FROM auth_tokens').fetchone()[0]>0
    db.executemany('INSERT OR REPLACE INTO settings(key,value) VALUES (?,?)',[
        ('strategy.nightly_full','true'),('ev.tibber_smart_charging','true'),
        ('ev.circuit_a','16')])
"""
VERIFY = """
import sqlite3
with sqlite3.connect('/var/lib/ems/ems.sqlite') as db:
    assert db.execute('SELECT count(*) FROM auth_tokens').fetchone()[0]==0
    assert db.execute('SELECT username FROM users').fetchone()[0]=='pilot'
    settings=dict(db.execute('SELECT key,value FROM settings'))
    assert settings['strategy.nightly_full']==settings['ev.tibber_smart_charging']=='true'
    assert settings['ev.circuit_a']=='16' and settings['control.dry_run']=='true'
    assert settings['control.operational']=='false'
"""


def exercise(home, docker, program):
    manager = container.Manager(docker, home)
    with closing(container.database(home)) as db:
        for action, wanted in (("start", "healthy"), ("stop", "stopped")):
            container.command(home, action)
            until = time.monotonic() + 80
            while manager.tick(db) != wanted:
                if time.monotonic() > until:
                    raise RuntimeError("lifecycle failure")
                time.sleep(1)
            if action == "start":
                cid = db.execute("SELECT cid FROM controller").fetchone()[0]
                task = docker.engine.request(
                    "POST",
                    f"/containers/{cid}/exec",
                    {"Cmd": ["/app/.venv/bin/python", "-c", program]},
                )["Id"]
                docker.engine.request("POST", f"/exec/{task}/start", {"Detach": True})
                for _ in range(50):
                    time.sleep(0.25)
                    result = docker.engine.request("GET", f"/exec/{task}/json")
                    if not result["Running"]:
                        assert result["ExitCode"] == 0
                        break
                else:
                    raise TimeoutError("probe")


def run():
    if not __debug__:
        raise SystemExit("Run without -O")
    subprocess.run(["git", "diff", "--quiet", "HEAD", "--", "config.yaml"], cwd=ROOT, check=True)
    engine = Engine(socket_path())
    daemon = engine.request("GET", "/info")["ID"]
    build = ["docker", "--host", "unix://" + str(engine.path)]
    tag = "ems76-test-" + uuid.uuid4().hex
    with tempfile.TemporaryDirectory() as tmp:
        first = Path(tmp) / "source"
        empty = Path(tmp) / "replacement"
        owned = set()
        subprocess.run(build + ["build", "-q", "-t", tag, "."], cwd=ROOT, check=True)
        image = engine.request("GET", f"/images/{tag}/json")["Id"]
        try:
            old = container.prepare(first, engine, image, "isolated")
            owned.add(old.install.key)
            exercise(first, old, SEED)
            key = secrets.token_bytes(32)
            archive = recovery.export(first, key)
            print("Export verified with Core stopped.", flush=True)
            blank = container.prepare(empty, engine, image, "isolated")
            owned.add(blank.install.key)
            preview = recovery.preview(empty, archive, key)
            assert preview["info"]["settings"] >= 3
            recovery.restore(empty, archive, key, preview)
            new = container.runtime(empty)
            assert new.install.key not in owned
            owned.add(new.install.key)
            assert container.status(empty)["desired"] == "stopped"
            exercise(empty, new, VERIFY)
            print("Independent volume healthy. User and preferences preserved. Sessions revoked.")
        finally:
            assert engine.request("GET", "/info")["ID"] == daemon
            for key_id in owned:
                item = engine.request("GET", f"/containers/ems-core-{key_id}/json", missing=True)
                if (
                    item
                    and item["Config"]["Labels"].get(LABEL) == key_id
                    and item["Image"] == image
                ):
                    engine.request("DELETE", "/containers/" + item["Id"] + "?force=true")
                volume = engine.request("GET", "/volumes/ems-data-" + key_id, missing=True)
                if volume and volume["Labels"].get(LABEL) == key_id:
                    engine.request("DELETE", "/volumes/ems-data-" + key_id)
            subprocess.run(build + ["image", "rm", tag], check=True)


if __name__ == "__main__":
    run()
