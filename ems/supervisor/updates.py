"""One local, revision-bound update at a time. Core has no writes to this journal."""

from __future__ import annotations

import json
import random
import sqlite3
import time
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import asdict, replace
from pathlib import Path

from . import switch
from .docker import Blocked, Docker, Offline
from .releases import Release, fetch

BUSY = ("draining", "trial", "rollback", "committed", "returning")
WINDOW = 1800


def initialize(db: sqlite3.Connection) -> None:
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS updates (
            phase TEXT DEFAULT 'idle', current_key TEXT, previous TEXT,
            highest INTEGER DEFAULT 0, pinned TEXT, offered TEXT, blocked INTEGER DEFAULT 0,
            selected TEXT, planned INTEGER, revision INTEGER DEFAULT 0,
            next_check INTEGER DEFAULT 0, last_check INTEGER DEFAULT 0,
            failures INTEGER DEFAULT 0, result TEXT, new_key TEXT, worker TEXT, deadline INTEGER,
            installed INTEGER DEFAULT 0, installed_version TEXT)""")
        db.execute(
            "INSERT INTO updates(phase) SELECT 'idle' WHERE NOT EXISTS(SELECT 1 FROM updates)"
        )


def state(db: sqlite3.Connection) -> dict:
    cursor = db.execute("SELECT * FROM updates")
    return dict(zip((c[0] for c in cursor.description), cursor.fetchone(), strict=True))


def public(db: sqlite3.Connection) -> dict:
    row = state(db)
    offer = json.loads(row["offered"]) if row["offered"] else {}
    return {
        **{k: row[k] for k in ("phase", "result", "last_check", "planned", "installed_version")},
        "available": offer.get("version"),
        "sequence": offer.get("sequence"),
        "backup_available": bool(row["previous"]),
    }


def request(
    db: sqlite3.Connection,
    action: str,
    sequence: int = 0,
    at: int = 0,
    *,
    revision: int | None = None,
    ticket: str | None = None,
) -> None:
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = state(db)
        if row["phase"] in BUSY:
            raise Blocked("maintenance_in_progress")
        if revision is not None:
            current = json.loads(row["selected"] or row["offered"] or "{}")
            if (
                row["revision"] != revision
                or current.get("sequence", 0) != sequence
                or (action in ("cancel", "reschedule") and not row["selected"])
                or (
                    action == "check"
                    and (row["selected"] or int(time.time()) - row["last_check"] < 60)
                )
            ):
                raise Blocked("stale_command")
        if action == "check":
            db.execute("UPDATE updates SET next_check=0,revision=revision+1")
        elif action == "cancel":
            db.execute("""UPDATE updates SET phase='idle', selected=NULL, planned=NULL,
                        revision=revision+1, result='cancelled'""")
        elif action in ("schedule", "reschedule"):
            target = json.loads(row["offered"] or "{}")
            now = int(time.time())
            if (
                not sequence
                or target.get("sequence") != sequence
                or sequence <= row["blocked"]
                or (action == "schedule" and row["selected"])
                or (
                    action == "reschedule"
                    and (not row["selected"] or row["selected"] != row["offered"])
                )
                or not now - 60 <= (at or now) <= now + 30 * 86400
            ):
                raise Blocked("invalid_schedule")
            db.execute(
                """UPDATE updates SET selected=offered,planned=?,phase='scheduled',
                          revision=revision+1,next_check=0,result=NULL""",
                (at or now,),
            )
        else:
            raise Blocked("invalid_command")
        if ticket:
            # Commit the ack and the action together, including on supervisor restart.
            db.execute("CREATE TABLE IF NOT EXISTS panel_ack (id TEXT)")
            db.execute("DELETE FROM panel_ack")
            db.execute("INSERT INTO panel_ack VALUES (?)", (ticket,))


def failed_check(db: sqlite3.Connection, reason: str) -> None:
    attempts = state(db)["failures"]
    delay = min(60 * 2 ** min(9, attempts), 21600)
    with db:
        db.execute(
            """UPDATE updates SET next_check=unixepoch()+?, failures=failures+1,
                      result=?,offered=NULL""",
            (delay, reason),
        )


class Updater:
    def __init__(self, home: Path):
        self.home = home
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.job: Future[Release] | None = None
        self.started = 0.0
        self.revision = -1
        self.mode = ""

    def check(self, db: sqlite3.Connection, old: Docker, healthy: bool) -> str | None:
        row = state(db)
        if row["phase"] in BUSY:
            return self.advance(db, old, row)
        now = int(time.time())
        if row["planned"] and now > row["planned"] + WINDOW:
            with db:
                db.execute(
                    """UPDATE updates SET phase='idle',result='window_expired',
                           revision=revision+1,selected=NULL,planned=NULL WHERE revision=?""",
                    (row["revision"],),
                )
            return None
        if not self.job:
            if now < row["next_check"]:
                return None
            self.mode = "discover"
            if row["selected"]:
                self.mode = "stage"
                if row["phase"] == "staged" and now >= row["planned"] and healthy:
                    self.mode = "activate"
            self.revision = row["revision"]
            self.started = time.monotonic()
            self.job = self.pool.submit(
                fetch,
                self.home,
                old,
                selected=Release(**json.loads(row["selected"])) if row["selected"] else None,
                download=self.mode == "stage",
            )
            return None
        if not self.job.done():
            return None
        job, self.job = self.job, None
        if self.revision != row["revision"]:
            return None
        try:
            target = job.result()
        except Exception:
            failed_check(db, "verification_failed")
            return None
        description = asdict(target)
        if not target.notes:  # Keep pinned manifests from older Supervisors byte-compatible.
            del description["notes"]
        payload = json.dumps(description, sort_keys=True)
        if (
            now < row["last_check"]
            or target.sequence < row["highest"]
            or (target.sequence == row["highest"] and row["pinned"] and payload != row["pinned"])
        ):
            failed_check(db, "outdated_metadata")
            return None
        available = target.image != old.install.image and target.sequence > max(
            row["installed"], row["blocked"]
        )
        delay = 21600 + random.randint(0, 1200)
        with db:
            db.execute("BEGIN IMMEDIATE")
            if state(db)["revision"] != self.revision:
                return None
            db.execute(
                """UPDATE updates SET highest=?,pinned=?,offered=?,last_check=?,next_check=?,
                       failures=0, result=CASE WHEN result IN
                          ('verification_failed','outdated_metadata')
                       THEN NULL ELSE result END""",
                (target.sequence, payload, payload if available else None, now, now + delay),
            )
            if not row["selected"]:
                return None
            if payload != row["selected"] or not available:
                db.execute("""UPDATE updates SET phase='idle',result='release_changed',
                              selected=NULL,planned=NULL""")
                return None
            if self.mode == "stage":
                db.execute(
                    """UPDATE updates SET phase='staged', result=NULL,
                           next_check=min(next_check,?)""",
                    (max(now if healthy else now + 30, row["planned"]),),
                )
                return None
            desired, cid = db.execute("SELECT desired,cid FROM controller").fetchone()
            if (
                self.mode != "activate"
                or not healthy
                or desired != "running"
                or time.monotonic() - self.started > 90
                or now < row["planned"]
            ):
                db.execute("UPDATE updates SET next_check=unixepoch()+30")
                return None
            db.execute(
                """UPDATE updates SET phase='draining',new_key=?,worker=NULL,
                       deadline=unixepoch()+150,result=NULL""",
                (uuid.uuid4().hex,),
            )
        # From here on all operations must work offline. The old process can veto.
        try:
            item = old.inspect(cid)
            if (
                not item
                or item["State"]["Status"] != "running"
                or item["State"]["Health"]["Status"] != "healthy"
                or not switch.drain(old, cid)
            ):
                with db:
                    db.execute("""UPDATE updates SET phase='staged',result='busy',
                               next_check=unixepoch()+60""")
                return None
        except (Offline, Blocked, KeyError, TypeError):
            self.rollback(db, "drain_uncertain")
        return "update_draining"

    @staticmethod
    def rollback(db: sqlite3.Connection, reason: str):
        with db:
            db.execute("UPDATE updates SET phase='rollback', result=?", (reason,))

    def advance(self, db: sqlite3.Connection, old: Docker, row: dict) -> str | None:
        phase = row["phase"]
        if phase in ("committed", "returning"):
            return None
        target = Release(**json.loads(row["selected"]))
        new = switch.candidate(old, row["new_key"], target)
        cid = db.execute("SELECT cid FROM controller").fetchone()[0]
        if phase == "rollback":
            if switch.finish_trial(old, new, row["worker"]) == "running":
                return "waiting_for_trial_exit"
            if not old.inspect(cid):
                return "old_missing"
            with db:
                db.execute(
                    """UPDATE updates SET phase='returning',blocked=?,selected=NULL,
                        planned=NULL,offered=NULL""",
                    # A slow copy may be retried after a fresh check and explicit approval.
                    (row["blocked"] if row["result"] == "update_timeout" else target.sequence,),
                )
            return None
        try:
            if time.time() > row["deadline"]:
                self.rollback(db, "update_timeout")
                return "rolling_back"
            if phase == "draining":
                item = old.inspect(cid)
                if not item or item["State"]["Status"] != "exited":
                    return "update_draining"
                if item["State"]["ExitCode"] not in (0, 143):
                    raise Blocked("unclean_stop")
                # If interrupted while launching, missing trial means rollback.
                with db:
                    db.execute("UPDATE updates SET phase='trial', deadline=unixepoch()+600")
                worker = switch.create_trial(old, new, target, cid)
                with db:
                    db.execute("UPDATE updates SET worker=?", (worker,))
                new.start(worker)
                return "update_trial"
            result = switch.finish_trial(old, new, row["worker"])
            if result == "running":
                return "update_trial"
            if result != "passed":
                raise Blocked("trial_failed")
            if new.inspect(None) is not None:
                raise Blocked("candidate_conflict")
            new_id = new.create()
            prepared = new.inspect(new_id)
            original = old.inspect(cid)
            if (
                not prepared
                or prepared["State"]["Status"] != "created"
                or not original
                or original["State"]["Status"] != "exited"
            ):
                raise Blocked("handover_conflict")
        except (Blocked, Offline, KeyError, TypeError):
            self.rollback(db, "trial_failed")
            return "rolling_back"
        # Sole commit point. Reopening the journal now always selects B, including after
        # power loss before its first start. Never restore stale grants after this point.
        backup = json.dumps(
            {
                "installation": asdict(old.install),
                "cid": cid,
                "sequence": row["installed"],
                "version": row["installed_version"],
                "replaced_at": int(time.time()),
                "successor": new.install.key,
            }
        )
        with db:
            db.execute("UPDATE active SET build=?,failures=0", (target.image,))
            db.execute(
                """UPDATE controller SET cid=?,termination=NULL,sent=NULL,ready_boot=NULL""",
                (new_id,),
            )
            db.execute(
                """UPDATE updates SET current_key=?,previous=?,phase='committed',
                       installed=?,installed_version=?,offered=NULL,planned=NULL,selected=NULL""",
                (new.install.key, backup, target.sequence, target.version),
            )
        old.install = new.install
        return "update_committed"

    def observed(self, db: sqlite3.Connection, health: str) -> None:
        phase = state(db)["phase"]
        if phase not in ("committed", "returning"):
            return
        if health == "healthy":
            result = "installed" if phase == "committed" else "rolled_back"
            with db:
                db.execute("UPDATE updates SET phase='idle',result=?", (result,))
        elif health == "stopped":
            # reconcile() verified the exact container is no longer running.
            # An operator stop releases maintenance, never selects the old data or
            # marks the new build healthy. Do not unlock an active trial/rollback.
            with db:
                db.execute("""UPDATE updates SET phase='idle',result='stopped_unverified',
                              revision=revision+1 WHERE phase IN ('committed','returning')
                              AND (SELECT desired FROM controller)='stopped'""")
        elif health in ("degraded", "start_limit"):
            with db:
                db.execute("UPDATE updates SET result='recovery_required'")


def active(db: sqlite3.Connection, docker: Docker) -> Docker:
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='updates'").fetchone():
        key = state(db)["current_key"]
        if key:
            build = db.execute("SELECT build FROM active").fetchone()[0]
            docker.install = replace(docker.install, key=key, image=build)
    return docker
