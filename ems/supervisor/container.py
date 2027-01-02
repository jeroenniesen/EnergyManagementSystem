"""Host-side reconciliation for one managed Core, independent of the Docker VM."""

from __future__ import annotations

import json
import os
import signal
import sqlite3
import time
import uuid
from collections.abc import Callable
from contextlib import closing
from dataclasses import asdict
from pathlib import Path

from . import updates
from .docker import ID, Blocked, Docker, Engine, Installation, Offline
from .launcher import service_file
from .mac import build_zip, replace
from .panel import Panel
from .protocol import lock
from .service import Supervisor, initialize, read_status, record


def database(home: Path) -> sqlite3.Connection:
    return sqlite3.connect((home / "state.sqlite").as_uri() + "?mode=rw", uri=True)


def runtime(home: Path) -> Docker:
    meta = json.loads((home / "installation.json").read_bytes())
    adapter = Docker(Engine(Path(meta["socket"])), Installation(**meta["installation"]))
    if (home / "state.sqlite").exists():
        with closing(database(home)) as db:
            return updates.active(db, adapter)
    return adapter


def prepare(
    home: Path,
    engine: Engine,
    image: str,
    profile: str,
    *,
    transfer: Callable[[Docker], None] | None = None,
) -> Docker:
    if (profile == "mini") != (transfer is not None):
        raise Blocked("use_mini_handover")
    install = Installation(uuid.uuid4().hex, image, profile, engine.request("GET", "/info")["ID"])
    adapter = Docker(engine, install)
    adapter.verify_image()
    home.mkdir(mode=0o700, parents=True, exist_ok=False)
    # Persist recovery information before requesting any external resources.
    meta = {"socket": str(engine.path), "installation": asdict(install)}
    replace(home / "installation.json", json.dumps(meta).encode())
    build_zip(home / "supervisor.pyz")
    filename, contents = service_file(home)
    replace(home / filename, contents)
    initialize(home, image)
    with closing(database(home)) as db:
        db.execute("""CREATE TABLE controller (
            desired TEXT NOT NULL, cid TEXT, observed INTEGER, revision INTEGER NOT NULL,
            termination TEXT, sent INTEGER, ready_boot TEXT)""")
        db.execute("INSERT INTO controller VALUES ('stopped', NULL, NULL, 0, NULL, NULL, NULL)")
        updates.initialize(db)
        record(db, "provisioning", slot="container")
        adapter.provision()
        if transfer:
            # Import into an empty volume before creating any network-capable container.
            transfer(adapter)
        recreate(db, adapter)
    return adapter


def recreate(db: sqlite3.Connection, adapter: Docker) -> None:
    """Explicit operator recovery, only with the manager offline and desired state stopped."""
    desired, cid = db.execute("SELECT desired, cid FROM controller").fetchone()
    if desired != "stopped":
        raise Blocked("stop_first")
    if adapter.inspect(cid) is not None:
        raise Blocked("container_exists")
    adapter.verify_image()
    # Never auto-adopt an unknown identity, even after losing a create response.
    new_id = adapter.create()
    with db:
        db.execute("UPDATE controller SET cid=?, termination=NULL, sent=NULL", (new_id,))
    item = adapter.inspect(new_id)
    if not item or item["State"]["Status"] != "created":
        raise Blocked("creation_failed")
    record(db, "prepared", reset=True)


def transferred(home: Path) -> bool:
    try:
        meta = json.loads((home / "installation.json").read_bytes())["installation"]
        if meta["profile"] != "mini":
            return True
        marker = Path((home / "native-marker").read_text())
        return not marker.is_symlink() and marker.read_text() == meta["key"]
    except (OSError, KeyError, ValueError):
        return False


def command(home: Path, action: str) -> None:
    try:
        fd = lock(home / "maintenance.lock")
    except BlockingIOError as exc:
        raise Blocked("maintenance_in_progress") from exc
    try:
        _command(home, action)
    finally:
        os.close(fd)


def _command(home: Path, action: str) -> None:
    if action != "stop" and not transferred(home):
        raise Blocked("handover_incomplete")
    if (home / "updates").exists():
        with closing(database(home)) as db:
            if updates.state(db)["phase"] in ("draining", "trial", "rollback"):
                raise Blocked("maintenance_in_progress")
    if action == "recreate":
        fd = lock(home / "supervisor.lock")
        try:
            with closing(database(home)) as db:
                recreate(db, runtime(home))
        finally:
            os.close(fd)
        return
    desired = {"start": "running", "stop": "stopped", "restart": "restart", "retry": "running"}[
        action
    ]
    with closing(database(home)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if (home / "updates").exists() and updates.state(db)["phase"] in (
            "draining",
            "trial",
            "rollback",
        ):
            raise Blocked("maintenance_in_progress")
        db.execute("UPDATE controller SET desired=?, revision=revision+1", (desired,))
        # A timed-out signal may never have reached the engine. Only an explicit
        # operator request may re-arm it after the grace period.
        db.execute("""UPDATE controller SET termination=NULL,sent=NULL
                      WHERE sent <= unixepoch()-150""")
        if action == "retry":
            db.execute("UPDATE active SET failures=0")


def status(home: Path) -> dict:
    i = runtime(home).install
    with closing(database(home)) as db:
        update_status = updates.public(db) if (home / "updates").exists() else None
        desired, observed = db.execute("SELECT desired, observed FROM controller").fetchone()
    return dict(
        read_status(home),
        name=i.name,
        volume=i.volume,
        image=i.image,
        profile=i.profile,
        desired=desired,
        last_check_unix=observed,
        updates=update_status,
    )


class Manager(Supervisor):
    def __init__(self, adapter: Docker, home: Path | None = None):
        super().__init__()
        self.adapter = adapter
        self.panel = Panel()
        self.home = home
        self.updater = updates.Updater(home) if home and (home / "updates").exists() else None
        self.boot = ""
        self.healthy_since: float | None = None
        self.next_lease = 0.0

    def tick(self, db: sqlite3.Connection) -> str:
        if self.home is None:
            return self._tick(db)
        try:
            fd = lock(self.home / "maintenance.lock")
        except BlockingIOError:
            return "maintenance"
        try:
            if self.adapter.install.profile == "mini" and not transferred(self.home):
                # Never auto-start after retirement. Still let an operator stop a running Core.
                if db.execute("SELECT desired FROM controller").fetchone()[0] != "stopped":
                    return "handover_incomplete"
            previous = self.adapter.install.key
            updates.active(db, self.adapter)
            if self.adapter.install.key != previous:
                self.boot = ""
                self.healthy_since = None
                self.next_lease = 0.0
            phase = self._tick(db)
            if self.adapter.install.profile == "mini":
                if phase in ("healthy", "degraded", "warming"):
                    self.panel.sync(db, self.home, self.adapter, phase)
            return phase
        finally:
            os.close(fd)

    def _tick(self, db: sqlite3.Connection) -> str:
        try:
            update = self.updater
            if update and updates.state(db)["phase"] in updates.BUSY:
                phase = update.check(db, self.adapter, False) or self.reconcile(db)
                update.observed(db, phase)
            else:
                phase = self.reconcile(db)
                if update:
                    phase = update.check(db, self.adapter, phase == "healthy") or phase
        except Offline:
            phase = "engine_offline"
        except Blocked as error:
            phase = str(error)
        except (KeyError, TypeError, AttributeError, IndexError):
            phase = "invalid_response"
        if phase != "healthy":
            self.healthy_since = None
        with db:
            db.execute(
                "UPDATE controller SET observed=unixepoch() "
                "WHERE observed IS NULL OR abs(unixepoch()-observed)>=15"
            )
            if db.execute("SELECT phase FROM active").fetchone()[0] != phase:
                record(db, phase)
        return phase

    def reconcile(self, db: sqlite3.Connection) -> str:
        desired, cid, revision, termination, sent = db.execute(
            "SELECT desired,cid,revision,termination,sent FROM controller"
        ).fetchone()
        build, failures = db.execute("SELECT build,failures FROM active").fetchone()
        if build != self.adapter.install.image or not cid or not ID.fullmatch(cid):
            return "invalid_installation"
        if desired not in ("running", "stopped", "restart"):
            return "invalid_installation"
        item = self.adapter.inspect(cid)
        if item is None:
            return "container_missing"
        state = item["State"]
        if db.execute("SELECT revision FROM controller").fetchone()[0] != revision:
            return "rechecking"
        if state["Status"] in ("created", "exited"):
            self.boot = ""
            if desired == "stopped" and not termination:
                return "stopped"
            if failures >= 3 and not termination and desired == "running":
                if not db.execute("SELECT ready_boot FROM controller").fetchone()[0]:
                    return "start_limit"
            # Commit intent before dispatch. Only a previously observed ready process
            # with a clean exit (including Apply & restart) earns a fresh start budget.
            with db:
                db.execute("BEGIN IMMEDIATE")
                ready = db.execute("SELECT ready_boot FROM controller").fetchone()[0]
                if not db.execute(
                    """UPDATE controller SET termination=NULL,sent=NULL,ready_boot=NULL,
                        desired=CASE WHEN desired='restart' THEN 'running' ELSE desired END
                        WHERE revision=?""",
                    (revision,),
                ).rowcount:
                    return "rechecking"
                if (
                    ready
                    and ready == state.get("StartedAt")
                    and (termination == ready or state.get("ExitCode") in (0, 143))
                ):
                    db.execute("UPDATE active SET failures=0")
                    failures = 0
                if desired == "stopped":
                    return "stopped"
                if failures >= 3:
                    return "start_limit"
                if (
                    state["Status"] == "exited"
                    and desired == "running"
                    and not termination
                    and state.get("ExitCode") not in (None, 0, 143)
                ):
                    db.execute("INSERT INTO events(phase) VALUES ('unexpected_exit')")
                record(db, "starting", start=True)
            self.adapter.start(cid)
            return "starting"
        if state["Status"] != "running":
            return "unexpected_state"
        boot = state["StartedAt"]
        if not boot:
            return "invalid_response"
        if self.boot != boot:
            self.boot, self.next_lease, self.healthy_since = boot, 0, None
        if termination == boot:
            return "stop_timeout" if time.time() - sent >= 150 else "stopping"
        if termination and desired == "restart":
            with db:
                db.execute(
                    """UPDATE controller SET desired='running',termination=NULL,sent=NULL
                              WHERE revision=?""",
                    (revision,),
                )
            return "rechecking"
        if desired in ("stopped", "restart"):
            with db:
                if not db.execute(
                    """UPDATE controller SET termination=?,sent=unixepoch()
                                     WHERE revision=?""",
                    (boot, revision),
                ).rowcount:
                    return "rechecking"
            self.adapter.terminate(cid)
            return "stopping"
        now = time.monotonic()
        if now >= self.next_lease:
            self.adapter.heartbeat(cid)
            self.next_lease = now + 15
        health = state.get("Health", {}).get("Status")
        if health != "healthy":
            return "warming" if health == "starting" else "degraded"
        if self.healthy_since is None:
            self.healthy_since = now
            with db:
                db.execute("UPDATE controller SET ready_boot=?", (boot,))
        if failures and now - self.healthy_since >= 120:
            record(db, "healthy", reset=True)
        return "healthy"


def serve(home: Path) -> None:
    fd = lock(home / "supervisor.lock")
    try:
        manager = Manager(runtime(home), home)
        signal.signal(signal.SIGINT, manager.request_stop)
        signal.signal(signal.SIGTERM, manager.request_stop)
        with closing(database(home)) as db:
            while not manager.stopping:
                phase = manager.tick(db)
                for _ in range(20 if phase == "engine_offline" else 6):
                    if manager.stopping:
                        break
                    time.sleep(0.5)
            record(db, "detached")
    finally:
        os.close(fd)
