"""Local recovery coordinator. No Core process, network service or registry is required."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from contextlib import closing, contextmanager
from dataclasses import asdict, replace
from pathlib import Path
from typing import IO

from . import container, updates
from .docker import ID, Blocked, Docker, Installation
from .native import sync_directory
from .protocol import lock
from .service import record

MAX_FILE = 8 * 1024**3 + 8192


@contextmanager
def maintenance(home: Path):
    fd = lock(home / "maintenance.lock")
    try:
        old = container.runtime(home)
        with closing(container.database(home)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = updates.state(db)
            desired, cid, revision = db.execute(
                "SELECT desired,cid,revision FROM controller"
            ).fetchone()
            if desired != "stopped" or row["phase"] != "idle" or not cid or not ID.fullmatch(cid):
                raise Blocked("stop_first")
            item = old.inspect(cid)
            if not item or item["State"]["Status"] not in ("created", "exited"):
                raise Blocked("stop_first")
            yield old, db, cid, revision
    finally:
        os.close(fd)


def worker(
    old: Docker,
    key: bytes,
    *,
    archive: Path | None = None,
    output: IO[bytes] | None = None,
    destination: Docker | None = None,
) -> dict:
    # Docker reads the key from a pipe. Never put it in argv, the environment or a volume.
    if len(key) != 32 or (archive is None) == (output is None):
        raise Blocked("invalid_input")
    engine = old.engine
    if engine.request("GET", "/info")["ID"] != old.install.daemon:
        raise Blocked("engine_changed")
    old.verify_image(trial=archive is not None)
    binary = "/usr/local/bin/docker" if sys.platform == "darwin" else "/usr/bin/docker"
    args = [
        binary,
        "--host",
        "unix://" + str(engine.path),
        "run",
        "--rm",
        "-i",
        "--pull=never",
        "--network=none",
        "--user=65532:65532",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges:true",
        "--log-driver=none",
        "--tmpfs=/tmp:rw,nosuid,nodev,size=256m,mode=1777",
        "--env",
        "EMS_REMOTE_PORT=off",
        "--env",
        "PYTHONDONTWRITEBYTECODE=1",
        "--env",
        "EMS_SUPPLIER_PRESETS_OFFLINE=1",
    ]
    if destination:
        destination.verify_volume()
        args += ["--mount", f"type=volume,source={destination.install.volume},target=/var/lib/ems"]
    else:
        args += ["--mount", "type=volume,target=/var/lib/ems"]
    if output:
        old.verify_volume()
        args += ["--mount", f"type=volume,source={old.install.volume},target=/source,readonly"]
    args += [
        "--entrypoint",
        "/app/.venv/bin/python",
        old.install.image,
        "-m",
        "ems.runtime.recovery",
        "export" if output else "restore",
    ]
    with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryFile() as result:
        with subprocess.Popen(
            args,
            stdin=subprocess.PIPE,
            stdout=output or result,
            stderr=subprocess.DEVNULL,
            env={"HOME": tmp, "PATH": "/usr/bin:/bin", "DOCKER_CONFIG": tmp},
        ) as proc:
            timer = threading.Timer(600, proc.kill)
            timer.start()
            try:
                assert proc.stdin
                with proc.stdin:
                    proc.stdin.write(key)
                    if archive:
                        with archive.open("rb") as stream:
                            shutil.copyfileobj(stream, proc.stdin, 1024**2)
                if proc.wait() != 0:
                    raise Blocked("worker_failed")
            finally:
                timer.cancel()
            # Export carries ciphertext only. The restore worker emits a small verified summary.
            if output:
                return {}
            result.seek(0)
            info = json.loads(result.read(2048))
            return {k: info[k] for k in ("version", "schema", "created", "samples", "settings")}


def export(home: Path, key: bytes) -> Path:
    folder = home / "exports"
    folder.mkdir(exist_ok=True, mode=0o700)
    path = folder / (
        "ems-" + time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(4) + ".emsbackup"
    )
    with maintenance(home) as (old, db, cid, _):
        if old.inspect(cid)["State"]["Status"] != "exited":
            raise Blocked("no_database")
        with tempfile.NamedTemporaryFile(dir=folder) as temp:
            worker(old, key, output=temp.file)
            temp.flush()
            os.fsync(temp.fileno())
            worker(old, key, archive=Path(temp.name))
            os.link(temp.name, path)
            sync_directory(folder)
        record(db, "backup_verified")
    return path


def fingerprint(archive: Path) -> str:
    with archive.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def preview(home: Path, archive: Path, key: bytes) -> dict:
    with maintenance(home) as (old, db, cid, revision):
        info = worker(old, key, archive=archive)
        record(db, "restore_verified")
        return {"info": info, "cid": cid, "revision": revision, "digest": fingerprint(archive)}


def _previous(old: Docker, previous: dict) -> Docker:
    # Only an update may nominate its exact predecessor. Never trust a browser
    # supplied image, volume or path, nor an old pointer left by data restore.
    try:
        install = Installation(**previous["installation"])
        if not ID.fullmatch(previous["cid"]) or type(previous["sequence"]) is not int:
            raise Blocked("invalid_predecessor")
        if not isinstance(previous["replaced_at"], int) or "version" not in previous:
            raise Blocked("invalid_predecessor")
    except (TypeError, KeyError) as exc:
        raise Blocked("invalid_predecessor") from exc
    if (
        previous.get("successor") != old.install.key
        or install.key == old.install.key
        or install.daemon != old.install.daemon
        or install.profile != old.install.profile
    ):
        raise Blocked("invalid_predecessor")
    prior = Docker(old.engine, install)
    prior.verify_image(trial=True)
    item = prior.inspect(previous["cid"])
    if not item or item["State"]["Status"] != "exited":
        raise Blocked("previous_not_stopped")
    return prior


def preview_rollback(home: Path, archive: Path, key: bytes) -> dict:
    """Prepare a scrubbed snapshot from the old volume with the old image."""
    with maintenance(home) as (old, db, cid, revision):
        row = updates.state(db)
        previous = json.loads(row["previous"] or "{}")
        prior = _previous(old, previous)
        with archive.open("xb") as file:
            worker(prior, key, output=file)
        info = worker(prior, key, archive=archive)
        info["rollback_at"] = previous["replaced_at"]
        record(db, "rollback_verified")
        return {
            "info": info,
            "cid": cid,
            "revision": revision,
            "digest": fingerprint(archive),
            "previous": previous,
            "update_revision": row["revision"],
        }


def restore(home: Path, archive: Path, key: bytes, approved: dict) -> None:
    with maintenance(home) as (old, db, cid, revision):
        if cid != approved["cid"] or revision != approved["revision"]:
            raise Blocked("stale_restore")
        if approved["digest"] != fingerprint(archive):
            raise Blocked("stale_restore")
        previous = approved.get("previous")
        source = old
        if previous is not None:
            row = updates.state(db)
            if (
                row["revision"] != approved["update_revision"]
                or json.loads(row["previous"] or "{}") != previous
            ):
                raise Blocked("stale_restore")
            source = _previous(old, previous)
        new = Docker(old.engine, replace(source.install, key=uuid.uuid4().hex))
        new.provision()
        try:
            info = worker(source, key, archive=archive, destination=new)
        except Exception:
            # Remove only this attempt's new, unreferenced volume on the same daemon.
            # If ownership is uncertain, leave it for manual inspection.
            if new.inspect(None) is None:
                new.engine.request("DELETE", "/volumes/" + new.install.volume)
            raise
        if previous is not None:
            info["rollback_at"] = previous["replaced_at"]
            _previous(old, previous)
        if info != approved["info"] or new.inspect(None) is not None:
            raise Blocked("restore_mismatch")
        identity = new.create()
        item = new.inspect(identity)
        current = old.inspect(cid)
        if (
            not item
            or item["State"]["Status"] != "created"
            or not current
            or current["State"]["Status"] not in ("created", "exited")
        ):
            raise Blocked("restore_conflict")
        # No restore of release trust, update sequence or sessions. A single transaction
        # selects the new generation, which remains stopped until a separate local start.
        retained = json.dumps({"installation": asdict(old.install), "cid": cid})
        db.execute(
            """UPDATE controller SET cid=?,revision=revision+1,ready_boot=NULL,
                   termination=NULL,sent=NULL""",
            (identity,),
        )
        db.execute(
            """UPDATE updates SET current_key=?,previous=?,revision=revision+1,
                   result='restored',offered=NULL,next_check=0""",
            (new.install.key, retained),
        )
        if previous is not None:
            # Keep the anti-replay high-water mark and quarantine this successor.
            # Never reactivate its credentials or run A against B's newer schema.
            db.execute("UPDATE active SET build=?", (source.install.image,))
            db.execute(
                """UPDATE updates SET blocked=max(blocked,installed),installed=?,
                         installed_version=?,result='rollback_stopped'""",
                (previous["sequence"], previous["version"]),
            )
        record(db, "rollback_stopped" if previous is not None else "restored_stopped", reset=True)
