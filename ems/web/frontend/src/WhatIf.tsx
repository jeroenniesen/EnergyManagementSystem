// "What if?" scenario simulator (BACKLOG B-73) + the counterfactual savings header line (B-69).
// Sits on the Kansen (opportunities) view (see Opportunities.tsx): presets are replayed against
// the SAME engine (ems/replay.py, B-77) the planner itself is graded against. POST /api/whatif
// stays a pure simulation (see its "simulation": true field and ems/web/routes/whatif.py).
// A separate explicit action, "Gebruik deze knoppen live", can write those same allow-listed
// overrides through POST /api/settings after a confirmation dialog that shows old → new
// (#337 / F-38). Nothing is written until that confirm. The simulation badge stays, because
// running a preset still changes nothing by itself.
import { useEffect, useState } from "react";

import { WHATIF_APPLY_HEADER, whatifLiveSettingsBody } from "./applyLive";
import { apiFetch } from "./auth";
import { eur } from "./format";
import { locale, localized } from "./i18n";
import { WHATIF_APPLY_LIVE } from "./labels";

const T = localized({
  nl: {
    aria: "Wat-als-simulator",
    title: "Wat als?",
    badge: "simulatie — er verandert niets",
    windowAria: "Simulatieperiode",
    presetsAria: "Voorbeeldscenario's",
    dayShort: (d: number) => `${d}d`,
    loading: "Geschiedenis wordt opnieuw afgespeeld — dit kan even duren…",
    error: "Die simulatie lukte nu niet — probeer het zo nog eens.",
    current: "huidige instellingen",
    withChange: "met deze wijziging",
    dayByDay: "Per dag",
    colDay: "Dag",
    colCurrent: "Nu",
    colChange: "Met wijziging",
    noForecast: (n: number, label: string) =>
      `Geen solarverwachting bewaard voor ${n} ${n === 1 ? "gemeten dag" : "gemeten dagen"} — "${label}" is niet te simuleren zonder dezelfde verwachting die het plan gebruikte.`,
    notEnough: (label: string) => `Nog niet genoeg geschiedenis om "${label}" te simuleren.`,
    window: (n: number) => `over de laatste ${n} ${n === 1 ? "gemeten dag" : "gemeten dagen"}`,
    saved: (label: string, v: string, w: string) => `${label} had ≈ ${v} bespaard ${w}.`,
    cost: (label: string, v: string, w: string) => `${label} had ≈ ${v} meer gekost ${w}.`,
    same: (label: string, w: string) => `${label} had vrijwel niets uitgemaakt ${w}.`,
    cfGap: (n: number) =>
      `Geen solarverwachting bewaard voor ${n} ${n === 1 ? "gemeten dag" : "gemeten dagen"} — vergelijken kan niet zonder dezelfde verwachting die het plan gebruikte.`,
    cfHeader: (n: number, vsNone: string, vsAuto: string) =>
      `De afgelopen ${n === 1 ? "gemeten dag" : `${n} dagen`} deed je opstelling het ${vsNone} beter dan zonder batterij en ${vsAuto} beter dan de standaardstand van de batterij.`,
    presets: {
      "cautious-forecast": "Voorzichtiger zonverwachting (60%)",
      "bigger-reserve": "Grotere reserve (30%)",
      "negative-prices": "Laden bij negatieve prijzen",
      "post-2027-export": "Terugleverregels na 2027",
    } as Record<string, string>,
  },
  en: {
    aria: "What if scenario simulator",
    title: "What if?",
    badge: "simulation — nothing is changed",
    windowAria: "Simulation window",
    presetsAria: "Preset scenarios",
    dayShort: (d: number) => `${d}d`,
    loading: "Replaying history — this can take a moment…",
    error: "Couldn't run that simulation right now — try again in a moment.",
    current: "current settings",
    withChange: "with this change",
    dayByDay: "Day by day",
    colDay: "Day",
    colCurrent: "Current",
    colChange: "With change",
    noForecast: (n: number, label: string) =>
      `No day-ahead solar forecast on file for ${n} measured day${n === 1 ? "" : "s"} — can't simulate "${label}" without the same forecast the plan used.`,
    notEnough: (label: string) => `Not enough recorded history yet to simulate "${label}".`,
    window: (n: number) => `over the last ${n} measured day${n === 1 ? "" : "s"}`,
    saved: (label: string, v: string, w: string) => `${label} would have saved ≈ ${v} ${w}.`,
    cost: (label: string, v: string, w: string) => `${label} would have cost ≈ ${v} more ${w}.`,
    same: (label: string, w: string) => `${label} would have made almost no difference ${w}.`,
    cfGap: (n: number) =>
      `No day-ahead solar forecast on file for ${n} measured day${n === 1 ? "" : "s"} — can't compare without the same forecast the plan used.`,
    cfHeader: (n: number, vsNone: string, vsAuto: string) =>
      `Over the last ${n === 1 ? "measured day" : `${n} days`} your setup beat no-battery by ${vsNone} and vendor-auto by ${vsAuto}.`,
    presets: {
      "cautious-forecast": "More cautious forecast (60%)",
      "bigger-reserve": "Bigger reserve (30%)",
      "negative-prices": "Charge on negative prices",
      "post-2027-export": "Post-2027 export model",
    } as Record<string, string>,
  },
});

type ScenarioTotals = { cost_eur: number | null; import_kwh: number; export_kwh: number };

type Counterfactual = {
  window: { start: string; end: string; days_requested: number } | null;
  days_used: number;
  days_skipped: number;
  /** Days skipped because the day-ahead solar forecast was missing (issue #132). */
  days_missing_forecast?: number;
  scenarios: Record<string, ScenarioTotals>;
  deltas: { planner_vs_no_battery: number | null; planner_vs_auto: number | null };
  note: string;
};

type PerDay = {
  date: string;
  baseline_eur: number | null;
  variant_eur: number | null;
  delta_eur: number | null;
};

type WhatIfResult = {
  simulation: true;
  days: number;
  days_used: number;
  days_skipped: number;
  days_missing_forecast?: number;
  overrides: Record<string, unknown>;
  baseline: { cost_eur: number | null };
  variant: { cost_eur: number | null };
  delta_eur: number | null;
  per_day: PerDay[];
  note: string;
};

export type Preset = { key: string; label: string; overrides: Record<string, unknown> };

// Four presets from the backlog card (BACKLOG B-73), each mapped onto ONE allow-listed knob
// (ems/web/routes/whatif.py's WHATIF_ALLOWED_KEYS) so every chip is a single, legible change.
// Labels are read at render time (presetLabel) so they follow the UI language.
const PRESETS: Preset[] = [
  {
    key: "cautious-forecast", label: "More cautious forecast (60%)",
    overrides: { "planner.solar_confidence": 60 },
  },
  {
    key: "bigger-reserve", label: "Bigger reserve (30%)",
    overrides: { "battery.min_reserve_soc": 30 },
  },
  {
    key: "negative-prices", label: "Charge on negative prices",
    overrides: { "planner.negative_price_soak": true },
  },
  {
    key: "post-2027-export", label: "Post-2027 export model",
    overrides: { "prices.export_price_model": "spot_minus_tax" },
  },
];

const DAY_OPTIONS = [7, 14, 30] as const;

function presetLabel(p: Preset): string {
  return T.presets[p.key] ?? p.label;
}

type SettingsSchemaRow = { key: string; label?: string };

type LiveConfirm = {
  overrides: Record<string, unknown>;
  current: Record<string, unknown>;
  schema: SettingsSchemaRow[];
};

function formatLiveValue(value: unknown): string {
  if (typeof value === "boolean") return value ? "true" : "false";
  if (typeof value === "number" && Number.isFinite(value)) return String(value);
  if (value == null || value === "") return "—";
  return String(value);
}

function settingLabel(schema: SettingsSchemaRow[], key: string): string {
  return schema.find((row) => row.key === key)?.label ?? key;
}

function verdict(
  preset: Preset,
  delta: number | null,
  daysUsed: number,
  daysMissingForecast = 0,
): string {
  const label = presetLabel(preset);
  if (daysUsed === 0 && daysMissingForecast > 0) return T.noForecast(daysMissingForecast, label);
  if (delta == null || daysUsed === 0) return T.notEnough(label);
  const window = T.window(daysUsed);
  if (delta > 0.005) return T.saved(label, eur(delta), window);
  if (delta < -0.005) return T.cost(label, eur(Math.abs(delta)), window);
  return T.same(label, window);
}

export function WhatIf({
  canOperate = true,
  initialPreset = null,
  onApplied,
}: {
  canOperate?: boolean;
  /** Opened from an opportunity: run this scenario straight away (still a simulation). */
  initialPreset?: Preset | null;
  /** Called after a confirmed live apply (Kansen refreshes its list). */
  onApplied?: () => void;
} = {}) {
  const [counterfactual, setCounterfactual] = useState<Counterfactual | null>(null);
  const [days, setDays] = useState<(typeof DAY_OPTIONS)[number]>(14);
  const [activePreset, setActivePreset] = useState<Preset | null>(null);
  const [result, setResult] = useState<WhatIfResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(false);
  const [confirm, setConfirm] = useState<LiveConfirm | null>(null);
  const [confirmBusy, setConfirmBusy] = useState(false);
  const [applyState, setApplyState] = useState<"idle" | "saving" | "saved" | "error">("idle");

  // Best-effort, like the other Insights sub-panels (FinanceSection, WeekDigest): the counterfactual
  // header is a bonus fact, never something the rest of the panel waits on or errors over.
  useEffect(() => {
    let alive = true;
    apiFetch("/api/counterfactual?days=14")
      .then((r) => (r.ok ? r.json() : null))
      .then((v: Counterfactual | null) => alive && setCounterfactual(v))
      .catch(() => alive && setCounterfactual(null));
    return () => {
      alive = false;
    };
  }, []);

  useEffect(() => {
    if (initialPreset) run(initialPreset, 14);
    // Run once per opened opportunity; `run` is stable enough for this one-shot.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialPreset]);

  const run = (preset: Preset, runDays: number) => {
    setActivePreset(preset);
    setResult(null);
    setError(false);
    setConfirm(null);
    setApplyState("idle");
    setLoading(true);
    apiFetch("/api/whatif", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ overrides: preset.overrides, days: runDays }),
    })
      .then((r) => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        return r.json();
      })
      .then((v: WhatIfResult) => setResult(v))
      .catch(() => setError(true))
      .finally(() => setLoading(false));
  };

  const openLiveConfirm = () => {
    if (!canOperate || !activePreset || confirmBusy) return;
    const overrides = whatifLiveSettingsBody(activePreset.overrides);
    if (!overrides) {
      setApplyState("error");
      return;
    }
    setConfirmBusy(true);
    setApplyState("idle");
    apiFetch("/api/settings")
      .then((r) => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        return r.json();
      })
      .then((body: { values?: Record<string, unknown>; schema?: SettingsSchemaRow[] }) => {
        setConfirm({
          overrides,
          current: body.values ?? {},
          schema: body.schema ?? [],
        });
      })
      .catch(() => setApplyState("error"))
      .finally(() => setConfirmBusy(false));
  };

  const confirmLive = () => {
    if (!canOperate || !confirm || applyState === "saving") return;
    const payload = whatifLiveSettingsBody(confirm.overrides);
    if (!payload) {
      setApplyState("error");
      return;
    }
    setApplyState("saving");
    apiFetch("/api/settings", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        [WHATIF_APPLY_HEADER]: "1",
      },
      body: JSON.stringify(payload),
    })
      .then((r) => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        setConfirm(null);
        setApplyState("saved");
        onApplied?.();
      })
      .catch(() => setApplyState("error"));
  };

  const cf = counterfactual;
  const cfMissingForecast = (cf?.days_missing_forecast ?? 0) > 0 && (cf?.days_used ?? 0) === 0;
  // Honest empty state when the planner comparison would have run without a day-ahead solar
  // forecast (deprecated forecast_snapshots / missing ledger rows) — never show a € delta that
  // planned as if there was no sun.
  const cfForecastGap =
    cfMissingForecast && cf
      ? T.cfGap(cf.days_missing_forecast ?? 0)
      : null;
  const cfHeader =
    !cfForecastGap &&
    cf &&
    cf.days_used > 0 &&
    cf.deltas.planner_vs_no_battery != null &&
    cf.deltas.planner_vs_auto != null
      ? T.cfHeader(cf.days_used, eur(cf.deltas.planner_vs_no_battery), eur(cf.deltas.planner_vs_auto))
      : null;

  return (
    <section className="whatif" data-testid="whatif-panel" aria-label={T.aria}>
      <div className="whatif-head">
        <h3 className="card-title flow-title">{T.title}</h3>
        <span className="whatif-badge" data-testid="whatif-badge">
          {T.badge}
        </span>
      </div>

      {cfForecastGap && (
        <p className="fin-caveat" data-testid="whatif-forecast-missing">
          {cfForecastGap}
        </p>
      )}
      {cfHeader && (
        <p className="whatif-counterfactual" data-testid="whatif-counterfactual">
          {cfHeader}
        </p>
      )}

      <div className="whatif-days" role="group" aria-label={T.windowAria}>
        {DAY_OPTIONS.map((d) => (
          <button
            key={d}
            type="button"
            className={`period-btn${days === d ? " period-active" : ""}`}
            data-testid={`whatif-days-${d}`}
            aria-pressed={days === d}
            onClick={() => {
              setDays(d);
              if (activePreset) run(activePreset, d);
            }}
          >
            {T.dayShort(d)}
          </button>
        ))}
      </div>

      <div className="whatif-presets" role="group" aria-label={T.presetsAria}>
        {PRESETS.map((p) => (
          <button
            key={p.key}
            type="button"
            className={`whatif-chip${activePreset?.key === p.key ? " whatif-chip-active" : ""}`}
            data-testid={`whatif-preset-${p.key}`}
            onClick={() => run(p, days)}
          >
            {presetLabel(p)}
          </button>
        ))}
      </div>

      {loading && (
        <p className="dist-msg" data-testid="whatif-loading" role="status">
          {T.loading}
        </p>
      )}
      {error && !loading && (
        <p className="fin-caveat" data-testid="whatif-error">
          {T.error}
        </p>
      )}

      {result && !loading && !error && activePreset && (
        <div className="whatif-result" data-testid="whatif-result">
          <p className="whatif-verdict" data-testid="whatif-verdict" role="status" aria-live="polite">
            {verdict(
              activePreset,
              result.delta_eur,
              result.days_used,
              result.days_missing_forecast ?? 0,
            )}
          </p>
          {result.days_used > 0 && (
          <div className="fin-tiles">
            <div className="fin-tile" data-testid="whatif-baseline">
              <div className="fin-val">
                {result.baseline.cost_eur == null ? "—" : eur(result.baseline.cost_eur)}
              </div>
              <div className="fin-name">{T.current}</div>
            </div>
            <div className="fin-tile" data-testid="whatif-variant">
              <div className="fin-val">
                {result.variant.cost_eur == null ? "—" : eur(result.variant.cost_eur)}
              </div>
              <div className="fin-name">{T.withChange}</div>
            </div>
          </div>
          )}
          {result.days_used > 0 && result.per_day.length > 0 && (
            <details className="chart-table" data-testid="whatif-per-day">
              <summary>{T.dayByDay}</summary>
              <div className="chart-table-scroll">
                <table>
                  <thead>
                    <tr>
                      <th>{T.colDay}</th>
                      <th>{T.colCurrent}</th>
                      <th>{T.colChange}</th>
                      <th>Δ</th>
                    </tr>
                  </thead>
                  <tbody>
                    {result.per_day.map((d) => (
                      <tr key={d.date}>
                        <td>{new Date(`${d.date}T00:00:00`).toLocaleDateString(locale(), { day: "numeric", month: "short" })}</td>
                        <td>{d.baseline_eur == null ? "—" : eur(d.baseline_eur)}</td>
                        <td>{d.variant_eur == null ? "—" : eur(d.variant_eur)}</td>
                        <td>{d.delta_eur == null ? "—" : eur(d.delta_eur)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
          )}

          <div className="whatif-apply">
            <button
              type="button"
              className="btn-primary"
              data-testid="whatif-apply-live"
              disabled={!canOperate || confirmBusy || applyState === "saving"}
              onClick={openLiveConfirm}
            >
              {WHATIF_APPLY_LIVE.button}
            </button>
            {!canOperate && (
              <p className="advisor-hint" data-testid="whatif-apply-readonly">
                {WHATIF_APPLY_LIVE.readonly}
              </p>
            )}
            {confirmBusy && (
              <p className="dist-msg" data-testid="whatif-apply-loading">
                {WHATIF_APPLY_LIVE.loading}
              </p>
            )}
            {confirm && canOperate && (
              <div
                className="override-confirm"
                role="dialog"
                aria-modal="true"
                aria-labelledby="whatif-apply-title"
                data-testid="whatif-apply-dialog"
                onKeyDown={(event) => {
                  if (event.key === "Escape" && applyState !== "saving") setConfirm(null);
                }}
              >
                <p className="override-confirm-title" id="whatif-apply-title">
                  {WHATIF_APPLY_LIVE.title}
                </p>
                <ul className="whatif-apply-diff">
                  {Object.keys(confirm.overrides).map((key) => (
                    <li key={key} data-testid={`whatif-apply-diff-${key}`}>
                      {settingLabel(confirm.schema, key)}: {formatLiveValue(confirm.current[key])}
                      {" → "}
                      {formatLiveValue(confirm.overrides[key])}
                    </li>
                  ))}
                </ul>
                <div className="override-controls">
                  <button
                    type="button"
                    className="btn-ghost"
                    data-testid="whatif-apply-cancel"
                    disabled={applyState === "saving"}
                    onClick={() => setConfirm(null)}
                  >
                    {WHATIF_APPLY_LIVE.cancel}
                  </button>
                  <button
                    type="button"
                    className="btn-primary"
                    data-testid="whatif-apply-confirm"
                    disabled={applyState === "saving"}
                    onClick={confirmLive}
                  >
                    {WHATIF_APPLY_LIVE.confirm}
                  </button>
                </div>
              </div>
            )}
            {canOperate && applyState === "saved" && (
              <p className="advisor-hint" role="status" data-testid="whatif-apply-saved">
                {WHATIF_APPLY_LIVE.saved}
              </p>
            )}
            {applyState === "error" && (
              <p className="fin-caveat" role="alert" data-testid="whatif-apply-error">
                {WHATIF_APPLY_LIVE.failed}
              </p>
            )}
          </div>
        </div>
      )}
    </section>
  );
}
