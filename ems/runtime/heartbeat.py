"""Thread-safe progress heartbeat for 24/7 installs.

Control ticks and recorder cycles bump ``last_progress_mono``; a daemon thread
exits the process when progress stalls for too long so launchd can restart a
wedged uvicorn (HTTP time-outs with no new log lines).

Control also has a clock of its own. The recorder keeps the shared one going, so
a control loop that hangs on its own (a device call that never returns) would
otherwise go unnoticed while the battery is no longer steered.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime

_log = logging.getLogger("ems.runtime")

_lock = threading.Lock()
_last_progress_mono: float = time.monotonic()
# None until a control loop is started: an install without one is not silent.
_last_control_mono: float | None = None
_control_completed = False  # a round finished since the control loop started
_last_control_at: str | None = None
_last_recorder_at: str | None = None
_watchdog_started = False


def expect_control() -> None:
    """A control loop starts now: count its silence from this moment."""
    global _last_control_mono, _control_completed
    with _lock:
        _last_control_mono = time.monotonic()
        _control_completed = False


def control_silence() -> float | None:
    """Seconds since the last completed control cycle; None when no control loop runs."""
    with _lock:
        return None if _last_control_mono is None else time.monotonic() - _last_control_mono


def control_completed() -> bool:
    """Whether a control round finished since the loop started: right after a start, a short silence
    is not yet proof that control works."""
    with _lock:
        return _control_completed


def touch_control() -> None:
    global _last_progress_mono, _last_control_at, _last_control_mono, _control_completed
    with _lock:
        _last_progress_mono = time.monotonic()
        if _last_control_mono is not None:
            _last_control_mono = _last_progress_mono
            _control_completed = True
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


def start_stall_watchdog(
    *, stall_seconds: float, check_interval: float = 60.0,
    restart_on_control_silence: Callable[[], bool] = lambda: False,
) -> None:
    """Start a daemon thread that calls ``os._exit`` when progress is stale.

    ``restart_on_control_silence`` (read on every check, a user setting) also exits when only
    control is silent, after twice ``stall_seconds``: the notification comes first.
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
            silent = control_silence()
            if silent is not None and silent >= 2 * stall_seconds and restart_on_control_silence():
                _log.critical(
                    "control loop silent for %.0fs while the recorder runs; "
                    "exiting for supervisor restart", silent)
                os._exit(75)

    threading.Thread(
        target=_run,
        name="ems-stall-watchdog",
        daemon=True,
    ).start()
