"""In-app go-live gate (replaces the one-time config.yaml edit; builds on #136 / #171).

Going live = lifting a Settings watch-only floor: ``control.dry_run`` True → False or
``control.operational`` False → True. config.yaml is now only an optional *host lock* (see
``ems.config._yaml_host_lock``), so the server must refuse an unsafe lift on its own:

* **who** — an admin signed in with a password (session). No access tokens, no plain users.
  The remote listener is read-only already (``ems.remote.gate``). Legacy installs without an
  identity system have no roles to check (same convention as ``/api/audit``).
* **readiness** — every check below passes, evaluated on what THIS process runs (boot wiring),
  not on saved-but-not-restarted Settings.

The safer direction (Watch only ON, control OFF) is never gated. Pure functions only: the
checks' inputs are gathered in ``ems.web.api`` so this stays unit-testable without hardware.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime

# GUESS (to confirm with the owner): hard minimum of live-data watching before going live. The UI
# recommends RECOMMENDED_WATCH_DAYS on top (CLAUDE.md "dry-run before every live strategy").
MIN_WATCH_HOURS = 24.0
RECOMMENDED_WATCH_DAYS = 3

# runtime_state key: ISO time this install first booted watching live meters + battery + Tibber.
# Cleared when a boot is no longer live-capable, so the clock restarts from the next live boot.
LIVE_WATCH_SINCE_KEY = "control.live_watch_since"

WATCH_ONLY_KEY = "control.dry_run"
OPERATIONAL_KEY = "control.operational"


def is_go_live_lift(saved: dict, patch: dict) -> bool:
    """True when ``patch`` lifts a watch-only floor relative to ``saved`` (the unsafe direction)."""
    watch_off = patch.get(WATCH_ONLY_KEY) is False and saved.get(WATCH_ONLY_KEY) is not False
    control_on = patch.get(OPERATIONAL_KEY) is True and saved.get(OPERATIONAL_KEY) is not True
    return watch_off or control_on


def actor_may_go_live(principal: object | None, *, admin_rank: int, rank: int | None) -> bool:
    """Admin + interactive session. ``principal is None`` = no identity system (legacy) → allowed.

    ``rank`` is the caller's effective rank (``ems.web.authz.effective_rank``); passed in so this
    module needs no web imports.
    """
    if principal is None:
        return True
    if getattr(principal, "kind", None) != "session":
        return False
    return rank is not None and rank >= admin_rank


@dataclass(frozen=True)
class GoLiveInputs:
    """What the running process knows (boot wiring + live reads)."""

    host_locked: bool  # config.yaml lock this process booted with (#136)
    disk_host_locked: bool | None  # config.yaml on disk now (None = unreadable)
    live_devices: bool  # booted with live meters AND a real Indevolt driver
    live_prices: bool  # booted with live Tibber (not mock / fixed backup) — #126
    battery_reachable: bool | None
    data_quality: str | None  # "ok" | "degraded" | "unsafe" (SPEC §8.11)
    watch_since: datetime | None
    now: datetime


@dataclass(frozen=True)
class GoLiveCheck:
    id: str
    ok: bool
    detail: str


@dataclass(frozen=True)
class GoLiveReadiness:
    ready: bool
    checks: list[GoLiveCheck] = field(default_factory=list)
    watched_hours: float = 0.0
    min_watch_hours: float = MIN_WATCH_HOURS
    recommended_watch_days: int = RECOMMENDED_WATCH_DAYS
    host_locked: bool = False

    def blocking(self) -> list[GoLiveCheck]:
        return [c for c in self.checks if not c.ok]

    def to_dict(self) -> dict:
        d = asdict(self)
        d["blocking"] = [c.id for c in self.blocking()]
        return d


def watched_hours(watch_since: datetime | None, now: datetime) -> float:
    if watch_since is None:
        return 0.0
    return max(0.0, (now - watch_since).total_seconds() / 3600.0)


def evaluate(inp: GoLiveInputs) -> GoLiveReadiness:
    """Readiness checklist, in the order a homeowner fixes things. English detail strings; the
    UI shows its own NL/EN copy keyed on ``id``."""
    hours = watched_hours(inp.watch_since, inp.now)
    host_locked = inp.host_locked or inp.disk_host_locked is True
    checks = [
        GoLiveCheck(
            "host_unlocked", not host_locked,
            "config.yaml locks this machine in watch-only (dev.mode mock/replay or "
            "control.dry_run: true) — remove those lines and restart"
            if host_locked else "config.yaml does not lock this machine",
        ),
        GoLiveCheck(
            "live_devices", inp.live_devices,
            "running on live meters and the battery" if inp.live_devices
            else "not running on live meters + battery yet — finish setup, then restart",
        ),
        GoLiveCheck(
            "live_prices", inp.live_prices,
            "running on live Tibber prices" if inp.live_prices
            else "not running on live Tibber prices yet — add the token, then restart",
        ),
        GoLiveCheck(
            "battery_reachable", inp.battery_reachable is True,
            "battery answers" if inp.battery_reachable is True
            else "battery does not answer right now",
        ),
        GoLiveCheck(
            "data_ok", inp.data_quality not in (None, "unsafe"),
            "sensor data is usable" if inp.data_quality not in (None, "unsafe")
            else "sensor data is missing or stale",
        ),
        GoLiveCheck(
            "watched_long_enough", hours >= MIN_WATCH_HOURS,
            f"watched live data for {hours:.0f} h (minimum {MIN_WATCH_HOURS:.0f} h)",
        ),
    ]
    return GoLiveReadiness(
        ready=all(c.ok for c in checks),
        checks=checks,
        watched_hours=round(hours, 1),
        host_locked=host_locked,
    )


def next_watch_since(
    stored: str | None, *, live_capable: bool, now: datetime,
) -> tuple[str | None, bool]:
    """Boot-time update of ``LIVE_WATCH_SINCE_KEY``: ``(value, changed)``.

    Live-capable boot keeps an existing (parseable) start or starts the clock now; any other boot
    clears it. An unparseable stored value restarts the clock (fail-safe: never ages a bad value).
    """
    if not live_capable:
        return None, stored is not None
    if stored:
        try:
            datetime.fromisoformat(stored)
            return stored, False
        except (TypeError, ValueError):
            pass
    return now.isoformat(), True


def parse_watch_since(stored: object) -> datetime | None:
    if not isinstance(stored, str) or not stored:
        return None
    try:
        return datetime.fromisoformat(stored)
    except ValueError:
        return None
