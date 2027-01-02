"""Small, host-owned update interface. No host paths, privileged API or commands in Core."""

from __future__ import annotations

import json
import re
import sqlite3
import time
from pathlib import Path

from . import updates
from .docker import ID, Blocked, Docker, Offline

INTERVAL = 6
TTL = 30


def acknowledged(db: sqlite3.Connection) -> dict | None:
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='panel_ack'").fetchone():
        if row := db.execute("SELECT id FROM panel_ack").fetchone():
            return {"id": row[0], "accepted": True}
    return None


def snapshot(db: sqlite3.Connection, home: Path) -> dict:
    row = updates.state(db)
    target = json.loads(row["selected"] or row["offered"] or "{}")
    previous = json.loads(row["previous"] or "{}")
    events = db.execute("SELECT at,phase FROM events ORDER BY rowid DESC LIMIT 10").fetchall()
    return {
        "observed": int(time.time()),
        "receipt": acknowledged(db),
        "health": "healthy",
        "trusted": (home / "updates/trust.json").is_file(),
        "enabled": (home / "updates/app-approval").is_file(),
        "phase": row["phase"],
        "result": row["result"],
        "checked": row["last_check"],
        "planned": row["planned"],
        "revision": row["revision"],
        "available": target.get("version"),
        # 64-bit sequences must round-trip losslessly through JavaScript.
        "sequence": str(target.get("sequence", 0)),
        "notes": target.get("notes", ""),
        "backup": previous.get("replaced_at"),
        "events": [{"at": at, "code": phase} for at, phase in events],
    }


def exchange(adapter: Docker, cid: str, data: dict) -> bytes:
    """Fixed helper, one bounded raw-stream frame. No interpolation into a shell."""
    task = adapter.engine.request(
        "POST",
        f"/containers/{cid}/exec",
        {
            "Cmd": [
                "/app/.venv/bin/python",
                "-I",
                "-B",
                "/app/ems/runtime/panel_mail.py",
                json.dumps(data, ensure_ascii=True, separators=(",", ":")),
            ],
            "User": "65532:65532",
            "AttachStdout": True,
        },
    )["Id"]
    if not ID.fullmatch(task):
        raise Blocked("invalid_identity")
    return adapter.engine.request(
        "POST", f"/exec/{task}/start", {"Detach": False, "Tty": False}, panel_output=True
    )


def accept(db: sqlite3.Connection, home: Path, raw: bytes) -> dict | None:
    if not raw:
        return None
    proposal = json.loads(raw)
    if not isinstance(proposal, dict) or not re.fullmatch(
        "[a-f0-9]{32}", str(proposal.get("id", ""))
    ):
        return None
    receipt = {"id": proposal["id"], "accepted": False}
    now = int(time.time())
    if (
        set(proposal) != {"id", "action", "sequence", "revision", "at", "sent"}
        or proposal["action"] not in ("schedule", "reschedule", "cancel", "check")
        or any(type(proposal[k]) is not int for k in ("at", "revision", "sent", "sequence"))
        or not 0 <= now - proposal["sent"] <= TTL
        or not (home / "updates/trust.json").is_file()
        or not (home / "updates/app-approval").is_file()
    ):
        return receipt
    try:
        updates.request(
            db,
            proposal["action"],
            proposal["sequence"],
            proposal["at"],
            revision=proposal["revision"],
            ticket=proposal["id"],
        )
        receipt["accepted"] = True
    except Blocked:
        pass
    return receipt


class Panel:
    def __init__(self):
        self.next_sync = 0.0
        self.receipt = None

    def sync(self, db: sqlite3.Connection, home: Path, adapter: Docker, health: str) -> None:
        now = time.monotonic()
        if now < self.next_sync:
            return
        self.next_sync = now + INTERVAL
        try:
            cid, desired = db.execute("SELECT cid,desired FROM controller").fetchone()
            if desired != "running" or not cid or not ID.fullmatch(cid):
                return
            data = snapshot(db, home)
            data["receipt"] = self.receipt or data["receipt"]
            data["health"] = health
            if health != "healthy":
                data["enabled"] = False
            raw = exchange(adapter, cid, data)
            if raw and health == "healthy":
                receipt = accept(db, home, raw)
                if receipt:
                    self.receipt = receipt
                    self.next_sync = 0
        except (
            Blocked,
            Offline,
            ValueError,
            TypeError,
            KeyError,
            sqlite3.Error,
            RecursionError,
            OSError,
        ):
            # The normal controller must keep running if a Core has no compatible helper.
            return
