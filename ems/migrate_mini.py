"""One local, same-version migration. No launchctl changes or automatic Core start."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import uuid
from contextlib import closing, contextmanager
from pathlib import Path

from ems.runtime.maintenance import mini_is_watching
from ems.runtime.mini_transfer import (
    DB,
    FAILURES,
    TransferInputError,
    check_secrets,
    confirmed_auto,
    manifest,
    return_guard,
    send_copy,
    watch_only,
)
from ems.supervisor import container, mac, native, updates
from ems.supervisor.container_cli import socket_path
from ems.supervisor.docker import ID, Blocked, Docker, Engine, Installation, Offline
from ems.supervisor.protocol import lock


@contextmanager
def exclusive(path: Path):
    fd = lock(path)
    try:
        yield
    finally:
        os.close(fd)


def import_volume(adapter: Docker, backup: Path, release: str) -> None:
    """Only stdin carries data. No bind mounts, inherited Docker context, output or network."""
    if adapter.inspect(None) is not None:
        raise Blocked("already_created")
    run_worker(adapter, backup, release)
    if adapter.inspect(None) is not None:
        raise Blocked("unexpected_container")


def finish_worker(adapter: Docker, name: str) -> None:
    """Wait for Docker auto-removal. A killed CLI may leave a running worker."""
    engine = adapter.engine
    for attempt in range(31):
        if engine.request("GET", "/info")["ID"] != adapter.install.daemon:
            raise Blocked("engine_changed")
        item = engine.request("GET", f"/containers/{name}/json", missing=True)
        if item is None:
            return
        cid = item["Id"]
        if (
            not ID.fullmatch(cid)
            or item["Image"] != adapter.install.image
            or item["Config"]["Labels"].get("org.ems.worker") != name
        ):
            raise Blocked("unknown_worker")
        if attempt == 10:
            engine.request("DELETE", "/containers/" + cid + "?force=true", missing=True)
        time.sleep(0.1)
    raise Blocked("worker_cleanup_unconfirmed")


def run_worker(adapter: Docker, folder: Path, release: str | None) -> None:
    adapter.verify_image(trial=True)
    name = "ems-transfer-" + uuid.uuid4().hex
    mount = f"type=volume,source={adapter.install.volume},target=/var/lib/ems"
    args = [
        "/usr/local/bin/docker",
        "--host",
        "unix://" + str(adapter.engine.path),
        "run",
        "--rm",
        "--name",
        name,
        "--label",
        "org.ems.worker=" + name,
        "-i",
        "--network=none",
        "--pull=never",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges:true",
        "--log-driver=none",
        "--user=65532:65532",
        "--tmpfs=/tmp:rw,nosuid,nodev,size=128m,mode=1777",
        "--env",
        "PYTHONDONTWRITEBYTECODE=1",
        "--env",
        "EMS_REMOTE_PORT=off",
        "--env",
        "EMS_SUPPLIER_PRESETS_OFFLINE=1",
        "--mount",
        mount + (",readonly" if release is None else ""),
        "--entrypoint",
        "/app/.venv/bin/python",
        adapter.install.image,
        "-m",
        "ems.runtime.mini_transfer",
        *(["verify-return"] if release is None else []),
    ]
    with (
        tempfile.TemporaryDirectory() as tmp,
        subprocess.Popen(
            args,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env={"HOME": tmp, "PATH": "/usr/bin:/bin", "DOCKER_CONFIG": tmp},
        ) as worker,
    ):
        timer = threading.Timer(1200, worker.kill)
        timer.start()
        try:
            assert worker.stdin
            with worker.stdin:
                if release is None:
                    worker.stdin.write(return_guard(folder))
                else:
                    send_copy(folder, worker.stdin, release)
            result = worker.wait()
            if result != 0:
                raise Blocked(FAILURES.get(result, "offline_worker_failed"))
        finally:
            if worker.poll() is None:
                worker.kill()
                worker.wait()
            timer.cancel()
            finish_worker(adapter, name)


def rehearse(root: Path, engine: Engine, image: str, release: str) -> None:
    # Only an offline worker. No enrollment, no change of ownership, no published port.
    install = Installation(uuid.uuid4().hex, image, "mini", engine.request("GET", "/info")["ID"])
    adapter = Docker(engine, install)
    adapter.verify_image(trial=True)
    with tempfile.TemporaryDirectory() as temp:
        backup = Path(temp).resolve() / "copy"
        native.snapshot(root, backup)
        manifest(backup)
        adapter.provision()
        try:
            import_volume(adapter, backup, release)
        finally:
            if adapter.inspect(None) is None:
                engine.request("DELETE", "/volumes/" + install.volume)


def marker_path(root: Path) -> Path:
    return root / "ems/data/ems.sqlite.handed-over"


def require_auto(data: Path) -> None:
    uri = (data / DB).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        if confirmed_auto(db):
            return
    raise Blocked("require_confirmed_auto")


def transfer(root: Path, home: Path, engine: Engine, image: str, release: str) -> None:
    marker = marker_path(root)
    with exclusive(root / "ems/data/ems.sqlite.owner"):
        if os.path.lexists(marker) or os.path.lexists(home):
            raise Blocked("already_prepared")
        if not mini_is_watching(str(marker.parent / DB)):
            raise Blocked("put_native_core_in_watch_only_first")
        require_auto(marker.parent)
        home.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if home.parent.resolve() != home.parent:
            raise Blocked("nonstandard_host_path")
        backup = home.parent / "BeforeContainer"
        native.snapshot(root, backup)
        manifest(backup)
        adapter = container.prepare(
            home, engine, image, "mini", transfer=lambda d: import_volume(d, backup, release)
        )
        # Last commit point. Until this is durable the manager cannot start Core.
        mac.replace(home / "native-marker", str(marker).encode())
        mac.replace(marker, adapter.install.key.encode())


def rollback(root: Path, home: Path) -> None:
    """Retire only our stopped, original generation. Keep the backup and volume."""
    marker = marker_path(root)
    with (
        exclusive(home / "supervisor.lock"),
        exclusive(home / "maintenance.lock"),
        exclusive(root / "ems/data/ems.sqlite.owner"),
        closing(container.database(home)) as db,
    ):
        if not container.transferred(home) or (home / "native-marker").read_text() != str(marker):
            raise Blocked("wrong_source")
        adapter = container.runtime(home)
        state = updates.state(db)
        desired, cid = db.execute("SELECT desired,cid FROM controller").fetchone()
        if (
            adapter.install.profile != "mini"
            or state["phase"] != "idle"
            or state["current_key"]
            or desired != "stopped"
            or not cid
            or not ID.fullmatch(cid)
        ):
            raise Blocked("stop_original_generation_first")
        if not mini_is_watching(str(marker.parent / DB)) or os.path.lexists(
            marker.parent / "ems.sqlite.restore"
        ):
            raise Blocked("unsafe_native_return")
        item = adapter.inspect(cid)
        if item and item["State"]["Status"] not in ("created", "exited"):
            raise Blocked("still_running")
        require_auto(marker.parent)
        run_worker(adapter, marker.parent, None)
        # Revalidate identity and stopped state after checking the read-only volume.
        item = adapter.inspect(cid)
        if item:
            if item["State"]["Status"] not in ("created", "exited"):
                raise Blocked("still_running")
            adapter.engine.request("DELETE", "/containers/" + cid)
        if adapter.inspect(cid) is not None:
            raise Blocked("removal_unconfirmed")
        # Expire pre-transfer sessions, codes and permissions to switch hardware.
        watch_only(marker.parent / DB, returning=True)
        marker.unlink()
        native.sync_directory(marker.parent)


def verify_revision(root: Path, engine: Engine, image: str) -> None:
    revision = subprocess.check_output(
        ["/usr/bin/git", "-C", str(root), "rev-parse", "HEAD"], text=True, timeout=10
    ).strip()
    labels = engine.request("GET", f"/images/{image}/json")["Config"]["Labels"]
    if (
        not re.fullmatch("[0-9a-f]{40}", revision)
        or labels.get("org.opencontainers.image.revision") != revision
    ):
        raise Blocked("revision_mismatch")
    subprocess.run(
        [
            "/usr/bin/git",
            "-C",
            str(root),
            "diff",
            "--quiet",
            "HEAD",
            "--",
            "ems",
            "scripts",
            "pyproject.toml",
            "uv.lock",
            "Dockerfile",
        ],
        check=True,
        timeout=15,
    )


def check_source(root: Path, agent: Path) -> None:
    if (root / "ems/data").resolve() != root / "ems/data":
        raise Blocked("nonstandard_data_path")
    if root != Path(__file__).resolve().parents[1] or any(k.startswith("EMS_") for k in os.environ):
        raise Blocked("nonstandard_environment")
    mac.validate(
        root, agent.read_bytes(), agent.with_name(mac.LABEL + ".watchdog.plist").read_bytes()
    )
    data = root / "ems/data"
    check_secrets(data)
    if (
        os.path.lexists(marker_path(root))
        or shutil.disk_usage(root).free < (data / DB).stat().st_size * 3 + 128 * 1024**2
    ):
        raise Blocked("source_or_space")


def require_unloaded() -> None:
    # launchctl print exits 113 for a missing service. Other errors are inconclusive.
    disabled = subprocess.run(
        ["/bin/launchctl", "print-disabled", f"gui/{os.getuid()}"],
        capture_output=True,
        timeout=10,
        text=True,
        check=True,
    ).stdout
    for suffix in ("", ".watchdog"):
        label = re.escape(mac.LABEL + suffix)
        if not re.search(rf'(?m)^\s*"{label}"\s*=>\s*disabled\s*$', disabled):
            raise Blocked("disable_native_agents_first")
    for suffix in ("", ".watchdog", ".container"):
        result = subprocess.run(
            ["/bin/launchctl", "print", f"gui/{os.getuid()}/{mac.LABEL}{suffix}"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
        )
        if result.returncode != 113:
            raise Blocked("service_loaded_or_unknown")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "rehearse", "transfer", "rollback"))
    parser.add_argument("--image")
    args = parser.parse_args()
    if sys.platform != "darwin" or os.getuid() == 0:
        parser.error("Use a non-root macOS login")
    os.umask(0o077)
    root = Path.cwd().resolve()
    home = Path.home() / "Library/Application Support/EMS/Container"
    agent = Path.home() / f"Library/LaunchAgents/{mac.LABEL}.plist"
    try:
        if args.action != "rollback":
            if (
                not args.image
                or os.path.lexists(home)
                or os.path.lexists(home.parent / "BeforeContainer")
            ):
                raise Blocked("require_image_and_fresh_enrollment")
            check_source(root, agent)
            release = tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"]
            engine = Engine(socket_path())
            sample = Installation(
                "0" * 32, args.image, "mini", engine.request("GET", "/info")["ID"]
            )
            Docker(engine, sample).verify_image(trial=True)
            verify_revision(root, engine, args.image)
            if args.action == "check":
                print("Source and image checks passed. No transfer or start.")
                return
            if args.action == "rehearse":
                rehearse(root, engine, args.image, release)
                print("Offline rehearsal passed. Native ownership unchanged.")
                return
        if not sys.stdin.isatty():
            raise Blocked("interactive_only")
        if args.action == "rollback":
            print(
                "Terugkeer gebruikt de oude gegevens en start in Alleen meekijken. "
                "Latere wijzigingen blijven alleen op het Docker-volume."
            )
        if (
            input(
                "Controleer op de thuisaccu zelf of de modus AUTO is en er geen opdracht loopt. "
                "Typ AUTO om dit te bevestigen: "
            )
            != "AUTO"
        ):
            raise Blocked("cancelled")
        confirm = "OVERDRAGEN" if args.action == "transfer" else "TERUG NAAR MOMENTOPNAME"
        if input(f"Typ {confirm} om te bevestigen: ") != confirm:
            raise Blocked("cancelled")
        require_unloaded()
        if args.action == "transfer":
            transfer(root, home, engine, args.image, release)
            print("Transfer complete. Core is stopped. Start separately in observation mode.")
        else:
            rollback(root, home)
            print("Container retired. Native installation still stopped.")
    except KeyboardInterrupt:
        parser.error("Interrupted. Check ownership and worker cleanup before restart.")
    except (Blocked, mac.InvalidLaunchAgent, native.SnapshotError, TransferInputError) as exc:
        parser.error(str(exc))
    except (
        OSError,
        RuntimeError,
        ValueError,
        KeyError,
        sqlite3.Error,
        Offline,
        subprocess.SubprocessError,
    ) as exc:
        parser.error(f"Migration stopped ({type(exc).__name__}). Check ownership before restart.")


if __name__ == "__main__":
    main()
