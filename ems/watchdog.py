"""External watchdog (#478): notice when EMS itself is down, wedged or restart-looping.

The in-process heartbeat (`ems/runtime/heartbeat.py`, #431) exits a wedged process so launchd can
restart it — but it cannot report anything when the process is dead, never comes back, or keeps
dying. In Nov 2026 EMS recorded nothing for 5+ days and nobody noticed. This module is the
observer OUTSIDE the EMS process:

* launchd (StartInterval) runs ``python -m ems.watchdog --once`` every minute — a fresh, short-lived
  process each time, so the watchdog itself cannot wedge;
* each run probes the public ``/health/live`` (no auth: status, boot id and progress age only);
* state lives in its OWN JSON file next to the database (never the EMS SQLite — a second writer
  there could cost EMS a ``database is locked``, see #311);
* after ``alert_after`` of continuous trouble it sends ONE alert, and ONE "back up" message on
  recovery; finished outages are appended to ``outages.jsonl`` which EMS imports as an in-app
  notification once it runs again (`import_outages`).

Alert delivery goes through `AlertSink`: the log, ntfy, and APNs push to the EMS iOS app (#483),
side by side, without touching the detection logic.

Fail-safe: a run never raises; a broken sink, unreadable settings or a corrupt state file are
logged and the run carries on. The watchdog never talks to the battery.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sqlite3
import sys
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Protocol

_log = logging.getLogger("ems.watchdog")

STATE_FILE = "watchdog_state.json"
OUTAGES_FILE = "outages.jsonl"
IMPORTED_FILE = "imported.json"  # EMS-side cursor: outage starts already turned into in-app items

# Probe outcomes.
OK = "ok"
STALLED = "stalled"  # HTTP answers, but control/recorder made no progress for too long
UNREACHABLE = "unreachable"  # no answer at all (process dead, crash-looping, port closed)


@dataclass(frozen=True)
class WatchdogConfig:
    url: str = "http://127.0.0.1:8080/health/live"
    timeout_s: float = 10.0
    # Progress older than this counts as "stalled" (the in-process watchdog exits at 900 s).
    stall_after_s: float = 600.0
    # Continuous trouble needed before an alert (a normal restart takes well under a minute).
    alert_after: timedelta = timedelta(minutes=15)
    # Flapping (alerted even when no single outage reaches `alert_after`): within `flap_window`,
    # either this many NEW boot ids, or this many unhealthy probes in total. The second catches a
    # process that wedges shortly after every start (≈10 min ok, ≈5 min stalled, restart, repeat —
    # the Nov 2026 failure in a loop), which never stays down 15 min in one piece.
    restart_alert_count: int = 4
    unhealthy_alert_count: int = 15
    flap_window: timedelta = timedelta(minutes=60)
    # A gap between probes longer than this (Mac asleep, watchdog unloaded) is not observed
    # downtime: the outage timer restarts at the next probe instead of counting the gap.
    max_probe_gap: timedelta = timedelta(minutes=5)


@dataclass(frozen=True)
class Probe:
    kind: str
    boot_id: str | None = None
    seconds_since_progress: float | None = None
    detail: str = ""


@dataclass
class WatchdogState:
    status: str = "up"  # "up" | "down"
    down_since: str | None = None
    down_kind: str | None = None
    alerted: bool = False
    last_boot_id: str | None = None
    restarts: list[str] = field(default_factory=list)  # ISO times a NEW boot id was first seen
    unhealthy: list[str] = field(default_factory=list)  # ISO times of non-OK probes (flap window)
    restart_alerted_at: str | None = None  # last flapping alert (name kept for state-file compat)
    last_probe_at: str | None = None

    @classmethod
    def from_dict(cls, raw: dict) -> WatchdogState:
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in raw.items() if k in known})


@dataclass(frozen=True)
class Event:
    """Something worth telling the resident. `key` is stable per occurrence (dedupe)."""

    kind: str  # "down" | "recovered" | "restart_loop"
    key: str
    title: str
    body: str
    outage: dict | None = None  # recovered: {start, end, kind, alerted} for the ledger


def _iso(t: datetime) -> str:
    return t.astimezone(UTC).isoformat()


def _parse(s: str) -> datetime:
    return datetime.fromisoformat(s)


def _duration_nl(d: timedelta) -> str:
    minutes = max(1, int(round(d.total_seconds() / 60)))
    if minutes < 90:
        return f"{minutes} min"
    hours = d.total_seconds() / 3600
    if hours < 48:
        return f"{hours:.1f} uur".replace(".", ",")
    return f"{hours / 24:.1f} dagen".replace(".", ",")


def _local(t: datetime, tz) -> str:
    return t.astimezone(tz).strftime("%d-%m %H:%M")


_CHECK_NL = {"ok": "EMS reageerde", "down": "EMS reageerde niet goed"}

_CAUSE_NL = {
    UNREACHABLE: "reageert niet (proces gestopt of start steeds opnieuw)",
    STALLED: "reageert wel, maar meet en stuurt niet meer",
}

# Honest about the battery: a dead/wedged EMS issues no further commands, and a hard exit skips the
# graceful AUTO restore — the pack keeps the mode EMS last set (docs/failure-modes.md). So say that,
# and tell the resident what to check, instead of promising a safe fallback.
_BATTERY_NL = (
    "EMS stuurt de batterij nu niet: ze blijft in de stand die EMS het laatst instelde. "
    "Was ze aan het laden of ontladen, kijk dan even in de Indevolt-app."
)


def _help_nl() -> str:
    if sys.platform == "darwin":
        restart = "launchctl kickstart -k gui/$(id -u)/com.jeroenniesen.ems"
        logs = "ems/data/server.log en ems/data/server-crash.log"
    else:
        restart = "systemctl --user restart smart-energy-manager.service"
        logs = "ems/data/server.log en journalctl --user -u smart-energy-manager"
    return f"{_BATTERY_NL} Logs: {logs}. Herstarten: {restart}"


def step(
    state: WatchdogState, probe: Probe, now: datetime, cfg: WatchdogConfig, *, tz=UTC,
) -> tuple[WatchdogState, list[Event]]:
    """Pure state transition for one probe. Returns the new state and the events to deliver."""
    prev_probe = _parse(state.last_probe_at) if state.last_probe_at else None
    gap = prev_probe is not None and not (timedelta(0) <= now - prev_probe <= cfg.max_probe_gap)
    s = replace(state, restarts=list(state.restarts), unhealthy=list(state.unhealthy),
                last_probe_at=_iso(now))
    events: list[Event] = []

    # Restart tracking: a boot id we haven't seen before (and not the very first observation).
    if probe.boot_id and probe.boot_id != s.last_boot_id:
        if s.last_boot_id is not None:
            s.restarts.append(_iso(now))
        s.last_boot_id = probe.boot_id
    if probe.kind != OK:
        s.unhealthy.append(_iso(now))
    window_start = now - cfg.flap_window
    s.restarts = [r for r in s.restarts if window_start <= _parse(r) <= now]
    s.unhealthy = [u for u in s.unhealthy if window_start <= _parse(u) <= now]
    if probe.kind == OK:
        if s.status == "down" and s.down_since:
            start = _parse(s.down_since)
            # An outage nobody was told about that "recovers" after a probe gap (Mac asleep): only
            # the observed part counts — it ends at the last probe before the gap.
            end = prev_probe if (gap and not s.alerted and prev_probe is not None
                                 and prev_probe >= start) else now
            outage = {"start": s.down_since, "end": _iso(end), "kind": s.down_kind,
                      "alerted": s.alerted}
            # Only tell the resident about recovery from an outage they were told about; short
            # blips (a restart, a brief stall) are ledgered but stay quiet.
            if s.alerted:
                events.append(Event(
                    kind="recovered",
                    key=f"watchdog:recovered:{s.down_since}",
                    title="EMS draait weer",
                    body=(f"EMS was {_duration_nl(now - start)} uit de lucht "
                          f"({_local(start, tz)} – {_local(now, tz)}). Alles draait weer."),
                    outage=outage,
                ))
            else:
                events.append(Event(kind="blip", key=f"watchdog:blip:{s.down_since}",
                                    title="", body="", outage=outage))
        if s.alerted:
            # The resident just heard about this outage; its probes must not re-alert as "flapping".
            s.restart_alerted_at = _iso(now)
        s.status, s.down_since, s.down_kind, s.alerted = "up", None, None, False
        return s, _with_flapping(s, events, now, cfg)

    # Trouble. After a probe gap (sleep, clock jump) the unobserved time doesn't count.
    if s.status != "down" or gap or s.down_since is None:
        if not (s.status == "down" and s.alerted):  # an alerted outage keeps its start
            s.status, s.down_since, s.alerted = "down", _iso(now), False
    s.down_kind = probe.kind  # report the latest cause
    start = _parse(s.down_since)  # type: ignore[arg-type]
    if not s.alerted and now - start >= cfg.alert_after:
        s.alerted = True
        events.append(Event(
            kind="down",
            key=f"watchdog:down:{s.down_since}",
            title="EMS draait niet",
            body=(f"Sinds {_local(start, tz)} {_CAUSE_NL.get(probe.kind, 'werkt niet')}. "
                  f"{_help_nl()}"),
        ))
    return s, _with_flapping(s, events, now, cfg)


def _with_flapping(s: WatchdogState, events: list[Event], now: datetime,
                   cfg: WatchdogConfig) -> list[Event]:
    """Add one "EMS hapert steeds" per flap window. Judged only while EMS answers OK: during an
    ongoing outage the 15-min down alert is the right message, and a down/recovered message for
    one long outage already says enough."""
    if s.status == "down" or s.alerted or any(e.kind in ("down", "recovered") for e in events):
        return events
    window_start = now - cfg.flap_window
    flapping = (len(s.restarts) >= cfg.restart_alert_count
                or len(s.unhealthy) >= cfg.unhealthy_alert_count)
    last = _parse(s.restart_alerted_at) if s.restart_alerted_at else None
    if not flapping or (last is not None and window_start <= last <= now):
        return events
    s.restart_alerted_at = _iso(now)
    minutes = int(cfg.flap_window.total_seconds() // 60)
    return [*events, Event(
        kind="restart_loop",
        key=f"watchdog:restart_loop:{_iso(now)}",
        title="EMS hapert steeds",
        body=(f"In de laatste {minutes} min is EMS {len(s.restarts)}× herstart en "
              f"{len(s.unhealthy)} min niet gezond geweest. {_help_nl()}"),
    )]


# ---- probing --------------------------------------------------------------------------------

GetFn = Callable[[str, float], dict]


def _default_get(url: str, timeout: float) -> dict:
    import httpx

    r = httpx.get(url, timeout=timeout)
    r.raise_for_status()
    return r.json()


def probe(cfg: WatchdogConfig, *, get: GetFn = _default_get) -> Probe:
    try:
        body = get(cfg.url, cfg.timeout_s)
    except Exception as exc:  # connection refused, timeout, HTTP error, bad JSON
        return Probe(UNREACHABLE, detail=f"{type(exc).__name__}: {exc}"[:200])
    boot_id = body.get("boot_id") if isinstance(body, dict) else None
    progress = body.get("progress") if isinstance(body, dict) else None
    age = progress.get("seconds_since_progress") if isinstance(progress, dict) else None
    if isinstance(age, (int, float)) and age >= cfg.stall_after_s:
        return Probe(STALLED, boot_id=boot_id, seconds_since_progress=float(age))
    return Probe(OK, boot_id=boot_id,
                 seconds_since_progress=float(age) if isinstance(age, (int, float)) else None)


# ---- delivery -------------------------------------------------------------------------------

class AlertSink(Protocol):
    """One delivery channel. Must not raise (the runner guards it anyway)."""

    name: str

    def send(self, event: Event) -> None: ...


def read_settings(db_path: str, keys: Sequence[str]) -> dict:
    """Read a few runtime settings READ-ONLY (sqlite `mode=ro`, short busy timeout): never takes a
    write lock on the EMS database. Missing DB/table/keys → {}."""
    if not Path(db_path).is_file():
        return {}
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
    except sqlite3.Error as exc:
        _log.warning("watchdog: settings unreadable (%s) — no ntfy push", type(exc).__name__)
        return {}
    try:
        marks = ",".join("?" for _ in keys)
        rows = conn.execute(
            f"SELECT key, value FROM settings WHERE key IN ({marks})", tuple(keys)).fetchall()
    except sqlite3.Error as exc:
        _log.warning("watchdog: settings unreadable (%s) — no ntfy push", type(exc).__name__)
        return {}
    finally:
        conn.close()
    out: dict = {}
    for k, v in rows:
        try:
            out[k] = json.loads(v)
        except (TypeError, ValueError):
            continue
    return out


PostFn = Callable[[str, bytes, dict], None]


@dataclass
class NtfySink:
    """Push via the ntfy topic configured in EMS Settings (read at send time, read-only)."""

    db_path: str
    post: PostFn | None = None
    name: str = "ntfy"

    def send(self, event: Event) -> None:
        cfg = read_settings(self.db_path,
                            ("notify.ntfy_url", "notify.ntfy_topic", "notify.allow_lan_url"))
        url = str(cfg.get("notify.ntfy_url") or "").strip()
        topic = str(cfg.get("notify.ntfy_topic") or "").strip()
        if not url or not topic:
            return
        from ems.notify import _default_post
        from ems.url_safety import prepare_outbound_request

        pinned, extra = prepare_outbound_request(
            f"{url.rstrip('/')}/{topic}", allow_private=bool(cfg.get("notify.allow_lan_url")))
        (self.post or _default_post)(pinned, event.body.encode(), {**extra, "Title": event.title})


@dataclass
class ApnsSink:
    """Push to the EMS iOS app via APNs (#483) — works even when EMS itself is down, because this
    runs in the watchdog process. Settings and device tokens are read READ-ONLY from the EMS
    database; the .p8 key is read from disk. Tokens Apple rejects are NOT removed here (the
    watchdog never writes the EMS database); EMS drops them on its next push."""

    db_path: str
    post: Callable | None = None
    name: str = "apns"

    def send(self, event: Event) -> None:
        from ems import apns
        from ems.storage import push_devices

        cfg = read_settings(self.db_path, (
            "notify.apns_key_id", "notify.apns_team_id", "notify.apns_key_path"))
        apns_cfg = apns.ApnsConfig.from_settings(cfg, db_path=self.db_path)
        if apns_cfg is None:
            return
        devices = push_devices.list_devices(
            self.db_path, readonly=True, notification_key=f"watchdog_{event.kind}")
        apns.deliver(apns_cfg, devices, event.title, event.body, f"watchdog_{event.kind}",
                     post=self.post)


@dataclass
class LogSink:
    name: str = "log"

    def send(self, event: Event) -> None:
        _log.warning("watchdog %s: %s — %s", event.kind, event.title, event.body)


# ---- files ----------------------------------------------------------------------------------

def load_state(data_dir: Path) -> WatchdogState:
    path = data_dir / STATE_FILE
    try:
        return WatchdogState.from_dict(json.loads(path.read_text()))
    except FileNotFoundError:
        return WatchdogState()
    except (OSError, ValueError, TypeError):
        _log.warning("watchdog state unreadable — starting fresh", exc_info=True)
        return WatchdogState()


def save_state(data_dir: Path, state: WatchdogState) -> None:
    path = data_dir / STATE_FILE
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")  # unique: overlapping runs can't collide
    with tmp.open("w", encoding="utf-8") as f:
        f.write(json.dumps(asdict(state), indent=1))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)  # atomic: a crash mid-write never leaves a half file


def append_outage(data_dir: Path, outage: dict) -> None:
    with (data_dir / OUTAGES_FILE).open("a", encoding="utf-8") as f:
        f.write(json.dumps(outage) + "\n")


def read_outages(data_dir: Path) -> list[dict]:
    path = data_dir / OUTAGES_FILE
    out: list[dict] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return out
    except OSError:
        _log.warning("outage ledger unreadable", exc_info=True)
        return out
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue  # a torn last line from a crash mid-append — skip it
        if isinstance(row, dict) and row.get("start") and row.get("end"):
            out.append(row)
    return out


# ---- run ------------------------------------------------------------------------------------

def run_once(
    data_dir: Path, cfg: WatchdogConfig, sinks: Sequence[AlertSink], *,
    now: datetime | None = None, get: GetFn = _default_get, tz=UTC,
) -> list[Event]:
    """One watchdog tick. Never raises.

    The new state (incl. "alerted") is persisted BEFORE anything is sent, so the next tick never
    repeats a delivered alert. If the state can't be saved (e.g. a full disk — a plausible reason
    for EMS to die) the alert is still sent: a possible repeat beats silence."""
    now = now or datetime.now(UTC)
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        state = load_state(data_dir)
        new_state, events = step(state, probe(cfg, get=get), now, cfg, tz=tz)
        try:
            save_state(data_dir, new_state)
        except OSError:
            # Without saved state the outage timer can never reach its threshold (every run starts
            # fresh), so a full disk — a plausible reason for EMS to die — would silence us. Say so
            # once an hour instead; rate-limited by the wall clock because nothing can be written.
            _log.warning("watchdog state not saved", exc_info=True)
            if now.minute == 0:
                events = [*events, Event(
                    kind="state_unsaved",
                    key=f"watchdog:state_unsaved:{now:%Y%m%d%H}",
                    title="EMS-watchdog kan niet meer bijhouden",
                    body=("De watchdog kan zijn status niet opslaan (schijf vol?). Uitval van EMS "
                          f"wordt zo niet betrouwbaar gemeld. Laatste controle: {_CHECK_NL[
                              'ok' if new_state.status == 'up' else 'down']}. {_help_nl()}"),
                )]
        for ev in events:
            if ev.outage is not None:
                try:
                    append_outage(data_dir, ev.outage)
                except OSError:
                    _log.warning("could not append outage ledger", exc_info=True)
            if ev.kind == "blip":
                continue
            for sink in sinks:
                try:
                    sink.send(ev)
                except Exception as exc:
                    # Type only: an HTTP error message carries the ntfy URL, and the topic is the
                    # secret of a public ntfy channel — never log it (the log isn't rotated).
                    _log.warning("watchdog sink %s failed (non-fatal): %s",
                                 getattr(sink, "name", sink), type(exc).__name__)
        return [e for e in events if e.kind != "blip"]
    except Exception:
        _log.exception("watchdog run failed (non-fatal)")
        return []


def _load_imported(data_dir: Path) -> set[str]:
    try:
        raw = json.loads((data_dir / IMPORTED_FILE).read_text())
        return {str(x) for x in raw} if isinstance(raw, list) else set()
    except (FileNotFoundError, ValueError, OSError):
        return set()


def _pending_outages(data_dir: Path, now: datetime, min_duration: timedelta,
                     max_age: timedelta) -> tuple[list[dict], set[str]]:
    """Ledger rows not yet imported, long enough, and young enough. File I/O only — callers run
    it off the event loop."""
    done = _load_imported(data_dir)
    out = []
    for row in read_outages(data_dir):
        try:
            start, end = _parse(row["start"]), _parse(row["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if row["start"] in done or end - start < min_duration or now - end > max_age:
            continue
        out.append(row)
    return out, done


def _save_imported(data_dir: Path, done: set[str], keep_after: datetime) -> None:
    # Keep the cursor small: entries older than the import window can't come back anyway.
    kept = sorted(x for x in done if _safe_parse(x) is None or _safe_parse(x) >= keep_after)
    tmp = data_dir / f"{IMPORTED_FILE}.{os.getpid()}.tmp"
    tmp.write_text(json.dumps(kept))
    os.replace(tmp, data_dir / IMPORTED_FILE)


def _safe_parse(s: str) -> datetime | None:
    try:
        return _parse(s)
    except ValueError:
        return None


async def import_outages(
    store, data_dir: Path, *, tz=UTC, now: datetime | None = None,
    min_duration: timedelta = timedelta(minutes=15), max_age: timedelta = timedelta(days=30),
) -> int:
    """EMS side: turn finished outages from the watchdog ledger into one in-app notification each.
    In-app only — the watchdog already pushed. A cursor file in the watchdog dir (not the purged
    notifications table) remembers what was imported, so an outage never returns after retention
    purges its notification, and nothing touches the database unless there is something new.
    Outages older than `max_age` are skipped. Returns the number added. Never raises."""
    import asyncio

    now = now or datetime.now(UTC)
    try:
        pending, done = await asyncio.to_thread(
            _pending_outages, data_dir, now, min_duration, max_age)
    except Exception:
        _log.warning("outage ledger read failed (non-fatal)", exc_info=True)
        return 0
    added = 0
    for row in pending:
        start, end = _parse(row["start"]), _parse(row["end"])
        try:
            what = ("liep EMS vast" if row.get("kind") == STALLED else "draaide EMS niet")
            row_id = await store.add_notification(
                now.isoformat(), "ems_outage",
                "EMS liep vast" if row.get("kind") == STALLED else "EMS draaide niet",
                (f"Van {_local(start, tz)} tot {_local(end, tz)} ({_duration_nl(end - start)}) "
                 f"{what} en stuurde het de batterij niet aan. Metingen en besparing "
                 "over die periode ontbreken."),
                dedupe_key=f"ems_outage:{row['start']}",
            )
        except Exception:
            _log.warning("outage import failed (non-fatal)", exc_info=True)
            break
        done.add(row["start"])
        if row_id is not None:
            added += 1
    if pending:
        try:
            # Keep the cursor far longer than any outage can last; it stays a tiny file.
            await asyncio.to_thread(_save_imported, data_dir, done, now - timedelta(days=400))
        except Exception:
            _log.warning("outage import cursor not saved (non-fatal)", exc_info=True)
    return added


def _resolve_paths(config_path: str) -> tuple[Path, str, int, str, str]:
    """(data_dir, db_path, port, timezone, probe host) the same way `ems.main` resolves them."""
    from ems.config import load_config

    repo = Path(__file__).parent.parent
    cfg = load_config(config_path)
    db_path = Path(cfg.db_path)
    if not db_path.is_absolute():
        db_path = repo / db_path
    port = int(cfg.web_port or 8080)
    return db_path.parent / "watchdog", str(db_path), port, cfg.timezone, _probe_host(cfg.web_bind)


def _probe_host(configured: str) -> str:
    """Where to probe: loopback for wildcard/loopback binds (0.0.0.0 also listens there), the
    concrete address when EMS is bound to one specific IP (EMS_WEB_BIND wins, like ems.main)."""
    host = (os.environ.get("EMS_WEB_BIND") or configured or "").strip()
    if host in ("", "0.0.0.0", "::", "localhost") or host.startswith("127."):
        return "127.0.0.1"
    return f"[{host}]" if ":" in host else host


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ems.watchdog",
                                 description="External EMS watchdog (#478).")
    ap.add_argument("--once", action="store_true",
                    help="one tick and exit (the only mode; launchd/systemd schedule the ticks)")
    ap.add_argument("--config", default=os.environ.get("EMS_CONFIG_PATH") or "config.yaml")
    ap.add_argument("--alert-after-min", type=float, default=15.0)
    args = ap.parse_args(argv)
    # WARNING: the launchd log file isn't rotated, so only alerts and problems land in it (httpx
    # would otherwise log every probe at INFO).
    logging.basicConfig(
        level=logging.WARNING, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    from zoneinfo import ZoneInfo

    try:
        data_dir, db_path, port, tz_name, host = _resolve_paths(args.config)
        tz = ZoneInfo(tz_name)
    except Exception as exc:
        # A broken config is exactly when EMS may be down — keep watching with the install
        # defaults instead of going blind (one short line, no traceback per tick).
        _log.warning("watchdog: %s unreadable (%s) — using defaults", args.config,
                     type(exc).__name__)
        data = Path(__file__).parent.parent / "ems" / "data"
        data_dir, db_path, port, host = data / "watchdog", str(data / "ems.sqlite"), 8080, \
            "127.0.0.1"
        tz = datetime.now().astimezone().tzinfo or UTC
    cfg = WatchdogConfig(url=f"http://{host}:{port}/health/live",
                         alert_after=timedelta(minutes=args.alert_after_min))
    sinks: list[AlertSink] = [LogSink(), NtfySink(db_path), ApnsSink(db_path)]
    run_once(data_dir, cfg, sinks, tz=tz)
    return 0


if __name__ == "__main__":
    sys.exit(main())
