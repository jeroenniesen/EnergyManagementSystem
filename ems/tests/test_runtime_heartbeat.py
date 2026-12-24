"""Runtime stall heartbeat."""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from fastapi.testclient import TestClient

from ems.notify import is_push_worthy
from ems.runtime import heartbeat
from ems.runtime.heartbeat import seconds_since_progress, snapshot, touch_control, touch_recorder
from ems.sources.mock import MockSource
from ems.web.api import _open_control_silence, _run_control_silence_check, create_app


def setup_function() -> None:
    with heartbeat._lock:
        heartbeat._last_progress_mono = heartbeat.time.monotonic()
        heartbeat._last_control_mono = None
        heartbeat._last_control_at = None
        heartbeat._last_recorder_at = None
        heartbeat._watchdog_started = False


def test_touch_updates_snapshot() -> None:
    touch_control()
    s = snapshot()
    assert s["last_control_cycle_at"] is not None
    assert seconds_since_progress() < 1.0
    touch_recorder()
    s2 = snapshot()
    assert s2["last_recorder_success_at"] is not None


def test_health_live_includes_progress() -> None:
    with TestClient(
        create_app(MockSource(), dry_run=True, dev_mode="mock", runtime_stall_exit_seconds=0),
    ) as client:
        body = client.get("/health/live").json()
    assert body["status"] == "alive"
    assert "progress" in body
    assert "seconds_since_progress" in body["progress"]


def test_stall_watchdog_disabled_when_zero() -> None:
    heartbeat.start_stall_watchdog(stall_seconds=0.0)
    assert heartbeat._watchdog_started is False


def test_the_recorder_does_not_hide_a_silent_control_loop(monkeypatch) -> None:
    clock = [1000.0]
    monkeypatch.setattr(heartbeat.time, "monotonic", lambda: clock[0])
    touch_control()
    assert heartbeat.control_silence() is None  # no control loop on this install
    heartbeat.expect_control()
    clock[0] += 1200
    touch_recorder()
    assert seconds_since_progress() == 0
    assert heartbeat.control_silence() == 1200
    touch_control()
    assert heartbeat.control_silence() == 0


class _Exit(BaseException):
    pass


def _watch(monkeypatch, *, silent: float, allowed: bool) -> bool:
    """Run the watchdog thread body inline for a few checks; True when it exits the process."""
    clock, body = [0.0], []

    def sleep(seconds):
        clock[0] += seconds
        touch_recorder()
        if clock[0] > 5000:
            raise StopIteration

    def leave(_code):
        raise _Exit

    class _Thread:
        def __init__(self, target, **_kw):
            body.append(target)

        def start(self):
            pass

    monkeypatch.setattr(heartbeat.time, "sleep", sleep)
    monkeypatch.setattr(heartbeat.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(heartbeat.threading, "Thread", _Thread)
    monkeypatch.setattr(heartbeat.os, "_exit", leave)
    monkeypatch.setattr(heartbeat, "control_silence", lambda: silent)
    heartbeat.start_stall_watchdog(stall_seconds=900, restart_on_control_silence=lambda: allowed)
    try:
        body[0]()
    except _Exit:
        return True
    except StopIteration:
        return False
    raise AssertionError("the watchdog stopped by itself")


def test_restart_on_silent_control_only_when_switched_on(monkeypatch) -> None:
    assert _watch(monkeypatch, silent=1801, allowed=True) is True


def test_silent_control_alone_does_not_restart_by_default(monkeypatch) -> None:
    assert _watch(monkeypatch, silent=1801, allowed=False) is False


def test_restart_waits_until_well_after_the_notification(monkeypatch) -> None:
    assert _watch(monkeypatch, silent=1700, allowed=True) is False


def test_one_notification_per_silence_and_one_when_control_is_back() -> None:
    sent = []

    class _Notifier:
        async def send(self, key, title, body, **kw):
            sent.append((key, kw["dedupe_key"]))

    state = {"since": None, "restored": True}
    now = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)

    async def run():
        for silent in (None, 60, 899, 950, 1250, 30, 60):
            await _run_control_silence_check(
                silent, _Notifier(), now, state, threshold_s=900, completed=True)

    asyncio.run(run())
    assert [k for k, _ in sent] == ["watchdog_control_silent", "watchdog_control_back"]
    assert is_push_worthy(sent[0][0]) and is_push_worthy(sent[1][0])


def test_a_restart_closes_the_silence_only_after_a_finished_round() -> None:
    start = "2026-12-24T11:45+00:00"
    rows = [{"key": "watchdog_control_silent", "dedupe_key": f"watchdog_control_silent:{start}"}]
    assert _open_control_silence(rows) == start
    assert _open_control_silence(
        [*rows, {"key": "watchdog_control_back", "dedupe_key": f"watchdog_control_back:{start}"}]
    ) is None
    sent = []

    class _Notifier:
        async def send(self, key, title, body, **kw):
            sent.append(kw["dedupe_key"])

    async def run(completed):
        await _run_control_silence_check(
            20, _Notifier(), datetime(2026, 12, 24, 12, 20, tzinfo=UTC),
            {"since": start}, threshold_s=900, completed=completed)

    asyncio.run(run(False))
    assert sent == []
    asyncio.run(run(True))
    assert sent == [f"watchdog_control_back:{start}"]
