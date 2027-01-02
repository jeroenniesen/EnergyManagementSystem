"""Local tmpfs mailbox, shared only by the managed Core and its fixed unprivileged helper."""

from __future__ import annotations

import fcntl
import json
import os
import sys
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

FOLDER = Path("/tmp/ems-panel")


@contextmanager
def locked():
    FOLDER.mkdir(mode=0o700, exist_ok=True)
    with (FOLDER / "lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def _write(name: str, blob: bytes) -> None:
    with tempfile.NamedTemporaryFile(dir=FOLDER, delete=False) as temp:
        temp.write(blob)
    os.replace(temp.name, FOLDER / name)


def read(name="state") -> dict:
    try:
        return json.loads((FOLDER / name).read_bytes())
    except FileNotFoundError:
        return {}


def pending(state: dict) -> dict:
    try:
        item = read("pending")
        if not isinstance(item, dict) or type(item.get("sent")) is not int or not item.get("id"):
            return {}
    except (OSError, ValueError, RecursionError):
        return {}
    receipt = state.get("receipt")
    if receipt is not None and not isinstance(receipt, dict):
        return {}
    if 0 <= time.time() - item["sent"] <= 30 and (receipt or {}).get("id") != item["id"]:
        return item
    return {}


def submit(action: str, sequence: int, revision: int, at: int) -> str:
    with locked():
        data = read()
        if (
            not data
            or not 0 <= time.monotonic() - data["received"] <= 20
            or abs(time.time() - data["observed"]) > 25
            or pending(data)
            or data["revision"] != revision
            or not data["enabled"]
            or not data["trusted"]
        ):
            raise ValueError("unavailable")
        ticket = uuid.uuid4().hex
        _write(
            "pending",
            json.dumps(
                dict(
                    id=ticket,
                    action=action,
                    sequence=sequence,
                    revision=revision,
                    at=at,
                    sent=int(time.time()),
                )
            ).encode(),
        )
        return ticket


def deliver(blob: bytes) -> bytes:
    with locked():
        data = json.loads(blob)
        data["received"] = time.monotonic()
        _write("state", json.dumps(data).encode())
        item = pending(data)
        return json.dumps(item).encode() if item else b""


if __name__ == "__main__":
    sys.stdout.buffer.write(deliver(sys.argv[1].encode()))
