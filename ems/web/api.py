"""Read-only status API (SPEC §9.1). No device writes in M0a."""
from __future__ import annotations

import asyncio
import glob
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import signal
import sqlite3
import threading
import time
from concurrent.futures import Future
from contextlib import asynccontextmanager, suppress
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from datetime import date as date_cls
from pathlib import Path
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from starlette.background import BackgroundTask
from starlette.datastructures import Headers

from ems import export_package as expkg
from ems import moments, saldering
from ems.activity import describe, upcoming
from ems.alerts import data_quality, derive_alerts, prices_ok_for_quality
from ems.analysis import (
    _matched_slots,
    forecast_error,
    recommend_solar_confidence,
)
from ems.application.context import ApplicationContext
from ems.application.services import (
    DiagnosticsService,
    PlanService,
    ReportService,
    VerificationService,
)
from ems.battery_limits import can_plan_must_charge
from ems.battery_profile import BatteryTopology, normalize_tower_ips
from ems.calibration import attach_solar
from ems.cars import by_id as car_by_id
from ems.clock import Clock, SystemClock
from ems.confidence import plan_confidence
from ems.config import yaml_forces_watch_only
from ems.connection import (
    live_writing_fields,
    watch_only_block_reason,
    watching_only_primary_reason,
)
from ems.control import go_live
from ems.control.mode_controller import ModeController
from ems.control.override import (
    MAX_MINUTES,
    MIN_MINUTES,
    Override,
)
from ems.control.override import (
    NONE as OVERRIDE_NONE,
)
from ems.control.override import (
    from_stored as override_from_stored,
)
from ems.control.override_must_charge import (
    AUDIT_CANCEL,
    AUDIT_END,
    AUDIT_START,
    GEEN_STURING,
    KEY_KEEP,
    KEY_LIMIT,
    MUST_CHARGE_KEYS,
    MustChargeOverride,
    parse_deadline,
    public_view,
    raised_limit,
    validate_target_soc,
)
from ems.control.override_must_charge import (
    from_stored as must_charge_from_stored,
)
from ems.control.service import (
    _CAR_SESSION_MAX_COMMANDS,  # noqa: F401 — re-exported for the closure-testing tests
    _LABEL_TO_MODE,  # noqa: F401 — re-exported for the closure-testing tests
    HYSTERESIS_KEY,
    ControlContext,
    ControlService,
    _commanded_family,  # noqa: F401 — re-exported for the closure-testing tests
    _commit_hysteresis_state,  # noqa: F401 — re-exported for the closure-testing tests
    _decide_car_command,  # noqa: F401 — re-exported for the closure-testing tests
    _decide_car_session_end,  # noqa: F401 — re-exported for the closure-testing tests
    _decide_grace_action,  # noqa: F401 — re-exported for the closure-testing tests
    _tower_family,  # noqa: F401 — re-exported for the closure-testing tests
    cluster_laggards,
)
from ems.cost_insights import cost_insights
from ems.detectors import (
    DeviceUnreachableState,
    NotFollowingState,
    appliance_tip_today,
    battery_not_following,
    charge_blocked_by_cap_notice,
    device_unreachable,
    ev_charging_expensive,
    ev_plug_in_reminder,
    evening_peak_risk,
    low_solar_tomorrow,
    open_incidents_from_notifications,
    plug_in_plan,
    price_opportunity,
    typical_daily_solar_kwh,
)
from ems.device_health import build_device_health
from ems.diagnostics import build_diagnostics, overall_status
from ems.domain import BatteryIntent, IntelligenceState, PhysicalMode
from ems.economics import EconomicSnapshot
from ems.energy_flow import build_daily_flows, charge_kind
from ems.enough_until import enough_until
from ems.ev_advisor import advise_charge_window
from ems.finance import (
    VS_AUTO_MODEL_NOTE,
    day_finance,
    day_vs_auto,
    price_rows_by_local_day,
    raw_rows_by_local_day,
    strip_vs_auto_ephemeral,
)
from ems.freshness import FreshnessTracker
from ems.household_trial import HouseholdTrial
from ems.http_client import HttpRuntime, make_bytes_post, make_cloud_cover_get
from ems.intelligence import (
    estimate_evening_peak_coverage,
    unavailable_peak_coverage,
)
from ems.load_model import reconstruct
from ems.notify import Notifier
from ems.planner import programs
from ems.planner.budgets import read_already_bought_today
from ems.planner.charge_need import compute_charge_need, ui_charge_need
from ems.planner.explain import (
    ExternalLlmExplainer,
    TemplateExplainer,
    build_plan_detail,
    make_openai_chat_post,
    plan_metrics,
    summarize_projection,
)
from ems.planner.load_profile import build_load_profile
from ems.planner.projection import BatteryModel, project_energy
from ems.planner.reason import (
    PRICE_FALLBACK_SAFETY_MESSAGE,
    build_decision_reason,
    empty_decision_reason,
    format_reason_log_line,
)
from ems.planner.recovery import check_charge_completion, recover_if_needed
from ems.planner.rule_based import plan_rule_based
from ems.planner.strategy import HysteresisState, hysteresis_status
from ems.planner.summer import sunset_after
from ems.planner.trading import evaluate_trading, trading_config_from_settings
from ems.planner.validator import PlanValidation, clamp_plan_power, validate_plan
from ems.price_tiers import price_bands, price_now, tier_by_start
from ems.readiness import Readiness, compute_readiness, home_state
from ems.remote.devices import (
    DEVICE_BODY_PATHS,
    DEVICE_KIND,
    MAX_SIGNED_BODY,
    OPTIONS_PATH,
    PREFERENCES_PATH,
    REMOTE_CONTROL_ROUTES,
    REMOTE_INTENTS,
    SIGNATURE_HEADER,
    DeviceAuthError,
    DeviceStore,
)
from ems.reporting import (
    apply_year_totals,
    build_report,
    build_series,
    build_series_from_daily_energy,
    gas_m3_consumed,
    gas_summary,
    resolve_window,
)
from ems.retrospect import build_past_story, past_headline
from ems.rollups import (
    apply_energy_provisional,
    catch_up_rollups,
    day_is_provisional,
    missing_rollup_days,
    seconds_until_next_rollup,
)
from ems.saldering import ENERGY_TAX_2027_EUR_PER_KWH as ETAX_2027
from ems.savings import estimate_daily_savings_eur
from ems.sense import Recorder
from ems.settings import (
    SECRET_KEYS,
    SETTINGS_BY_KEY,
    SETUP_FORBIDDEN_KEY_MSG,
    apply_setup_private_ipv4_rules,
    effective_settings,
    explainer_key_must_clear,
    public_values,
    schema_json,
    settings_migration_writes,
    setup_settings_key_allowed,
    validate_settings,
)
from ems.setup_checklist import (
    build_setup_checklist,
    real_forecast_fetched_at,
    tomorrow_forecast_kwh,
)
from ems.sky import sun_times
from ems.sources.base import Source
from ems.sources.battery import BatteryDriver
from ems.sources.forecast import SolarForecastSource, day_kwh_p50
from ems.sources.indevolt import aggregate_soc
from ems.sources.prices import (
    MockPriceSource,
    PriceSlot,
    PriceSource,
    current_price,
    merge_price_window,
)
from ems.storage.audit import AuditStore
from ems.storage.auth import AuthStore
from ems.storage.cache import CacheStore
from ems.storage.context import StorageContext
from ems.storage.control_state import ControlStateStore
from ems.storage.history import OBSERVATION_RETENTION_DAYS, HistoryStore
from ems.storage.settings import SettingsConflict, SettingsStore
from ems.tariff_validation import validate_tariff_policy
from ems.tariffs import policy_from_settings, policy_to_dict
from ems.weather import cloud_cover_pct
from ems.web import battery_options as options
from ems.web import goal_progress as progress
from ems.web.authz import (
    OPERATE_PATHS,
    Tier,
    effective_rank,
    is_exempt,
    required_tier,
    requires_session,
    role_rank,
    settings_keys_need_admin,
)
from ems.web.battery_day import build_day
from ems.web.charge_goal import charge_goal
from ems.web.context import AppContext, history_row_cap
from ems.web.delivery import AppFiles, Compression
from ems.web.models import BatteryPlanResponse, DashboardResponse, StatusResponse
from ems.web.nightly import nightly_message, nightly_projection
from ems.web.ratelimit import FixedWindowRateLimiter
from ems.web.routes.accuracy import build_router as build_accuracy_router
from ems.web.routes.advisor_planner import build_router as build_advisor_planner_router
from ems.web.routes.auth import build_router as build_auth_router
from ems.web.routes.automation_bounds import build_router as build_automation_bounds_router
from ems.web.routes.backups import build_router as build_backups_router
from ems.web.routes.car import build_router as build_car_router
from ems.web.routes.car import gather_car_plan
from ems.web.routes.consumers import build_router as build_consumers_router
from ems.web.routes.consumers import gather_appliance_tip_inputs
from ems.web.routes.cycles import build_router as build_cycles_router
from ems.web.routes.diagnostics import build_router as build_diagnostics_router
from ems.web.routes.digest import (
    _last_completed_week_monday,  # noqa: F401 — re-exported for tests (test_digest_api)
    _run_weekly_digest,
    gather_digest,
)
from ems.web.routes.digest import (
    build_router as build_digest_router,
)
from ems.web.routes.export import build_router as build_export_router
from ems.web.routes.notify import build_router as build_notify_router
from ems.web.routes.payback import build_router as build_payback_router
from ems.web.routes.plan import build_router as build_plan_router
from ems.web.routes.push import build_router as build_push_router
from ems.web.routes.remote import build_router as build_remote_router
from ems.web.routes.report import build_router as build_report_router
from ems.web.routes.reserve_advice import build_router as build_reserve_advice_router
from ems.web.routes.suppliers import build_router as build_suppliers_router
from ems.web.routes.tibber import build_router as build_tibber_router
from ems.web.routes.users import build_router as build_users_router
from ems.web.routes.verification import build_router as build_verification_router
from ems.web.routes.whatif import (
    WHATIF_APPLY_HEADER,
    prepare_whatif_live_patch,
)
from ems.web.routes.whatif import build_router as build_whatif_router

_log = logging.getLogger("ems.recorder")
_audit_log = logging.getLogger("ems.web.audit")


async def _wait_for_rollup_tick(stop: asyncio.Event, seconds: float) -> bool:
    """Return whether shutdown was requested before the next local rollup time."""
    try:
        await asyncio.wait_for(stop.wait(), timeout=seconds)
        return True
    except TimeoutError:
        return False


def _task_died(name: str):
    def _cb(task: asyncio.Task) -> None:
        # Background tasks are awaited only at shutdown; surface an unexpected death immediately.
        if not task.cancelled() and (exc := task.exception()) is not None:
            _log.error("%s task exited unexpectedly: %s", name, exc, exc_info=exc)

    return _cb


def _prune_backups(folder: str, keep: int) -> int:
    """Keep the newest `keep` snapshots by name (ems-YYYYMMDD sorts chronologically). Only EMS's own
    daily names: the owner may keep other copies in the second folder."""
    existing = sorted(p for p in glob.glob(os.path.join(folder, "ems-*.sqlite"))
                      if re.fullmatch(r"ems-\d{8}\.sqlite", os.path.basename(p)))
    stale = existing[:-keep]
    for path in stale:
        os.remove(path)
    return len(existing) - len(stale)


def _copy_to_second_folder(snapshot: str, folder: str, keep: int) -> None:
    """Copy today's snapshot to the owner's second folder. The folder is never created: a missing
    one usually means that the drive is not connected, and a folder made in its place would fill
    the first disk with copies that protect nothing."""
    if not os.path.isabs(folder) or not os.path.isdir(folder):
        raise FileNotFoundError(f"second backup folder is not there: {folder}")
    dest = os.path.join(folder, os.path.basename(snapshot))
    if not os.path.exists(dest):
        part = f"{dest}.part"
        try:
            shutil.copyfile(snapshot, part)
            os.replace(part, dest)
        except BaseException:
            if os.path.exists(part):
                os.remove(part)
            raise
    _prune_backups(folder, keep)


_SECOND_COPY_SECONDS = 900.0
_second_copies: dict[str, threading.Thread] = {}


async def _second_copy(snapshot: str, folder: str, keep: int) -> None:
    """`_copy_to_second_folder` on a thread of its own with a time limit. A network drive can hang
    instead of fail; that must neither pass in silence nor use up the shared threads that control
    needs, so a copy that still hangs is not started again."""
    running = _second_copies.get(folder)
    if running is not None and running.is_alive():
        raise TimeoutError("the previous copy to this folder still hangs")
    result: Future[None] = Future()

    def work() -> None:
        try:
            _copy_to_second_folder(snapshot, folder, keep)
        except BaseException as exc:
            error: BaseException | None = exc
        else:
            error = None
        if not result.set_running_or_notify_cancel():
            return  # nobody waits any more
        if error is not None:
            result.set_exception(error)
        else:
            result.set_result(None)

    thread = threading.Thread(target=work, name="ems-second-backup", daemon=True)
    _second_copies[folder] = thread
    thread.start()
    await asyncio.wait_for(asyncio.wrap_future(result), timeout=_SECOND_COPY_SECONDS)


async def _run_backup(store: HistoryStore, db_path: str, keep: int,
                      state: dict[str, Any], notifier: Notifier | None = None,
                      *, second_folder: str = "") -> None:
    """Once-per-maintenance-cycle online DB backup + rotation (SPEC §11 durability). Writes
    `<db_dir>/backups/ems-YYYYMMDD.sqlite` (one snapshot per UTC day; skipped if today's already
    exists, so restarts don't re-snapshot), then prunes so only the newest `keep` snapshots remain
    — filenames sort lexicographically = chronologically. `keep <= 0` disables backups entirely.

    Best-effort: on ANY failure it logs loudly, records last_backup_ok=False in `state`, and NEVER
    raises — a durability hiccup must not kill the maintenance loop that also runs retention + WAL
    truncation. `state` is mutated in place (surfaced via /api/diagnostics).

    B-20 (first notification source, proving the outbox rails end-to-end): a failure pushes a
    calm `backup_failed` notification, deduped per UTC calendar day — repeated failures the SAME
    day are silent after the first, but a failure on a NEW day notifies again. A successful backup
    never sends anything (`notifier` itself is best-effort and never raises)."""
    if keep <= 0:
        return  # backups disabled by config (history.backup_keep = 0)
    now = datetime.now(UTC)
    backups_dir = os.path.join(os.path.dirname(db_path) or ".", "backups")
    dest = os.path.join(backups_dir, f"ems-{now:%Y%m%d}.sqlite")
    try:
        if not os.path.exists(dest):
            size = await store.backup_to(dest)
            state["last_backup_ts"] = now.isoformat()
            state["last_backup_ok"] = True
            state["last_backup_size"] = size
            _log.info("history backup: wrote %s (%d bytes)", dest, size)
        # Runs every cycle even when today's snapshot was skipped, so an in-day restart still trims
        # the backlog.
        state["backups_kept"] = _prune_backups(backups_dir, keep)
    except Exception as exc:
        state["last_backup_ts"] = now.isoformat()
        state["last_backup_ok"] = False
        _log.warning("history backup failed (%s: %s); retrying next cycle",
                     type(exc).__name__, exc)
        if notifier is not None:
            await notifier.send(
                "backup_failed", "Back-up mislukt",
                "De geplande back-up van je energiegeschiedenis is vandaag niet gelukt. Er is "
                "niets verloren; EMS probeert het morgen automatisch opnieuw. Gebeurt dit vaker, "
                "kijk dan of er genoeg schijfruimte is.",
                dedupe_key=f"backup_failed:{now:%Y-%m-%d}",
            )
        return
    state["second_ok"] = None
    if second_folder:
        try:
            await _second_copy(dest, second_folder, keep)
            state["second_ok"] = True
        except Exception as exc:
            state["second_ok"] = False
            _log.warning("second backup copy failed (%s: %s)", type(exc).__name__, exc)
            if notifier is not None:
                await notifier.send(
                    "backup_failed", "Tweede back-up mislukt",
                    "De dagelijkse back-up is gelukt, maar EMS kon hem niet naar de tweede map "
                    "kopiëren. Kijk of de schijf is aangesloten en of de map bestaat.",
                    dedupe_key=f"backup_failed:second:{now:%Y-%m-%d}",
                )


async def _run_disk_check(
    db_path: str, notifier: Notifier | None, state: dict[str, Any],
) -> None:
    """One notification when the disk is nearly full, armed again once there is clearly more room.
    Below 1 GB, or too little for two copies of the database, a backup or an upgrade can fail, and
    a full disk stops the recording itself."""
    folder = os.path.dirname(db_path) or "."
    size = os.path.getsize(db_path) if os.path.exists(db_path) else 0
    limit = max(1024 ** 3, 2 * size)
    free = shutil.disk_usage(folder).free
    state["free_bytes"], state["low"] = free, free < limit
    if free >= 1.25 * limit:
        state["alerted"] = False
    elif free < limit and not state.get("alerted") and notifier is not None:
        state["alerted"] = True
        await notifier.send(
            "watchdog_disk_low", "Bijna geen schijfruimte meer",
            f"Er is nog {round(free / 1024 ** 2)} MB vrij op de schijf van EMS. Maak ruimte vrij. "
            "Is de schijf vol, dan kan EMS geen metingen en back-ups meer opslaan.",
            dedupe_key=f"watchdog_disk_low:{datetime.now(UTC):%Y-%m-%d}",
            push_even_if_store_fails=True,
        )


async def _run_integrity_check(store: HistoryStore, notifier: Notifier | None = None) -> bool:
    """Daily full database check, off the event loop. False when damage was found, now or by the
    last check that could run: the caller then skips the backup, so rotation cannot replace good
    snapshots with damaged ones. Reuses the `store_unhealthy` key, which every client already
    routes. Never raises."""
    try:
        ok = await asyncio.to_thread(store.integrity_check)
    except Exception:
        _log.warning("history integrity check errored (non-fatal)", exc_info=True)
        ok = None
    if ok is None:
        return store.last_integrity_ok is not False
    if ok:
        return True
    if notifier is not None:
        await notifier.send(
            "store_unhealthy", "Database beschadigd",
            "De dagelijkse controle vond een fout in de database van EMS. EMS bewaart de "
            "bestaande back-ups en maakt voorlopig geen nieuwe. Zet de laatste goede back-up "
            "terug.",
            dedupe_key=f"store_integrity:{datetime.now(UTC):%Y-%m-%d}",
            push_even_if_store_fails=True,
        )
    return False


async def _run_store_health_check(
    recorder: Recorder | None, notifier: Notifier | None, now: datetime, tz,
    state: dict[str, Any], *, threshold: int = 10,
) -> None:
    """B-49 escalation: when the recorder has failed to persist for `threshold` consecutive cycles,
    the history store may be wedged (a dead long-lived connection, a full disk). Alert the operator
    ONCE per LOCAL day via `notifier.send`. Module-level + injected (like `_run_backup`) so it's
    directly unit-testable.

    Two dedupe layers, because the store itself may be the thing that's broken:
    * `state` is an in-memory ``{'alerted_date': iso|None}`` box — robust even when the store can't
      dedupe (a dead store can't check `dedupe_key`).
    * `push_even_if_store_fails=True` on the send, so the ntfy push still goes out even though the
      in-app write is exactly what's failing (ntfy needs no store).

    A no-op when recorder/notifier is absent or the streak is below `threshold`. Never raises here —
    `Notifier.send` is itself best-effort — but the caller still wraps it fail-safe."""
    if recorder is None or notifier is None:
        return
    streak = recorder.health().get("consecutive_failures", 0)
    if streak < threshold:
        return
    today = now.astimezone(tz).date().isoformat()
    if state.get("alerted_date") == today:
        return  # already alerted today
    state["alerted_date"] = today  # set BEFORE sending so a per-day alert fires at most once
    await notifier.send(
        "store_unhealthy", "Metingen worden niet opgeslagen",
        "EMS kan al een tijdje geen nieuwe metingen opslaan. De batterij wordt nog steeds veilig "
        "aangestuurd en alles wat al is opgeslagen blijft bewaard. Staat deze melding er over een "
        "uur nog, herstart EMS dan.",
        dedupe_key=f"store_unhealthy:{today}",
        push_even_if_store_fails=True,
    )


def _open_control_silence(rows: list[dict[str, Any]]) -> str | None:
    """The start of a control silence that was reported but not closed, from the stored
    notifications: the restart that ends it also empties the memory of it."""
    def starts(key: str) -> set[str]:
        return {str(r.get("dedupe_key") or "").partition(":")[2]
                for r in rows if r.get("key") == key} - {""}

    return max(starts("watchdog_control_silent") - starts("watchdog_control_back"), default=None)


async def _run_control_silence_check(
    silent_s: float | None, notifier: Notifier | None, now: datetime, state: dict[str, Any],
    *, threshold_s: float, completed: bool,
) -> None:
    """One notification when control has been silent for `threshold_s` while the rest of EMS runs,
    and one when it is back. `silent_s` None = no control loop, nothing to watch. `completed`: a
    round has finished in this process, so a short silence means that control works."""
    if notifier is None or silent_s is None:
        return
    since = state.get("since")
    if silent_s >= threshold_s and since is None:
        state["since"] = since = (now - timedelta(seconds=silent_s)).isoformat(timespec="minutes")
        await notifier.send(
            "watchdog_control_silent", "EMS stuurt de batterij niet meer aan",
            f"EMS draait nog, maar heeft al {round(silent_s / 60)} minuten geen regelronde "
            "afgemaakt. De batterij kan in de laatste stand blijven staan. Herstart EMS en "
            "controleer daarna de stand van de batterij.",
            dedupe_key=f"watchdog_control_silent:{since}", push_even_if_store_fails=True,
        )
    elif silent_s < threshold_s and since is not None and completed:
        state["since"] = None
        await notifier.send(
            "watchdog_control_back", "EMS stuurt de batterij weer aan",
            "De regelrondes lopen weer.",
            dedupe_key=f"watchdog_control_back:{since}", push_even_if_store_fails=True,
        )


async def _run_detectors(
    store: HistoryStore | None,
    notifier: Notifier | None,
    now: datetime,
    *,
    p50_by_slot_tomorrow: dict[datetime, float] | None = None,
    typical_daily_kwh: float | None = None,
    car_plan: dict[str, Any] | None = None,
    car_charging_now: bool = False,
    projected_soc_at_peak: float | None = None,
    needed_soc: float | None = None,
    confidence_level: str | None = None,
    price_slots_tomorrow: list[Any] | None = None,
    device_states: dict[str, DeviceUnreachableState] | None = None,
    battery_last_fresh_at: datetime | None = None,
    p1_last_fresh_at: datetime | None = None,
    battery_stand: str | None = None,
    battery_stand_confirmed: bool = True,
    p1_stand: str | None = None,
    unreachable_threshold: timedelta | None = None,
    dry_run: bool = True,
    charge_blocked_by_cap: bool = False,
    commanded_mode: str | None = None,
    laggards: list[tuple[str | None, str]] | None = None,
    not_following_state: NotFollowingState | None = None,
    appliance_tip: dict[str, Any] | None = None,
    ev_expensive: dict[str, Any] | None = None,
) -> None:
    """Forecast-driven notifications (BACKLOG B-75) + device-unreachable (issue #128): run the
    pure detectors in `ems.detectors` against already-gathered PLAIN data and hand any that
    trigger to `notifier.send()`. Mirrors `_run_backup`'s shape — a plain, directly-testable
    function, NOT a closure — so all the live gathering (price_source/solar_forecast/store reads,
    the car-plan internals, the charge-need/projection for peak risk, freshness last-seen) happens
    in the caller (`create_app`'s `_run_detector_cycle`) and this stays pure glue, easy to
    unit-test with canned inputs the same way `test_backup.py` exercises `_run_backup`.

    Each detector call is individually wrapped: one detector raising (bad/unexpected data, a
    coding slip) must never block the others or escape to the caller — the same fail-safe
    convention as every other optional step in this codebase (`ems/sources/carbon.py`,
    `Notifier.send` itself, `_run_backup` above). A no-op when `store`/`notifier` isn't
    configured — there is nowhere to persist a notification.

    `device_unreachable` is notify-only: it never opens a battery write path. Per-device
    `DeviceUnreachableState` is owned by the caller so `incident_since` survives across cycles
    (and across restart via `open_incidents_from_notifications`)."""
    if store is None or notifier is None:
        return
    checks: list[tuple[str, Any, tuple]] = [
        ("low_solar_tomorrow", low_solar_tomorrow,
         (p50_by_slot_tomorrow or {}, typical_daily_kwh)),
        ("ev_plug_in_reminder", ev_plug_in_reminder, (car_plan, car_charging_now)),
        ("evening_peak_risk", evening_peak_risk,
         (projected_soc_at_peak, needed_soc, confidence_level)),
        ("price_opportunity", price_opportunity, (price_slots_tomorrow or [],)),
    ]
    for name, fn, args in checks:
        try:
            result = fn(*args, now=now)
            if result is not None:
                await notifier.send(**result)
        except Exception:
            _log.warning("%s detector failed (non-fatal)", name, exc_info=True)

    # Morning tip: today's cheapest window for a wash. `appliance_tip` = the detector's inputs,
    # None when the tip is turned off.
    if appliance_tip is not None:
        try:
            result = appliance_tip_today(now=now, **appliance_tip)
            if result is not None:
                await notifier.send(**result)
        except Exception:
            _log.warning("appliance_tip detector failed (non-fatal)", exc_info=True)

    # Insights redesign: the car charging in a dear hour. `ev_expensive` = the detector's inputs,
    # None when the alert is turned off.
    if ev_expensive is not None:
        try:
            result = ev_charging_expensive(car_charging_now, now=now, **ev_expensive)
            if result is not None:
                await notifier.send(**result)
        except Exception:
            _log.warning("ev_charging_expensive detector failed (non-fatal)", exc_info=True)

    # #316: one push per local day while the cap blocks a planned charge. None when clear.
    try:
        result = charge_blocked_by_cap_notice(charge_blocked_by_cap, now=now)
        if result is not None:
            await notifier.send(**result)
    except Exception:
        _log.warning("charge_blocked_by_cap detector failed (non-fatal)", exc_info=True)

    # #82: a tower that stays out of the commanded mode for 15 min. Notify-only.
    if not_following_state is not None:
        try:
            result = battery_not_following(
                commanded_mode, laggards, now=now, state=not_following_state)
            if result is not None:
                await notifier.send(**result)
        except Exception:
            _log.warning("battery_not_following detector failed (non-fatal)", exc_info=True)

    if device_states is None:
        return
    thr = unreachable_threshold  # None → detector default (15 min)
    device_inputs = (
        ("battery", battery_last_fresh_at, battery_stand, battery_stand_confirmed),
        ("p1", p1_last_fresh_at, p1_stand, True),
    )
    for device, last_fresh, stand, confirmed in device_inputs:
        try:
            st = device_states.setdefault(device, DeviceUnreachableState())
            kwargs: dict[str, Any] = {
                "now": now,
                "state": st,
                "last_known_stand": stand,
                "stand_confirmed": confirmed,
                "dry_run": dry_run,
            }
            if thr is not None:
                kwargs["threshold"] = thr
            result = device_unreachable(device, last_fresh, **kwargs)
            if result is not None:
                await notifier.send(**result)
        except Exception:
            _log.warning("device_unreachable(%s) detector failed (non-fatal)", device,
                         exc_info=True)


def follow_check_commanded(controller, *, dry_run: bool) -> PhysicalMode | None:
    """The mode the battery should be in for the #82 not-following check, or None.

    The last mode the device CONFIRMED, only while EMS still requests it and nothing is pending
    unconfirmed. `last_requested_action` alone goes stale on a rejected write that reverted to
    AUTO and on out-of-band AUTO restores (shutdown, startup-safe, overrun), which only update
    `last_confirmed_action`. Watch-only commands nothing → None."""
    if controller is None or dry_run:
        return None
    confirmed = controller.last_confirmed_action
    if confirmed is None or controller.last_command_unconfirmed:
        return None
    if controller.last_requested_action not in (None, confirmed):
        return None
    return confirmed


# One recovery side effect per local day per root cause (#316 / F-50). The plan deadline
# shifts on every replan, so it is not part of the key. TTL only bounds table growth.
_RECOVERY_DEDUPE_TTL_SECONDS = 24 * 3600

# Closed set from #316. Dutch copy is the resident-facing name of each cause.
_RECOVERY_CAUSE_NL = {
    "empty_buy_pool": "Geen koopmoment onder je max-prijs",
    "cap": "Dagelijkse schakellimiet",
    "fail_safe": "Fail-safe actief",
    "floor": "Batterij op vloer",
}


def recovery_root_cause(
    *,
    accepted: bool,
    cap_blocked: bool,
    soc_pct: float,
    reserve_soc_pct: float,
    slots_used: int,
    prices: list[Any],
    max_buy_price: float | None,
) -> str | None:
    """Classify a recovery side effect (#316).

    Priority: a rejected validator is fail-safe; then a cap/held block; then SoC at or
    below the reserve floor; then an empty buy pool (no slot used, or every quoted price
    above the max-buy setting). A catch-up that actually bought slots and hits none of
    those is not one of the four causes — the caller dedupes that path separately.
    """
    if not accepted:
        return "fail_safe"
    if cap_blocked:
        return "cap"
    try:
        if float(soc_pct) <= float(reserve_soc_pct):
            return "floor"
    except (TypeError, ValueError):
        return "fail_safe"
    if int(slots_used) <= 0 or _prices_above_max_buy(prices, max_buy_price):
        return "empty_buy_pool"
    return None


def _prices_above_max_buy(prices: list[Any], max_buy_price: float | None) -> bool:
    """True when a max-buy setting is set and every quoted price sits strictly above it."""
    if max_buy_price is None:
        return False
    try:
        ceiling = float(max_buy_price)
    except (TypeError, ValueError):
        return False
    quoted: list[float] = []
    for slot in prices:
        eur = getattr(slot, "eur_per_kwh", None)
        if eur is None and isinstance(slot, dict):
            eur = slot.get("eur_per_kwh")
        if eur is None:
            continue
        try:
            quoted.append(float(eur))
        except (TypeError, ValueError):
            continue
    return bool(quoted) and all(eur > ceiling for eur in quoted)


def _catch_up_notice(catch) -> tuple[str, str]:
    """Plain Dutch title + body for a catch-up that buys slots (#82: no English, no jargon)."""
    n = int(catch.slots_used)
    slots = "1 goedkoop kwartier" if n == 1 else f"{n} goedkope kwartieren"
    if catch.feasible:
        return ("EMS haalt een gemiste laadbeurt in",
                f"De geplande lading liep achter. EMS heeft {slots} ingepland om alsnog tot "
                f"{catch.target_soc:.0f}% te laden. Je hoeft niets te doen.")
    return ("EMS haalt een gemiste laadbeurt deels in",
            f"De geplande lading liep achter en er zijn niet genoeg goedkope kwartieren meer om "
            f"alles in te halen. EMS heeft {slots} ingepland om tot {catch.target_soc:.0f}% te "
            "laden. Je hoeft niets te doen.")


def _recovery_notice(cause: str, catch) -> tuple[str, str]:
    """Title and body for a classified recovery. No target percentage when nothing was bought."""
    dutch = _RECOVERY_CAUSE_NL[cause]
    if int(catch.slots_used) <= 0:
        title = dutch
        body = (
            f"{dutch}. EMS laat de geplande bijlading vandaag zitten. "
            "De batterij blijft veilig; je hoeft niets te doen."
        )
        return title, body
    # A classified cause may block the catch-up it names (review #82): don't promise the charge.
    n = int(catch.slots_used)
    slots = "1 goedkoop kwartier" if n == 1 else f"{n} goedkope kwartieren"
    body = (f"De geplande lading liep achter. EMS heeft {slots} ingepland om bij te laden, maar "
            f"dat kan beperkt worden: {dutch.lower()}. De batterij blijft veilig; je hoeft niets "
            "te doen.")
    return f"Gemiste laadbeurt — {dutch}", body


async def _run_recovery(
    plan,
    now: datetime,
    *,
    soc_pct: float,
    prices: list[Any],
    usable_kwh: float,
    reserve_soc_pct: float,
    max_charge_w: float,
    round_trip_efficiency: float,
    enabled: bool,
    tz: ZoneInfo,
    cache_store: CacheStore | None,
    notifier: Notifier | None,
    audit_store: AuditStore | None,
    validate_fn: Any,
    precomputed_catch: Any = None,
    precomputed_status: Any = None,
    margin_pp: float = 5.0,
    dedupe_ttl_seconds: float = _RECOVERY_DEDUPE_TTL_SECONDS,
    cap_blocked: bool = False,
    max_buy_price: float | None = None,
    degradation_eur_per_kwh: float = 0.0,
    risk_margin_eur_per_kwh: float = 0.0,
    max_buy_eur_per_kwh: float = 0.0,
) -> dict | None:
    """Missed-window recovery side effects (SPEC §8.12 / BACKLOG B-16, dedupe #316).

    Uses the FRESH (pre-recovery) plan's charge-completion diagnosis and, on a MISSED window,
    runs the SAME §8.11 validator over the catch-up plan (`validate_fn` — recovery bypasses
    NOTHING) then
    AUDITs ("plan recovered: …") and sends a calm, B-37-style notification — on a full catch-up and
    on an impossible/partial one. Rate-limited to ONE recovery per local day per root cause
    (`empty_buy_pool` | `cap` | `fail_safe` | `floor`); a catch-up that bought slots and matches
    none of those is one `recovered` row per local day. The deadline is not part of the key.
    The plan the controller acts on is reshaped separately in `_current_plan` (a pure,
    deterministic fold), so this stays a plain, directly-testable function — like `_run_detectors`.
    Fallback `recover_if_needed` gets `max_buy_eur_per_kwh` (planner.max_buy_eur_per_kwh, #414).
    Returns a summary dict for tests/observability, or None when nothing was done. Never raises."""
    if not enabled or plan is None:
        return None
    if precomputed_catch is None:
        _reshaped, status, catch = recover_if_needed(
            plan, now, soc_pct=soc_pct, prices=prices, usable_kwh=usable_kwh,
            reserve_soc_pct=reserve_soc_pct, max_charge_w=max_charge_w,
            round_trip_efficiency=round_trip_efficiency, enabled=True, margin_pp=margin_pp,
            degradation_eur_per_kwh=degradation_eur_per_kwh,
            risk_margin_eur_per_kwh=risk_margin_eur_per_kwh,
            max_buy_eur_per_kwh=max_buy_eur_per_kwh,
        )
    else:
        catch = precomputed_catch
        status = (precomputed_status
                  or check_charge_completion(plan, now, soc_pct, margin_pp=margin_pp))
    if catch is None:  # on-pace / behind (within margin) / complete / not-applicable → nothing
        return None

    # Recovery NEVER bypasses the validator: the catch-up plan passes through the SAME §8.11 gate
    # (incl. the B-22 projection_short_of_target check). A rejected plan is not acted on — the
    # controller then holds AUTO exactly as it does for any invalid plan.
    accepted = False
    finding = "failed validation"
    try:
        val = validate_fn(catch.plan, now)
        accepted = bool(val.ok)
        if not accepted and val.findings:
            finding = val.findings[0].message
    except Exception:
        _log.warning("recovery plan validation failed (non-fatal); holding plan as-is",
                     exc_info=True)

    cause = recovery_root_cause(
        accepted=accepted, cap_blocked=cap_blocked, soc_pct=soc_pct,
        reserve_soc_pct=reserve_soc_pct, slots_used=int(catch.slots_used),
        prices=prices, max_buy_price=max_buy_price,
    )
    day = now.astimezone(tz).date().isoformat()
    # `recovered` is only the per-day bucket when none of the four causes apply.
    dedupe_key = f"recovery:{day}:{cause or 'recovered'}"
    if cache_store is not None:
        try:
            if await asyncio.to_thread(cache_store.get, dedupe_key) is not None:
                return None  # this cause already handled today (rate-limit)
        except Exception:
            _log.debug("recovery dedupe read failed (non-fatal)", exc_info=True)

    ts = now.isoformat()
    summary = (f"plan recovered: {catch.reason}" if accepted
               else f"plan recovery rejected (holding self-consumption): {finding}")
    detail = {
        "status": status.to_dict(), "feasible": catch.feasible,
        "target_soc": round(catch.target_soc, 1), "kwh_short": catch.kwh_short,
        "slots_used": catch.slots_used, "accepted": accepted, "reason": catch.reason,
    }
    if cause is not None:
        detail["root_cause"] = cause
    if audit_store is not None:
        try:
            await audit_store.append(ts, "plan_recovery", summary, detail)
        except Exception:
            _log.warning("failed to write recovery audit (non-fatal)", exc_info=True)

    if notifier is not None and accepted:
        # Calm B-37 shape. A classified cause is named in Dutch. Zero bought slots never
        # carry a target percentage. A rejected plan is audited above and not pushed.
        if cause is not None:
            title, body = _recovery_notice(cause, catch)
        else:
            title, body = _catch_up_notice(catch)
        try:
            await notifier.send(
                key="plan_recovery", title=title, body=body,
                confidence="medium" if catch.feasible else "high",
                dedupe_key=dedupe_key,
            )
        except Exception:
            _log.debug("recovery notification failed (non-fatal)", exc_info=True)

    if cache_store is not None:  # mark handled today whether accepted or rejected (no churn)
        try:
            await asyncio.to_thread(cache_store.set, dedupe_key, ts, dedupe_ttl_seconds)
        except Exception:
            _log.debug("recovery dedupe write failed (non-fatal)", exc_info=True)

    return {"accepted": accepted, "feasible": catch.feasible, "status": status.status,
            "summary": summary, "root_cause": cause}


# Canonical day-ahead snapshot dedupe TTL: keyed by the target DATE, so a couple of days comfortably
# outlives the one evening it guards (a new day is a new key regardless).
_CANONICAL_DEDUPE_TTL_SECONDS = 48 * 3600.0
# The learned hour-of-day load profile has no native low/high band, so canonical LOAD rows use a
# deliberately broad, honest placeholder: expected ±30% (clamped ≥ 0). A calibrated load-forecast
# band replaces this in a later batch (design §5.2); documented here so the default is explicit.
_LOAD_BAND_FRACTION = 0.30


def _canonical_ledger_rows(
    *, issued_at: str, tomorrow: date_cls, tz: ZoneInfo, solar_slots: list[Any],
    solar_source_name: str, load_profile: Any, band: float = _LOAD_BAND_FRACTION,
) -> list[tuple]:
    """Pure builder for the canonical (`canonical=1`) day-ahead ledger rows covering EVERY 15-min
    slot of the NEXT local calendar day (design §4.3).

    The slot grid is generated in UTC across the local day's TRUE span, so it is DST-correct: 96
    slots normally, 92 on the spring-forward day, 100 on the fall-back day. For each slot we emit a
    LOAD row from the learned baseline profile (`expected_w`; low/high = expected ±`band`, clamped
    ≥ 0) and, when the live solar forecast has that exact slot, a SOLAR row (p10/p50/p90). Both
    carry the true `issued_at`; quality/model_version are NULL (no scorer in this batch)."""
    day_start = datetime(tomorrow.year, tomorrow.month, tomorrow.day, tzinfo=tz)
    start_utc = day_start.astimezone(UTC)
    end_utc = (day_start + timedelta(days=1)).astimezone(UTC)  # DST-correct next local midnight
    solar_by = {s.start.astimezone(UTC): s for s in solar_slots}
    rows: list[tuple] = []
    slot = start_utc
    while slot < end_utc:
        slot_iso = slot.isoformat()
        exp = max(0.0, float(load_profile.expected_w(slot)))
        low = max(0.0, exp * (1.0 - band))
        high = exp * (1.0 + band)
        rows.append(
            (issued_at, "load", slot_iso, low, exp, high, "baseline_profile", None, None, 1))
        fc = solar_by.get(slot)
        if fc is not None:
            rows.append((issued_at, "solar", slot_iso, float(fc.p10_w), float(fc.p50_w),
                         float(fc.p90_w), solar_source_name, None, None, 1))
        slot += timedelta(minutes=15)
    return rows


# Calm B-37 shape for the "the 18:00 job never ran/never succeeded" notification: what happened +
# the battery is safe + what EMS still does automatically. Sent at most once per missed day.
_CANONICAL_MISSED_BODY = (
    "De vaste voorspelling van zon en verbruik voor morgen (gemaakt tussen 18:00 en 20:00) is niet "
    "gelukt. Daardoor kan EMS morgen niet nameten hoe goed de voorspelling was. Verder verandert "
    "er niets: het plan draait op de live voorspelling en de batterij merkt er niets van. Gebeurt "
    "dit vaker, kijk dan op de pagina Systeem."
)


async def _run_canonical_forecast(
    store: HistoryStore | None,
    cache_store: CacheStore | None,
    now: datetime,
    tz: ZoneInfo,
    *,
    solar_slots: list[Any],
    solar_source_name: str,
    load_profile: Any,
    load_band: float = _LOAD_BAND_FRACTION,
    state: dict[str, Any] | None = None,
    notifier: Notifier | None = None,
) -> int | None:
    """Persist the canonical day-ahead solar + load forecast for tomorrow (design §4.3). Mirrors
    `_run_weekly_digest`'s shape — a plain, directly-testable gate + dedupe + write, NOT a closure.

    GATE: only fires when local time is in [18:00, 20:00). At/after 18:00 it writes; if that write
    FAILS it retries every cycle (the dedupe key is set only on success) until 20:00, after which
    the target day gets NO canonical forecast — it is excluded, never backfilled with hindsight.

    DEDUPE: `ledger:canonical:<tomorrow>` in `cache_store` — once tomorrow's snapshot is written it
    is skipped for the rest of the evening. `ledger_append`'s first-write-wins is a second safety
    net. Returns the row count written, or None when it didn't fire (gate closed, deduped, or no
    store). Never raises — a snapshot hiccup must not take down the notify loop.

    OBSERVABILITY (mirrors `_run_backup`'s `state` box — this job is otherwise invisible when
    dead): when `state` is given, every write attempt inside the window records `last_attempt_iso`,
    and either outcome (success, a cache-dedupe hit that proves an earlier attempt this evening
    already succeeded, or a raised exception) sets `ok` + (on success) `last_success_date` (the
    target day's ISO date). Once the window has closed (>= 20:00) with no recorded success for
    tomorrow, `ok` is set `False` and — best-effort, via `notifier` — a calm `canonical_missed`
    notification is sent, deduped per target day so a job that's been dead for a while doesn't spam
    (mirrors `_run_backup`'s `backup_failed`). Both `state` and `notifier` default to `None` so
    existing callers/tests are unaffected."""
    if store is None:
        return None
    now_local = now.astimezone(tz)
    tomorrow = now_local.date() + timedelta(days=1)
    if now_local.hour < 18:
        return None
    if now_local.hour >= 20:  # window closed — did tomorrow ever get a successful snapshot?
        if state is not None and state.get("last_success_date") != tomorrow.isoformat():
            state["ok"] = False
            if notifier is not None:
                await notifier.send(
                    "canonical_missed", "Voorspelling voor morgen niet vastgelegd",
                    _CANONICAL_MISSED_BODY,
                    dedupe_key=f"canonical_missed:{tomorrow.isoformat()}",
                )
        return None
    if state is not None:
        state["last_attempt_iso"] = now.isoformat()
    dedupe_key = f"ledger:canonical:{tomorrow.isoformat()}"
    if cache_store is not None:
        try:
            if await asyncio.to_thread(cache_store.get, dedupe_key) is not None:
                if state is not None:
                    state["ok"] = True
                    state["last_success_date"] = tomorrow.isoformat()
                return None
        except Exception:
            _log.debug("canonical forecast dedupe read failed (non-fatal)", exc_info=True)
    # Ledger-level idempotency (F3): the cache dedupe key can be lost even after a successful
    # ledger write (e.g. an earlier cache `.set` failed), and a naive retry would then append a
    # SECOND canonical set with a fresh `issued_at` — duplicates the scorer double-counts. So before
    # building, check whether tomorrow already has canonical solar rows; if so, treat the run as
    # already-done: (re)set the cache key so future cycles dedupe cheaply, mark state, skip writes.
    day_start = datetime(tomorrow.year, tomorrow.month, tomorrow.day, tzinfo=tz)
    tomorrow_start = day_start.astimezone(UTC).isoformat()
    tomorrow_end = (day_start + timedelta(days=1)).astimezone(UTC).isoformat()
    try:
        already = await store.ledger_canonical_between("solar", tomorrow_start, tomorrow_end)
    except Exception:
        already = []
        _log.debug("canonical forecast ledger idempotency check failed (non-fatal)", exc_info=True)
    if already:
        if cache_store is not None:
            try:
                await asyncio.to_thread(
                    cache_store.set, dedupe_key, "ledger-present", _CANONICAL_DEDUPE_TTL_SECONDS)
            except Exception:
                _log.debug("canonical forecast dedupe write failed (non-fatal)", exc_info=True)
        if state is not None:
            state["ok"] = True
            state["last_success_date"] = tomorrow.isoformat()
        _log.info("canonical forecast: tomorrow (%s) already has canonical rows — skipping write",
                  tomorrow.isoformat())
        return None
    issued_at = now.astimezone(UTC).isoformat()
    rows = _canonical_ledger_rows(
        issued_at=issued_at, tomorrow=tomorrow, tz=tz, solar_slots=solar_slots,
        solar_source_name=solar_source_name, load_profile=load_profile, band=load_band)
    try:
        await store.ledger_append(rows)
    except Exception:
        # Write failed — do NOT set the dedupe key, so the next cycle retries (until 20:00).
        if state is not None:
            state["ok"] = False
        _log.warning("canonical forecast write failed; will retry until 20:00 local (fail-safe)",
                     exc_info=True)
        return None
    if cache_store is not None:
        try:
            await asyncio.to_thread(
                cache_store.set, dedupe_key, issued_at, _CANONICAL_DEDUPE_TTL_SECONDS)
        except Exception:
            _log.warning("canonical forecast dedupe write failed (non-fatal)", exc_info=True)
    if state is not None:
        state["ok"] = True
        state["last_success_date"] = tomorrow.isoformat()
    _log.info("canonical forecast: wrote %d day-ahead rows (solar+load) for %s",
              len(rows), tomorrow.isoformat())
    return len(rows)


_recorder_died = _task_died("Recorder")


def _spawn_tracked(coro, name: str, task_set: set[asyncio.Task]) -> asyncio.Task:
    """Fire-and-forget a coroutine while keeping a STRONG ref to the task (the event loop keeps
    only a weak one — without this the task can be GC'd mid-run, so a "charge now" control cycle
    silently no-ops). Drop the ref on completion and surface a crash loudly (like the lifespan
    tasks)."""
    task = asyncio.create_task(coro)
    task_set.add(task)
    task.add_done_callback(task_set.discard)
    task.add_done_callback(_task_died(name))
    return task


def _explain_cache_key(reason: str, language: str, model: str) -> str:
    """Stable persistent-cache key for a phrased explanation. Includes model + language so changing
    either refreshes; the (possibly long) reason is hashed to a fixed-size key. No secrets enter it
    — only the deterministic reason, language and model name."""
    raw = f"{model}|{language}|{reason}".encode()
    return "explain:" + hashlib.sha256(raw).hexdigest()


# The in-memory explanation cache only coalesces concurrent/in-flight polls now that the persistent
# store handles reuse across restarts. Bound it so a long-running process can't grow it without
# limit; an evicted entry just costs one cheap persistent-cache lookup next time it's asked for.
_EXPLAIN_MEM_CACHE_MAX = 256


def _bounded_put(cache: dict, key, value, maxn: int) -> None:
    """Insert into an insertion-ordered dict, evicting oldest entries past `maxn` (simple FIFO)."""
    cache[key] = value
    while len(cache) > maxn:
        cache.pop(next(iter(cache)))


# Live meter/SoC reads are deliberately NEVER served from the persistent external cache (Tibber /
# Forecast.Solar / AI) — they must always reflect the hardware. The only caching applied to a live
# read is this short *in-memory* coalescing window, so a single dashboard refresh that fans out to
# several endpoints reads the (slow) battery cluster + meters once instead of many times. It is lost
# on restart (so the first read after a restart is always fresh) and is intentionally brief.
_LIVE_SAMPLE_COALESCE_SECONDS = 30.0

# How much recorded history to show as "actuals" leading into the next-24h plan, so the operator can
# see whether reality is following the plan ("am I on track?"). 3 hours = 12 quarter-hour slots.
RECENT_HOURS = 3

# Plan-provenance line (CLAUDE.md honesty ask): humanized forecast-source class names for
# /api/battery-plan's `provenance.forecast_source`. Keyed on `type(solar_forecast).__name__` — an
# unknown/future adapter class falls back to a plain word-split of the name (see
# _forecast_source_label) rather than leaking raw CamelCase to the UI.
_FORECAST_SOURCE_LABEL: dict[str, str] = {
    "SolcastSource": "Solcast",
    "ForecastSolarSource": "Forecast.Solar",
    "MockSolarForecastSource": "Built-in model",
}

# The scenario/ML "intelligence" layer's honest status for the plan-provenance line (B-79): ems/
# intelligence/planning.py (pessimistic/expected/optimistic scenario planning, E-08) is BUILT but
# NOT WIRED INTO THE LIVE PATH — it does not evaluate, validate, or steer. The status below is
# DERIVED at runtime from an evaluation record (see `_intelligence_status` / `intelligence_box`
# inside create_app), never asserted as a constant, so it can never claim a capability the runtime
# hasn't actually recorded.
_INTELLIGENCE_REASONS = {
    IntelligenceState.NOT_ACTIVE.value: (
        "The scenario/ML intelligence layer is built but not wired into the live path; "
        "the dependable deterministic planner produced this plan."
    ),
    IntelligenceState.SHADOW_EVALUATION.value: (
        "The intelligence layer evaluated this cycle for comparison only — "
        "it did not steer the plan."
    ),
    IntelligenceState.ADVISORY.value: (
        "The intelligence layer produced advice this cycle — "
        "the deterministic planner still steers."
    ),
    IntelligenceState.ACTIVE.value: (
        "The intelligence layer is steering the plan."
    ),
}

# The cluster per-tower mode LABEL→PhysicalMode map + the mode-FAMILY helpers (`_tower_family`,
# `_commanded_family`) moved to ems/control/service.py (B-46, control domain). Imported at the top
# and re-exported here so `_current_mode` and the closure-testing tests keep their import paths.

# --- Unified energy-story slot/totals (shared by the past + next windows so they never drift) ---
_INTENT_ACTION = {
    "grid_charge_to_target": "grid_charge",
    "discharge_for_load": "discharge",
    "export_for_profit": "full_speed_discharge",
    "hold_reserve": "hold",
    "allow_self_consumption": "self_consume",
}


def _action_from_intent(
    intent: object,
    battery_w: float,
    *,
    allow_export_discharge: bool = False,
) -> str:
    """Map planner intent → homeowner action token for Nu/Now + energy-story slots.

    `discharge_for_load` is always vendor AUTO self-consumption → `"discharge"`.
    `export_for_profit` is deliberate max-power grid export → `"full_speed_discharge"`
    (E-11 / SPEC §7.1). `allow_export_discharge` is retained for callers but no longer
    promotes DISCHARGE_FOR_LOAD to full-speed export.
    """
    del allow_export_discharge  # kept for call-site compat; DFL is never promoted
    action = _INTENT_ACTION.get(str(intent), "self_consume")
    # In self-consumption the battery only ever charges from solar surplus (the vendor never
    # grid-charges in this mode — that needs GRID_CHARGE_TO_TARGET), so a charging slot here is a
    # SOLAR charge. Surface it as its own block instead of the generic "use solar first".
    if action == "self_consume" and battery_w < -50.0:
        return "solar_charge"
    return action


def _action_from_battery(battery_w: float, solar_w: float, load_w: float) -> str:
    # What the battery actually did this slot (+discharge / −charge); a small dead-band = idle.
    # A charge is split by its dominant source (grid import vs solar surplus), NOT by whether the
    # grid happened to be importing for the house at the time. Shared with the Sankey (B-27).
    if battery_w < -50.0:
        return charge_kind(battery_w, solar_w, load_w)
    if battery_w > 50.0:
        return "discharge"
    return "idle"


def _matched_solar(recent: list[dict], forecast: dict[int, float]) -> dict | None:
    """Compare only recorded quarters with a corresponding forecast, including real zeroes."""
    pairs = [(slot["solar_w"], forecast[bucket]) for slot in recent
             if (bucket := int(datetime.fromisoformat(slot["start"]).timestamp()) // 900)
             in forecast]
    if not pairs:
        return None
    return {
        "samples": len(pairs),
        "actual_kwh": round(sum(actual for actual, _ in pairs) / 4000, 2),
        "forecast_kwh": round(sum(expected for _, expected in pairs) / 4000, 2),
    }


def _uslot(start, soc, grid, solar, batt, load, price, action) -> dict:
    return {
        "start": start.isoformat(),
        "soc_pct": round(soc, 1) if soc is not None else None,
        "grid_w": round(grid, 1), "solar_w": round(solar, 1), "battery_w": round(batt, 1),
        "load_w": round(load, 1), "eur_per_kwh": price, "action": action,
    }


def _uslot_totals(slots: list[dict]) -> dict:
    """Integrate the unified slots into kWh totals + cost + self-sufficiency (zero-order hold)."""
    def kwh(power_w: float) -> float:
        return power_w * 0.25 / 1000.0

    imp = sum(kwh(max(0.0, s["grid_w"])) for s in slots)
    exp = sum(kwh(max(0.0, -s["grid_w"])) for s in slots)
    load = sum(kwh(s["load_w"]) for s in slots)
    priced = [s for s in slots if s["eur_per_kwh"] is not None]
    cost = sum(
        (kwh(max(0.0, s["grid_w"])) - kwh(max(0.0, -s["grid_w"]))) * s["eur_per_kwh"]
        for s in priced
    )
    ss = min(100.0, (load - imp) / load * 100.0) if load > 0 and load >= imp else None
    cost_eur = round(cost, 2) + 0.0  # +0.0 collapses -0.0 to 0.0 (no "€-0.00")
    socs = [s["soc_pct"] for s in slots if s["soc_pct"] is not None]
    return {
        "import_kwh": round(imp, 2), "export_kwh": round(exp, 2),
        "solar_kwh": round(sum(kwh(s["solar_w"]) for s in slots), 2),
        "charge_kwh": round(sum(kwh(max(0.0, -s["battery_w"])) for s in slots), 2),
        # The charge total, split by source (grid top-up vs solar surplus) using the slot action.
        "grid_charge_kwh": round(
            sum(kwh(max(0.0, -s["battery_w"])) for s in slots if s["action"] == "grid_charge"), 2),
        "solar_charge_kwh": round(
            sum(kwh(max(0.0, -s["battery_w"])) for s in slots if s["action"] == "solar_charge"), 2),
        "discharge_kwh": round(sum(kwh(max(0.0, s["battery_w"])) for s in slots), 2),
        "load_kwh": round(load, 2),
        "grid_cost_eur": cost_eur if priced else None,
        "self_sufficiency_pct": round(ss, 1) if ss is not None else None,
        "soc_start_pct": socs[0] if socs else None,
        "soc_end_pct": socs[-1] if socs else None,
        "soc_min_pct": min(socs) if socs else None,
        "soc_max_pct": max(socs) if socs else None,
    }


# Bump when the finance math changes so completed-day rows cached under the OLD formula are
# recomputed instead of served stale (finding 4). v2 = same-window wear (dis_priced) + price-gate;
# v3 = export credited via the configurable feed-in model (B-05), not always the full spot price.
# v6 = B-36 savings breakdown. #131 (EMS vs AUTO) is per-request only — do NOT bump for it.
_FINANCE_CALC_VERSION = 6  # B-36 savings breakdown (solar / avoided-expensive / battery)
_VS_AUTO_REUSE_SECONDS = 900.0  # how long replayed completed days are reused (90-day comparison)


# The car-charging discharge-session constants + the PURE decision helpers (`_decide_car_command`,
# `_decide_car_session_end`, `_decide_grace_action`) and the thread-safe hysteresis committer
# (`_commit_hysteresis_state`) moved to ems/control/service.py (B-46). They are imported at the top
# and re-exported here (with `_CAR_SESSION_MAX_COMMANDS`) so the car-session tests keep their
# `ems.web.api` import path.


# Strict Content-Security-Policy (design §9): the primary mitigation for the localStorage-held
# bearer token, and cheap because everything is bundled with NO runtime CDN. Each directive earns
# its place:
#   default-src 'self'          — scripts / connect (fetch to same-origin /api) / fonts / workers
#                                 are all same-origin & bundled. No 'unsafe-eval', no inline
#                                 scripts, no external script/connect/font hosts.
#   img-src 'self' data: <osm>  — 'self' for the bundled webp backdrops + favicon, data: for
#                                 inline image URIs, and *.tile.openstreetmap.org for the /setup
#                                 Leaflet map — CLAUDE.md's ONE permitted online resource (OSM tiles
#                                 load as <img>). Nothing else off-origin.
#   style-src 'self' 'unsafe-inline' — the external bundle stylesheet is 'self'; React applies
#                                 inline style ATTRIBUTES at runtime, which style-src-attr blocks
#                                 without 'unsafe-inline'. Style injection is low-risk once
#                                 script-src is locked to 'self' (no script vector), so it's the one
#                                 pragmatic relaxation. (Verified empirically: the full e2e suite
#                                 renders every page under this enforced policy.)
#   object-src 'none' · base-uri 'self' · frame-ancestors 'none' — pure hardening the app never
#                                 needs (no plugins, no <base>, never framed): blocks plugin embeds,
#                                 <base> hijack, and clickjacking.
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "img-src 'self' data: https://*.tile.openstreetmap.org; "
    "style-src 'self' 'unsafe-inline'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "frame-ancestors 'none'"
)
_CSP_HEADER = (b"content-security-policy", CONTENT_SECURITY_POLICY.encode("latin-1"))
# P2 security review, folded in alongside the CSP: two more cheap, no-downside hardening headers
# on the same SPA-shell/static responses. `X-Content-Type-Options: nosniff` stops a browser from
# MIME-sniffing a response into something more executable than its declared Content-Type (defense
# in depth alongside the CSP's script-src 'self'). `Referrer-Policy: same-origin` keeps the full
# URL (which can carry no secrets today, but may carry query params later) off third-party
# `img-src`/link targets — only the OSM tile fetches on /setup are cross-origin, and they get no
# referrer at all under this policy rather than the default browser referrer.
_EXTRA_SECURITY_HEADERS = (
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"same-origin"),
)


class _SecurityHeadersMiddleware:
    """Pure-ASGI CSP + hardening-header injector for the SPA shell + static assets — the only
    responses a browser renders/executes (see `CONTENT_SECURITY_POLICY`). JSON responses under
    `/api/` are deliberately skipped: a CSP (and the nosniff/referrer headers alongside it) is
    meaningless on a JSON body and the API has no HTML/script/style execution surface. Pure-ASGI
    (NOT `@app.middleware`/`BaseHTTPMiddleware` — auth-slice invariant #1) so the override
    endpoint's control cycle is never starved."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http" or scope.get("path", "").startswith("/api/"):
            await self.app(scope, receive, send)
            return

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                # Append rather than replace: static responses never set these headers themselves
                # and /api is excluded above, so there is no existing header to duplicate.
                message["headers"] = [
                    *message.get("headers", []), _CSP_HEADER, *_EXTRA_SECURITY_HEADERS,
                ]
            await send(message)

        await self.app(scope, receive, send_wrapper)


# --- I2 refuse-when-busy self-restart: process-supervisor guard + boot fingerprint ---------------
# Strict truthy allow-list (case-insensitive) — NOT bool(os.getenv(...)), which would treat "0" /
# "false" as supervised. Only under a supervisor (launchd KeepAlive / Docker restart:unless-stopped)
# does a self-SIGTERM come back up; unsupervised, the restart endpoint refuses so we never take the
# process down with nothing to relaunch it.
_SUPERVISED_TRUTHY = frozenset({"1", "true", "yes", "on"})


def _is_supervised() -> bool:
    return os.getenv("EMS_SUPERVISED", "").strip().lower() in _SUPERVISED_TRUTHY


# Restart-tagged settings (connection / meters / battery IPs / dry_run / operational / carbon / …):
# read once at boot, so saving one is a no-op until the process restarts. Sorted for a stable
# fingerprint. `restart_pending` compares the live values against a fingerprint captured AFTER the
# persisted settings load (not the default cache), so it is true exactly when a restart would apply
# a pending change.
_RESTART_TAGGED_KEYS: tuple[str, ...] = tuple(
    sorted(k for k, f in SETTINGS_BY_KEY.items() if f.applies == "restart"))


def _restart_settings_fingerprint(cache: dict[str, Any]) -> str:
    payload = {k: cache.get(k) for k in _RESTART_TAGGED_KEYS}
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def create_app(
    source: Source,
    *,
    dry_run: bool,
    dry_run_block_reason: str | None = None,
    config_dry_run: bool = True,
    # Settings ``control.dry_run`` as resolved at process start (arming is restart-tagged).
    boot_settings_dry_run: bool | None = None,
    # Absolute/relative path to the config.yaml this process loaded — peeked on status/diagnostics
    # so "file already allows live" can be told apart from "file still forces watch-only".
    config_path: str | Path | None = None,
    dev_mode: str,
    tz: ZoneInfo | None = None,
    store: HistoryStore | None = None,
    freshness: FreshnessTracker | None = None,
    recorder: Recorder | None = None,
    price_source: PriceSource | None = None,
    solar_forecast: SolarForecastSource | None = None,
    battery: BatteryDriver | None = None,
    controller: ModeController | None = None,
    control_state_store: ControlStateStore | None = None,
    settings_store: SettingsStore | None = None,
    override_store: SettingsStore | None = None,
    audit_store: AuditStore | None = None,
    auth_store: AuthStore | None = None,
    cache_store: CacheStore | None = None,
    # #224 / epic #222: optional ConsumerPort adapters (mock in tests/dev; ST/HA later).
    consumer_sources: list | None = None,
    control_cycle_seconds: float = 300.0,
    history_retention_days: int = 90,
    history_purge_enabled: bool = True,
    history_backup_keep: int = 7,
    # Exit the process when control+recorder make no progress for this long (launchd restart).
    # 0 disables the stall watchdog (tests). Override: EMS_STALL_EXIT_SECONDS env.
    runtime_stall_exit_seconds: float | None = None,
    web_auth_token: str | None = None,
    static_dir: str | Path | None = None,
    clock: Clock | None = None,
    http_runtime: HttpRuntime | None = None,
    # #501: loopback port for the relay's remote listener and the data dir for its keys and
    # binaries (ems/remote). Either None = remote access not available on this install.
    remote_port: int | None = None,
    remote_data_dir: str | Path | None = None,
    # In-app go-live: whether this boot watches live meters + a real Indevolt + live Tibber
    # (``connection._would_otherwise_arm``). Starts/clears the live-watch clock. None = derive
    # from dev_mode + price source (tests / older callers).
    live_watch_capable: bool | None = None,
    # What boot did about the go-live stamp (connection.enforce_go_live_stamp): audited once.
    go_live_boot_action: str | None = None,
) -> FastAPI:
    application_clock = clock or SystemClock()

    # Appliances insight (#224): mock catalog in mock/replay so the UI has a dry path;
    # live installs stay empty until SmartThings/HA adapters (#225/#226) are wired.
    if consumer_sources is None and dev_mode in ("mock", "replay"):
        from ems.consumers.mock import MockConsumerSource
        consumer_sources = [MockConsumerSource()]
    elif consumer_sources is None:
        consumer_sources = []

    def _now_utc() -> datetime:
        return application_clock.now_utc()

    def _disk_config_dry_run() -> bool | None:
        """On-disk yaml watch-only floor for this install, or None if path missing/unreadable."""
        if not config_path:
            return None
        return yaml_forces_watch_only(config_path)

    def _arming_watch_kwargs() -> dict[str, object]:
        """Shared boot-vs-disk / restart-pending context for status + diagnostics copy."""
        return {
            "disk_config_dry_run": _disk_config_dry_run(),
            "boot_settings_dry_run": boot_settings_dry_run,
            "restart_pending": _restart_pending(),
        }

    # Cap LLM chat cost/abuse: per authenticated user (or client host when legacy token mode).
    _chat_limiter = FixedWindowRateLimiter(max_calls=30, window_seconds=60.0)

    def _effective_web_token() -> str | None:
        """The access token that must be presented for writes, or None if writes are open. The
        UI-set token (settings store, web.auth_token) takes precedence over the EMS_WEB_TOKEN env
        seed — so access can be configured entirely from the UI. Read at request time so a
        just-saved token takes effect without a restart."""
        ui_tok = (settings_cache.get("web.auth_token") or "").strip()
        return ui_tok or web_auth_token

    async def _audit_auth(event: str, summary: str, **detail: object) -> None:
        """Best-effort "auth"-category audit (design §6), shared by routes/auth.py and
        routes/users.py through `AppContext.audit_auth` (both were near-verbatim closures before
        this hoist). Payload carries usernames / ids / roles / token NAMES only — NEVER passwords,
        raw tokens, or hashes. Fail-safe: a transient audit-store error must never break the auth
        flow it is recording."""
        if audit_store is None:
            return
        try:
            await audit_store.append(datetime.now(UTC).isoformat(), "auth", summary,
                                     {"event": event, **detail})
        except Exception:
            _audit_log.warning("auth audit append failed (non-fatal): %s", event, exc_info=True)

    def _authorized(request: Request) -> bool:
        """True if the request may mutate. When no token is configured, writes are open (dev/LAN
        default); otherwise an `Authorization: Bearer <token>` must match (constant-time)."""
        required = _effective_web_token()
        if required is None:
            return True
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        try:
            return scheme == "Bearer" and secrets.compare_digest(token, required)
        except TypeError:
            # compare_digest raises on non-ASCII str; treat as a clean 401, never a 500.
            return False

    def _auth_error() -> JSONResponse:
        return JSONResponse({"detail": "unauthorized — set an access token"}, status_code=401)

    def _forbidden_error() -> JSONResponse:
        return JSONResponse({"detail": "forbidden"}, status_code=403)

    def _onboarding_required_error() -> JSONResponse:
        return JSONResponse({"detail": "onboarding_required"}, status_code=409)

    def _service_unavailable_error() -> JSONResponse:
        # Fail safe/deny, never open (CLAUDE.md): a transient DB error resolving the principal
        # must not become an uncaught 500 — nor silently let the request through.
        return JSONResponse({"detail": "auth temporarily unavailable"}, status_code=503)

    # #503: paired phones (ems/remote/devices.py), in the auth database next to the users.
    device_store = DeviceStore(auth_store.db_path) if auth_store is not None else None

    async def _remote_resolve(token: str, scope, body: bytes | None = None) -> Any:
        """The remote listener's credential check: only a signed device token (ADR "Remote session
        policy"); raises DeviceAuthError with the reason for a refused device request."""
        headers = Headers(scope=scope)
        if device_store is None or SIGNATURE_HEADER not in headers:
            return None
        return await device_store.authenticate(token, scope, headers, body)

    async def _resolve_principal(request: Request):
        """Resolve the Authorization: Bearer <token> to a Principal, or None when there is no auth
        store, no bearer token, or the token doesn't resolve. Used by the identity gate below."""
        if auth_store is None:
            return None
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if scheme != "Bearer" or not token:
            return None
        if request.scope.get("ems_remote"):  # the remote gate already checked the signature
            return request.scope.get("ems_device_principal")
        # #503: a signed request is a paired phone's device token (docs/remote-pairing.md). Its
        # refusal reason (revoked, expired, bad signature + server time) is kept for the 401.
        if device_store is not None and SIGNATURE_HEADER in request.headers:
            try:
                device = await device_store.authenticate(
                    token, request.scope, request.headers,
                    request.scope.get("ems_signed_body"))
            except DeviceAuthError as exc:
                request.scope["ems_device_error"] = exc
                return None
            if device is not None:
                return device
        return await auth_store.resolve(token)  # not a device token: any other credential
    # In-memory effective-settings cache (defaults until the store loads in lifespan). Sync
    # endpoints read this; POST /api/settings refreshes it. Mutated in place (never rebound).
    settings_cache: dict[str, Any] = effective_settings({})
    # Keep the shared control state distinct from the AppContext created below so
    # all closures and ControlService read the same probe result.
    control_ctx = ControlContext()
    override_box = control_ctx.override_box
    must_charge_box = control_ctx.must_charge_box
    goal_lock = asyncio.Lock()
    goal_tasks: set[asyncio.Task] = set()
    _OV_INTENT, _OV_EXP = "override.intent", "override.expires_at"
    # Kept here only for the lifespan's boot-time seed of the hysteresis state (§8.4 / B-15); the
    # read-modify-write + persist now lives in ControlService.commit_hysteresis (B-46 stage 2).
    _hysteresis_box = control_ctx.hysteresis_box
    _drift_box = control_ctx.drift_box  # cluster-drift dedup — also read by /api/diagnostics
    _override_tasks = control_ctx.override_tasks  # strong refs to override-triggered control cycles
    # Sky cloud-cover cache: Open-Meteo is polled at most every 15 min (best-effort) for the sky.
    _sky_box: dict[str, Any] = {"cc": None, "at": None}
    # Last scheduled-backup outcome (SPEC §11 durability), surfaced in /api/diagnostics so a
    # silently-failing backup is VISIBLE. Mutated in place by _run_backup in the maintenance loop.
    # Last scheduled-backup outcome (SPEC §11 durability), surfaced in /api/diagnostics so a
    # silently-failing backup is VISIBLE. Mutated in place by _run_backup in the maintenance loop.
    _backup_state: dict[str, Any] = {
        "last_backup_ts": None, "last_backup_ok": None,
        "last_backup_size": None, "backups_kept": 0, "second_ok": None,
    }
    # Last 18:00 canonical-forecast job outcome (design §4.3), surfaced in /api/diagnostics
    # alongside the backup state — the job is otherwise invisible when dead (a gap only shows up
    # much later, in forecasts.csv or the accuracy surfaces). Mutated in place by
    # _run_canonical_forecast; `ok=False` covers both a failed write and a day that closed (past
    # 20:00) without ever succeeding.
    _canonical_forecast_state: dict[str, Any] = {
        "last_success_date": None, "last_attempt_iso": None, "ok": None,
    }
    # Issue #128: per-device unreachable incident state (P1 + battery). Survives restart by
    # rehydrating from the notifications table on the first detector cycle — no new table.
    _device_unreachable_state: dict[str, DeviceUnreachableState] = {}
    _not_following_state = NotFollowingState()
    _device_unreachable_restored = False
    # Store-health escalation (B-49): in-memory per-day dedupe for the `store_unhealthy` alert. Kept
    # in memory (not the store's dedupe) so it stays robust even when the store is the dead thing.
    _store_unhealthy_state: dict[str, Any] = {"alerted_date": None}
    _disk_state: dict[str, Any] = {"free_bytes": None, "low": None, "alerted": False}
    _control_silence_state: dict[str, Any] = {"since": None, "restored": False}
    # Notification outbox (B-20): built from the SAME history store + the live settings cache, so
    # a just-saved ntfy url/topic applies to the very next send without a restart. None when no
    # store is configured (e.g. some unit tests) — _run_backup treats a None notifier as a no-op.
    # Shared-client POST when http_runtime is wired (best_effort profile).
    notifier = (
        Notifier(
            store, settings_cache,
            post=make_bytes_post(http_runtime, "best_effort") if http_runtime is not None else None,
        )
        if store is not None else None
    )

    def _apply_control_settings() -> None:
        """Push the control.* settings onto the live controller (preserves its switch counters)."""
        if controller is None:
            return
        from ems.control.service import apply_control_settings
        apply_control_settings(controller, settings_cache)

    def _apply_site_settings() -> None:
        """Push the site.* array settings onto the solar forecast source so the forecast responds
        live. Gated on an explicit opt-in marker so we never clobber a real adapter that happens
        to expose kwp/tilt/azimuth for its own purpose (it sets _ems_site_configurable=False)."""
        if solar_forecast is None or not getattr(
            solar_forecast, "_ems_site_configurable", False
        ):
            return
        for attr in ("kwp", "tilt", "azimuth"):
            setattr(solar_forecast, attr, settings_cache[f"site.{attr}"])

    # The AI explainer. OFF by default → TemplateExplainer (returns the deterministic reason
    # verbatim, never fails). Rebuilt in place from settings on save. `cache` memoises the phrasing
    # per (reason, language) so a 5 s dashboard poll never re-hits the LLM — only a CHANGED reason
    # does, keeping calls to a handful a day (and cost to cents).
    explainer_box: dict[str, Any] = {"ex": TemplateExplainer(), "cache": {}}
    # Latest AI second-opinion (advisory review of the plan), surfaced read-only in the UI.
    validation_box: dict[str, Any] = {"latest": None}
    # Latest scenario/ML intelligence-layer evaluation record (B-79) — the runtime seam for
    # _intelligence_status. Empty until something actually records an evaluation (E-08 work);
    # exposed on app.state (once `app` exists, below) so both the runtime and tests can populate it.
    intelligence_box: dict[str, Any] = {"latest": None}

    def _apply_explainer_settings() -> None:
        """(Re)build the explainer from the settings cache. external_llm needs a key; otherwise we
        stay on the offline template. Privacy/fail-safe live in ExternalLlmExplainer itself."""
        s = settings_cache
        explainer_box["cache"] = {}  # settings changed → drop memoised phrasings
        if s.get("explainer.mode") == "external_llm" and s.get("explainer.api_key"):
            chat_post = make_openai_chat_post(
                s["explainer.base_url"], s["explainer.api_key"],
                timeout=float(s["explainer.timeout_seconds"]),
            )
            explainer_box["ex"] = ExternalLlmExplainer(
                chat_post, model=s["explainer.model"], language=s["explainer.language"],
                max_tokens=int(s["explainer.max_tokens"]),
            )
        else:
            explainer_box["ex"] = TemplateExplainer()

    def _explainer_active() -> bool:
        return isinstance(explainer_box["ex"], ExternalLlmExplainer)

    async def _explain(reason: str, facts: dict) -> dict:
        """Phrase a deterministic reason via the active explainer. Two cache layers, so an identical
        decision is explained at most once: an in-memory Task cache per (reason, language) coalesces
        concurrent polls into ONE in-flight call, and a persistent SQLite cache (keyed by
        model|language|reason) means a restart doesn't re-spend tokens re-explaining the same
        decision. Only real LLM answers are persisted — template/error fallbacks are not, so AI
        retries next time. Always falls back to the verbatim reason."""
        if not reason or not _explainer_active():
            return {"text": reason, "source": "template"}
        lang = settings_cache.get("explainer.language", "English")
        key = (reason, lang)
        cache = explainer_box["cache"]
        if key not in cache:
            async def _run() -> dict:
                ckey = _explain_cache_key(reason, lang, settings_cache.get("explainer.model", ""))
                if cache_store is not None:
                    try:
                        hit = await asyncio.to_thread(cache_store.get, ckey)
                    except Exception:
                        _log.debug("explanation cache read failed (non-fatal)", exc_info=True)
                        hit = None
                    if hit:
                        try:
                            return json.loads(hit)
                        except (ValueError, TypeError):
                            _log.debug("cached explanation unreadable (non-fatal)", exc_info=True)
                            pass  # corrupt entry → fall through and regenerate
                try:
                    expl = await asyncio.to_thread(explainer_box["ex"].explain, reason, facts)
                    out = {"text": expl.text, "source": expl.source}
                except Exception:
                    _log.debug("explainer failed; using template (non-fatal)", exc_info=True)
                    return {"text": reason, "source": "template"}
                if cache_store is not None and out["source"] == "external_llm":
                    ttl = float(settings_cache.get("explainer.cache_hours", 168.0)) * 3600.0
                    if ttl > 0:
                        try:
                            await asyncio.to_thread(
                                cache_store.set, ckey, json.dumps(out), ttl
                            )
                        except Exception:
                            _log.debug("explanation cache write failed (non-fatal)", exc_info=True)
                            pass  # cache write is best-effort; never fail the request over it
                return out
            _bounded_put(cache, key, asyncio.ensure_future(_run()), _EXPLAIN_MEM_CACHE_MAX)
        return await cache[key]

    site_tz = tz or ZoneInfo("UTC")
    if notifier is not None:
        notifier.tz = site_tz  # per-phone quiet hours are local times
        notifier._now = _now_utc

    def _effective_floor_soc() -> float:
        from ems.battery_limits import effective_floor_from_settings

        return effective_floor_from_settings(
            settings_cache, capability=control_ctx.capability,
        )

    def _battery_floor_payload() -> dict[str, float]:
        from ems.battery_limits import device_min_target_soc, effective_floor_from_settings

        cap = control_ctx.capability
        reserve = float(settings_cache["battery.min_reserve_soc"])
        return {
            "effective_floor_soc": effective_floor_from_settings(
                settings_cache, capability=cap,
            ),
            "reserve_setting_soc": reserve,
            "device_min_target_soc": device_min_target_soc(cap),
        }
    # RSS sampler (B-80): samples process memory every 60 s so a slow leak is visible in
    # /api/diagnostics.perf, not just at OOM. Task is created in the lifespan; ref so the
    # finally block can await its stop().
    rss_sampler_ref: dict[str, Any] = {"sampler": None}

    async def _apply_battery_power_settings() -> None:
        """Keep the live driver's advertised capability aligned with battery.* power settings.

        `configure_power_limits` is a required BatteryDriver port member (#139) — call it
        directly (no getattr duck-typing). An adapter without it fails conformance.
        """
        if controller is None:
            return
        controller.driver.configure_power_limits(
            max_charge_w=settings_cache["battery.max_charge_w"],
            max_discharge_w=settings_cache["battery.max_discharge_w"],
        )
        try:
            control_ctx.capability = await asyncio.to_thread(controller.driver.probe)
        except Exception:
            _log.debug("battery capability probe failed (non-fatal)", exc_info=True)
            control_ctx.capability = None

    # B-46 stage 2: the coalesced live reads (_current_sample/_soc/_towers/_mode/_battery_reachable/
    # _car_charging), the config builders (_planner_cfg[_from]/_night_target_soc/_summer_cfg/
    # _adaptive_cfg/_load_by) and the strategy resolution (_strategy_inputs/_commit_hysteresis/
    # _resolve_strategy/_active_strategy) — plus the car-charging guard — moved INTO ControlService
    # as methods (their primary caller is the control cycle). They are aliased back to these names
    # just after the service is constructed, so every endpoint keeps calling them unchanged.

    # The async projection shares its learned load profile with the planner and car
    # prediction so neither needs a separate database read.
    _load_profile_box = control_ctx.load_profile_box

    def _ensure_load_profile(now: datetime) -> object:
        """Seed an enhanced load profile before cold `_current_plan` calls (diagnostics / reason).

        `/api/battery-plan` learns the profile inside `_forward_projection` and only then builds
        `decision_reason` via `_decision_reason_dict`, which reuses the memoized plan (#87) with
        that profile. Cold `/api/diagnostics` used to plan with `profile=None` (flat overnight
        fallback), so `chosen_window` could disagree between the two surfaces on the same tick.
        Seed the same enhanced builder (empty history → fallback shape) before planning when
        nothing is cached. Does **not** invalidate the plan memo: if a plan was already built
        this cycle, endpoints must keep sharing it (#87 / #180); the profile feeds the next miss.
        """
        existing = _load_profile_box.get("profile")
        if existing is not None:
            return existing
        fallback_w = settings_cache["battery.overnight_load_kwh"] * 1000.0 / 12.0
        profile = build_load_profile(
            [],
            site_tz,
            fallback_w=fallback_w,
            enhanced=True,
            as_of=now,
        )
        _load_profile_box["profile"] = profile
        # Do not invalidate a memoized plan here: if a plan was already built this cycle,
        # endpoints must keep sharing it (#87 / #180). Profile feeds the next cache miss.
        return profile

    async def _audit_decision_loop(stop: asyncio.Event) -> None:
        """Record a plan/mode decision whenever it CHANGES (deduped) — a faithful, compact history
        in ANY mode. Advisory + off the control path: it only reads/previews, never writes the
        battery. Seeds the last mode from the latest audit entry so a restart never double-logs."""
        last_mode = await audit_store.last_decision_mode()
        while True:
            try:
                await asyncio.wait_for(stop.wait(), timeout=control_cycle_seconds)
                return
            except TimeoutError:
                pass
            try:
                from ems.runtime.heartbeat import touch_control
                touch_control()
            except Exception:
                pass
            try:
                now = datetime.now(UTC)
                intent, reason, override_active, tgt, pw, _val, car_action = (
                    await asyncio.to_thread(_effective_intent, now))
                if intent is None:
                    continue
                car_session = car_action is not None and car_action.action == "discharge"
                d = await asyncio.to_thread(
                    controller.preview, intent, now, target_soc=tgt, power_w=pw,
                    car_session=car_session,
                )
                mode = str(d.desired_mode)
                if mode == last_mode:
                    continue
                last_mode = mode
                # HONESTY: this logs the EMS's DECISION (a read-only preview), not a confirmed
                # device write — "Commanding", never "Set". Whether the battery actually obeyed is
                # shown live per-tower on the dashboard battery card (and a non-following tower is
                # the bug to look for on a cluster).
                verb = "Would set" if dry_run else "Commanding"
                # Plan + preview are CPU/IO bound — keep them off the event loop (same pattern as
                # `_effective_intent` / `controller.preview` above).
                structured = await asyncio.to_thread(_decision_reason_dict, now)
                detail = {
                    "intent": str(intent), "desired_mode": mode, "reason": reason,
                    "override": override_active, "decided_only": True, "dry_run": dry_run,
                    # B-74 / #84 slice 2: same reason object as /api/battery-plan.
                    "decision_reason": structured,
                }
                await audit_store.append(
                    now.isoformat(), "battery_decision",
                    f"{verb} battery → {mode} — {reason}",
                    detail,
                )
                _log.info("%s", format_reason_log_line(structured))
            except Exception:
                _log.exception("decision audit failed; will retry next cycle (fail-safe)")

    async def _ai_validation_loop(stop: asyncio.Event) -> None:
        """Scheduled, advisory AI review of the plan. Interval = explainer.validate_hours (re-read
        each cycle so it's live-tunable; 0 = off → idle-poll every 6 h). Off the control path."""
        while True:
            hours = float(settings_cache.get("explainer.validate_hours", 0) or 0)
            timeout = hours * 3600 if hours > 0 else 6 * 3600
            try:
                await asyncio.wait_for(stop.wait(), timeout=timeout)
                return
            except TimeoutError:
                pass
            # Housekeeping for a 24/7 process that rarely restarts: drop expired cache rows so the
            # table can't accumulate stale explanation/price/forecast snapshots indefinitely.
            if cache_store is not None:
                try:
                    await asyncio.to_thread(cache_store.purge_expired)
                except Exception:
                    _log.debug("external cache purge failed (non-fatal)", exc_info=True)
            if float(settings_cache.get("explainer.validate_hours", 0) or 0) > 0:
                await _run_validation()  # already guarded + never raises

    async def _maintenance_step(
        step: str,
        coro: Any,
        *,
        budget_key: str,
    ) -> bool:
        """Run one maintenance awaitable with a hard timeout (PERF_BUDGETS). On overrun: log and
        return False so the next daily cycle retries — never wedge the event loop on VACUUM."""
        from ems.perf import PERF_BUDGETS

        limit_s = PERF_BUDGETS.get(budget_key, 600_000) / 1000.0
        try:
            await asyncio.wait_for(coro, timeout=limit_s)
            return True
        except TimeoutError:
            _log.warning(
                "history maintenance: %s exceeded %.0fs budget; skipping (retry tomorrow)",
                step,
                limit_s,
            )
            return False

    async def _maintenance_loop(stop: asyncio.Event) -> None:
        """Daily history maintenance for a 24/7 install: purge rows past the retention window,
        truncate the WAL / reclaim freed space, and take a rotated online DB backup (SPEC §11).
        Runs once at boot, then every 24 h. Best-effort — a busy DB just retries tomorrow.
        retention_days <= 0 keeps everything (purge skipped); backup_keep <= 0 disables backups."""
        first = True
        while True:
            if not first:
                try:
                    await asyncio.wait_for(stop.wait(), timeout=24 * 3600)
                    return
                except TimeoutError:
                    pass
            first = False
            try:
                if history_purge_enabled and history_retention_days > 0:
                    cutoff = (_now_utc()
                              - timedelta(days=history_retention_days)).isoformat()

                    async def _purge(*, _cutoff: str = cutoff) -> None:
                        deleted = await store.purge_older_than(_cutoff)
                        if deleted:
                            _log.info(
                                "history retention: purged %d rows older than %d days",
                                deleted,
                                history_retention_days,
                            )

                    await _maintenance_step(
                        "raw_retention_purge", _purge(), budget_key="maintenance.materialize",
                    )
                await _maintenance_step(
                    "wal_maintain", store.maintain(), budget_key="maintenance.maintain",
                )
                # Rollups (observations / daily_energy / finance) live in `_rollup_loop` on main —
                # do not re-materialize them here.
                obs_cutoff = (_now_utc()
                              - timedelta(days=OBSERVATION_RETENTION_DAYS)).isoformat()

                async def _purge_obs(*, _obs_cutoff: str = obs_cutoff) -> None:
                    purged = await store.purge_observations_older_than(_obs_cutoff)
                    if purged:
                        _log.info(
                            "observation retention: purged %d rows older than %d days",
                            purged,
                            OBSERVATION_RETENTION_DAYS,
                        )

                await _maintenance_step(
                    "observation_retention_purge", _purge_obs(),
                    budget_key="maintenance.materialize",
                )
                # Prediction ledger shares the 400-day horizon (purged by target_start, symmetric
                # with observations — a forecast is only scorable against an actual we still keep).
                nowcast_cutoff = (_now_utc() - timedelta(days=60)).isoformat()

                async def _purge_ledger(
                    *,
                    _obs_cutoff: str = obs_cutoff,
                    _nowcast_cutoff: str = nowcast_cutoff,
                ) -> None:
                    purged_ledger = await store.purge_ledger_older_than(
                        _obs_cutoff, nowcast_cutoff_iso=_nowcast_cutoff,
                    )
                    if purged_ledger:
                        _log.info(
                            "forecast ledger retention: purged %d rows older than %d days",
                            purged_ledger,
                            OBSERVATION_RETENTION_DAYS,
                        )

                await _maintenance_step(
                    "forecast_ledger_purge", _purge_ledger(),
                    budget_key="maintenance.materialize",
                )
            except Exception as exc:
                _log.warning("history maintenance failed (%s: %s); retrying next cycle",
                             type(exc).__name__, exc)
            # Full integrity check once a day; request paths only use the cheap probe.
            if not await _run_integrity_check(store, notifier):
                continue
            # Backup is its OWN best-effort step (never raises): a failed backup must not skip the
            # retention/WAL work above, nor vice-versa. Runs after maintain() so it snapshots the
            # freshly-checkpointed DB.
            await _maintenance_step(
                "backup",
                _run_backup(
                    store, store.db_path, history_backup_keep, _backup_state, notifier,
                    second_folder=str(
                        settings_cache.get("history.second_backup_folder") or "").strip(),
                ),
                budget_key="maintenance.backup",
            )

    async def _rollup_loop(stop: asyncio.Event) -> None:
        """Catch up at boot and at 00:10 site time, independently of maintenance."""
        while not stop.is_set():
            try:
                await catch_up_rollups(
                    store, _now_utc().astimezone(site_tz),
                    cadence_seconds=_sample_cadence_seconds(),
                    ensure_finance=_ensure_day_finance,
                )
            except Exception as exc:
                _log.warning("rollup catch-up failed (%s: %s); retrying at next local 00:10",
                             type(exc).__name__, exc)
            seconds = seconds_until_next_rollup(_now_utc().astimezone(site_tz))
            if await _wait_for_rollup_tick(stop, seconds):
                return

    async def _shutdown_restore() -> None:
        """Graceful-shutdown safety (SPEC §6.5 / runbook): in operational mode, hand the battery
        back to its safe vendor mode before exiting, so an upgrade/reboot/launchd restart can't
        leave it in a forced charge/hold/discharge. Bounded + best-effort — a slow or offline
        device can never hang shutdown — and the outcome is audited."""
        # `armed` is required on the BatteryDriver port (#127 / epic #111 I5) — no getattr default.
        # An adapter without `armed` fails conformance (isinstance) rather than silently skipping.
        if dry_run or controller is None or not controller.driver.armed:
            return
        # Freeze admission before inspecting state: an outstanding write may still be transitioning
        # away from AUTO even though last_confirmed_action has not changed yet.
        control.mark_draining()
        last = controller.last_confirmed_action
        if (last is None or last is PhysicalMode.AUTO) and control.writer_registry_empty():
            return
        # Prefer the mode the battery had before EMS took control, but NEVER restore into a forced
        # energy flow — fall back to AUTO (vendor self-consumption / P1-zeroing), the safe default.
        target = controller.original_vendor_mode or PhysicalMode.AUTO
        if target in (PhysicalMode.CHARGE, PhysicalMode.DISCHARGE):
            target = PhysicalMode.AUTO
        # B-89: stop routine admission and supersede not-yet-entered routine work before restoring.
        # An already-running driver call cannot be killed; restore_for_shutdown waits behind it and
        # writes last through the same physical command fence.
        ok = False
        try:
            ok = await asyncio.wait_for(
                asyncio.to_thread(control.restore_for_shutdown, target, 120.0), timeout=125.0)
        except Exception as exc:
            _log.warning("shutdown restore failed (%s: %s)", type(exc).__name__, exc)
        if ok and target is PhysicalMode.AUTO:
            # Reconcile the persisted control state so the NEXT process boots with
            # last_confirmed_action=AUTO — otherwise the refuse-when-busy restart gate (I2) would
            # sit at 409 forever after this external/deploy restart even though the battery is
            # confirmed-safe (an AUTO-desired cycle is idempotent and never rewrites the field).
            # #177: do NOT clear an active GRID_CHARGE commitment here — shutdown_restore → AUTO
            # is correct fail-safe (#127), but the cheap-window contract must survive for resume
            # (or an explicit abort reason) on the next boot.
            try:
                controller.note_confirmed_auto()
            except Exception:
                _log.debug("shutdown-restore state reconcile failed (non-fatal)", exc_info=True)
        if audit_store is not None:
            try:
                from ems.control.charge_commitment import shutdown_preserve_reason

                preserve = shutdown_preserve_reason(
                    getattr(controller, "charge_commitment", None) if controller else None)
                detail = {"target": target.value, "confirmed": ok}
                note = (
                    f"Graceful shutdown — restored battery to {target.value} "
                    f"({'confirmed' if ok else 'UNCONFIRMED — verify the device'})"
                )
                if preserve:
                    note = f"{note}. {preserve}"
                    detail["charge_commitment"] = "preserved_for_resume"
                await audit_store.append(
                    datetime.now(UTC).isoformat(), "shutdown_restore", note, detail,
                )
            except Exception:
                _log.warning("shutdown-restore audit append failed (non-fatal)", exc_info=True)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        # Shared outbound client: install as process default for module helpers (explainer /
        # one-shot fallbacks) for the lifetime of this app instance only.
        if http_runtime is not None:
            from ems.http_client import set_default_runtime

            set_default_runtime(http_runtime)
        # Guarantee the schema exists before anything touches the DB (no caller footgun).
        if store is not None:
            await store.init()
        if settings_store is not None:
            await settings_store.init()
            # In-place update ONLY (never clear()+update): effective_settings always returns the
            # FULL keyset (defaults ∪ valid overrides), so no key ever disappears and a threadpool
            # GET can never observe a missing key. clear()+update() briefly exposed an empty dict
            # between the two statements → KeyError/500 for a concurrent reader.
            stored_settings = await settings_store.all()
            migration_writes = settings_migration_writes(stored_settings)
            migration_writes.update(saldering.tax_migration_writes(stored_settings))
            if migration_writes:
                await settings_store.set_many(migration_writes)
                stored_settings = await settings_store.all()
            settings_cache.update(effective_settings(stored_settings))
            from ems.house_layout import KEY as house_key
            from ems.house_layout import Layout

            try:
                active = stored_settings.get(house_key, {}).get("active")
                ctx.house_layout = Layout.model_validate(active) if active else None
            except (ValueError, AttributeError):
                _log.warning("Invalid home layout. Ignoring optional car circuit details.")
            _raw_dry_run_reviewed = stored_settings.get("trading.dry_run_reviewed_at")
            if _raw_dry_run_reviewed is not None:
                settings_cache["trading.dry_run_reviewed_at"] = _raw_dry_run_reviewed
            from ems.settings import live_mock_forecast_in_use

            if live_mock_forecast_in_use(solar_forecast, settings_cache, dev_mode):
                _log.warning(
                    "live install still using built-in demo solar forecast — "
                    "switch provider in Settings and restart EMS (#242)"
                )
            _apply_control_settings()
            _apply_site_settings()
            _apply_explainer_settings()
            await _apply_battery_power_settings()
        # I2: capture the restart-tagged fingerprint AFTER persisted settings are loaded (not the
        # default cache), so `restart_pending` is true exactly when a saved-but-not-yet-applied
        # restart-tagged setting differs from what this process booted with.
        _app.state.restart_fingerprint = _restart_settings_fingerprint(settings_cache)
        if override_store is not None:
            await override_store.init()
            stored = await override_store.all()
            override_box["ov"] = override_from_stored(
                stored.get(_OV_INTENT), stored.get(_OV_EXP)
            )
            must_charge_box["rec"] = must_charge_from_stored(stored)
            saved = progress.restore(stored.get(progress.KEY), must_charge_box["rec"], _now_utc())
            must_charge_box["progress"] = saved
            if saved and must_charge_box["rec"]:
                must_charge_box["rate_w"] = saved.get("rate_w")
            _saldering_box["switched_at"] = stored.get(saldering.SWITCHED_AT_KEY)
            _saldering_box["switched_from"] = stored.get(saldering.SWITCHED_FROM_KEY)
            # In-app go-live: start (or clear) the live-watch clock for this boot.
            try:
                capable = (
                    live_watch_capable if live_watch_capable is not None
                    else _boot_live_capable()
                )
                value, changed = go_live.next_watch_since(
                    stored.get(go_live.LIVE_WATCH_SINCE_KEY),
                    live_capable=capable, now=_now_utc(),
                )
                if changed:
                    if value is None:
                        await override_store.delete(go_live.LIVE_WATCH_SINCE_KEY)
                    else:
                        await override_store.set_many({go_live.LIVE_WATCH_SINCE_KEY: value})
                _live_watch_box["since"] = go_live.parse_watch_since(value)
            except Exception:  # never block boot on the go-live clock; gate stays closed
                _log.exception("go-live watch clock update failed")
                _live_watch_box["since"] = None
        if audit_store is not None:
            await audit_store.init()
            if go_live_boot_action in ("revert", "grandfather", "error"):
                summary = {
                    "revert": "Watch only reset to ON at startup: it was OFF without a confirmed "
                              "go-live (use Manage → Go live)",
                    "grandfather": "Go-live recorded at startup for an install that was already "
                                   "live via config.yaml (control.dry_run: false)",
                    "error": "Go-live check failed at startup — watch-only for this boot",
                }[go_live_boot_action]
                try:
                    await audit_store.append(
                        _now_utc().isoformat(), "config_change", summary,
                        {"event": f"go_live_boot_{go_live_boot_action}"},
                    )
                except Exception:
                    _log.exception("go-live boot audit failed")
        if auth_store is not None:
            await auth_store.init()
            _app.state.users_exist = (await auth_store.user_count()) > 0
        else:
            _app.state.users_exist = True  # no auth store → legacy behaviour, nothing to onboard
        if cache_store is not None:
            await asyncio.to_thread(cache_store.init)
            # One-off housekeeping at boot so the cache table can't grow without bound.
            await asyncio.to_thread(cache_store.purge_expired)
            # Restore the seasonal-transition hysteresis counter (§8.4 / B-15) so a restart doesn't
            # reset a pending switch. Absent/expired ⇒ a fresh state = today's instantaneous pick.
            try:
                raw = await asyncio.to_thread(cache_store.get, HYSTERESIS_KEY)
                _hysteresis_box["state"] = HysteresisState.from_json(raw)
            except Exception:
                _log.debug("hysteresis state restore failed (non-fatal)", exc_info=True)
        # If no settings store exists, still probe once so the §8.11 validator can sanity-check
        # requested power without a networked probe per decision. Normal startup already probes via
        # _apply_battery_power_settings(), after applying battery.* power settings to the driver.
        if controller is not None and control_ctx.capability is None:
            try:
                control_ctx.capability = await asyncio.to_thread(controller.driver.probe)
            except Exception:
                _log.debug("battery capability probe at startup failed (non-fatal)", exc_info=True)
                pass  # unreachable battery → leave None; the validator just skips that warn-check
        # Start the read-only sense loop / recorder (SPEC §5.3). Take one awaited startup
        # sample so /api/series and /api/freshness are populated deterministically, then
        # run the periodic loop in the background.
        stop = asyncio.Event()
        task = None
        if recorder is not None:
            try:
                await recorder.record_now()
            except Exception:
                _log.warning("initial recorder sample failed (non-fatal)", exc_info=True)
                pass  # fail-safe: a bad first read must not block startup
            task = asyncio.create_task(recorder.run(stop))
            task.add_done_callback(_recorder_died)
        # The control loop (battery writes) runs ONLY in operational mode (not dry_run). In dry-run
        # it is never started, so the dashboard previews but the battery is never touched.
        goal_task = asyncio.create_task(_goal_loop(stop)) if override_store else None
        from ems.chargers import configured_monitor
        from ems.charging_costs import configured_report
        from ems.tibber_trial import ACTIVE_KEY, KEY, ParallelTrial
        from ems.vehicles import configured_vehicle
        from ems.web.routes.peblar import monitor_options

        car_history = store if (settings_cache.get("meters.car_ip") or "").strip() else None
        _app.state.ev_comparison = ParallelTrial(
            stored.get(KEY) if override_store else None,
            stored.get(ACTIVE_KEY) if override_store else None,
        )
        ctx.charge_profile = lambda at: _app.state.ev_comparison.learning(
            ctx, getattr(_app.state, "charger", None), at
        )
        _app.state.installation_live = dev_mode == "live" and settings_store is not None
        _app.state.peblar_live = _app.state.installation_live
        charger_task = report_task = None
        charger_stop = asyncio.Event()

        async def stop_charger():
            charger_stop.set()
            if report_task is not None:
                report_task.cancel()
                with suppress(asyncio.CancelledError, Exception):
                    await report_task
            if charger_task is not None:
                with suppress(asyncio.CancelledError, Exception):
                    await charger_task

        def request_capture():
            _app.state.ev_comparison.request_capture(settings_cache, _app.state.charger)

        def observe_start(monitor, now, unknown):
            if (settings_cache.get("ev.tibber_smart_charging")
                    and settings_cache.get("ev.advice_enabled")):
                _app.state.ev_comparison.observe_start(monitor, now, unknown)

        async def replace_charger(values, initial=None):
            nonlocal charger_task, report_task, charger_stop
            charger = configured_monitor(
                dev_mode, override_store, car_history, **monitor_options(values)
            )
            if initial and (charger is None or charger.reader is None):
                raise RuntimeError("Could not activate charger monitor")
            report = configured_report(charger, site_tz, settings_cache, _day_export_model)
            await stop_charger()
            charger_stop = asyncio.Event()
            if charger and initial:
                charger.latest, charger.at = initial
            _app.state.charger = charger
            if charger:
                charger.on_connected = request_capture
                charger.on_start = observe_start
            _app.state.charge_report = report
            ctx.charger_snapshot = charger.snapshot if charger else None
            charger_task = asyncio.create_task(charger.run(charger_stop)) if charger else None
            report_task = asyncio.create_task(report.run(charger_stop)) if report else None

        _app.state.replace_charger = replace_charger
        await replace_charger(stored_settings if settings_store is not None else {})
        ctx.vehicle = configured_vehicle(dev_mode, settings_cache)
        if ctx.vehicle and _app.state.installation_live:
            ctx.vehicle.attach(settings_store.db_path, lambda: _app.state.charger)
            ctx.vehicle.on_level = request_capture
        vehicle_task = asyncio.create_task(ctx.vehicle.run(stop)) if ctx.vehicle else None
        control_task = None
        if not dry_run and controller is not None:
            # Operational: applies AND audits the CONFIRMED mode change each cycle.
            from ems.runtime.heartbeat import expect_control
            expect_control()
            control_task = asyncio.create_task(_control_loop(stop))
            control_task.add_done_callback(_task_died("Control loop"))
        # Advisory decision audit — DRY-RUN ONLY (logs "would set" intent changes). In operational
        # mode the control loop above audits the real confirmed outcome instead, so this would only
        # duplicate/contradict it.
        audit_task = None
        if audit_store is not None and controller is not None and dry_run:
            audit_task = asyncio.create_task(_audit_decision_loop(stop))
            audit_task.add_done_callback(_task_died("Decision audit"))
        # Scheduled AI second-opinion (advisory, off control path; no-op until AI is on).
        validate_task = asyncio.create_task(_ai_validation_loop(stop))
        validate_task.add_done_callback(_task_died("AI validation"))
        # Daily history retention + DB maintenance (bounded storage for a 24/7 install).
        maintenance_task = None
        rollup_task = None
        if store is not None:
            maintenance_task = asyncio.create_task(_maintenance_loop(stop))
            maintenance_task.add_done_callback(_task_died("History maintenance"))
            rollup_task = asyncio.create_task(_rollup_loop(stop))
            rollup_task.add_done_callback(_task_died("Rollup catch-up"))
        # Forecast-driven notifications (B-75): its OWN loop, independent of dry_run/controller —
        # see _run_detector_cycle's docstring for why it doesn't piggyback on the control loop.
        notify_task = None
        if store is not None and notifier is not None:
            if notifier._db_path:
                # Push tables + the per-phone category / quiet-hours columns, once at boot so
                # readers never migrate (homeowner review gap 4).
                from ems.storage import push_devices as _push_devices

                try:
                    await asyncio.to_thread(_push_devices.init, notifier._db_path)
                except sqlite3.Error as exc:
                    _log.warning("push tables: init failed (%s); old choices apply",
                                 type(exc).__name__)
            notify_task = asyncio.create_task(_notify_loop(stop))
            notify_task.add_done_callback(_task_died("Forecast notifications"))
        # End of saldering: the switch must happen even without a notifier/history store, so it
        # has its own small loop (notifications inside are optional).
        saldering_task = (
            asyncio.create_task(_saldering_loop(stop)) if settings_store is not None else None
        )
        # RSS sampler (B-80): samples process memory every 60 s so a slow leak is visible in
        # /api/diagnostics.perf, not just at OOM. Cheap (one getrusage call per tick) and
        # starts even when no store is configured — a 24/7 install with a dead DB still
        # needs its memory trend to be measurable.
        from ems.perf import RssSampler
        rss_sampler = RssSampler(interval_seconds=60.0)
        await rss_sampler.start()
        rss_sampler_ref["sampler"] = rss_sampler
        stall_raw = runtime_stall_exit_seconds
        if stall_raw is None:
            stall_raw = float(os.environ.get("EMS_STALL_EXIT_SECONDS") or 900.0)
        from ems.runtime.heartbeat import start_stall_watchdog, touch_recorder
        if recorder is not None:
            touch_recorder()
        start_stall_watchdog(
            stall_seconds=float(stall_raw),
            # Without a supervisor an exit would end EMS instead of restarting it.
            restart_on_control_silence=lambda: _is_supervised() and bool(
                settings_cache.get("control.restart_when_silent", False)),
        )
        # #501 remote listener: a second loopback socket behind the RemoteGate (deny by default).
        # A busy port is logged and skipped — remote access never stops local control.
        remote_listener = None
        if remote_port is not None:
            from ems.remote.listener import RemoteListener

            remote_listener = RemoteListener(app.state.remote_app, remote_port)
            remote_listener.start()
        app.state.remote_listener = remote_listener
        if app.state.remote_manager is not None:
            try:
                await app.state.remote_manager.start()
            except Exception:
                _log.exception("remote access did not start (local control is unaffected)")
        shadow_task = asyncio.create_task(_household_loop(stop)) if store is not None else None
        try:
            yield
        finally:
            stop.set()
            await stop_charger()
            if shadow_task is not None:
                shadow_task.cancel()
                with suppress(asyncio.CancelledError):
                    await shadow_task
            if ctx.vehicle:
                ctx.vehicle.changed.set()
            if app.state.remote_manager is not None:
                with suppress(Exception):
                    await app.state.remote_manager.stop()
            if remote_listener is not None:
                await remote_listener.stop()
            # In operational mode, hand the battery back to its safe vendor mode before we go — a
            # graceful stop (upgrade, reboot, launchd restart) must not leave it in a forced
            # charge/hold/discharge. Bounded + best-effort: never block shutdown on the device.
            await _shutdown_restore()
            for t in (task, goal_task, control_task, audit_task, validate_task, maintenance_task,
                      rollup_task, notify_task, saldering_task, vehicle_task):
                if t is not None:
                    await t
            # RSS sampler (B-80): the only free-standing background task not driven by the shared
            # `stop` event — its own stop() event is internal, so we await it directly.
            if rss_sampler_ref["sampler"] is not None:
                await rss_sampler_ref["sampler"].stop()
            # Restart abort-watchdog (P1): cancel it if one is still armed, so a mid-sleep guard
            # can't linger as a pending task past shutdown (and can't audit after stores close).
            wd = getattr(app.state, "_restart_watchdog", None)
            if wd is not None and not wd.done():
                wd.cancel()
                with suppress(asyncio.CancelledError):
                    await wd
            # Close every repository through the shared boundary, after all tasks (including
            # audit work) and the battery AUTO restore have completed.  The boundary also covers
            # synchronous cache/control-state stores and isolates/idempotently retries failures.
            await app.state.application_context.storage.close()
            # Shared outbound httpx client (Phase 1) — close after tasks so in-flight to_thread
            # helpers are not racing a closed pool. Idempotent; no-op when tests omit the runtime.
            if http_runtime is not None:
                from ems.http_client import get_default_runtime, set_default_runtime

                if get_default_runtime() is http_runtime:
                    set_default_runtime(None)
                http_runtime.close()

    app = FastAPI(title="Smart Energy Manager", version=expkg.app_version(), lifespan=lifespan)
    # #501: what the remote listener serves. Off until an admin turns remote access on (the
    # remote-access routes set `remote_enabled`); see ems/remote/gate.py for the policy.
    from ems.remote.gate import RemoteGate

    app.state.remote_enabled = False
    app.state.remote_manager = None
    # Only with the user system: the legacy shared-token branch of _AccessMiddleware gates just
    # _WRITE_API_PATHS, so /api/remote would be open on the LAN there (and the gate serves
    # nothing to legacy installs anyway).
    if remote_port is not None and remote_data_dir is not None and auth_store is not None:
        from ems.remote.manager import RemoteManager

        app.state.remote_manager = RemoteManager(app.state, remote_data_dir, remote_port)
    app.state.device_store = device_store
    # #502: end-to-end encrypted push through the relay, for Minis without an APNs key.
    app.state.relay_push = None
    if app.state.remote_manager is not None and device_store is not None:
        from ems.remote.push import RelayPush
        from ems.storage.push_devices import explicit_choice as push_explicit_choice
        from ems.storage.push_devices import preference_allows

        _manager_ref = app.state.remote_manager
        _prefs_db = auth_store.db_path if auth_store is not None else None
        app.state.relay_push = RelayPush(
            _manager_ref.state, device_store, _manager_ref.client,
            allows=(lambda token, key: preference_allows(_prefs_db, token, key))
            if _prefs_db else None,
            explicit=(lambda token, key: push_explicit_choice(_prefs_db, token, key))
            if _prefs_db else None,
        )
        if notifier is not None:
            notifier.relay_push = app.state.relay_push
    app.state.remote_app = RemoteGate(
        app, enabled=lambda: bool(app.state.remote_enabled),
        resolve=_remote_resolve if device_store is not None else None,
    )
    # Expose the intelligence evaluation-record seam (B-79) for the runtime to record into and for
    # tests to inject — same dict object `_intelligence_status` closes over.
    app.state.intelligence_box = intelligence_box

    # --- I2 refuse-when-busy self-restart: boot identity + restart state ------------------------
    # boot_id proves a restart actually happened: the client records the 202's boot_id and polls
    # /health/live until a DIFFERENT one answers (a plain "alive" can be the OLD process). Fresh per
    # process, so a relaunch always differs. `_restart_requested` is the single-flight latch.
    app.state.boot_id = uuid4().hex
    app.state._restart_requested = False
    # Abort-watchdog state (P1): `_restart_committed` is set SYNCHRONOUSLY by the restart trigger
    # the instant it runs (before any await), so the watchdog can tell "trigger fired" from "trigger
    # never ran". `_restart_watchdog` holds the independent guard task while a restart is armed;
    # `_restart_watchdog_seconds` is the bounded wait before it un-wedges (overridable in tests).
    app.state._restart_committed = False
    app.state._restart_watchdog = None
    app.state._restart_watchdog_seconds = 2.0
    # Injectable so tests replace it with a spy; default = self-SIGTERM (NEVER os._exit — SIGTERM
    # lets uvicorn run the lifespan shutdown / battery-safe AUTO restore). Set to the real trigger
    # below once `control` exists (it clears the flags if the trigger raises, so no wedge).
    app.state.request_restart = lambda: os.kill(os.getpid(), signal.SIGTERM)
    # Boot fingerprint of the 12 restart-tagged settings — recomputed AFTER the persisted settings
    # load in lifespan; this create_app-time value (over defaults) is the fallback if lifespan never
    # runs (e.g. a test that doesn't enter the TestClient context manager).
    app.state.restart_fingerprint = _restart_settings_fingerprint(settings_cache)

    # --- Access control (SPEC §12) --------------------------------------------------------------
    # One choke point for the whole JSON API (finding 1) instead of a guard sprinkled on each write.
    # Writes are ALWAYS gated when a token is configured. Reads are open on the LAN by default so
    # the dashboard degrades to read-only during an HA outage; set `web.require_auth` to gate reads
    # too — do that before reaching the app over a VPN / from outside the home network.
    # The OPERATE-tier writes (authz.OPERATE_PATHS): reused here so this classification stays DRY
    # with the identity gate's `required_tier` and the write-gating invariant test — one source.
    _WRITE_API_PATHS = OPERATE_PATHS
    # POST /api/whatif (B-73 scenario simulator, ems/web/routes/whatif.py) is DELIBERATELY not in
    # this set: it only opens `replay_range`'s read-only (mode=ro) history DB connection and never
    # touches `settings_store` — there is nothing to protect, so gating it like a write would
    # misrepresent what it does. It stays reachable exactly like any other read.
    # The mutating-method routes that are verified read-only and so are NOT token-gated. Every
    # POST/PUT/DELETE route MUST be in `_WRITE_API_PATHS` or here (the write-gating invariant test
    # `test_every_mutating_route_is_write_gated_or_explicitly_exempt` fails loudly otherwise) —
    # so a new mutating route can never ship un-triaged past the auth choke point.
    WRITE_EXEMPT_PATHS = frozenset({
        # Scenario simulator: opens the read-only history connection only, never `settings_store`.
        "/api/whatif",
        # Plan preview: recomputes a plan from the posted knobs in memory; persists nothing.
        "/api/plan-preview",
    })
    # Exposed for the write-gating invariant test (S2) so it checks the LIVE classification, not a
    # duplicated copy that could drift from what the middleware actually enforces.
    app.state.write_api_paths = _WRITE_API_PATHS
    app.state.write_exempt_paths = WRITE_EXEMPT_PATHS
    # Always reachable without a token: auth discovery / login / onboard / invite-accept, so a
    # client can learn a token is required and prompt for it — see authz.EXEMPT_PATHS, the one
    # source the gate below shares. (Health probes live under /health and are never gated here.)

    def _read_auth_required() -> bool:
        """Whether reads (not just writes) require the token. UI-editable; read live."""
        return bool(settings_cache.get("web.require_auth", False))

    def _sample_cadence_seconds() -> float:
        """The recorder's write cadence — one history row per this many seconds. Used to size
        report/finance row caps to the ACTUAL sampling frequency (finding 10)."""
        return float(recorder.cycle_seconds) if recorder is not None else 300.0

    async def _solar_forecast_skill(now: datetime) -> dict | None:
        """14-day solar forecast skill (B-72 `forecast_error`) — the exact evidence window
        /api/accuracy's 'solar' track already gathers. Factored out so /api/battery-plan's plan
        confidence score (B-68) reuses this ONE extra store read instead of recomputing accuracy
        from scratch. None only when there's no store at all (forecast_error itself always returns
        a dict, even with zero matched slots).

        Reads the prediction ledger's CANONICAL solar rows (design §4.2/§4.3) — the single scoring
        source every solar-accuracy surface shares (System page, this endpoint's callers, the
        solar-confidence advisor, the export package); a same-day nowcast is never scored, only
        the 18:00 day-ahead snapshot."""
        if store is None:
            return None
        start = now - timedelta(days=14)
        limit = history_row_cap((now - start).total_seconds(), _sample_cadence_seconds())
        raw = await store.raw_between(start.isoformat(), now.isoformat(), limit=limit)
        forecasts = await store.ledger_canonical_between(
            "solar", start.isoformat(), now.isoformat())
        return forecast_error(forecasts, raw)

    _WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

    def _cross_origin_write(request: Request) -> bool:
        """True when a state-changing /api request carries an Origin whose host does NOT match the
        request's Host — the cross-site write vector the SPEC §12 'CSRF-checked' claim relies on.
        Browsers ALWAYS attach Origin to a cross-origin (and, in modern browsers, same-origin)
        state-changing request, so a present-but-mismatched Origin is a genuine cross-site write;
        an absent Origin (curl, server-to-server) is trusted and passes, exactly as before.
        Compares only the host[:port] netloc; no proxy/forwarded headers are trusted."""
        origin = request.headers.get("origin")
        if not origin:
            return False
        # "scheme://host[:port]" -> "host[:port]"; "null"/opaque/bad -> "" (never same-origin).
        netloc = origin.split("://", 1)[-1].split("/", 1)[0] if "://" in origin else ""
        host = request.headers.get("host", "")
        return netloc.strip().lower() != host.strip().lower()

    def _cross_origin_error() -> JSONResponse:
        return JSONResponse(
            {"detail": "cross-origin writes are not allowed"}, status_code=403)

    async def _read_capped_body(receive, limit: int) -> bytes | None:
        """The whole request body, or None once it passes ``limit`` bytes."""
        chunks, size = [], 0
        while True:
            message = await receive()
            if message["type"] != "http.request":
                return b"".join(chunks)  # disconnected: the route sees what arrived
            chunk = message.get("body", b"")
            size += len(chunk)
            if size > limit:
                return None
            chunks.append(chunk)
            if not message.get("more_body", False):
                return b"".join(chunks)

    def _replay_body(body: bytes):
        sent = False

        async def receive():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            return {"type": "http.disconnect"}

        return receive

    class _AccessMiddleware:
        """One choke point for the whole JSON API (finding 1) — reuses the same `_authorized`
        check the writes always used. Deliberately a PURE-ASGI middleware, not
        `@app.middleware("http")`/`BaseHTTPMiddleware`: the latter wraps each request in an anyio
        task group, which starves the override endpoint's `asyncio.create_task` control cycle.
        The SPA shell + static assets stay open (so the browser can load its Access box); every
        datum it renders comes from a gated /api/* read. No proxy/forwarded headers are trusted —
        auth is the bearer token only (remote access is the LAN over a VPN); see
        docs/remote-access.md.

        Two independent gates, origin FIRST: (1) same-origin enforcement rejects every cross-site
        state-changing /api write (SPEC §12 CSRF) REGARDLESS of token config — defense in depth, so
        a browser-planted valid token can't be replayed cross-site; (2) the bearer-token gate for
        writes (always) and reads (when `web.require_auth`)."""

        def __init__(self, app):
            self.app = app

        async def __call__(self, scope, receive, send):
            if scope["type"] == "http":
                path = scope.get("path", "")
                is_write_method = scope.get("method", "GET").upper() in _WRITE_METHODS
                # Signed LAN routes with bodies. Read them here (capped) so the
                # device signature can cover it, then hand the same bytes on to the route.
                if (path in DEVICE_BODY_PATHS and scope.get("method", "GET").upper() == "POST"
                        and SIGNATURE_HEADER in Request(scope).headers):
                    body = await _read_capped_body(receive, MAX_SIGNED_BODY)
                    if body is None:
                        await JSONResponse({"detail": "request body too large"},
                                           status_code=413)(scope, receive, send)
                        return
                    scope["ems_signed_body"] = body
                    receive = _replay_body(body)
                # (1) Same-origin gate — checked BEFORE the token so a cross-site request with a
                # planted token is still rejected. Covers EVERY /api write (incl. the review's
                # /api/ai/validate + /api/chat) via this one path; no per-endpoint code.
                if (
                    is_write_method
                    and path.startswith("/api/")
                    and _cross_origin_write(Request(scope))
                ):
                    await _cross_origin_error()(scope, receive, send)
                    return
                # (2) Identity gate — replaces the shared-token check. Origin gate above stays 1st.
                if path.startswith("/api/") and not is_exempt(path, scope.get("method", "GET")):
                    if auth_store is None:
                        # LEGACY fallback (no user system wired, e.g. old tests / shared-token
                        # deployments): keep the EXACT pre-existing shared-token behaviour so
                        # nothing regresses. Writes always gated; reads gated when web.require_auth.
                        if _effective_web_token() is not None:
                            is_write = is_write_method and path in _WRITE_API_PATHS
                            if (is_write or _read_auth_required()) and not _authorized(
                                Request(scope)
                            ):
                                await _auth_error()(scope, receive, send)
                                return
                    else:
                        # IDENTITY gate (a user system is wired). Forced onboarding first: with no
                        # users yet, every gated /api path answers 409 so the client must onboard.
                        if not app.state.users_exist:
                            await _onboarding_required_error()(scope, receive, send)
                            return
                        try:
                            principal = await _resolve_principal(Request(scope))
                        except Exception:
                            # Fail safe/deny (CLAUDE.md): a transient DB error resolving the
                            # token must not become an uncaught 500, and must never be treated
                            # as "no auth required" either.
                            await _service_unavailable_error()(scope, receive, send)
                            return
                        if principal is None:
                            device_error = scope.get("ems_device_error")
                            if device_error is not None:
                                await JSONResponse(device_error.body(), status_code=401)(
                                    scope, receive, send)
                                return
                            await _auth_error()(scope, receive, send)
                            return
                        method = scope.get("method", "GET").upper()
                        rank = effective_rank(principal.role, principal.kind,
                                              principal.token_tier)
                        # Homeowner review gap 2: a phone the admin allowed control may run the
                        # battery control routes through the remote gate, up to OPERATE and never
                        # above its user's role. The gate sets ems_remote_control; no client can.
                        remote_control = bool(
                            scope.get("ems_remote") and scope.get("ems_remote_control")
                            and getattr(principal, "remote_control", False)
                            and (method, path) in REMOTE_CONTROL_ROUTES)
                        # The identical, signed preference request also works on the LAN.
                        # No other LAN write gets this device-specific permission.
                        local_preference = (
                            not scope.get("ems_remote") and method == "POST"
                            and path in (PREFERENCES_PATH, OPTIONS_PATH)
                            and principal.kind == DEVICE_KIND
                            and principal.remote_control and principal.role == "admin"
                        )
                        if remote_control or local_preference:
                            rank = min(role_rank(principal.role), int(Tier.OPERATE))
                        if rank < int(required_tier(path, method)):
                            await _forbidden_error()(scope, receive, send)
                            return
                        # #501 second layer: the remote listener is VIEW for everyone, whatever
                        # its allowlist says (ems/remote/gate.py marks those requests).
                        if scope.get("ems_remote") and not remote_control and int(
                            required_tier(path, method)
                        ) > int(Tier.VIEW):
                            await _forbidden_error()(scope, receive, send)
                            return
                        if requires_session(path) and principal.kind != "session":
                            await _forbidden_error()(scope, receive, send)
                            return
                        scope["auth_principal"] = principal
            await self.app(scope, receive, send)

    # Innermost, so auth, timing and CSP all wrap the compressed response.
    app.add_middleware(Compression)
    app.add_middleware(_AccessMiddleware)
    # Perf timing (B-80): pure ASGI; wraps every /api/ request — including
    # 401s from the auth gate above — so a slow auth path is visible too.
    # Pure ASGI is required so the override control cycle stays unstarved.
    from ems.web.perf_middleware import PerfTimingMiddleware
    app.add_middleware(PerfTimingMiddleware)
    # Strict CSP (design §9) on the SPA shell + static assets. Added LAST → outermost, so it wraps
    # the final static/SPA response on the way out. Pure-ASGI (auth-slice invariant #1).
    app.add_middleware(_SecurityHeadersMiddleware)

    # The recovery-integrated plan path (`_recovery_sizing`/`_build_plan_now`/`_plan_with_recovery`/
    # `_current_plan`) + the car-guard + the effective-intent + the control tick/cycle moved into
    # ControlService (B-46). It is constructed just below `_validate_plan_obj` (its last injected
    # dependency); the aliases created there keep every endpoint + closure calling the same names.

    def _prices_ok() -> bool:
        """Live/demo price readiness for the data-quality badge (#126): mock prices are not OK
        while operational control is requested, and a Tibber outage is never OK."""
        return prices_ok_for_quality(
            price_source,
            operational_requested=bool(settings_cache.get("control.operational")),
        )

    def _forecast_ok_for_quality() -> bool:
        """False when no forecast source, or live install still serves the demo curve (#242)."""
        from ems.settings import live_mock_forecast_in_use

        if solar_forecast is None:
            return False
        if live_mock_forecast_in_use(solar_forecast, settings_cache, dev_mode):
            return False
        return True

    def _prices_live() -> bool:
        """True only for a non-mock price source (Tibber). MockPriceSource is demoprijzen (#79)."""
        return price_source is not None and not isinstance(price_source, MockPriceSource)

    def _prices_kind() -> str:
        if price_source is None:
            return "none"
        if isinstance(price_source, MockPriceSource):
            return "mock"
        # #118: fixed-tariff backup is not "live Tibber" — surface provenance on health strip.
        if bool(getattr(price_source, "serving_fixed_backup", False)):
            return "fixed_backup"
        return "live"

    # In-app go-live (ems/control/go_live.py). ``since`` = start of live-data watching.
    _live_watch_box: dict[str, datetime | None] = {"since": None}
    # End of saldering (ems/saldering.py): when EMS switched a stored net_metering model.
    _saldering_box: dict[str, str | None] = {"switched_at": None, "switched_from": None}

    def _day_export_model(day_label: str, current: str) -> str:
        """Export model for one local day: days before 1 Jan 2027 keep saldering when EMS switched
        this household away from it, so December is never revalued at the 2027 export value."""
        return saldering.model_for_day(
            current, day_label, switched_from=_saldering_box["switched_from"])

    def _boot_live_devices() -> bool:
        """This process runs live meters AND a real (non-mock) battery driver."""
        if dev_mode != "live" or controller is None:
            return False
        from ems.sources.battery import MockBatteryDriver
        return not isinstance(controller.driver, MockBatteryDriver)

    def _boot_live_capable() -> bool:
        return _boot_live_devices() and _prices_kind() == "live"

    def _go_live_readiness(now: datetime) -> go_live.GoLiveReadiness:
        reachable: bool | None = None
        if control is not None:
            try:
                reachable = bool(_battery_reachable(now))
            except Exception:
                reachable = False
        try:
            quality: str | None = _data_quality(now)
        except Exception:
            quality = None
        return go_live.evaluate(go_live.GoLiveInputs(
            host_locked=bool(config_dry_run),
            disk_host_locked=_disk_config_dry_run(),
            live_devices=_boot_live_devices(),
            live_prices=_prices_kind() == "live",
            battery_reachable=reachable,
            data_quality=quality,
            watch_since=_live_watch_box["since"],
            now=now,
        ))

    def _device_health_payload(now: datetime) -> dict:
        detail = freshness.detail_snapshot(now) if freshness is not None else {}
        reachable = None
        if control is not None:
            try:
                reachable = bool(_battery_reachable(now))
            except Exception:
                reachable = False
        forecast_label = getattr(solar_forecast, "source_label", None) if solar_forecast else None
        # #148 owns live-price enforcement; strip still surfaces mock/demo via prices_kind.
        return build_device_health(
            detail,
            now=now,
            tz=site_tz,
            battery_reachable=reachable,
            prices_kind=_prices_kind(),
            forecast_label=str(forecast_label) if forecast_label else None,
            dry_run=dry_run,
            operational_mock_prices=(not dry_run and not _prices_live()),
            demo=dev_mode != "live",
        )

    def _data_quality(now: datetime) -> str:
        """Single source of the current data-quality level (SPEC §8.11)."""
        snap = freshness.snapshot(now) if freshness is not None else {}
        return data_quality(
            snap, prices_ok=_prices_ok(), forecast_ok=_forecast_ok_for_quality()
        )

    def _freshness_ok(now: datetime) -> bool:
        """Whether EVERY currently-tracked signal is fresh — the same freshness snapshot as
        `_data_quality` (SPEC §4.7), reused rather than re-read. Deliberately STRICTER than the
        data-quality badge for the plan confidence score (B-68): `data_quality` also reads
        'degraded' purely from a missing forecast SOURCE (nothing actually stale), which this
        keeps True for; any signal that's actually stale/missing makes this False."""
        snap = freshness.snapshot(now) if freshness is not None else {}
        return all(state == "fresh" for state in snap.values()) if snap else True

    def _projection_sync(plan, now: datetime):
        """A synchronous forward SoC projection for `plan`, for the validator gate. Reuses the
        cached load profile (_load_by) + cached solar forecast and the pure project_energy — no
        awaits — so the §8.11 projected-SoC checks (e.g. 'drains below reserve') actually run in
        the live gate. Returns the ProjectedSlot list, or None if there's not enough to project."""
        if solar_forecast is None or not plan.slots:
            return None
        try:
            soc = _current_soc(now)
            if soc is None:
                return None  # unknown/stale SoC (#134) — skip projection rather than invent 0%
            solar_by = {f.start: f.p50_w for f in solar_forecast.slots()}
            load_by = _load_by([s.start for s in plan.slots])
            # Both seasons now use the adaptive charger, which sizes its own charge slots — don't
            # re-cap the projection at the night target (that would undo demand-aware sizing).
            return project_energy(
                plan.slots, start_soc_pct=soc, solar_w_by=solar_by, load_w_by=load_by,
                model=_battery_model(), charge_target_soc_pct=None,
            )
        except Exception:
            _log.debug("plan projection failed; skipping SoC checks (non-fatal)", exc_info=True)
            return None  # projection is best-effort; its absence just skips those checks

    control = None  # late-bound for _validate_plan_obj → bought_today_for (#361)

    def _validate_plan_obj(plan, now: datetime) -> PlanValidation:
        """Run the §8.11 hard validator over a given plan (pure besides the cached SoC, capability
        and projection). `unsafe` ⇒ the controller must hold AUTO.

        #164: clamp slot power to min(settings, capability) *before* validate so a catch-up plan
        sized at the cluster settings total is not rejected solely because CapabilityReport
        under-reported (settings 4800 vs capability 2400). Divergence stays visible as a warn.
        """
        cap = control_ctx.capability
        settings_charge = float(settings_cache["battery.max_charge_w"])
        settings_discharge = float(settings_cache["battery.max_discharge_w"])
        aligned, clamp_findings = clamp_plan_power(
            plan, capability=cap,
            settings_max_charge_w=settings_charge,
            settings_max_discharge_w=settings_discharge,
        )
        load_by = _load_by([s.start for s in aligned.slots]) if aligned.slots else {}
        # Project the *clamped* plan so reachability matches the power we will actually command.
        val = validate_plan(
            aligned, soc_pct=_current_soc(now), data_quality=_data_quality(now),
            min_reserve_soc=_effective_floor_soc(),
            max_switches_per_day=int(settings_cache["control.max_switches_per_day"]),
            min_dwell=timedelta(seconds=settings_cache["control.min_dwell_seconds"]),
            capability=cap, projection=_projection_sync(aligned, now),
            validate_projection=bool(settings_cache["planner.validate_projection"]),
            grid_limit_w=float(settings_cache["control.grid_limit_w"]),
            load_w_by=load_by,
            settings_max_charge_w=settings_charge,
            settings_max_discharge_w=settings_discharge,
            max_export_kwh_per_day=float(
                settings_cache.get("planner.max_export_kwh_per_day", 0.0)),
            allow_export_discharge=bool(
                settings_cache.get("control.allow_export_discharge", False)),
            max_daily_grid_charge_kwh=float(
                settings_cache.get("planner.max_daily_grid_charge_kwh", 12.0)),
            already_bought_today_kwh=(
                control.bought_today_for(now) if control is not None
                else read_already_bought_today(
                    getattr(store, "db_path", None) if store is not None else None,
                    now, site_tz, planned_charge_w=settings_charge,
                )
            ),
            grid_charge_per_slot_kwh=settings_charge * 0.25 / 1000.0,
            site_tz=site_tz,
        )
        if not clamp_findings:
            return val
        merged = tuple(clamp_findings) + tuple(val.findings)
        status = ("unsafe" if any(f.severity == "unsafe" for f in merged)
                  else "warn" if merged else "valid")
        return PlanValidation(status=status, findings=merged)

    # --- The control brain (B-46): the plan-to-act path, intent resolution, car-session lifecycle
    # and the single per-cycle write. Stage 2 also folds the coalesced live reads, config builders
    # and strategy resolution IN as service methods (source + cache_store injected for them); only
    # `data_quality`/`validate_plan_obj` stay as api.py closures (freshness/capability-bound,
    # web-facing) and are still injected. `settings` is THE live shared dict (never copied — the
    # settings_cache convention). The aliases below expose the service methods under their original
    # names so every endpoint + closure keeps calling `_current_soc` / `_active_strategy` / … .
    from ems.freshness import StaleMeterHysteresis

    _meter_stale_hysteresis = StaleMeterHysteresis()

    def _stale_signals(now: datetime) -> set[str]:
        snap = freshness.snapshot(now) if freshness is not None else {}
        return _meter_stale_hysteresis.stale_signals(snap)

    control = ControlService(
        ctx=control_ctx, settings=settings_cache, controller=controller, store=store,
        audit_store=audit_store, price_source=price_source, solar_forecast=solar_forecast,
        site_tz=site_tz, dry_run=dry_run, control_cycle_seconds=control_cycle_seconds,
        source=source, cache_store=cache_store,
        data_quality=_data_quality, validate_plan_obj=_validate_plan_obj,
        clock=application_clock,
        stale_signals=_stale_signals,
    )
    # F-45: control_state lock give-up alerts here; the report path does not write the battery.
    control._storage_notifier = notifier
    # I2: the restart handler + tests reach the control brain's outstanding-write registry and the
    # idle-and-safe read through here (the single owner of the command-fence snapshot).
    app.state.control_service = control

    async def _warm_live(now: datetime) -> None:
        """Refresh the coalesced meter/battery reads in a worker thread. Coroutines call this before
        the synchronous helpers below (`_current_soc`, `_battery_reachable`, …), which then answer
        from that cache. Without it an offline battery freezes the event loop, and with it the
        whole app, for as long as the read takes. Never raises."""
        def _read() -> None:
            control.current_sample(now)
            control.current_towers(now)
        try:
            await asyncio.to_thread(_read)
        except Exception:
            _log.debug("live read warm-up failed (non-fatal)", exc_info=True)

    _effective_intent = control.effective_intent
    _current_plan = control.current_plan
    _plan_with_recovery = control.plan_with_recovery
    _build_plan_now = control.build_plan_now
    _recovery_sizing = control.recovery_sizing
    _control_tick = control.control_tick
    _run_control_cycle = control.run_cycle
    # B-46 stage 2 aliases: the reads / config builders / strategy resolution now live on the
    # service; bind their original create_app names to the service methods so every endpoint below
    # (and the closures defined above, via late binding) keeps calling them unchanged.
    _current_sample = control.current_sample
    _current_soc = control.current_soc
    _current_towers = control.current_towers
    _current_mode = control.current_mode
    _battery_reachable = control.battery_reachable
    _car_charging = control.car_charging
    _load_by = control.load_by
    _planner_cfg_from = control.planner_cfg_from
    _night_target_soc = control.night_target_soc
    _resolve_strategy = control.resolve_strategy
    _active_strategy = control.active_strategy

    def _decision_reason_dict(now: datetime | None = None) -> dict:
        """Canonical DecisionReason dict — THE one assembler for battery-plan + diagnostics /
        export / replay / audit (B-74 / #84 slice 2).

        Mirrors `/api/battery-plan` `reason` predicates: unknown SoC / missing forecast / empty
        plan → empty paused shape (#134); validator-fail summaries use the finding text; paused
        follows quality/validation (not a divergent `intent is None` gate). Callers must not
        rebuild a parallel reason.
        """
        now = now or datetime.now(UTC)
        quality = _data_quality(now)
        # Same empty gates as `_forward_projection` so dashboard + diagnostics never diverge
        # when SoC is unknown/stale (#134) or there is no forecast/plan yet.
        # Match battery-plan's reason path: warm the load profile, then reuse the memoized
        # `plan_with_recovery` result (#87) — never rebuild a divergent plan just for explain.
        _ensure_load_profile(now)
        pp = _current_plan()
        soc = _current_soc(now)
        if (
            pp is None
            or solar_forecast is None
            or not pp[2].slots
            or soc is None
        ):
            # Override still commands without a plan — don't claim an incomplete-prices pause
            # when the homeowner's manual choice is actually driving writes.
            _intent, plan_reason, override_active, _tgt, _pw, _val, _car = (
                _effective_intent(now)
            )
            if override_active and plan_reason:
                return empty_decision_reason(
                    summary=plan_reason,
                    failsafe=False,
                    action="proceed",
                ).to_dict()
            if quality == "price_fallback":
                return empty_decision_reason(
                    summary=PRICE_FALLBACK_SAFETY_MESSAGE,
                    validator_code="no_live_prices",
                    failsafe=True,
                    safety_message=PRICE_FALLBACK_SAFETY_MESSAGE,
                ).to_dict()
            # Incomplete price horizon → build_plan_now returns None; surface the waarom
            # code the web UI keys off (#85 slice 2), not a blank empty reason.
            horizon = control.price_horizon_status
            if pp is None and horizon is not None and not horizon.ok:
                msg = f"Incomplete prices: {horizon.reason}"
                return empty_decision_reason(
                    summary=msg,
                    validator_code="incomplete_prices",
                    failsafe=True,
                    safety_message=msg,
                ).to_dict()
            return empty_decision_reason(
                summary="No current plan or forecast is available.",
                failsafe=quality == "unsafe",
            ).to_dict()
        _n, prices, plan = pp
        price_by = {p.start: p.eur_per_kwh for p in prices}
        intent, plan_reason, override_active, tgt, pw, validation, car_action = (
            _effective_intent(now)
        )
        # Homeowner story predicates — same as /api/battery-plan (finding text on validator fail).
        # Car-session DISCHARGE is house-load cover, not max-power export → never full_speed.
        car_cover = car_action is not None and car_action.action == "discharge"
        export = bool(settings_cache.get("control.allow_export_discharge")) and not car_cover
        current_action = _action_from_intent(
            plan.slots[0].intent, float(plan.slots[0].power_w or 0.0),
            allow_export_discharge=export,
        )
        current_reason = plan_reason or "Battery is following the current plan."
        if quality == "unsafe":
            current_action = "paused"
            current_reason = (
                plan_reason or "Critical sensor, price or forecast data is stale."
            )
        elif validation is not None and not validation.ok:
            current_action = "paused"
            finding = (
                validation.findings[0].message if validation.findings
                else "Plan validation failed."
            )
            current_reason = finding
        elif quality == "price_fallback":
            current_action = "paused"
            current_reason = PRICE_FALLBACK_SAFETY_MESSAGE
        decision_outcome: str | None = None
        unconfirmed = False
        if controller is not None and intent is not None:
            car_session = car_action is not None and car_action.action == "discharge"
            preview = controller.preview(
                intent, now, target_soc=tgt, power_w=pw,
                observed_mode=_current_mode(now), manual=override_active,
                priority=_car_charging(now), car_session=car_session,
                commitment=intent is BatteryIntent.GRID_CHARGE_TO_TARGET,
            )
            decision_outcome = preview.outcome
            unconfirmed = bool(controller.last_command_unconfirmed)
        failsafe_active = (
            quality == "unsafe"
            or quality == "price_fallback"
            or (plan_reason is not None and "fail-safe" in plan_reason.lower())
            or (plan_reason is not None and "failsafe" in plan_reason.lower())
        )
        return build_decision_reason(
            plan,
            price_by=price_by,
            validation=validation,
            plan_reason=current_reason,
            risk_margin_eur_per_kwh=float(
                settings_cache.get("planner.risk_margin_eur_per_kwh", 0.02)),
            degradation_eur_per_kwh=float(
                settings_cache.get("planner.degradation_eur_per_kwh", 0.05)),
            round_trip_efficiency=float(
                settings_cache.get("planner.round_trip_efficiency", 0.90)),
            decision_outcome=decision_outcome,
            failsafe=failsafe_active,
            unconfirmed=unconfirmed,
            paused=current_action == "paused",
            summary=current_reason,
            data_quality=quality,
        ).to_dict()

    async def _canonical_decision_reason(now: datetime | None = None) -> dict:
        """Same reason object as /api/battery-plan: warm the load-profile path first (#84).

        `_forward_projection` fills `_load_profile_box` then builds (and memoizes) the plan (#87);
        calling the sync assembler alone can yield a shorter `chosen_window` when
        diagnostics/decision/replay are hit before any forecast endpoint. Late-binds
        `_forward_projection` (defined below).
        """
        fp = await _forward_projection()
        use = (fp["now"] if fp is not None else None) or now or datetime.now(UTC)
        return await asyncio.to_thread(_decision_reason_dict, use)

    # Wire the canonical reason into control-loop battery_decision audit rows (late bind:
    # `_decision_reason_dict` needs the control aliases defined above).
    control._decision_reason = _decision_reason_dict

    def _plan_snapshot(now: datetime) -> dict | None:
        """Plan/target history snapshot (observability-data): what the planner intended THIS
        cycle — the same strategy/plan/intent/SoC computation /api/replay exposes, condensed to
        what a reviewer needs to later compare `target_soc` against the achieved `soc_pct` in
        raw_samples. Read-only and cheap (reuses the cached plan/soc machinery). Returns None
        when there's no plan yet (mirrors replay's `pp is None` guard) — the recorder then writes
        nothing for this cycle."""
        pp = _current_plan()
        if pp is None:
            return None
        _now, _prices, plan = pp
        strat, _why = _resolve_strategy(now)
        intent, *_rest = _effective_intent(now)
        # plan_version (EPOCH identity) + floor_soc (the current slot's reserve floor) feed the
        # intent-aware follow-through scorer (plan_execution_error): without the epoch key,
        # abandoned day-ahead targets collide with later rolling plans on identical deadline
        # strings; without the floor, discharge/hold deadlines are unscorable and fall out as
        # "insufficient evidence" instead of being mis-scored as charge misses.
        # The version derives from the COMMITMENT, not the plan object: `_current_plan()` rebuilds
        # the plan every call (fresh created_at), so any object-identity version would churn per
        # 5-min cycle and shatter one commitment into a singleton epoch per recorder row. Same
        # committed (strategy, target, deadline) => same epoch, by construction.
        slot = plan.intent_at(now)
        deadline_iso = plan.deadline.isoformat() if plan.deadline else None
        return {
            "strategy": strat,
            "target_soc": plan.target_soc,
            "deadline": deadline_iso,
            "soc_pct": _current_soc(now),
            "intent": str(intent) if intent is not None else None,
            "plan_version": f"{strat}|{plan.target_soc}|{deadline_iso or ''}",
            "floor_soc": slot.floor_soc if slot is not None else None,
        }

    if recorder is not None:
        recorder.plan_provider = _plan_snapshot

    def _chat_context() -> str:
        """A compact, REDACTED snapshot for the chat to ground on — only non-identifying facts (the
        plan, prices, power/percentage figures), NEVER location, IPs, raw history, or tokens. Every
        block is defensive: building the context must never raise."""
        now = datetime.now(UTC)
        lines = [f"Now (UTC): {now:%Y-%m-%d %H:%M}", f"Strategy: {_active_strategy(now)}"]
        try:
            soc = _current_soc(now)
            if soc is not None:
                lines.append(f"Battery level now: {soc:.0f}%")
        except Exception:
            _log.debug("chat context: battery level unavailable (non-fatal)", exc_info=True)
        try:
            intent, reason, override_active, _t, _p, _v, _ca = _effective_intent(now)
            if intent is not None:
                lines.append(
                    f"Current decision: {intent} — {reason}"
                    + (" (manual override active)" if override_active else "")
                )
        except Exception:
            _log.debug("chat context: current decision unavailable (non-fatal)", exc_info=True)
        pp = _current_plan()
        if pp is not None:
            _now, prices, plan = pp
            try:
                fc = solar_forecast.slots() if solar_forecast is not None else None
                lines.append(f"Plan: {build_plan_detail(_now, prices, plan, fc)['summary']}")
            except Exception:
                _log.debug("chat context: plan summary unavailable (non-fatal)", exc_info=True)
            try:
                by = {p.start: p.eur_per_kwh for p in prices}
                lines.append(
                    f"Estimated savings today vs no smart control: "
                    f"€{estimate_daily_savings_eur(plan, by):.2f}"
                )
            except Exception:
                _log.debug("chat context: savings estimate unavailable (non-fatal)", exc_info=True)
            future = [p for p in prices if p.start >= _now]
            if future:
                lines.append(
                    f"Cheapest price ahead €{min(p.eur_per_kwh for p in future):.2f}/kWh, "
                    f"priciest €{max(p.eur_per_kwh for p in future):.2f}/kWh"
                )
        try:
            soc = _current_soc(now)
            if soc is not None:
                # Prefer the active plan's committed target_soc over the advisory overnight
                # ceiling (~config night reserve) so chat matches plan header / battery-plan (#180).
                plan_tgt = getattr(pp[2], "target_soc", None) if pp is not None else None
                if plan_tgt is not None:
                    target_pct = float(plan_tgt)
                else:
                    need = compute_charge_need(
                        soc_pct=soc, usable_kwh=settings_cache["battery.usable_kwh"],
                        min_reserve_soc=_effective_floor_soc(),
                        night_reserve_kwh=settings_cache["battery.night_reserve_kwh"],
                        overnight_load_kwh=settings_cache["battery.overnight_load_kwh"],
                        round_trip_efficiency=settings_cache["planner.round_trip_efficiency"],
                    )
                    target_pct = need.target_soc_pct
                lines.append(
                    f"Tonight's target level: {target_pct:.0f}%; "
                    f"reserve floor: {settings_cache['battery.min_reserve_soc']:.0f}%"
                )
        except Exception:
            _log.debug("chat context: night target unavailable (non-fatal)", exc_info=True)
        return "\n".join(lines)

    async def _run_validation() -> dict | None:
        """Run one advisory AI review of the current plan (off the control path). Stores the latest
        for the UI and logs it to the audit trail. Returns the result, or None when AI is off.
        Never raises."""
        if not _explainer_active():
            return None
        try:
            out = await asyncio.to_thread(explainer_box["ex"].validate, _chat_context())
        except Exception:
            _log.exception("AI validation call failed")
            return None
        if out.source != "external_llm":
            return None  # guard/error → don't store advisory noise
        ts = datetime.now(UTC).isoformat()
        validation_box["latest"] = {"text": out.text, "ts": ts, "source": out.source}
        if audit_store is not None:
            await audit_store.append(
                ts, "ai_validation", f"AI second opinion: {out.text}", {"text": out.text},
            )
        return validation_box["latest"]

    # `_cluster_drift_record`, the car-session lifecycle (`_car_session_reset` /
    # `_car_session_end_if_active` / `_car_session_command`), `_control_tick`, `_refresh_car_obs`
    # and `_run_control_cycle` moved into ControlService (B-46). `_control_loop` below is the thin
    # periodic driver (kept here — it owns the lifespan `stop` event + cadence) and delegates to
    # `control.run_cycle()` via the `_run_control_cycle` alias set above.
    async def _control_loop(stop: asyncio.Event) -> None:
        """Operational control loop (SPEC §5.3 act): each cycle apply the intent + audit the
        confirmed result. Dry-run uses the advisory _audit_decision_loop instead. Fail-safe — a tick
        error is logged, never kills the loop."""
        while True:
            try:
                await asyncio.wait_for(stop.wait(), timeout=control_cycle_seconds)
                return
            except TimeoutError:
                pass
            try:
                await _run_control_cycle()
            except Exception:
                _log.exception("control loop tick failed; retry next cycle (fail-safe)")

    async def _run_detector_cycle(now: datetime) -> None:
        """Gathers already-available PLAIN data (price slots, solar P50, the car-charging plan,
        charge-need/projection for tonight's peak, 14 days of solar history, P1/battery last-seen)
        and hands it to the pure detectors via the standalone `_run_detectors` (BACKLOG B-75 +
        issue #128). Runs from `_notify_loop` on the same 5-minute cadence as the operational
        control loop, but DELIBERATELY INDEPENDENTLY of dry_run/controller: `_control_loop` only
        ever runs in live operational mode (see its spawn condition in `lifespan`), yet forecast
        and device-down notifications are just as useful during dry-run acceptance (CLAUDE.md
        "dry-run before every live strategy") and on an install with no battery configured at all
        — so this gets its own tiny loop instead of piggybacking on the battery-write path.
        Device-unreachable is notify-only; it never opens a battery write."""
        nonlocal _device_unreachable_restored
        if store is None or notifier is None:
            return
        now_local = now.astimezone(site_tz)
        tomorrow = now_local.date() + timedelta(days=1)

        if not _device_unreachable_restored:
            try:
                rows = await store.notifications_between(
                    "2020-01-01T00:00:00+00:00", "2100-01-01T00:00:00+00:00", limit=500,
                )
                restored = open_incidents_from_notifications(rows)
                for device, st in restored.items():
                    _device_unreachable_state[device] = st
            except Exception:
                _log.warning("device-unreachable restore failed (non-fatal)", exc_info=True)
            _device_unreachable_restored = True

        p50_tomorrow: dict[datetime, float] = {}
        if solar_forecast is not None:
            p50_tomorrow = {
                s.start: s.p50_w for s in solar_forecast.slots()
                if s.start.astimezone(site_tz).date() == tomorrow
            }

        typical_daily_kwh: float | None = None
        try:
            start = now - timedelta(days=14)
            limit = history_row_cap((now - start).total_seconds(), _sample_cadence_seconds())
            raw_rows = await store.raw_between(start.isoformat(), now.isoformat(), limit=limit)
            typical_daily_kwh = typical_daily_solar_kwh(raw_rows, site_tz, now_local.date())
        except Exception:
            _log.warning("B-75: typical-solar lookup failed (non-fatal)", exc_info=True)

        await _warm_live(now)
        car_plan_resp = await gather_car_plan(ctx, now)
        car_charging_now = _car_charging(now)
        monitor = getattr(app.state, "charger", None)
        reminder = plug_in_plan(
            car_plan_resp, monitor.snapshot(now, settings_cache) if monitor else None,
        )

        projected_soc_at_peak: float | None = None
        needed_soc: float | None = None
        confidence_level: str | None = None
        try:
            fp = await _forward_projection()
            if fp is not None and fp["deadline"] is not None:
                deadline = fp["deadline"]
                projected = fp["projected"]
                at_or_after = next((p for p in projected if p.start >= deadline), None)
                projected_soc_at_peak = (
                    at_or_after.soc_pct if at_or_after is not None
                    else (projected[-1].soc_pct if projected else None)
                )
                needed_soc = fp["need"].target_soc_pct
                confidence_level = plan_confidence(
                    data_quality=_data_quality(now),
                    forecast_skill=await _solar_forecast_skill(now),
                    freshness_ok=_freshness_ok(now),
                    battery_reachable=_battery_reachable(now),
                )["level"]
        except Exception:
            _log.warning("B-75: peak-risk projection gather failed (non-fatal)", exc_info=True)

        price_slots_tomorrow: list[Any] = []
        price_slots_today: list[Any] = []
        if price_source is not None:
            all_slots = list(price_source.slots())
            price_slots_tomorrow = [
                p for p in all_slots if p.start.astimezone(site_tz).date() == tomorrow
            ]
            price_slots_today = [
                p for p in all_slots if p.start.astimezone(site_tz).date() == now_local.date()
            ]
        appliance_tip: dict[str, Any] | None = None
        tip_hour = int(settings_cache.get("notify.appliance_tip_hour", 7))
        # Only build the inputs inside the detector's own 3 h send window (it is a no-op outside).
        if (bool(settings_cache.get("notify.appliance_tip", True)) and price_slots_today
                and dev_mode not in ("mock", "replay")
                and not isinstance(price_source, MockPriceSource)
                and tip_hour <= now_local.hour < tip_hour + 3):
            appliance_tip = gather_appliance_tip_inputs(
                ctx, now, price_slots_today, _consumer_start_advice_inputs)
            appliance_tip["send_hour"] = tip_hour

        ev_expensive: dict[str, Any] | None = None
        if (bool(settings_cache.get("notify.ev_expensive", True)) and car_charging_now
                and price_source is not None and dev_mode not in ("mock", "replay")
                and not isinstance(price_source, MockPriceSource)):
            policy = policy_from_settings(settings_cache)
            horizon = now + timedelta(hours=25)
            ev_expensive = {
                "price_slots": [p for p in price_source.slots()
                                if now - timedelta(hours=24) <= p.start < horizon],
                "import_fee_eur_per_kwh": (
                    0.0 if policy.price_includes_all_fees else policy.import_fee_eur_per_kwh),
                "kwh": float(settings_cache.get("ev.charge_kwh", 20.0) or 20.0),
                "charger_kw": float(settings_cache.get("ev.charger_kw", 11.0) or 11.0),
                "min_saving_eur": float(
                    settings_cache.get("notify.ev_expensive_min_eur", 1.0) or 0.0),
            }

        # Issue #128: last fresh measurement per device from the freshness tracker (#79).
        battery_last = freshness.last_update("battery") if freshness is not None else None
        p1_last = freshness.last_update("grid") if freshness is not None else None
        battery_stand: str | None = None
        battery_stand_confirmed = True
        p1_stand: str | None = None
        if controller is not None:
            battery_stand_confirmed = not bool(controller.last_command_unconfirmed)
            mode = controller.last_confirmed_action
            if mode is not None and battery_stand_confirmed:
                battery_stand = {
                    PhysicalMode.AUTO: "zelfverbruik",
                    PhysicalMode.CHARGE: "laden",
                    PhysicalMode.DISCHARGE: "ontladen",
                    PhysicalMode.IDLE: "stilstand",
                }.get(mode, mode.value)
        try:
            sample = _current_sample(now)
            if sample is not None and getattr(sample, "grid_power_w", None) is not None:
                p1_stand = f"{int(round(sample.grid_power_w))} W"
        except Exception:
            pass
        if ctx.vehicle and ctx.vehicle.needs_attention(now):
            await notifier.send(
                "ev_tibber_link", "Controleer je Tibber-koppeling",
                "Open Instellingen → Auto en laden om de koppeling te controleren.",
                dedupe_key=f"ev_tibber_link:{now_local.date()}",
            )
        thr_min = int(settings_cache.get("notify.device_unreachable_minutes") or 15)
        thr = timedelta(minutes=max(5, thr_min))

        # #82: what EMS last commanded vs. the towers' actual mode family. Nothing is commanded in
        # watch-only, so the check is off there. No tower read → None (changes nothing).
        # "Commanded" = a write the device CONFIRMED and EMS still wants: last_requested_action
        # alone goes stale on a rejected write that reverted to AUTO and on the out-of-band AUTO
        # restores (shutdown, startup-safe, overrun), which only update last_confirmed_action.
        commanded_mode: str | None = None
        laggards: list[tuple[str | None, str]] | None = None
        confirmed = follow_check_commanded(controller, dry_run=dry_run)
        if confirmed is not None:
            commanded_mode = confirmed.value
            try:
                # Blocking device I/O on cache expiry — keep it off the event loop.
                towers = await asyncio.to_thread(control.current_towers_recent, now)
                if towers and any(t.online for t in towers):  # offline = unreachable's job
                    laggards = [(t.role, t.mode) for t in cluster_laggards(confirmed, towers)]
            except Exception:
                _log.debug("#82 tower read for not-following failed (non-fatal)", exc_info=True)

        await _run_detectors(
            store, notifier, now_local,
            p50_by_slot_tomorrow=p50_tomorrow, typical_daily_kwh=typical_daily_kwh,
            car_plan=reminder, car_charging_now=car_charging_now,
            projected_soc_at_peak=projected_soc_at_peak, needed_soc=needed_soc,
            confidence_level=confidence_level, price_slots_tomorrow=price_slots_tomorrow,
            device_states=_device_unreachable_state,
            battery_last_fresh_at=battery_last, p1_last_fresh_at=p1_last,
            battery_stand=battery_stand, battery_stand_confirmed=battery_stand_confirmed,
            p1_stand=p1_stand, unreachable_threshold=thr, dry_run=dry_run,
            charge_blocked_by_cap=bool(
                control is not None and control.charge_blocked_by_cap
            ),
            commanded_mode=commanded_mode, laggards=laggards,
            not_following_state=_not_following_state,
            appliance_tip=appliance_tip,
            ev_expensive=ev_expensive,
        )

    async def _run_recovery_cycle(now: datetime) -> None:
        """Missed-window recovery side effects (SPEC §8.12 / B-16), once per cycle on the same
        cadence as the detectors and DELIBERATELY independent of dry_run — a missed cheap window is
        worth surfacing during dry-run acceptance too. Diagnoses the FRESH (pre-recovery) plan and,
        on a missed window, validates the catch-up + audits + notifies (rate-limited). The plan the
        controller acts on is reshaped in `_current_plan` through the same validator + caps; this
        loop only makes it observable. Fail-safe — an error is logged, never propagated."""
        pp = await asyncio.to_thread(_plan_with_recovery)
        if pp is None:
            return
        plan_now, prices, plan, _status, catch = pp
        # Recovery was already computed for the plan the controller/UI will see; pass the
        # resulting catch-up through the side-effect path without rebuilding or re-diagnosing it.
        if catch is None:
            return
        soc = await asyncio.to_thread(_current_soc, plan_now)
        if soc is None:
            return  # unknown SoC (#134) — skip recovery side effects rather than invent 0%
        await _run_recovery(
            plan, plan_now, soc_pct=soc, prices=prices,
            enabled=bool(settings_cache["planner.recovery_enabled"]), tz=site_tz,
            cache_store=cache_store, notifier=notifier, audit_store=audit_store,
            validate_fn=_validate_plan_obj, precomputed_catch=catch, precomputed_status=_status,
            cap_blocked=bool(control is not None and control.charge_blocked_by_cap),
            max_buy_price=settings_cache.get("strategy.summer_max_topup_price"),
            degradation_eur_per_kwh=float(
                settings_cache.get("planner.degradation_eur_per_kwh", 0.05)),
            risk_margin_eur_per_kwh=float(
                settings_cache.get("planner.risk_margin_eur_per_kwh", 0.02)),
            max_buy_eur_per_kwh=float(
                settings_cache.get("planner.max_buy_eur_per_kwh", 0.0)),
            **_recovery_sizing(),
        )

    async def _run_canonical_forecast_cycle(now: datetime) -> None:
        """Gather the live solar forecast + the learned baseline load profile and hand them to
        `_run_canonical_forecast` (the 18:00 day-ahead canonical snapshot, design §4.3). Cheap
        gate FIRST — outside [18:00, 20:00) the (possibly expensive) profile/forecast gather is
        skipped; past 20:00 `_run_canonical_forecast` is still called (with empty/placeholder
        gathered inputs it will never use) purely so it can record a missed day in
        `_canonical_forecast_state` / notify — see that function's OBSERVABILITY note. Fail-safe —
        a gather error is logged, never propagated."""
        if store is None:
            return
        now_local = now.astimezone(site_tz)
        if now_local.hour < 18:
            return
        if now_local.hour >= 20:
            await _run_canonical_forecast(
                store, cache_store, now, site_tz, solar_slots=[], solar_source_name="",
                load_profile=None, state=_canonical_forecast_state, notifier=notifier)
            return
        tomorrow = now_local.date() + timedelta(days=1)
        if cache_store is not None:
            try:
                if await asyncio.to_thread(
                    cache_store.get, f"ledger:canonical:{tomorrow.isoformat()}"
                ) is not None:
                    # Already snapshotted tomorrow today — don't rebuild the profile, but the
                    # state box should still reflect the success (it may have already been set by
                    # an earlier cycle, but a fresh restart starts with last_success_date=None).
                    _canonical_forecast_state["ok"] = True
                    _canonical_forecast_state["last_success_date"] = tomorrow.isoformat()
                    return
            except Exception:
                _log.debug("canonical forecast dedupe pre-check failed (non-fatal)", exc_info=True)
        drows = await store.recent_derived(2016)  # ~7 days of derived history for the profile
        rrows = await store.recent_raw(2016)
        fallback_w = settings_cache["battery.overnight_load_kwh"] * 1000.0 / 12.0
        # B-64: weekday/weekend + season (+ weather when solar is present on rows).
        profile = build_load_profile(
            attach_solar(drows, rrows),
            site_tz,
            fallback_w=fallback_w,
            enhanced=True,
            as_of=now,
        )
        solar_slots = (await asyncio.to_thread(solar_forecast.slots)
                       if solar_forecast is not None else [])
        source_name = type(solar_forecast).__name__ if solar_forecast is not None else "none"
        await _run_canonical_forecast(
            store, cache_store, now, site_tz, solar_slots=solar_slots,
            solar_source_name=source_name, load_profile=profile,
            state=_canonical_forecast_state, notifier=notifier)

    async def _notify_loop(stop: asyncio.Event) -> None:
        """Periodic forecast-driven notifications (BACKLOG B-75) + the Sunday weekly-digest
        delivery (BACKLOG B-58) + the 18:00 canonical day-ahead forecast snapshot (design §4.3).
        Its own tiny loop (not `_control_loop` — see `_run_detector_cycle`'s docstring), started
        whenever a store + notifier exist regardless of dry_run/controller. Fail-safe: a gathering
        error is logged and the loop just retries next cycle."""
        while True:
            try:
                await asyncio.wait_for(stop.wait(), timeout=control_cycle_seconds)
                return
            except TimeoutError:
                pass
            try:
                await _run_detector_cycle(datetime.now(UTC))
            except Exception:
                _log.exception("detector cycle failed; retry next cycle (fail-safe)")
            try:
                await _run_recovery_cycle(datetime.now(UTC))
            except Exception:
                _log.exception("recovery cycle failed; retry next cycle (fail-safe)")
            try:
                await _run_canonical_forecast_cycle(datetime.now(UTC))
            except Exception:
                _log.exception("canonical forecast cycle failed; retry next cycle (fail-safe)")
            try:
                await notifier.flush_deferred()  # quiet hours ended: send what was held
            except Exception:
                _log.exception("deferred push flush failed; retry next cycle (fail-safe)")
            try:
                await _run_weekly_digest(
                    store, cache_store, notifier, datetime.now(UTC), site_tz,
                    lambda m: gather_digest(ctx, m))
            except Exception:
                _log.exception("weekly digest cycle failed; retry next cycle (fail-safe)")
            try:
                await _run_store_health_check(
                    recorder, notifier, datetime.now(UTC), site_tz, _store_unhealthy_state)
            except Exception:
                _log.exception("store-health check failed; retry next cycle (fail-safe)")
            try:
                await _run_disk_check(store.db_path, notifier, _disk_state)
            except Exception:
                _log.exception("disk check failed; retry next cycle (fail-safe)")
            try:
                from ems.runtime.heartbeat import control_completed, control_silence
                if not _control_silence_state["restored"]:
                    _control_silence_state["since"] = _open_control_silence(
                        await store.notifications_between(
                            (_now_utc() - timedelta(days=30)).isoformat(),
                            "2100-01-01T00:00:00+00:00", limit=500))
                    _control_silence_state["restored"] = True
                await _run_control_silence_check(
                    control_silence(), notifier, datetime.now(UTC), _control_silence_state,
                    threshold_s=max(900.0, 3 * control_cycle_seconds),
                    completed=control_completed())
            except Exception:
                _log.exception("control silence check failed; retry next cycle (fail-safe)")
            try:
                # #478: outages the external watchdog recorded while EMS was down → one in-app
                # notification each (deduped; in-app only — the watchdog already pushed).
                from ems.watchdog import import_outages
                await import_outages(store, Path(store.db_path).parent / "watchdog", tz=site_tz)
            except Exception:
                _log.exception("watchdog outage import failed; retry next cycle (fail-safe)")

    async def _saldering_loop(stop: asyncio.Event) -> None:
        """Run the end-of-saldering check at boot and then every control cycle. Fail-safe."""
        while True:
            try:
                await _run_saldering_transition(_now_utc())
            except Exception:
                _log.exception("saldering transition failed; retry next cycle (fail-safe)")
            try:
                await asyncio.wait_for(stop.wait(), timeout=control_cycle_seconds)
                return
            except TimeoutError:
                pass

    async def _run_saldering_transition(now: datetime) -> None:
        """Notice before 1 Jan 2027, automatic switch of a stored net_metering model after it."""
        if settings_store is None:
            return

        async def _reload() -> None:
            settings_cache.update(effective_settings(await settings_store.all()))
            control.invalidate_cycle_caches()

        outcome = await saldering.run_transition(
            today=now.astimezone(site_tz).date(),
            settings_cache=settings_cache,
            settings_store=settings_store,
            state_store=override_store,
            notifier=notifier,
            audit_store=audit_store,
            now=now,
            on_settings_changed=_reload,
        )
        if outcome == "switched":
            _saldering_box["switched_at"] = now.isoformat()
            _saldering_box["switched_from"] = "net_metering"

    @app.get("/health/live")
    def live() -> dict:
        # boot_id (I2): the client polls this after a 202 restart until a DIFFERENT boot_id answers,
        # proving the NEW process is up (a plain "alive" could be the old one mid-shutdown).
        from ems.runtime.heartbeat import snapshot as heartbeat_snapshot
        return {
            "status": "alive",
            "boot_id": app.state.boot_id,
            "progress": heartbeat_snapshot(),
        }

    def _readiness(now: datetime) -> Readiness:
        """Layered readiness for a control system (energy review #7): alive / dashboard / sensing /
        planning / control. Robust — every input is guarded so health never raises."""
        try:
            dq = _data_quality(now)
        except Exception:
            _log.debug("readiness: data-quality probe failed (non-fatal)", exc_info=True)
            dq = "unsafe"
        plan_valid = True
        plan_ok = False
        try:
            pp = _current_plan(now)
            plan_ok = pp is not None and bool(pp[2].slots)
            if pp is not None:
                plan_valid = _validate_plan_obj(pp[2], now).ok
        except Exception:
            _log.debug("readiness: plan validation probe failed (non-fatal)", exc_info=True)
            plan_ok, plan_valid = False, False
        storage_ok = False
        if store is not None:
            try:
                storage_ok = store.integrity_probe()
            except Exception:
                _log.debug("readiness: storage integrity probe failed", exc_info=True)
        return compute_readiness(
            store_ok=storage_ok,
            # Sensing needs both the freshness badge AND a known live SoC (#134): LiveSource can
            # keep returning a seeded 0.0 while freshness is separately stale/missing; soc_ready
            # closes that gap for /health/ready and the control arming path.
            sensing_ok=dq != "unsafe" and control.soc_ready(now),
            plan_ok=plan_ok,
            data_quality=dq,
            plan_valid=plan_valid,
            operational=not dry_run,
            capability_ok=control_ctx.capability is not None,
        )

    @app.get("/health/ready")
    def ready() -> dict:
        # Public probe (#237): status only — no dry_run/dev_mode and no readiness layers that
        # encode armed-vs-watching (control_ready / summary). Full readiness stays on
        # authenticated surfaces (/api/status, diagnostics).
        r = _readiness(datetime.now(UTC))
        return {"status": "ready" if r.dashboard_ready else "starting"}

    @app.get("/api/auth")
    async def auth_status(request: Request) -> dict:
        # Two independent auth systems share this one discovery endpoint (identity system added in
        # Task 8; this branch takes priority once wired). `/api/auth` is EXEMPT (authz.EXEMPT_PATHS)
        # so `_AccessMiddleware` never attaches `scope["auth_principal"]` here — resolve the bearer
        # token ourselves via the same `_resolve_principal` the identity gate uses, so
        # `authenticated`/`user` are truthful for an already-logged-in caller.
        if auth_store is not None:
            principal = await _resolve_principal(request)
            language = None
            if principal is not None:
                # Presentation-only: a DB hiccup here must never break auth discovery (a 500
                # would bounce a valid session to the login screen).
                try:
                    language = await auth_store.get_language(principal.user_id)
                except Exception:
                    _log.warning("auth discovery: language lookup failed", exc_info=True)
            return {
                "required": True,
                "authenticated": principal is not None,
                "onboarding_needed": not app.state.users_exist,
                "user": ({"username": principal.username, "role": principal.role,
                          "language": language}
                         if principal is not None else None),
                # Task 9: tells the client whether the onboarding form must show the
                # shared-token field (anti-seizure — only relevant while onboarding is open
                # AND a legacy shared token is actually configured).
                "shared_token_required": (not app.state.users_exist)
                                         and _effective_web_token() is not None,
            }
        # Legacy shared-token mode (no user system wired): lets the UI show a token field only
        # when writes are protected, and reflect auth state. UNCHANGED — old tests depend on this
        # exact 2-key shape.
        return {"required": _effective_web_token() is not None,
                "authenticated": _authorized(request)}

    @app.get("/api/freshness")
    def freshness_snapshot() -> dict:
        # Flat {signal: state} map — kept for iOS FreshnessSnapshot + existing e2e mocks.
        if freshness is None:
            return {}
        return freshness.snapshot(datetime.now(UTC))

    @app.get("/api/device-health")
    def device_health_endpoint() -> dict:
        """Consumer-facing per-source freshness + summary badge (B-38 / issue #79)."""
        return _device_health_payload(datetime.now(UTC))

    @app.get("/api/setup/checklist")
    async def setup_checklist_endpoint() -> dict:
        """Read-only onboarding checklist (#290). Login required; no settings/control writes."""
        now = datetime.now(UTC)
        store_ok = False
        if store is not None:
            try:
                store_ok = store.integrity_probe()
            except Exception:
                _log.debug("setup checklist: history-store probe failed (non-fatal)", exc_info=True)
                store_ok = False
        driver = battery
        if driver is None and controller is not None:
            driver = getattr(controller, "driver", None)
        # Cached CapabilityReport (startup / settings apply) — no battery probe on GET (#290).
        cap = control_ctx.capability
        p1_paired = cap.p1_paired if cap is not None else False
        battery_present = driver is not None
        battery_ok = cap is not None
        grid_fuse_unset = settings_cache.get("control.grid_fuse", "unset") == "unset"
        # #294: the location step is done only when the user saved a pin (not the schema default).
        stored_keys: set[str] = set()
        if settings_store is not None:
            try:
                stored_keys = set((await settings_store.all()).keys())
            except Exception:
                _log.debug("setup checklist: settings read failed (non-fatal)", exc_info=True)
        location_set = "site.lat" in stored_keys and "site.lon" in stored_keys
        car_ip_set = bool(str(settings_cache.get("meters.car_ip") or "").strip())

        def _core():
            dq = _data_quality(now)
            plan_valid = True
            plan_ok = False
            try:
                pp = _current_plan(now)
                plan_ok = pp is not None and bool(pp[2].slots)
                if pp is not None:
                    plan_valid = _validate_plan_obj(pp[2], now).ok
            except Exception:
                plan_ok, plan_valid = False, False
            soc_ready = control.soc_ready(now) if control is not None else False
            sensing_ok = dq != "unsafe" and soc_ready
            snap = freshness.snapshot(now) if freshness is not None else {}
            tomorrow_kwh = None
            if location_set and solar_forecast is not None and tz is not None:
                try:
                    tomorrow_kwh = tomorrow_forecast_kwh(
                        solar_forecast.slots(), real_forecast_fetched_at(solar_forecast), now, tz,
                    )
                except Exception:
                    _log.debug("setup checklist: forecast read failed (non-fatal)", exc_info=True)
            return build_setup_checklist(
                store_ok=store_ok,
                sensing_ok=sensing_ok,
                plan_ok=plan_ok,
                data_quality=dq,
                plan_valid=plan_valid,
                operational=not dry_run,
                capability_ok=control_ctx.capability is not None,
                freshness=snap,
                battery_ok=battery_ok,
                battery_present=battery_present,
                p1_paired=p1_paired,
                soc_ready=soc_ready,
                prices_live=_prices_kind() == "live",
                forecast_ok=_forecast_ok_for_quality(),
                grid_fuse_unset=grid_fuse_unset,
                location_set=location_set,
                forecast_tomorrow_kwh=tomorrow_kwh,
                ev_ok=car_ip_set and snap.get("ev") == "fresh",
            ).to_dict()

        return await asyncio.to_thread(_core)

    @app.get(
        "/api/dashboard",
        response_model=DashboardResponse,
        response_model_exclude_unset=True,
    )
    def dashboard_snapshot(request: Request, api_version: int = Query(default=1, ge=1)) -> dict:
        """Return one timestamped dashboard snapshot for clients that need a coherent read."""
        if api_version != 1:
            raise HTTPException(status_code=406, detail="unsupported dashboard api version")
        now = datetime.now(UTC)
        generated_at = now.isoformat()
        sections: dict[str, object] = {
            "status": status(),
            "freshness": freshness_snapshot(),
        }
        degraded_sections: list[str] = []
        for name, producer in (("prices", lambda: prices(request)), ("alerts", alerts_endpoint)):
            try:
                sections[name] = producer()
            except Exception:
                _log.warning("dashboard snapshot section failed: %s", name, exc_info=True)
                sections[name] = None
                degraded_sections.append(name)
        try:
            sections["device_health"] = _device_health_payload(now)
        except Exception:
            _log.warning("dashboard snapshot section failed: device_health", exc_info=True)
            sections["device_health"] = None
            degraded_sections.append("device_health")
        from ems import vacation

        away = vacation.status(settings_cache, now, site_tz)

        # Additive: end of saldering. Omitted (not null) outside its window — old apps ignore it.
        change = saldering.export_change(
            settings_cache, _now_utc().astimezone(site_tz).date(),
            switched_at=_saldering_box["switched_at"],
        )
        if change is not None:
            sections["export_change"] = change
        return {
            "api_version": 1,
            "generated_at": generated_at,
            "degraded_sections": degraded_sections,
            **sections,
            **({"away": away} if away is not None else {}),  # vacation mode (additive)
        }

    def _personal_day(request: Request, slots, now: datetime, serving_backup: bool) -> dict | None:
        # Same read access as the dashboard for signed-in household members.
        # Legacy deployments may allow guests to see prices without a token.
        if auth_store is None and not _authorized(request):
            return None
        # Keep the optional briefing independent of live prices and every control path.
        try:
            from ems import vacation
            from ems.personal_day import personal_day

            day = personal_day(db_path=getattr(store, "db_path", None), slots=slots,
                               now=now, zone=site_tz, backup=serving_backup)
            day["zone"] = str(site_tz)
            absence = vacation.window(settings_cache)
            for part in (day, day["tomorrow"]):
                local_day = date_cls.fromisoformat(part["day"])
                part["weekend"] = local_day.weekday() >= 5
                part["away"] = bool(absence and absence[0] <= local_day <= absence[1])
                if part["away"]:
                    part["windows"] = {}
            if day["away"]:
                day["usage"] = None
        except Exception as exc:
            _log.debug("Personal day unavailable (%s)", type(exc).__name__)
            return None
        return day

    @app.get("/api/prices")
    def prices(request: Request) -> dict:
        if price_source is None:
            return {
                "currency": "EUR",
                "resolution": "quarter_hourly",
                "current_eur_per_kwh": None,
                "slots": [],
                "serving_fixed_backup": False,
            }
        slots = price_source.slots()
        serving_backup = bool(getattr(price_source, "serving_fixed_backup", False))
        now = datetime.now(UTC)
        # Additive (dashboard alignment): cheap/normal/expensive per slot + the "price now" block,
        # one definition for web and app. Old clients ignore these keys. No labels on the fixed
        # backup tariff — it is a stand-in, not a market signal.
        tiers = {} if serving_backup else tier_by_start(slots, site_tz)
        return {
            "personal_day": _personal_day(request, slots, now, serving_backup),
            "currency": "EUR",
            "resolution": "quarter_hourly",
            "current_eur_per_kwh": current_price(slots, now),
            "serving_fixed_backup": serving_backup,
            "tier_basis": "day_quartiles",
            "now": None if serving_backup else price_now(slots, tiers, now),
            "bands": [] if serving_backup else price_bands(slots, tiers),
            "slots": [
                {
                    "start": s.start.isoformat(),
                    "eur_per_kwh": s.eur_per_kwh,
                    "origin": getattr(s, "origin", "live"),
                    "tier": tiers.get(s.start),
                }
                for s in slots
            ],
        }

    @app.get("/api/alerts")
    def alerts_endpoint() -> dict:
        now = datetime.now(UTC)
        # Take ONE snapshot and derive both the alert list and the data-quality badge from it, so
        # they can never disagree (a second snapshot could shift if the recorder marks a signal).
        snap = freshness.snapshot(now) if freshness is not None else {}
        dq = data_quality(
            snap, prices_ok=_prices_ok(), forecast_ok=_forecast_ok_for_quality()
        )
        # Override banner needs effective intent; write-failure alerts do NOT use preview() —
        # preview/_gate never emit unconfirmed/failed_* (B-09 / #73). Sticky decide() outcome +
        # last_command_unconfirmed are the production signals.
        intent, _reason, override_active, _tgt, _pw, _v, _ca = _effective_intent(now)
        observed = _current_mode(now)
        outcome: str | None = None
        last_unconfirmed = False
        if controller is not None:
            last_unconfirmed = bool(controller.last_command_unconfirmed)
            sticky = controller.last_write_outcome
            if sticky in ("failed_recovered", "failed_unrecovered", "unconfirmed"):
                outcome = sticky
            elif last_unconfirmed:
                outcome = "unconfirmed"
        # B-09: confirmed AUTO gates wording that would over-claim failsafe — requires last
        # confirmed action AND observed mode AUTO, with no unconfirmed command outstanding.
        confirmed_auto = (
            controller is not None
            and controller.last_confirmed_action is PhysicalMode.AUTO
            and not last_unconfirmed
            and observed is PhysicalMode.AUTO
        )
        price_horizon_ok: bool | None = None
        control_overrun = False
        if control is not None:
            ph = control.price_horizon_status
            if ph is not None:
                price_horizon_ok = ph.ok
            control_overrun = bool(control.control_overrun_active)
        # #126 / PR #148: startup-without-live-prices (a) vs Tibber outage (b / b-watch).
        # Device-health strip maps these keys onto the prices row (#79).
        mock_blocked = (
            isinstance(price_source, MockPriceSource)
            and bool(settings_cache.get("control.operational"))
        )
        tibber_since = None
        if not mock_blocked and price_source is not None:
            unavail = getattr(price_source, "unavailable_since", None)
            if callable(unavail):
                tibber_since = unavail()
        from ems.settings import live_mock_forecast_in_use

        live_mock_forecast = live_mock_forecast_in_use(
            solar_forecast, settings_cache, dev_mode,
        )
        charge_blocked = bool(control is not None and control.charge_blocked_by_cap)
        # F-48: sampled days past noon without both rollup rows. Empty as soon as they exist.
        rollup_gaps = (
            missing_rollup_days(store.db_path, _now_utc().astimezone(site_tz))
            if store is not None else []
        )
        alerts = derive_alerts(
            snap, dry_run=dry_run, decision_outcome=outcome,
            confirmed_auto=confirmed_auto, last_command_unconfirmed=last_unconfirmed,
            price_horizon_ok=price_horizon_ok, control_overrun=control_overrun,
            mock_prices_blocked_operational=mock_blocked,
            tibber_unavailable_since=tibber_since,
            site_tz=site_tz,
            live_mock_forecast_provider=live_mock_forecast,
            charge_blocked_by_cap=charge_blocked,
            rollup_missing_days=rollup_gaps,
        )
        out = [{"key": a.key, "severity": a.severity, "message": a.message,
                "safe": a.safe, "action": a.action, "ems_doing": a.ems_doing} for a in alerts]
        if override_active:
            ov = override_box["ov"]
            until = ov.expires_at.astimezone(site_tz).strftime("%H:%M") if ov.expires_at else "?"
            # If the override was HELD (validator/fail-safe blocked it), say so — never claim
            # it's "forcing" the requested action when the battery is actually at self-consumption.
            held = ov.intent is not None and intent is not ov.intent
            if held:
                msg = (f"Manual override held until {until} — safety checks blocked the "
                       "requested action, so EMS is holding self-consumption")
                safe = ("EMS is protecting the battery by holding self-consumption instead "
                        "of forcing an action the §8.11 validator rejected.")
                action = ("Nothing needed — EMS applies your override automatically once the "
                          "blocking condition clears, or cancel it now from Manual control.")
                ems_doing = ("EMS keeps self-use and will apply your override once the safety "
                             "checks allow it.")
            else:
                msg = f"Manual override: forcing {intent.value if intent else '?'} until {until}"
                safe = ("You're intentionally directing the battery; EMS still enforces "
                        "its safety checks underneath.")
                action = (f"Nothing needed — the override ends automatically at {until}, or "
                          "cancel it now from Manual control.")
                ems_doing = ("EMS is applying your manual override and will return to the "
                             "automatic plan when it expires.")
            out.append({"key": "manual_override_active", "severity": "warning", "message": msg,
                        "safe": safe, "action": action, "ems_doing": ems_doing})
        # Cluster mismatch (a tower not following the commanded mode) — surfaced prominently, not
        # just in the audit log, because it means part of the battery isn't doing what was asked.
        laggard_sig = _drift_box.get("sig")
        if laggard_sig:
            ips = ", ".join(ip for ip, _mode in laggard_sig)
            out.append({
                "key": "battery_cluster_mismatch", "severity": "warning",
                "message": f"Battery cluster mismatch — tower(s) {ips} are not following "
                           "the commanded mode. The EMS commands the master; a tower that "
                           "doesn't follow keeps running its own mode.",
                "safe": "The mismatched tower is running its own onboard self-use mode; EMS "
                        "is not claiming the whole cluster matches yet.",
                "action": f"Check tower(s) {ips} — power-cycle or reconnect it if it hasn't "
                          "rejoined the commanded mode after a few cycles.",
                "ems_doing": "EMS keeps commanding the master Indevolt tower; laggards keep "
                             "their own mode until they rejoin.",
            })
        return {"data_quality": dq, "alerts": out}

    @app.get("/api/decision")
    async def decision_endpoint() -> dict:
        # What the controller would do right now, and why. An active override wins over the plan.
        if controller is None:
            now = datetime.now(UTC)
            # Still expose the canonical plan reason (same object as /api/battery-plan) even when
            # there is no controller to preview a physical mode.
            structured = await _canonical_decision_reason(now)
            solar_basis = getattr((_current_plan() or (None,))[-1], "solar_basis", None)
            return {"intent": None, "desired_mode": None, "applied": False,
                    "outcome": "unconfigured", "reason": "no controller",
                    "plan_reason": None, "override_active": False,
                    "decision_reason": structured,
                    "solar_basis": solar_basis,
                    "buy_pool": structured.get("buy_pool")}
        now = datetime.now(UTC)

        # All the blocking/sync work (cached source/price/forecast reads + a read-only preview that
        # may read battery mode) runs off the event loop, so a slow device can't freeze the loop.
        # Warm load profile first so the no_plan reason matches battery-plan (#84).
        await _forward_projection()

        def _snapshot():
            car_charging = _car_charging(now)
            intent, reason, override_active, tgt, pw, val, car_action = _effective_intent(now)
            if intent is None:
                dr = _decision_reason_dict(now)
                solar_basis = getattr((_current_plan() or (None,))[-1], "solar_basis", None)
                return None, {"intent": None, "desired_mode": None, "applied": False,
                              "outcome": "no_plan", "reason": "no plan slot for now",
                              "plan_reason": None, "override_active": False,
                              "car_charging": car_charging,
                              "decision_reason": dr,
                              "solar_basis": solar_basis,
                              "buy_pool": dr.get("buy_pool")}
            # preview() is read-only — a GET must never write to the battery or mutate counters.
            # Pass the coalesced observed mode so this poll doesn't read battery mode every cycle.
            # car_session keeps the previewed mode honest (DISCHARGE, not AUTO) in a car session.
            car_session = car_action is not None and car_action.action == "discharge"
            d = controller.preview(intent, now, target_soc=tgt, power_w=pw,
                                   observed_mode=_current_mode(now), manual=override_active,
                                   priority=car_charging, car_session=car_session,
                                   commitment=intent is BatteryIntent.GRID_CHARGE_TO_TARGET)
            home = home_state(
                _readiness(now), intent=str(d.intent), override_active=override_active,
                simulated=dev_mode != "live",
            )
            return (intent, reason, override_active, tgt, pw, val, d, car_charging, home), None

        computed, early = await asyncio.to_thread(_snapshot)
        if early is not None:
            return early
        intent, reason, override_active, tgt, pw, val, d, car_charging, home = computed
        # Phrase the deterministic plan reason via the explainer (verbatim unless AI is on; cached).
        explained = await _explain(
            reason, {"intent": str(intent), "desired_mode": str(d.desired_mode)}
        )
        # B-74 / #84 slice 2: structured reason alongside the legacy string fields (same object as
        # /api/battery-plan) so web advanced/decision and logs can render one story.
        structured = await asyncio.to_thread(_decision_reason_dict, now)
        solar_basis = getattr((_current_plan() or (None,))[-1], "solar_basis", None)
        return {
            "intent": d.intent,
            "desired_mode": d.desired_mode,
            "applied": d.applied,
            "outcome": d.outcome,
            "reason": d.reason,
            "plan_reason": reason,
            "plan_reason_explained": explained["text"],
            "explanation_source": explained["source"],
            "decision_reason": structured,
            "solar_basis": solar_basis,
            "buy_pool": structured.get("buy_pool"),
            "override_active": override_active,
            # Surfaced so the dashboard can show "car charging — battery held".
            "car_charging": car_charging,
            # §8.11 plan validation (status + findings) so the UI can show why control is held —
            # reuse the result _effective_intent already computed (no second plan rebuild).
            "plan_validation": (val.to_dict() if val is not None else None),
            # The energy amount travelling with the mode (energy review P2.4): plan/commitment
            # target SoC for an active GRID_CHARGE (None for self-consumption/hold) → UI
            # "target SoC X%" (not pack SoC — honest-partial can sit well below measured).
            "target_soc": tgt,
            # #177: active GRID_CHARGE commitment surviving restart (or null).
            "charge_commitment": (
                controller.charge_commitment.to_dict()
                if getattr(controller, "charge_commitment", None) is not None
                else None
            ),
            # The single top-of-dashboard headline + tone the homeowner reads first (emotional #1).
            "home_state": home,
        }

    async def _diagnostics_snapshot(now: datetime) -> dict:
        from ems.settings import live_mock_forecast_in_use

        prices_ok = _prices_ok()
        forecast_ok = _forecast_ok_for_quality()
        forecast_mock_on_live = live_mock_forecast_in_use(
            solar_forecast, settings_cache, dev_mode,
        )
        # Actually probe the stores so a broken DB shows as a failed check, not a silent pass.
        store_ok = False
        if store is not None:
            try:
                await store.table_names()
                store_ok = True
            except Exception:
                _log.debug("diagnostics: history-store probe failed (non-fatal)", exc_info=True)
                store_ok = False
        settings_ok = False
        if settings_store is not None:
            try:
                await settings_store.all()
                settings_ok = True
            except Exception:
                _log.debug("diagnostics: settings-store probe failed (non-fatal)", exc_info=True)
                settings_ok = False
        # probe() is a SYNC, possibly-networked call — run it off the event loop and guard it so an
        # unreachable battery shows as a warn check, not a 500 (and never blocks the loop).
        # Prefer create_app `battery`; fall back to controller.driver so live installs do not
        # report "no battery driver" when ModeController already holds the Indevolt driver.
        driver = battery
        if driver is None and controller is not None:
            driver = getattr(controller, "driver", None)
        p1_paired = False
        battery_present = driver is not None
        battery_ok = False
        if driver is not None:
            try:
                p1_paired = (await asyncio.to_thread(driver.probe)).p1_paired
                battery_ok = True
            except Exception:
                _log.debug("diagnostics: battery probe failed (non-fatal)", exc_info=True)
                battery_ok = False
        # data-quality / plan / readiness all run sync helpers that touch cached source/price/
        # forecast reads — compute them off the event loop so a slow device can't stall /api/health.
        def _core():
            return (_data_quality(now), _current_plan(now) is not None, _readiness(now).to_dict())

        dq, plan_ok, readiness = await asyncio.to_thread(_core)
        # The car-charging guard needs the EV meter to see the car; on + live + no EV meter = blind.
        ev_guard_blind = (
            bool(settings_cache.get("control.hold_battery_when_car_charging"))
            and dev_mode == "live"
            and not (settings_cache.get("meters.car_ip") or "").strip()
        )
        # #197: fuse choice still at schema default `unset` → System CHECK (do not pretend known).
        grid_fuse_unset = settings_cache.get("control.grid_fuse", "unset") == "unset"
        rollup_gaps = (
            missing_rollup_days(store.db_path, now.astimezone(site_tz))
            if store is not None else []
        )
        # Refine boot-time block reason with on-disk yaml + restart-pending so Run mode does not
        # tell operators to re-edit a file that already allows live (stale process).
        arming_kw = _arming_watch_kwargs()
        live_block = (
            watch_only_block_reason(
                settings_cache, config_dry_run=config_dry_run, **arming_kw,
            )
            if dry_run else None
        )
        checks = build_diagnostics(
            dev_mode=dev_mode, dry_run=dry_run,
            dry_run_block_reason=live_block if live_block is not None else (
                dry_run_block_reason if dry_run else None
            ),
            data_quality=dq,
            prices_ok=prices_ok, forecast_ok=forecast_ok,
            forecast_mock_on_live=forecast_mock_on_live,
            battery_ok=battery_ok, p1_paired=p1_paired,
            battery_present=battery_present,
            plan_ok=plan_ok,
            store_ok=store_ok, settings_store_ok=settings_ok,
            auth_required=_effective_web_token() is not None,
            identity_auth=auth_store is not None,
            freshness=freshness.snapshot(now) if freshness is not None else None,
            ev_guard_blind=ev_guard_blind,
            grid_fuse_unset=grid_fuse_unset,
            rollup_missing_count=len(rollup_gaps),
        )
        # Observability: how much is currently cached (reused instead of refetched / re-spent).
        cache_stats = None
        if cache_store is not None:
            try:
                cache_stats = await asyncio.to_thread(cache_store.breakdown)
            except Exception:
                _log.debug("diagnostics: cache breakdown failed (non-fatal)", exc_info=True)
                cache_stats = None
        # Long-run diagnostics (review): DB/WAL size + sample row counts, and recorder health so a
        # stuck recorder (full disk, DB lock, dead device) is VISIBLE, not just inferred from stale.
        storage = None
        if store is not None:
            try:
                storage = await store.db_stats()
            except Exception:
                _log.debug("diagnostics: db_stats failed (non-fatal)", exc_info=True)
                storage = None
            # Durability status (SPEC §11): the last scheduled-backup outcome + retained count, so
            # a silently-failing backup is visible alongside DB size. Copied out of the loop's box.
            if storage is not None:
                storage["backup"] = dict(_backup_state)
                storage["disk"] = {k: _disk_state[k] for k in ("free_bytes", "low")}
                storage["integrity_ok"] = store.last_integrity_ok
                # 18:00 canonical-forecast job status (design §4.3) — a dead job is otherwise
                # invisible until a gap shows up in forecasts.csv or the accuracy surfaces.
                storage["canonical_forecast"] = dict(_canonical_forecast_state)
                # Store self-heal visibility (B-49): the recorder's consecutive persist-failure
                # streak (the operator-visible "samples aren't storing" signal) + the last time the
                # history store had to discard + reopen a dead shared connection.
                storage["history_store"] = {
                    "consecutive_persist_failures": (
                        recorder.health()["consecutive_failures"] if recorder is not None else 0),
                    "last_reheal_iso": store.reheal_stats()["last_reheal_iso"],
                }
        from ems.control.loop_counters import LOOP_COUNTERS
        from ems.perf import build_perf_block
        # B-74 / #84 slice 2: structured reason on diagnostics (same object as /api/battery-plan).
        # Guard like every other probe here — a planner exception must not 500 the System page.
        decision_reason = None
        try:
            decision_reason = await _canonical_decision_reason(now)
        except Exception:
            _log.debug("diagnostics: decision_reason failed (non-fatal)", exc_info=True)
            decision_reason = empty_decision_reason(
                summary="Decision reason unavailable.",
            ).to_dict()
        lock_status = StorageContext().lock_status()
        return {
            "overall": overall_status(checks),
            "checks": [c.to_dict() for c in checks],
            "cache": cache_stats,
            "readiness": readiness,
            "storage": storage,
            "recorder": recorder.health() if recorder is not None else None,
            "perf": build_perf_block(),
            # Thin soak counters (#179) — diagnostics UI / structured logs only (no /metrics).
            "control_loop": LOOP_COUNTERS.snapshot(),
            "decision_reason": decision_reason,
            # F-45: per-store lock incident + the process-wide retry counter.
            "storage_locks": lock_status["stores"],
            "storage_write_retries": lock_status["storage_write_retries"],
            # F-48 / #342: sampled days past noon that still lack an energy+finance rollup.
            "rollup_missing_count": len(rollup_gaps),
        }

    @app.get("/api/charge-need")
    def charge_need_endpoint():
        # Advisory: how much the battery should hold by tonight, from current SoC + battery config.
        # Coalesced SoC (shared window) — don't read the battery on every poll of this card.
        # Unknown/stale SoC (#134): 204 so the frontend clears the card (`fill` failed → null)
        # instead of a null-float payload that crashes ChargeTarget.toFixed.
        s = settings_cache
        soc = _current_soc(datetime.now(UTC))
        if soc is None:
            return Response(status_code=204)
        return compute_charge_need(
            soc_pct=soc,
            usable_kwh=s["battery.usable_kwh"],
            min_reserve_soc=_effective_floor_soc(),
            night_reserve_kwh=s["battery.night_reserve_kwh"],
            overnight_load_kwh=s["battery.overnight_load_kwh"],
            round_trip_efficiency=s["planner.round_trip_efficiency"],
        ).to_dict()

    def _spawn_override_cycle() -> None:
        """Apply a just-saved override on the battery NOW (don't wait a full control cycle). The
        slot is reserved in the outstanding-write registry SYNCHRONOUSLY at submission — BEFORE the
        asyncio.Task is created — so the refuse-when-busy restart gate sees this override via the
        registry alone (spec §B.0.2). RESERVE-BUT-NEVER-REFUSE: the override queues behind the
        current writer via run_cycle's `control_lock` and applies as soon as that writer completes —
        it is NOT coalesced/deferred to the periodic tick just because a cycle is outstanding (that
        would silently delay clear/return-to-AUTO and car-guard re-evaluation). The reserve +
        leak-safe release wiring lives in `ControlService.spawn_override_cycle` (a pre-start-cancel
        or spawn-failure can't orphan the slot); we inject `_spawn_tracked` as the task spawner
        (strong ref + crash logging). No-op when there's nothing to run (dry-run / draining)."""
        control.spawn_override_cycle(
            lambda coro: _spawn_tracked(coro, "Override control cycle", _override_tasks))

    def _remote_via(request: Request) -> dict:
        """Audit detail for a command sent from a paired phone away from home."""
        if not request.scope.get("ems_remote"):
            return {}
        who = request.scope.get("ems_device_principal")
        return {"via": "remote", "device": getattr(who, "device_name", None),
                "user": getattr(who, "username", None)}

    @app.get("/api/override")
    def get_override() -> dict:
        now = datetime.now(UTC)
        return {**override_box["ov"].to_dict(now), "options": [i.value for i in BatteryIntent]}

    @app.post("/api/override")
    async def set_override(request: Request, body: dict | None = None) -> JSONResponse:
        # Auth is enforced centrally by the _enforce_access middleware (writes always gated).
        if override_store is None:
            return JSONResponse({"detail": "override store not configured"}, status_code=503)
        body = body or {}
        raw_intent = body.get("intent")
        now = datetime.now(UTC)
        via = _remote_via(request)
        # A null/"none"/missing intent clears the override (return to following the plan).
        if raw_intent in (None, "", "none"):
            await override_store.delete(_OV_INTENT, _OV_EXP)
            override_box["ov"] = OVERRIDE_NONE
            if audit_store is not None:
                await audit_store.append(
                    now.isoformat(), "manual_override",
                    "Manual override cleared — back to the automatic plan",
                    {"action": "clear", **via},
                )
            if not dry_run:
                # apply now, not next cycle — slot reserved AT SUBMISSION so the registry sees it
                _spawn_override_cycle()
            return JSONResponse(get_override())
        # Away from home a phone may only hold the battery full (or clear): never export or
        # discharge on someone's behalf from outside the house.
        if request.scope.get("ems_remote") and not (
                isinstance(raw_intent, str) and raw_intent in REMOTE_INTENTS):
            return JSONResponse({"detail": "intent_not_allowed_remotely",
                                 "allowed": sorted(REMOTE_INTENTS)}, status_code=403)
        errors: dict[str, str] = {}
        try:
            intent = BatteryIntent(raw_intent)
        except ValueError:
            errors["intent"] = f"must be one of: {', '.join(i.value for i in BatteryIntent)}"
        minutes = body.get("minutes", 60)
        if isinstance(minutes, bool) or not isinstance(minutes, (int, float)):
            errors["minutes"] = "must be a number of minutes"
        elif not (MIN_MINUTES <= minutes <= MAX_MINUTES):
            errors["minutes"] = f"must be between {MIN_MINUTES} and {MAX_MINUTES}"
        if errors:
            return JSONResponse({"detail": "invalid override", "errors": errors}, status_code=422)
        expires = now + timedelta(minutes=int(minutes))
        await override_store.set_many({_OV_INTENT: intent.value, _OV_EXP: expires.isoformat()})
        override_box["ov"] = Override(intent=intent, expires_at=expires)
        if audit_store is not None:
            await audit_store.append(
                now.isoformat(), "manual_override",
                f"Manual override: {intent.value} for {int(minutes)} min",
                {"action": "set", "intent": intent.value, "minutes": int(minutes),
                 "expires_at": expires.isoformat(), **via},
            )
        # Apply the override on the battery NOW (and audit the confirmed result) instead of waiting
        # up to a full control cycle — what the operator expects when they press "charge". The cycle
        # slot is reserved at SUBMISSION so the restart gate observes it via the registry alone.
        if not dry_run:
            _spawn_override_cycle()
        return JSONResponse(get_override())

    def _must_charge_watch_only() -> bool:
        if dry_run:
            return True
        return not bool(settings_cache.get("control.operational", False))

    def _must_charge_steering_ok(now: datetime) -> bool:
        """Prices, a probed battery and a known SoC — otherwise the resident override is refused."""
        from ems.price_quality import validate_price_horizon

        if price_source is None or _current_soc(now) is None:
            return False
        horizon = validate_price_horizon(price_source.slots(), now=now, site_tz=site_tz)
        if not horizon.ok:
            return False
        return can_plan_must_charge(control_ctx.capability)

    def _must_charge_body(now: datetime) -> dict:
        rec = must_charge_box.get("rec")
        soc = _current_soc(now)
        active = rec is not None and rec.engages(now, soc)
        reason = must_charge_box.get("warning") if active else None
        target_met = rec is not None and soc is not None and rec.target_soc <= soc <= 100
        if rec is not None and not target_met:
            if not _must_charge_steering_ok(now):
                reason = GEEN_STURING
            elif override_box["ov"].active(now):
                reason = "Handmatige bediening heeft voorrang op het laaddoel"
            elif not _must_charge_watch_only() and _data_quality(now) == "unsafe":
                reason = "Laden gepauzeerd — actuele meetgegevens ontbreken"
        body = public_view(
            rec, now, site_tz,
            watch_only=_must_charge_watch_only(),
            unreachable_reason=reason,
            active=active,
            target_met=target_met,
        )
        saved = must_charge_box.get("progress")
        if body["scheduled"] and rec.price_limit is not None:
            limit = control.adaptive_cfg().must_charge_max_price_eur_per_kwh
            body["price_limit"] = rec.effective_limit(limit)
        if saved and body["scheduled"] and rec.keep_until_deadline:
            body.update(notify_risk=saved["notify_risk"], notify_success=saved["notify_success"])
        return body

    def _goal_graph(now):
        saved = must_charge_box.get("progress")
        if not saved or not saved.get("state"):
            return {}
        if saved["state"] in progress.FINAL:
            if now - datetime.fromisoformat(saved["updated"]) >= timedelta(days=1):
                return {}
        elif now >= datetime.fromisoformat(saved["deadline"]):
            return {}
        internal = {"rate_w", "watts", "zero_since", "warned", "notify_risk", "notify_success"}
        body = {k: v for k, v in saved.items() if k not in internal}
        example = must_charge_box.get("price_example")
        if (example and saved["state"] == "risk" and saved["reason"] == "price"
                and example[0] == (saved["created"], saved["updated"])):
            body["price_example"] = example[1]
        return {"goal_progress": body}

    def _goal_model(rate=None):
        model = _battery_model()
        cap = control_ctx.capability
        maximum = min(model.max_charge_w, cap.max_charge_w) if cap else model.max_charge_w
        return replace(model, max_charge_w=min(maximum, rate or maximum))

    def _estimate(rec, now, soc, preview=False, *, options=None, kind="base"):
        blocked = None
        if _must_charge_watch_only():
            blocked = "watch"
        elif override_box["ov"].active(now):
            blocked = "manual"
        elif soc is None or not _must_charge_steering_ok(now) or _data_quality(now) == "unsafe":
            blocked = "data"
        goal = warning = watts = option = None
        if not blocked:
            if preview:
                cfg = control.adaptive_cfg()
                cfg = replace(
                    cfg, resident_must_charge_target_soc=rec.target_soc,
                    resident_must_charge_deadline=rec.deadline, resident_timed_goal=True,
                    resident_rate_w=None,
                    resident_price_limit=rec.effective_limit(cfg.must_charge_max_price_eur_per_kwh),
                )
                built = control.build_plan_now(now, preview=rec, preview_config=cfg)
            else:
                built = control.current_plan(now)
            if built:
                _, prices, plan = built
                if preview:
                    from ems.planner.must_charge import explain_resident_override
                    warning = explain_resident_override(
                        plan, prices, now, soc_pct=soc, adaptive_cfg=cfg,
                    )
                else:
                    warning = must_charge_box.get("warning")
                projected = control._project_plan(plan, now, soc, allow_no_solar=True)
                if projected:
                    goal = charge_goal(
                        rec, dict(now=now, current_soc=soc, plan=plan, projected=projected),
                        _goal_model(None if preview else must_charge_box.get("rate_w")),
                        watch_only=False, paused=False, warning=None,
                    )
                    if preview and options is not None and (not warning or kind == "base"):
                        from ems.web.charge_goal import charge_option
                        option = charge_option(
                            rec, now, soc, _goal_model(), plan, projected, prices,
                            cfg.resident_price_limit or cfg.must_charge_max_price_eur_per_kwh, kind,
                        )
                slot = plan.intent_at(now)
                if (not preview and slot and slot.intent is BatteryIntent.GRID_CHARGE_TO_TARGET
                        and slot.deadline == rec.deadline and soc < rec.target_soc):
                    sample = _current_sample(now)
                    measured = control_ctx.sample_cache.get("power_at")
                    if sample and measured and 0 <= (now - measured).total_seconds() < 30:
                        watts = max(0, -sample.battery_power_w)
        result = progress.evaluate(
            rec, now, soc, goal, blocked=blocked, warning=warning,
            start_margin_seconds=(
                control_cycle_seconds if rec.keep_until_deadline and not watts else 0
            ),
            minimum=max(_effective_floor_soc() + 5, getattr(control_ctx.capability,
                                                           "min_target_soc", 0) or 0),
        )
        # Offer only alternatives the save path can accept, including start margin.
        if option and (kind == "base" or (option["ready_at"] and result["state"] == "on_track")):
            options.append(option)
        return result, watts

    def _goal_notice(rec, saved):
        if notifier is None or _must_charge_watch_only():
            return
        target = f"{rec.target_soc:g}%"
        at = rec.deadline.astimezone(site_tz).strftime("%H:%M")
        if saved["state"] == "reached" and saved["notify_success"]:
            key, title = "charge_goal_reached", "Laaddoel gehaald"
            body = f"Je batterij stond op {saved['soc_pct']:g}%. Je doel was {target}."
        elif (saved["state"] in ("risk", "pending", "paused") and saved["notify_risk"]
              and not saved.get("warned")):
            key, title = "charge_goal_risk", "Laaddoel in gevaar"
            why = {
                "stalled": "De batterij laadt niet volgens plan.",
                "price": "Er zijn te weinig goedkope momenten.",
                "budget": "De daglimiet is bereikt.",
                "manual": "Je handmatige bediening gaat voor.",
                "data": "EMS mist metingen of prijzen.",
                "time": "Er is te weinig laadtijd.",
                "tight": "Het laden moet op tijd starten. Er is weinig speling.",
            }.get(saved["reason"], "Bekijk je laadplan.")
            body = f"{target} om {at} is onzeker. {why}"
            saved["warned"] = True
        else:
            return
        _spawn_tracked(notifier.send(key, title, body, dedupe_key=key + rec.created.isoformat()),
                       "Charge goal notification", goal_tasks)

    def _price_example(rec, now, soc, rate):
        from ems.planner.must_charge import explain_resident_override
        from ems.web.charge_goal import price_comparison

        cfg = control.adaptive_cfg()
        cap = cfg.must_charge_max_price_eur_per_kwh
        higher = raised_limit(cap)
        if cfg.resident_price_limit is not None:
            return None
        if higher <= cap or soc is None:
            return None
        # The comparison must respect measured charge rates and the same daily limits.
        trial = replace(
            cfg, resident_must_charge_target_soc=rec.target_soc,
            resident_must_charge_deadline=rec.deadline, resident_timed_goal=True,
            resident_rate_w=rate, resident_price_limit=higher,
        )
        built = control.build_plan_now(now, preview=rec, preview_config=trial)
        if not built:
            return None
        _, prices, plan = built
        if explain_resident_override(plan, prices, now, soc_pct=soc, adaptive_cfg=trial):
            return None
        baseline = control.current_plan(now)
        if not baseline:
            return None
        _, original_prices, original = baseline
        return price_comparison(
            rec, now, soc, _goal_model(rate),
            (original, control._project_plan(original, now, soc, allow_no_solar=True),
             original_prices),
            (plan, control._project_plan(plan, now, soc, allow_no_solar=True), prices),
            cap, higher,
        )

    async def _track_goal(now):
        rec = must_charge_box.get("rec")
        if rec is None or not rec.keep_until_deadline or now >= rec.deadline:
            return
        prev = must_charge_box.get("progress") or progress.begin(rec)
        soc = _current_soc(now)
        result, watts = _estimate(rec, now, soc)
        rate = progress.measured_rate(
            prev, now, watts, _goal_model().max_charge_w, control_cycle_seconds,
        )
        if rate != must_charge_box.get("rate_w"):
            must_charge_box["rate_w"] = rate
            control.invalidate_cycle_caches()
            result, watts = _estimate(rec, now, soc)
        saved = progress.record(prev, result, watts=watts, rate=rate)
        _goal_notice(rec, saved)
        must_charge_box.pop("price_example", None)
        if saved["state"] == "risk" and saved["reason"] == "price":
            try:
                example = _price_example(rec, now, soc, rate)
                if example:
                    revision = (saved["created"], saved["updated"])
                    must_charge_box["price_example"] = (revision, example)
            except Exception:
                _log.exception("Could not compare charge price limits")
        must_charge_box["progress"] = saved
        await override_store.set_many({progress.KEY: saved})
        if (audit_store is not None and prev.get("state")
                and saved["events"] != prev["events"]
                and saved["state"] in ("risk", "adjusted", "on_track")):
            await audit_store.append(
                now.isoformat(), progress.AUDIT_CHANGE, "Charge plan updated",
                {**saved["events"][-1], "target_soc": rec.target_soc,
                 "deadline": rec.deadline.isoformat(), "previous_eta": prev.get("ready_at")},
            )

    async def _goal_loop(stop):
        # Independent of dashboard polling and the five-minute device write cycle.
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=60)
                return
            except TimeoutError:
                pass
            try:
                await _check_goal(_now_utc())
            except Exception:
                _log.exception("Could not update charge goal")

    async def _settle_must_charge(now: datetime) -> None:
        if must_charge_box.get("rec") is not None:
            await _warm_live(now)
        async with goal_lock:
            await _settle_locked(now)

    async def _settle_locked(now: datetime) -> None:
        rec = must_charge_box.get("rec")
        if rec is None:
            return
        cause = rec.end_cause(now, _current_soc(now))
        if cause is None:
            return
        must_warning = must_charge_box.get("warning")
        final_soc = _current_soc(now)
        if rec.keep_until_deadline:
            saved = progress.finish(
                must_charge_box.get("progress") or progress.begin(rec), rec, now, final_soc,
                control_ctx.sample_cache.get("soc_at"),
            )
            # The first poll may reuse a sample from just before the deadline.
            # The expired request can no longer steer. Allow the next fresh reading
            # within the evidence window before finalising an unknown outcome.
            if saved["state"] == "unknown" and now < rec.deadline + timedelta(seconds=120):
                return
            final_soc = saved["soc_pct"]
            if store is not None and saved.get("estimated_cost_eur") is not None:
                try:
                    from ems.web.charge_goal import observed_charge_cost
                    cadence = _sample_cadence_seconds()
                    start = rec.created - timedelta(seconds=cadence)
                    limit = history_row_cap((rec.deadline - start).total_seconds(), cadence)
                    raw = await store.raw_between(
                        start.isoformat(), rec.deadline.isoformat(), limit=limit,
                    )
                    prices = await _window_price_slots(
                        (start - timedelta(minutes=15)).isoformat(), rec.deadline.isoformat(),
                    )
                    saved["observed_cost_eur"] = observed_charge_cost(rec, raw, prices, cadence)
                except Exception:
                    _log.exception("Could not price charge history")
            if override_store is not None:
                await override_store.set_many({progress.KEY: saved}, remove=MUST_CHARGE_KEYS)
            must_charge_box["progress"] = saved
            _goal_notice(rec, saved)
        elif override_store is not None:
            await override_store.delete(*MUST_CHARGE_KEYS)
        must_charge_box["rate_w"] = None
        must_charge_box["rec"] = None
        must_charge_box["warning"] = None
        control.invalidate_cycle_caches()
        if audit_store is not None:
            await audit_store.append(
                now.isoformat(), AUDIT_END,
                f"Must-charge override ended ({cause})",
                {
                    "action": "end",
                    "cause": cause,
                    "soc_pct": final_soc,
                    "warning": must_warning,
                    "target_soc": rec.target_soc,
                    "deadline": rec.deadline.isoformat(),
                },
            )

    async def _check_goal(now):
        async with goal_lock:
            if not must_charge_box.get("rec"):
                return
            await _warm_live(now)
            await _settle_locked(now)
            last = (must_charge_box.get("progress") or {}).get("updated")
            if last and (now - datetime.fromisoformat(last)).total_seconds() < 45:
                return
            try:
                await _track_goal(now)
            except Exception:
                _log.exception("Could not update charge goal")

    control.settle_resident_override = _check_goal

    def _goal_revision(now):
        current = must_charge_box.get("rec")
        return current.created.isoformat() if current and current.deadline > now else "none"

    def _preview_options(rec, now):
        revision = _goal_revision(now)
        soc = _current_soc(now)
        options = []
        result, _ = _estimate(rec, now, soc, preview=True, options=options)
        lower = result["suggested_pct"]
        if lower is not None:
            check, _ = _estimate(replace(rec, target_soc=lower), now, soc, preview=True)
            if check["state"] != "on_track":
                result["suggested_pct"] = None
        at_risk = result["state"] == "risk" and result["reason"] != "data"
        if at_risk or (result["state"] == "on_track" and options and options[0]["cost_eur"] > 0):
            # Bound preview work. Each alternative must independently pass the planner.
            for hours in (1, 2, 4):
                later = rec.deadline + timedelta(hours=hours)
                if later - now > timedelta(hours=24):
                    break
                check, _ = _estimate(
                    replace(rec, deadline=later, expires=later), now, soc, preview=True,
                    options=options, kind="later",
                )
                if check["state"] == "on_track":
                    if not at_risk:
                        if len(options) > 1 and options[-1]["cost_eur"] < options[0]["cost_eur"]:
                            break
                        del options[1:]
                        continue
                    result["suggested_deadline"] = later.isoformat()
                    result["suggested_hhmm"] = later.astimezone(site_tz).strftime("%H:%M")
                    break
        if options and result["reason"] == "price":
            base = options[0]["limit"]
            if raised_limit(base) > base:
                _estimate(replace(rec, price_limit=raised_limit(base)), now, soc, preview=True,
                          options=options, kind="higher")
        return {"preview": {**result, "deadline": rec.deadline.isoformat(),
                            "options": options, "revision": revision}}

    preview_lock = asyncio.Lock()

    @app.get("/api/override/must-charge")
    async def get_must_charge(
        request: Request, target_soc: float | None = None, deadline: str | None = None,
    ) -> dict:
        now = _now_utc()
        if target_soc is not None or deadline is not None:
            target, _ = validate_target_soc(target_soc, _effective_floor_soc())
            due, _ = parse_deadline(deadline, now, site_tz)
            if target is None or due is None:
                return {"preview": None}
            rec = MustChargeOverride(target, due, now, due, True)
            async with preview_lock:
                return await asyncio.to_thread(_preview_options, rec, now)
        if not request.scope.get("ems_remote"):  # remote reads change nothing; the loop settles
            await _settle_must_charge(now)
        return _must_charge_body(now)

    @app.post("/api/override/must-charge")
    async def set_must_charge(request: Request, body: dict | None = None) -> JSONResponse:
        await _warm_live(_now_utc())
        async with goal_lock:
            return await _save_goal(request, body)

    async def _save_goal(request, body):
        if override_store is None:
            return JSONResponse({"detail": "override store not configured"}, status_code=503)
        now = _now_utc()
        if not _must_charge_steering_ok(now):
            return JSONResponse({"detail": GEEN_STURING}, status_code=422)
        body = body or {}
        errors: dict[str, str] = {}
        target, target_err = validate_target_soc(body.get("target_soc"), _effective_floor_soc())
        if target_err:
            errors["target_soc"] = target_err
        deadline, deadline_err = parse_deadline(body.get("deadline"), now, site_tz)
        if deadline_err:
            errors["deadline"] = deadline_err
        keep = body.get("keep_until_deadline", False)
        for key in ("notify_risk", "notify_success"):
            if key in body and not isinstance(body[key], bool):
                errors[key] = "must be a boolean"
        if not isinstance(keep, bool):
            errors["keep_until_deadline"] = "must be a boolean"
        if errors or target is None or deadline is None:
            return JSONResponse(
                {"detail": "invalid must-charge override", "errors": errors}, status_code=422,
            )
        rec = MustChargeOverride(
            target_soc=target, deadline=deadline, created=now, expires=deadline,
            keep_until_deadline=keep,
        )
        selected = []
        choice = body.get("choice")
        if "price_limit" in body or "choice" in body:
            # The server decides the only permitted increase. Never accept arbitrary caps
            # or silently apply a stale preview to a replacement goal.
            base = control.adaptive_cfg().must_charge_max_price_eur_per_kwh
            higher = choice == "higher"
            limit = raised_limit(base) if higher else base
            if (not keep or choice not in ("base", "higher", "later")
                    or type(body.get("price_limit")) not in (int, float)
                    or body["price_limit"] != limit or (higher and limit <= base)):
                return JSONResponse({"detail": "invalid charge option"}, status_code=422)
            if body.get("revision") != _goal_revision(now):
                return JSONResponse({"detail": "charge target changed"}, status_code=409)
            soc = _current_soc(now)
            if higher:
                original, _ = _estimate(rec, now, soc, preview=True)
                if original["reason"] != "price":
                    return JSONResponse({"detail": "recheck charge options"}, status_code=409)
                rec = replace(rec, price_limit=limit)
            trial, _ = _estimate(rec, now, soc, preview=True, options=selected, kind=choice)
            if not selected or (choice != "base" and trial["state"] != "on_track"):
                return JSONResponse({"detail": "recheck charge options"}, status_code=409)
        elif keep:
            # Standard requests (including older clients) remain usable without a quote.
            try:
                _estimate(rec, now, _current_soc(now), preview=True, options=selected)
            except Exception:
                _log.exception("Could not estimate original charge costs")
        initial = progress.begin(
            rec, body.get("notify_risk", True), body.get("notify_success", False),
        ) if keep else None
        if initial is not None and selected:
            initial["estimated_cost_eur"] = selected[0]["cost_eur"]
            initial["original"] = selected[0]["forecast"]
        await override_store.set_many({
            "override.must_charge.target_soc": rec.target_soc,
            "override.must_charge.deadline": rec.deadline.isoformat(),
            "override.must_charge.created": rec.created.isoformat(),
            "override.must_charge.expires": rec.expires.isoformat(),
            KEY_KEEP: keep,
            KEY_LIMIT: rec.price_limit,
            progress.KEY: initial,
        })
        must_charge_box["rec"] = rec
        must_charge_box["rate_w"] = None
        must_charge_box["progress"] = initial
        must_charge_box["warning"] = None
        control.invalidate_cycle_caches()
        if audit_store is not None:
            await audit_store.append(
                now.isoformat(), AUDIT_START,
                f"Must-charge override: {rec.target_soc:g}% by {rec.deadline.isoformat()}",
                {
                    "action": "start",
                    "target_soc": rec.target_soc,
                    "deadline": rec.deadline.isoformat(),
                    "created": rec.created.isoformat(),
                    "expires": rec.expires.isoformat(),
                    "keep_until_deadline": keep,
                    "price_limit": rec.price_limit, "choice": choice,
                    **_remote_via(request),
                },
            )
        control.plan_with_recovery(now)
        try:
            await _track_goal(now)
        except Exception:
            _log.exception("Initial charge estimate unavailable")
        return JSONResponse(_must_charge_body(now))

    @app.delete("/api/override/must-charge")
    async def cancel_must_charge(request: Request) -> JSONResponse:
        async with goal_lock:
            return await _cancel_goal(request)

    async def _cancel_goal(request):
        if override_store is None:
            return JSONResponse({"detail": "override store not configured"}, status_code=503)
        now = _now_utc()
        rec = must_charge_box.get("rec")
        await override_store.delete(*MUST_CHARGE_KEYS, progress.KEY)
        must_charge_box["progress"] = None
        must_charge_box["rate_w"] = None
        must_charge_box["rec"] = None
        must_charge_box["warning"] = None
        control.invalidate_cycle_caches()
        if rec is not None and audit_store is not None:
            await audit_store.append(
                now.isoformat(), AUDIT_CANCEL,
                "Must-charge override cancelled",
                {
                    "action": "cancel",
                    "target_soc": rec.target_soc,
                    "deadline": rec.deadline.isoformat(),
                    **_remote_via(request),
                },
            )
        return JSONResponse(_must_charge_body(now))

    # --- E-11 Trading portal (B-106 / B-107 / B-108) ---------------------------------------------
    _TEST_BATTERY_SECONDS = 120
    _trading_probe_tasks: set[asyncio.Task] = set()
    app.state.trading_probe_active = False
    _TRADING_DRY_RUN_REVIEWED_KEY = "trading.dry_run_reviewed_at"
    _ARM_STEP2_BLOCK_DETAIL = "Ontbreekt: stap 2 — bekijk de dry-run"

    def _trading_dry_run_reviewed_at(settings: dict) -> str | None:
        raw = settings.get(_TRADING_DRY_RUN_REVIEWED_KEY)
        if raw is None:
            return None
        text = str(raw).strip()
        return text or None

    def _trading_arm_gate(settings: dict, *, floor_block: str | None) -> tuple[bool, str | None]:
        """Whether a false→true arm is allowed now, and the NL block reason when not."""
        if bool(settings.get("control.allow_export_discharge", False)):
            return True, None
        if floor_block is not None:
            return False, floor_block
        if _trading_dry_run_reviewed_at(settings) is None:
            return False, _ARM_STEP2_BLOCK_DETAIL
        return True, None

    def _trading_floor_block_reason() -> str | None:
        """Why yaml/operational/arming floors block live battery writes (not data quality)."""
        if dry_run:
            return "yaml/control dry-run or mock/replay floor — no battery writes"
        if not bool(settings_cache.get("control.operational", False)):
            return "Watch only / control.operational off — no battery writes"
        if controller is None:
            return "no battery controller configured"
        if not controller.driver.armed:
            return "battery driver not armed"
        return None

    def _test_battery_block_reason(now: datetime) -> str | None:
        """Why Test batterij must refuse — floors first, then §8.11 unsafe (override parity)."""
        block = _trading_floor_block_reason()
        if block is not None:
            return block
        if _data_quality(now) == "unsafe":
            return (
                "Critical sensor data is unsafe — Test batterij refused "
                "(no forced discharge until grid/SoC inputs are fresh; §8.11 fail-safe)"
            )
        return None

    @app.get("/api/trading")
    def get_trading() -> dict:
        """Trading portal snapshot: settings, floors, T-vs-Z evaluation (B-106)."""
        now = datetime.now(UTC)
        s = settings_cache
        cfg = trading_config_from_settings(s, reserve_soc_pct=_effective_floor_soc())
        block = _trading_floor_block_reason()
        test_block = _test_battery_block_reason(now)
        armed = bool(s.get("control.allow_export_discharge", False))
        probe_active = bool(getattr(app.state, "trading_probe_active", False))
        if controller is not None and controller.export_probe_active(now):
            probe_active = True
        evaluation = {
            "enabled": cfg.enabled,
            "would_trade": False,
            "reason": "Geen prijs/plan — kan T-vs-Z nu niet beoordelen.",
            "t_eur": 0.0,
            "z_eur": 0.0,
            "extra_eur": 0.0,
        }
        quality = _data_quality(now)
        validator_status: str | None = None
        try:
            built = _build_plan_now(now)
            if built is not None:
                _now, prices, plan = built
                soc = _current_soc(now)
                if soc is None:
                    soc = float(s.get("battery.min_reserve_soc", 10.0))
                load_by = _load_by([p.start for p in prices]) if prices else {}
                evaluation = evaluate_trading(
                    plan, prices, now, cfg, soc_pct=float(soc), load_w_by=load_by,
                )
                try:
                    validator_status = _validate_plan_obj(plan, _now).status
                except Exception:
                    _log.debug(
                        "GET /api/trading validator badge failed (non-fatal)", exc_info=True,
                    )
        except Exception:
            _log.debug("GET /api/trading evaluation failed (non-fatal)", exc_info=True)
            evaluation = {
                "enabled": cfg.enabled,
                "would_trade": False,
                "reason": "T-vs-Z evaluatie mislukt — instellingen blijven beschikbaar.",
                "t_eur": 0.0,
                "z_eur": 0.0,
                "extra_eur": 0.0,
            }
        # T-vs-Z is a projection for the card. The act path still runs the §8.11 validator
        # and the dry-run floors; `validator` is that badge on the plan just built.
        evaluation = {
            **evaluation,
            "projection": True,
            "projection_note": (
                "T−Z is a projection of today's plan, not the act decision. "
                "The control loop still applies the validator and the dry-run floors "
                "before any mode switch."
            ),
            "data_quality": quality,
            "validator": validator_status,
        }
        reviewed_at = _trading_dry_run_reviewed_at(s)
        trading_on = bool(s.get("planner.trading_enabled", False))
        arm_allowed, arm_block_reason = _trading_arm_gate(s, floor_block=block)
        steps = [
            {
                "id": "advice",
                "ok": trading_on,
                "label": "Stap 1 — Trading aan (plan-only)",
                "missing": None if trading_on else "trading staat uit",
            },
            {
                "id": "dry_run",
                "ok": reviewed_at is not None,
                "label": "Stap 2 — Dry-run T-vs-Z bekeken",
                "missing": None if reviewed_at is not None else "niet vastgelegd",
            },
            {
                "id": "arm",
                "ok": armed,
                "label": "Stap 3 — Live export bewapend",
                "missing": None if armed else "nog niet bewapend",
            },
        ]
        return {
            "trading_enabled": bool(s.get("planner.trading_enabled", False)),
            "min_extra_eur": float(s.get("planner.trading_min_extra_eur", 0.50)),
            "max_export_kwh_per_day": float(s.get("planner.max_export_kwh_per_day", 0.0)),
            "export_mode": str(s.get("planner.export_mode", "peak_slice")),
            "export_price_model": str(s.get("prices.export_price_model", "spot_minus_tax")),
            "allow_export_discharge": armed,
            "probe_active": probe_active,
            "dry_run": bool(dry_run),
            "operational": bool(s.get("control.operational", False)),
            "writes_allowed": block is None,
            "block_reason": block,
            "test_battery_allowed": test_block is None,
            "test_battery_block_reason": test_block,
            "dry_run_reviewed_at": reviewed_at,
            "arm_allowed": arm_allowed,
            "arm_block_reason": arm_block_reason,
            "steps": steps,
            "evaluation": evaluation,
            "copy": {
                "house": "Pad Z = energie voor het huis (zelfconsumptie).",
                "sell": "Pad T = goedkoop laden / duur verkopen aan het net.",
            },
        }

    @app.post("/api/trading/dry-run-reviewed")
    async def trading_dry_run_reviewed(request: Request) -> JSONResponse:
        """Record trading step 2 (F-30 / #339): operator confirmed they reviewed T-vs-Z dry-run."""
        if settings_store is None:
            return JSONResponse(
                {"detail": "settings store not configured"}, status_code=503,
            )
        now = datetime.now(UTC)
        reviewed_at = now.isoformat()
        await settings_store.set_many({_TRADING_DRY_RUN_REVIEWED_KEY: reviewed_at})
        settings_cache.update(effective_settings(await settings_store.all()))
        settings_cache[_TRADING_DRY_RUN_REVIEWED_KEY] = reviewed_at
        if audit_store is not None:
            await audit_store.append(
                now.isoformat(),
                "trading_dry_run_reviewed",
                "Trading stap 2: dry-run T-vs-Z bekeken",
                {"reviewed_at": reviewed_at},
            )
        return JSONResponse({"ok": True, "reviewed_at": reviewed_at})

    async def _clear_trading_probe_override() -> None:
        """Best-effort clear of Test-batterij override + probe window (never touches arm flag)."""
        if controller is not None:
            controller.clear_export_probe()
        app.state.trading_probe_active = False
        try:
            if override_store is not None:
                await override_store.delete(_OV_INTENT, _OV_EXP)
        except Exception:
            _log.debug("trading probe clear override store failed", exc_info=True)
        override_box["ov"] = OVERRIDE_NONE

    @app.post("/api/trading/test-battery")
    async def trading_test_battery(request: Request) -> JSONResponse:
        """Bounded forced-DISCHARGE probe (B-107). Optional; not a gate for arming.

        Uses a ModeController export-probe window (does NOT flip `allow_export_discharge`) plus a
        short manual override so the control loop holds DISCHARGE until the window ends. Serialised
        on `control_lock`. Override is published only after a successful decide. Refuses when
        dry-run / Watch-only floors block writes, or when the car is charging.
        """
        del request  # auth via middleware
        now = datetime.now(UTC)
        await _warm_live(now)
        block = _test_battery_block_reason(now)
        if block is not None:
            return JSONResponse({"ok": False, "detail": block}, status_code=409)
        if override_store is None:
            return JSONResponse(
                {"ok": False, "detail": "override store not configured"}, status_code=503,
            )
        assert controller is not None
        if _car_charging(now):
            return JSONResponse(
                {
                    "ok": False,
                    "detail": "Car is charging — Test batterij refused (no forced export)",
                },
                status_code=409,
            )
        if app.state.trading_probe_active or controller.export_probe_active(now):
            return JSONResponse(
                {"ok": False, "detail": "Test batterij already running"}, status_code=409,
            )
        floor = _effective_floor_soc()
        power = float(settings_cache["battery.max_discharge_w"])
        until = now + timedelta(seconds=_TEST_BATTERY_SECONDS)
        armed_before = bool(controller.allow_export_discharge)
        app.state.trading_probe_active = True
        decision = None
        mode = None
        failure: JSONResponse | None = None
        try:
            # Hold the control lock across the probe window, decide, and any failure clear so a
            # queued cycle cannot observe an EXPORT probe that this request is about to roll back.
            async with control._ctx.control_lock:
                try:
                    late_block = _test_battery_block_reason(now)
                    if late_block is not None:
                        app.state.trading_probe_active = False
                        failure = JSONResponse(
                            {"ok": False, "detail": late_block}, status_code=409,
                        )
                    else:
                        # Window must be open before decide so unarmed EXPORT maps to DISCHARGE.
                        controller.begin_export_probe(until)
                        # Decide first — do NOT publish override until DISCHARGE actually lands.
                        decision = controller.decide(
                            BatteryIntent.EXPORT_FOR_PROFIT,
                            now,
                            target_soc=floor,
                            power_w=power,
                            manual=True,
                        )
                        mode = getattr(decision.desired_mode, "value", None)
                        ok = (
                            decision.outcome in ("applied", "unconfirmed")
                            and decision.desired_mode is PhysicalMode.DISCHARGE
                        )
                        if not ok:
                            await _clear_trading_probe_override()
                            failure = JSONResponse({
                                "ok": False,
                                "detail": decision.reason or (
                                    f"probe not applied ({decision.outcome})"
                                ),
                                "outcome": decision.outcome,
                                "mode": mode,
                            }, status_code=409)
                        else:
                            await override_store.set_many({
                                _OV_INTENT: BatteryIntent.EXPORT_FOR_PROFIT.value,
                                _OV_EXP: until.isoformat(),
                            })
                            override_box["ov"] = Override(
                                intent=BatteryIntent.EXPORT_FOR_PROFIT, expires_at=until,
                            )
                except Exception as exc:
                    await _clear_trading_probe_override()
                    failure = JSONResponse(
                        {"ok": False, "detail": f"probe failed: {exc}"}, status_code=500,
                    )
        except Exception as exc:
            # Lock itself failed — nothing is inside the critical section to race the clear.
            await _clear_trading_probe_override()
            return JSONResponse(
                {"ok": False, "detail": f"probe failed: {exc}"}, status_code=500,
            )
        if failure is not None:
            return failure
        assert decision is not None
        mode = getattr(decision.desired_mode, "value", None)
        if audit_store is not None:
            try:
                await audit_store.append(
                    now.isoformat(), "trading_test_battery",
                    f"Test batterij: {decision.outcome} → {decision.desired_mode} "
                    f"(probe window {_TEST_BATTERY_SECONDS}s; arm flag unchanged={armed_before}; "
                    "manual dwell/cap bypass)",
                    {
                        "outcome": decision.outcome,
                        "desired": mode,
                        "applied": decision.applied,
                        "reason": decision.reason,
                        "restore_after_s": _TEST_BATTERY_SECONDS,
                        "allow_export_unchanged": armed_before,
                    },
                )
            except Exception:
                _log.debug("trading_test_battery audit failed (non-fatal)", exc_info=True)

        async def _restore() -> None:
            try:
                await asyncio.sleep(_TEST_BATTERY_SECONDS)
                if controller is None:
                    return
                t = datetime.now(UTC)
                try:
                    if override_store is not None:
                        await override_store.delete(_OV_INTENT, _OV_EXP)
                        override_box["ov"] = OVERRIDE_NONE
                except Exception:
                    _log.debug("trading probe clear override failed", exc_info=True)
                async with control._ctx.control_lock:
                    controller.decide(
                        BatteryIntent.ALLOW_SELF_CONSUMPTION, t, manual=True, priority=True,
                    )
            finally:
                if controller is not None:
                    controller.clear_export_probe()
                    # Never touch allow_export_discharge — restore from settings is N/A.
                app.state.trading_probe_active = False

        task = asyncio.create_task(_restore())
        _trading_probe_tasks.add(task)
        task.add_done_callback(_trading_probe_tasks.discard)
        return JSONResponse({
            "ok": True,
            "detail": (
                f"Test batterij gestart ({decision.outcome}): forced discharge "
                f"~{_TEST_BATTERY_SECONDS // 60} min, daarna terug naar AUTO. "
                "Live export arming flag unchanged."
            ),
            "outcome": decision.outcome,
            "mode": mode,
            "allow_export_discharge": armed_before,
        })

    # --- I2 refuse-when-busy self-restart --------------------------------------------------------
    def _restart_pending() -> bool:
        """True when the live restart-tagged settings differ from the post-load boot fingerprint —
        i.e. a restart would apply a saved-but-not-yet-live change. Server-computed; surfaced on
        /api/auth/me (see ctx below)."""
        baseline = getattr(app.state, "restart_fingerprint", None)
        if baseline is None:
            return False
        return _restart_settings_fingerprint(settings_cache) != baseline

    async def _do_restart_trigger() -> None:
        """Response-attached background task: Starlette sends the 202 body, THEN awaits this. Runs
        the injectable `request_restart` (default self-SIGTERM). If it RAISES, clear the
        single-flight + draining flags and audit the failure so the process stays alive rather than
        wedged at 409 forever (belt-and-suspenders — the default trigger cannot fail).

        FIRST THING (synchronously, before any await): mark the restart COMMITTED and cancel the
        abort-watchdog. Setting the flag before yielding is what makes the trigger/watchdog handoff
        race-free — the single-threaded loop can't interleave this synchronous set with the
        watchdog's committed-check — so the watchdog never clears a genuinely-in-progress restart
        even if `request_restart` is an awaitable (it observes `committed` set before the await)."""
        app.state._restart_committed = True
        wd = app.state._restart_watchdog
        if wd is not None:
            wd.cancel()  # success path: trigger fired, so the un-wedge guard is no longer needed
        try:
            result = app.state.request_restart()
            if asyncio.iscoroutine(result):
                await result
        except Exception:
            app.state._restart_requested = False
            control.clear_draining()
            _log.exception("system restart trigger failed; cleared restart flags (no wedge)")
            await _audit_auth("system_restart_failed", "System restart trigger failed")

    # Injectable so a test can drop/replace the trigger to simulate it never firing (the endpoint
    # reads this at request time and hands it to the response-attached BackgroundTask).
    app.state._restart_trigger = _do_restart_trigger

    async def _restart_watchdog() -> None:
        """Un-wedge guard (P1). The SIGTERM trigger is a response-attached BackgroundTask, so
        Starlette runs it ONLY on a successful response send. If the request is cancelled / the
        client disconnects AFTER `mark_draining()` but before that task fires (mid-audit or
        mid-body-send), the trigger never runs — and nothing would ever clear `_restart_requested`
        or `draining`, wedging the controller FOREVER (control cycles suppressed, every restart
        retry 409) until an external restart. This INDEPENDENT task (not tied to the request, so
        request cancellation can't cancel it) waits a bounded time; if the trigger has NOT committed
        by then, it clears both flags and audits the abort so the controller recovers to normal
        operation. On the success path the trigger sets `_restart_committed` synchronously and
        cancels this task (and the SIGTERM takes the process down well within the window), so a
        genuine restart is never un-wedged."""
        try:
            await asyncio.sleep(app.state._restart_watchdog_seconds)
        except asyncio.CancelledError:
            return  # trigger fired and cancelled us — nothing to recover
        if app.state._restart_committed:
            return  # trigger ran (restart genuinely in progress) — leave the flags set
        app.state._restart_requested = False
        control.clear_draining()
        _log.warning(
            "restart trigger never ran (request aborted?); cleared restart flags (no wedge)")
        await _audit_auth(
            "system_restart_aborted",
            "System restart aborted before the trigger ran; restart flags cleared")

    # Registered ONLY when the identity system is wired: the legacy no-auth middleware branch
    # bypasses required_tier/requires_session, so exposing a restart route there would be ungated.
    if auth_store is not None:
        @app.post("/api/system/restart")
        async def system_restart(request: Request) -> JSONResponse:
            # ADMIN + interactive session is enforced at the gate (authz.ADMIN_PATHS +
            # _SESSION_ONLY_PATHS); this fail-closed check is defense in depth for a resolved actor.
            principal = request.scope.get("auth_principal")
            if principal is None:
                return _forbidden_error()
            # Fail cheap first: a self-SIGTERM with no supervisor just takes the process down for
            # good — refuse (no exit) and tell the operator to use the manual script.
            if not _is_supervised():
                return JSONResponse(
                    {"detail": "not supervised; restart manually via scripts/restart.sh",
                     "reason": "not_supervised"},
                    status_code=409,
                )
            # Single-flight check-and-set, then the idle-and-safe read, then set draining — ALL
            # synchronous with NO `await` between them, so the snapshot cannot change underfoot
            # and a second concurrent request can never also pass — it 409s on the latch.
            if app.state._restart_requested:
                # Busy (single-flight): an explicit `reason` so the client treats it as
                # "keep the button + retry", NOT as the unsupervised→manual-hint case.
                return JSONResponse(
                    {"detail": "restart already in progress", "reason": "in_progress"},
                    status_code=409)
            app.state._restart_requested = True
            idle, reason = control.idle_for_restart()
            if not idle:
                app.state._restart_requested = False  # release: nothing is restarting
                return JSONResponse(
                    {"detail": "controller is mid-operation — try again in a few seconds",
                     "reason": reason},
                    status_code=409,
                )
            control.mark_draining()  # belt-and-suspenders: block any new write in the exit window
            # Arm the abort-watchdog SYNCHRONOUSLY here (still before any await), as an INDEPENDENT
            # task: if this request is cancelled during the audit await / body send and the
            # response-attached trigger below never fires, the watchdog un-wedges the flags. Reset
            # `_restart_committed` first so a prior (aborted) attempt can't make the watchdog think
            # this one already committed.
            app.state._restart_committed = False
            app.state._restart_watchdog = asyncio.get_running_loop().create_task(
                _restart_watchdog())
            # Battery is confirmed-AUTO with no writer outstanding, so the ensuing SIGTERM shutdown
            # is safe with the EXISTING _shutdown_restore untouched (it sees AUTO and no-ops).
            await _audit_auth(
                "system_restart", f"System restart requested by {principal.username}",
                actor=principal.username, actor_id=principal.user_id)
            return JSONResponse(
                {"restarting": True, "boot_id": app.state.boot_id},
                status_code=202,
                # runs AFTER the body is sent; read at request time so a test can drop/replace it.
                background=BackgroundTask(app.state._restart_trigger),
            )

    def _battery_cluster(now: datetime) -> tuple[list[dict], dict | None]:
        """Per-tower readings + the cluster aggregate, via the COALESCED tower read (so polling
        /api/battery doesn't hit every Indevolt tower on every dashboard refresh). Empty/None for
        the mock source (no per-tower reader) or before the first successful read."""
        towers = _current_towers(now)
        if not towers:
            return [], None
        rows = [
            {"ip": t.ip, "role": t.role, "soc_pct": t.soc_pct, "power_w": t.power_w,
             "capacity_kwh": t.capacity_kwh, "online": t.online, "mode": t.mode}
            for t in towers
        ]
        online = [t for t in towers if t.online and t.soc_pct is not None]
        if not online:
            return rows, None
        caps = [t.capacity_kwh for t in online]
        all_caps = all(c and c > 0 for c in caps)
        aggregate = {
            "soc_pct": round(aggregate_soc(online), 1),
            "power_w": round(sum(t.power_w for t in online), 1),
            "capacity_kwh": round(sum(caps), 2) if all_caps else None,
            "online_towers": len(online),
            "total_towers": len(towers),
        }
        return rows, aggregate

    @app.get("/api/battery")
    def battery_endpoint() -> dict:
        towers, aggregate = _battery_cluster(datetime.now(UTC))
        out: dict[str, Any] = {
            "current_mode": None, "capabilities": None,
            "towers": towers, "aggregate": aggregate,
            **_battery_floor_payload(),
        }
        topology = BatteryTopology(normalize_tower_ips(
            settings_cache.get("battery.indevolt_ip"),
            settings_cache.get("battery.indevolt_ips_extra"),
        ))
        out["topology"] = {
            "tower_count": topology.tower_count,
            "label": topology.label,
            "configured": topology.is_configured,
        }
        # Same fallback as diagnostics: live wiring used to leave `battery` None while the
        # ModeController held the real Indevolt driver — expose that driver here too.
        batt = battery
        if batt is None and controller is not None:
            batt = getattr(controller, "driver", None)
        if batt is None:
            return out
        try:
            cap = batt.probe()
            out["current_mode"] = batt.current_mode()
        except Exception:
            _log.debug("/api/battery: probe failed (non-fatal)", exc_info=True)
            return out
        out["capabilities"] = {
            "services": list(cap.services),
            "energy_mode_options": list(cap.energy_mode_options),
            "has_standby": cap.has_standby,
            "has_grid_charge_switch": cap.has_grid_charge_switch,
            "p1_paired": cap.p1_paired,
            "max_charge_w": cap.max_charge_w,
            "max_discharge_w": cap.max_discharge_w,
            # Vendor-neutral capability model (#112 slice b); Indevolt-flavoured keys stay
            # until slice d moves them into adapter `details`.
            "supports_discharge_control": cap.supports_discharge_control,
            "supports_grid_charge": cap.supports_grid_charge,
            "supports_standby": cap.supports_standby,
            "min_power_w": cap.min_power_w,
            "min_target_soc": cap.min_target_soc,
        }
        return out

    def _savings_snapshot(now: datetime) -> dict:
        policy = policy_from_settings(settings_cache)
        export_model = str(settings_cache.get("prices.export_price_model", "spot_minus_tax"))
        snapshot = EconomicSnapshot.from_tariff_policy(
            policy, export_model=export_model,
            round_trip_efficiency=float(settings_cache.get("planner.round_trip_efficiency", 0.90)),
            degradation_eur_per_kwh=float(
                settings_cache.get("planner.degradation_eur_per_kwh", 0.05)),
            risk_margin_eur_per_kwh=float(
                settings_cache.get("planner.risk_margin_eur_per_kwh", 0.02)),
            energy_tax_eur_per_kwh=float(
                settings_cache.get("prices.energy_tax_eur_per_kwh", ETAX_2027)),
            fixed_feed_in_eur_per_kwh=float(
                settings_cache.get("prices.fixed_feed_in_eur_per_kwh", 0.01)),
        )
        snapshot_metadata = snapshot.metadata()
        pp = _current_plan(now)
        if pp is None:
            return {
                "today_eur": None,
                "economic_snapshot": snapshot_metadata,
                "tariff_warnings": [w.to_dict() for w in validate_tariff_policy(
                    policy,
                    export_model=str(settings_cache.get(
                        "prices.export_price_model", "spot_minus_tax")),
                )],
            }
        _now, prices, plan = pp
        by_start = {p.start: p.eur_per_kwh for p in prices}
        return {
            "today_eur": estimate_daily_savings_eur(
                plan, by_start, tariff_policy=policy,
                efficiency=snapshot.round_trip_efficiency,
                degradation_eur_per_kwh=snapshot.degradation_eur_per_kwh,
                risk_margin_eur_per_kwh=snapshot.risk_margin_eur_per_kwh,
            ),
            "economic_snapshot": snapshot_metadata,
            "tariff_warnings": [w.to_dict() for w in validate_tariff_policy(
                policy,
                export_model=str(settings_cache.get("prices.export_price_model", "spot_minus_tax")),
            )],
        }

    # Planning knobs that shape the plan — the ONLY settings included in a replay bundle. Explicit
    # allow-list, so no meter IP, token, key or location can ever leak into an export (privacy §12).
    _REPLAY_SETTING_KEYS = (
        "strategy.nightly_full",
        "strategy.mode", "strategy.summer_grid_topup", "strategy.summer_max_topup_price",
        "battery.usable_kwh", "battery.min_reserve_soc", "battery.night_reserve_kwh",
        "battery.overnight_load_kwh", "battery.max_charge_w", "battery.max_discharge_w",
        "planner.round_trip_efficiency", "planner.degradation_eur_per_kwh",
        "planner.risk_margin_eur_per_kwh", "planner.max_buy_eur_per_kwh",
        "planner.charge_slots", "planner.discharge_slots",
        "control.max_switches_per_day", "control.min_dwell_seconds",
    )

    @app.get("/api/replay")
    async def replay_endpoint() -> dict:
        """A reproducibility bundle (energy review P2.6): the exact inputs, plan, projection,
        validation and decision behind the current state, so any surprising decision can be replayed
        offline. REDACTED — only planning knobs + non-identifying values; never IPs/tokens/location.
        Download from the System tab."""
        now = datetime.now(UTC)
        await _warm_live(now)
        # Warm load profile before plan/reason so the bundle matches /api/battery-plan (#84).
        await _forward_projection()
        pp = _current_plan()
        if pp is None:
            return {"generated_at": now.isoformat(), "plan": None,
                    "note": "no plan yet (prices/forecast loading or no price source)"}
        _now, prices, plan = pp
        strat, why = _resolve_strategy(now)
        val = _validate_plan_obj(plan, now)
        proj = _projection_sync(plan, now) or []
        intent, dreason, override_active, tgt, _pw, _v, _ca = _effective_intent(now)
        s = settings_cache
        fc = solar_forecast.slots()[:96] if solar_forecast is not None else []
        return {
            "generated_at": now.isoformat(),
            "strategy": {"mode": s["strategy.mode"], "active": strat, "reason": why},
            "inputs": {
                "soc_pct": _current_soc(now),
                "data_quality": _data_quality(now),
                "settings": {k: s[k] for k in _REPLAY_SETTING_KEYS if k in s},
                "prices": [{"start": p.start.isoformat(), "eur_per_kwh": p.eur_per_kwh}
                           for p in prices[:96]],
                "forecast_p50_w": [{"start": f.start.isoformat(), "w": f.p50_w} for f in fc],
            },
            "plan": {
                "created_at": plan.created_at.isoformat(), "strategy": plan.strategy,
                "target_soc": plan.target_soc,
                "deadline": plan.deadline.isoformat() if plan.deadline else None,
                "slots": [{"start": sl.start.isoformat(), "intent": sl.intent.value,
                           "reason": sl.reason, "target_soc": sl.target_soc,
                           "target_kwh": sl.target_kwh, "power_w": sl.power_w,
                           "floor_soc": sl.floor_soc,
                           "deadline": sl.deadline.isoformat() if sl.deadline else None}
                          for sl in plan.slots],
            },
            "projection": [{"start": p.start.isoformat(), "soc_pct": round(p.soc_pct, 2),
                            "intent": p.intent.value} for p in proj],
            "validation": val.to_dict(),
            "tariff_policy": policy_to_dict(policy_from_settings(settings_cache)),
            "tariff_warnings": [w.to_dict() for w in validate_tariff_policy(
                policy_from_settings(settings_cache),
                export_model=str(settings_cache.get("prices.export_price_model", "spot_minus_tax")),
            )],
            "decision": {"intent": str(intent) if intent else None, "reason": dreason,
                         "override_active": override_active, "target_soc": tgt,
                         # B-74 / #84 slice 2: structured reason (same as /api/battery-plan).
                         "decision_reason": _decision_reason_dict(now)},
        }

    @app.post("/api/plan-preview")
    def plan_preview(body: dict | None = None) -> dict:
        # What-if: recompute the plan with PROPOSED (unsaved) settings so the UI can show the impact
        # of a change before saving. Read-only — no persistence, no battery.
        if price_source is None:
            return {"current": None, "proposed": None}
        now = datetime.now(UTC)
        prices_ = price_source.slots()
        clean, _errors = validate_settings(body or {})
        merged = {**settings_cache, **clean}
        cur = plan_rule_based(prices_, now, _planner_cfg_from(settings_cache))
        prop = plan_rule_based(prices_, now, _planner_cfg_from(merged))
        return {
            "current": plan_metrics(cur, prices_),
            "proposed": plan_metrics(prop, prices_),
        }

    @app.get("/api/plan-detail")
    def plan_detail() -> dict:
        # Plan + prices + solar joined on ONE timeline (the plan's slots) so the UI can align them.
        pp = _current_plan()
        if pp is None:
            return {"current_intent": None, "summary": "No plan yet.", "slots": [],
                    "strategy": _active_strategy(datetime.now(UTC))}
        now, prices_, plan = pp
        fc = solar_forecast.slots() if solar_forecast is not None else None
        return {**build_plan_detail(now, prices_, plan, fc), "strategy": _active_strategy(now)}

    _STRATEGY_DESC = {
        "summer": "Solar-first — fill the battery from your panels and run the night on it; "
                  "top up from the grid only if the sun falls short.",
        "winter": "Arbitrage — charge the battery in the cheapest hours and discharge it during "
                  "the expensive evening peaks.",
    }

    @app.get("/api/strategy")
    def strategy_endpoint() -> dict:
        # What strategy is running, why, and its key knobs — drives the dashboard strategy card.
        now = datetime.now(UTC)
        mode = settings_cache["strategy.mode"]
        active, why = _resolve_strategy(now)
        # F-39: read the memory the resolve above just committed. No second hysteresis pass.
        hyst = hysteresis_status(
            _hysteresis_box["state"],
            days=int(settings_cache["strategy.hysteresis_days"]),
        )
        return {
            "mode": mode,  # auto | summer | winter (the user's choice)
            "active": active,  # the resolved strategy actually running
            "auto": mode == "auto",
            "summary": _STRATEGY_DESC.get(active, ""),
            # Deterministic 'why this strategy' (emotional review) — esp. useful for auto.
            "reason": why,
            "nightly_full": settings_cache["strategy.nightly_full"],
            "grid_topup": settings_cache["strategy.summer_grid_topup"],
            "max_topup_price": settings_cache["strategy.summer_max_topup_price"],
            "hysteresis": hyst,  # committed, pending, count, days — read-only
        }

    def _battery_model() -> BatteryModel:
        s = settings_cache
        return BatteryModel(
            usable_kwh=s["battery.usable_kwh"],
            max_charge_w=s["battery.max_charge_w"],
            max_discharge_w=s["battery.max_discharge_w"],
            round_trip_efficiency=s["planner.round_trip_efficiency"],
            reserve_soc_pct=_effective_floor_soc(),
        )

    async def _forward_projection():
        """The forward plan + projection bundle (or None if there's no plan yet). Shared by
        /api/energy-forecast, /api/energy-story, /api/battery-plan and decision/diagnostics so they
        never drift. The async history read happens here; the blocking source/price/forecast reads
        + CPU projection run in a worker thread so this never stalls the event loop (a slow
        meter/Tibber/Forecast.Solar must not freeze unrelated requests).

        B-48 / #87: memoized per quantized coalesce window (same window as `_current_sample` /
        `plan_with_recovery`) — one projection build per cycle shared across endpoints/clients.
        Learns the load profile FIRST, then builds the plan, so Explain/DecisionReason reuse the
        same memoized `plan_with_recovery` result (no explain-only rebuild). Only successful
        (non-None) bundles are cached; a generation token discards publishes after
        `invalidate_forward_cache` so settings saves cannot leave a pre-change UI bundle sticky.
        """
        now_wall = _now_utc()
        key = control.quantize_now(now_wall)
        cache = control_ctx.forward_cache
        if cache["key"] == key:  # fast path
            return cache["result"]
        async with control_ctx.forward_lock:  # single-flight across concurrent async callers
            if cache["key"] == key:
                return cache["result"]
            # Capture generation under clear-lock so a settings invalidate mid-flight is visible
            # when we decide whether to publish.
            with control_ctx.forward_clear_lock:
                generation = int(cache.get("generation") or 0)
            # Learn the expected load from ~7 days of derived history (async DB read off the loop).
            drows = await store.recent_derived(2016) if store is not None else []
            rrows = await store.recent_raw(2016) if store is not None else []
            # Warm EV daily history for winter exogenous advisory (#181 / W-B1) — fail-soft.
            await control.refresh_ev_daily(now_wall)

            def _compute():
                # Profile BEFORE plan: adaptive charger needs expected load; reason/control share
                # the memoized plan (#87) — invalidate any cold plan built without the profile.
                fallback_w = settings_cache["battery.overnight_load_kwh"] * 1000.0 / 12.0
                as_of = now_wall
                profile = build_load_profile(
                    attach_solar(drows, rrows),
                    site_tz,
                    fallback_w=fallback_w,
                    enhanced=True,
                    as_of=as_of,
                )
                _load_profile_box["profile"] = profile
                # Profile before plan on a cold miss; never drop an already-memoized plan for
                # this cycle — /api/plan and /api/battery-plan must share one target (#87/#180).

                pp = _current_plan()  # touches price_source/solar_forecast/source.read (all cached)
                if pp is None or solar_forecast is None:
                    return None
                now, prices_, plan = pp
                if not plan.slots:
                    return None
                soc = _current_soc(now)
                if soc is None:
                    return None  # unknown/stale SoC (#134)
                fc_slots = solar_forecast.slots()
                solar_by = {f.start: f.p50_w for f in fc_slots}
                # The same load the plan used (vacation cap included), so on-track agrees.
                load_by = control.load_by([s.start for s in plan.slots])
                # #180: on-track / behind_target / target line must use the plan's committed
                # target_soc (required kWh / honest partial from #162), not the separate advisory
                # overnight config ceiling (~88% with defaults) — otherwise UI screams behind while
                # the plan honestly scheduled 0 kWh top-up.
                need = ui_charge_need(
                    soc_pct=soc, usable_kwh=settings_cache["battery.usable_kwh"],
                    min_reserve_soc=_effective_floor_soc(),
                    night_reserve_kwh=settings_cache["battery.night_reserve_kwh"],
                    overnight_load_kwh=settings_cache["battery.overnight_load_kwh"],
                    round_trip_efficiency=settings_cache["planner.round_trip_efficiency"],
                    plan_target_soc=plan.target_soc,
                )
                adaptive = control.adaptive_cfg()
                if adaptive.resident_mode == "trip":
                    load_by = control.vacation_load(load_by)
                # Both seasons use the adaptive charger, which sizes its own charge slots — the
                # projection must NOT cap them at the night target (undoing demand-aware
                # peak-shaving).
                projected = project_energy(
                    plan.slots, start_soc_pct=soc, solar_w_by=solar_by,
                    load_w_by=load_by, model=_battery_model(),
                    charge_target_soc_pct=None,
                )
                # Prefer the plan deadline (first peak / catch-up) when the planner set one; sunset
                # remains the advisory fallback when the plan has no commitment deadline.
                if plan.deadline is not None:
                    deadline = plan.deadline
                else:
                    deadline = sunset_after(fc_slots, now)
                bundle = {"now": now, "current_soc": soc, "projected": projected, "need": need,
                        "solar_slots": frozenset(t.astimezone(UTC) for t in solar_by),
                        "deadline": deadline,
                        "price_by": {p.start: p.eur_per_kwh for p in prices_},
                        # Display-only cheap/normal/expensive labels (same as /api/prices).
                        "tier_by": tier_by_start(prices_, site_tz),
                        # Resolved season ('summer'/'winter') the ACTIVE plan was built with —
                        # so /api/battery-plan provenance never rebuilds the plan (or re-touches
                        # seasonal-hysteresis) to know which planner ran.
                        "strategy": plan.strategy,
                        "plan_target_soc": plan.target_soc,
                        # Same recovered Plan the control path acts on (#84) — reason must not
                        # rebuild a divergent plan.
                        "plan": plan}
                rec = must_charge_box.get("rec")
                if (adaptive.nightly_full
                        and (rec is None or now >= min(rec.deadline, rec.expires))):
                    bundle["night_view"] = nightly_projection(
                        bundle, prices_, adaptive, _battery_model(),
                        bought=control.bought_today_for(now),
                        throughput=control.cycle_throughput_today(now),
                        watch_only=_must_charge_watch_only(),
                    )
                return bundle

            result = await asyncio.to_thread(_compute)
            with control_ctx.forward_clear_lock:
                cache["builds"] = int(cache.get("builds") or 0) + 1
                # Discard if settings (or another clear) bumped generation during this flight —
                # otherwise the UI would keep a pre-change plan until the coalesce window rolls.
                if int(cache.get("generation") or 0) != generation:
                    return result
                # Only successful bundles occupy the slot (None must miss again when SoC arrives).
                if result is not None:
                    # Payload before key so a lock-free reader never sees a new key + stale result.
                    cache["result"] = result
                    cache["at"] = now_wall
                    cache["key"] = key
            return result

    async def _chart_projection():
        # Keep control, diagnostics, manual goals and the joint trial on the live plan.
        fp = await _forward_projection()
        if not fp or override_box["ov"].active(_now_utc()):
            return fp
        return fp.get("night_view", fp)

    @app.get("/api/energy-forecast")
    async def energy_forecast() -> dict:
        # Recorded SoC (past) + a forward projection (future) of SoC and grid flow. Read-only.
        reserve_pct = _effective_floor_soc()
        history: list[dict] = []
        if store is not None:
            rows = await store.recent_raw(288)
            history = [{"ts": r["ts"], "soc_pct": r["soc_pct"]} for r in reversed(rows)]
        empty = {"now": datetime.now(UTC).isoformat(), "current_soc_pct": None,
                 "reserve_soc_pct": reserve_pct, "history": history, "projection": [],
                 "summary": "No plan yet.", "target_soc_pct": None, "target_kwh": None,
                 "target_deadline": None}
        fp = await _chart_projection()
        if fp is None:
            return empty
        projected, need, deadline = fp["projected"], fp["need"], fp["deadline"]
        return {
            "now": fp["now"].isoformat(),
            "current_soc_pct": round(fp["current_soc"], 1),
            "reserve_soc_pct": reserve_pct,
            "target_soc_pct": round(need.target_soc_pct, 1),
            "target_kwh": round(need.target_kwh, 1),
            "target_deadline": deadline.isoformat() if deadline is not None else None,
            "history": history,
            "projection": [
                {"start": p.start.isoformat(), "intent": p.intent,
                 "soc_pct": round(p.soc_pct, 1), "battery_w": round(p.battery_w, 1),
                 "grid_w": round(p.grid_w, 1), "solar_w": round(p.solar_w, 1),
                 "load_w": round(p.load_w, 1)}
                for p in projected
            ],
            **summarize_projection(projected),
        }

    def _empty_story(window: str, reserve_pct: float, headline: str) -> dict:
        return {"window": window, "now": datetime.now(UTC).isoformat(),
                "current_soc_pct": None, "reserve_soc_pct": reserve_pct,
                "target_soc_pct": None, "target_kwh": None, "target_deadline": None,
                "current_price_eur_per_kwh": None,
                "slots": [], "totals": _uslot_totals([]), "headline": headline}

    def _next_headline(totals: dict, need, grid_charge_kwh: float) -> str:
        # IMPORTANT: only a GRID charge is a "top up". totals["charge_kwh"] also counts SOLAR
        # charging the battery, which is not a grid top-up — using it would over-claim (the bug
        # where the headline promised a top-up the plan didn't contain).
        imp = totals["import_kwh"]
        ss = totals["self_sufficiency_pct"]
        peak = totals["soc_max_pct"]
        if grid_charge_kwh > 0.1:
            head = (f"Next 24h — top up {grid_charge_kwh:.1f} kWh from the grid toward the "
                    f"{need.target_soc_pct:.0f}% plan target, then run the evening on battery.")
        elif peak is not None:
            head = (f"Next 24h — your solar fills the battery (peaking near {peak:.0f}%), then "
                    "runs the evening on it — no grid charging.")
        else:
            head = "Next 24h — running on solar + battery; no grid charging."
        head += f" Projected {imp:.1f} kWh imported"
        head += f", {ss:.0f}% self-sufficient." if ss is not None else "."
        return head

    def _trust_markers(projected, totals: dict, reserve_pct: float, target_pct: float) -> list[str]:
        """A few quiet, TRUE-only confirmations the plan is taking care of the home (emotional
        review): reserve respected, on track for the target, no needless grid top-up, peak covered.
        Only true markers are returned — no hype, no false positives."""
        markers: list[str] = []
        socs = [p.soc_pct for p in projected]
        if socs and min(socs) >= reserve_pct - 1e-6:
            markers.append("Reserve respected")
        if socs and target_pct > 0 and socs[-1] >= target_pct - 1.0:
            markers.append("On track for tonight's target")
        # "No grid top-up needed" iff there's no GRID charge slot — NOT total charge (which counts
        # solar filling the battery too).
        if not any(p.intent is BatteryIntent.GRID_CHARGE_TO_TARGET for p in projected):
            markers.append("No grid top-up needed")
        if any(p.intent is BatteryIntent.DISCHARGE_FOR_LOAD for p in projected):
            markers.append("Battery covers the evening peak")
        return markers

    def _slot_end_iso(slot: dict) -> str:
        if end := slot.get("end"):
            return end
        try:
            return (datetime.fromisoformat(slot["start"]) + timedelta(minutes=15)).isoformat()
        except Exception:
            _log.debug("slot end-time parse failed; using slot start (non-fatal)", exc_info=True)
            return slot["start"]

    def _action_blocks(slots: list[dict]) -> list[dict]:
        blocks: list[dict] = []
        for s in slots:
            action = s["action"]
            if blocks and blocks[-1]["action"] == action:
                blocks[-1]["end"] = _slot_end_iso(s)
                continue
            blocks.append({"start": s["start"], "end": _slot_end_iso(s), "action": action})
        return blocks

    def _planned_charge_windows(slots: list[dict]) -> list[dict]:
        """The windows the PLANNER actually grid-charges in (not a naive cheapest-percentile), so
        the highlighted band on the chart always matches where the EMS really buys. Contiguous
        `grid_charge` slots are merged; the band carries the min/max price it buys at. Windows with
        no stored price are dropped (the chart needs numeric bounds)."""
        windows: list[dict] = []
        for s in slots:
            if s.get("action") != "grid_charge":
                continue
            price = s.get("eur_per_kwh")
            if windows and windows[-1]["end"] == s["start"]:
                windows[-1]["end"] = _slot_end_iso(s)
                if price is not None:
                    lo, hi = windows[-1]["min_eur_per_kwh"], windows[-1]["max_eur_per_kwh"]
                    windows[-1]["min_eur_per_kwh"] = price if lo is None else min(lo, price)
                    windows[-1]["max_eur_per_kwh"] = price if hi is None else max(hi, price)
                continue
            windows.append({"start": s["start"], "end": _slot_end_iso(s),
                            "min_eur_per_kwh": price, "max_eur_per_kwh": price})
        return [w for w in windows if w["min_eur_per_kwh"] is not None]

    async def _window_price_slots(start_iso: str, end_iso: str) -> list:
        """Prices for a PAST window. Uses persisted `price_slots` for slots the live feed no longer
        carries; on overlap the live Tibber curve wins over stale persisted rows (see
        ``merge_price_window``)."""
        live = list(price_source.slots()) if price_source is not None else []
        if store is None:
            return live
        rows = await store.prices_between(start_iso, end_iso)
        stored = [PriceSlot(datetime.fromisoformat(r["start_ts"]), r["eur_per_kwh"]) for r in rows]
        return merge_price_window(live, stored)

    async def _window_carbon_factor(
        start_iso: str, end_iso: str
    ) -> tuple[float | None, str | None]:
        """Roadmap F3 (Insights reporting only): the window's average LIVE grid CO2 intensity
        (kg/kWh) from stored `carbon_intensity` rows (upserted by the recorder each cycle from
        the configured carbon source), plus a short note for the CO₂ score's explanation. A plain
        (unweighted) mean over the window's 15-min slots. (None, None) when nothing is stored for
        this window — the caller then stays on the flat `reporting.grid_co2_factor` setting, no
        different from before this feature existed."""
        if store is None:
            return None, None
        rows = await store.carbon_between(start_iso, end_iso)
        if not rows:
            return None, None
        avg = sum(r["kg_per_kwh"] for r in rows) / len(rows)
        return avg, f" (live grid signal, avg {avg:.2f} kg/kWh)"

    async def _recent_actuals(now: datetime) -> list[dict]:
        """The last RECENT_HOURS of RECORDED actuals on the 15-min grid (oldest→now), so the planner
        timeline can show what really happened just before now: actual SoC, actual solar, and the
        action the battery actually executed. Built like the 'past' story but scoped to the window;
        [] when there's no history yet (graceful)."""
        if store is None:
            return []
        cutoff = (now - timedelta(hours=RECENT_HOURS)).isoformat()
        raw = await store.recent_raw_since(cutoff)
        if not raw:
            return []
        der = await store.recent_derived_since(cutoff)
        prices = await _window_price_slots(cutoff, now.isoformat())
        story = build_past_story(raw, der, prices, now)
        return [
            _uslot(ps.start, ps.soc_pct, ps.grid_w, ps.solar_w, ps.battery_w, ps.load_w,
                   ps.eur_per_kwh,
                   # Split the charge by source using NON-EV (house-only) load: a concurrent car
                   # session must not crowd out the solar-vs-grid attribution (§4.5, retrospect).
                   _action_from_battery(ps.battery_w, ps.solar_w, ps.non_ev_load_w))
            for ps in story.slots
        ]

    def _on_track(current_soc: float, need, totals: dict, grid_charge_kwh: float,
                  reserve_pct: float) -> dict:
        """Verdict derived from the ACTUAL plan (not a separate heuristic), so it can never claim a
        top-up the plan doesn't contain. `need` is the committed plan target when present (#180),
        else the advisory overnight ceiling — what matters is staying self-sufficient and above
        reserve:
          ahead       — the plan reaches the committed target;
          on_track    — projected self-sufficient (≈no import) AND above reserve (even if below the
                        target — that's fine, no grid power needed);
          behind      — short AND either a grid top-up IS planned (say so, truthfully) or the
                        home will import / dip toward reserve (don't promise a phantom top-up)."""
        target = need.target_soc_pct
        proj_min, proj_max = totals.get("soc_min_pct"), totals.get("soc_max_pct")
        imp = totals.get("import_kwh")
        above_reserve = proj_min is None or proj_min >= reserve_pct - 0.5
        self_sufficient = imp is not None and imp < 0.1
        if proj_max is not None and proj_max >= target - 0.5:
            status = "ahead"
            msg = f"On track — projected to reach the {target:.0f}% plan target."
        elif self_sufficient and above_reserve:
            status = "on_track"
            msg = (f"On track — solar covers the home: projected self-sufficient and above the "
                   f"{reserve_pct:.0f}% reserve. Below the {target:.0f}% plan target, but no grid "
                   "power is needed.")
        elif grid_charge_kwh > 0.05:
            status = "behind"
            msg = (f"Behind the {target:.0f}% target — EMS tops up {grid_charge_kwh:.1f} kWh from "
                   "the grid in the cheapest window before the deadline.")
        elif imp and imp > 0.05:
            status = "behind"
            msg = (f"Short of the {target:.0f}% target with no grid top-up planned — about "
                   f"{imp:.1f} kWh will come from the grid.")
        else:
            status = "behind"
            msg = (f"Short of the {target:.0f}% target — the battery may dip toward its "
                   f"{reserve_pct:.0f}% reserve before morning.")
        return {"status": status, "actual_soc_pct": round(current_soc, 1),
                "target_soc_pct": round(target, 1), "deficit_kwh": round(need.deficit_kwh, 1),
                "message": msg}

    def _recent_review(recent: list[dict], fc_slots) -> dict | None:
        """'Did the last few hours go as expected?' — actual solar produced vs the FORECAST for the
        same slots (was the sun as predicted?) and what the battery actually did (in/out). Honest,
        no hype. None when there's no recent history yet."""
        if not recent:
            return None
        dh = 0.25 / 1000.0  # 15-min slot, W → kWh
        solar_actual = sum(s["solar_w"] for s in recent) * dh
        # Match the forecast to the actuals on the 15-min epoch bucket, NOT the ISO string — the two
        # sources can carry different tz reps/precision for the same instant. timestamp() is
        # tz-agnostic, so flooring to 900 s lines them up regardless.
        def _bucket(dt: datetime) -> int:
            return int(dt.timestamp()) // 900
        fc_by = {_bucket(f.start): f.p50_w for f in fc_slots}
        fc_vals = [fc_by[k] for s in recent
                   if (k := _bucket(datetime.fromisoformat(s["start"]))) in fc_by]
        solar_fc = sum(fc_vals) * dh if fc_vals else None
        charged = sum(max(0.0, -s["battery_w"]) for s in recent) * dh
        discharged = sum(max(0.0, s["battery_w"]) for s in recent) * dh
        pct = round(solar_actual / solar_fc * 100) if solar_fc and solar_fc > 0.05 else None
        head = f"Last {RECENT_HOURS}h: {solar_actual:.1f} kWh solar"
        if pct is not None:
            head += f" ({pct}% of the {solar_fc:.1f} kWh forecast)"
        parts = [head]
        if charged > 0.05 or discharged > 0.05:
            parts.append(f"battery +{charged:.1f}/−{discharged:.1f} kWh")
        return {
            "hours": RECENT_HOURS,
            "matched_solar": _matched_solar(recent, fc_by),
            "solar_actual_kwh": round(solar_actual, 1),
            "solar_forecast_kwh": round(solar_fc, 1) if solar_fc is not None else None,
            "solar_pct_of_forecast": pct,
            "battery_charged_kwh": round(charged, 1),
            "battery_discharged_kwh": round(discharged, 1),
            "message": "; ".join(parts) + ".",
        }

    def _chart_totals(fp, slots):
        # Integrate only the minutes still available in an in-progress night slot.
        if slots and "nightly" in fp:
            first = fp["projected"][0].start.astimezone(UTC)
            fraction = (fp["now"] - first) / timedelta(minutes=15)
            if 0 < fraction < 1 and first.astimezone(site_tz).hour not in range(7, 23):
                scaled = dict(slots[0])
                for key in ("grid_w", "battery_w", "load_w", "solar_w"):
                    scaled[key] *= 1 - fraction
                return _uslot_totals([scaled, *slots[1:]])
        return _uslot_totals(slots)

    def _chart_verdict(fp, totals, grid_charge_kwh, reserve_pct):
        verdict = _on_track(fp["current_soc"], fp["need"], totals, grid_charge_kwh, reserve_pct)
        if night := fp.get("nightly"):
            # A daytime peak cannot prove that the battery will be full at the deadline.
            verdict["status"] = {"planned": "ahead", "limited": "behind"}.get(
                night["state"], "unknown"
            )
            verdict["message"] = nightly_message(night)
        return verdict

    async def _next_story(reserve_pct: float) -> dict:
        fp = await _chart_projection()
        if fp is None:
            return _empty_story("next", reserve_pct, "No plan yet.")
        price_by, need, deadline = fp["price_by"], fp["need"], fp["deadline"]
        export = bool(settings_cache.get("control.allow_export_discharge"))
        slots = [
            _uslot(p.start, p.soc_pct, p.grid_w, p.solar_w, p.battery_w, p.load_w,
                   price_by.get(p.start),
                   _action_from_intent(
                       p.intent, p.battery_w, allow_export_discharge=export,
                   ))
            for p in fp["projected"]
        ]
        # Additive: price tier per slot so the chart can shade cheap/expensive hours.
        tier_by = fp.get("tier_by") or {}
        for slot, p in zip(slots, fp["projected"], strict=True):
            slot["price_tier"] = tier_by.get(p.start)
        totals = _chart_totals(fp, slots)
        # GRID top-up only — solar charging the battery (self-consume slots) must NOT count as a
        # top-up. The totals already split charge by source from the slot action.
        grid_charge_kwh = totals["grid_charge_kwh"]
        recent = await _recent_actuals(fp["now"])
        return {
            "window": "next", "now": fp["now"].isoformat(),
            "current_soc_pct": round(fp["current_soc"], 1), "reserve_soc_pct": reserve_pct,
            "target_soc_pct": round(need.target_soc_pct, 1),
            "target_kwh": round(need.target_kwh, 1),
            "target_deadline": deadline.isoformat() if deadline is not None else None,
            # The price right now = the first slot (it covers the current quarter-hour).
            "current_price_eur_per_kwh": slots[0]["eur_per_kwh"] if slots else None,
            "slots": slots, "totals": totals,
            "headline": (nightly_message(fp["nightly"]) if "nightly" in fp
                         else _next_headline(totals, need, grid_charge_kwh)),
            # Quiet, true-only trust markers (emotional review): proof the plan is doing right by
            # the home — never celebratory, only shown when genuinely true.
            "trust_markers": [] if "nightly" in fp else _trust_markers(
                fp["projected"], totals, reserve_pct, need.target_soc_pct,
            ),
            # "Am I on track?" — the last few hours of actuals on the same timeline + a verdict
            # DERIVED FROM THE PLAN (consistent with the chart) + a "did we do right" review.
            "recent_hours": RECENT_HOURS,
            "recent": recent,
            "on_track": _chart_verdict(fp, totals, grid_charge_kwh, reserve_pct),
            "recent_review": _recent_review(
                recent, solar_forecast.slots() if solar_forecast is not None else []
            ),
        }

    def _forecast_source_label() -> str:
        """Humanized forecast-source class name for the plan-provenance line — 'what's actually
        feeding today's forecast', not a raw Python class name. Deliberately keyed on the CLASS
        (ForecastSolarSource / MockSolarForecastSource), not on whether ForecastSolarSource's own
        internal model-curve fallback happened to fire on the last fetch — that distinction is
        already surfaced honestly by /api/forecast's `source_label`."""
        if solar_forecast is None:
            return "No forecast source"
        name = type(solar_forecast).__name__
        if name in _FORECAST_SOURCE_LABEL:
            return _FORECAST_SOURCE_LABEL[name]
        # Unknown/future adapter: split CamelCase into words instead of leaking the raw class name.
        words = re.findall(r"[A-Z][a-z0-9]*", name.removesuffix("Source")) or [name]
        return " ".join(words)

    def _resolved_planner_name(strategy: str) -> str:
        """Which planner FUNCTION produced the live plan (ems.planner.strategy.build_plan), not just
        which season — the plan-provenance line reads 'rule-based winter planner', not just
        'winter'. `build_plan` overwrites `Plan.strategy` to the season name for the rest of the
        system, so this mirrors its dispatch instead of reading it back: `_current_plan` (via
        `_build_plan_now`) always supplies `load_w_by` + `AdaptiveConfig`, so 'summer' always
        resolves to the demand-aware adaptive charger and 'winter' always to the rule-based
        arbitrage planner. 'summer' (the plain solar-first planner, `build_plan`'s fallback when a
        caller omits the load profile) is kept as a valid value for completeness, even though this
        endpoint's live wiring never takes that path."""
        return "adaptive" if strategy == "summer" else "rule_based"

    def _intelligence_status() -> dict:
        """Runtime-derived intelligence capability status (B-79). Empty record -> not_active with
        no evaluation; a recorded evaluation -> its state/timestamp/result. The value is DERIVED
        from `intelligence_box`, never a constant, so it cannot claim a capability the runtime did
        not record. Populating the record (shadow/advisory/active) is E-08 work."""
        def _not_active() -> dict:
            state = IntelligenceState.NOT_ACTIVE.value
            return {
                "state": state,
                "last_evaluated_at": None,
                "last_result": None,
                "reason": _INTELLIGENCE_REASONS[state],
            }

        latest = intelligence_box["latest"]
        if latest is None:
            return _not_active()
        state = latest.get("state")
        if state not in _INTELLIGENCE_REASONS:  # missing / None / unknown -> fail safe
            return _not_active()
        return {
            "state": state,
            "last_evaluated_at": latest.get("ts"),
            "last_result": latest.get("result"),
            "reason": _INTELLIGENCE_REASONS[state],  # guaranteed present -> non-empty
        }

    def _plan_provenance(strategy: str) -> dict:
        """The plan-provenance line (CLAUDE.md honesty ask, feat/ux-batch-3): what is ACTUALLY
        steering today's plan — the forecast source, the solar_confidence dial, which planner
        function ran, and the scenario/ML intelligence layer's real status. No field here may
        overstate what's live: ems/intelligence/planning.py is built but not wired into the
        control path (see _intelligence_status, B-79)."""
        return {
            "forecast_source": _forecast_source_label(),
            "solar_confidence_pct": settings_cache["planner.solar_confidence"],
            "planner": _resolved_planner_name(strategy),
            "intelligence": _intelligence_status(),
        }

    async def _evening_peak_coverage_for_plan(
        fp: dict, planned_grid_topup_kwh: float,
    ) -> dict:
        """B-63 / #88: calibrated-band probability that the battery covers tonight's evening peak.

        Reuses the load profile already learned inside `_forward_projection` (via
        `_load_profile_box`) and the same 14-day canonical solar matches as forecast skill.
        Fail-soft: any gather error returns an unavailable contract rather than breaking
        `/api/battery-plan`. Never writes to the battery.
        """
        try:
            if solar_forecast is None:
                return unavailable_peak_coverage(reason="No solar forecast is available.")
            profile = _load_profile_box.get("profile")
            if profile is None:
                return unavailable_peak_coverage(
                    reason="Household load profile is not ready yet.",
                )
            now = fp["now"]
            solar_matched: list[tuple[float, float, float, float]] = []
            load_pairs: list[tuple[float, float]] = []
            if store is not None:
                start = now - timedelta(days=14)
                limit = history_row_cap(
                    (now - start).total_seconds(), _sample_cadence_seconds(),
                )
                raw = await store.raw_between(
                    start.isoformat(), now.isoformat(), limit=limit,
                )
                forecasts = await store.ledger_canonical_between(
                    "solar", start.isoformat(), now.isoformat(),
                )
                solar_matched = _matched_slots(forecasts, raw)
                # In-sample relative errors vs the learned profile — enough to widen load bands
                # from observed hour-of-day scatter until a dedicated held-out path is wired here.
                for row in raw:
                    ts = row.get("ts")
                    if not isinstance(ts, str):
                        continue
                    try:
                        dt = datetime.fromisoformat(ts)
                        if dt.tzinfo is None:
                            dt = dt.replace(tzinfo=UTC)
                        if dt >= now:
                            continue
                        grid = float(row.get("grid_power_w", 0.0))
                        solar = float(row.get("solar_power_w", 0.0))
                        battery = float(row.get("battery_power_w", 0.0))
                        ev = float(row.get("ev_power_w", 0.0))
                        house = grid + solar + battery
                        actual = house - (ev if ev > 200.0 else 0.0)
                        if actual < 0.0:
                            continue
                        predicted = float(profile.expected_w(dt))
                        load_pairs.append((actual, predicted))
                    except (TypeError, ValueError):
                        continue
            # Only count planned top-up that lands before tonight's first evening-peak hour.
            charge_before = 0.0
            deadline = fp.get("deadline")
            if deadline is not None and planned_grid_topup_kwh > 0:
                local_deadline = deadline.astimezone(site_tz)
                if local_deadline.hour <= 17:
                    charge_before = float(planned_grid_topup_kwh)
            coverage = estimate_evening_peak_coverage(
                list(solar_forecast.slots()),
                profile,
                now=now,
                tz=site_tz,
                current_soc_pct=float(fp["current_soc"]),
                reserve_soc_pct=_effective_floor_soc(),
                usable_kwh=float(settings_cache["battery.usable_kwh"]),
                round_trip_efficiency=float(
                    settings_cache.get("planner.round_trip_efficiency", 0.90),
                ),
                planned_charge_kwh_before_peak=charge_before,
                solar_matched=solar_matched,
                load_actual_predicted=load_pairs,
            )
            return coverage.to_dict()
        except Exception:
            _log.warning("B-63: evening peak coverage failed (non-fatal)", exc_info=True)
            return unavailable_peak_coverage(
                reason="Peak coverage could not be estimated from current evidence.",
            )

    @app.get(
        "/api/battery-plan",
        response_model=BatteryPlanResponse,
        response_model_exclude_unset=True,
    )
    async def battery_plan() -> dict:
        """Homeowner-facing battery confidence contract: the answer first, then graph proof.

        This deliberately reuses the same projection/story helpers as /api/energy-forecast and
        /api/energy-story so the plan sentence, graph and diagnostics cannot drift apart.
        """
        now = _now_utc()
        await _warm_live(now)
        reserve_pct = _effective_floor_soc()
        quality = _data_quality(now)
        # Plan confidence (B-68): pure synthesis over signals already gathered elsewhere — the
        # data-quality badge above, per-signal freshness, battery reachability (all no-extra-cost
        # reuses of cached reads), plus the 14-day solar forecast skill (the one extra store read
        # this endpoint takes on, shared with /api/accuracy via _solar_forecast_skill).
        confidence = plan_confidence(
            data_quality=quality,
            forecast_skill=await _solar_forecast_skill(now),
            freshness_ok=_freshness_ok(now),
            battery_reachable=_battery_reachable(now),
        )
        fp = await _chart_projection()
        if fp is None:
            # Even without a forecast the saved deadline is still meaningful.
            pending = charge_goal(
                must_charge_box.get("rec"), {"now": _now_utc()}, _battery_model(),
                watch_only=_must_charge_watch_only(), paused=True, warning=None,
            )
            empty_graph = {
                **({"charge_goal": pending} if pending else {}),
                **_goal_graph(now),
                "forecast_soc": [], "actual_soc": [], "reserve_line": [],
                "target_line": [], "planned_actions": [], "price_windows": [], "solar": [],
            }
            intent, plan_reason, override_active, _tgt, _pw, _val, _car = (
                await asyncio.to_thread(_effective_intent, now)
            )
            if override_active and intent is not None:
                export = bool(settings_cache.get("control.allow_export_discharge"))
                ov_action = _action_from_intent(intent, 0.0, allow_export_discharge=export)
                ov_reason = plan_reason or "manual override active"
                return {
                    "status": "ok",
                    "summary": ov_reason,
                    "current_action": ov_action,
                    "current_reason": ov_reason,
                    "window_start": now.isoformat(),
                    "window_end": (now + timedelta(hours=24)).isoformat(),
                    "current_soc_pct": None,
                    "reserve_soc_pct": reserve_pct,
                    "target_soc_pct": None,
                    "target_deadline": None,
                    "deviation": {"status": "missing", "message": "No forecast to compare yet."},
                    "warnings": ["No plan is available yet — following manual override."],
                    "graph": empty_graph,
                    "confidence": confidence,
                    "provenance": _plan_provenance(_active_strategy(now)),
                    "reason": empty_decision_reason(
                        summary=ov_reason, failsafe=False, action="proceed",
                    ).to_dict(),
                    "evening_peak_coverage": unavailable_peak_coverage(
                        reason="No current plan or forecast is available.",
                    ),
                }
            if quality == "price_fallback":
                return {
                    "status": "paused_safely",
                    "summary": PRICE_FALLBACK_SAFETY_MESSAGE,
                    "current_action": "paused",
                    "current_reason": PRICE_FALLBACK_SAFETY_MESSAGE,
                    "window_start": now.isoformat(),
                    "window_end": (now + timedelta(hours=24)).isoformat(),
                    "current_soc_pct": None,
                    "reserve_soc_pct": reserve_pct,
                    "target_soc_pct": None,
                    "target_deadline": None,
                    "deviation": {
                        "status": "missing",
                        "message": PRICE_FALLBACK_SAFETY_MESSAGE,
                    },
                    "warnings": [PRICE_FALLBACK_SAFETY_MESSAGE],
                    "graph": empty_graph,
                    "confidence": confidence,
                    "provenance": _plan_provenance(_active_strategy(now)),
                    "reason": empty_decision_reason(
                        summary=PRICE_FALLBACK_SAFETY_MESSAGE,
                        validator_code="no_live_prices",
                        failsafe=True,
                        safety_message=PRICE_FALLBACK_SAFETY_MESSAGE,
                    ).to_dict(),
                    "evening_peak_coverage": unavailable_peak_coverage(
                        reason=PRICE_FALLBACK_SAFETY_MESSAGE,
                    ),
                }
            horizon = control.price_horizon_status
            incomplete = horizon is not None and not horizon.ok
            empty_summary = (
                f"Incomplete prices: {horizon.reason}" if incomplete
                else "No current plan or forecast is available."
            )
            return {
                "status": "paused_safely",
                "summary": "Plan paused safely — no battery plan is available yet.",
                "current_action": "paused",
                "current_reason": empty_summary,
                "window_start": now.isoformat(),
                "window_end": (now + timedelta(hours=24)).isoformat(),
                "current_soc_pct": None,
                "reserve_soc_pct": reserve_pct,
                "target_soc_pct": None,
                "target_deadline": None,
                "deviation": {"status": "missing", "message": "No forecast to compare yet."},
                "warnings": ["No plan is available yet."],
                "graph": empty_graph,
                "confidence": confidence,
                # No plan exists yet, so there is no plan.strategy to read back — resolve it fresh
                # (idempotent: see _resolve_strategy/apply_hysteresis) just for the provenance line.
                "provenance": _plan_provenance(_active_strategy(now)),
                # B-74 / #84: structured reason always present (empty/paused shape).
                "reason": empty_decision_reason(
                    summary=empty_summary,
                    validator_code="incomplete_prices" if incomplete else None,
                    failsafe=True if incomplete else quality == "unsafe",
                    safety_message=empty_summary if incomplete else None,
                ).to_dict(),
                # B-63 / #88: stable empty peak-coverage contract when there is no plan yet.
                "evening_peak_coverage": unavailable_peak_coverage(
                    reason="No current plan or forecast is available.",
                ),
            }

        projected, price_by, need, deadline = (
            fp["projected"], fp["price_by"], fp["need"], fp["deadline"]
        )
        _intent, reason, _override_active, _target_soc, _power_w, validation, _car_action = (
            await asyncio.to_thread(_effective_intent, fp["now"])
        )
        # Export ON → planned discharge_for_load slots are full-speed (max-power DISCHARGE).
        # Active car cover is bounded house-load DISCHARGE — keep Nu as zelfconsumptie/`discharge`.
        car_cover = _car_action is not None and _car_action.action == "discharge"
        export = bool(settings_cache.get("control.allow_export_discharge"))
        slots = [
            _uslot(p.start, p.soc_pct, p.grid_w, p.solar_w, p.battery_w, p.load_w,
                   price_by.get(p.start),
                   _action_from_intent(
                       p.intent, p.battery_w, allow_export_discharge=export,
                   ))
            for p in projected
        ]
        totals = _chart_totals(fp, slots)
        recent = await _recent_actuals(fp["now"])
        grid_charge_kwh = totals["grid_charge_kwh"]

        # "Are we on track?" is derived from the ACTUAL plan (same engine as the story line), NOT a
        # compare of two actual SoC samples — so it measures the plan against target/reserve and
        # cannot false-alarm or sit dead. current_action mirrors the first planned slot so the chip
        # and the graph's action strip speak one vocabulary.
        verdict = _chart_verdict(fp, totals, grid_charge_kwh, reserve_pct)
        deviation = {
            "status": "ok" if verdict["status"] in ("ahead", "on_track") else "behind_forecast",
            "message": verdict["message"],
            "actual_soc_pct": verdict["actual_soc_pct"],
            "target_soc_pct": verdict["target_soc_pct"],
        }
        current_action = slots[0]["action"] if slots else "paused"
        # Car cover is bounded house-load DISCHARGE — Nu/graph strip must not say full-speed.
        if car_cover and slots and slots[0]["action"] == "full_speed_discharge":
            slots[0] = {**slots[0], "action": "discharge"}
            current_action = "discharge"

        warnings: list[str] = []
        if quality == "unsafe":
            status = "data_stale"
            summary = "Data stale — EMS is paused safely until critical inputs are fresh again."
            current_action = "paused"
            current_reason = reason or "Critical sensor, price or forecast data is stale."
            warnings.append(current_reason)
            deviation = {"status": "missing",
                         "message": "Plan confidence is unavailable until fresh data returns."}
        elif validation is not None and not validation.ok:
            status = "paused_safely"
            finding = (validation.findings[0].message if validation.findings
                       else "Plan validation failed.")
            summary = f"Paused safely — {finding}"
            current_action = "paused"
            current_reason = finding
            warnings.append(finding)
            deviation = {"status": "missing", "message": finding}
        elif quality == "price_fallback":
            status = "paused_safely"
            summary = PRICE_FALLBACK_SAFETY_MESSAGE
            current_action = "paused"
            current_reason = PRICE_FALLBACK_SAFETY_MESSAGE
            warnings.append(PRICE_FALLBACK_SAFETY_MESSAGE)
            deviation = {
                "status": "missing",
                "message": PRICE_FALLBACK_SAFETY_MESSAGE,
            }
        elif night := fp.get("nightly"):
            summary = verdict["message"]
            current_reason = reason or summary
            status = {"planned": "on_track", "limited": "behind_target"}.get(night["state"], "ok")
            if verdict["status"] == "unknown":
                deviation["status"] = "missing"
            if night["state"] != "planned":
                warnings.append(summary)
        elif verdict["status"] == "behind" and grid_charge_kwh > 0.05:
            status = "needs_topup"
            summary = f"Needs top-up — {verdict['message']}"
            current_reason = reason or "Grid top-up is planned to reach the battery target."
        elif verdict["status"] == "behind":
            status = "behind_target"
            summary = f"Behind target — {verdict['message']}"
            current_reason = reason or "The battery is short of the plan target."
            warnings.append(verdict["message"])
        else:
            status = "on_track"
            summary = _next_headline(totals, need, grid_charge_kwh)
            current_reason = reason or "Battery is following the current plan."

        # Factual gate outcomes from the same decide-path preview the control loop uses (#84).
        # Canonical assembler — identical object as diagnostics / export / replay / audit.
        structured = _decision_reason_dict(fp["now"])

        # window_start must cover the recent ACTUAL history too, not just the forecast — otherwise
        # the actual-SoC line falls entirely left of the plotted domain (finding #2). recent is
        # oldest→now, slots is now→+24h, so the earliest sample is recent[0] when present.
        start = (recent[0]["start"] if recent else
                 (slots[0]["start"] if slots else fp["now"].isoformat()))
        end = _slot_end_iso(slots[-1]) if slots else (fp["now"] + timedelta(hours=24)).isoformat()
        # Prefer the plan header target when present so battery-plan /api/plan stay consistent.
        plan_tgt = fp.get("plan_target_soc")
        target = round(plan_tgt if plan_tgt is not None else need.target_soc_pct, 1)
        reserve = round(reserve_pct, 1)
        peak_coverage = await _evening_peak_coverage_for_plan(fp, grid_charge_kwh)
        goal = charge_goal(
            must_charge_box.get("rec"), fp, _goal_model(must_charge_box.get("rate_w")),
            watch_only=_must_charge_watch_only(),
            paused=_override_active or status in ("paused_safely", "data_stale"),
            warning=must_charge_box.get("warning"),
        )
        return {
            "status": status,
            "summary": summary,
            "current_action": current_action,
            "current_reason": current_reason,
            "window_start": start,
            "window_end": end,
            "current_soc_pct": round(fp["current_soc"], 1),
            "reserve_soc_pct": reserve,
            "target_soc_pct": target,
            "target_deadline": deadline.isoformat() if deadline is not None else None,
            "planned_grid_topup_kwh": round(grid_charge_kwh, 1),
            "deviation": deviation,
            "warnings": warnings,
            "graph": {
                **({"charge_goal": goal} if goal else {}),
                **({"nightly": fp["nightly"]} if "nightly" in fp else {}),
                **_goal_graph(now),
                "forecast_soc": [{"ts": s["start"], "soc_pct": s["soc_pct"]} for s in slots],
                "actual_soc": [{"ts": s["start"], "soc_pct": s.get("soc_pct")} for s in recent
                               if s.get("soc_pct") is not None],
                "reserve_line": [{"ts": start, "soc_pct": reserve},
                                 {"ts": end, "soc_pct": reserve}],
                "target_line": [{"ts": start, "soc_pct": target}, {"ts": end, "soc_pct": target}],
                "planned_actions": _action_blocks(slots),
                "price_windows": _planned_charge_windows(slots),
                "solar": [{"ts": s["start"], "forecast_w": s["solar_w"],
                           "actual_w": None} for s in slots],
            },
            "confidence": confidence,
            "provenance": _plan_provenance(fp["strategy"]),
            "reason": structured,
            # B-63 / #88: calibrated-band probability that tonight's evening peak is covered.
            "evening_peak_coverage": peak_coverage,
            # Dashboard redesign phase 2: the ring's "genoeg tot" marker (additive, display only).
            "enough_until": (
                enough_until(slots, fp["current_soc"], reserve, end)
                if status in ("on_track", "needs_topup", "behind_target") else None
            ),
        }

    async def _past_story(reserve_pct: float) -> dict:
        now = datetime.now(UTC)
        cutoff = (now - timedelta(hours=24)).isoformat()
        raw = await store.recent_raw_since(cutoff) if store is not None else []
        der = await store.recent_derived_since(cutoff) if store is not None else []
        prices = await _window_price_slots(cutoff, now.isoformat()) if store is not None else []
        story = build_past_story(raw, der, prices, now)
        slots = [
            _uslot(ps.start, ps.soc_pct, ps.grid_w, ps.solar_w, ps.battery_w, ps.load_w,
                   ps.eur_per_kwh,
                   # Split the charge by source using NON-EV (house-only) load: a concurrent car
                   # session must not crowd out the solar-vs-grid attribution (§4.5, retrospect).
                   _action_from_battery(ps.battery_w, ps.solar_w, ps.non_ev_load_w))
            for ps in story.slots
        ]
        if not slots:
            return _empty_story("past", reserve_pct, past_headline(story))
        # Show the night target that applied, as a reference line to validate against.
        need = _night_target_soc(story.soc_end_pct if story.soc_end_pct is not None else 50.0)
        return {
            "window": "past", "now": now.isoformat(),
            "current_soc_pct": story.soc_end_pct, "reserve_soc_pct": reserve_pct,
            "target_soc_pct": round(need.target_soc_pct, 1),
            "target_kwh": round(need.target_kwh, 1),
            "target_deadline": None,
            # The latest recorded price (most recent slot).
            "current_price_eur_per_kwh": slots[-1]["eur_per_kwh"] if slots else None,
            "slots": slots, "totals": _uslot_totals(slots), "headline": past_headline(story),
        }

    household = HouseholdTrial()

    async def _household_loop(stop: asyncio.Event) -> None:
        # Only the background task records evidence. No device writes or notifications.
        next_forecast = asyncio.get_running_loop().time() + 300
        while not stop.is_set():
            comparison = app.state.ev_comparison
            remaining = next_forecast - asyncio.get_running_loop().time()
            # Checkpoint a running comparison every minute without requesting
            # extra forecasts, vehicle polls or charger reads.
            delay = remaining
            if comparison.active:
                delay = min(delay, 15 if comparison.restoring else 60)
            try:
                # This task is cancelled on shutdown. Coalesce plug and fresh SoC
                # signals in the same writer without changing the archive cadence.
                await asyncio.wait_for(comparison.wake.wait(), timeout=max(1, delay))
            except TimeoutError:
                pass
            triggered = comparison.wake.is_set()
            comparison.wake.clear()
            forecast_due = asyncio.get_running_loop().time() >= next_forecast
            if forecast_due:
                next_forecast = asyncio.get_running_loop().time() + 300
            try:
                now = _now_utc()
                # A completed trip may have no remaining forecast.
                continuing = comparison.active is not None
                if continuing:
                    await comparison.tick(ctx, app.state.charger, override_store, now, None, {
                        "interrupted": override_box["ov"].active(now),
                    })
                monitor = app.state.charger
                if not forecast_due and not (
                    triggered and not continuing and monitor and monitor.awaiting_charge
                ):
                    continue
                if override_box["ov"].active(now):
                    comparison.skip("override", monitor, now)
                    continue
                epoch = getattr(monitor, "connection_epoch", None)
                projection = await _forward_projection()
                evidence: dict = {}
                trial = await household.refresh(ctx, now, projection, evidence=evidence)
                if monitor is not app.state.charger:
                    continue
                if override_box["ov"].active(_now_utc()):
                    comparison.skip("override", monitor, now)
                elif _data_quality(now) != "complete":
                    comparison.skip("quality", monitor, now)
                elif getattr(price_source, "serving_fixed_backup", False):
                    comparison.skip("prices", monitor, now)
                elif not trial or not projection:
                    comparison.skip("forecast", monitor, now)
                elif hasattr(store, "record_household"):
                    if not continuing and epoch == getattr(monitor, "connection_epoch", None):
                        try:
                            await comparison.tick(
                                ctx, monitor, override_store, _now_utc(), trial, evidence
                            )
                        except Exception:
                            comparison.skip("error", monitor, _now_utc())
                            _log.warning("Car comparison unavailable", exc_info=True)
                    if forecast_due:
                        from ems.household_review import archive
                        await archive(store, site_tz, projection, trial, evidence, _now_utc(),
                                      projection["solar_slots"])
            except Exception:
                _log.warning("Household trial skipped", exc_info=True)

    @app.get("/api/battery-day")
    async def battery_day(
        day: str = Query(default="today", pattern="^(today|yesterday)$"),
        language: str = Query(default="nl", pattern="^(nl|en)$"),
    ) -> dict:
        """On-demand day detail. Never query yesterday's decisions using today's plan."""
        now = _now_utc()
        local = now.astimezone(site_tz).replace(hour=0, minute=0, second=0, microsecond=0)
        if day == "yesterday":
            local -= timedelta(days=1)
        start = local.astimezone(UTC)
        end = (local + timedelta(days=1)).astimezone(UTC)
        a, b = start.isoformat(), end.isoformat()
        stop = min(end, now).isoformat()
        prices = await _window_price_slots(a, b)
        actual, history, forecasts = [], [], []
        if store is not None:
            limit = history_row_cap((end - start).total_seconds(), _sample_cadence_seconds())
            raw = await store.raw_between(a, stop, limit=limit)
            derived = await store.derived_between(a, stop, limit=limit)
            recorded = await asyncio.to_thread(
                build_past_story, raw, derived, prices, min(now, end), hours=26,
            )
            actual = [
                (s.start, s.soc_pct,
                 _action_from_battery(s.battery_w, s.solar_w, s.non_ev_load_w))
                for s in recorded.slots
            ]
            history = await store.plan_history_between(a, stop)
            forecasts = await store.ledger_between("solar", a, b)
        audits = []
        if audit_store is not None:
            # Include settlement just after midnight. build_day assigns the result by
            # deadline and discards all events outside the requested local day.
            audits = await audit_store.between(
                a, min(now, end + timedelta(minutes=2)).isoformat(),
                categories=(AUDIT_START, AUDIT_END, AUDIT_CANCEL, progress.AUDIT_CHANGE,
                            "battery_decision"),
            )
        plan = await battery_plan() if day == "today" else None
        observations = []
        if store is not None and hasattr(store, "observations_between"):
            try:
                since = (local - timedelta(days=28)).astimezone(UTC).isoformat()
                observations = await store.observations_between(since, a)
            except Exception:
                _log.warning("Optional household history unavailable", exc_info=True)
        result = await asyncio.to_thread(
            build_day,
            observations=observations,
            start=start, end=end, zone=site_tz, now=now, language=language, actual=actual,
            prices=prices, plan=plan, audits=audits, history=history, forecasts=forecasts,
            manual=override_box["ov"].active(now), advice=_must_charge_watch_only(),
        )
        if day == "yesterday" and store is not None and hasattr(store, "household_between"):
            try:
                from ems.household_review import yesterday
                from ems.web.day_review import present_review
                async with asyncio.timeout(2):
                    fallback = getattr(price_source, "serving_fixed_backup", False)
                    report = await yesterday(
                        store, start, end, site_tz, raw, [] if fallback else prices,
                        _attach_vs_auto,
                    )
                    result["review"] = present_review(report, language)
            except Exception:
                _log.warning("Day detail without optional review", exc_info=True)
        if (plan and plan.get("status") not in {"paused_safely", "data_stale"}
                and plan.get("current_action") != "paused" and not override_box["ov"].active(now)):
            try:
                async with asyncio.timeout(2):
                    trial = await household.refresh(ctx, now, await _forward_projection())
                if trial and not override_box["ov"].active(_now_utc()):
                    from ems.web.household import present
                    status = None
                    if ctx.vehicle and ctx.vehicle.selection() == "tibber":
                        status = ctx.vehicle.details(now)["status"]
                    result["household"] = present(trial, language, tibber_status=status)
            except Exception:
                _log.warning("Day detail without household trial", exc_info=True)
        return result

    @app.get("/api/energy-story")
    async def energy_story(
        window: str = Query(default="next", pattern="^(past|next)$"),
    ) -> dict:
        # One shape, two directions: "next" = the plan/forecast; "past" = recorded last 24h. The
        # frontend renders both with the same timeline so the story reads consistently. Read-only.
        reserve_pct = _effective_floor_soc()
        if window == "past":
            return await _past_story(reserve_pct)
        return await _next_story(reserve_pct)

    @app.get("/api/forecast")
    def forecast() -> dict:
        if solar_forecast is None:
            return {"today_kwh_p50": None, "source": None, "slots": []}
        slots = solar_forecast.slots()
        return {
            "today_kwh_p50": round(day_kwh_p50(slots), 2),
            # "forecast.solar" (live) | "model" / "model (fallback)" — so the UI is honest.
            "source": getattr(solar_forecast, "source_label", "model"),
            "slots": [
                {"start": s.start.isoformat(), "p10_w": s.p10_w, "p50_w": s.p50_w,
                 "p90_w": s.p90_w}
                for s in slots
            ],
        }

    @app.get("/api/energy-distribution")
    async def energy_distribution(date: str | None = None) -> dict:
        """A single LOCAL day's energy distribution (the Sankey view): where the day's energy came
        from and went, in kWh. Rolled up on demand from recorded history — NOT on the dashboard
        poll, and bounded to one day's rows, so it adds no device load (energy review: minimum
        load). `date` is YYYY-MM-DD in the site timezone; omitted = today."""
        now_local = _now_utc().astimezone(site_tz)
        if date:
            try:
                d = date_cls.fromisoformat(date)
            except ValueError:
                return JSONResponse(
                    {"detail": "date must be YYYY-MM-DD"}, status_code=422
                )  # type: ignore[return-value]
        else:
            d = now_local.date()
        day_start = datetime(d.year, d.month, d.day, tzinfo=site_tz)
        day_end = day_start + timedelta(days=1)
        partial = d == now_local.date()

        async def _with_provisional(body: dict) -> dict:
            # F-48: per-day energy flag. No `/api/energy` route — this is the day surface.
            coverage = None
            has_rollup = False
            if store is not None and d <= now_local.date():
                rows = await store.daily_energy_between(
                    d.isoformat(), (d + timedelta(days=1)).isoformat())
                if rows:
                    has_rollup = True
                    coverage = rows[0].get("coverage")
            body["provisional"] = day_is_provisional(
                has_rollup=has_rollup, sample_coverage=coverage,
            )
            return body

        # No store, or a future day → an honest empty distribution (has_data False), never an error.
        if store is None or d > now_local.date():
            body = build_daily_flows([], [], day_start, day_end,
                                     label=d.isoformat(), partial=partial).to_dict()
            return await _with_provisional(body)
        s_iso, e_iso = day_start.astimezone(UTC).isoformat(), day_end.astimezone(UTC).isoformat()
        raw = await store.raw_between(s_iso, e_iso)
        der = await store.derived_between(s_iso, e_iso)
        body = build_daily_flows(raw, der, day_start, day_end,
                                 label=d.isoformat(), partial=partial,
                                 sample_interval_seconds=_sample_cadence_seconds(),
                                 max_hold_seconds=2 * _sample_cadence_seconds()).to_dict()
        return await _with_provisional(body)

    @app.get("/api/moment")
    async def moment() -> dict:
        """Today's dashboard moment (ems/moments.py): negative price now, or, in the morning, a
        night run on yesterday's sun. At most one; ``{"moment": null}`` most days. Read-only;
        reads two short windows of history only when the morning check can apply."""
        now = _now_utc()
        now_local = now.astimezone(site_tz)
        price = None
        backup = bool(getattr(price_source, "serving_fixed_backup", False))
        if price_source is not None and not backup:
            try:
                price = current_price(price_source.slots(), now)
            except Exception:  # noqa: BLE001 - a moment is never worth an error
                _log.debug("moment: price lookup failed", exc_info=True)
        night = yesterday = None
        in_morning = moments.MORNING_FROM_HOUR <= now_local.hour < moments.MORNING_UNTIL_HOUR
        if store is not None and in_morning and (price is None or price >= 0):
            today = datetime(now_local.year, now_local.month, now_local.day, tzinfo=site_tz)
            night_start = today - timedelta(hours=24 - moments.NIGHT_START_HOUR)
            night_end = today + timedelta(hours=moments.NIGHT_END_HOUR)
            day_start = today - timedelta(days=1)

            async def _flows(start: datetime, end: datetime, label: str) -> dict:
                s_iso, e_iso = start.astimezone(UTC).isoformat(), end.astimezone(UTC).isoformat()
                raw = await store.raw_between(s_iso, e_iso)
                der = await store.derived_between(s_iso, e_iso)
                body = build_daily_flows(
                    raw, der, start, end, label=label, partial=False,
                    sample_interval_seconds=_sample_cadence_seconds(),
                    max_hold_seconds=2 * _sample_cadence_seconds(),
                ).to_dict()
                # How much of the window has samples: a restart gap must not read as "no grid".
                expected = (end - start).total_seconds() / max(_sample_cadence_seconds(), 1.0)
                body["coverage"] = min(1.0, len(raw) / expected) if expected > 0 else 0.0
                return body

            try:
                night = await _flows(night_start, night_end, "night")
                yesterday = await _flows(day_start, night_start, "yesterday")
            except Exception:  # noqa: BLE001
                _log.debug("moment: history lookup failed", exc_info=True)
        return {"moment": moments.pick_moment(
            now_local=now_local, current_price_eur_per_kwh=price, night=night, yesterday=yesterday,
        )}

    @app.get("/api/sky")
    async def sky() -> dict:
        """Today's sunrise/sunset (site tz) + current cloud cover for the time-of-day sky backdrop.
        Sun times are pure math (nulls if location unset / polar → UI falls back to clock phases).
        Cloud cover is best-effort from Open-Meteo, cached ≤15 min and fetched off the event loop;
        None when unavailable (offline/sim) → the sky just shows clear. Read-only."""
        now = datetime.now(UTC)
        lat, lon = settings_cache.get("site.lat"), settings_cache.get("site.lon")
        sunrise = sunset = None
        cloud_cover = _sky_box["cc"]
        try:
            if lat is not None and lon is not None:
                lat_f, lon_f = float(lat), float(lon)
                sr, ss = sun_times(lat_f, lon_f, now.astimezone(site_tz).date(), site_tz)
                sunrise = sr.isoformat() if sr else None
                sunset = ss.isoformat() if ss else None
                last = _sky_box["at"]
                if last is None or (now - last).total_seconds() > 900:
                    sky_get = (
                        make_cloud_cover_get(http_runtime, "best_effort")
                        if http_runtime is not None else None
                    )
                    cloud_cover = await asyncio.to_thread(
                        cloud_cover_pct, lat_f, lon_f, http_get=sky_get,
                    )
                    _sky_box["cc"], _sky_box["at"] = cloud_cover, now
        except (TypeError, ValueError):
            _log.debug("sky: sun/cloud lookup failed (non-fatal)", exc_info=True)
        return {"now": now.isoformat(), "sunrise": sunrise, "sunset": sunset,
                "cloud_cover": cloud_cover}

    async def _report_for_window(
        period: str, start: datetime, end: datetime, label: str, partial: bool,
        now_local: datetime,
    ) -> dict:
        """The energy-flow distribution + the three scores (self-consumption, CO₂, best-price)
        for an ALREADY-RESOLVED window — the shared body behind `/api/report` and the weekly
        digest gather (BACKLOG B-58), which needs exactly this rollup for a week window without
        going through HTTP. `now_local` bounds queries to "not the future" and gates the empty-
        report fast path; the caller supplies it so a digest job computing several things off one
        `now` never risks a several-datetimes-now() race."""
        grid_factor = float(settings_cache.get("reporting.grid_co2_factor", 0.27))
        gas_factor = float(settings_cache.get("reporting.gas_co2_factor", 1.78))
        gas_price = float(settings_cache.get("reporting.gas_price_eur_per_m3", 1.40))
        # Roadmap F3: use the window's live grid-CO2 average when the recorder has persisted any
        # (else stay on the flat factor above — unchanged behaviour without the live signal).
        live_grid_factor, grid_factor_note = await _window_carbon_factor(
            start.astimezone(UTC).isoformat(), end.astimezone(UTC).isoformat())
        if live_grid_factor is not None:
            grid_factor = live_grid_factor
        # Stored prices so the best-price score is right for HISTORICAL windows too, not just
        # whatever the live feed still carries.
        prices = await _window_price_slots(start.astimezone(UTC).isoformat(),
                                           end.astimezone(UTC).isoformat())
        tariff_policy = policy_from_settings(settings_cache)
        economic_snapshot_metadata = EconomicSnapshot.from_tariff_policy(
            tariff_policy,
            export_model=str(settings_cache.get("prices.export_price_model", "spot_minus_tax")),
            round_trip_efficiency=float(settings_cache.get("planner.round_trip_efficiency", 0.90)),
            degradation_eur_per_kwh=float(
                settings_cache.get("planner.degradation_eur_per_kwh", 0.05)),
            risk_margin_eur_per_kwh=float(
                settings_cache.get("planner.risk_margin_eur_per_kwh", 0.02)),
            energy_tax_eur_per_kwh=float(
                settings_cache.get("prices.energy_tax_eur_per_kwh", ETAX_2027)),
            fixed_feed_in_eur_per_kwh=float(
                settings_cache.get("prices.fixed_feed_in_eur_per_kwh", 0.01)),
        ).metadata()
        economic_prices = [
            PriceSlot(p.start, tariff_policy.normalize(p.eur_per_kwh).import_eur_per_kwh)
            for p in prices
        ]

        async def _stamp_energy_provisional(resp: dict) -> dict:
            """F-48: per-day `provisional` on the day report and week/month day buckets."""
            if period not in ("day", "week", "month"):
                return resp
            coverage: dict[str, float | None] = {}
            if store is not None:
                rows = await store.daily_energy_between(
                    start.date().isoformat(), end.date().isoformat())
                coverage = {str(row["date"]): row.get("coverage") for row in rows}
            apply_energy_provisional(
                resp, period=period, day=start.date().isoformat(), coverage=coverage,
            )
            return resp

        # Future / no store → an honest empty report (has_data False), never an error.
        if store is None or start > now_local:
            resp = build_report(
                [], [], economic_prices, period=period, start=start, end=end, label=label,
                                partial=partial, grid_factor=grid_factor,
                                gas_factor=gas_factor, grid_factor_note=grid_factor_note).to_dict()
            resp["series"] = build_series(
                [], [], period=period, start=start, end=end, tz=site_tz,
                sample_interval_seconds=_sample_cadence_seconds(),
                max_hold_seconds=2 * _sample_cadence_seconds(),
            )
            resp["gas"] = None
            resp["costs"] = None
            resp["tariff_policy"] = policy_to_dict(tariff_policy)
            resp["economic_snapshot"] = economic_snapshot_metadata
            resp["tariff_warnings"] = [w.to_dict() for w in validate_tariff_policy(
                tariff_policy,
                export_model=str(settings_cache.get("prices.export_price_model", "spot_minus_tax")),
            )]
            return await _stamp_energy_provisional(resp)
        q_end = min(end, now_local + timedelta(minutes=1))  # never query the future
        # Size the row cap to the window AND the recorder cadence (finding 10) so week/month/year
        # aren't truncated and it stays correct if the sampling frequency changes.
        limit = history_row_cap((end - start).total_seconds(), _sample_cadence_seconds())
        raw = await store.raw_between(start.astimezone(UTC).isoformat(),
                                      q_end.astimezone(UTC).isoformat(), limit=limit)
        der = await store.derived_between(start.astimezone(UTC).isoformat(),
                                          q_end.astimezone(UTC).isoformat(), limit=limit)
        gas_rows = await store.gas_between(start.astimezone(UTC).isoformat(),
                                           q_end.astimezone(UTC).isoformat())
        gas = gas_m3_consumed(gas_rows)
        # Year view pre-aggregation (BACKLOG B-49 §4): the SERIES bucket comes from the never-
        # purged daily_energy rollup (~365 rows) instead of re-iterating the window's raw/derived
        # rows a SECOND time (build_report's flows already do that once — the Sankey attribution
        # can't be reconstructed from daily totals, so flows/scores keep the raw path unchanged).
        daily_rows = None
        if period == "year":
            daily_rows = await store.daily_energy_between(
                start.date().isoformat(), end.date().isoformat())
        # Insights redesign: what each consumer cost + expensive moments. Prices run 24 h past
        # the window so a late moment finds its cheaper alternative overnight. Not for the year
        # view: raw history there is retention-bounded, so costs would cover only part of it.
        cost_prices: list | None = None
        if period != "year":
            cost_prices = await _window_price_slots(
                start.astimezone(UTC).isoformat(),
                (end + timedelta(days=1)).astimezone(UTC).isoformat())

        def _assemble() -> dict:
            # CPU assembly (up to ~200k rows for a year) off the event loop (item 3), mirroring
            # _forward_projection's to_thread pattern — build_report/build_series/gas_summary are
            # all pure functions over plain data, safe to run in a worker thread.
            resp = build_report(
                raw, der, economic_prices, period=period, start=start, end=end, label=label,
                                partial=partial, grid_factor=grid_factor,
                                gas_factor=gas_factor, gas_m3=gas,
                                grid_factor_note=grid_factor_note,
                                sample_interval_seconds=_sample_cadence_seconds(),
                                max_hold_seconds=2 * _sample_cadence_seconds()).to_dict()
            if daily_rows is not None:
                resp["series"] = build_series_from_daily_energy(
                    daily_rows, start=start, end=end, tz=site_tz)
                # F2: the year SERIES is already full-year (rollup) but flows/scores were built from
                # the (retention-bounded) raw window — recompute the totals-derivable scores from
                # the same full-year rollup and label the raw-window best_price + flows caption.
                apply_year_totals(resp, daily_rows, grid_factor=grid_factor,
                                  gas_factor=gas_factor, raw_days=history_retention_days)
            else:
                resp["series"] = build_series(
                    raw, der, period=period, start=start, end=end, tz=site_tz,
                    sample_interval_seconds=_sample_cadence_seconds(),
                    max_hold_seconds=2 * _sample_cadence_seconds(),
                )
            # Makes gas VISIBLE (beyond folding into the CO₂ score): m³/kWh-eq/€/CO₂ for the
            # Insights gas panel. None-safe — the panel hides itself with <2 gas readings.
            resp["gas"] = gas_summary(gas_rows, price_eur_per_m3=gas_price, co2_factor=gas_factor)
            resp["costs"] = (
                cost_insights(
                    raw, cost_prices, start=start, end=q_end, tz=site_tz, policy=tariff_policy,
                    sample_interval_seconds=_sample_cadence_seconds(),
                    max_hold_seconds=2 * _sample_cadence_seconds(),
                ) if cost_prices is not None else None
            )
            resp["tariff_policy"] = policy_to_dict(tariff_policy)
            resp["economic_snapshot"] = economic_snapshot_metadata
            resp["tariff_warnings"] = [w.to_dict() for w in validate_tariff_policy(
                tariff_policy,
                export_model=str(settings_cache.get("prices.export_price_model", "spot_minus_tax")),
            )]
            return resp

        return await _stamp_energy_provisional(await asyncio.to_thread(_assemble))

    async def report(
        period: str = Query(default="day", pattern="^(day|week|month|year)$"),
        date: str | None = None,
    ) -> dict:
        """Insights: the energy-flow distribution + the three scores (self-consumption, CO₂,
        best-price) over a day/week/month/year window. Rolled up on demand from recorded history —
        off the dashboard poll, bounded to the window's rows, read-only. `date` (YYYY-MM-DD, site
        tz) is any day inside the window; omitted = the current period."""
        now_local = datetime.now(UTC).astimezone(site_tz)
        if date:
            try:
                anchor = date_cls.fromisoformat(date)
            except ValueError:
                return JSONResponse(  # type: ignore[return-value]
                    {"detail": "date must be YYYY-MM-DD"}, status_code=422)
        else:
            anchor = now_local.date()
        start, end, label, partial = resolve_window(period, anchor, site_tz, now_local)
        return await report_service.report(period, start, end, label, partial, now_local)

    async def _solar_confidence_advice(now: datetime) -> dict | None:
        """Advisory-only recommendation for `planner.solar_confidence`, derived from how the
        stored day-ahead forecast has actually performed over the last 14 days (SPEC: solar
        confidence should come from evidence, not a hand-tuned guess). None with no store. Shared
        by `/api/advisor/solar-confidence` and the weekly digest gather (BACKLOG B-58) — one
        recommendation, reused, never applied automatically anywhere; the human decides.

        Reads the prediction ledger's CANONICAL solar rows (design §4.2/§4.3) — same single
        scoring source as `_solar_forecast_skill`, so this advisor and the accuracy/health surfaces
        can never disagree about how the day-ahead forecast has actually performed."""
        if store is None:
            return None
        start = now - timedelta(days=14)
        start_iso, end_iso = start.isoformat(), now.isoformat()
        limit = history_row_cap((now - start).total_seconds(), _sample_cadence_seconds())
        raw = await store.raw_between(start_iso, end_iso, limit=limit)
        forecasts = await store.ledger_canonical_between("solar", start_iso, end_iso)
        current = settings_cache.get("planner.solar_confidence")
        return recommend_solar_confidence(
            forecasts, raw, current_pct=float(current) if current is not None else None)

    @app.get("/api/advisor/ev-charge")
    def advisor_ev_charge() -> dict:
        """Advisory-only "best time to charge the car" (docs/v2-ev-control.md: v2 EV control is
        out of scope — this never commands anything, just recommends a window). Off unless
        `ev.advice_enabled` is on; needs live prices. Reuses the same price/forecast access as
        /api/plan (price_source.slots() + solar_forecast.slots()).

        DEPRECATED (B-85 / docs/legacy-retirement.md · ev-quick-advice-endpoint): superseded by
        GET /api/car/plan (schedule-aware, multi-deadline, SoC-anchored). Kept for compatibility
        with any existing client; do not extend it."""
        if not settings_cache.get("ev.advice_enabled") or price_source is None:
            return {"advice": None}
        now = datetime.now(UTC)
        now_local = now.astimezone(site_tz)
        try:
            hh, mm = (int(x) for x in str(settings_cache["ev.departure_time"]).split(":", 1))
            assert 0 <= hh < 24 and 0 <= mm < 60
        except (ValueError, AssertionError):
            _log.debug("invalid ev.departure_time; using 07:30 (non-fatal)", exc_info=True)
            hh, mm = 7, 30  # fail-safe: an unparsable time never breaks the card
        departure_local = now_local.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if departure_local <= now_local:
            departure_local += timedelta(days=1)
        forecast = solar_forecast.slots() if solar_forecast is not None else []
        advice = advise_charge_window(
            price_source.slots(),
            {f.start: f.p50_w for f in forecast},
            departure=departure_local,  # kept in site_tz so the reason shows local wall-clock time
            kwh_needed=float(settings_cache["ev.charge_kwh"]),
            charger_kw=float(settings_cache["ev.charger_kw"]),
            export_model=str(settings_cache.get("prices.export_price_model", "spot_minus_tax")),
            energy_tax_eur_per_kwh=float(
                settings_cache.get("prices.energy_tax_eur_per_kwh", ETAX_2027)),
            fixed_feed_in_eur_per_kwh=float(
                settings_cache.get("prices.fixed_feed_in_eur_per_kwh", 0.01)),
            export_fee_eur_per_kwh=float(
                settings_cache.get("grid_fees.export_fee_eur_per_kwh", 0.0)),
            now=now,
        )
        return {"advice": advice}

    def _attach_vs_auto(
        day_label: str, data: dict, raw: list[dict], price_rows: list[dict],
    ) -> dict:
        """Overlay per-request EMS-vs-AUTO fields when raw samples exist. Never persists them."""
        if not raw:
            return data
        vs = day_vs_auto(
            raw, price_rows, day=day_label,
            usable_kwh=float(settings_cache.get("battery.usable_kwh", 10.8)),
            max_charge_w=float(settings_cache.get("battery.max_charge_w", 4000.0)),
            max_discharge_w=float(settings_cache.get("battery.max_discharge_w", 4000.0)),
            min_reserve_soc=_effective_floor_soc(),
            degradation_eur_per_kwh=float(
                settings_cache.get("planner.degradation_eur_per_kwh", 0.05)
            ),
            export_price_model=_day_export_model(day_label, str(
                settings_cache.get("prices.export_price_model", "spot_minus_tax")
            )),
            energy_tax_eur_per_kwh=float(
                settings_cache.get("prices.energy_tax_eur_per_kwh", ETAX_2027)
            ),
            fixed_feed_in_eur_per_kwh=float(
                settings_cache.get("prices.fixed_feed_in_eur_per_kwh", 0.01)
            ),
            price_includes_all_fees=bool(
                settings_cache.get("grid_fees.price_includes_all_fees", False)
            ),
            import_fee_eur_per_kwh=float(
                settings_cache.get("grid_fees.import_fee_eur_per_kwh", 0.0)
            ),
            export_fee_eur_per_kwh=float(
                settings_cache.get("grid_fees.export_fee_eur_per_kwh", 0.0)
            ),
        )
        out = dict(data)
        out.update(vs.to_ephemeral_dict())
        return out

    def _with_provisional(data: dict, *, has_rollup: bool) -> dict:
        """F-48 / #342 view flag. Never stored on the daily_finance row."""
        out = dict(data)
        out.pop("provisional", None)
        out["provisional"] = day_is_provisional(
            has_rollup=has_rollup, sample_coverage=out.get("sample_coverage"),
        )
        return out

    async def _persist_daily_finance(day_label: str, data: dict) -> None:
        """Best-effort write-through of one day's finance rollup to the `daily_finance` MEMO cache.

        The value in `data` is already computed and about to be returned to the caller, so this
        persist is pure memoization (a future read skips the recompute). A TRANSIENT lock — SQLite
        contention while the recorder / a sibling store holds the single WAL writer under the e2e
        suite's parallel load — must therefore NOT turn a successful read into a 500: swallow it
        (logged), leave the day uncached, and let the next request recompute + re-upsert. Anything
        that is NOT transient contention (a real schema/IO error) still propagates. This mirrors the
        best-effort persist philosophy used elsewhere (notification store, recorder).

        #131: strip per-request vs-AUTO fields — the simulation is never stored.
        F-48: `provisional` is a view flag and is stripped the same way."""
        try:
            payload = strip_vs_auto_ephemeral(data)
            payload.pop("provisional", None)
            await store.upsert_daily_finance(day_label, payload)
        except sqlite3.OperationalError as exc:
            msg = str(exc).lower()
            if "locked" not in msg and "busy" not in msg:
                raise
            _log.warning("daily_finance memo write skipped (transient DB contention): %s", exc)

    async def _ensure_day_finance(day_local: date_cls) -> dict:
        """Compute (or return the current-version cached) finance rollup for one LOCAL day,
        persisting it once the day is completed. Shared by `/api/finance` (called per day of the
        viewed window) and the export package (which backfills every completed day in ITS window,
        so `daily_finance.csv` covers days no one ever viewed — not just previously-cached ones).
        `store` must not be None (both call sites already guard that)."""
        now_local = _now_utc().astimezone(site_tz)
        day_label = day_local.isoformat()
        cur = datetime(day_local.year, day_local.month, day_local.day, tzinfo=site_tz)
        nxt = cur + timedelta(days=1)
        completed = nxt <= now_local
        degradation = float(settings_cache.get("planner.degradation_eur_per_kwh", 0.05))
        export_model = str(settings_cache.get("prices.export_price_model", "spot_minus_tax"))
        energy_tax = float(settings_cache.get("prices.energy_tax_eur_per_kwh", ETAX_2027))
        fixed_feed_in = float(settings_cache.get("prices.fixed_feed_in_eur_per_kwh", 0.01))
        includes_all = bool(settings_cache.get("grid_fees.price_includes_all_fees", False))
        import_fee = float(settings_cache.get("grid_fees.import_fee_eur_per_kwh", 0.0))
        export_fee = float(settings_cache.get("grid_fees.export_fee_eur_per_kwh", 0.0))
        q_end = min(nxt, now_local + timedelta(minutes=1))
        day_limit = history_row_cap((nxt - cur).total_seconds(), _sample_cadence_seconds())
        raw = await store.raw_between(cur.astimezone(UTC).isoformat(),
                                      q_end.astimezone(UTC).isoformat(), limit=day_limit)
        price_rows = await store.prices_between(cur.astimezone(UTC).isoformat(),
                                                nxt.astimezone(UTC).isoformat())
        cached_data = None
        if completed:
            cached = await store.daily_finance_between(day_label, nxt.date().isoformat())
            if cached:
                cached_data = cached[0]["data"]
            # Current-version cache is trusted as-is.
            if cached_data is not None and cached_data.get("calc_v") == _FINANCE_CALC_VERSION:
                return _with_provisional(
                    _attach_vs_auto(day_label, cached_data, raw, price_rows),
                    has_rollup=True,
                )
            # #131 guard: never overwrite a stored rollup with an empty recompute when raw is gone
            # (purged after retention). Keep the cached row byte-for-byte; vs-AUTO stays absent.
            if cached_data is not None and not raw:
                return _with_provisional(dict(cached_data), has_rollup=True)
        f = day_finance(raw, price_rows, day=day_label,
                        degradation_eur_per_kwh=degradation,
                        export_price_model=_day_export_model(day_label, export_model),
                        energy_tax_eur_per_kwh=energy_tax,
                        fixed_feed_in_eur_per_kwh=fixed_feed_in,
                        price_includes_all_fees=includes_all,
                        import_fee_eur_per_kwh=import_fee,
                        export_fee_eur_per_kwh=export_fee,
                        window_start=cur, window_end=q_end,
                        sample_interval_seconds=_sample_cadence_seconds(),
                        max_hold_seconds=2 * _sample_cadence_seconds()).to_dict()
        f["calc_v"] = _FINANCE_CALC_VERSION
        if completed:
            await _persist_daily_finance(day_label, f)
        return _with_provisional(
            _attach_vs_auto(day_label, f, raw, price_rows), has_rollup=completed,
        )

    async def _finance_window(start: datetime, end: datetime, now_local: datetime) -> list[dict]:
        """Batched replacement for calling `_ensure_day_finance` once per day (BACKLOG B-49): the
        old loop did up to 365 round trips for a year view (raw + prices + cached-lookup, PER
        day). Here the whole window's raw rows / price slots / cached daily_finance rows are each
        fetched in ONE round trip, sliced back into per-day inputs in memory
        (`raw_rows_by_local_day` / `price_rows_by_local_day`), and the per-day `day_finance()` math
        + cache-guard decision runs OFF the event loop in a worker thread (item 3: CPU that used to
        run inline for up to 365 days). Only days that actually need (re)computing are upserted —
        same calc_v cache-guard contract as `_ensure_day_finance`, which stays UNCHANGED (and is
        still used, one day at a time, by the export package for arbitrary/non-contiguous days).

        #131: per-request `day_vs_auto` attached when raw exists; never stored. A completed day
        with a cached row and no raw is returned unchanged (never overwritten with empty)."""
        q_end = min(end, now_local + timedelta(minutes=1))
        limit = history_row_cap((end - start).total_seconds(), _sample_cadence_seconds())
        raw = await store.raw_between(start.astimezone(UTC).isoformat(),
                                      q_end.astimezone(UTC).isoformat(), limit=limit)
        price_rows = await store.prices_between(start.astimezone(UTC).isoformat(),
                                                end.astimezone(UTC).isoformat())
        cached = await store.daily_finance_between(start.date().isoformat(), end.date().isoformat())
        cached_by_day = {c["day"]: c["data"] for c in cached}
        raw_by_day = raw_rows_by_local_day(raw, start, end, site_tz)
        price_by_day = price_rows_by_local_day(price_rows, start, end, site_tz)

        degradation = float(settings_cache.get("planner.degradation_eur_per_kwh", 0.05))
        export_model = str(settings_cache.get("prices.export_price_model", "spot_minus_tax"))
        energy_tax = float(settings_cache.get("prices.energy_tax_eur_per_kwh", ETAX_2027))
        fixed_feed_in = float(settings_cache.get("prices.fixed_feed_in_eur_per_kwh", 0.01))
        includes_all = bool(settings_cache.get("grid_fees.price_includes_all_fees", False))
        import_fee = float(settings_cache.get("grid_fees.import_fee_eur_per_kwh", 0.0))
        export_fee = float(settings_cache.get("grid_fees.export_fee_eur_per_kwh", 0.0))
        batt_kw = {
            "usable_kwh": float(settings_cache.get("battery.usable_kwh", 10.8)),
            "max_charge_w": float(settings_cache.get("battery.max_charge_w", 4000.0)),
            "max_discharge_w": float(settings_cache.get("battery.max_discharge_w", 4000.0)),
            "min_reserve_soc": float(settings_cache.get("battery.min_reserve_soc", 10.0)),
        }

        def _compute() -> list[tuple[str, dict, bool, bool]]:
            out: list[tuple[str, dict, bool, bool]] = []
            cur = start
            while cur < end and cur <= now_local:
                day_label = cur.date().isoformat()
                nxt = cur + timedelta(days=1)
                completed = nxt <= now_local
                cached_data = cached_by_day.get(day_label)
                day_raw = raw_by_day.get(day_label, [])
                day_prices = price_by_day.get(day_label, [])
                if completed and cached_data is not None \
                        and cached_data.get("calc_v") == _FINANCE_CALC_VERSION:
                    data = dict(cached_data)
                    needs_upsert = False
                    has_rollup = True
                elif completed and cached_data is not None and not day_raw:
                    # #131: raw purged — keep the stored rollup; never write "geen data".
                    data = dict(cached_data)
                    needs_upsert = False
                    has_rollup = True
                else:
                    f = day_finance(
                        day_raw, day_prices,
                        day=day_label, degradation_eur_per_kwh=degradation,
                        export_price_model=_day_export_model(day_label, export_model),
                        energy_tax_eur_per_kwh=energy_tax,
                        fixed_feed_in_eur_per_kwh=fixed_feed_in,
                        price_includes_all_fees=includes_all,
                        import_fee_eur_per_kwh=import_fee,
                        export_fee_eur_per_kwh=export_fee,
                        window_start=cur, window_end=min(nxt, q_end),
                        sample_interval_seconds=_sample_cadence_seconds(),
                        max_hold_seconds=2 * _sample_cadence_seconds(),
                    ).to_dict()
                    f["calc_v"] = _FINANCE_CALC_VERSION
                    data = f
                    needs_upsert = completed
                    has_rollup = completed
                if day_raw:
                    vs = day_vs_auto(
                        day_raw, day_prices, day=day_label,
                        degradation_eur_per_kwh=degradation,
                        export_price_model=_day_export_model(day_label, export_model),
                        energy_tax_eur_per_kwh=energy_tax,
                        fixed_feed_in_eur_per_kwh=fixed_feed_in,
                        price_includes_all_fees=includes_all,
                        import_fee_eur_per_kwh=import_fee,
                        export_fee_eur_per_kwh=export_fee,
                        **batt_kw,
                    )
                    data.update(vs.to_ephemeral_dict())
                out.append((day_label, data, needs_upsert, has_rollup))
                cur = nxt
            return out

        computed = await asyncio.to_thread(_compute)
        days: list[dict] = []
        for day_label, data, needs_upsert, has_rollup in computed:
            if needs_upsert:
                await _persist_daily_finance(day_label, data)
            days.append(_with_provisional(data, has_rollup=has_rollup))
        return days

    # Completed days of the rolling comparison: replaying 89 of them takes about 0.3 s and the
    # dashboard asks every 10 s, while their outcome barely changes. Kept for a short while, so a
    # late price backfill still lands; any setting that enters the sum is part of the key.
    vs_auto_done: dict[str, Any] = {"key": None, "at": 0.0, "sum": None}
    vs_auto_lock = asyncio.Lock()

    async def _vs_auto_rolling(self_days: int, now_local: datetime) -> dict | None:
        """EMS-vs-AUTO over the last `self_days` local days (default 90).

        Uses the same `day_vs_auto` helper hung from `_finance_window`; never writes
        `daily_finance`. Completed days come from `vs_auto_done`, today is always recomputed.
        Returns None when no day could be simulated."""
        if store is None or self_days <= 0:
            return None
        today = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
        end = (now_local + timedelta(days=1)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        start = end - timedelta(days=self_days)
        export_model = str(settings_cache.get("prices.export_price_model", "spot_minus_tax"))
        tariff = {
            "degradation_eur_per_kwh": float(
                settings_cache.get("planner.degradation_eur_per_kwh", 0.05)),
            "energy_tax_eur_per_kwh": float(
                settings_cache.get("prices.energy_tax_eur_per_kwh", ETAX_2027)),
            "fixed_feed_in_eur_per_kwh": float(
                settings_cache.get("prices.fixed_feed_in_eur_per_kwh", 0.01)),
            "price_includes_all_fees": bool(
                settings_cache.get("grid_fees.price_includes_all_fees", False)),
            "import_fee_eur_per_kwh": float(
                settings_cache.get("grid_fees.import_fee_eur_per_kwh", 0.0)),
            "export_fee_eur_per_kwh": float(
                settings_cache.get("grid_fees.export_fee_eur_per_kwh", 0.0)),
            "usable_kwh": float(settings_cache.get("battery.usable_kwh", 10.8)),
            "max_charge_w": float(settings_cache.get("battery.max_charge_w", 4000.0)),
            "max_discharge_w": float(settings_cache.get("battery.max_discharge_w", 4000.0)),
            "min_reserve_soc": float(settings_cache.get("battery.min_reserve_soc", 10.0)),
        }

        async def _add(lo: datetime, hi: datetime, so_far: tuple[float, float, int]):
            q_hi = min(hi, now_local + timedelta(minutes=1))
            raw = await store.raw_between(
                lo.astimezone(UTC).isoformat(), q_hi.astimezone(UTC).isoformat(),
                limit=history_row_cap((hi - lo).total_seconds(), _sample_cadence_seconds()),
            )
            price_rows = await store.prices_between(
                lo.astimezone(UTC).isoformat(), hi.astimezone(UTC).isoformat(),
            )

            def _sum() -> tuple[float, float, int]:
                raw_by_day = raw_rows_by_local_day(raw, lo, hi, site_tz)
                price_by_day = price_rows_by_local_day(price_rows, lo, hi, site_tz)
                saved, auto_cost, n = so_far
                cur = lo
                while cur < hi and cur <= now_local:
                    day_label = cur.date().isoformat()
                    day_raw = raw_by_day.get(day_label, [])
                    if day_raw:
                        vs = day_vs_auto(
                            day_raw, price_by_day.get(day_label, []), day=day_label,
                            export_price_model=_day_export_model(day_label, export_model),
                            **tariff,
                        )
                        if vs.saved_vs_auto_eur is not None:
                            saved += vs.saved_vs_auto_eur
                            auto_cost += vs.auto_cost_eur or 0.0
                            n += 1
                    cur += timedelta(days=1)
                return saved, auto_cost, n

            return await asyncio.to_thread(_sum)

        # The model per day matters, not just the setting: the end of net metering is a date.
        models = tuple(
            _day_export_model((start + timedelta(days=i)).date().isoformat(), export_model)
            for i in range(self_days)
        )
        key = (start, today, models, tuple(tariff.items()))
        async with vs_auto_lock:  # single-flight: several open screens share one replay
            if (vs_auto_done["key"] != key
                    or time.monotonic() - vs_auto_done["at"] > _VS_AUTO_REUSE_SECONDS):
                done = await _add(start, today, (0.0, 0.0, 0)) if start < today else (0.0, 0.0, 0)
                vs_auto_done.update(key=key, at=time.monotonic(), sum=done)
            done = vs_auto_done["sum"]
        saved, auto_cost, n = await _add(today, end, done)
        if n == 0:
            return None
        return {
            "saved_eur": round(saved, 2),
            "auto_cost_eur": round(auto_cost, 2),
            "days_simulated": n,
            "days_window": self_days,
            "label": "gesimuleerd",
            "note": VS_AUTO_MODEL_NOTE,
        }

    async def finance(
        period: str = Query(default="day", pattern="^(day|week|month|year)$"),
        date: str | None = None,
    ) -> dict:
        """Financial history (spec 2026-07-03 B): per LOCAL day — what the grid cost, what the
        battery cost in wear, and what the EMS saved vs the no-battery baseline — measured from
        recorded samples + stored prices, never from the plan. Completed days are computed once
        and persisted (`daily_finance`, retention-proof); the running day is always fresh.

        Live HTTP route is `ems.web.routes.report` via ReportService (#131 `vs_auto`).
        This closure remains for parity with the in-app report helper shape."""
        now_local = datetime.now(UTC).astimezone(site_tz)
        if date:
            try:
                anchor = date_cls.fromisoformat(date)
            except ValueError:
                return JSONResponse(  # type: ignore[return-value]
                    {"detail": "date must be YYYY-MM-DD"}, status_code=422)
        else:
            anchor = now_local.date()
        start, end, label, partial = resolve_window(period, anchor, site_tz, now_local)
        return await report_service.finance(start, end, now_local, period, label, partial)

    @app.get("/api/series")
    async def series(limit: int = Query(default=100, ge=1, le=2000)) -> dict:
        if store is None:
            return {"raw": [], "derived": []}
        return {
            "raw": await store.recent_raw(limit),
            "derived": await store.recent_derived(limit),
        }

    @app.get("/api/settings/diagnostics")
    def installation_diagnostics() -> dict:
        """Local VIEW only. Reuse coalesced tower reads and the latest meter samples."""
        now = _now_utc()
        towers = control.current_towers_recent(now) or []
        detail = freshness.detail_snapshot(now) if freshness is not None else {}
        return {
            "towers": [{"ip": t.ip, "online": t.online, "soc_pct": t.soc_pct,
                        "capacity_kwh": t.capacity_kwh} for t in towers],
            "version": app.version,
            "checked_at": now,
            "signals": {key: detail[key] for key in ("battery", "grid", "solar", "ev")
                        if key in detail},
        }

    # Never infer the paired-device surface from the general settings schema.
    # No hardware limits, credentials, commissioning or live-control switches.
    plan_preferences = frozenset({
        "strategy.nightly_full", "battery.night_reserve_kwh", "ev.advice_enabled",
    })

    def _phone_preferences(request: Request) -> dict | None:
        principal = request.scope.get("auth_principal")
        if not principal or principal.kind != DEVICE_KIND or not principal.device_id:
            return None
        enabled = principal.remote_control and principal.role == "admin"
        return {
            "values": {k: settings_cache[k] for k in plan_preferences if k in settings_cache},
            "editable": sorted(plan_preferences) if enabled else [],
        }

    def _options_access(request: Request) -> bool:
        principal = request.scope.get("auth_principal")
        if principal is None:
            return not request.scope.get("ems_remote")  # legacy local token gate
        if principal.kind == DEVICE_KIND:
            preferences = _phone_preferences(request)
            return bool(preferences and plan_preferences.issubset(preferences["editable"]))
        rank = effective_rank(principal.role, principal.kind, principal.token_tier)
        return rank >= int(Tier.ADMIN)

    @app.get(OPTIONS_PATH)
    async def battery_options(request: Request, mode: str | None = None, value: int = 0):
        if settings_store is None:
            return JSONResponse({"detail": "settings unavailable"}, status_code=503)
        stored = await settings_store.all()
        settings = effective_settings(stored)
        now = _now_utc()
        today = now.astimezone(site_tz).date()
        can_edit = _options_access(request)
        # Trial drafts and vacation schedules can reveal when a home is empty.
        # Readers without control see only the standard preferences.
        live = programs.selection(settings, today, live=True)
        if not can_edit and live.mode == "trip":
            return _forbidden_error()
        saved = programs.selection(settings, today) if can_edit else live
        try:
            draft = programs.Program(mode, value) if mode is not None else saved
        except ValueError:
            return JSONResponse({"detail": "invalid program"}, status_code=422)
        rec = must_charge_box.get("rec")
        priority = rec is not None and now < min(rec.deadline, rec.expires)
        manual = override_box["ov"].active(now)

        def compare():
            if manual:
                return {"state": "manual"}, {"state": "manual"}
            solar = {s.start: s.p50_w for s in solar_forecast.slots()} if solar_forecast else {}
            model = _battery_model()

            def run(choice, *, current=False):
                return options.forecast(control, model, solar, now, choice, priority=priority,
                                        current=current)

            current = run(live, current=True)
            return current, current if live == draft or priority else run(draft)

        current, preview = await asyncio.to_thread(compare)
        return JSONResponse({
            "revision": options.revision(stored, today) if can_edit else "",
            "nightly_full": settings[programs.FULL],
            "editable": can_edit,
            "saved": {**options.snapshot(settings, today), **saved.fields()},
            "active": live.fields(),
            "trial": draft.trial or (draft == saved and saved != live),
            "watch": _must_charge_watch_only(),
            "history": settings.get(programs.KEY, {}).get("history", []) if can_edit else [],
            "goal": ({"pct": rec.target_soc,
                      "time": rec.deadline.astimezone(site_tz).strftime("%H:%M")}
                     if priority and not manual else None),
            "current": current, "preview": preview,
        }, headers={"Cache-Control": "no-store"})

    @app.post(OPTIONS_PATH)
    async def save_battery_options(request: Request, body: dict):
        if not _options_access(request):
            return _forbidden_error()
        if settings_store is None:
            return JSONResponse({"detail": "settings unavailable"}, status_code=503)
        now = _now_utc().astimezone(site_tz)
        stored = await settings_store.all()
        settings = effective_settings(stored)
        try:
            patch = options.updates(body, settings, now)
            _, errors = validate_settings(
                {k: v for k, v in patch.items() if k != programs.KEY}, dev_mode=dev_mode,
            )
            if errors:
                raise ValueError
        except ValueError:
            return JSONResponse({"detail": "invalid preferences"}, status_code=422)
        try:
            if options.revision(stored, now.date()) != body["revision"]:
                raise SettingsConflict
            await settings_store.set_many(patch, expected={k: stored.get(k) for k in programs.KEYS})
        except SettingsConflict:
            return JSONResponse({"detail": "plan changed"}, status_code=409)
        settings_cache.update(effective_settings(await settings_store.all()))
        control.invalidate_cycle_caches()
        if audit_store is not None:
            await audit_store.append(
                now.astimezone(UTC).isoformat(), "config_change", "Battery preferences updated",
                {"keys": sorted(patch), "actor": getattr(
                    request.scope.get("auth_principal"), "username", None), **_remote_via(request)},
            )
        return {"saved": options.snapshot(settings_cache, now.date())}

    @app.get(PREFERENCES_PATH)
    def get_plan_preferences(request: Request):
        return _phone_preferences(request) or _forbidden_error()

    @app.post(PREFERENCES_PATH)
    async def set_plan_preferences(request: Request, body: dict):
        # The device store checks the signature, nonce, revocation and live user role.
        # Recheck the device grant on both listeners, even for an administrator.
        preferences = _phone_preferences(request)
        if not preferences or not preferences["editable"]:
            return _forbidden_error()
        if not body or not body.keys() <= plan_preferences:
            return _forbidden_error()
        if settings_store is None:
            return JSONResponse({"detail": "settings unavailable"}, status_code=503)
        clean, errors = validate_settings(body, dev_mode=dev_mode)
        if errors or clean.keys() != body.keys():
            return JSONResponse({"detail": "invalid preferences"}, status_code=422)
        return await _commit_settings_update(clean, request, preferences_only=True)

    @app.get("/api/settings")
    def get_settings(request: Request) -> dict:
        # The UI renders a form from `schema` and fills it from `values` (effective config).
        # Secrets are masked (a parallel "<key>.__set" flag tells the UI whether one is stored).
        schema = saldering.net_metering_disabled(
            schema_json(dev_mode), _now_utc().astimezone(site_tz).date())
        response = {"schema": schema, "values": public_values(settings_cache)}
        if preferences := _phone_preferences(request):
            response["editable"] = preferences["editable"]
        return response

    async def _commit_settings_update(
        clean: dict, request: Request, *, preferences_only: bool = False,
    ) -> JSONResponse:
        """Persist validated settings, apply side-effects, audit — shared POST settings paths."""
        # Vacation mode: one date may be saved alone; check it against the stored other one, so
        # an invalid pair is refused instead of silently switching vacation mode off.
        if "away.start" in clean or "away.end" in clean:
            from ems.vacation import window_error

            away_err = window_error(clean.get("away.start", settings_cache.get("away.start")),
                                    clean.get("away.end", settings_cache.get("away.end")))
            if away_err:
                return JSONResponse({"detail": "invalid settings",
                                     "errors": {"away.end": away_err}}, status_code=422)
        folder = clean.get("history.second_backup_folder")
        if folder and folder != settings_cache.get("history.second_backup_folder"):
            try:
                there = await asyncio.wait_for(asyncio.to_thread(os.path.isdir, folder), timeout=5)
            except TimeoutError:
                there = False
            if not there:
                return JSONResponse(
                    {"detail": "invalid settings",
                     "errors": {"history.second_backup_folder": "this folder does not exist"}},
                    status_code=422)
        # In-app go-live: lifting a watch-only floor (Watch only OFF / control ON) is the step
        # config.yaml used to guard. Refuse it unless an admin session asks AND readiness passes.
        # The safer direction is never gated. Shared by both POST settings paths.
        go_live_lift = go_live.is_go_live_lift(settings_cache, clean)
        if go_live_lift:
            principal = request.scope.get("auth_principal")
            rank = (
                effective_rank(principal.role, principal.kind, principal.token_tier)
                if principal is not None else None
            )
            if not go_live.actor_may_go_live(
                principal, admin_rank=int(Tier.ADMIN), rank=rank,
            ):
                return JSONResponse(
                    {"detail": "go_live_admin_only",
                     "message": "Only an admin signed in with a password can turn on battery "
                                "control."},
                    status_code=403,
                )
            readiness = await asyncio.to_thread(_go_live_readiness, _now_utc())
            if not readiness.ready:
                return JSONResponse(
                    {"detail": "go_live_not_ready",
                     "message": "Not ready to control the battery: " + "; ".join(
                         c.detail for c in readiness.blocking()),
                     "go_live": readiness.to_dict()},
                    status_code=409,
                )
        # #339: refuse the whole payload on a false→true arm until floors pass and stap 2
        # is recorded. Shared by POST /api/settings and POST /api/setup/settings.
        if clean.get("control.allow_export_discharge") is True:
            was_armed = bool(settings_cache.get("control.allow_export_discharge", False))
            if not was_armed:
                floor_block = _trading_floor_block_reason()
                if floor_block is not None:
                    return JSONResponse({"detail": floor_block}, status_code=409)
                if _trading_dry_run_reviewed_at(settings_cache) is None:
                    return JSONResponse(
                        {"detail": _ARM_STEP2_BLOCK_DETAIL}, status_code=409,
                    )
        # End of saldering: from 1 Jan 2027 the law no longer offers net metering, so it can't
        # be chosen again (the way back after EMS switched is a fixed feed-in tariff).
        if clean.get("prices.export_price_model") == "net_metering" and not (
            saldering.net_metering_allowed(_now_utc().astimezone(site_tz).date())
        ):
            return JSONResponse(
                {"detail": "saldering_ended",
                 "message": "Saldering stopped on 1 January 2027. Choose dynamic or fixed.",
                 "errors": {"prices.export_price_model": "saldering ended on 2027-01-01"}},
                status_code=422,
            )
        # An explicit tax save is the household's own value: never migrate it at a later boot.
        if "prices.energy_tax_eur_per_kwh" in clean:
            clean[saldering.TAX_MIGRATED_KEY] = True
        # #341 / F-11: an explicit export-model save is the household's confirmation. Kept on
        # the write path so re-reading a stored model (effective_settings) cannot hide the banner.
        if "prices.export_price_model" in clean:
            clean["prices.export_model_confirmed"] = True
        # #263: changing the HA base URL without posting a new token must drop the stored
        # long-lived token — otherwise an operate client can retarget the credential via
        # settings then POST /api/consumers/ha/test-connection with use_stored_token.
        clear_ha_token = False
        if "consumers.ha.url" in clean and "consumers.ha.token" not in clean:
            from ems.settings import normalize_ha_url

            old_ha = str(settings_cache.get("consumers.ha.url") or "").strip()
            new_ha = str(clean.get("consumers.ha.url") or "").strip()
            try:
                old_n = normalize_ha_url(old_ha) if old_ha else ""
            except ValueError:
                old_n = old_ha
            try:
                new_n = normalize_ha_url(new_ha) if new_ha else ""
            except ValueError:
                new_n = new_ha
            if new_n != old_n:
                clear_ha_token = True
        if clear_ha_token:
            # Disable the adapter until the homeowner re-saves URL+token together.
            clean = {**clean, "consumers.ha.enabled": False}
        # Same for the AI endpoint: the stored API key goes out as a Bearer token to
        # explainer.base_url, so pointing it at another server without a new key drops the key
        # (the explainer then falls back to the offline template until a key is saved again).
        clear_explainer_key = explainer_key_must_clear(settings_cache, clean)
        # A legacy explicit nightly switch supersedes a saved program (also on older apps).
        if programs.FULL in clean:
            stored = await settings_store.all()
            now = _now_utc().astimezone(site_tz)
            previous = effective_settings(stored)
            history = previous.get(programs.KEY, {}).get("history", [])
            old = dict(options.snapshot(previous, now.date()), at=now.isoformat())
            patch = dict(clean)
            if clean[programs.FULL] != previous[programs.FULL]:
                patch[programs.KEY] = {"history": [old, *history][:8]}
            try:
                await settings_store.set_many(
                    patch,
                    expected={k: stored.get(k) for k in (programs.KEY, programs.FULL)},
                )
            except SettingsConflict:
                return JSONResponse({"detail": "plan changed"}, status_code=409)
        else:
            await settings_store.set_many(clean)
        if go_live_lift and override_store is not None:
            # Stamp the confirmed go-live; boot requires it (enforce_go_live_stamp).
            await override_store.set_many({go_live.GO_LIVE_STAMP_KEY: _now_utc().isoformat()})
        if clear_ha_token:
            await settings_store.delete("consumers.ha.token")
        if clear_explainer_key:
            await settings_store.delete("explainer.api_key")
        # In-place update ONLY (never clear()+update): the effective set is always the full keyset,
        # so a concurrent threadpool GET never observes a missing key (the KeyError/500 race).
        settings_cache.update(effective_settings(await settings_store.all()))
        if ("ev.tibber_smart_charging" in clean or "ev.advice_enabled" in clean) and (
            not settings_cache.get("ev.tibber_smart_charging")
            or not settings_cache.get("ev.advice_enabled")
        ):
            await app.state.ev_comparison.cancel(override_store)
        if ctx.vehicle:
            ctx.vehicle.configure(refresh_ha=clear_ha_token or any(
                k.startswith("consumers.ha.") for k in clean))
        _apply_control_settings()
        _apply_site_settings()
        _apply_explainer_settings()
        await _apply_battery_power_settings()
        # B-48 / #87: settings can change planner knobs — drop memoized plan/projection so the
        # next poll rebuilds once with the new values (still through the validator).
        control.invalidate_cycle_caches()
        if audit_store is not None and clean:
            # Record WHICH settings changed — keys only, never values (so a token/secret is never
            # written to the audit log). Secret keys are flagged so the entry reads sensibly.
            keys = sorted(clean)
            principal = request.scope.get("auth_principal")
            await audit_store.append(
                datetime.now(UTC).isoformat(), "config_change",
                f"Changed {len(keys)} setting(s): {', '.join(keys)}",
                {"keys": keys, "secrets": sorted(k for k in keys if k in SECRET_KEYS),
                 "actor": getattr(principal, "username", None),
                 **(_remote_via(request) if preferences_only else {}),
                 **({"cleared": ["explainer.api_key"]} if clear_explainer_key else {})},
            )
            if go_live_lift:
                await audit_store.append(
                    datetime.now(UTC).isoformat(), "config_change",
                    "Go live: battery control allowed from the app (applies after restart)",
                    {"keys": sorted(k for k in keys if k in (
                        go_live.WATCH_ONLY_KEY, go_live.OPERATIONAL_KEY)),
                     "actor": getattr(principal, "username", None), "event": "go_live"},
                )
        # Tell the caller if any saved key needs a restart to take effect (connection / operational
        # mode are read at startup) — so the UI never implies operational control is live when it
        # isn't. Mask secrets in the response exactly like GET — never echo a stored token back.
        restart_required = any(
            k in SETTINGS_BY_KEY and SETTINGS_BY_KEY[k].applies == "restart" for k in clean
        )
        if preferences_only:
            return JSONResponse({"values": {
                k: settings_cache[k] for k in clean if k in plan_preferences
            }})
        return JSONResponse(
            {"values": public_values(dict(settings_cache)), "restart_required": restart_required}
        )

    @app.get("/api/control/go-live")
    def get_go_live() -> dict:
        """Readiness checklist for turning battery control on from the app (read-only)."""
        return _go_live_readiness(_now_utc()).to_dict()

    @app.post("/api/settings")
    async def post_settings(request: Request, body: dict | None = None) -> JSONResponse:
        # Auth is enforced centrally by the _enforce_access middleware (writes always gated).
        if settings_store is None:
            return JSONResponse(
                {"detail": "settings store not configured"}, status_code=503
            )
        # Two-role model (S1): below ADMIN only the everyday keys in authz.USER_SETTINGS_KEYS may
        # be written (season switch, vacation, heating ticks, the Car tab). Everything else lives
        # behind Manage and is admin-only — checked on the raw keys, before any validation, so a
        # user or an operate-scoped token learns nothing from validation errors either. Legacy
        # shared-token installs have no principal and keep their single-owner behaviour.
        principal = request.scope.get("auth_principal")
        if principal is not None and isinstance(body, dict) and effective_rank(
            principal.role, principal.kind, principal.token_tier
        ) < int(Tier.ADMIN):
            admin_keys = settings_keys_need_admin(body)
            if {go_live.WATCH_ONLY_KEY, go_live.OPERATIONAL_KEY} & set(admin_keys):
                # Same answer the go-live gate gives, so the Settings page explains it.
                return JSONResponse(
                    {"detail": "go_live_admin_only",
                     "message": "Only an admin signed in with a password can turn on battery "
                                "control."},
                    status_code=403,
                )
            if admin_keys:
                return JSONResponse(
                    {"detail": "admin_only",
                     "message": "Only an admin can change these settings.",
                     "keys": admin_keys},
                    status_code=403,
                )
        # Pass body straight through: validate_settings guards non-dict, so a missing/None body
        # becomes a 422 ("expected a JSON object") rather than a silent 200 no-op.
        # #339: the client can never fake stap 2; only POST /api/trading/dry-run-reviewed writes it.
        if isinstance(body, dict) and _TRADING_DRY_RUN_REVIEWED_KEY in body:
            return JSONResponse(
                {
                    "detail": "invalid settings",
                    "errors": {
                        _TRADING_DRY_RUN_REVIEWED_KEY: (
                            "must be set via POST /api/trading/dry-run-reviewed"
                        ),
                    },
                },
                status_code=422,
            )
        # #337 / F-38: the What-if confirm uses this writer's audit and cache invalidation.
        # Its header restricts that request to WHATIF_ALLOWED_KEYS; normal saves omit it.
        if request.headers.get(WHATIF_APPLY_HEADER) == "1":
            body, errors = prepare_whatif_live_patch(body)
            if errors:
                return JSONResponse(
                    {"detail": "invalid settings", "errors": errors}, status_code=422,
                )
        clean, errors = validate_settings(body, dev_mode=dev_mode)
        if errors:
            # Reject the whole payload if ANY key is invalid — partial saves are confusing.
            return JSONResponse(
                {"detail": "invalid settings", "errors": errors}, status_code=422
            )
        return await _commit_settings_update(clean, request)

    _installation_lock = asyncio.Lock()

    async def _read_installation(addresses):
        from ems.sources.indevolt import IndevoltClusterReader

        reader = getattr(getattr(source, "battery", None), "read_installation", None)
        if reader is None:
            if not addresses:
                raise HTTPException(404, "battery_unavailable")
            reader = IndevoltClusterReader([]).read_installation
        if _installation_lock.locked():
            raise HTTPException(409, "battery_busy")
        async with _installation_lock:
            return await asyncio.to_thread(reader, addresses)

    @app.post("/api/setup/settings")
    async def post_setup_settings(request: Request, body: dict | None = None) -> JSONResponse:
        """Allowlisted settings writes for the onboarding wizard (#291). ADMIN + OPERATE_PATHS."""
        if settings_store is None:
            return JSONResponse(
                {"detail": "settings store not configured"}, status_code=503
            )
        if not isinstance(body, dict):
            return JSONResponse(
                {
                    "detail": "invalid settings",
                    "errors": {"_": "expected a JSON object of setting keys to values"},
                },
                status_code=422,
            )
        if not body:
            return JSONResponse(
                {
                    "detail": "invalid settings",
                    "errors": {"_": "minstens één instelling is vereist"},
                },
                status_code=422,
            )
        allow_errors: dict[str, str] = {}
        for key in body:
            if not setup_settings_key_allowed(key):
                allow_errors[key] = SETUP_FORBIDDEN_KEY_MSG
        if allow_errors:
            return JSONResponse(
                {"detail": "invalid settings", "errors": allow_errors}, status_code=422,
            )
        staged, ip_errors = apply_setup_private_ipv4_rules(body)
        if ip_errors:
            return JSONResponse(
                {"detail": "invalid settings", "errors": ip_errors}, status_code=422,
            )
        clean, errors = validate_settings(staged, dev_mode=dev_mode)
        if errors:
            return JSONResponse(
                {"detail": "invalid settings", "errors": errors}, status_code=422
            )
        extra_key = "battery.indevolt_ips_extra"
        if extra_key in clean:
            # Check the exact ordered set again immediately before storing it.
            # A different IP after preview must never silently join the cluster.
            main = clean.get("battery.indevolt_ip")
            extras = [ip.strip() for ip in clean[extra_key].split(",") if ip.strip()]
            addresses = [main, *extras]
            if request.scope.get("ems_remote"):
                raise HTTPException(403, "local_admin_required")
            if (not main or not extras or len(addresses) > 6
                    or len(set(addresses)) != len(addresses)):
                raise HTTPException(422, "invalid_addresses")
            result = await _read_installation(addresses)
            if not result or result["total_kwh"] is None:
                return JSONResponse({"errors": {extra_key: (
                    "Controleer de hoofdtoren en de extra torens. "
                    "Niet alle torens melden een geldige rol en capaciteit."
                )}}, status_code=422)
        return await _commit_settings_update(clean, request)

    _discover_lock = asyncio.Lock()

    @app.post("/api/setup/discover")
    async def post_setup_discover(request: Request, house: bool = False) -> JSONResponse:
        """Look for supported devices on the home network (onboarding). ADMIN, session only.

        Read-only: HomeWizard ``GET /api`` and Indevolt ``GetData`` on private /24 addresses this
        host derived itself, plus one mDNS question per HomeWizard service type. Writes no
        settings and never touches control state.
        """
        from ems import discovery

        if request.scope.get("ems_remote"):
            return JSONResponse({"detail": "local_admin_required"}, status_code=403)
        if _discover_lock.locked():
            return JSONResponse({"detail": "discovery already running"}, status_code=409)
        async with _discover_lock:
            hints = [
                str(settings_cache.get(k) or "")
                for k in ("battery.indevolt_ip", "meters.p1_ip", "meters.solar_ip", "meters.car_ip")
            ]
            local = await asyncio.to_thread(discovery.local_ipv4_addresses)
            subnets = discovery.candidate_subnets(local, hints)
            if not subnets:
                return JSONResponse({"devices": [], "subnets": [], "duration_ms": 0})
            from ems import mdns

            result = await discovery.discover(
                subnets, browse=mdns.browse, **({"house": True} if house else {})
            )
            _log.info(
                "setup discovery: %d device(s) on %s in %d ms",
                len(result["devices"]), ",".join(subnets), result["duration_ms"],
            )
            return JSONResponse(result)

    @app.get("/api/status", response_model=StatusResponse, response_model_exclude_unset=True)
    def status() -> dict:
        # Coalesced read (shared 30 s window) so the 5–10 s dashboard poll doesn't read the battery
        # cluster on every refresh. Fall back to a direct read only if nothing's cached yet (cold
        # start) — preserving the original "unreadable source surfaces an error" behaviour.
        now = datetime.now(UTC)
        raw = _current_sample(now) or source.read()
        derived = reconstruct(raw)
        reachable = None
        if control is not None:
            try:
                reachable = bool(_battery_reachable(now))
            except Exception:
                reachable = False
        # #178: primary Watching-only cause (mock / yaml / Settings / unarmed / prices / observing)
        # so operators don't treat the badge as "Settings broken". Narrow dry_run_block_reason stays
        # for diagnostics when operational is ON but a floor blocks.
        lc_state = None
        if controller is not None:
            try:
                lc_state = str(controller.lifecycle.state)
            except Exception:
                lc_state = None
        cause, reason = watching_only_primary_reason(
            settings_cache,
            config_dry_run=config_dry_run,
            dry_run=dry_run,
            dev_mode=dev_mode,
            lifecycle_state=lc_state,
            **_arming_watch_kwargs(),
        )
        # #314: display only. Arming stays in build_wiring / ModeController — this never writes
        # control.dry_run or control.operational, and ``starting``/``no`` never claim live writes.
        # A lifecycle left in CONTROLLING can coexist with a failed current price horizon or
        # unknown capability. Only claim JA when the existing safety inputs still allow control.
        safety_ready = False
        if not dry_run and lc_state == "controlling":
            try:
                horizon = control.price_horizon_status if control is not None else None
                cap = control_ctx.capability
                safety_ready = bool(
                    dev_mode == "live"
                    and horizon is not None and horizon.ok
                    and horizon.horizon_end is not None and horizon.horizon_end > now
                    and _prices_kind() == "live"
                    and cap is not None
                    and cap.max_charge_w > 0 and cap.max_discharge_w > 0
                    and _data_quality(now) != "unsafe"
                    and reachable is True
                )
            except Exception:
                safety_ready = False
        writing, writing_state = live_writing_fields(
            dry_run=dry_run, cause=cause, lifecycle_state=lc_state,
            safety_ready=safety_ready,
        )
        return {
            "dry_run": dry_run,
            "dry_run_reason": reason,
            "dry_run_cause": cause,
            "live_writing": writing,
            "live_writing_state": writing_state,
            "dev_mode": dev_mode,
            "soc_pct": raw.soc_pct,
            **control.soc_timing(raw),
            "home_time_zone": str(site_tz),
            "grid_power_w": raw.grid_power_w,
            "solar_power_w": raw.solar_power_w,
            "battery_power_w": raw.battery_power_w,
            "house_load_w": derived.house_load_w,
            "non_ev_load_w": derived.non_ev_load_w,
            "battery_reachable": reachable,
            "prices_kind": _prices_kind(),
        }

    @app.get("/api/audit")
    async def audit_endpoint(
        request: Request, timeline: bool = False,
        limit: int = Query(default=100, ge=1, le=500), category: str | None = None,
    ) -> dict:
        """The audit trail: every plan/battery-mode decision, config change and manual override —
        newest first. Read-only. Empty when no audit store is configured.

        P2 security review: this endpoint is VIEW-tier (reader/user roles legitimately use the
        Manage → Audit view for transparency into decisions/config changes/overrides), but the
        "auth" category — usernames, roles, login successes/failures, lockouts, role changes,
        invites, token mint/revoke — is ADMIN-only. A non-admin explicitly requesting
        `category=auth` gets a 403 rather than an empty/misleading 200; an unfiltered ("all
        categories") request from a non-admin has any "auth" rows stripped before the response is
        built, rather than gating the whole endpoint (see authz.ADMIN_PATHS' docstring for why
        `/api/export/package` — which bundles the FULL audit unfiltered — is gated the other way,
        at the middleware). Legacy/no-identity-system deployments (`auth_store is None`, so
        `scope["auth_principal"]` is never set) are unaffected — there is no role to gate on."""
        principal = request.scope.get("auth_principal")
        is_admin = principal is None or effective_rank(
            principal.role, principal.kind, principal.token_tier) >= int(Tier.ADMIN)
        if category == "auth" and not is_admin:
            return _forbidden_error()
        # The operational cycle applies the battery mode inside its worker thread, then
        # awaits the audit insert back on the event loop. ``control_lock`` is held across
        # that whole window (see ControlService.run_cycle). Taking it here lets a caller
        # that already observes the new mode read the log after that insert has committed
        # (#379).
        async with control._ctx.control_lock:
            entries = await audit_store.recent(limit, category) if audit_store else []
        if not is_admin:
            entries = [e for e in entries if e.get("category") != "auth"]
        if not timeline and not category:
            return {"entries": entries}
        # An unavailable plan must never hide history or imply an action was executed.
        future = None
        if not category:
            try:
                now = datetime.now(UTC)
                future = upcoming(await battery_plan(), await gather_car_plan(ctx, now), now)
            except Exception:
                _log.warning("Activity forecast unavailable", exc_info=True)
        return {"entries": [describe(e) for e in entries], "upcoming": future,
                "time_zone": str(site_tz)}

    @app.get("/api/incidents")
    async def incidents_endpoint() -> dict:
        """Control-health incidents (command failures, cluster mismatches, fallbacks, reverts)
        rolled up from the audit log — the same read `/api/export/package` embeds in the manifest,
        so the System page can show it without downloading the export. Read-only."""
        if audit_store is None:
            return {"incidents": expkg.incident_rollup([])}
        return {"incidents": expkg.incident_rollup(await audit_store.recent(limit=5000))}

    @app.get("/api/ai/validation")
    def ai_validation_latest() -> dict:
        """The latest AI second-opinion (advisory), for the dashboard. null until one has run."""
        return {"latest": validation_box["latest"], "active": _explainer_active()}

    @app.post("/api/ai/validate")
    async def ai_validate_now(request: Request) -> JSONResponse:
        """Run an AI second-opinion on demand (the dashboard's "check now"). Advisory; off → 200
        with latest=null. Auth-gated like other writes (via _enforce_access); never 500s."""
        try:
            result = await _run_validation()
        except Exception:
            _log.debug("on-demand AI validation failed (non-fatal)", exc_info=True)
            result = None
        return JSONResponse({"latest": result, "active": _explainer_active()})

    @app.get("/api/explainer")
    def explainer_status() -> dict:
        """Whether AI explanations/chat are active, for the UI to show state + gate the chat."""
        return {
            "mode": settings_cache.get("explainer.mode", "template"),
            "active": _explainer_active(),
            "language": settings_cache.get("explainer.language", "English"),
        }

    @app.get("/api/intelligence")
    async def intelligence_status_endpoint() -> dict:
        """B-79: runtime-proven capability state of the scenario/ML layer (state + last-eval
        time/result + reason). Never claims a capability the runtime hasn't recorded."""
        return _intelligence_status()

    @app.get("/api/faq")
    def faq_endpoint() -> dict:
        """Grounded, DETERMINISTIC answers to the few questions a homeowner actually asks — built
        from the current decision/readiness/plan, NOT the AI (emotional review #8). Works with AI
        off, so 'Is my battery safe?' always has an answer. Every block is defensive."""
        now = datetime.now(UTC)
        items: list[dict] = []
        try:
            rd = _readiness(now)
            safe = rd.summary
            if dry_run:
                safe += " EMS is read-only here — it can't command the battery."
            items.append({"key": "battery_safe", "question": "Is my battery safe?", "answer": safe})
        except Exception:
            _log.debug("faq: 'is my battery safe?' item failed (non-fatal)", exc_info=True)
        try:
            intent, reason, *_ = _effective_intent(now)
            if intent is not None and reason:
                items.append({"key": "why_mode", "question": "Why is it in this mode?",
                              "answer": reason})
        except Exception:
            _log.debug("faq: 'why this mode?' item failed (non-fatal)", exc_info=True)
        try:
            soc = _current_soc(now)
            if soc is not None:
                need = _night_target_soc(soc)
                items.append({"key": "tonight", "question": "What happens tonight?",
                              "answer": need.reason})
        except Exception:
            _log.debug("faq: 'what happens tonight?' item failed (non-fatal)", exc_info=True)
        try:
            if settings_cache.get("ev.advice_enabled"):
                car = car_by_id(str(settings_cache.get("ev.car_id") or ""))
                subject = f"Your {car.brand} {car.model}" if car is not None else "The car"
                items.append({
                    "key": "why_charge_car",
                    "question": "Why should I charge the car then?",
                    "answer": (
                        "The car card works out the cheapest way to hit each day's scheduled "
                        "minimum by its ready-by time: it buys the cheapest priced slots before "
                        "each deadline, and when solar is forecast in surplus during a slot, that "
                        "slot only costs what the surplus would otherwise have earned feeding in "
                        f"(often far cheaper, sometimes free). {subject}'s SoC is estimated from "
                        "the % you last anchored plus what the car meter has measured charging "
                        "since — driving isn't modeled, so re-anchor after a trip to keep the "
                        "estimate honest."
                    ),
                })
        except Exception:
            _log.debug("faq: 'why charge the car?' item failed (non-fatal)", exc_info=True)
        return {"items": items, "ai_on": _explainer_active()}

    @app.post("/api/chat")
    async def chat_endpoint(request: Request) -> JSONResponse:
        """Ask the assistant about the current decisions/dashboard. Grounded ONLY on a redacted
        snapshot (_chat_context); advisory, never touches control. Off → a friendly nudge to enable
        it. Any failure degrades to a safe message, never a 500."""
        # Auth is enforced centrally by the _enforce_access middleware (writes always gated).
        try:
            data = await request.json()
        except Exception:
            _log.debug("chat: request body parse failed (non-fatal)", exc_info=True)
            data = {}
        question = (data.get("question") or "").strip()[:500] if isinstance(data, dict) else ""
        if not question:
            return JSONResponse({"detail": "empty question"}, status_code=400)
        principal = request.scope.get("auth_principal")
        chat_key = (
            f"user:{principal.user_id}"
            if principal is not None
            else (request.client.host if request.client else "unknown")
        )
        if not _chat_limiter.allow(chat_key):
            return JSONResponse(
                {"detail": "too many chat requests; try again later"}, status_code=429,
            )
        if not _explainer_active():
            return JSONResponse({
                "answer": "AI chat is off. Turn on AI explanations in Settings to use it.",
                "source": "disabled",
            })
        try:
            out = await asyncio.to_thread(explainer_box["ex"].chat, question, _chat_context())
            return JSONResponse({"answer": out.text, "source": out.source})
        except Exception:
            _log.exception("chat failed")
            return JSONResponse(
                {"answer": "Sorry — the assistant isn't available right now.", "source": "error"}
            )

    # --- Extracted per-domain routers (BACKLOG B-25, incremental slice) --------------------------
    # Build the shared context ONCE (all its helper closures are defined above) and include each
    # self-contained domain's APIRouter. `settings_cache` is passed by reference (mutated in place,
    # never rebound) so a router sees a just-saved setting immediately, exactly like the closures.
    # Included BEFORE the /api/{rest} catch-all below so the specific routes match first. AUTH is
    # unchanged: their paths (incl. the writes /api/car/soc + /api/notifications/read) are still
    # gated by _AccessMiddleware via _WRITE_API_PATHS / _read_auth_required — moving a handler into
    # a router does not change its path.
    ctx = AppContext(
        house_observations=control_ctx.sample_cache,
        source=source,
        store=store,
        settings_cache=settings_cache,
        audit_store=audit_store,
        auth_store=auth_store,
        cache_store=cache_store,
        notifier=notifier,
        price_source=price_source,
        solar_forecast=solar_forecast,
        recorder=recorder,
        site_tz=site_tz,
        tz=tz,
        dry_run=dry_run,
        dev_mode=dev_mode,
        replay_setting_keys=_REPLAY_SETTING_KEYS,
        car_charging=_car_charging,
        data_quality=_data_quality,
        sample_cadence_seconds=_sample_cadence_seconds,
        capability_present=lambda: control_ctx.capability is not None,
        ensure_day_finance=_ensure_day_finance,
        solar_forecast_skill=_solar_forecast_skill,
        solar_confidence_advice=_solar_confidence_advice,
        report_for_window=_report_for_window,
        effective_web_token=_effective_web_token,
        audit_auth=_audit_auth,
        is_supervised=_is_supervised,
        restart_pending=_restart_pending,
        decision_reason=_canonical_decision_reason,
        car_projection=_forward_projection,
        car_load=control.load_by,
    )
    async def _application_finance_window(start, end, now_local):
        return await _finance_window(start, end, now_local) if store is not None else []

    async def _application_vs_auto_rolling(days: int, now_local):
        return await _vs_auto_rolling(days, now_local) if store is not None else None

    app.state.application_context = ApplicationContext(
        source=source,
        controller=controller,
        recorder=recorder,
        freshness=freshness,
        settings=settings_cache,
        storage=StorageContext.from_existing(
            history=store,
            settings=settings_store,
            override=override_store,
            audit=audit_store,
            auth=auth_store,
            cache=cache_store,
            control_state=control_state_store,
        ),
        clock=application_clock,
        runtime_state={"dry_run": dry_run, "dev_mode": dev_mode},
        control_state=ctx.__dict__,
        current_plan=_current_plan,
        current_sample=_current_sample,
        validate_plan=_validate_plan_obj,
        policy=lambda s: policy_to_dict(policy_from_settings(s)),
        tariff_warnings=lambda s: [w.to_dict() for w in validate_tariff_policy(
            policy_from_settings(s),
            export_model=str(s.get("prices.export_price_model", "spot_minus_tax")),
        )],
        report_for_window=_report_for_window,
        finance_window=_application_finance_window,
        vs_auto_rolling=_application_vs_auto_rolling,
        savings_snapshot=_savings_snapshot,
        diagnostics_snapshot=_diagnostics_snapshot,
    )
    plan_service = PlanService(app.state.application_context)
    verification_service = VerificationService(app.state.application_context)
    report_service = ReportService(app.state.application_context)
    diagnostics_service = DiagnosticsService(app.state.application_context)
    for build in (build_auth_router, build_users_router, build_car_router, build_digest_router,
                  build_notify_router, build_export_router, build_accuracy_router,
                  build_whatif_router, build_reserve_advice_router, build_push_router,
                  build_remote_router, build_payback_router, build_cycles_router,
                  build_suppliers_router, build_tibber_router, build_backups_router):
        app.include_router(build(ctx))
    # Review V1/V3/V4: shadow optimiser + battery-economics advice. Read-only, never applied.
    app.include_router(build_advisor_planner_router(
        ctx, current_plan=_current_plan, current_soc=_current_soc, load_by=_load_by,
        planner_cfg=control.planner_cfg, adaptive_cfg=control.adaptive_cfg,
        bought_today=control.bought_today_for,
    ))
    # #246 / B-35 slice 1: controller lifecycle + cached CapabilityReport only (no probe-on-GET).
    app.include_router(build_automation_bounds_router(
        ctx, controller=controller, config_dry_run=config_dry_run,
        capability_getter=lambda: control_ctx.capability,
    ))
    # #224 / #263 / #333: appliances insight + start-window advice (read plan/forecast only).
    def _consumer_start_advice_inputs(now: datetime) -> dict[str, Any]:
        p50_map: dict[datetime, float] | None = None
        if solar_forecast is not None:
            try:
                p50_map = {f.start: float(f.p50_w) for f in solar_forecast.slots()}
            except Exception:
                _log.debug("consumers start-advice: forecast slots failed", exc_info=True)
                p50_map = None
        load_map: dict[datetime, float] | None = None
        profile = _load_profile_box.get("profile")
        if profile is not None and price_source is not None:
            try:
                load_map = {
                    s.start: float(profile.expected_w(s.start))
                    for s in price_source.slots()
                }
            except Exception:
                _log.debug("consumers start-advice: load profile map failed", exc_info=True)
                load_map = None
        grid_charge: frozenset[datetime] | None = None
        try:
            pp = _current_plan(now)
            if pp is not None and getattr(pp[2], "slots", None):
                starts = frozenset(
                    s.start for s in pp[2].slots
                    if s.intent is BatteryIntent.GRID_CHARGE_TO_TARGET
                )
                grid_charge = starts if starts else None
        except Exception:
            _log.debug("consumers start-advice: plan read failed", exc_info=True)
        return {
            "p50_w_by_slot": p50_map,
            "load_w_by_slot": load_map,
            "grid_charge_starts": grid_charge,
        }

    from ems.web.routes.house import build_router as build_house_router
    from ems.web.routes.vehicle_link import register as register_vehicle_link

    register_vehicle_link(app, ctx, lambda req: auth_store is None
                          and _effective_web_token() is not None and _authorized(req), audit_store)
    app.include_router(build_house_router(
        settings_cache, settings_store, audit_store, _current_sample,
        control_ctx.sample_cache, consumer_sources, _now_utc,
        read_battery=_read_installation,
        activated=lambda layout: setattr(ctx, "house_layout", layout),
        legacy_pairing=lambda req: auth_store is None and _effective_web_token() is not None
        and _authorized(req),
        legacy_authorized=lambda req: auth_store is None and _authorized(req),
    ))
    app.include_router(build_consumers_router(
        ctx,
        sources=consumer_sources,
        settings_store=settings_store,
        advice_inputs=_consumer_start_advice_inputs,
        now_utc=_now_utc,  # the app clock (wall clock in production; pinned in tests)
    ))
    app.include_router(build_plan_router(ctx, plan_service))
    app.include_router(build_report_router(ctx, report_service))
    app.include_router(build_verification_router(ctx, verification_service))
    app.include_router(build_diagnostics_router(ctx, diagnostics_service))

    # Unknown /api/* paths must return a JSON 404 — NOT fall through to the SPA catch-all
    # below (which would serve index.html with a 200, silently breaking API clients).
    # Registered routes above are matched first; this only catches the rest under /api.
    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
    def api_not_found(rest: str) -> JSONResponse:
        return JSONResponse({"detail": f"/api/{rest} not found"}, status_code=404)

    # Serve the built React/Vite SPA (no runtime CDN). Mounted LAST so /api and /health
    # routes are matched first; html=True serves index.html at "/".
    if static_dir is not None:
        dist = Path(static_dir)
        if (dist / "index.html").exists():
            app.mount("/", AppFiles(directory=dist, html=True), name="spa")

    return app
