import { currentLang, localized } from "./i18n";
import { eur } from "./format";

// Plain-language labels for the backend's internal enums and signal keys, so a homeowner never
// sees a raw token like "unsafe", "dry_run" or "solcast: stale". Each map has a humanize() fallback
// so an unmapped value still reads as a phrase ("grid_charge_to_target" → "Grid charge to target")
// instead of leaking snake_case to the screen. Shared by the dashboard, override and system views.

/** Turn a snake_case / kebab token into a readable, sentence-cased phrase. */
export function humanize(token: string): string {
  const words = token.replace(/[_-]+/g, " ").replace(/\s+/g, " ").trim();
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : token;
}

/**
 * B-09 / #73 — emotionally complete "EMS unreachable" banner copy.
 * Three lines only: what's wrong, failsafe (never a live mode claim), and "Laatst bekend hh:mm".
 * Does not say "the battery is safe" / "nothing changes" — the client cannot confirm AUTO.
 * B-98: Dutch-first on Home (same fold as "Laatst bekend").
 */
export const EMS_UNREACHABLE = localized({
  nl: {
    message: "EMS is niet bereikbaar vanaf dit apparaat.",
    /** Failsafe intent only — not a live battery reading. No "network loss" claim: the client
     * cannot tell EMS-down apart from a viewer-side network problem. */
    ems_doing:
      "In kijkmodus verandert EMS je batterij nooit. Na een schone stop gaat de batterij terug " +
      "naar zelfgebruik; als EMS zelf uitvalt, blijft de laatste modus staan tot EMS terug is.",
  },
  en: {
    message: "EMS can't be reached from this device.",
    ems_doing:
      "In watch-only mode EMS never changes your battery. After a clean stop the battery returns " +
      "to self-consumption; if EMS itself fails, the last mode stays until EMS is back.",
  },
});

/** Format the B-09 "last contact" line. `atMs` null → never reached (cold fail). */
export function formatLaatstBekend(atMs: number | null): string {
  if (atMs == null || !Number.isFinite(atMs)) {
    return currentLang() === "en" ? "Last known —" : "Laatst bekend —";
  }
  const d = new Date(atMs);
  const hh = String(d.getHours()).padStart(2, "0");
  const mm = String(d.getMinutes()).padStart(2, "0");
  return currentLang() === "en" ? `Last known ${hh}:${mm}` : `Laatst bekend ${hh}:${mm}`;
}

type Labelled = { label: string; title: string };

/** Run mode: is the system actually commanding the battery, or only watching? (B-98 Dutch-first) */
export const RUN_MODE = localized<Record<"dry" | "live", Labelled>>({
  nl: {
    dry: {
      label: "Alleen kijken",
      title: "Het systeem toont wat het zou doen, maar verandert de batterij nooit.",
    },
    live: {
      label: "Stuurt batterij",
      title: "Het systeem schakelt de batterij actief tussen modi.",
    },
  },
  en: {
    dry: {
      label: "Watch only",
      title: "The system shows what it would do, but never changes the battery.",
    },
    live: {
      label: "Controls battery",
      title: "The system actively switches the battery between modes.",
    },
  },
});

/**
 * #314 / F-29 / F-47 — one topbar chip: is EMS writing to the battery, and if not, why.
 * Grace copy is deliberately different from Watch-only ("Alleen kijken" / Instellingen).
 */
export const LIVE_WRITING = localized({
  nl: {
    yes: "Live schrijven: JA",
    no: "Live schrijven: NEE",
    starting: "Opstarten (1–2 min) — nog niet sturend",
    yesTitle: "EMS schrijft nu naar de batterij.",
    noTitle: "EMS schrijft niet naar de batterij.",
    startingTitle:
      "Opstarten (1–2 min) — sensoren en het plan worden nog gecontroleerd; EMS stuurt nog niet.",
  },
  en: {
    yes: "Live writing: YES",
    no: "Live writing: NO",
    starting: "Starting (1–2 min) — not controlling yet",
    yesTitle: "EMS is writing to the battery now.",
    noTitle: "EMS is not writing to the battery.",
    startingTitle:
      "Starting (1–2 min) — sensors and the plan are still being checked; EMS isn't controlling yet.",
  },
});

/** Cause suffix after "Live schrijven: NEE — …". Unknown causes omit the suffix (fail-safe NEE). */
export const LIVE_WRITING_CAUSE = localized<Record<string, string>>({
  nl: {
    mock: "demo",
    config_dry_run: "config.yaml",
    settings_dry_run: "Instellingen (Alleen kijken)",
    unarmed: "niet bewapend",
    no_live_prices: "geen live prijzen",
    no_live_devices: "geen live apparaten",
    dry_run: "alleen kijken",
  },
  en: {
    mock: "demo",
    config_dry_run: "config.yaml",
    settings_dry_run: "Settings (Watch only)",
    unarmed: "not armed",
    no_live_prices: "no live prices",
    no_live_devices: "no live devices",
    dry_run: "watch only",
  },
});

export const LIVE_WRITING_PANEL = localized({
  nl: {
    title: "Live schrijven",
    intro: "Alleen weergave. Dit paneel wijzigt geen instelling.",
    met: "voldaan",
    unmet: "ontbreekt",
    openSection: "Naar sectie",
  },
  en: {
    title: "Live writing",
    intro: "Display only. This panel changes no setting.",
    met: "met",
    unmet: "missing",
    openSection: "Go to section",
  },
});

type LiveWritingConditionCopy = Record<
  "yaml" | "watch_only" | "operational" | "devices" | "prices",
  { label: string; ok: string; fail: string }
>;

export const LIVE_WRITING_CONDITION = localized<LiveWritingConditionCopy>({
  nl: {
    yaml: {
      label: "Geen slot op deze computer",
      ok: "config.yaml vergrendelt deze computer niet op alleen kijken.",
      fail: "Demo, of config.yaml vergrendelt deze computer op alleen kijken (dev.mode mock/replay of control.dry_run: true). Haal die regels weg en herstart.",
    },
    watch_only: {
      label: "Alleen kijken",
      ok: "Alleen kijken staat uit.",
      fail: "Alleen kijken staat aan onder Control & safety.",
    },
    operational: {
      label: "Bewapend",
      ok: "Het systeem mag de batterij sturen.",
      fail: "Niet bewapend. ‘Let the system control the battery’ staat uit.",
    },
    devices: {
      label: "Live apparaten",
      ok: "Live apparaten, P1-meter en batterij-IP zijn ingevuld.",
      fail: "Geen live apparaten, P1-meter of batterij-IP.",
    },
    prices: {
      label: "Live prijzen",
      ok: "Live Tibber-prijzen en een token zijn ingesteld.",
      fail: "Geen live prijzen of geen Tibber-token.",
    },
  },
  en: {
    yaml: {
      label: "No lock on this computer",
      ok: "config.yaml does not lock this computer in watch-only.",
      fail: "Demo, or config.yaml locks this computer in watch-only (dev.mode mock/replay or control.dry_run: true). Remove those lines and restart.",
    },
    watch_only: {
      label: "Watch only",
      ok: "Watch only is off.",
      fail: "Watch only is on under Control & safety.",
    },
    operational: {
      label: "Armed",
      ok: "The system may control the battery.",
      fail: "Not armed. ‘Let the system control the battery’ is off.",
    },
    devices: {
      label: "Live devices",
      ok: "Live devices, P1 meter and battery IP are filled in.",
      fail: "No live devices, P1 meter or battery IP.",
    },
    prices: {
      label: "Live prices",
      ok: "Live Tibber prices and a token are set.",
      fail: "No live prices or no Tibber token.",
    },
  },
});

/** Short labels for /api/status dry_run_cause (#178) — full text stays in dry_run_reason. */
export const DRY_RUN_CAUSE_LABEL: Record<string, string> = {
  mock: "demo/mock",
  config_dry_run: "config.yaml alleen kijken",
  settings_dry_run: "Instellingen alleen kijken",
  unarmed: "niet bewapend",
  no_live_prices: "geen live prijzen",
  no_live_devices: "geen live apparaten",
  observing: "observatieperiode",
  dry_run: "alleen kijken",
};

/** Empty-cause fallback next to Alleen kijken when dry_run_reason is set without a cause key. */
export const DRY_RUN_CAUSE_FALLBACK = "oorzaak";

/** Data source: real sensors vs. the built-in simulator. (B-98 Dutch-first next to Alles actueel) */
export const DATA_SOURCE = localized<Record<"live" | "sim", Labelled>>({
  nl: {
    live: {
      label: "Live sensoren",
      title: "Meetwaarden komen van je echte meters en batterij.",
    },
    // Issue #79: short "Demo" so web + phone share the same glanceable word.
    sim: {
      label: "Demo",
      title: "Meetwaarden komen van de ingebouwde simulator, niet van je huis.",
    },
  },
  en: {
    live: {
      label: "Live sensors",
      title: "Readings come from your real meters and battery.",
    },
    sim: {
      label: "Demo",
      title: "Readings come from the built-in simulator, not your home.",
    },
  },
});

/** Overall data quality / system health → friendly phrase + explanation. (B-98 Dutch-first) */
export const DATA_QUALITY = localized<Record<string, Labelled>>({
  nl: {
    complete: {
      label: "Alles actueel",
      title: "Alle sensoren en voorspellingen zijn bijgewerkt.",
    },
    degraded: {
      // Issue #79: never "Gedegradeerd" — consumer phrase naming partial staleness.
      label: "Deels verouderd",
      title: "Sommige sensor- of voorspellingsdata is verouderd, dus het plan kan minder precies zijn.",
    },
    price_fallback: {
      label: "Geen actuele prijzen",
      title: "Actuele Tibber-prijzen ontbreken, dus er wordt een fallback-/demo-prijscurve gebruikt.",
    },
    unsafe: {
      label: "Gepauzeerd — zelfgebruik",
      title:
        "Data ontbreekt of is verouderd, dus EMS zet de batterij terug naar zelfgebruik.",
    },
  },
  en: {
    complete: {
      label: "All up to date",
      title: "All sensors and forecasts are up to date.",
    },
    degraded: {
      label: "Partly out of date",
      title: "Some sensor or forecast data is out of date, so the plan may be less precise.",
    },
    price_fallback: {
      label: "No current prices",
      title: "Current Tibber prices are missing, so a fallback/demo price curve is used.",
    },
    unsafe: {
      label: "Paused — self-consumption",
      title: "Data is missing or out of date, so EMS returns the battery to self-consumption.",
    },
  },
});

/** Dashboard consumer sources for the compact freshness strip (issue #79). */
export const CONSUMER_SOURCES = ["battery", "grid", "prices", "forecast"] as const;
export type ConsumerSource = (typeof CONSUMER_SOURCES)[number];

export const CONSUMER_SOURCE_LABEL = localized<Record<ConsumerSource, string>>({
  nl: {
    battery: "Batterij",
    grid: "P1-meter",
    prices: "Prijzen",
    forecast: "Zonvoorspelling",
  },
  en: {
    battery: "Battery",
    grid: "P1 meter",
    prices: "Prices",
    forecast: "Solar forecast",
  },
});

export type DeviceHealthSummary = {
  badge: string;
  label: string;
  detail: string;
  severity: string;
};

export type DeviceHealthSource = {
  key: string;
  label: string;
  state: string;
  updated_at?: string | null;
  updated_hhmm?: string | null;
  age_seconds?: number | null;
  note?: string | null;
};

export type DeviceHealth = {
  sources: DeviceHealthSource[];
  battery_reachable?: boolean | null;
  forecast_age_seconds?: number | null;
  prices_kind?: string;
  summary: DeviceHealthSummary;
};

/**
 * Alert keys the device-health strip matches onto each source row (#73 three answers).
 * Prices prefer #126 / PR #148 live-price keys (`no_live_prices`, `tibber_prices_unavailable`)
 * ahead of freshness / horizon warnings.
 */
export const DEVICE_HEALTH_SOURCE_ALERT_KEYS: Record<string, readonly string[]> = {
  grid: ["grid_stale", "grid_missing"],
  battery: ["battery_stale", "battery_missing", "soc_stale", "soc_missing"],
  prices: [
    "no_live_prices",
    "tibber_prices_unavailable",
    "prices_stale",
    "prices_missing",
    "price_horizon_incomplete",
  ],
  forecast: ["forecast_stale", "forecast_missing"],
};

/** First matching alert for a strip source, preferring the order in DEVICE_HEALTH_SOURCE_ALERT_KEYS. */
export function pickDeviceHealthAlert<T extends { key: string }>(
  sourceKey: string,
  alerts: readonly T[] | null | undefined,
): T | null {
  const keys = DEVICE_HEALTH_SOURCE_ALERT_KEYS[sourceKey] ?? [];
  if (!alerts?.length || !keys.length) return null;
  for (const key of keys) {
    const hit = alerts.find((a) => a.key === key);
    if (hit) return hit;
  }
  return null;
}

/** Plain-language detail like "prijzen van 14:00". */
const SOURCE_DETAIL_NAME = localized<Record<string, string>>({
  nl: { battery: "batterij", grid: "P1-meter", prices: "prijzen", forecast: "zonvoorspelling" },
  en: { battery: "battery", grid: "P1 meter", prices: "prices", forecast: "solar forecast" },
});

export function sourceDetail(key: string, hhmm: string | null | undefined): string {
  const name = SOURCE_DETAIL_NAME[key] ?? key;
  if (!hhmm) return name;
  return currentLang() === "en" ? `${name} from ${hhmm}` : `${name} van ${hhmm}`;
}

const DEVICE_HEALTH_FALLBACK = localized({
  nl: {
    partlyStale: "Deels verouderd",
    demoDetail: "Cijfers komen niet van jouw huis — dit is demodata.",
    current: "Alles actueel",
    currentDetail: "Batterij, P1-meter, prijzen en zonvoorspelling zijn bijgewerkt.",
  },
  en: {
    partlyStale: "Partly out of date",
    demoDetail: "These figures aren't from your home — this is demo data.",
    current: "All up to date",
    currentDetail: "Battery, P1 meter, prices and solar forecast are up to date.",
  },
});

/**
 * Prefer the backend `device_health.summary` as source of truth.
 * Fall back to a local "Deels verouderd" / Demo only when the API section is absent
 * (older servers / fan-out path). Severity matches backend: critical only for missing grid.
 */
export function summarizeDeviceHealth(
  freshness: Record<string, string> | null | undefined,
  deviceHealth: DeviceHealth | null | undefined,
  isDemo: boolean,
  dataQuality?: string | null,
): DeviceHealthSummary {
  if (dataQuality === "price_fallback") {
    return {
      badge: "price_fallback",
      label: HOME_ACT.priceFallback,
      detail: DATA_QUALITY.price_fallback.title,
      severity: "warning",
    };
  }
  if (deviceHealth?.summary) return deviceHealth.summary;

  const fromApi = deviceHealth?.sources ?? [];
  const byKey = new Map(fromApi.map((s) => [s.key, s]));
  const staleKeys = CONSUMER_SOURCES.filter((key) => {
    const state = byKey.get(key)?.state ?? freshness?.[key];
    return state === "stale" || state === "missing";
  });
  if (staleKeys.length > 0) {
    const key = staleKeys[0];
    const hhmm = byKey.get(key)?.updated_hhmm ?? null;
    const state = byKey.get(key)?.state ?? freshness?.[key];
    return {
      badge: "partially_stale",
      label: DEVICE_HEALTH_FALLBACK.partlyStale,
      detail: sourceDetail(key, hhmm),
      severity: key === "grid" && state === "missing" ? "critical" : "warning",
    };
  }
  if (isDemo) {
    return {
      badge: "demo",
      label: "Demo",
      detail: DEVICE_HEALTH_FALLBACK.demoDetail,
      severity: "warning",
    };
  }
  return {
    badge: "current",
    label: DEVICE_HEALTH_FALLBACK.current,
    detail: DEVICE_HEALTH_FALLBACK.currentDetail,
    severity: "ok",
  };
}

/** Plain-language confidence behind the current plan, keyed by data-quality level. (B-98) */
export const CONFIDENCE = localized<Record<string, string>>({
  nl: {
    complete: "Hoog vertrouwen — alle data is actueel.",
    degraded: "Goed — sommige niet-kritische data is vertraagd of geschat.",
    price_fallback: "Fallback-prijscurve in gebruik — prijsgebaseerde stappen zijn gepauzeerd.",
    unsafe:
      "Plan gepauzeerd tot batterij-/meterdata terug is; EMS mikt op zelfgebruik van de batterij.",
  },
  en: {
    complete: "High confidence — all data is current.",
    degraded: "Good — some non-critical data is delayed or estimated.",
    price_fallback: "Fallback price curve in use — price-based steps are paused.",
    unsafe:
      "Plan paused until battery/meter data is back; EMS aims for battery self-consumption.",
  },
});

/** System-view overall health badge (same palette as data quality). Sentence-case "Check" so this
 * chip and the per-check-row STATUS_LABEL ("Check") read as the same vocabulary — a shouty
 * all-caps "NEEDS A LOOK" (this label is upper-cased by CSS, like every badge) came across as an
 * alarm in production screenshots for something that's calm-safe, not broken. */
export const SYSTEM_OVERALL: Record<string, Labelled> = {
  ok: { label: "All good", title: "Every readiness check passed." },
  warn: { label: "Check", title: "One or more checks want attention, but nothing is broken." },
  fail: { label: "Problem", title: "A readiness check failed — see the list below." },
};

/** Friendly names for the per-signal freshness keys. (B-98 Dutch-first) */
export const SIGNAL_NAME = localized<Record<string, string>>({
  nl: {
    grid: "P1-meter",
    solar: "Zonmeter",
    soc: "Batterijniveau",
    battery: "Batterij",
    ev: "Autolader",
    tibber_price: "Prijzen",
    prices: "Prijzen",
    solar_forecast: "Zonvoorspelling",
    solcast: "Zonvoorspelling",
    forecast: "Zonvoorspelling",
  },
  en: {
    grid: "P1 meter",
    solar: "Solar meter",
    soc: "Battery level",
    battery: "Battery",
    ev: "Car charger",
    tibber_price: "Prices",
    prices: "Prices",
    solar_forecast: "Solar forecast",
    solcast: "Solar forecast",
    forecast: "Solar forecast",
  },
});

/** Freshness states in plain words. (B-98 Dutch-first — DeviceHealth + Advanced) */
export const FRESHNESS_STATE = localized<Record<string, string>>({
  nl: {
    fresh: "actueel",
    stale: "vertraagd",
    missing: "niet beschikbaar",
  },
  en: {
    fresh: "current",
    stale: "delayed",
    missing: "unavailable",
  },
});

/** The dashboard's car badge (App.tsx), keyed by the controller's `desired_mode` (from
 * /api/decision) — feat/car-charge-modes made the badge mode-aware (hold / only_charge /
 * static_discharge / match_home_load). `desired_mode: "discharge"` here reliably means the narrow
 * car-session mapping is active (`intent_to_mode(..., car_session=True)`, SPEC §7.1) — the operator
 * picked `static_discharge`/`match_home_load` and the battery is actually covering the house.
 * `desired_mode: "charge"` is a planned grid buy that passed the car guard (hold or only_charge).
 * Fall back to `suffixDefault` for idle/auto and anything unmapped. */
export const CAR_BADGE = localized({
  nl: {
    prefix: "Auto laadt —",
    suffix: {
      discharge: "batterij dekt het huis",
      charge: "geplande netlading",
    } as Record<string, string>,
    suffixDefault: "batterij vastgehouden",
  },
  en: {
    prefix: "Car charging —",
    suffix: {
      discharge: "battery covering the house",
      charge: "planned grid charge",
    } as Record<string, string>,
    suffixDefault: "battery held",
  },
});

/** Controller decision outcomes in plain words (every token the controller/API can emit). (B-98) */
export const OUTCOME_LABEL = localized<Record<string, string>>({
  nl: {
    dry_run: "Alleen kijken",
    not_controlling: "Alleen kijken",
    applied: "Toegepast",
    idempotent: "Geen wijziging nodig",
    dwell: "Wachten voor omschakelen",
    cap_reached: "Dagelijkse schakellimiet bereikt",
    no_plan: "Nog geen plan",
    unconfigured: "Niet ingesteld",
    failed_recovered: "Hersteld — veilige modus",
    failed_unrecovered: "Fout — veilige modus",
  },
  en: {
    dry_run: "Watch only",
    not_controlling: "Watch only",
    applied: "Applied",
    idempotent: "No change needed",
    dwell: "Waiting before switching",
    cap_reached: "Daily switch limit reached",
    no_plan: "No plan yet",
    unconfigured: "Not set up",
    failed_recovered: "Recovered — safe mode",
    failed_unrecovered: "Error — safe mode",
  },
});

/** The battery's physical running mode, in plain words. */
export const PHYSICAL_MODE: Record<string, string> = {
  auto: "Self-use (auto)", // vendor self-consumption / P1-zeroing
  charge: "Charging",
  discharge: "Powering the house",
  idle: "Holding",
};

/** Control-incident types (from /api/incidents), in plain words — see export_package.incident_rollup. */
export const INCIDENT_TYPE_LABEL: Record<string, string> = {
  cluster_mismatch: "Cluster mismatch",
  command_failed: "Command failed",
  fallback: "Fell back to a safe default",
  revert: "Reverted to safe mode",
};

/** Production feedback ("don't know what action I need to take here"): each incident TYPE gets a
 * short, honest "what to do" line under its count row on the System page (B-37 parity) — covers
 * every key in INCIDENT_TYPE_LABEL above. command_failed/cluster_mismatch point at something
 * concrete to check; fallback/revert are EMS protecting itself, so the copy stays reassuring
 * rather than inventing a fix — only recurring incidents warrant a look. */
export const INCIDENT_TYPE_ACTION: Record<string, string> = {
  command_failed:
    "The battery didn't confirm some commands; EMS retried or fell back safely. If this keeps " +
    "growing, check the Indevolt gateway's power/network.",
  cluster_mismatch:
    "A tower is running its own mode — power-cycle it if it hasn't rejoined after a few cycles.",
  fallback:
    "EMS chose a safe default rather than risk an uncertain command — no action needed unless " +
    "this keeps recurring.",
  revert:
    "EMS reverted to the battery's own safe mode to protect your home — no action needed unless " +
    "this keeps recurring.",
};

/** Model-health track verdict (B-76, from /api/accuracy's `health` block) → dot colour + text
 * label (never colour-only) + a title for the "still collecting evidence" honest empty state.
 * "Check" (not "Needs a look") matches the System page's check-row STATUS_LABEL convention. */
export const HEALTH_STATUS: Record<"ok" | "warn" | "unknown", Labelled> = {
  ok: { label: "Working well", title: "The recent evidence looks dependable." },
  warn: { label: "Check", title: "There is something worth reviewing below." },
  unknown: { label: "Still collecting evidence", title: "Not enough history yet to judge this." },
};

/** Row titles for the Model-health panel (B-76), keyed the same as /api/accuracy's health block. */
export const HEALTH_ROW_LABEL: Record<"solar" | "load" | "plan_execution", string> = {
  solar: "Solar outlook",
  load: "Home energy pattern",
  plan_execution: "Plan follow-through",
};

/** Plan-provenance line (feat/ux-batch-3): which planner FUNCTION produced the live plan, in plain
 * words, keyed the same as /api/battery-plan's `provenance.planner`. "rule_based" only ever occurs
 * for the winter arbitrage planner; "adaptive"/"summer" only ever occur for the summer solar-first
 * strategy (ems.web.api's `_resolved_planner_name` mirrors ems.planner.strategy.build_plan's own
 * dispatch), so the season is safely folded into the copy without a separate field. */
export const PLANNER_PROVENANCE_LABEL: Record<string, string> = {
  rule_based: "rule-based winter planner",
  adaptive: "adaptive summer planner",
  summer: "solar-first summer planner",
};

const PLANNER_PROVENANCE_LABEL_NL: Record<string, string> = {
  rule_based: "winterplanner",
  adaptive: "zomerplanner (lerend)",
  summer: "zomerplanner (zon eerst)",
};

/** Planner name for the plan caption, in the UI language. */
export function plannerProvenanceLabel(planner: string): string {
  const map = currentLang() === "nl" ? PLANNER_PROVENANCE_LABEL_NL : PLANNER_PROVENANCE_LABEL;
  return map[planner] ?? planner;
}

const INTELLIGENCE_SHORT_NL: Record<string, string> = {
  not_active: "nog niet actief",
  shadow_evaluation: "meekijkend (stuurt niet)",
  advisory: "adviserend",
  active: "actief",
};

/** Short scenario-intelligence state for the plan caption, in the UI language. */
export function intelligenceShort(state: string): string | undefined {
  return currentLang() === "nl" ? INTELLIGENCE_SHORT_NL[state] : INTELLIGENCE_COPY[state]?.short;
}

/** Scenario/ML planning-intelligence layer status (CLAUDE.md honesty ask, feat/ux-batch-3; B-79
 * made this runtime-derived): ems/intelligence/planning.py builds pessimistic/expected/optimistic
 * planning scenarios (E-08); whether it's actually evaluating/steering is now tracked at runtime,
 * not assumed. `/api/battery-plan`'s `provenance.intelligence` and `GET /api/intelligence` both
 * return the SAME object — `{state, last_evaluated_at, last_result, reason}` — computed by the
 * backend's `_intelligence_status()` from its `intelligence_box` evaluation record. There is no
 * "current mode" constant here anymore: BatteryPlan.tsx reads `provenance.intelligence.state` off
 * the live plan; System.tsx fetches `/api/intelligence` itself and reads its `.state`. This map
 * only supplies the plain-language copy for each of the four states the backend can report. */
export const INTELLIGENCE_COPY: Record<string, { label: string; detail: string; short: string }> = {
  not_active: {
    label: "Planning intelligence",
    detail: "not active; the dependable baseline plans today",
    short: "not active yet",
  },
  shadow_evaluation: {
    label: "Planning intelligence",
    detail: "evaluating in shadow — comparing against the baseline, not steering",
    short: "shadow (not steering)",
  },
  advisory: {
    label: "Planning intelligence",
    detail: "advisory — surfacing suggestions; the baseline still steers",
    short: "advisory",
  },
  active: {
    label: "Planning intelligence",
    detail: "active — steering the plan",
    short: "active",
  },
};

/**
 * B-98 — Dutch-first Home chrome (first viewport + PlanStory + adjacent topbar status).
 * Prefer this table over ad-hoc English strings on the Home fold. Keep Waarom? / Nu: as already
 * productized NL. Operator/planner tokens under Waarom? or provenance may stay English.
 */
export const HOME_ACT = localized({
  nl: {
    calm: "Je hoeft niets te doen.",
    override: "Je stuurt zelf bij. Dat stopt vanzelf, of zet het terug naar automatisch.",
    unsafe:
      "De batterij regelt het zelf tot de meters weer kloppen. Je hoeft niets te doen.",
    /** F-13 (#313): same copy as DecisionReason.safety_constraint.message on price_fallback. */
    priceFallback: "Geen live Tibber — inkopen uit (fail-safe)",
  },
  en: {
    calm: "You don't need to do anything.",
    override: "You're steering manually. It ends by itself, or switch back to automatic.",
    unsafe:
      "The battery runs itself until the meters add up again. You don't need to do anything.",
    priceFallback: "No live Tibber — buying off (fail-safe)",
  },
});

export const HOME_CONFIDENCE_CHIP = localized<Record<"high" | "medium" | "low", string>>({
  nl: {
    high: "Hoog vertrouwen",
    medium: "Gemiddeld vertrouwen",
    low: "Laag vertrouwen",
  },
  en: {
    high: "High confidence",
    medium: "Medium confidence",
    low: "Low confidence",
  },
});

export const HOME_HERO = localized({
  nl: {
    /** Calm synthesis fallback when on-track / reason / score are absent or jargon. */
    fallback: "Batterij volgt het huidige plan.",
    /** Dutch on-track phrasing when the API sends English on_track.message. */
    onTrack: "Op schema voor het nachtdoel vanavond.",
    behind: "Nog niet op het doel.",
    /** Calm fallback enriched with the plan's € estimate for today (money-first Home). */
    fallbackWithBenefit: (eur: string) => `Batterij volgt het plan — verwacht voordeel vandaag ≈ ${eur}.`,
    runningTonight: "De batterij voedt vanavond de woning.",
    demoLead: "Dit is een demo-huis.",
    demoLink: "Gebruik mijn echte huis →",
    demoDismissAria: "Nu sluiten",
  },
  en: {
    fallback: "Battery is following the current plan.",
    onTrack: "On track for tonight's night target.",
    behind: "Not at the target yet.",
    fallbackWithBenefit: (eur: string) => `Battery is following the plan — expected benefit today ≈ ${eur}.`,
    runningTonight: "The battery powers the house tonight.",
    demoLead: "This is a demo home.",
    demoLink: "Use my real home →",
    demoDismissAria: "Close for now",
  },
});

/**
 * Small readiness.home_state headline set (ems/readiness.home_state) → Dutch for the Home fold.
 * Unknown English controlling phrases fall through the action-phrase map; last resort keeps tone
 * calm by preferring a short Dutch watching/attention line over raw EN.
 */
export const HOME_HEADLINE = localized({
  nl: {
    needsAttention: "Aandacht nodig — meter- of batterijdata ontbreekt",
    manualControl: "Zelf bijgestuurd",
    allGood: "Alles goed",
    watching: "Aan het kijken",
    toppingUp: "Batterij bijladen",
    runningHouse: "De batterij voedt de woning",
    holding: "Batterij vasthouden voor later",
    batterySafe: "De batterij is veilig",
    batteryRunningHouse: "de batterij voedt de woning",
  },
  en: {
    needsAttention: "Needs attention — meter or battery data is missing",
    manualControl: "Manual control",
    allGood: "All good",
    watching: "Watching",
    toppingUp: "Topping up the battery",
    runningHouse: "The battery is powering the house",
    holding: "Holding the battery for later",
    batterySafe: "The battery is safe",
    batteryRunningHouse: "the battery is powering the house",
  },
});

// Getter (not a constant): HOME_HEADLINE resolves per language, so build the map per call.
function _homeActionPhrases(): Record<string, string> {
  return {
    "topping up the battery": HOME_HEADLINE.toppingUp,
    "running the house on your battery": HOME_HEADLINE.runningHouse,
    "holding the battery for later": HOME_HEADLINE.holding,
    "the battery is running the house": HOME_HEADLINE.batteryRunningHouse,
    "the battery is safe": HOME_HEADLINE.batterySafe,
    "your home": currentLang() === "en" ? "your home" : "je huis",
  };
}

function _titleCaseNl(phrase: string): string {
  if (!phrase) return phrase;
  return phrase.charAt(0).toUpperCase() + phrase.slice(1);
}

function _mapHomeActionPhrase(phrase: string): string | null {
  const key = phrase.trim().toLowerCase();
  return _homeActionPhrases()[key] ?? null;
}

/** Map readiness.home_state.headline (EN) to Dutch for the hero verdict. */
export function homeHeadlineNl(headline: string | null | undefined): string {
  const h = (headline ?? "").trim();
  if (!h) return HOME_HEADLINE.watching;
  // English UI: the API headline is already English — show it as-is (no remapping/title-casing).
  if (currentLang() === "en") return h;

  if (h.startsWith("Needs attention")) return HOME_HEADLINE.needsAttention;
  if (h === "You're in manual control") return HOME_HEADLINE.manualControl;

  if (h.startsWith("All good")) {
    const dash = h.indexOf("—");
    if (dash >= 0) {
      const rest = _mapHomeActionPhrase(h.slice(dash + 1).trim());
      if (rest) return `${HOME_HEADLINE.allGood} — ${rest}`;
    }
    return HOME_HEADLINE.allGood;
  }

  if (h.startsWith("Watching")) {
    const dash = h.indexOf("—");
    if (dash >= 0) {
      const rest = _mapHomeActionPhrase(h.slice(dash + 1).trim());
      if (rest) return `${HOME_HEADLINE.watching} — ${rest}`;
    }
    // e.g. "Watching your home"
    const after = h.slice("Watching".length).trim();
    const rest = after ? _mapHomeActionPhrase(after) : null;
    return rest ? `${HOME_HEADLINE.watching} — ${rest}` : HOME_HEADLINE.watching;
  }

  const controlling = _mapHomeActionPhrase(h);
  if (controlling) return _titleCaseNl(controlling);

  // Do not leave raw English in the hero fold.
  return HOME_HEADLINE.watching;
}

/**
 * Translate B-68 confidence reason strings (ems/confidence.py) for the hero sub-line.
 * Returns null when the reason is unmapped English — hide rather than flip-flop locale.
 */
export function homeConfidenceReasonNl(reason: string | null | undefined): string | null {
  const r = (reason ?? "").trim();
  if (!r) return null;
  // English UI: the API's own (English) reason is the right copy.
  if (currentLang() === "en") return r;

  if (r.startsWith("Safety fallback active")) {
    return "Veiligheidsfallback actief — EMS houdt vast, plant niet.";
  }
  if (r.startsWith("The battery isn't answering")) {
    return "De batterij antwoordt nu niet, dus het plan is niet betrouwbaar.";
  }
  if (r.startsWith("Some live data is stale")) {
    return "Sommige live data is verouderd, dus het plan is nu niet te vertrouwen.";
  }
  if (r.startsWith("Still learning your roof")) {
    return "Nog je dak aan het leren — nog weinig zonvoorspellingsbewijs.";
  }
  if (r.startsWith("No forecast evidence yet")) {
    return "Nog geen voorspellingsbewijs — de eerste zonnige dagen worden vastgelegd.";
  }
  if (r.startsWith("Live prices are unavailable")) {
    return "Live prijzen ontbreken — het plan draait op een fallback-prijssignaal.";
  }
  if (r.startsWith("Some sensor or forecast data is stale")) {
    return "Sommige sensor- of voorspellingsdata is verouderd — kwaliteit van het plan is lager.";
  }
  if (r.startsWith("There's no live price signal") || r.startsWith("There is no live price signal")) {
    return "Geen live prijssignaal — het plan draait alleen op de voorspelling.";
  }
  if (r.startsWith("Solar forecasts have been running")) {
    return "Zonvoorspellingen lopen de laatste tijd te hoog/laag — dimensionering is minder precies.";
  }
  if (r.startsWith("Fresh data, calibrated forecast")) {
    return "Actuele data, gekalibreerde voorspelling, batterij reageert — niets houdt dit plan tegen.";
  }
  if (r.startsWith("Data quality is currently")) {
    return "Datakwaliteit beperkt het planvertrouwen nu.";
  }
  // Already Dutch (or unknown locale) — show as-is only if it does not look like EN API copy.
  if (
    /\b(the|your|for|with|from|battery|learning|safety|fresh|solar|tonight|target|house|running|watching|needs|attention|still|fallback|stale|plan)\b/i.test(
      r,
    )
  ) {
    return null;
  }
  return r;
}


/** B-102: "More about your home" toggle + nested More-body sections — scannable, not a dump. */
export const HOME_MORE_NEST = localized({
  nl: {
    toggle: "Meer van je huis",
    strategy: "Strategie",
    manual: "Handmatig",
    car: "Auto",
  },
  en: {
    toggle: "More about your home",
    strategy: "Strategy",
    manual: "Manual",
    car: "Car",
  },
});

/** Resident must-charge override (#322). Copy is fixed — tests and the API share these strings. */
export const MUST_CHARGE_OVERRIDE = {
  title: "Vul de batterij vóór een tijdstip",
  hint: "Tijdelijk laden voor gasten, vorst of piekangst. Stopt vanzelf op het tijdstip of zodra het doel bereikt is.",
  targetLabel: "Doelpercentage",
  hourLabel: "Klaar vóór",
  submit: "Vul de batterij",
  cancel: "Annuleer",
  watchOnly: "alleen kijken — niet uitgevoerd",
  active: (pct: number, hhmm: string) => `Vul tot ${pct}% vóór ${hhmm}`,
} as const;

export const HOME_TILE = localized({
  nl: {
    sectionAria: "Tot nu toe vandaag",
    staleUpdated: "Verouderd · Bijgewerkt",
    solarScore: {
      label: "Eigen zon gebruikt",
      title: "Deel van je zonnestroom dat je vandaag zelf gebruikte (in plaats van terugleverde)",
      unavailable: "Eigen zonnegebruik niet beschikbaar",
    },
    soc: {
      label: "Batterijniveau",
      title: "Batterijniveau nu",
      unavailable: "Batterijniveau niet beschikbaar",
    },
    savings: {
      label: "Bespaard",
      title: "Besparing vandaag",
      /** B-100: calm measuring value on the tile (not a bare em dash). */
      measuringShort: "Nog meten",
      measuring: "Besparing vandaag: nog meten",
      /** B-100: calm framing when measured savings are ≤ €0 — never alarm copy. */
      noBenefit: "Nog geen voordeel",
      unavailable: "Besparing vandaag niet beschikbaar",
      /** Measuring, but the plan has an estimate: show it, clearly as an expectation. */
      expectedShort: (eur: string) => `≈ ${eur} verwacht`,
      expectedTitle: "Besparing vandaag: nog meten — dit is de verwachting van het plan",
    },
    gridImport: {
      label: "Ingekocht",
      title: (kwh: string) => `Stroom van het net vandaag: ${kwh}`,
      unavailable: "Inkoop vandaag niet beschikbaar",
      costLabel: "Stroomkosten",
      earnedBack: (eur: string) => `${eur} terug`,
      costTitle: (kwh: string | null) =>
        `Netto vandaag: inkoop min teruglevering${kwh ? ` · ${kwh} van het net` : ""}`,
    },
  },
  en: {
    sectionAria: "Today so far",
    staleUpdated: "Out of date · Updated",
    solarScore: {
      label: "Own solar used",
      title: "Share of your solar power you used yourself today (instead of exporting it)",
      unavailable: "Own solar use unavailable",
    },
    soc: {
      label: "Battery level",
      title: "Battery level now",
      unavailable: "Battery level unavailable",
    },
    savings: {
      label: "Saved",
      title: "Savings today",
      measuringShort: "Still measuring",
      measuring: "Savings today: still measuring",
      noBenefit: "No benefit yet",
      unavailable: "Savings today unavailable",
      expectedShort: (eur: string) => `≈ ${eur} expected`,
      expectedTitle: "Savings today: still measuring — this is the plan's expectation",
    },
    gridImport: {
      label: "Bought",
      title: (kwh: string) => `Power from the grid today: ${kwh}`,
      unavailable: "Purchases today unavailable",
      costLabel: "Power cost",
      earnedBack: (eur: string) => `${eur} back`,
      costTitle: (kwh: string | null) =>
        `Net today: purchases minus export${kwh ? ` · ${kwh} from the grid` : ""}`,
    },
  },
});

export const HOME_EVENING_PEAK = localized({
  nl: {
    trustMarker: "Batterij dekt de avondpiek",
    chancePrefix: "Kans dat de batterij de avondpiek dekt:",
    uncalibratedSuffix: " (standaardbanden tot er meer voorspellingsgeschiedenis is)",
  },
  en: {
    trustMarker: "Battery covers the evening peak",
    chancePrefix: "Chance the battery covers the evening peak:",
    uncalibratedSuffix: " (default bands until there is more forecast history)",
  },
});

/** The plan's quiet confirmations arrive as fixed English API strings (ems/web/api.py
 *  `_trust_markers`); show them in the UI language. Unknown markers pass through unchanged. */
const TRUST_MARKER_NL: Record<string, string> = {
  "Reserve respected": "Reserve blijft staan",
  "On track for tonight's target": "Op schema voor vanavond",
  "No grid top-up needed": "Geen bijladen van het net nodig",
  "Battery covers the evening peak": "Batterij dekt de avondpiek",
};

export function trustMarkerLabel(marker: string): string {
  return currentLang() === "nl" ? (TRUST_MARKER_NL[marker] ?? marker) : marker;
}

/** PlanStory legend / header / axis / tip chrome (B-98). Chart geometry unchanged. */
export const HOME_PLAN_STORY = localized({
  nl: {
    recentReview: "Laatste 3 uur",
    recordedBattery: "Gemeten",
    forecastBattery: "Voorspelling",
    unavailable: "Batterijplan niet beschikbaar.",
    plannedWith: "Gepland met",
    now: "nu",
    nowPrice: (price: string) => `nu · ${price}`,
    bandCheap: (from: string, to: string) => `goedkoop ${from}–${to}`,
    bandExpensive: (from: string, to: string) => `duur ${from}–${to}`,
    legendCheap: "Goedkope uren",
    legendExpensive: "Dure uren",
    tipRecorded: "gemeten",
    tipForecast: "voorspelling",
    tipBattery: "Batterijniveau",
    tipPrice: "Prijs",
    tipSolar: "Zon",
    tipAction: "Actie",
    tipGridFlow: "Netstroom",
    tipImport: "invoer",
    tipExport: "uitvoer",
    loading: "Batterijplan wordt geladen.",
    labelPrefix: "Batterijplan:",
    noRecordedData: "Geen gemeten data",
    noForecastData: "Geen voorspelling",
    batteryAtNow: (pct: number) => `Batterij nu op ${pct}%.`,
    batteryUnavailable: "Batterijniveau niet beschikbaar.",
    nightTarget: (pct: number, by: string) =>
      `Nachtdoel ${pct}%${by ? ` om ${by}` : ""}.`,
    minReserve: (pct: number) => `Minimumreserve ${pct}%.`,
    priceRange: (min: string, max: string) => `Prijs ${min}–${max}`,
    solarRange: (maxW: string) => `Zon 0–${maxW} W`,
    reserveLabel: (pct: number) => `reserve ${pct}%`,
    targetLabel: (pct: number) => `doel ${pct}%`,
    /** B-102: subtle left-gutter SoC scale hint (not a second chart). */
    socScale: (pct: number) => `${pct}%`,
  },
  en: {
    recentReview: "Last 3 hours",
    recordedBattery: "Measured",
    forecastBattery: "Forecast",
    unavailable: "Battery plan unavailable.",
    plannedWith: "Planned with",
    now: "now",
    nowPrice: (price: string) => `now · ${price}`,
    bandCheap: (from: string, to: string) => `cheap ${from}–${to}`,
    bandExpensive: (from: string, to: string) => `expensive ${from}–${to}`,
    legendCheap: "Cheap hours",
    legendExpensive: "Expensive hours",
    tipRecorded: "measured",
    tipForecast: "forecast",
    tipBattery: "Battery level",
    tipPrice: "Price",
    tipSolar: "Solar",
    tipAction: "Action",
    tipGridFlow: "Grid flow",
    tipImport: "import",
    tipExport: "export",
    loading: "Loading battery plan.",
    labelPrefix: "Battery plan:",
    noRecordedData: "No measured data",
    noForecastData: "No forecast",
    batteryAtNow: (pct: number) => `Battery at ${pct}% now.`,
    batteryUnavailable: "Battery level unavailable.",
    nightTarget: (pct: number, by: string) =>
      `Night target ${pct}%${by ? ` by ${by}` : ""}.`,
    minReserve: (pct: number) => `Minimum reserve ${pct}%.`,
    priceRange: (min: string, max: string) => `Price ${min}–${max}`,
    solarRange: (maxW: string) => `Solar 0–${maxW} W`,
    reserveLabel: (pct: number) => `reserve ${pct}%`,
    targetLabel: (pct: number) => `target ${pct}%`,
    socScale: (pct: number) => `${pct}%`,
  },
});

/** #330 / F-18: Home plan label when committed grid charge was sized on a real P10. */
export const COMMIT_SOLAR_P10_LABEL =
  "Lading gedimensioneerd op P10 (voorzichtige zon)";

/** #315 / F-02+F-31: Home tile when EMS cannot grid-buy (empty buy pool). */
export const HOME_MUST_CHARGE = localized({
  nl: {
    title: "Voorzorgslading",
  },
  en: {
    title: "Precautionary charge",
  },
});

export const HOME_WHY_NOT_BUY = localized({
  nl: {
    title: "Waarom niet kopen?",
    noChanceInHorizon: "Geen koopmoment in de prijzen van vandaag/morgen",
    maxBuy: (eur: string) => `Max inkoopprijs ${eur}`,
    residentLimit: (eur: string) => `Jouw limiet ${eur}`,
    cheapest: (time: string, eur: string) => `Goedkoopste moment ${time} (${eur})`,
    shortfall: (kwh: string) => `Tekort ${kwh}`,
    nextChance: (time: string) => `Volgende kans ${time}`,
  },
  en: {
    title: "Why not buy?",
    noChanceInHorizon: "No buying moment in today's/tomorrow's prices",
    maxBuy: (eur: string) => `Max buy price ${eur}`,
    residentLimit: (eur: string) => `Your limit ${eur}`,
    cheapest: (time: string, eur: string) => `Cheapest moment ${time} (${eur})`,
    shortfall: (kwh: string) => `Shortfall ${kwh}`,
    nextChance: (time: string) => `Next chance ${time}`,
  },
});

/** Plan/control SoC floor copy (#310 / audit F-16a). */
export const HOME_BATTERY_FLOOR = localized({
  nl: {
    line: (effective: number, reserveSetting: number, deviceMin: number) => {
      const eff = Math.round(effective);
      const dev = Math.round(deviceMin);
      const res = Math.round(reserveSetting);
      const reserveNote = eff === res && res > dev ? " (jouw reserve)" : "";
      return `Vloer ${eff}%${reserveNote} · apparaat ≥ ${dev}%`;
    },
    belowReserve: "Onder je reserve",
  },
  en: {
    line: (effective: number, reserveSetting: number, deviceMin: number) => {
      const eff = Math.round(effective);
      const dev = Math.round(deviceMin);
      const res = Math.round(reserveSetting);
      const reserveNote = eff === res && res > dev ? " (your reserve)" : "";
      return `Floor ${eff}%${reserveNote} · device ≥ ${dev}%`;
    },
    belowReserve: "Below your reserve",
  },
});

export function isBelowReserveSoc(
  socPct: number | null | undefined,
  reserveSettingSoc: number,
): boolean {
  return socPct != null && socPct < reserveSettingSoc;
}

/**
 * PlanStory action ribbon / legend labels (B-98). Aligned with decisionWhy "Nu: …" vocabulary
 * where the same action appears (laden / zelfconsumptie / vasthouden).
 */
export const PLAN_ACTION_META = localized<Record<
  "solar_charge" | "grid_charge" | "discharge" | "self_consume" | "hold" | "idle",
  { label: string; phrase: string }
>>({
  nl: {
    solar_charge: {
      label: "Laden van zonnepanelen",
      phrase: "Laadt van zonnepanelen",
    },
    grid_charge: {
      label: "Laden van het net",
      phrase: "Laadt van het net",
    },
    discharge: {
      label: "Zelfconsumptie",
      phrase: "Voedt de woning",
    },
    self_consume: {
      label: "Zelfconsumptie",
      phrase: "Zelfconsumptie",
    },
    hold: {
      label: "Vasthouden",
      phrase: "Houdt vast",
    },
    idle: {
      label: "Inactief",
      phrase: "Staat stil",
    },
  },
  en: {
    solar_charge: {
      label: "Charging from solar",
      phrase: "Charging from solar",
    },
    grid_charge: {
      label: "Charging from the grid",
      phrase: "Charging from the grid",
    },
    discharge: {
      label: "Self-consumption",
      phrase: "Powering the house",
    },
    self_consume: {
      label: "Self-consumption",
      phrase: "Self-consumption",
    },
    hold: {
      label: "Holding",
      phrase: "Holding",
    },
    idle: {
      label: "Idle",
      phrase: "Idle",
    },
  },
});

/** Night-reserve Settings + PlanStory copy (#335, audit F-27 / F-34). Dutch; no "SoC" in UI. */
export const HOME_NIGHT_RESERVE = localized({
  nl: {
    learnedTonight: (kwh: number) => `Geleerd vannacht ≈ ${kwh.toFixed(1)} kWh`,
    learnedUnavailable: "Geleerd vannacht: nog onvoldoende meetdata.",
    configuredAside: (kwh: number) => `Jouw instelling: ${kwh.toFixed(1)} kWh`,
    exampleHours: (reserveKwh: number, hours: number) =>
      `Bij een nacht van 12 uur houdt ${reserveKwh.toFixed(1)} kWh nacht-reserve het huis nog ongeveer ${hours} uur aan.`,
    minReserveExplainer:
      "Minimumreserve is je noodrem — EMS laat de batterij hier niet onder zakken. "
      + "Nacht-reserve is extra comfort bovenop het verwachte nachtverbruik.",
    /** EMS-42: winter arbitrage does not size from night_reserve_kwh. */
    winterInactiveExplainer:
      "In de winterstrategie bepaalt EMS de laadhoeveelheid uit piekverbruik plus de "
      + "minimumreserve — niet uit nacht-reserve. Deze instelling geldt weer bij de "
      + "zomerstrategie (nachtcomfort) en blijft bewaard.",
    winterCardLabel: "Nacht-reserve",
    winterCardBadge: "Winter",
    overrideBadge: "Instelling overschrijft geleerd",
    planReason: (configured: number, learned: number) =>
      `Je nacht-reserve staat op ${configured.toFixed(1)} kWh; we verwachten vannacht ongeveer `
      + `${learned.toFixed(1)} kWh nodig te hebben.`,
  },
  en: {
    learnedTonight: (kwh: number) => `Learned tonight ≈ ${kwh.toFixed(1)} kWh`,
    learnedUnavailable: "Learned tonight: not enough measurements yet.",
    configuredAside: (kwh: number) => `Your setting: ${kwh.toFixed(1)} kWh`,
    exampleHours: (reserveKwh: number, hours: number) =>
      `On a 12-hour night, ${reserveKwh.toFixed(1)} kWh of night reserve keeps the house running for about ${hours} more hours.`,
    minReserveExplainer:
      "The minimum reserve is your emergency brake — EMS never lets the battery drop below it. "
      + "Night reserve is extra comfort on top of the expected overnight use.",
    winterInactiveExplainer:
      "In the winter strategy EMS sizes the charge from peak use plus the "
      + "minimum reserve — not from night reserve. This setting applies again with the "
      + "summer strategy (night comfort) and is kept.",
    winterCardLabel: "Night reserve",
    winterCardBadge: "Winter",
    overrideBadge: "Setting overrides learned",
    planReason: (configured: number, learned: number) =>
      `Your night reserve is ${configured.toFixed(1)} kWh; we expect to need about `
      + `${learned.toFixed(1)} kWh tonight.`,
  },
});

/** True when night-reserve UI should be editable / advice-bearing (summer path). */
export function nightReserveUiActive(
  strategyActive: string | null | undefined,
): boolean {
  return strategyActive !== "winter";
}

/** Typical sunset→sunrise span for the comfort-hours example (matches overnight_load semantics). */
export const NIGHT_RESERVE_COMFORT_HOURS = 12;

export function nightReserveComfortHours(
  nightReserveKwh: number,
  overnightLoadKwh: number,
  nightHours = NIGHT_RESERVE_COMFORT_HOURS,
): number | null {
  if (
    !Number.isFinite(nightReserveKwh) || nightReserveKwh < 0 ||
    !Number.isFinite(overnightLoadKwh) ||
    overnightLoadKwh <= 0 ||
    !Number.isFinite(nightHours) || nightHours <= 0
  ) {
    return null;
  }
  const hourly = overnightLoadKwh / nightHours;
  if (hourly <= 0) return null;
  return Math.round(nightReserveKwh / hourly);
}

/** True when configured night-reserve kWh differs from learned overnight need by more than `threshold`. */
export function nightReserveOverridesLearned(
  configuredKwh: number,
  learnedKwh: number | null | undefined,
  threshold = 0.25,
): boolean {
  if (learnedKwh == null || !Number.isFinite(learnedKwh) || learnedKwh < 0 ||
      !Number.isFinite(configuredKwh) || configuredKwh < 0) {
    return false;
  }
  if (learnedKwh === 0) return configuredKwh > 0;
  return Math.abs(configuredKwh - learnedKwh) / learnedKwh > threshold;
}

export function learnedNightKwhFromAdvice(
  nightDemandKwh: number | null | undefined,
): number | null {
  if (nightDemandKwh == null || !Number.isFinite(nightDemandKwh) || nightDemandKwh < 0) return null;
  return nightDemandKwh;
}

/** Home banner + chip note when alert `charge_blocked_by_cap` is present (#316, audit F-01b). */
export const CHARGE_BLOCKED_BY_CAP = localized({
  nl: {
    banner: "Geplande lading geblokkeerd door de schakellimiet",
    chipNote: "Geplande lading geblokkeerd door de schakellimiet",
  },
  en: {
    banner: "Planned charge blocked by the switch limit",
    chipNote: "Planned charge blocked by the switch limit",
  },
});

/** #341 / audit F-11 — export model confirmation banner (Home + Settings, not topbar). */
export const EXPORT_MODEL_BANNER = localized({
  nl: {
    title: "Saldering stopt op 1 januari 2027",
    titleAfter: "Hoe krijg je betaald voor teruglevering?",
    body:
      "Tot 1 januari telt teruggeleverde stroom weg tegen je verbruik. Daarna betaalt je " +
      "leverancier een lagere terugleververgoeding. We stappen op 1 januari vanzelf over. " +
      "Kies hoe we nu al moeten rekenen.",
    bodyAfter:
      "Saldering is gestopt. Kies hoe je leverancier teruglevering betaalt. Het bedrag van een " +
      "vaste vergoeding stel je in bij Instellingen, onder Prijzen.",
    saldering: "Ik saldeer nog tot 1 januari",
    from2027: "Dynamisch: beursprijs min belasting",
    fixed: "Vaste vergoeding per kWh",
    endedError: "Saldering is op 1 januari 2027 gestopt. Kies dynamisch of een vaste vergoeding.",
    saving: "Opslaan…",
  },
  en: {
    title: "Net metering ends on 1 January 2027",
    titleAfter: "How are you paid for export?",
    body:
      "Until 1 January, exported power nets against what you use. After that your supplier " +
      "pays a lower feed-in price. We switch by ourselves on 1 January. Choose how we should " +
      "value export now.",
    bodyAfter:
      "Net metering has ended. Choose how your supplier pays for export. Set the amount of a " +
      "fixed tariff in Settings, under Prices.",
    saldering: "I net-meter until 1 January",
    from2027: "Dynamic: spot price minus tax",
    fixed: "Fixed price per kWh",
    endedError: "Net metering ended on 1 January 2027. Choose dynamic or a fixed price.",
    saving: "Saving…",
  },
});

/** Net metering ends on this local date (ems/saldering.py SALDERING_END). */
export const SALDERING_END = new Date(2027, 0, 1);

export function salderingEnded(today: Date = new Date()): boolean {
  return today.getTime() >= SALDERING_END.getTime();
}

/** Mismatch hint using digest/finance assumptions only — no invented euro amounts. */
export function exportModelMismatchWarning(exportPriceModel: string): string | null {
  if (currentLang() === "en") {
    if (exportPriceModel === "spot_minus_tax") {
      return (
        "The current model follows 2027 — savings and trading may value export lower " +
        "than net metering while you still use net metering."
      );
    }
    if (exportPriceModel === "net_metering") {
      return (
        "The current model follows net metering. We switch to the new export value by ourselves " +
        "on 1 January 2027."
      );
    }
    return null;
  }
  if (exportPriceModel === "spot_minus_tax") {
    return (
      "Het huidige model volgt 2027 — besparingen en handel kunnen export lager waarderen " +
      "dan bij saldering zolang je nog saldeert."
    );
  }
  if (exportPriceModel === "net_metering") {
    return (
      "Het huidige model volgt saldering. We stappen op 1 januari 2027 vanzelf over op de " +
      "nieuwe terugleverwaarde."
    );
  }
  return null;
}

/** Week digest panel — load/error copy (#369 INS-01). */
export const WEEK_DIGEST = localized({
  nl: {
    sectionTitle: "Je week",
    loadError: "De weeksamenvatting kon niet worden geladen.",
    retry: "Opnieuw",
    chooseWeek: "Kies een week",
    prevWeek: "Vorige week",
    nextWeek: "Volgende week",
    savedThisWeek: "bespaard deze week",
    selfSufficient: "zelfvoorzienend",
    fromSun: "van de zon",
    adjustments: "batterij-aanpassingen",
    actionsTitle: (switches: number, soaks: number, overrides: number) =>
      `${switches} moduswissels · ${soaks} betaald om te laden · ${overrides} handmatig`,
    bestDay: (date: string, eur: string) => `Beste dag: ${date} (${eur})`,
    measured: (n: number, total: number) => `${n} van ${total} dagen gemeten`,
  },
  en: {
    sectionTitle: "Your week",
    loadError: "The weekly summary couldn't be loaded.",
    retry: "Retry",
    chooseWeek: "Choose a week",
    prevWeek: "Previous week",
    nextWeek: "Next week",
    savedThisWeek: "saved this week",
    selfSufficient: "self-sufficient",
    fromSun: "from the sun",
    adjustments: "battery adjustments",
    actionsTitle: (switches: number, soaks: number, overrides: number) =>
      `${switches} battery mode changes · ${soaks} paid-to-charge · ${overrides} manual`,
    bestDay: (date: string, eur: string) => `Best day: ${date} (${eur})`,
    measured: (n: number, total: number) => `${n} of ${total} days measured`,
  },
});

/** Onboarding checklist (#369 SETP-02). */
export const SETUP_CHECKLIST = {
  loading: "Laden…",
  retry: "Opnieuw proberen",
} as const;

/** Audit log (#369 AUD-01 error slice). */
export const AUDIT_VIEW = {
  loadError: "Het wijzigingslog kon niet worden geladen.",
  retry: "Opnieuw",
} as const;

/** Week digest: negative savings days (audit F-49 / #325). */
export const WEEK_DIGEST_NEGATIVE_DAY = localized({
  nl: {
    sectionTitle: "Dagen met verlies",
    unknownCause: "Oorzaak niet te bepalen",
    expandDay: (date: string) => `Waarom verlies op ${date}?`,
    settingHint: {
      grid_charge_cost: "Tip: controleer of netladen / winter- of zomer-top-up nodig was.",
      ev_import_during_hold:
        "Tip: EV-laden tijdens vasthouden — kijk naar het laadschema en de auto-instellingen.",
      expensive_peak_import:
        "Tip: piekimport — nachtreserve en laadvensters beïnvloeden wanneer de batterij helpt.",
      low_spread:
        "Tip: bij krappe spreads laadt EMS soms niet — drempel staat bij Planner-instellingen.",
      low_spread_spaarvloer:
        "Tip: pas de spaarvloer (Min. verwachte besparing per dag) aan als je meer/minder handel wilt.",
    },
  },
  en: {
    sectionTitle: "Days with a loss",
    unknownCause: "Cause can't be determined",
    expandDay: (date: string) => `Why a loss on ${date}?`,
    settingHint: {
      grid_charge_cost: "Tip: check whether grid charging / winter or summer top-up was needed.",
      ev_import_during_hold:
        "Tip: EV charging while holding — look at the charging schedule and car settings.",
      expensive_peak_import:
        "Tip: peak import — night reserve and charge windows affect when the battery helps.",
      low_spread:
        "Tip: with tight spreads EMS sometimes doesn't charge — the threshold is in Planner settings.",
      low_spread_spaarvloer:
        "Tip: adjust the savings floor (Min. expected savings per day) if you want more/less trading.",
    },
  },
});

export function digestEurNl(v: number): string {
  return eur(v);
}

/** Daily grid-charge ceiling in Settings → Strategy (#317, audit F-03 / F-32). */
export const DAILY_GRID_CHARGE_CAP = {
  label: "Max. netinkoop per dag",
  help:
    "Hard plafond: EMS koopt per lokale dag nooit meer dan dit aantal kWh van het net voor de batterij. "
    + "Laden bij een negatieve prijs telt mee. De teller gaat om middernacht (lokale tijd) weer naar nul.",
  reason: (capKwh: number) => `Dagplafond ${capKwh} kWh bereikt`,
} as const;

/** #337 / audit F-36 — one-click solar confidence from the week digest. */
export const WEEK_DIGEST_APPLY = localized({
  nl: {
    button: (pct: number) => `Pas ${pct}% toe`,
    readonly: "Alleen-lezen: een reader kan deze instelling niet wijzigen.",
    saved: "Opgeslagen. Het volgende plan gebruikt deze waarde.",
    failed: "Opslaan mislukt — de instelling is niet gewijzigd.",
  },
  en: {
    button: (pct: number) => `Apply ${pct}%`,
    readonly: "Read-only: a reader can't change this setting.",
    saved: "Saved. The next plan uses this value.",
    failed: "Saving failed — the setting wasn't changed.",
  },
});

/** #337 / audit F-38 — apply what-if overrides live after an old→new confirmation. */
export const WHATIF_APPLY_LIVE = localized({
  nl: {
    button: "Gebruik deze knoppen live",
    title: "Deze instellingen live gebruiken?",
    confirm: "Bevestigen",
    cancel: "Annuleren",
    readonly: "Alleen-lezen: een reader kan deze instellingen niet live zetten.",
    saved: "Opgeslagen. Het volgende plan gebruikt deze waarden.",
    failed: "Opslaan mislukt — er is niets gewijzigd.",
    loading: "Huidige waarden ophalen…",
  },
  en: {
    button: "Use these settings live",
    title: "Use these settings live?",
    confirm: "Confirm",
    cancel: "Cancel",
    readonly: "Read-only: a reader can't put these settings live.",
    saved: "Saved. The next plan uses these values.",
    failed: "Saving failed — nothing was changed.",
    loading: "Fetching current values…",
  },
});

/** Resident max purchase price (#324, audit F-15). */
export const MAX_BUY_PRICE_CAP = {
  label: "Max. inkoopprijs",
  help:
    "Nooit van het net laden boven deze prijs. 0 = automatisch: EMS berekent zelf de economische "
    + "koopgrens uit piek, rendement, slijtage en risico.",
  residentLimit: (eur: string) => `Jouw limiet ${eur}`,
} as const;

/**
 * #364 — save-bar consequence before Watch only goes off or operational goes on.
 * Pulled forward from the Apply & restart dialog: control is allowed, only after
 * restart, and a restart can abort an active charge window.
 */
export const CONTROL_ARM_CONSEQUENCE =
  "EMS mag daarna de batterij aansturen. Dat wordt pas actief na een herstart. "
  + "Een herstart geeft de batterij terug aan automatisch zelfgebruik en breekt een lopend laadvenster af.";

export const CONTROL_ARM_CONFIRM_TITLE = "Sturen toestaan?";
export const CONTROL_ARM_CONFIRM_LABEL = "Opslaan en sturen toestaan";
export const CONTROL_ARM_CONFIRM_CANCEL = "Annuleren";

/** Visible badge / save line instead of the `restart_pending` token (#364). */
export const RESTART_PENDING_LABEL = "Wacht op herstart";

/** Control & safety section hint — no dry_run / mock jargon in the visible text (#364). */
export const CONTROL_SECTION_HINT =
  "Safety limits and arming. Set your main fuse here — until confirmed, System shows a Check "
  + "and EMS keeps the conservative 1×25 A ceiling. Watch only / Let the system control need "
  + "Apply & restart — saved ≠ live until then. A demo setup, or a file that forces watch-only, "
  + "still always wins over these toggles. Other control knobs apply as soon as you save (active now).";

/**
 * #364 SYS-01 — one Dutch sentence for a blocked run mode. File-level tokens stay behind Meer.
 */
export const MODE_BLOCK_RECOVERY = {
  sentence:
    "EMS stuurt de batterij nu niet: zet Alleen kijken uit onder Control & safety en herstart, "
    + "of zet ‘Let the system control the battery’ uit als je wilt blijven kijken.",
  more:
    "Alleen kijken uitzetten kan alleen een beheerder, en pas als de controles onder Live gaan "
    + "allemaal groen zijn. Staat er in config.yaml dev.mode: mock/replay of control.dry_run: "
    + "true, dan blijft deze computer vergrendeld op alleen kijken — haal die regels weg en doe "
    + "Apply & restart (yaml en Control-toggles worden niet hot-reload).",
} as const;

/** TRD-02 (#367) — battery test card copy and gate helpers (Trading.tsx). */
export const TRADING_TEST_BATTERY = {
  consequence:
    "De batterij ontlaadt ongeveer 2 minuten op maximaal vermogen, tot aan de reservevloer.",
  startLabel: "Start test",
  confirmHint:
    "Bevestig de proefontlading. Dit bewapent live handel niet. Geweigerd als de auto gaat laden "
    + "vóór je bevestigt.",
  defaultBlockReason: "Test niet beschikbaar — schrijven of sensorgegevens geblokkeerd.",
} as const;

export type TradingTestGateStatus = {
  writes_allowed: boolean;
  block_reason: string | null;
  test_battery_allowed?: boolean;
  test_battery_block_reason?: string | null;
};

/** Mirrors GET /api/trading test gate — UI only; server stays authoritative. */
export function tradingTestBlockedByStatus(s: TradingTestGateStatus): boolean {
  return (
    s.test_battery_allowed === false
    || (!s.writes_allowed && s.test_battery_allowed === undefined)
  );
}

export function tradingTestBlockReason(s: TradingTestGateStatus): string {
  return (
    s.test_battery_block_reason
    || s.block_reason
    || TRADING_TEST_BATTERY.defaultBlockReason
  );
}

/** Show block copy only when the status gate is closed — not when busy alone disables the button. */
export function tradingTestShowBlockReason(s: TradingTestGateStatus): boolean {
  return !s.writes_allowed || tradingTestBlockedByStatus(s);
}

export function tradingTestStartDisabled(
  s: TradingTestGateStatus,
  opts: { canOperate: boolean; busy: boolean; probeActive?: boolean },
): boolean {
  if (!opts.canOperate || opts.busy || opts.probeActive) return true;
  if (!s.writes_allowed) return true;
  return tradingTestBlockedByStatus(s);
}

/** In-app go-live gate: why POST /api/settings refused to turn control on (403 / 409). */
export const GO_LIVE_SAVE_REFUSED = localized({
  nl: {
    adminOnly:
      "Alleen een beheerder die met een wachtwoord is ingelogd kan de batterijsturing aanzetten.",
    notReady:
      "Nog niet klaar om de batterij te sturen. Bekijk Beheer → Live gaan voor wat er nog ontbreekt.",
  },
  en: {
    adminOnly: "Only an admin signed in with a password can turn on battery control.",
    notReady: "Not ready to control the battery yet. See Manage → Go live for what's still missing.",
  },
});

/** Homeowner review gap 5 — optional purchase price + install date (Settings → Battery). */
export const PAYBACK_FIELDS = localized({
  nl: {
    "battery.purchase_eur": {
      label: "Aankoopprijs (optioneel)",
      help: "Wat de batterij zelf kostte, zonder installatie. Alleen gebruikt voor de terugverdientijd en om de slijtagekosten per kWh te controleren. 0 = niet ingevuld.",
    },
    "battery.install_date": {
      label: "Geïnstalleerd op (optioneel)",
      help: "De dag dat de batterij is geïnstalleerd (JJJJ-MM-DD). Besparingen tellen vanaf deze dag, of vanaf de eerste dag dat EMS draaide als dat later is.",
    },
  },
  en: {
    "battery.purchase_eur": {
      label: "Purchase price (optional)",
      help: "What the battery itself cost you, without installation. Only used to show a payback range and to check the wear cost per kWh. 0 = not entered.",
    },
    "battery.install_date": {
      label: "Installed on (optional)",
      help: "The day the battery was installed (YYYY-MM-DD). Savings count from this day, or from the first day EMS ran if that is later.",
    },
  },
});
