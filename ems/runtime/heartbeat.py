"""Thread-safe progress heartbeat for 24/7 installs.

Control ticks and recorder cycles bump ``last_progress_mono``; a daemon thread
exits the process when progress stalls for too long so launchd can restart a
wedged uvicorn (HTTP time-outs with no new log lines).
"""
from __future__ import annotations

import logging
import os
import threading
import time
from datetime import UTC, datetime

_log = logging.getLogger("ems.runtime")

_lock = threading.Lock()
_last_progress_mono: float = time.monotonic()
_last_control_at: str | None = None
_last_recorder_at: str | None = None
_watchdog_started = False


def touch_control() -> None:
    global _last_progress_mono, _last_control_at
    with _lock:
        _last_progress_mono = time.monotonic()
        _last_control_at = datetime.now(UTC).isoformat()


def touch_recorder() -> None:
    global _last_progress_mono, _last_recorder_at
    with _lock:
        _last_progress_mono = time.monotonic()
        _last_recorder_at = datetime.now(UTC).isoformat()


def seconds_since_progress() -> float:
    with _lock:
        return time.monotonic() - _last_progress_mono


def snapshot() -> dict[str, object]:
    with _lock:
        return {
            "seconds_since_progress": round(time.monotonic() - _last_progress_mono, 1),
            "last_control_cycle_at": _last_control_at,
            "last_recorder_success_at": _last_recorder_at,
        }


def start_stall_watchdog(*, stall_seconds: float, check_interval: float = 60.0) -> None:
    """Start a daemon thread that calls ``os._exit`` when progress is stale.

    ``stall_seconds <= 0`` disables the watchdog (no thread).
    """
    global _watchdog_started
    if stall_seconds <= 0 or _watchdog_started:
        return
    _watchdog_started = True

    def _run() -> None:
        # Grace at boot: loops may not have ticked yet.
        time.sleep(min(check_interval, stall_seconds / 2))
        while True:
            time.sleep(check_interval)
            stale = seconds_since_progress()
            if stale >= stall_seconds:
                _log.critical(
                    "runtime stall: no control/recorder progress for %.0fs "
                    "(limit %.0fs); exiting for supervisor restart",
                    stale,
                    stall_seconds,
                )
                os._exit(75)

    threading.Thread(
        target=_run,
        name="ems-stall-watchdog",
        daemon=True,
    ).start()