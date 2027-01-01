"""The sense loop / recorder (SPEC §5.3 sense step). Each cycle it reads the source,
reconstructs house load (§4), records raw+derived to the store (§4.3), and marks per-signal
freshness (§4.7). Read-only and fail-safe: a bad read never kills the loop."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from ems.domain import RawSample
from ems.freshness import FreshnessTracker
from ems.load_model import assess_reconstruction, sanitize_sample
from ems.retrospect import _floor
from ems.sources.base import Source
from ems.storage.history import HistoryStore

_log = logging.getLogger("ems.recorder")

# Per-signal names tracked for freshness (SPEC §4.7). Meter signals are always registered;
# prices/forecast are registered separately when those sources are wired (issue #79).
SIGNALS = ("grid", "solar", "ev", "battery", "soc")

# Prediction-ledger throttle (design §4.2): append the CURRENT solar forecast to the ledger with
# its true `issued_at` at most once per this interval (in-instance timestamp) — enough to preserve
# real issue-time provenance for nowcast lead-times without letting a 5-min sense cadence bloat it.
_LEDGER_MIN_INTERVAL = timedelta(minutes=30)


def _utcnow() -> datetime:
    return datetime.now(UTC)


class Recorder:
    def __init__(
        self,
        source: Source,
        store: HistoryStore,
        freshness: FreshnessTracker,
        cycle_seconds: float = 300.0,
        clock: Callable[[], datetime] = _utcnow,
        price_source=None,  # optional .slots() provider; persisted for finance (spec 2026-07-03)
        solar_forecast=None,  # optional .slots() provider; persisted for forecast-error analysis
        carbon_source=None,  # optional CarbonSource (F3); persisted for Insights CO2 reporting —
        # read-only, never feeds the planner (CLAUDE.md: reporting, not carbon-aware control).
    ) -> None:
        self.source = source
        self.store = store
        self.freshness = freshness
        self.cycle_seconds = cycle_seconds
        self._clock = clock
        self.price_source = price_source
        self.solar_forecast = solar_forecast
        self.carbon_source = carbon_source
        # Settable by create_app (not a constructor param — the plan snapshot closure needs the
        # web layer's live settings/strategy/plan machinery, which doesn't exist until the app is
        # built). None means plan/target history logging is off. See `_persist_plan`.
        self.plan_provider: Callable[[datetime], dict | None] | None = None
        # Health, surfaced on /api/diagnostics so a 24/7 operator can SEE a stuck recorder (full
        # disk, DB lock, permanently failing device) instead of only inferring it from stale data.
        self.last_success_at: datetime | None = None
        self.last_error: str | None = None
        self.consecutive_failures = 0
        # Last reading with the signals that really answered, for the read-only device overview.
        self.latest: tuple[RawSample, datetime, frozenset[str]] | None = None
        # Counts readings clamped by the plausibility guard (defense-in-depth against a future
        # sensor/comms glitch) — surfaced on /api/diagnostics so an operator can SEE it happening.
        self.clamped_samples = 0
        self.invalid_reconstructions = 0
        self.last_reconstruction_flags: tuple[str, ...] = ()
        # In-instance throttle for the prediction-ledger nowcast append (see _LEDGER_MIN_INTERVAL).
        self._last_ledger_write_at: datetime | None = None
        # The forecast as last written: {target_start: (p10, p50, p90)}. Not persisted; after a
        # restart the provider's own issue time makes the repeat a no-op (INSERT OR IGNORE).
        self._last_ledger_forecast: dict[str, tuple[float, float, float]] = {}

    def health(self) -> dict:
        return {
            "last_success_at": self.last_success_at.isoformat() if self.last_success_at else None,
            "consecutive_failures": self.consecutive_failures,
            "last_error": self.last_error,
            "clamped_samples": self.clamped_samples,
            "invalid_reconstructions": self.invalid_reconstructions,
            "last_reconstruction_flags": list(self.last_reconstruction_flags),
        }

    async def sense_once(self, now: datetime) -> None:
        # Offload the source read to a thread: live sources (HomeWizard/Tibber/Indevolt) do
        # blocking network I/O and must not stall the event loop (SPEC §5.3).
        # A source may implement read_sample() -> (RawSample, fresh signals) to report partial
        # availability; otherwise read() is treated as all-fresh (e.g. the deterministic mock).
        read_sample = getattr(self.source, "read_sample", None)
        if read_sample is not None:
            raw, fresh = await asyncio.to_thread(read_sample)
        else:
            raw = await asyncio.to_thread(self.source.read)
            fresh = set(SIGNALS)
        raw, clamped = sanitize_sample(raw)
        if clamped:
            self.clamped_samples += 1
            if self.clamped_samples == 1 or self.clamped_samples % 12 == 0:
                _log.warning("implausible reading clamped (%d so far): %s",
                             self.clamped_samples, ", ".join(clamped))
        self.latest = (raw, now, frozenset(fresh))
        assessment = assess_reconstruction(raw)
        derived = assessment.derived
        self.last_reconstruction_flags = assessment.flags
        if not assessment.valid_for_learning:
            self.invalid_reconstructions += 1
            if self.invalid_reconstructions == 1 or self.invalid_reconstructions % 12 == 0:
                _log.warning(
                    "reconstructed load quarantined from learning (%d so far): %s",
                    self.invalid_reconstructions, ", ".join(assessment.flags),
                )
        # Combined history rows require complete power measurements (NOT NULL).
        # Leave a gap instead of recording the display's held values or a fake zero.
        # Independent registers, prices, forecasts and freshness still advance below.
        roles = getattr(self.source, "roles", None)
        if roles is None or not roles.config.leading or roles.required_signals() <= fresh:
            await self.store.record(now.isoformat(), raw, derived)
        else:
            self.last_reconstruction_flags = (*assessment.flags, "missing_role")
            if assessment.valid_for_learning:
                self.invalid_reconstructions += 1
        for sig in fresh:
            self.freshness.mark(sig, now)
        await self._persist_prices()
        await self._persist_forecast(now)
        await self._persist_plan(now)
        await self._persist_gas(now, raw)
        await self._persist_meter_counters(now, raw)
        await self._persist_carbon(now)

    async def _persist_prices(self) -> None:
        """Upsert the current price curve so PAST slots keep the price that was active then —
        the live feed only carries today/tomorrow (finance + best-price history, spec 2026-07-03).
        Best-effort: prices come from the source's cache, but a failure (feed down, DB busy) must
        never kill the sense cycle; the gap just lowers that day's price_coverage.

        #118: fixed-tariff backup slots are display-only — never upsert into ``price_slots`` and
        never stamp ``prices`` fresh (would look like a live Tibber fetch).
        """
        if self.price_source is None:
            return
        try:
            slots = await asyncio.to_thread(self.price_source.slots)
            serving_backup = bool(getattr(self.price_source, "serving_fixed_backup", False))
            if serving_backup or any(getattr(p, "origin", "live") == "fixed_backup" for p in slots):
                return
            await self.store.upsert_price_slots(
                [(p.start.astimezone(UTC).isoformat(), float(p.eur_per_kwh))
                 + ((p.market_eur_per_kwh, getattr(p, "tax_eur_per_kwh", None))
                    if getattr(p, "market_eur_per_kwh", None) is not None else ())
                 for p in slots])
            # Stamp prices freshness from the source's real fetch time when available so a
            # days-old last-good Tibber cache ages into STALE (issue #79); mock marks "now".
            fetched = getattr(self.price_source, "fetched_at", None)
            stamp = fetched if isinstance(fetched, datetime) else self._clock()
            if slots or fetched is not None:
                self.freshness.mark("prices", stamp)
        except Exception as exc:
            _log.warning("price persist failed (non-fatal): %s: %s", type(exc).__name__, exc)

    async def _persist_forecast(self, now: datetime) -> None:
        """Append the current solar forecast to the exact-provenance prediction ledger (design
        §4.2) as a canonical=0 nowcast, but only when it CHANGED since the last write: repeating an
        unchanged forecast every 30 minutes used to fill most of the database. `issued_at` is the
        provider's fetch time when that is newer than the last write, else `now`. Each write is
        the whole forecast, because readers compare complete issues. Still throttled to
        `_LEDGER_MIN_INTERVAL`. Best-effort: a forecast-source or store failure must never kill
        the sense cycle.

        RETIRED (reconciliation iteration, design §3.3): this used to ALSO upsert the legacy
        date-keyed `forecast_snapshots` table every cycle. Every solar-accuracy reader now scores
        the ledger's canonical rows exclusively (see `ems.analysis.forecast_error`), so that write
        is gone — `forecast_snapshots` is retained ONLY as a read-only historic/migration-source
        table (`ems.storage.history.HistoryStore.upsert_forecast_snapshot`/`forecasts_between` are
        deprecated, not deleted) and is no longer written by anything."""
        if self.solar_forecast is None:
            return
        try:
            slots = await asyncio.to_thread(self.solar_forecast.slots)
            # Freshness uses the provider's issue time (Solcast cache / fallback), NOT "now" —
            # otherwise a days-old `_serve_cache` hit looks live (issue #79 Klaar-als #3).
            issued = getattr(self.solar_forecast, "issued_at", None)
            if not isinstance(issued, datetime):
                issued = getattr(self.solar_forecast, "_last_fetch_at", None)
            stamp = issued if isinstance(issued, datetime) else now
            if slots or isinstance(issued, datetime):
                self.freshness.mark("forecast", stamp)
            if (self._last_ledger_write_at is not None
                    and (now - self._last_ledger_write_at) < _LEDGER_MIN_INTERVAL):
                return
            forecast = {
                s.start.astimezone(UTC).isoformat():
                    (float(s.p10_w), float(s.p50_w), float(s.p90_w))
                for s in slots
            }
            # Slots that passed drop out of the horizon; that alone is not a new forecast.
            if all(self._last_ledger_forecast.get(k) == v for k, v in forecast.items()):
                return
            at = now
            if isinstance(issued, datetime) and issued <= now and (
                    self._last_ledger_write_at is None or issued > self._last_ledger_write_at):
                at = issued
            issued_at = at.astimezone(UTC).isoformat()
            source = type(self.solar_forecast).__name__
            await self.store.ledger_append([
                (issued_at, "solar", start, *watts, source, None, None, 0)
                for start, watts in forecast.items()
            ])
            self._last_ledger_write_at = now
            self._last_ledger_forecast = forecast
        except Exception as exc:
            _log.warning("forecast persist failed (non-fatal): %s: %s", type(exc).__name__, exc)

    async def _persist_gas(self, now: datetime, raw: RawSample) -> None:
        """Record this cycle's cumulative gas meter reading (B-02: gas folds into the CO2
        footprint), when the sample carries one — a household with no paired gas meter reports
        None and nothing is written. Best-effort: a store failure must never kill the cycle."""
        if raw.total_gas_m3 is None:
            return
        try:
            await self.store.record_gas(now.astimezone(UTC).isoformat(), float(raw.total_gas_m3))
        except Exception as exc:
            _log.warning("gas persist failed (non-fatal): %s: %s", type(exc).__name__, exc)

    async def _persist_meter_counters(self, now: datetime, raw: RawSample) -> None:
        """Record the meters' cumulative kWh registers read this cycle (exact daily totals,
        `ems.meter_counters`). Best-effort: a store failure must never kill the cycle — the
        rollup then bridges the gap or falls back to the power-based estimate."""
        counters = getattr(raw, "meter_counters", ())
        if not counters:
            return
        try:
            await self.store.record_meter_counters(now.astimezone(UTC).isoformat(), counters)
        except Exception as exc:
            _log.warning("meter counter persist failed (non-fatal): %s: %s",
                         type(exc).__name__, exc)

    async def _persist_carbon(self, now: datetime) -> None:
        """Roadmap F3: upsert the current grid CO2 intensity into the CURRENT 15-min slot (floor
        of `now`), mirroring `_persist_prices`. Read-only reporting signal — never feeds the
        planner. Best-effort: a missing source, a None reading (fetch failed with no last-good
        yet), or a store failure must never kill the sense cycle."""
        if self.carbon_source is None:
            return
        try:
            value = await self.carbon_source.current_intensity()
            if value is not None:
                slot = _floor(now.astimezone(UTC))
                await self.store.upsert_carbon([(slot.isoformat(), float(value))])
        except Exception as exc:
            _log.warning("carbon persist failed (non-fatal): %s: %s", type(exc).__name__, exc)

    async def _persist_plan(self, now: datetime) -> None:
        """Snapshot the planner's current target/strategy/intent (observability-data) so a
        reviewer can later compare `target_soc` against the achieved `soc_pct` in raw_samples.
        `plan_provider` (wired by create_app) does synchronous, non-trivial work (rebuilds the
        plan) — offload to a thread like the other source reads. Best-effort: a provider failure
        (or one returning None, e.g. no plan yet) must never kill the sense cycle."""
        if self.plan_provider is None:
            return
        try:
            snap = await asyncio.to_thread(self.plan_provider, now)
            if snap:
                await self.store.record_plan(now.astimezone(UTC).isoformat(), snap)
        except Exception as exc:
            _log.warning("plan persist failed (non-fatal): %s: %s", type(exc).__name__, exc)

    async def record_now(self) -> None:
        await self.sense_once(self._clock())
        self.last_success_at = self._clock()
        self.consecutive_failures = 0
        self.last_error = None
        try:
            from ems.runtime.heartbeat import touch_recorder
            touch_recorder()
        except Exception:
            pass

    async def run(self, stop: asyncio.Event) -> None:
        """Periodic loop: wait `cycle_seconds` (or until `stop`), then record. The startup
        sample is taken separately (see the app lifespan) so readiness is deterministic."""
        while True:
            try:
                await asyncio.wait_for(stop.wait(), timeout=self.cycle_seconds)
                return  # stop requested
            except TimeoutError:
                pass  # cycle elapsed
            try:
                await self.record_now()
            except Exception as exc:
                # Fail-safe: a transient source/store error must not kill the recorder. The
                # affected signal ages into STALE (SPEC §4.6/§4.7) and we retry next cycle.
                await self._note_cycle_failure(exc)

    async def _note_cycle_failure(self, exc: Exception) -> None:
        """Record a failed sense cycle: TRACK it so a persistent problem (full disk, dead DB
        connection) is visible on /api/diagnostics, log it (throttled: first failure + every 12th,
        ~hourly), and run the store watchdog.

        Watchdog (B-49): a long-lived store connection that dies otherwise NEVER recovers — every
        best-effort persist then fails silently for hours. At 3 consecutive failures we force the
        store to discard + reopen its shared connection (belt-and-suspenders with the store's own
        per-call self-heal; harmless if the connection is actually fine). `reset_connection` is
        looked up defensively so a stub store without it (some tests) is simply skipped."""
        self.consecutive_failures += 1
        self.last_error = f"{type(exc).__name__}: {exc}"
        if self.consecutive_failures == 1 or self.consecutive_failures % 12 == 0:
            _log.warning("recorder cycle failed (%d in a row): %s",
                         self.consecutive_failures, self.last_error)
        if self.consecutive_failures == 3:
            reset = getattr(self.store, "reset_connection", None)
            if reset is not None:
                try:
                    await reset()
                    _log.error("recorder: %d consecutive failures — forced store connection reset",
                               self.consecutive_failures)
                except Exception:
                    _log.exception("recorder: forced store connection reset failed (fail-safe)")
