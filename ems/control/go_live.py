"""In-app go-live gate (replaces the one-time config.yaml edit; builds on #136 / #171).

Going live = lifting a Settings watch-only floor: ``control.dry_run`` True → False or
``control.operational`` False → True. config.yaml is now only an optional *host lock* (see
``ems.config._yaml_host_lock``), so the server must refuse an unsafe lift on its own:

* **who** — an administrator session or a separately approved administrator phone
  with a signed, explicit confirmation for this change. Legacy installs without an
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

# runtime_state key: ISO time of the last go-live that passed this gate (or a grandfathered
# pre-gate live install). Checked at BOOT: Settings with Watch only OFF but no stamp were never
# confirmed through the checklist (e.g. set while config.yaml still locked the host, before the
# lock was removed) → boot resets Watch only to ON instead of arming.
GO_LIVE_STAMP_KEY = "control.go_live_at"

WATCH_ONLY_KEY = "control.dry_run"
OPERATIONAL_KEY = "control.operational"


def is_go_live_lift(saved: dict, patch: dict) -> bool:
    """True when ``patch`` lifts a watch-only floor relative to ``saved`` (the unsafe direction)."""
    watch_off = patch.get(WATCH_ONLY_KEY) is False and saved.get(WATCH_ONLY_KEY) is not False
    control_on = patch.get(OPERATIONAL_KEY) is True and saved.get(OPERATIONAL_KEY) is not True
    return watch_off or control_on


def actor_may_go_live(principal: object | None, *, admin_rank: int, rank: int | None,
                      confirmed_phone: bool = False) -> bool:
    """Require an interactive admin or a confirmed administrator phone. Preserve legacy access.

    ``rank`` is the caller's effective rank (``ems.web.authz.effective_rank``); passed in so this
    module needs no web imports.
    """
    if principal is None:
        return True
    if rank is None or rank < admin_rank:
        return False
    if getattr(principal, "kind", None) == "session":
        return True
    return (confirmed_phone is True and getattr(principal, "kind", None) == "device"
            and getattr(principal, "phone_management", False) is True
            and getattr(principal, "role", None) == "admin"
            and bool(getattr(principal, "device_id", None)))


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
            "running on live prices" if inp.live_prices
            else "not running on live prices yet — pick your supplier "
            "(Tibber: add the token), then restart",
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


def boot_stamp_action(
    *, settings_dry_run: object, stamp: object, yaml_dry_run: bool | None, host_locked: bool,
) -> str:
    """What boot must do about the go-live stamp: ``"ok"`` | ``"grandfather"`` | ``"revert"``.

    * ``ok`` — a stamp exists, or Settings keep Watch only ON (nothing armed; a missing or
      non-bool value already means watch-only, #171).
    * ``grandfather`` — Watch only OFF without a stamp, on a host whose config.yaml explicitly says
      ``control.dry_run: false`` and is not locked: a pre-gate install that went live the old way.
      Boot writes the stamp so removing those yaml lines later does not revert it.
    * ``revert`` — Watch only OFF without a stamp on any other host: never confirmed through the
      go-live checklist. Boot sets Watch only back ON (the safe direction) and audits it.
    """
    if isinstance(stamp, str) and stamp:
        return "ok"
    if settings_dry_run is not False:
        return "ok"
    if yaml_dry_run is False and not host_locked:
        return "grandfather"
    return "revert"
