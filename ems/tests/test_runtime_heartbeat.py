"""Runtime stall heartbeat."""
from __future__ import annotations

from fastapi.testclient import TestClient

from ems.runtime import heartbeat
from ems.runtime.heartbeat import seconds_since_progress, snapshot, touch_control, touch_recorder
from ems.sources.mock import MockSource
from ems.web.api import create_app


def setup_function() -> None:
    with heartbeat._lock:
        heartbeat._last_progress_mono = heartbeat.time.monotonic()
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