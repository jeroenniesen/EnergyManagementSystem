"""Notification outbox (B-20): `Notifier.send()` always stores (dedupe-aware) via HistoryStore,
and additionally pushes to ntfy when `notify.ntfy_url`/`notify.ntfy_topic` are both configured.
No live HTTP — the ntfy client is injected, mirroring test_carbon.py's ElectricityMaps pattern."""
import asyncio

from ems.notify import Notifier
from ems.storage.history import HistoryStore


def _store(tmp_path) -> HistoryStore:
    store = HistoryStore(str(tmp_path / "ems.sqlite"))
    asyncio.run(store.init())
    return store


def test_send_with_no_ntfy_config_stores_only(tmp_path):
    store = _store(tmp_path)
    calls = {"n": 0}

    def boom(url, data, headers):
        calls["n"] += 1
        raise AssertionError("must not be called when ntfy isn't configured")

    notifier = Notifier(store, {"notify.ntfy_url": "", "notify.ntfy_topic": ""}, post=boom)
    row_id = asyncio.run(notifier.send("backup_failed", "Backup failed", "body text"))

    assert row_id is not None
    assert calls["n"] == 0
    rows = asyncio.run(store.notifications_between(
        "2020-01-01T00:00:00+00:00", "2030-01-01T00:00:00+00:00"))
    assert rows[0]["delivered"] == ["in_app"]


def test_send_posts_to_ntfy_and_records_the_channel_on_success(tmp_path):
    store = _store(tmp_path)
    captured = {}

    def fake_post(url, data, headers):
        captured["url"] = url
        captured["data"] = data
        captured["headers"] = headers

    notifier = Notifier(
        store, {"notify.ntfy_url": "https://ntfy.sh", "notify.ntfy_topic": "my-topic"},
        post=fake_post,
    )
    row_id = asyncio.run(notifier.send("backup_failed", "Backup failed", "body text"))

    assert row_id is not None
    assert captured["url"] == "https://ntfy.sh/my-topic"
    assert captured["data"] == b"body text"
    assert captured["headers"]["Title"] == "Backup failed"
    rows = asyncio.run(store.notifications_between(
        "2020-01-01T00:00:00+00:00", "2030-01-01T00:00:00+00:00"))
    assert rows[0]["delivered"] == ["in_app", "ntfy"]


def test_send_ntfy_url_trailing_slash_is_normalised(tmp_path):
    store = _store(tmp_path)
    captured = {}

    def fake_post(url, data, headers):
        captured["url"] = url

    notifier = Notifier(
        store, {"notify.ntfy_url": "https://example.com/", "notify.ntfy_topic": "t"},
        post=fake_post,
    )
    asyncio.run(notifier.send("backup_failed", "title", "body"))
    assert captured["url"] == "https://example.com/t"


def test_send_ntfy_failure_is_logged_not_raised_and_channel_absent(tmp_path):
    store = _store(tmp_path)

    def boom(url, data, headers):
        raise RuntimeError("network down")

    notifier = Notifier(
        store, {"notify.ntfy_url": "https://ntfy.sh", "notify.ntfy_topic": "t"}, post=boom,
    )
    row_id = asyncio.run(notifier.send("backup_failed", "Backup failed", "body"))  # must not raise

    assert row_id is not None
    rows = asyncio.run(store.notifications_between(
        "2020-01-01T00:00:00+00:00", "2030-01-01T00:00:00+00:00"))
    assert rows[0]["delivered"] == ["in_app"]  # ntfy absent — the push failed


def test_send_only_url_or_only_topic_configured_skips_ntfy(tmp_path):
    store = _store(tmp_path)
    calls = {"n": 0}

    def boom(url, data, headers):
        calls["n"] += 1

    notifier = Notifier(store, {"notify.ntfy_url": "https://ntfy.sh", "notify.ntfy_topic": ""},
                        post=boom)
    asyncio.run(notifier.send("backup_failed", "title", "body"))
    assert calls["n"] == 0


def test_send_deduped_by_dedupe_key_skips_both_store_and_ntfy(tmp_path):
    store = _store(tmp_path)
    calls = {"n": 0}

    def fake_post(url, data, headers):
        calls["n"] += 1

    notifier = Notifier(
        store, {"notify.ntfy_url": "https://ntfy.sh", "notify.ntfy_topic": "t"}, post=fake_post,
    )
    first = asyncio.run(notifier.send("backup_failed", "t", "b", dedupe_key="backup_failed:day1"))
    second = asyncio.run(notifier.send("backup_failed", "t", "b", dedupe_key="backup_failed:day1"))

    assert first is not None
    assert second is None
    assert calls["n"] == 1  # the deduped second call never touches ntfy either


def test_settings_are_read_live_via_callable(tmp_path):
    # A callable settings source (mirrors the app's live settings_cache) is re-read on every
    # send — a config change applies to the NEXT call without rebuilding the Notifier.
    store = _store(tmp_path)
    cfg = {"notify.ntfy_url": "", "notify.ntfy_topic": ""}
    calls = {"n": 0}

    def fake_post(url, data, headers):
        calls["n"] += 1

    notifier = Notifier(store, lambda: cfg, post=fake_post)
    asyncio.run(notifier.send("backup_failed", "t", "b1"))
    assert calls["n"] == 0

    cfg["notify.ntfy_url"] = "https://ntfy.sh"
    cfg["notify.ntfy_topic"] = "topic"
    asyncio.run(notifier.send("backup_failed", "t", "b2"))
    assert calls["n"] == 1


def test_send_store_failure_is_swallowed_not_raised(tmp_path):
    class _BoomStore:
        async def add_notification(self, *a, **kw):
            raise OSError("disk full")

    notifier = Notifier(_BoomStore(), {"notify.ntfy_url": "", "notify.ntfy_topic": ""})
    row_id = asyncio.run(notifier.send("backup_failed", "t", "b"))  # must not raise
    assert row_id is None


class _DeadStore:
    """A store whose in-app write always fails — the wedged history store B-49 alerts on."""

    async def add_notification(self, *a, **kw):
        import sqlite3
        raise sqlite3.ProgrammingError("Cannot operate on a closed database.")

    async def set_notification_delivered(self, *a, **kw):
        raise AssertionError("must not be called when there is no stored row")


def test_send_pushes_ntfy_even_when_store_write_fails_for_targeted_key():
    # B-49: the `store_unhealthy` alert exists because the store is dead — so with the targeted
    # push_even_if_store_fails flag the ntfy push STILL goes out though the in-app write failed.
    captured = {}

    def fake_post(url, data, headers):
        captured["url"] = url
        captured["data"] = data

    notifier = Notifier(
        _DeadStore(), {"notify.ntfy_url": "https://ntfy.sh", "notify.ntfy_topic": "t"},
        post=fake_post,
    )
    row_id = asyncio.run(notifier.send(
        "store_unhealthy", "title", "body", push_even_if_store_fails=True))

    assert row_id is None  # nothing was stored (no row id)
    assert captured["url"] == "https://ntfy.sh/t"  # but the push still fired
    assert captured["data"] == b"body"


def test_send_without_the_flag_does_not_push_when_store_fails():
    # Default behaviour is unchanged: a failed store write short-circuits the push too.
    calls = {"n": 0}

    def fake_post(url, data, headers):
        calls["n"] += 1

    notifier = Notifier(
        _DeadStore(), {"notify.ntfy_url": "https://ntfy.sh", "notify.ntfy_topic": "t"},
        post=fake_post,
    )
    row_id = asyncio.run(notifier.send("backup_failed", "t", "b"))  # no flag
    assert row_id is None
    assert calls["n"] == 0


def test_charge_blocked_by_cap_push_once_per_local_day(tmp_path):
    """#316: the cap-block notice pushes at most once per local day (B-37 dedupe key)."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from ems.detectors import charge_blocked_by_cap_notice

    store = _store(tmp_path)
    calls = {"n": 0}

    def fake_post(url, data, headers):
        calls["n"] += 1

    notifier = Notifier(
        store, {"notify.ntfy_url": "https://ntfy.sh", "notify.ntfy_topic": "ems"}, post=fake_post,
    )
    now = datetime(2026, 10, 14, 12, 0, tzinfo=ZoneInfo("Europe/Amsterdam"))
    note = charge_blocked_by_cap_notice(True, now=now)
    assert note is not None
    assert asyncio.run(notifier.send(**note)) is not None
    assert asyncio.run(notifier.send(**note)) is None  # same day
    later = charge_blocked_by_cap_notice(True, now=now.replace(day=15))
    assert later is not None
    assert asyncio.run(notifier.send(**later)) is not None
    assert calls["n"] == 2
    rows = asyncio.run(store.notifications_between(
        "2020-01-01T00:00:00+00:00", "2030-01-01T00:00:00+00:00"))
    assert len(rows) == 2
    assert {r["dedupe_key"] for r in rows} == {
        "charge_blocked_by_cap:2026-10-14",
        "charge_blocked_by_cap:2026-10-15",
    }


def test_info_only_notifications_stay_in_app(tmp_path):
    """#82: EMS catching up a charge or a peak-risk heads-up is stored, never pushed."""
    from ems.notify import is_push_worthy
    store = _store(tmp_path)
    calls = []
    notifier = Notifier(
        store, {"notify.ntfy_url": "https://example.com", "notify.ntfy_topic": "t"},
        post=lambda url, data, headers: calls.append(headers["Title"]))
    for key in ("plan_recovery", "peak_risk", "low_solar_tomorrow", "weekly_digest",
                "canonical_missed", "price_opportunity"):
        assert not is_push_worthy(key)
        assert asyncio.run(notifier.send(key, key, "b")) is not None  # stored in-app
    assert calls == []
    for key in ("battery_down", "p1_up", "store_unhealthy", "ev_plug_in", "appliance_tip",
                "charge_blocked_by_cap"):
        asyncio.run(notifier.send(key, key, "b"))
    assert len(calls) == 6


def test_push_keys_match_the_keys_detectors_emit():
    """A renamed detector key must not silently fall back to in-app only (review #82)."""
    from ems.detectors import _down_key, _up_key, charge_blocked_by_cap_notice
    from ems.notify import PUSH_KEYS
    for device in ("battery", "p1"):
        assert _down_key(device) in PUSH_KEYS and _up_key(device) in PUSH_KEYS
    from datetime import UTC, datetime
    notice = charge_blocked_by_cap_notice(True, now=datetime(2026, 12, 8, 3, tzinfo=UTC))
    assert notice is not None and notice["key"] in PUSH_KEYS
    assert {"ev_plug_in", "appliance_tip", "store_unhealthy", "backup_failed"} <= PUSH_KEYS
    # The evening "tomorrow is cheap" note is in-app: the morning tip pushes the same advice.
    assert "price_opportunity" not in PUSH_KEYS
