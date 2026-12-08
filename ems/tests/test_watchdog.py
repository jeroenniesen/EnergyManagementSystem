"""External watchdog (#478): detection state machine, probing, delivery, ledger and EMS import.
No network, no launchd: probes and sinks are injected, the clock is explicit."""
from __future__ import annotations

import asyncio
import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

from ems.watchdog import (
    OK,
    STALLED,
    UNREACHABLE,
    NtfySink,
    Probe,
    WatchdogConfig,
    WatchdogState,
    import_outages,
    probe,
    read_outages,
    read_settings,
    run_once,
    step,
)

T0 = datetime(2026, 11, 22, 10, 0, tzinfo=UTC)
CFG = WatchdogConfig()


def _run(state: WatchdogState, kinds: list[str], *, start=T0, every=timedelta(minutes=1),
         boot="b1"):
    events = []
    t = start
    for k in kinds:
        state, ev = step(state, Probe(k, boot_id=boot if k != UNREACHABLE else None), t, CFG)
        events += ev
        t += every
    return state, events, t


# ---- state machine ---------------------------------------------------------------------------

def test_healthy_probes_stay_quiet():
    state, events, _ = _run(WatchdogState(), [OK] * 30)
    assert state.status == "up"
    assert events == []


def test_one_alert_after_fifteen_minutes_then_silence():
    state, events, _ = _run(WatchdogState(), [OK] + [UNREACHABLE] * 40)
    downs = [e for e in events if e.kind == "down"]
    assert len(downs) == 1, "exactly one alert per outage, never a repeat every minute"
    assert downs[0].title == "EMS draait niet"
    assert "reageert niet" in downs[0].body
    assert state.status == "down" and state.alerted


def test_short_blip_never_alerts_but_is_ledgered():
    # A normal restart: down for 3 minutes, then back.
    state, events, _ = _run(WatchdogState(), [OK, UNREACHABLE, UNREACHABLE, UNREACHABLE, OK])
    assert [e.kind for e in events] == ["blip"]
    assert events[0].outage["alerted"] is False
    assert state.status == "up"


def test_recovery_after_an_alert_sends_one_back_up_message_with_duration():
    state, events, _ = _run(WatchdogState(), [OK] + [UNREACHABLE] * 20 + [OK, OK])
    kinds = [e.kind for e in events]
    assert kinds == ["down", "recovered"]
    rec = events[1]
    assert rec.title == "EMS draait weer"
    assert "20 min" in rec.body
    assert rec.outage["kind"] == UNREACHABLE and rec.outage["alerted"] is True


def test_stalled_process_counts_as_down_with_its_own_cause():
    state, events, _ = _run(WatchdogState(), [STALLED] * 16)
    assert [e.kind for e in events] == ["down"]
    assert "meet en stuurt niet meer" in events[0].body


def test_restart_loop_alerts_once_per_window_even_while_up():
    state = WatchdogState()
    events = []
    t = T0
    for i in range(8):  # a new boot id every 5 minutes, every probe answers OK
        state, ev = step(state, Probe(OK, boot_id=f"b{i}"), t, CFG)
        events += ev
        t += timedelta(minutes=5)
    loops = [e for e in events if e.kind == "restart_loop"]
    assert len(loops) == 1
    assert loops[0].title == "EMS hapert steeds"


def test_wedge_after_every_start_loop_is_caught():
    # The Nov 2026 failure in a loop: ~10 min OK, ~5 min stalled, a short gap, new boot id.
    # No single outage reaches 15 min and restarts stay below the restart count.
    state, events, t = WatchdogState(), [], T0
    for cycle in range(5):
        boot = f"b{cycle}"
        for k in [OK] * 10 + [STALLED] * 5 + [UNREACHABLE]:
            state, ev = step(state, Probe(k, boot_id=boot if k != UNREACHABLE else None), t, CFG)
            events += ev
            t += timedelta(minutes=1)
    assert not [e for e in events if e.kind == "down"]
    flaps = [e for e in events if e.kind == "restart_loop"]
    assert len(flaps) >= 1, "a recurring wedge must not stay silent"
    assert len(flaps) <= 2, "at most one per hour"


def test_one_long_outage_never_also_reports_flapping():
    state, events, _ = _run(WatchdogState(), [OK] + [UNREACHABLE] * 40 + [OK] * 30)
    assert [e.kind for e in events] == ["down", "recovered"]


def test_sleep_gap_is_not_counted_as_downtime():
    state, _, t = _run(WatchdogState(), [OK, UNREACHABLE, UNREACHABLE])
    # The Mac sleeps 8 hours; the first probe after wake still fails.
    state, ev = step(state, Probe(UNREACHABLE), t + timedelta(hours=8), CFG)
    assert ev == [], "unobserved sleep must not trigger an immediate alert"
    assert state.down_since == (t + timedelta(hours=8)).isoformat()


def test_unalerted_outage_recovering_after_a_sleep_gap_only_counts_the_observed_part():
    state, _, t = _run(WatchdogState(), [OK, UNREACHABLE, UNREACHABLE, UNREACHABLE])
    last_probe = t - timedelta(minutes=1)
    state, ev = step(state, Probe(OK, boot_id="b1"), t + timedelta(hours=8), CFG)
    assert [e.kind for e in ev] == ["blip"]
    assert ev[0].outage["end"] == last_probe.isoformat(), "8 h of sleep is not an outage"


def test_unsavable_state_alerts_hourly_instead_of_staying_silent(tmp_path: Path, monkeypatch):
    import ems.watchdog as wd

    def boom(*a, **k):
        raise OSError("No space left on device")

    monkeypatch.setattr(wd, "save_state", boom)
    sink = _Sink()
    t = T0  # 10:00 — on the hour
    _tick(tmp_path, [sink], t, alive=False)
    _tick(tmp_path, [sink], t + timedelta(minutes=1), alive=False)
    assert [e.kind for e in sink.sent] == ["state_unsaved"]
    assert "schijf vol" in sink.sent[0].body


def test_probe_host_follows_a_specific_bind(monkeypatch):
    from ems.watchdog import _probe_host

    monkeypatch.delenv("EMS_WEB_BIND", raising=False)
    assert _probe_host("0.0.0.0") == "127.0.0.1"
    assert _probe_host("127.0.0.1") == "127.0.0.1"
    assert _probe_host("192.168.1.10") == "192.168.1.10"
    assert _probe_host("::") == "127.0.0.1"


def test_alert_copy_does_not_promise_a_safe_battery():
    _, events, _ = _run(WatchdogState(), [OK] + [UNREACHABLE] * 16)
    body = events[0].body
    assert "veilig" not in body
    assert "laatst instelde" in body and "Indevolt-app" in body


def test_first_boot_id_is_not_a_restart():
    state, ev = step(WatchdogState(), Probe(OK, boot_id="first"), T0, CFG)
    assert state.restarts == [] and ev == []


# ---- probing ---------------------------------------------------------------------------------

def test_probe_classifies_answers():
    live = {"status": "alive", "boot_id": "x", "progress": {"seconds_since_progress": 12.0}}
    assert probe(CFG, get=lambda u, t: live).kind == OK
    stalled = {**live, "progress": {"seconds_since_progress": 900.0}}
    assert probe(CFG, get=lambda u, t: stalled).kind == STALLED

    def boom(u, t):
        raise ConnectionRefusedError("nope")

    p = probe(CFG, get=boom)
    assert p.kind == UNREACHABLE and "ConnectionRefusedError" in p.detail


# ---- files + delivery ------------------------------------------------------------------------

class _Sink:
    name = "fake"

    def __init__(self, fail=False):
        self.sent, self.fail = [], fail

    def send(self, event):
        if self.fail:
            raise RuntimeError("sink down")
        self.sent.append(event)


def _tick(tmp: Path, sinks, t: datetime, alive: bool):
    def get(url, timeout):
        if not alive:
            raise TimeoutError("timeout")
        return {"boot_id": "b1", "progress": {"seconds_since_progress": 5}}

    return run_once(tmp, CFG, sinks, now=t, get=get)


def test_run_once_persists_state_ledgers_outage_and_survives_a_broken_sink(tmp_path: Path):
    good, bad = _Sink(), _Sink(fail=True)
    t = T0
    _tick(tmp_path, [bad, good], t, alive=True)
    for _ in range(20):
        t += timedelta(minutes=1)
        _tick(tmp_path, [bad, good], t, alive=False)
    t += timedelta(minutes=1)
    _tick(tmp_path, [bad, good], t, alive=True)
    assert [e.kind for e in good.sent] == ["down", "recovered"]
    ledger = read_outages(tmp_path)
    assert len(ledger) == 1 and ledger[0]["alerted"] is True
    assert json.loads((tmp_path / "watchdog_state.json").read_text())["status"] == "up"


def test_state_is_saved_before_sending_so_a_crash_in_a_sink_never_repeats_the_alert(tmp_path):
    class Crash:
        name = "crash"

        def send(self, event):
            raise SystemExit("sink killed the process")  # not an Exception: escapes run_once

    t = T0
    _tick(tmp_path, [], t, alive=True)
    for _ in range(15):
        t += timedelta(minutes=1)
        _tick(tmp_path, [], t, alive=False)
    t += timedelta(minutes=1)
    try:
        _tick(tmp_path, [Crash()], t, alive=False)  # the alert tick dies while sending
    except SystemExit:
        pass
    good = _Sink()
    t += timedelta(minutes=1)
    _tick(tmp_path, [good], t, alive=False)
    assert good.sent == [], "alerted was persisted before sending — no repeat next tick"


def test_corrupt_state_or_torn_ledger_line_is_tolerated(tmp_path: Path):
    (tmp_path / "watchdog_state.json").write_text("{not json")
    (tmp_path / "outages.jsonl").write_text(
        json.dumps({"start": "2026-11-22T10:00:00+00:00", "end": "2026-11-22T12:00:00+00:00"})
        + "\n{\"start\": \"2026-11-2")
    assert _tick(tmp_path, [], T0, alive=True) == []
    assert len(read_outages(tmp_path)) == 1


def _settings_db(tmp: Path, values: dict) -> str:
    db = tmp / "ems.sqlite"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT, updated_at TEXT)")
    for k, v in values.items():
        conn.execute("INSERT INTO settings VALUES (?, ?, '')", (k, json.dumps(v)))
    conn.commit()
    conn.close()
    return str(db)


def test_ntfy_sink_reads_settings_read_only_and_posts(tmp_path: Path, monkeypatch):
    import ipaddress

    import ems.url_safety as us

    # No DNS in tests: pretend ntfy.sh resolves to a public address.
    public = [ipaddress.ip_address("93.184.216.34")]
    monkeypatch.setattr(us, "resolve_host_ips", lambda host: public)
    db = _settings_db(tmp_path, {"notify.ntfy_url": "https://ntfy.sh", "notify.ntfy_topic": "t"})
    posted = []
    sink = NtfySink(db, post=lambda url, data, headers: posted.append((url, data, headers)))
    from ems.watchdog import Event

    sink.send(Event(kind="down", key="k", title="EMS draait niet", body="b"))
    assert posted and posted[0][0].endswith("/t") and posted[0][2]["Title"] == "EMS draait niet"


def test_ntfy_sink_is_silent_without_config_and_settings_read_never_writes(tmp_path: Path):
    db = _settings_db(tmp_path, {})
    posted = []
    from ems.watchdog import Event

    NtfySink(db, post=lambda *a: posted.append(a)).send(Event("down", "k", "t", "b"))
    assert posted == []
    assert read_settings(str(tmp_path / "missing.sqlite"), ["x"]) == {}


def test_read_settings_on_a_live_wal_db_never_blocks_the_writer(tmp_path: Path):
    db = _settings_db(tmp_path, {"notify.ntfy_topic": "t"})
    writer = sqlite3.connect(db, timeout=0.1)
    writer.execute("PRAGMA journal_mode=WAL")
    writer.execute("BEGIN IMMEDIATE")  # EMS holds the write lock …
    writer.execute("UPDATE settings SET value = '\"u\"' WHERE key = 'notify.ntfy_topic'")
    assert read_settings(db, ["notify.ntfy_topic"]) == {"notify.ntfy_topic": "t"}  # … reads go on
    writer.commit()  # … and the writer still commits: the watchdog took no lock
    assert read_settings(db, ["notify.ntfy_topic"]) == {"notify.ntfy_topic": "u"}
    writer.close()


# ---- EMS import ------------------------------------------------------------------------------

class _Store:
    def __init__(self):
        self.rows: dict[str, tuple] = {}

    async def add_notification(self, ts, key, title, body, *, confidence=None, dedupe_key=None):
        if dedupe_key in self.rows:
            return None
        self.rows[dedupe_key] = (key, title, body)
        return len(self.rows)


def test_import_outages_once_per_outage_and_skips_blips(tmp_path: Path):
    lines = [
        {"start": "2026-11-22T21:00:00+00:00", "end": "2026-11-26T08:00:00+00:00",
         "kind": "unreachable", "alerted": True},
        {"start": "2026-11-27T10:00:00+00:00", "end": "2026-11-27T10:03:00+00:00",
         "kind": "unreachable", "alerted": False},
    ]
    (tmp_path / "outages.jsonl").write_text("".join(json.dumps(r) + "\n" for r in lines))
    store = _Store()
    now = datetime(2026, 12, 1, tzinfo=UTC)
    assert asyncio.run(import_outages(store, tmp_path, now=now)) == 1
    assert asyncio.run(import_outages(store, tmp_path, now=now)) == 0, "cursor: not twice"
    key, title, body = next(iter(store.rows.values()))
    assert key == "ems_outage" and title == "EMS draaide niet"
    assert "3,5 dagen" in body and "veilig" not in body


def test_import_never_returns_after_retention_purges_the_notification(tmp_path: Path):
    row = {"start": "2026-11-22T21:00:00+00:00", "end": "2026-11-26T08:00:00+00:00"}
    (tmp_path / "outages.jsonl").write_text(json.dumps(row) + "\n")
    now = datetime(2026, 12, 1, tzinfo=UTC)
    first = _Store()
    assert asyncio.run(import_outages(first, tmp_path, now=now)) == 1
    purged = _Store()  # the notifications table after retention: the row is gone
    assert asyncio.run(import_outages(purged, tmp_path, now=now)) == 0
    assert purged.rows == {}
    # And a ledger row older than the import window is never imported at all.
    late = datetime(2027, 3, 1, tzinfo=UTC)
    (tmp_path / "imported.json").unlink()
    assert asyncio.run(import_outages(_Store(), tmp_path, now=late)) == 0


# ---- Sonnet review follow-ups ------------------------------------------------------------------

def test_a_failing_sink_never_logs_the_ntfy_url(tmp_path: Path, caplog):
    class Leaky:
        name = "ntfy"

        def send(self, event):
            raise RuntimeError("Client error '403' for url 'https://ntfy.sh/secret-topic'")

    t = T0
    _tick(tmp_path, [], t, alive=True)
    for _ in range(16):
        t += timedelta(minutes=1)
        _tick(tmp_path, [Leaky()], t, alive=False)
    assert "secret-topic" not in caplog.text
    assert "RuntimeError" in caplog.text


def test_in_app_copy_names_a_wedge_as_such(tmp_path: Path):
    row = {"start": "2026-11-22T21:00:00+00:00", "end": "2026-11-22T23:00:00+00:00",
           "kind": STALLED}
    (tmp_path / "outages.jsonl").write_text(json.dumps(row) + "\n")
    store = _Store()
    asyncio.run(import_outages(store, tmp_path, now=datetime(2026, 11, 23, tzinfo=UTC)))
    _, title, body = next(iter(store.rows.values()))
    assert title == "EMS liep vast" and "liep EMS vast" in body


def test_broken_config_keeps_watching_with_defaults(tmp_path: Path, monkeypatch):
    import ems.watchdog as wd

    seen = {}
    monkeypatch.setattr(wd, "run_once",
                        lambda data_dir, cfg, sinks, tz=None: seen.update(url=cfg.url))
    assert wd.main(["--once", "--config", str(tmp_path / "missing.yaml")]) == 0
    assert seen["url"] == "http://127.0.0.1:8080/health/live"
