"""One owner per installation, including an unmanaged 'python -m ems.main'.

Only an inherited Unix socket carries events. No listening socket, RPC or control commands.
"""

from __future__ import annotations

import fcntl
import json
import os
import socket
import time
from pathlib import Path

PROTOCOL = 1


def lock(path: Path) -> int:
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BaseException:
        os.close(fd)
        raise
    # Close (never LOCK_UN) to release. A surviving child keeps its inherited lock.
    return fd


def claim(database: Path) -> int:
    database = database.resolve()
    database.parent.mkdir(parents=True, exist_ok=True)
    path = database.with_name(database.name + ".owner")
    inherited = os.environ.pop("EMS_OWNER_FD", None)
    if inherited is None:
        fd = lock(path)
    else:
        fd = inherited_lock(path, int(inherited))
    # Check after obtaining the writer lock so a concurrent transfer cannot race startup.
    try:
        if os.path.lexists(str(database) + ".handed-over"):
            raise RuntimeError("Core has moved to the managed container")
        return fd
    except BaseException:
        os.close(fd)
        raise


def inherited_lock(path: Path, fd: int) -> int:
    os.set_inheritable(fd, False)
    if not os.path.samestat(path.stat(follow_symlinks=False), os.fstat(fd)):
        raise RuntimeError("wrong database owner")
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return fd


class Channel:
    def __init__(self) -> None:
        self.socket: socket.socket | None = None
        raw = os.environ.pop("EMS_EVENT_FD", None)
        if raw is not None:
            self.socket = socket.socket(fileno=int(raw))
            self.socket.set_inheritable(False)
            self.socket.setblocking(False)
            self.epoch = int(os.environ.pop("EMS_BOOT_EPOCH"))

    def started(self, boot: str) -> None:
        if self.socket:
            try:
                self.socket.send(
                    json.dumps(
                        {
                            "protocol": PROTOCOL,
                            "epoch": self.epoch,
                            "boot": boot,
                        }
                    ).encode()
                )
            except OSError:
                # A dead parent is not a reason to interrupt control.
                self.socket.close()

    def status(self) -> str:
        if self.socket is None:
            if os.environ.get("EMS_CONTAINER_MANAGED") == "1":
                try:
                    age = time.time() - Path("/tmp/ems-supervisor").stat().st_mtime
                    return "managed" if 0 <= age < 45 else "detached"
                except OSError:
                    return "detached"
            return "external"
        try:
            if self.socket.recv(1, socket.MSG_PEEK):
                return "managed"
        except BlockingIOError:
            return "managed"
        except OSError:
            pass
        return "detached"


def valid_start(message: bytes, epoch: int) -> bool:
    try:
        data = json.loads(message)
    except (ValueError, UnicodeError):
        return False
    return (
        isinstance(data, dict)
        and data.get("protocol") == PROTOCOL
        and data.get("epoch") == epoch
        and isinstance(data.get("boot"), str)
        and len(data["boot"]) == 32
    )
