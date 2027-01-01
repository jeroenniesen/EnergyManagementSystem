"""Supervisor state machine. Only the native adapter knows how to run this Core."""

from __future__ import annotations

import os
import signal
import socket
import sqlite3
import subprocess
import tempfile
import time
from contextlib import closing
from pathlib import Path
from typing import Protocol

from .native import digest, sync_directory
from .protocol import lock, valid_start


class Host(Protocol):
    @property
    def database(self) -> Path: ...
    @property
    def slot(self) -> Path: ...

    def checkpoint(self, folder: Path) -> None: ...
    def verify_original(self) -> None: ...
    def probe(self) -> None: ...
    def start(
        self, epoch: int, owner: int, channel: socket.socket, *, fallback: bool
    ) -> subprocess.Popen: ...


def initialize(home: Path, build: str) -> None:
    with closing(sqlite3.connect(home / "state.sqlite")) as db, db:
        db.execute("""CREATE TABLE active (
            build TEXT NOT NULL, slot TEXT NOT NULL, epoch INTEGER NOT NULL,
            phase TEXT NOT NULL, failures INTEGER NOT NULL)""")
        db.execute("INSERT INTO active VALUES (?, 'pending', 0, 'scheduled', 0)", (build,))
        db.execute("""CREATE TABLE events (
            at INTEGER DEFAULT (unixepoch()), epoch INTEGER, phase TEXT)""")


def read_status(home: Path) -> dict:
    uri = (home / "state.sqlite").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        return dict(
            db.execute("""
                SELECT slot, epoch, phase AS last_event,
                       failures AS short_start_budget_used,
                       (SELECT phase FROM events
                         WHERE phase IN ('trial_failed','checkpoint_failed','build_changed')
                         ORDER BY rowid DESC LIMIT 1) AS fallback_reason
                  FROM active
            """).fetchone()
        )


def record(
    db: sqlite3.Connection,
    phase: str,
    *,
    slot: str | None = None,
    start: bool = False,
    reset: bool = False,
) -> int:
    with db:
        epoch = db.execute(
            """
            UPDATE active SET phase=?, slot=coalesce(?,slot), epoch=epoch+?,
              failures=CASE WHEN ? THEN 0 ELSE failures+? END RETURNING epoch
        """,
            (phase, slot, start, reset, start),
        ).fetchone()[0]
        db.execute("INSERT INTO events(epoch,phase) VALUES (?,?)", (epoch, phase))
        db.execute("DELETE FROM events WHERE rowid <= (SELECT max(rowid)-200 FROM events)")
    return epoch


def admit(home: Path, host: Host, db: sqlite3.Connection) -> str:
    """No live process is started before the authoritative choice is durable."""
    build, slot = db.execute("SELECT build,slot FROM active").fetchone()
    if slot not in ("pending", "native", "legacy"):
        raise ValueError("unrecognized slot")
    if not host.database.is_file() or host.database.resolve() != host.database:
        raise ValueError("missing or moved database")
    if slot == "legacy":
        host.verify_original()
        return slot
    if slot == "pending" and Path(f"{host.database}.restore").exists():
        raise ValueError("pending restore")

    failure = "build_changed"
    try:
        if digest(host.slot) != build:
            raise ValueError("build changed")
        if slot == "native":
            return slot

        failure = "checkpoint_failed"
        record(db, "checkpoint")
        target = home / "checkpoint"
        # Always verify a fresh checkpoint if the previous admission was interrupted.
        with tempfile.TemporaryDirectory(dir=home) as tmp:
            candidate = Path(tmp) / "copy"
            host.checkpoint(candidate)
            if target.exists():
                os.rename(target, Path(tmp) / "superseded")
            os.replace(candidate, target)
            sync_directory(home)
        failure = "trial_failed"
        record(db, "trial")
        host.probe()
    except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError):
        host.verify_original()
        record(db, failure, slot="legacy")
        return "legacy"
    record(db, "activated", slot="native")
    return "native"


class Supervisor:
    def __init__(self) -> None:
        self.stopping = False

    def request_stop(self, *_args) -> None:
        self.stopping = True

    def monitor(self, db: sqlite3.Connection, host: Host, owner: int, slot: str) -> None:
        epoch = record(db, "starting", start=True)
        started = time.monotonic()
        acknowledged = stable = False
        stop_deadline = None
        parent, child = socket.socketpair()
        with parent, child:
            parent.settimeout(0.5)
            process = host.start(epoch, owner, child, fallback=slot == "legacy")
            child.close()
            message = bytearray()
            while process.poll() is None:
                if self.stopping and stop_deadline is None:
                    process.terminate()
                    stop_deadline = time.monotonic() + 150
                if stop_deadline is not None and time.monotonic() >= stop_deadline:
                    # No forced kill or second controller while a device write may still run.
                    record(db, "shutdown_timeout")
                    return
                if acknowledged or stop_deadline is not None:
                    time.sleep(0.5)
                else:
                    try:
                        data = parent.recv(512)
                    except TimeoutError:
                        continue
                    message.extend(data[: 512 - len(message)])
                    if valid_start(bytes(message), epoch):
                        acknowledged = True
                        record(db, "core_started")
                    else:
                        time.sleep(0.5)
                if acknowledged and not stable and time.monotonic() - started > 120:
                    record(db, "running", reset=True)
                    stable = True
            record(
                db,
                "stopped" if self.stopping else "exited",
                # Uvicorn propagates the self-SIGTERM of Apply & restart on Unix.
                reset=self.stopping
                or (acknowledged and process.returncode in (0, -signal.SIGTERM)),
            )

    def run(self, home: Path, host: Host) -> None:
        guard = lock(home / "supervisor.lock")
        try:
            with closing(
                sqlite3.connect((home / "state.sqlite").as_uri() + "?mode=rw", uri=True)
            ) as db:
                db.execute("PRAGMA synchronous=FULL")
                while not self.stopping:
                    try:
                        owner = lock(Path(f"{host.database.resolve()}.owner"))
                    except BlockingIOError:
                        # E.g. Supervisor lost power while Core survived. Never kill by PID.
                        record(db, "waiting_for_owner")
                        time.sleep(5)
                        continue
                    try:
                        slot = admit(home, host, db)
                        failures = db.execute("SELECT failures FROM active").fetchone()[0]
                        if failures >= 3:
                            record(db, "recovery_required")
                            return
                        if not self.stopping:
                            self.monitor(db, host, owner, slot)
                    except (OSError, ValueError, subprocess.SubprocessError, sqlite3.Error):
                        record(db, "handover_blocked")
                        return  # permanent preflight failure: avoid a launchd retry storm
                    finally:
                        os.close(owner)
                    if not self.stopping:
                        time.sleep(2)
        finally:
            os.close(guard)


def serve(home: Path, host: Host) -> None:
    supervisor = Supervisor()
    signal.signal(signal.SIGTERM, supervisor.request_stop)
    signal.signal(signal.SIGINT, supervisor.request_stop)
    supervisor.run(home, host)
