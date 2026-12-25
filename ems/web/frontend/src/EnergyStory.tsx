export type StorySlot = {
  start: string;
  soc_pct: number | null;
  grid_w: number;
  solar_w: number;
  battery_w: number;
  load_w: number;
  eur_per_kwh: number | null;
  action: string;
  /** Server label (ems/price_tiers.py): cheap / normal / expensive for its day. Absent on older
   * servers and on recorded slots — then the chart shows no bands. */
  price_tier?: "cheap" | "normal" | "expensive" | null;
};

export type StoryTotals = {
  import_kwh: number;
  export_kwh: number;
  solar_kwh: number;
  charge_kwh: number;
  discharge_kwh: number;
  load_kwh: number;
  grid_cost_eur: number | null;
  self_sufficiency_pct: number | null;
  soc_start_pct: number | null;
  soc_end_pct: number | null;
  soc_min_pct: number | null;
  soc_max_pct: number | null;
};

export type EnergyStoryData = {
  window: "past" | "next";
  now: string;
  current_soc_pct: number | null;
  reserve_soc_pct: number;
  target_soc_pct: number | null;
  target_kwh: number | null;
  target_deadline: string | null;
  current_price_eur_per_kwh: number | null;
  slots: StorySlot[];
  totals: StoryTotals;
  headline: string;
  trust_markers?: string[];
  recent?: StorySlot[];
  recent_hours?: number;
  on_track?: {
    status: "ahead" | "on_track" | "behind" | "unknown";
    actual_soc_pct: number;
    target_soc_pct: number;
    deficit_kwh: number;
    message: string;
  };
  recent_review?: {
    matched_solar?: { samples: number; actual_kwh: number; forecast_kwh: number } | null;
    message: string;
    solar_actual_kwh: number;
    solar_forecast_kwh: number | null;
    solar_pct_of_forecast: number | null;
  };
};

export type PlanConfidence = {
  level: "high" | "medium" | "low";
  reasons: string[];
};

export type PlanProvenance = {
  forecast_source: string;
  solar_confidence_pct: number;
  planner: "rule_based" | "adaptive" | "summer";
  intelligence: {
    state: string;
    last_evaluated_at: string | null;
    last_result: string | null;
    reason: string;
  };
};

export type SavedToday =
  | { status: "measured"; eur: number; baseline?: number | null; wear?: number | null }
  | { status: "measuring" };

/** B-74 / #84 structured decision reason on /api/battery-plan (consumed by #85 waarom-UI). */
export type BatteryPlanReason = {
  chosen_window: {
    start: string | null;
    end: string | null;
    intent: string | null;
    label: string | null;
    eur_per_kwh_min: number | null;
    eur_per_kwh_max: number | null;
  } | null;
  rejected_alternative: {
    intent: string | null;
    reason: string;
    window_start: string | null;
    window_end: string | null;
  } | null;
  expected_benefit: { eur: number | null; summary: string } | null;
  risk: { margin_eur_per_kwh: number | null; summary: string } | null;
  safety_constraint: {
    code: string | null;
    message: string | null;
    action: string;
  };
  gates: {
    validator_code: string | null;
    failsafe: boolean;
    dwell: boolean;
    cap_reached: boolean;
    unconfirmed: boolean;
  };
  summary: string;
  buy_pool?: {
    state: string;
    max_buy_eur_per_kwh: number;
    cheapest_slot: { start: string; eur_per_kwh: number } | null;
    shortfall_kwh: number;
    next_chance: { start: string } | null;
    pool_size: number;
  } | null;
};

export type ChargeGoal = {
  target_soc_pct: number;
  deadline: string;
  state: string;
  charge_start?: string | null;
  ready_at?: string | null;
  points: { ts: string; soc_pct: number }[];
};

export type NightlyForecast = {
  mode?: string | null;
  target_pct?: number | null;
  deadline: string;
  state: "planned" | "limited" | "pending" | "unavailable";
  watch_only: boolean;
  projected_pct?: number;
  windows?: { start: string; end: string }[];
};

export type BatteryPlanData = {
  status: "on_track" | "needs_topup" | "behind_target" | "paused_safely" | "data_stale";
  summary: string;
  current_action:
    | "grid_charge"
    | "solar_charge"
    | "hold"
    | "discharge"
    | "full_speed_discharge"
    | "self_consume"
    | "paused";
  current_reason: string;
  window_start: string;
  window_end: string;
  current_soc_pct: number | null;
  reserve_soc_pct: number;
  target_soc_pct: number | null;
  target_deadline: string | null;
  planned_grid_topup_kwh?: number;
  deviation: {
    status: "ok" | "behind_forecast" | "missing";
    message: string;
  };
  warnings: string[];
  graph: {
    goal_progress?: import("./GoalProgress").Progress | null;
    charge_goal?: ChargeGoal | null;
    nightly?: NightlyForecast | null;
    forecast_soc: Array<{ ts: string; soc_pct: number | null }>;
    actual_soc: Array<{ ts: string; soc_pct: number | null }>;
    reserve_line: Array<{ ts: string; soc_pct: number | null }>;
    target_line: Array<{ ts: string; soc_pct: number | null }>;
    planned_actions: Array<{ start: string; end: string; action: string }>;
    price_windows: Array<{
      start: string;
      end: string;
      min_eur_per_kwh: number;
      max_eur_per_kwh: number;
    }>;
    solar: Array<{ ts: string; forecast_w: number; actual_w: number | null }>;
  };
  confidence?: PlanConfidence;
  provenance?: PlanProvenance;
  /** B-74 / #84 — always present on a live API; optional here for older mocks. */
  reason?: BatteryPlanReason;
  /** B-63 / #88 — calibrated-band chance the battery covers tonight's evening peak. */
  evening_peak_coverage?: {
    probability: number | null;
    available: boolean;
    label: string;
    reason: string;
    calibrated: boolean;
    scenarios_covering: number;
    scenarios_total: number;
    peak_kwh_expected: number | null;
    available_kwh: number | null;
  };
  /** Dashboard redesign phase 2 — the ring's "genoeg tot" marker; absent on older servers. */
  enough_until?: { at: string; kind: "refill" | "reserve" | "horizon" } | null;
};
