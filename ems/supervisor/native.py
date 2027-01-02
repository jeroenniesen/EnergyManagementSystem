"""Native Core adapter. All executable paths are private installation paths, never API inputs."""

from __future__ import annotations

import hashlib
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

# Ignore the invoking shell's interpreter settings and editable .pth hooks.
_BOOT = (
    "import sys,runpy; root=sys.argv.pop(1); sys.path[:0]=[root,root+'/packages'];"
    "runpy.run_module(sys.argv.pop(1),run_name='__main__')"
)


def sync_directory(folder: Path) -> None:
    fd = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def exclude(relative: Path, names: list[str]) -> set[str]:
    """The same exclusions define the installed snapshot and its fallback identity."""
    ignored = {"__pycache__", "node_modules", ".env"}
    ignored.update(n for n in names if n.endswith((".pyc", ".local.yaml")) or ".sqlite" in n)
    if relative == Path("."):
        ignored.update(("data", "tests"))
    elif relative == Path("web"):
        ignored.add("frontend")
    return ignored


def original_id(root: Path) -> str:
    result = hashlib.sha256()
    folder = root / "ems"
    for current, dirs, names in os.walk(folder):
        relative = Path(current).relative_to(folder)
        skip = exclude(relative, dirs + names)
        dirs[:] = sorted(set(dirs) - skip)
        for name in sorted(set(names) - skip):
            file = Path(current) / name
            result.update((relative / name).as_posix().encode() + b"\0")
            with file.open("rb") as stream:
                result.update(hashlib.file_digest(stream, "sha256").digest())
    return result.hexdigest()


class SnapshotError(ValueError):
    """Fixed diagnostic codes only. No paths or database contents."""


def digest(folder: Path) -> str:
    result = hashlib.sha256()
    for path in sorted(folder.rglob("*")):
        if path.is_symlink():
            raise SnapshotError("snapshot_symlink")
        if path.is_file():
            result.update(path.relative_to(folder).as_posix().encode() + b"\0")
            with path.open("rb") as stream:
                result.update(hashlib.file_digest(stream, "sha256").digest())
    return result.hexdigest()


def snapshot(root: Path, destination: Path) -> None:
    """Include WAL through SQLite. During an offline rehearsal the source is still live."""
    source = root / "ems/data/ems.sqlite"
    if not source.is_file() or source.is_symlink() or Path(f"{source}.restore").exists():
        raise SnapshotError("snapshot_database_missing_or_restore_pending")
    destination.mkdir(mode=0o700)
    target = destination / source.name
    with (
        closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as db,
        closing(sqlite3.connect(target)) as backup,
    ):
        # Pin the source view for both counts and backup. A recorder commit while the
        # copy is checked must not make a consistent backup look incomplete.
        db.execute("BEGIN")
        queries = ("SELECT count(*) FROM settings", "SELECT count(*) FROM raw_samples")
        counts = [db.execute(sql).fetchone() for sql in queries]
        db.backup(backup)
        db.rollback()  # Release the read transaction before checking the private copy.
        if backup.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise SnapshotError("snapshot_integrity")
        if counts != [backup.execute(sql).fetchone() for sql in queries]:
            raise SnapshotError("snapshot_count_mismatch")
    shutil.copyfile(root / "config.yaml", destination / "config.yaml")
    secrets = source.parent / "secrets"
    if secrets.exists():
        if secrets.is_symlink():
            raise SnapshotError("snapshot_secrets_path")
        shutil.copytree(secrets, destination / "secrets", symlinks=True)
    digest(destination)  # Reject links before inspecting any key material.
    for file in destination.rglob("*"):
        if file.is_file():
            with file.open("rb") as stream:
                os.fsync(stream.fileno())
    for directory in sorted(destination.rglob("*"), reverse=True):
        if directory.is_dir():
            sync_directory(directory)
    sync_directory(destination)


@dataclass(frozen=True)
class Native:
    root: Path
    slot: Path

    @property
    def database(self) -> Path:
        return self.root / "ems/data/ems.sqlite"

    def command(self, module: str) -> list[str]:
        return [sys.executable, "-I", "-S", "-B", "-c", _BOOT, str(self.slot), module]

    def _trial(self, *args: str) -> None:
        with tempfile.TemporaryDirectory() as folder:
            tmp = Path(folder).resolve()
            config = tmp / "config.yaml"
            config.write_text("dev: {mode: mock}\ncontrol: {dry_run: true}\n")
            env = {
                "HOME": str(tmp),
                "PATH": os.defpath,
                "EMS_REMOTE_PORT": "off",
                "EMS_SUPPLIER_PRESETS_OFFLINE": "1",
            }
            if not args:
                env.update(EMS_CONFIG_PATH=str(config), EMS_DB_PATH=str(tmp / "trial.sqlite"))
            subprocess.run(
                [*self.command("ems.runtime.supervisor_probe"), *args],
                cwd=tmp,
                env=env,
                stdin=subprocess.DEVNULL,
                check=True,
                timeout=90,
            )

    def probe(self) -> None:
        if not (self.slot / "ems/web/static/dist/index.html").is_file():
            raise ValueError("dashboard absent")
        self._trial()

    def checkpoint(self, folder: Path) -> None:
        snapshot(self.root, folder)
        self._trial(str(folder))

    def verify_original(self) -> None:
        # Never roll data back or switch to an edited checkout on admission failure.
        if original_id(self.root) != (self.slot.parent / "original.id").read_text():
            raise ValueError("original installation changed")
        subprocess.run(
            [
                str(self.root / ".venv/bin/python"),
                "-B",
                "-m",
                "ems.runtime.supervisor_probe",
                "--original",
                str(self.root),
            ],
            cwd=self.root,
            env={"PATH": os.defpath},
            check=True,
            timeout=30,
        )

    def start(
        self, epoch: int, owner: int, channel: socket.socket, *, fallback: bool
    ) -> subprocess.Popen:
        if not self.database.is_file() or self.database.resolve() != self.database:
            raise ValueError("database absent or moved")
        env = dict(
            os.environ,
            EMS_SUPERVISED="1",
            EMS_CONFIG_PATH=str(self.root / "config.yaml"),
            EMS_DB_PATH=str(self.database),
            EMS_OWNER_FD=str(owner),
            EMS_EVENT_FD=str(channel.fileno()),
            EMS_BOOT_EPOCH=str(epoch),
        )
        # A failed isolated trial may fall back to the untouched *same* installation.
        args = (
            [str(self.root / ".venv/bin/python"), "-B", "-m", "ems.main"]
            if fallback
            else self.command("ems.main")
        )
        return subprocess.Popen(
            args,
            cwd=self.root,
            env=env,
            stdin=subprocess.DEVNULL,
            pass_fds=(owner, channel.fileno()),
        )
