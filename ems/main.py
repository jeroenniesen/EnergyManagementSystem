"""Entrypoint: build the app from config + a source, run uvicorn."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
from zoneinfo import ZoneInfo

import uvicorn

from ems.config import load_config
from ems.connection import (
    build_carbon_source,
    build_wiring,
    effective_connection,
    enforce_go_live_stamp,
    live_control_capable,
    resolve_force_dry_run,
    watch_only_block_reason,
)
from ems.control.mode_controller import ModeController
from ems.control.service import apply_control_settings
from ems.freshness import FreshnessTracker
from ems.http_client import HttpRuntime
from ems.lifecycle import Lifecycle
from ems.logging_setup import configure_logging
from ems.sense import SIGNALS, Recorder
from ems.settings import effective_settings
from ems.storage.audit import AuditStore
from ems.storage.auth import AuthStore
from ems.storage.cache import CacheStore
from ems.storage.control_state import ControlStateStore
from ems.storage.history import HistoryStore
from ems.storage.restore import apply_pending as apply_pending_restore
from ems.storage.settings import SettingsStore
from ems.supervisor.protocol import Channel, claim
from ems.web.api import create_app
from ems.web_bind import (
    boot_onboarding_posture,
    log_bind_choice,
    normalize_shared_token,
    resolve_bind_host,
)

_REPO_ROOT = Path(__file__).parent.parent
# Built SPA (ems/web/static/dist) — present after `npm run build`; absent in pure-API dev.
_STATIC_DIR = Path(__file__).parent / "web" / "static" / "dist"

# Route logs to a size-rotated file (24/7 install) at import, so it applies whether the process is
# launched via main() or `uvicorn ems.main:app`. No-op unless EMS_LOG_FILE is set.
configure_logging()


def build_app(*, _startup: bool = False):
    config_path = os.environ.get("EMS_CONFIG_PATH") or "config.yaml"
    cfg = load_config(config_path)
    # Anchor a relative db_path to the repo root so it doesn't depend on the process CWD.
    db_path = Path(cfg.db_path)
    if not db_path.is_absolute():
        db_path = _REPO_ROOT / db_path
    db_path.parent.mkdir(parents=True, exist_ok=True)
    # Claim before pending restores, migrations, constructors or any device access.
    # This descriptor stays open for the entire process, including graceful shutdown.
    if _startup:
        global _owner_fd
        _owner_fd = claim(db_path)
    # A backup the owner chose to restore, before anything opens the database.
    apply_pending_restore(str(db_path))
    store = HistoryStore(str(db_path))
    settings_store = SettingsStore(str(db_path))
    override_store = SettingsStore(str(db_path), table="runtime_state")
    audit_store = AuditStore(str(db_path))
    auth_store = AuthStore(str(db_path), access_token_idle_days=cfg.access_token_idle_days)
    cache_store = CacheStore(str(db_path))
    cache_store.init()  # ensure the table exists before sources warm-start from it below
    freshness = FreshnessTracker()
    freshness.register(*SIGNALS)
    tz = ZoneInfo(cfg.timezone)
    # Connection + run-mode come from the settings store (UI), seeded from config.yaml + env on
    # first boot. dry_run stays True unless config.yaml does not lock this host (no dev.mode
    # mock/replay, no explicit control.dry_run: true), Settings control.dry_run is OFF, AND
    # control.operational is on with a live Indevolt + live prices. A yaml lock always wins over
    # Settings (#136); missing Settings value ⇒ watch-only (#171 fail-safe). Lifting the Settings
    # floors is gated server-side (admin session + readiness — ems/control/go_live.py).
    eff = effective_connection(str(db_path), cfg)
    # Go-live stamp (ems/control/go_live.py): Watch only OFF that never passed the go-live
    # checklist (e.g. set while config.yaml still locked the host) is reset to ON here, before
    # wiring — the toggle-time gate alone would miss it once the yaml lock is removed.
    from datetime import UTC, datetime
    go_live_boot = enforce_go_live_stamp(
        str(db_path), cfg, now_iso=datetime.now(UTC).isoformat(),
    )
    if go_live_boot == "revert":
        eff = effective_connection(str(db_path), cfg)
    force_dry_run = resolve_force_dry_run(eff, config_dry_run=cfg.dry_run)
    if go_live_boot == "error":
        force_dry_run = True  # could not verify the stamp → fail safe for this boot
    # Settings floor alone (ignore yaml) — frozen for status copy when Settings change pre-restart.
    boot_settings_dry_run = resolve_force_dry_run(eff, config_dry_run=False)
    # Shared sync httpx client for all outbound LAN/cloud I/O (Phase 1). Passed into wiring and
    # create_app; lifespan installs it as the process default and closes it on teardown.
    http_runtime = HttpRuntime()
    source, price_source, solar_forecast, battery_endpoint, controller_driver, dev_mode, dry_run = (
        build_wiring(
            eff, tz, cache_store=cache_store,
            force_dry_run=force_dry_run, config_dry_run=cfg.dry_run,
            http=http_runtime,
        )
    )
    # Device roles (SPEC "Device roles"): calculated next to the current route on every read, and
    # only leading after a proven week and an administrator's choice.
    from ems import roles
    roles.attach(source, str(db_path))
    # Narrow reason for diagnostics (operational ON but a floor blocks). Broad primary cause for
    # the Watching-only badge is computed live in /api/status (#178). Disk peek + restart_pending
    # refine this further inside create_app so a fixed-but-unreloaded yaml is not mislabeled.
    dry_run_block_reason = watch_only_block_reason(
        eff, config_dry_run=cfg.dry_run, boot_settings_dry_run=boot_settings_dry_run,
    )
    # Register prices/forecast only when wired (issue #79) — avoids a permanent "missing" that
    # would force data_quality=degraded on a prices-less test harness.
    if price_source is not None:
        freshness.register("prices")
    if solar_forecast is not None:
        freshness.register("forecast")
    # Roadmap F3 (Insights reporting only — never touches control): static flat factor by default,
    # or the live ElectricityMaps signal when configured with a key. See build_carbon_source.
    carbon_source = build_carbon_source(eff, http=http_runtime)
    # #225 / epic #222: appliance adapters (SmartThings when enabled+PAT; mock in mock/replay).
    from ems.consumers.factory import build_consumer_sources
    consumer_sources = build_consumer_sources(
        eff, http=http_runtime, dev_mode=dev_mode,
    )
    recorder = Recorder(source, store, freshness, cycle_seconds=cfg.cycle_seconds,
                        price_source=price_source, solar_forecast=solar_forecast,
                        carbon_source=carbon_source)
    # Startup grace (observe-before-act) is 120s by default; EMS_STARTUP_GRACE_SECONDS lets a
    # debug/test run reach CONTROLLING quickly without waiting two minutes.
    _grace = float(os.environ.get("EMS_STARTUP_GRACE_SECONDS") or 120)
    lifecycle = Lifecycle(dry_run=dry_run, startup_grace_seconds=_grace)
    # Persist the controller's safety counters/dwell/last-action across restarts (SPEC §13.3) so a
    # reboot doesn't reset the daily switch cap or min-dwell, then reload them.
    control_state_store = ControlStateStore(str(db_path))
    control_state_store.init()
    # Wire the site tz so the daily switch-cap day-boundary rolls at LOCAL midnight, not UTC.
    controller = ModeController(controller_driver, lifecycle, dry_run=dry_run, tz=tz,
                                on_state_change=control_state_store.save)
    controller.restore_state(control_state_store.load())
    apply_control_settings(
        controller,
        effective_settings(asyncio.run(settings_store.all())),
    )
    app = create_app(
        source,
        dry_run=dry_run,
        dry_run_block_reason=dry_run_block_reason,
        config_dry_run=bool(cfg.dry_run),
        boot_settings_dry_run=boot_settings_dry_run,
        config_path=config_path,
        dev_mode=dev_mode,
        tz=tz,
        store=store,
        freshness=freshness,
        recorder=recorder,
        price_source=price_source,
        solar_forecast=solar_forecast,
        battery=battery_endpoint,
        controller=controller,
        control_state_store=control_state_store,
        settings_store=settings_store,
        override_store=override_store,
        audit_store=audit_store,
        auth_store=auth_store,
        cache_store=cache_store,
        control_cycle_seconds=cfg.control_cycle_seconds,
        history_retention_days=cfg.retention_days,
        history_backup_keep=cfg.backup_keep,
        web_auth_token=normalize_shared_token(
            (os.environ.get("EMS_WEB_TOKEN") or "").strip()
            or (cfg.web_auth_token or "").strip()
            or None
        ),
        static_dir=_STATIC_DIR,
        http_runtime=http_runtime,
        consumer_sources=consumer_sources,
        # #501 remote access via the EMS relay: loopback listener + keys/binaries next to the DB.
        # Off until an admin enrols and switches it on; EMS_REMOTE_PORT=off removes it entirely.
        remote_port=_remote_port(),
        remote_data_dir=str(db_path.parent),
        # In-app go-live: this boot watches live meters + Indevolt + live Tibber (#126 wiring).
        live_watch_capable=bool(dev_mode == "live" and live_control_capable(eff)),
        go_live_boot_action=go_live_boot,
    )
    if _startup:
        app.state.supervisor = Channel()
    return app, cfg


def _remote_port() -> int | None:
    raw = (os.environ.get("EMS_REMOTE_PORT") or "8081").strip().lower()
    if raw in ("off", "0", "none", ""):
        return None
    try:
        port = int(raw)
    except ValueError:
        return None
    return port if 0 < port < 65536 else None


app, _cfg = build_app(_startup=True)


def main() -> None:
    # Reuse the already-built config; don't rebuild the app (which would make a 2nd store/recorder).
    db_path = Path(_cfg.db_path)
    if not db_path.is_absolute():
        db_path = _REPO_ROOT / db_path
    env_token = os.environ.get("EMS_WEB_TOKEN") or None
    yaml_token = (_cfg.web_auth_token or "").strip() or None
    users_exist, token_configured = boot_onboarding_posture(
        str(db_path), env_token, yaml_token,
    )
    host = resolve_bind_host(
        configured=_cfg.web_bind,
        users_exist=users_exist,
        shared_token_configured=token_configured,
    )
    log_bind_choice(
        host,
        users_exist=users_exist,
        shared_token_configured=token_configured,
        configured=_cfg.web_bind,
    )
    uvicorn.run(
        app,
        host=host,
        port=_cfg.web_port,
        access_log=False,
        proxy_headers=False,
    )


if __name__ == "__main__":
    main()
