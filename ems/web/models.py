"""Typed (but forwards-compatible) response contracts for the application API.

The services intentionally continue to return dictionaries.  These models provide a
stable validation/documentation boundary while allowing additive fields from newer
planner and diagnostic versions.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, with_config
from typing_extensions import TypedDict


class APIResponseModel(BaseModel):
    model_config = ConfigDict(
        extra="allow", populate_by_name=True, strict=True, allow_inf_nan=False
    )


Intent = Literal[
    "allow_self_consumption",
    "grid_charge_to_target",
    "hold_reserve",
    "discharge_for_load",
    "export_for_profit",
]
Period = Literal["day", "week", "month", "year"]
CheckStatus = Literal["ok", "warn", "fail"]


class ValidationFinding(APIResponseModel):
    severity: Literal["warn", "unsafe"] | None = None
    code: str | None = None
    message: str | None = None


class PlanValidation(APIResponseModel):
    status: Literal["valid", "warn", "unsafe"] | None = None
    ok: bool | None = None
    findings: list[ValidationFinding] | None = None


class PlanSlot(APIResponseModel):
    start: str | None = None
    end: str | None = None
    intent: Intent | None = None
    reason: str | None = None
    target_soc: float | None = None
    target_kwh: float | None = None
    power_w: float | None = None
    floor_soc: float | None = None
    deadline: str | None = None


class PlannedOutcome(APIResponseModel):
    intent: Intent | None = None
    target_soc: float | None = None
    deadline: str | None = None
    reason: str | None = None


class ActualOutcome(APIResponseModel):
    soc_pct: float | None = None
    battery_power_w: float | None = None
    grid_power_w: float | None = None
    observed_at: str | None = None


class VerificationResponse(APIResponseModel):
    status: (
        Literal[
            "no_plan",
            "awaiting_measurement",
            "observed",
            "unexpected_discharge",
            "unexpected_charge",
        ]
        | None
    ) = None
    planned: PlannedOutcome | None = None
    actual: ActualOutcome | None = None
    checked_at: str | None = None


class FlowSummary(APIResponseModel):
    date: str | None = None
    has_data: bool | None = None
    partial: bool | None = None
    solar_to_home: float | None = None
    solar_to_car: float | None = None
    solar_to_battery: float | None = None
    solar_to_grid: float | None = None
    grid_to_home: float | None = None
    grid_to_car: float | None = None
    grid_to_battery: float | None = None
    battery_to_home: float | None = None
    battery_to_car: float | None = None
    battery_to_grid: float | None = None
    grid_import_kwh: float | None = None
    grid_export_kwh: float | None = None
    battery_charge_kwh: float | None = None
    battery_discharge_kwh: float | None = None
    home_kwh: float | None = None
    car_kwh: float | None = None
    solar_kwh: float | None = None
    self_sufficiency_pct: float | None = None
    solar_self_consumption_pct: float | None = None
    car_guard_leak_kwh: float | None = None


class ReportScore(APIResponseModel):
    key: str | None = None
    label: str | None = None
    value: float | None = None
    raw: float | None = None
    unit: str | None = None
    explanation: str | None = None


class ReportSeriesPoint(APIResponseModel):
    start: str | None = None
    grid_import_kwh: float | None = None
    grid_export_kwh: float | None = None
    house_kwh: float | None = None
    car_kwh: float | None = None
    solar_kwh: float | None = None
    samples: int | None = None
    # F-48 / #342: week/month buckets are local days.
    provisional: bool | None = None


class GasSummary(APIResponseModel):
    m3: float | None = None
    kwh_eq: float | None = None
    eur: float | None = None
    co2_kg: float | None = None
    daily_m3: float | None = None
    annualized_eur: float | None = None


class ConsumerCost(APIResponseModel):
    key: Literal["car", "base", "house"] | None = None
    kwh: float | None = None
    eur: float | None = None


class ExpensiveMoment(APIResponseModel):
    source: Literal["car", "house"] | None = None
    start: str | None = None
    end: str | None = None
    kwh: float | None = None
    eur: float | None = None
    eur_per_kwh: float | None = None
    alt_start: str | None = None
    alt_eur: float | None = None
    alt_eur_per_kwh: float | None = None
    delta_eur: float | None = None


class CostTip(APIResponseModel):
    id: str | None = None
    year_eur: float | None = None
    base_load_w: float | None = None
    per_10w_year_eur: float | None = None


class CostInsights(APIResponseModel):
    """Insights redesign (2026-12-13): what the household's use cost, per consumer."""
    has_prices: bool | None = None
    price_coverage: float | None = None
    used_kwh: float | None = None
    used_eur: float | None = None
    eur_per_kwh: float | None = None
    base_load_w: float | None = None
    by_consumer: list[ConsumerCost] | None = None
    expensive_moments: list[ExpensiveMoment] | None = None
    tips: list[CostTip] | None = None


class EconomicSnapshotModel(APIResponseModel):
    import_price_eur_per_kwh: float | None = None
    export_price_eur_per_kwh: float | None = None
    round_trip_efficiency: float | None = None
    degradation_eur_per_kwh: float | None = None
    risk_margin_eur_per_kwh: float | None = None
    export_model: str | None = None
    energy_tax_eur_per_kwh: float | None = None
    fixed_feed_in_eur_per_kwh: float | None = None
    raw_price_eur_per_kwh: float | None = None
    import_fee_eur_per_kwh: float | None = None
    export_fee_eur_per_kwh: float | None = None


class TariffPolicyModel(APIResponseModel):
    price_includes_all_fees: bool | None = None
    import_fee_eur_per_kwh: float | None = None
    export_fee_eur_per_kwh: float | None = None
    basis: str | None = None


class TariffWarning(APIResponseModel):
    code: str | None = None
    severity: Literal["info", "warning"] | None = None
    message: str | None = None


class BuyPoolCheapestSlot(APIResponseModel):
    start: str | None = None
    eur_per_kwh: float | None = None


class BuyPoolNextChance(APIResponseModel):
    start: str | None = None


class BuyPoolModel(APIResponseModel):
    state: Literal["empty", "open", "not_needed", "cap"] | None = None
    max_buy_eur_per_kwh: float | None = None
    cheapest_slot: BuyPoolCheapestSlot | None = None
    shortfall_kwh: float | None = None
    next_chance: BuyPoolNextChance | None = None
    pool_size: int | None = None


class PlanResponse(APIResponseModel):
    created_at: str | None = None
    strategy: Literal["summer", "winter"] | None = None
    target_soc: float | None = None
    deadline: str | None = None
    current_intent: Intent | None = None
    current_reason: str | None = None
    slots: list[PlanSlot] | None = None
    validation: PlanValidation | None = None
    tariff_policy: TariffPolicyModel | None = None
    tariff_warnings: list[TariffWarning] | None = None
    buy_pool: BuyPoolModel | None = None


class ReportResponse(APIResponseModel):
    week_dates: list[str] | None = None
    period: Period | None = None
    window_start: str | None = None
    window_end: str | None = None
    label: str | None = None
    partial: bool | None = None
    flows: FlowSummary | None = None
    scores: list[ReportScore] | None = None
    series: list[ReportSeriesPoint] | None = None
    # F-48 / #342: the single local day when period=day.
    provisional: bool | None = None
    gas: GasSummary | None = None
    tariff_policy: TariffPolicyModel | None = None
    tariff_warnings: list[TariffWarning] | None = None
    economic_snapshot: EconomicSnapshotModel | None = None
    costs: CostInsights | None = None


class FinanceDay(APIResponseModel):
    import_cost_eur: float | None = None
    export_credit_eur: float | None = None
    tax_refund_eur: float | None = None
    day: str | None = None
    has_data: bool | None = None
    price_coverage: float | None = None
    sample_coverage: float | None = None
    grid_cost_eur: float | None = None
    battery_cost_eur: float | None = None
    baseline_cost_eur: float | None = None
    saved_eur: float | None = None
    grid_import_kwh: float | None = None
    grid_export_kwh: float | None = None
    battery_charge_kwh: float | None = None
    battery_discharge_kwh: float | None = None
    calc_v: int | None = None
    # F-48 / #342: no settled rollup yet, or sample coverage below 95%.
    provisional: bool | None = None


class FinanceTotals(APIResponseModel):
    grid_cost_eur: float | None = None
    battery_cost_eur: float | None = None
    saved_eur: float | None = None
    grid_import_kwh: float | None = None
    grid_export_kwh: float | None = None
    days_with_prices: int | None = None
    days_with_data: int | None = None


class SavingsOutlook(APIResponseModel):
    days_used: int
    days_total: int
    projection_eur: float | None


class FinanceResponse(APIResponseModel):
    week_check: dict[str, float | int | str | None] | None = None
    outlook: SavingsOutlook | None = None
    period: Period | None = None
    label: str | None = None
    window_start: str | None = None
    window_end: str | None = None
    partial: bool | None = None
    days: list[FinanceDay] | None = None
    totals: FinanceTotals | None = None


class SavingsResponse(APIResponseModel):
    today_eur: float | None = None
    tariff_warnings: list[TariffWarning] | None = None
    economic_snapshot: EconomicSnapshotModel | None = None


@with_config(ConfigDict(extra="allow", strict=True))
class DiagnosticCheck(TypedDict, total=False):
    key: str
    label: str
    status: CheckStatus
    detail: str


class Readiness(APIResponseModel):
    alive: bool | None = None
    dashboard_ready: bool | None = None
    sensing_ready: bool | None = None
    planning_ready: bool | None = None
    control_ready: bool | None = None
    summary: str | None = None


class RecorderHealth(APIResponseModel):
    last_success_at: str | None = None
    consecutive_failures: int | None = None
    last_error: str | None = None
    clamped_samples: int | None = None
    invalid_reconstructions: int | None = None
    last_reconstruction_flags: list[str] | None = None


class BackupHealth(APIResponseModel):
    last_backup_ts: str | None = None
    last_backup_ok: bool | None = None
    last_backup_size: int | None = None
    backups_kept: int | None = None


class ForecastJobHealth(APIResponseModel):
    last_success_date: str | None = None
    last_attempt_iso: str | None = None
    ok: bool | None = None


class HistoryStoreHealth(APIResponseModel):
    consecutive_persist_failures: int | None = None
    last_reheal_iso: str | None = None


class StorageHealth(APIResponseModel):
    db_bytes: int | None = None
    wal_bytes: int | None = None
    raw_rows: int | None = None
    derived_rows: int | None = None
    backup: BackupHealth | None = None
    canonical_forecast: ForecastJobHealth | None = None
    history_store: HistoryStoreHealth | None = None


class TimingSummary(APIResponseModel):
    p50_ms: float | None = None
    p95_ms: float | None = None
    p99_ms: float | None = None
    max_ms: float | None = None
    n: int | None = None
    over_budget_count: int | None = None
    last_overrun_at: float | None = None


class MemoryUsage(APIResponseModel):
    current_mb: float | None = None
    peak_mb: float | None = None
    over_ceiling_count: int | None = None


class BudgetOverrun(APIResponseModel):
    ts: float | None = None
    name: str | None = None
    duration_ms: float | None = None


class PerformanceMetrics(APIResponseModel):
    budgets: dict[str, float] | None = None
    tiers: dict[str, TimingSummary] | None = None
    control_cycle: TimingSummary | None = None
    rss_mb: MemoryUsage | None = None
    last_overruns: list[BudgetOverrun] | None = None


class ControlLoopOutcomes(APIResponseModel):
    idempotent: int | None = None
    dry_run: int | None = None
    fail_safe: int | None = None
    applied: int | None = None


class ControlLoopCounters(APIResponseModel):
    """Since-boot soak counters (#179) — diagnostics/logs only, not Prometheus."""

    cycles: int | None = None
    cycle_latency_ms_last: float | None = None
    cycle_latency_ms_avg: float | None = None
    stale_sensor_cycles: int | None = None
    http_retries: int | None = None
    mode_applies: int | None = None
    validator_rejects: int | None = None
    # Cycles the daily switch cap blocked a planned grid-charge (#316). Diagnostics only.
    charge_blocked_by_cap: int | None = None
    outcomes: ControlLoopOutcomes | None = None
    last_outcome: str | None = None


class DiagnosticsResponse(APIResponseModel):
    supervisor: Literal["managed", "detached", "external"] | None = None
    overall: CheckStatus | None = None
    checks: list[DiagnosticCheck] | None = None
    cache: dict[str, int] | None = None
    readiness: Readiness | None = None
    storage: StorageHealth | None = None
    recorder: RecorderHealth | None = None
    perf: PerformanceMetrics | None = None
    control_loop: ControlLoopCounters | None = None
    # B-74 / #84 slice 2: structured DecisionReason (same shape as /api/battery-plan `reason`).
    decision_reason: dict[str, object] | None = None
    # F-48 / #342: sampled days past noon that still lack an energy+finance rollup.
    rollup_missing_count: int | None = None
    # How the device roles compare with the current route (ems.roles). None without live meters.
    device_roles: dict[str, object] | None = None
    # Errors the code caught and carried on from, per logger, since this process started.
    caught_errors: dict[str, object] | None = None


# --- Hot homeowner endpoints (#92 / B-45 slice 1): status, dashboard, battery-plan ---------------
# Additive `extra="allow"` so newer fields do not break older clients; required keys stay optional
# so empty / paused / degraded payloads still validate.


class StatusResponse(APIResponseModel):
    """`GET /api/status` — live SoC / powers + watching-only cause (#178, #314).

    ``live_writing`` / ``live_writing_state`` are optional display fields (F-29 / F-47).
    Older clients, including the iOS app, ignore them. They never arm the battery writer.
    """

    dry_run: bool | None = None
    dry_run_reason: str | None = None
    dry_run_cause: str | None = None
    # #314: additive. ``yes`` only when the process is actually allowed to command.
    live_writing: bool | None = None
    live_writing_state: Literal["yes", "no", "starting"] | None = None
    dev_mode: str | None = None
    soc_pct: float | None = None
    grid_power_w: float | None = None
    solar_power_w: float | None = None
    battery_power_w: float | None = None
    house_load_w: float | None = None
    non_ev_load_w: float | None = None
    battery_reachable: bool | None = None
    prices_kind: str | None = None
    home_time_zone: str | None = None
    soc_observed_at: str | None = None
    soc_valid_until: str | None = None


class DashboardResponse(APIResponseModel):
    """`GET /api/dashboard` — one timestamped snapshot for the SPA home poll."""

    api_version: int | None = None
    generated_at: str | None = None
    degraded_sections: list[str] | None = None
    status: StatusResponse | None = None
    freshness: dict[str, object] | None = None
    prices: dict[str, object] | None = None
    alerts: dict[str, object] | None = None
    device_health: dict[str, object] | None = None
    away: dict[str, object] | None = None  # vacation mode, only while coming up or running
    # Additive (homeowner review, gap 1): end of saldering on 1 Jan 2027 — see ems/saldering.py.
    export_change: dict[str, object] | None = None
    appearance: dict[str, object] | None = None
    first_week_day: int | None = None


class BatteryPlanDeviation(APIResponseModel):
    status: str | None = None
    message: str | None = None
    actual_soc_pct: float | None = None
    target_soc_pct: float | None = None


class BatteryPlanGraphPoint(APIResponseModel):
    ts: str | None = None
    soc_pct: float | None = None


class BatteryPlanActionBlock(APIResponseModel):
    start: str | None = None
    end: str | None = None
    action: str | None = None


class BatteryPlanPriceWindow(APIResponseModel):
    start: str | None = None
    end: str | None = None
    min_eur_per_kwh: float | None = None
    max_eur_per_kwh: float | None = None


class BatteryPlanSolarPoint(APIResponseModel):
    ts: str | None = None
    forecast_w: float | None = None
    actual_w: float | None = None


class ChargeGoalGraph(APIResponseModel):
    reference: str | None = None
    target_soc_pct: float
    deadline: str
    state: str
    charge_start: str | None
    ready_at: str | None
    points: list[BatteryPlanGraphPoint]


class GoalEvent(APIResponseModel):
    power_w: float | None = None
    charge_start: str | None = None
    ts: str
    state: str
    reason: str | None
    soc_pct: float | None
    projected_pct: float | None
    ready_at: str | None


class GoalExampleMoment(APIResponseModel):
    ts: str
    battery_w: float
    grid_w: float
    solar_w: float
    load_w: float


class GoalPriceExample(APIResponseModel):
    moment: GoalExampleMoment
    current_limit: float
    example_limit: float
    ready_at: str
    import_delta_kwh: float
    cost_delta_eur: float
    forecast: list[BatteryPlanGraphPoint]


class GoalProgress(APIResponseModel):
    estimated_cost_eur: float | None = None
    observed_cost_eur: float | None = None
    price_example: GoalPriceExample | None = None
    charge_start: str | None = None
    created: str
    updated: str
    deadline: str
    target_soc_pct: float
    state: str
    reason: str | None
    expected_pct: float | None
    soc_pct: float | None
    projected_pct: float | None
    ready_at: str | None
    original: list[BatteryPlanGraphPoint]
    actual: list[BatteryPlanGraphPoint]
    forecast: list[BatteryPlanGraphPoint]
    events: list[GoalEvent]


class NightlyWindow(APIResponseModel):
    start: str
    end: str


class NightlyForecast(APIResponseModel):
    mode: str | None = None
    target_pct: float | None = None
    deadline: str
    state: Literal["planned", "pending", "unavailable", "limited"]
    watch_only: bool
    projected_pct: int | None = None
    windows: list[NightlyWindow] | None = None


class BatteryPlanGraph(APIResponseModel):
    nightly: NightlyForecast | None = None
    goal_progress: GoalProgress | None = None
    charge_goal: ChargeGoalGraph | None = None
    forecast_soc: list[BatteryPlanGraphPoint] | None = None
    actual_soc: list[BatteryPlanGraphPoint] | None = None
    reserve_line: list[BatteryPlanGraphPoint] | None = None
    target_line: list[BatteryPlanGraphPoint] | None = None
    planned_actions: list[BatteryPlanActionBlock] | None = None
    price_windows: list[BatteryPlanPriceWindow] | None = None
    solar: list[BatteryPlanSolarPoint] | None = None


class BatteryPlanConfidence(APIResponseModel):
    level: str | None = None
    reasons: list[str] | None = None


class IntelligenceStatus(APIResponseModel):
    """B-79 runtime-proven scenario/ML capability status on plan provenance."""

    state: str | None = None
    last_evaluated_at: str | None = None
    last_result: str | None = None
    reason: str | None = None


class BatteryPlanProvenance(APIResponseModel):
    """Matches `_plan_provenance` on /api/battery-plan (forecast + planner + intelligence)."""

    forecast_source: str | None = None
    solar_confidence_pct: float | None = None
    planner: str | None = None
    intelligence: IntelligenceStatus | None = None


class EveningPeakCoverage(APIResponseModel):
    probability: float | None = None
    available: bool | None = None
    label: str | None = None
    reason: str | None = None
    calibrated: bool | None = None
    scenarios_covering: int | None = None
    scenarios_total: int | None = None
    peak_kwh_expected: float | None = None
    available_kwh: float | None = None


class EnoughUntil(APIResponseModel):
    """Ring marker: when the plan next refills the battery, or when it reaches the reserve."""

    at: str
    kind: Literal["refill", "reserve", "horizon"]


class BatteryPlanResponse(APIResponseModel):
    """`GET /api/battery-plan` — homeowner confidence contract + graph proof."""

    status: str | None = None
    summary: str | None = None
    current_action: str | None = None
    current_reason: str | None = None
    window_start: str | None = None
    window_end: str | None = None
    current_soc_pct: float | None = None
    reserve_soc_pct: float | None = None
    target_soc_pct: float | None = None
    target_deadline: str | None = None
    planned_grid_topup_kwh: float | None = None
    deviation: BatteryPlanDeviation | None = None
    warnings: list[str] | None = None
    graph: BatteryPlanGraph | None = None
    confidence: BatteryPlanConfidence | None = None
    provenance: BatteryPlanProvenance | None = None
    # Structured DecisionReason (#84) — kept as dict so nested schema can evolve without
    # duplicating every field here; still present on the OpenAPI surface via this key.
    reason: dict[str, object] | None = None
    evening_peak_coverage: EveningPeakCoverage | None = None
    enough_until: EnoughUntil | None = None
