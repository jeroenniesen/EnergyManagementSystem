"""Disposable, networkless signed Core upgrade test. Run with tools/updates dependencies."""

import secrets
import subprocess
import sys
import tempfile
import time
import tomllib
import uuid
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools/updates"))
from publish import pilot_signers, publish  # noqa: E402

from ems.supervisor import container, recovery, recovery_server, releases, updates  # noqa: E402
from ems.supervisor.container_cli import socket_path  # noqa: E402
from ems.supervisor.docker import LABEL, Engine  # noqa: E402


def test_switch(home, engine, images, owned):
    repo = home.parent / "mirror"
    original, candidate, broken, late = images
    arch = engine.request("GET", f"/images/{candidate}/json")["Architecture"]
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    signers = pilot_signers()

    def update(sequence, advertised, base=original, image=candidate):
        publish(
            repo,
            dict(
                sequence=sequence,
                version=advertised,
                base=base,
                image=image,
                arch=arch,
                protocol=1,
                digest=image,
            ),
            signers,
        )

    update(1, "99.99.99")
    first = container.prepare(home, engine, original, "isolated")
    owned.add(first.install.key)
    releases.enroll(
        home,
        str(repo),
        repo / "metadata/1.root.json",
        ROOT / "tools/updates/verify.py",
        Path(sys.executable),
    )
    manager = container.Manager(first, home)
    container.command(home, "start")
    with closing(container.database(home)) as db:

        def wait(predicate):
            last = None
            until = time.monotonic() + 120
            while time.monotonic() < until:
                health = manager.tick(db)
                row = updates.state(db)
                if row["new_key"]:
                    owned.add(row["new_key"])
                current = health, row["phase"], row["result"]
                if current != last:
                    print(*current, flush=True)
                    last = current
                if predicate(health, row):
                    return
                time.sleep(0.5)
            raise TimeoutError(last)

        wait(lambda h, r: h == "healthy" and r["offered"])

        def marker(write=False):
            cid = db.execute("SELECT cid FROM controller").fetchone()[0]
            script = "from pathlib import Path; p=Path('/var/lib/ems/retention-check'); "
            script += "p.write_text('fixture')" if write else "assert p.read_text()=='fixture'"
            task = engine.request(
                "POST", f"/containers/{cid}/exec", {"Cmd": ["/app/.venv/bin/python", "-c", script]}
            )["Id"]
            engine.request("POST", f"/exec/{task}/start", {"Detach": True})
            for _ in range(25):
                time.sleep(0.2)
                result = engine.request("GET", f"/exec/{task}/json")
                if not result["Running"]:
                    assert result["ExitCode"] == 0
                    return
            raise TimeoutError("marker")

        marker(write=True)
        old = first.install
        updates.request(db, "schedule", 1)
        wait(lambda h, r: r["result"] == "rolled_back" and h == "healthy")
        marker()
        assert container.runtime(home).install == old
        assert updates.state(db)["blocked"] == 1
        print("Rejected incompatible version. Original healthy.", flush=True)
        update(2, version)
        updates.request(db, "check")
        wait(lambda h, r: r["highest"] == 2)
        updates.request(db, "schedule", 2)
        wait(lambda h, r: h == "update_committed" or r["result"] == "rolled_back")
        assert updates.state(db)["phase"] == "committed"
        # Simulate supervisor interruption between the durable commit and first start.
        manager = container.Manager(container.runtime(home), home)
        assert manager.adapter.install.image == candidate and manager.adapter.install.key != old.key
        wait(lambda h, r: r["result"] == "installed" and h == "healthy")
        assert engine.request("GET", f"/containers/{old.name}/json")["State"]["Status"] == "exited"
        marker()
        print("Signed update passed. Previous generation retained.", flush=True)
        # The third image only fails when booting a populated schema.
        update(3, version, candidate, broken)
        updates.request(db, "check")
        wait(lambda h, r: r["highest"] == 3)
        updates.request(db, "schedule", 3)
        wait(lambda h, r: h == "healthy" and r["result"] == "rolled_back")
        assert updates.state(db)["installed"] == 2
        assert manager.adapter.install.image == candidate
        marker()
        print("Database startup failure caught before commit. Candidate 2 remained healthy.")
        # Fourth image only fails outside the rehearsal's disposable database.
        update(4, version, candidate, late)
        updates.request(db, "check")
        wait(lambda h, r: r["highest"] == 4)
        updates.request(db, "schedule", 4)
        wait(lambda h, r: h == "start_limit" and r["result"] == "recovery_required")
        assert recovery_server.report(home)["can_stop"]
        assert manager.adapter.install.image == late
        container.command(home, "stop")
        wait(lambda h, r: h == "stopped" and r["phase"] == "idle")
        assert updates.state(db)["result"] == "stopped_unverified"
        assert recovery_server.report(home)["stopped"]
        key = secrets.token_bytes(32)
        archive = recovery.export(home, key)
        assert archive.stat().st_size > 100
        assert updates.state(db)["installed"] == 4
        assert engine.request("GET", f"/containers/{old.name}/json")["State"]["Status"] == "exited"
        print("Post-commit failure. Bounded retries, explicit stop and verified export.")

        # A restore on top of the broken image would leave it broken. Re-enroll a
        # separate trusted host directory with a known-good, schema-compatible build.
        failed = manager.adapter.install
        replacement = home.parent / "replacement"
        blank = container.prepare(replacement, engine, candidate, "isolated")
        owned.add(blank.install.key)
        preview = recovery.preview(replacement, archive, key)
        recovery.restore(replacement, archive, key, preview)
        recovered = container.runtime(replacement)
        owned.add(recovered.install.key)
        assert recovered.install.image == candidate
        assert container.status(replacement)["desired"] == "stopped"
        restored_manager = container.Manager(recovered, replacement)
        with closing(container.database(replacement)) as fresh:
            for action, expected in (("start", "healthy"), ("stop", "stopped")):
                container.command(replacement, action)
                until = time.monotonic() + 80
                while restored_manager.tick(fresh) != expected:
                    if time.monotonic() > until:
                        raise TimeoutError("replacement")
                    time.sleep(0.5)
                assert (
                    engine.request("GET", f"/containers/{failed.name}/json")["State"]["Status"]
                    == "exited"
                )
        assert updates.state(db)["installed"] == 4
        print("Fresh enrollment restored and healthy. Failed Core stayed stopped.")

        rollback = home.parent / "rollback.emsbackup"
        approval = recovery.preview_rollback(home, rollback, key)
        assert approval["previous"]["sequence"] == 2
        recovery.restore(home, rollback, key, approval)
        reverted = container.runtime(home)
        owned.add(reverted.install.key)
        assert reverted.install.image == candidate
        assert reverted.install.key != approval["previous"]["installation"]["key"]
        assert container.status(home)["desired"] == "stopped"
        row = updates.state(db)
        assert row["highest"] == row["blocked"] == 4 and row["installed"] == 2
        container.command(home, "start")
        wait(lambda h, r: h == "healthy")
        assert (
            engine.request("GET", f"/containers/{failed.name}/json")["State"]["Status"] == "exited"
        )
        container.command(home, "stop")
        wait(lambda h, r: h == "stopped")
        print("Controlled rollback to sequence 2 healthy. Sequence 4 quarantined.")


def run():
    if not __debug__:
        raise SystemExit("Run without -O")
    subprocess.run(["git", "diff", "--quiet", "HEAD", "--", "config.yaml"], cwd=ROOT, check=True)
    engine = Engine(socket_path())
    daemon = engine.request("GET", "/info")["ID"]
    build = ["docker", "--host", "unix://" + str(engine.path)]
    tags, images, owned = [], [], set()
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp) / "manager"
        try:
            for label in ("a", "b"):
                tag = "ems75-test-" + uuid.uuid4().hex
                subprocess.run(
                    build + ["build", "-q", "--label", "org.ems.test=" + label, "-t", tag, "."],
                    cwd=ROOT,
                    check=True,
                )
                tags.append(tag)
                images.append(engine.request("GET", f"/images/{tag}/json")["Id"])
            tag = "ems75-test-" + uuid.uuid4().hex
            # The fault is confined to a disposable Docker layer.
            condition = '__import__("os").path.isfile(__import__("os").environ["EMS_DB_PATH"])'
            recipe = f"""FROM {tags[-1]}
RUN sed -i '3i if __name__ == "__main__" and {condition}: raise SystemExit(42)' /app/ems/main.py
"""
            subprocess.run(
                build + ["build", "-q", "--network=none", "-t", tag, "-"],
                input=recipe.encode(),
                check=True,
            )
            tags.append(tag)
            images.append(engine.request("GET", f"/images/{tag}/json")["Id"])
            tag = "ems75-test-" + uuid.uuid4().hex
            condition = '__import__("os").getenv("EMS_DB_PATH") == "/var/lib/ems/ems.sqlite"'
            recipe = f"""FROM {tags[1]}
RUN sed -i '3i if __name__ == "__main__" and {condition}: raise SystemExit(42)' /app/ems/main.py
"""
            subprocess.run(
                build + ["build", "-q", "--network=none", "-t", tag, "-"],
                input=recipe.encode(),
                check=True,
            )
            tags.append(tag)
            images.append(engine.request("GET", f"/images/{tag}/json")["Id"])
            test_switch(home, engine, images, owned)
        finally:
            assert engine.request("GET", "/info")["ID"] == daemon
            for key in owned:
                for suffix in ("-trial", ""):
                    item = engine.request(
                        "GET", f"/containers/ems-core-{key}{suffix}/json", missing=True
                    )
                    if (
                        item
                        and item["Config"]["Labels"].get(LABEL) == key
                        and item["Image"] in images
                    ):
                        engine.request("DELETE", "/containers/" + item["Id"] + "?force=true")
                volume = engine.request("GET", "/volumes/ems-data-" + key, missing=True)
                if volume and volume["Labels"].get(LABEL) == key:
                    engine.request("DELETE", "/volumes/ems-data-" + key)
            for tag in tags:
                subprocess.run(build + ["image", "rm", tag], check=True)


if __name__ == "__main__":
    run()
