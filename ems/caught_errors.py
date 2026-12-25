"""Count the errors the code catches and carries on from.

EMS keeps running when a price read, a store write or a card fails, and most of those handlers log
at debug level. That is right for the owner's log and wrong for finding a part that fails all day.
So every logger under `ems` notes the exception being handled at the moment of a log call, also
when that level is switched off. The totals show on Manage > System and in /api/diagnostics.

Only the logger's name, the exception's type and the time are kept: messages can hold addresses or
tokens. A handler that does not log at all is not counted.
"""
from __future__ import annotations

import logging
import sys
import threading
from datetime import UTC, datetime

_MARK = "_ems_counted"


class CaughtErrors:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._parts: dict[str, dict] = {}
        self._since = datetime.now(UTC)

    def note(self, part: str, error: BaseException) -> None:
        with self._lock:
            if getattr(error, _MARK, False):  # logged twice on its way up, still one error
                return
            try:
                setattr(error, _MARK, True)
            except AttributeError:
                pass
            row = self._parts.setdefault(part, {"count": 0})
            row["count"] += 1
            row["last_type"] = type(error).__name__
            row["last_at"] = datetime.now(UTC).isoformat()

    def snapshot(self) -> dict:
        """Counts since the start of this process, the busiest part first."""
        with self._lock:
            parts = [{"part": name, **row} for name, row in self._parts.items()]
        parts.sort(key=lambda p: (-p["count"], p["part"]))
        return {"since": self._since.isoformat(), "total": sum(p["count"] for p in parts),
                "parts": parts}

    def reset(self) -> None:
        with self._lock:
            self._parts.clear()
            self._since = datetime.now(UTC)


CAUGHT_ERRORS = CaughtErrors()


class CountingLogger(logging.Logger):
    """A logger that notes the exception being handled whenever it is asked to log."""

    def isEnabledFor(self, level: int) -> bool:  # noqa: N802 - the name logging calls
        error = sys.exc_info()[1]
        if error is not None and (self.name == "ems" or self.name.startswith("ems.")):
            CAUGHT_ERRORS.note(self.name, error)
        return super().isEnabledFor(level)


def install() -> None:
    """Use the counting logger for loggers made from now on. `ems/__init__.py` calls this before
    any module of the package creates its own."""
    if not issubclass(logging.getLoggerClass(), CountingLogger):
        logging.setLoggerClass(CountingLogger)
