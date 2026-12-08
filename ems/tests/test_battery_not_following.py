"""#82: a tower that stays out of the commanded mode family for 15 min → one calm notification."""
import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from ems.control.service import cluster_laggards
from ems.detectors import NotFollowingState, battery_not_following
from ems.domain import PhysicalMode
from ems.notify import PUSH_KEYS

AMS = ZoneInfo("Europe/Amsterdam")
T0 = datetime(2026, 12, 8, 22, 0, tzinfo=AMS)


def _tower(role, mode, online=True):
    return SimpleNamespace(ip=f"10.0.0.{1 if role == 'master' else 2}", role=role, mode=mode,
                           online=online)


def test_laggards_follow_the_cluster_model():
    # AUTO: every tower must be back in self-consumption.
    towers = [_tower("master", "self-consumption"), _tower("slave", "charging")]
    assert [t.role for t in cluster_laggards(PhysicalMode.AUTO, towers)] == ["slave"]
    # Real-time: only the master is judged; a slave reporting self-consumption is following.
    towers = [_tower("master", "discharging"), _tower("slave", "self-consumption")]
    assert cluster_laggards(PhysicalMode.CHARGE, towers) == []  # misread label, same family
    towers = [_tower("master", "self-consumption"), _tower("slave", "self-consumption")]
    assert [t.role for t in cluster_laggards(PhysicalMode.IDLE, towers)] == ["master"]
    assert cluster_laggards(PhysicalMode.AUTO, [_tower("slave", "charging", online=False)]) == []


def test_alerts_once_after_15_minutes_then_recovers_once():
    st = NotFollowingState()
    lag = [("slave", "charging")]
    assert battery_not_following("auto", lag, now=T0, state=st) is None
    assert battery_not_following("auto", lag, now=T0 + timedelta(minutes=14), state=st) is None
    note = battery_not_following("auto", lag, now=T0 + timedelta(minutes=15), state=st)
    assert note["key"] == "battery_not_following" and note["key"] in PUSH_KEYS
    assert "zelfverbruik" in note["body"] and "een tweede toren staat op laden" in note["body"]
    assert "22:00" in note["body"]
    assert battery_not_following("auto", lag, now=T0 + timedelta(minutes=40), state=st) is None
    back = battery_not_following("auto", [], now=T0 + timedelta(minutes=45), state=st)
    assert back["key"] == "battery_following_again" and back["key"] in PUSH_KEYS
    assert battery_not_following("auto", [], now=T0 + timedelta(minutes=50), state=st) is None


def test_short_lag_after_a_command_is_silent():
    st = NotFollowingState()
    battery_not_following("charge", [("master", "self-consumption")], now=T0, state=st)
    assert battery_not_following("charge", [], now=T0 + timedelta(minutes=5), state=st) is None
    assert st.since is None and not st.alerted


def test_unknown_read_changes_nothing_and_watch_only_ends_silently():
    st = NotFollowingState()
    lag = [("master", "self-consumption")]
    battery_not_following("idle", lag, now=T0, state=st)
    assert battery_not_following("idle", None, now=T0 + timedelta(minutes=20), state=st) is None
    assert st.since == T0  # a read gap neither ends nor fires the episode
    battery_not_following("idle", lag, now=T0 + timedelta(minutes=20), state=st)
    assert st.alerted
    # EMS stops commanding (watch-only): end silently — no "volgt weer" for a check that stopped.
    assert battery_not_following(None, [], now=T0 + timedelta(minutes=25), state=st) is None
    assert st.since is None


def test_run_detectors_sends_it(tmp_path):
    from ems.notify import Notifier
    from ems.storage.history import HistoryStore
    from ems.web.api import _run_detectors

    store = HistoryStore(str(tmp_path / "h.sqlite"))
    asyncio.run(store.init())
    notifier = Notifier(store, {})
    st = NotFollowingState(since=T0 - timedelta(minutes=20))
    asyncio.run(_run_detectors(store, notifier, T0, commanded_mode="auto",
                               laggards=[("slave", "charging")], not_following_state=st))
    rows = asyncio.run(store.notifications_between(
        "2020-01-01T00:00:00+00:00", "2100-01-01T00:00:00+00:00", limit=50))
    assert [r["key"] for r in rows] == ["battery_not_following"]


def test_commanded_signal_only_trusts_a_confirmed_current_command():
    from ems.web.api import follow_check_commanded

    def ctl(requested, confirmed, unconfirmed=False):
        return SimpleNamespace(last_requested_action=requested, last_confirmed_action=confirmed,
                               last_command_unconfirmed=unconfirmed)
    C, A = PhysicalMode.CHARGE, PhysicalMode.AUTO
    assert follow_check_commanded(ctl(C, C), dry_run=False) is C
    assert follow_check_commanded(ctl(None, A), dry_run=False) is A  # boot after shutdown restore
    assert follow_check_commanded(ctl(C, A), dry_run=False) is None  # rejected → reverted / restore
    assert follow_check_commanded(ctl(C, C, unconfirmed=True), dry_run=False) is None
    assert follow_check_commanded(ctl(C, C), dry_run=True) is None
    assert follow_check_commanded(None, dry_run=False) is None
    assert follow_check_commanded(ctl(C, None), dry_run=False) is None


def test_stale_tower_snapshot_is_not_a_live_reading():
    from datetime import UTC

    from ems.control.service import ControlContext, ControlService
    svc = ControlService.__new__(ControlService)
    svc._ctx = ControlContext()
    now = datetime(2026, 12, 8, 21, 0, tzinfo=UTC)
    towers = [_tower("master", "self-consumption")]
    svc.current_towers = lambda n: towers
    svc._ctx.tower_cache["at"] = now - timedelta(minutes=11)
    assert svc.current_towers_recent(now) is None
    svc._ctx.tower_cache["at"] = now - timedelta(minutes=1)
    assert svc.current_towers_recent(now) == towers
