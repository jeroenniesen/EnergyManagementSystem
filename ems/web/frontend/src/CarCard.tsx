// The car-charging card (design 2026-07-12): tells the user WHEN to plug in the car so a weekly
// minimum-charge schedule is met as cheaply as possible. Advisory/visual only — the EMS has no
// charger API and never controls the car (docs/superpowers/specs/2026-07-12-ev-charging-design.md).
// Consumes GET /api/car/plan, which returns a progressive set of shapes so the card can prompt for
// whatever is missing:
//   enabled:false                        -> compact: render nothing; full: an honest "turn it on"
//                                           card with a button into Manage → Settings → Car
//   enabled:true, needs_anchor:true      -> ask for the car's current charge level
//   enabled:true, needs_schedule:true    -> point at the Car tab (schedule editor lives there)
//   enabled:true, soc + plan             -> the full plan (SoC, next deadline, advice, windows,
//                                           a 48h plug-in timeline)
//
// A `compact` variant (feat/ux-batch-3) is what the DASHBOARD renders: SoC + next deadline +
// advice sentence + an "Open Car →" link, dropping the windows list, the 48h timeline and the
// re-anchor form. The full variant (compact=false) is what the dedicated Car view renders.
// The one write here (POST /api/car/soc, the manual SoC anchor) reuses the exact auth-header +
// 401/422 handling pattern as OverrideCard's `apply()` (see Override.tsx).
import { readiness, departureTitle, estimatedLevel } from "./departureStatus";
import { useReadingAge } from "./ChargerCard";
import { TibberReading, type VehicleReading } from "./TibberVehicle";
import { useEffect, useState } from "react";

import { TripOverview, type Departure } from "./ResidentViews";
import { apiFetch } from "./auth";
import { Icon } from "./icons";
import { locale, localized, tr } from "./i18n";
import { type AwayStatus, vacationTitle } from "./VacationCard";
import { whenVisible } from "./pollVisible";

const CAR_AWAY = localized({
  nl: { text: "Geen laadadvies terwijl je weg bent. EMS bedient de auto nooit." },
  en: { text: "No charging advice while you are away. EMS never controls the car." },
});

type Soc = {
  estimated?: boolean;
  source?: string;
  source_label?: string;
  soc_pct: number;
  anchor_pct: number;
  anchor_ts: string;
  added_kwh: number;
  sessions_since_anchor: number;
  age_hours: number;
  stale: boolean;
};

export type Deadline = {
  expected_pct?: number;
  cost_eur?: number | null;
  solar_overlap_pct?: number | null;
  ready_by: string;
  min_pct: number;
  required_kwh: number;
  planned_kwh: number;
  pending_kwh: number;
  shortfall_kwh: number;
  already_met: boolean;
  feasible: boolean;
};

type Slot = {
  start: string;
  kw: number;
  ac_kwh: number;
  battery_kwh: number;
  eur_per_kwh_effective: number;
  est_cost_eur: number;
  solar_surplus: boolean;
  for_deadline: string;
};

type PlanWindow = {
  start: string;
  end: string;
  ac_kwh: number;
  battery_kwh: number;
  est_cost_eur: number;
  solar_share_pct: number;
  reason: string;
};

type Plan = {
  soc: number;
  deadlines: Deadline[];
  slots: Slot[];
  windows: PlanWindow[];
  advice: string;
  negative_price_hint: string | null;
  total_est_cost_eur: number;
  total_planned_kwh: number;
};

export type CarPlanResp = {
  focus?: string;
  car?: { brand?: string; model?: string } | null;
  tibber_vehicle?: VehicleReading;
  installation_check?: import("./InstallationCheck").Check;
  charging_costs?: import("./ChargingCosts").Report;
  parallel?: import("./CarTrial").Parallel;
  journey?: import("./Journey").JourneyData;
  next_trip_supported?: boolean;
  charger?: import("./ChargerCard").ChargerReading;
  time_zone?: string;
  departures?: Departure[];
  can_edit_departure?: boolean;
  enabled: boolean;
  soc: Soc | null;
  plan: Plan | null;
  needs_anchor?: boolean;
  effective_kw?: number;
  charging_phases?: number | null;
  minimum_kw?: number | null;
  vehicle_issue?: "expired" | "unavailable";
  needs_schedule?: boolean;
  /** Vacation mode: no charging advice while away (homeowner review gap 3). */
  paused_for_away?: boolean;
  away?: AwayStatus | null;
  car_meter_configured?: boolean;
  skip_today?: { active: boolean };
  battery_hold_recommendation?: { enabled: boolean; mode: string; message: string };
};

// A best-effort background refresh — the plan barely moves within a couple of minutes.
const REFRESH_MS = 2 * 60 * 1000;

const HORIZON_H = 48;
const SLOT_MS = 15 * 60 * 1000;
const HORIZON_MS = HORIZON_H * 3600 * 1000;
const CELL_COUNT = HORIZON_MS / SLOT_MS; // 192

function dayTime(iso: string, timeZone?: string): string {
  const d = new Date(iso);
  const day = d.toLocaleDateString([], { timeZone, weekday: "short" });
  const time = d.toLocaleTimeString([], { timeZone, hour: "2-digit", minute: "2-digit", hour12: false });
  return `${day} ${time}`;
}

function hm(iso: string, timeZone?: string): string {
  return new Date(iso).toLocaleTimeString([], { timeZone, hour: "2-digit", minute: "2-digit", hour12: false });
}

function fmtTime(ms: number, timeZone?: string): string {
  return new Date(ms).toLocaleTimeString([], { timeZone, hour: "2-digit", minute: "2-digit", hour12: false });
}

type TimelineCell = { startMs: number; slot: Slot | null };

// A 48h grid of 15-min cells STARTING NOW (floored to the current quarter-hour, which lines up
// with the global 15-min slot grid since epoch-ms % 15min is timezone-independent). Built purely
// on the client clock — independent of which slots the backend happened to price/allocate — so
// the strip always shows the full horizon, with allocated slots (from `plan.slots`) overlaid.
function buildCells(nowMs: number, slots: Slot[]): { cells: TimelineCell[]; startMs: number } {
  const startMs = nowMs - (((nowMs % SLOT_MS) + SLOT_MS) % SLOT_MS);
  const bySlot = new Map(slots.map((s) => [Date.parse(s.start), s]));
  const cells: TimelineCell[] = [];
  for (let i = 0; i < CELL_COUNT; i++) {
    const t = startMs + i * SLOT_MS;
    cells.push({ startMs: t, slot: bySlot.get(t) ?? null });
  }
  return { cells, startMs };
}

// Local midnights strictly inside (startMs, startMs + horizon) — day boundaries for the tick +
// weekday label under the strip.
function midnightsIn(startMs: number, timeZone?: string): { ms: number; label: string }[] {
  const format = new Intl.DateTimeFormat("sv-SE", {timeZone});
  const out: { ms: number; label: string }[] = [];
  let previous = format.format(startMs);
  // Scan the same 15-minute instants as the strip, including short and long DST days.
  for (let ms = startMs + SLOT_MS; ms < startMs + HORIZON_MS; ms += SLOT_MS) {
    const day = format.format(ms);
    if (day !== previous) out.push({ms, label: new Date(ms).toLocaleDateString([], {timeZone, weekday:"short"})});
    previous = day;
  }
  return out;
}

function pctOf(ms: number, startMs: number): number | null {
  const rel = ms - startMs;
  if (rel < 0 || rel > HORIZON_MS) return null;
  return (rel / HORIZON_MS) * 100;
}

function deadlineStatus(d: Deadline): { cls: string; badge: string; label: string } {
  if (d.already_met) return { cls: "car-tick-good", badge: "badge-live", label: tr("bereikt", "met") };
  if (!d.feasible) {
    return {
      cls: "car-tick-bad",
      badge: "badge-danger",
      label: tr(`niet haalbaar · tekort ${d.shortfall_kwh.toFixed(1)} kWh`, `not feasible — short ${d.shortfall_kwh.toFixed(1)} kWh`),
    };
  }
  if (d.pending_kwh > 0) return { cls: "car-tick-warn", badge: "badge-amber", label: tr("wacht op prijzen", "pending prices") };
  return { cls: "car-tick-good", badge: "badge-live", label: tr("gepland", "planned") };
}

// One line: the question as the row label, then the shared settings-slider (range 0-100 step 5)
// with its live "N%" read-out, then Set (+ Cancel when re-anchoring). Reuses the exact
// `.slider-row`/`.slider`/`.slider-value` classes the Settings sliders use (see Settings.tsx's
// NumberInput) so the anchor prompt doesn't fork its own input styling.
function SocSetForm({
  pct,
  onChange,
  onSubmit,
  onCancel,
  busy,
}: {
  pct: number;
  onChange: (n: number) => void;
  onSubmit: () => void;
  onCancel?: () => void;
  busy: boolean;
}) {
  return (
    <div className="car-anchor-form" data-testid="car-anchor-form">
      <label htmlFor="car-soc-slider" className="car-anchor-label">
        What&apos;s the car&apos;s charge now?
      </label>
      <div className="slider-row car-anchor-slider-row">
        <input
          id="car-soc-slider"
          type="range"
          className="slider"
          min={0}
          max={100}
          step={5}
          value={pct}
          disabled={busy}
          onChange={(e) => onChange(Number(e.target.value))}
          aria-label="Car charge level (%)"
          data-testid="car-soc-input"
        />
        <output className="slider-value" htmlFor="car-soc-slider">
          {pct}%
        </output>
      </div>
      <div className="car-anchor-actions">
        <button
          type="button"
          className="btn-primary"
          disabled={busy}
          onClick={onSubmit}
          data-testid="car-soc-set"
        >
          Set
        </button>
        {onCancel && (
          <button
            type="button"
            className="btn-ghost"
            disabled={busy}
            onClick={onCancel}
            data-testid="car-anchor-cancel"
          >
            Cancel
          </button>
        )}
      </div>
    </div>
  );
}

function CardHead() {
  return (
    <div className="override-head">
      <span className="metric-label">
        <span className="car-dot" aria-hidden="true" />
        {tr("Auto", "Car")}
      </span>
    </div>
  );
}

export function CarCard({
  compact = false,
  tripChange,
  onSummary,
  onOpenCar,
  onOpenSettings,
  canOperate = true,
}: {
  compact?: boolean;
  tripChange?: number;
  onSummary?: (plan: CarPlanResp | null) => void;
  onOpenCar?: () => void;
  // Only used by the FULL (non-compact) variant, when the feature is off (see the `!data.enabled`
  // branch below) — sends the user to Manage → Settings → Car to turn it on. The compact dashboard
  // card never renders anything in that state, so it never needs this.
  onOpenSettings?: () => void;
  // Reader read-only mode (auth slice 2 web): the manual SoC anchor is an OPERATE-tier write
  // (POST /api/car/soc) — disabled for a reader. Defaults true so every other caller is unaffected.
  canOperate?: boolean;
}) {
  const [planUnavailable, setPlanUnavailable] = useState(false);
  const [revision, refresh] = useState(0);
  const [data, setData] = useState<CarPlanResp | null>(null);
  const { fresh: cableFresh } = useReadingAge(compact ? data?.charger : undefined);
  const [pctInput, setPctInput] = useState(50);
  const [editingAnchor, setEditingAnchor] = useState(false);
  const [busy, setBusy] = useState(false);
  const [skipBusy, setSkipBusy] = useState(false);
  // Immediate UI for the skip-today switch — server `data.skip_today` updates only after POST + refetch.
  const [skipTodayPending, setSkipTodayPending] = useState<boolean | null>(null);
  const [err, setErr] = useState<string | null>(null);

  // Reuse the compact card's poll for Today. Never keep a previous deadline on a failed refresh.
  useEffect(() => {
    onSummary?.(planUnavailable ? null : data);
    return () => onSummary?.(null);
  }, [data, planUnavailable, onSummary]);

  useEffect(() => {
    let alive = true;
    let timer: ReturnType<typeof setTimeout>;
    let stopWaiting = () => {};
    let observing = false;
    let pending: AbortController | undefined;
    function load() {
      // A hanging poll must not leave the previous trip on Today indefinitely.
      const controller = new AbortController();
      pending = controller;
      const timeout = setTimeout(() => controller.abort(), 30000);
      apiFetch("/api/car/plan", {signal: controller.signal})
        .then((r) => (r.ok ? r.json() : null))
        .then((b) => {
          if (!alive) return;
          setPlanUnavailable(!b);
          if (b) { observing = !!b.charger; setData(b); }
        })
        .catch(() => {
          if (alive) { setPlanUnavailable(true); }
        })
        .finally(() => {
          clearTimeout(timeout);
          if (alive) {
            timer = setTimeout(() => { stopWaiting = whenVisible(load); }, observing ? 30000 : REFRESH_MS);
          }
        });
    }
    load();
    return () => {
      alive = false;
      pending?.abort();
      clearTimeout(timer);
      stopWaiting();
    };
  }, [revision, compact, tripChange]);

  useEffect(() => {
    if (!skipBusy) setSkipTodayPending(null);
  }, [data?.skip_today?.active, skipBusy]);

  async function setSkipToday(skip: boolean) {
    setSkipTodayPending(skip);
    setSkipBusy(true);
    setErr(null);
    try {
      const r = await apiFetch("/api/ev/skip-today", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ skip }),
      });
      const b = await r.json().catch(() => ({}));
      if (r.status === 403) {
        setSkipTodayPending(null);
        setErr("This action needs a user or admin account.");
      } else if (!r.ok) {
        throw new Error(b.detail ?? `HTTP ${r.status}`);
      } else {
        const r2 = await apiFetch("/api/car/plan");
        if (r2.ok) {
          setData(await r2.json());
        } else {
          setSkipTodayPending(null);
          setErr(`Could not refresh car plan (HTTP ${r2.status})`);
        }
      }
    } catch (e) {
      setSkipTodayPending(null);
      setErr(String(e));
    } finally {
      setSkipBusy(false);
    }
  }

  async function setSoc(pct: number) {
    setBusy(true);
    setErr(null);
    try {
      const r = await apiFetch("/api/car/soc", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ pct }),
      });
      const b = await r.json().catch(() => ({}));
      if (r.status === 401) {
        // apiFetch already cleared the (now-invalid) token and triggered the central 401 handler,
        // which bounces to <Login/> — nothing to show here (dead paste-token-box copy removed).
      } else if (r.status === 422) {
        setErr(Object.values(b.errors ?? {}).join("; ") || "invalid charge level");
      } else if (!r.ok) {
        throw new Error(b.detail ?? `HTTP ${r.status}`);
      } else {
        setEditingAnchor(false);
        // The anchor changed both the SoC AND the plan — re-fetch the whole thing to reconcile.
        const r2 = await apiFetch("/api/car/plan");
        if (r2.ok) setData(await r2.json());
      }
    } catch (e) {
      setErr(String(e));
    } finally {
      setBusy(false);
    }
  }

  if (!data) return null;

  const skipActive = skipTodayPending ?? data.skip_today?.active === true;
  const skipTodayRow = (
    <div className="car-skip-today-row" data-testid="car-skip-today-row">
      {canOperate ? (
        <label className="switch-row car-skip-today-label">
          <input
            type="checkbox"
            className="switch-input"
            role="switch"
            checked={skipActive}
            disabled={skipBusy}
            onChange={(e) => setSkipToday(e.target.checked)}
            data-testid="car-skip-today-toggle"
            aria-describedby={skipActive ? "car-skip-today-status" : undefined}
          />
          <span>Auto laadt vandaag niet</span>
        </label>
      ) : (
        <p className="advisor-hint" data-testid="car-skip-today-readonly">
          Skipping today&apos;s expected car load needs a user or admin account.
        </p>
      )}
      {skipActive && (
        <p className="override-hint" id="car-skip-today-status" data-testid="car-skip-today-status">
          tot middernacht
        </p>
      )}
    </div>
  );
  const carError = err ? (
    <p className="field-err" data-testid="car-error">
      {err}
    </p>
  ) : null;

  if (!data.enabled) {
    // Compact (dashboard): stays calm and headless, same as before — the full Car view is where
    // this gets addressed. Full (Car view): a fresh install otherwise lands on a blank tab with no
    // clue why, so give it an honest, actionable card instead.
    if (compact) return null;
    return (
      <section className="car-card" data-testid="car-card-disabled" data-density-kind="card">
        <CardHead />
        <p className="override-hint">
          <strong>{tr("Laadadvies staat uit", "Charging advice is off")}</strong><br/>
          {tr("Met laadadvies zie je wanneer je het beste kunt laden. Dit verandert niets aan de aansturing.",
              "Charging advice shows you when to charge. It does not change who controls charging.")}
        </p>
        {onOpenSettings ? (
          <button
            type="button"
            className="strategy-more"
            onClick={onOpenSettings}
            data-testid="car-enable-settings-link"
          >
            {tr("Laadadvies instellen", "Set up charging advice")}
          </button>
        ) : (
          <span className="override-hint">{tr("Instellingen → Auto en laden","Settings → Car and charging")}</span>
        )}
      </section>
    );
  }

  if (data.paused_for_away) {
    return (
      <section className="car-card" data-testid="car-card-away" data-density-kind="card">
        <CardHead />
        <p className="override-hint">
          {data.away ? `${vacationTitle(data.away)}. ` : ""}{CAR_AWAY.text}
        </p>
      </section>
    );
  }

  if (data.needs_anchor) {
    return (
      <section className="car-card" data-testid="car-card" data-density-kind="card">
        <CardHead />
        {skipTodayRow}
        {data.tibber_vehicle ? <>
          <TibberReading value={data.tibber_vehicle}/>
          {onOpenSettings && <button type="button" className="strategy-more" onClick={onOpenSettings}>
            {tr("Tibber-koppeling bekijken","View Tibber connection")} ›</button>}
        </> : data.vehicle_issue ? (
          <p className="advisor-hint" role="status">{data.vehicle_issue === "unavailable"
            ? tr("De accustand is niet beschikbaar. Controleer de koppeling of vul het percentage in.",
              "Battery level unavailable. Check the connection or enter the percentage.")
            : tr("De laatste accustand is verouderd. Vul het huidige percentage in.",
              "The last battery reading is out of date. Enter the current percentage.")}</p>
        ) : data.car_meter_configured === false && (
          <p className="advisor-hint" data-testid="car-meter-missing">
            No EV meter is configured, so update this after driving or charging.
          </p>
        )}
        {data.tibber_vehicle && canOperate ? <details>
          <summary>{tr("Eenmalig zelf invullen","Enter once manually")}</summary>
          <small>{tr("Een nieuwere stand van Tibber vervangt je invoer.", "A newer reading from Tibber replaces your entry.")}</small>
          <SocSetForm pct={pctInput} onChange={setPctInput} onSubmit={() => setSoc(pctInput)} busy={busy} />
        </details> : data.tibber_vehicle ? null : canOperate ? (
          <SocSetForm pct={pctInput} onChange={setPctInput} onSubmit={() => setSoc(pctInput)} busy={busy} />
        ) : (
          <p className="advisor-hint" data-testid="car-anchor-readonly">
            Setting the car&apos;s charge level needs a &quot;user&quot; or &quot;admin&quot; account.
          </p>
        )}
        {carError}
      </section>
    );
  }

  if (data.needs_schedule) {
    return (
      <section className="car-card" data-testid="car-card" data-density-kind="card">
        <CardHead />
        {skipTodayRow}
        {estimatedLevel(data.soc) && data.car_meter_configured === false && (
          <p className="advisor-hint" data-testid="car-meter-missing">
            No EV meter is configured, so update the car level after driving or charging.
          </p>
        )}
        <p className="override-hint">{tr("Er is nog geen wekelijks laaddoel.", "No weekly minimum charge level set yet.")}</p>
        {onOpenCar ? (
          // Compact (dashboard): send them to the Car tab, whose schedule editor sets this.
          <button
            type="button"
            className="strategy-more"
            onClick={onOpenCar}
            data-testid="car-schedule-link"
          >
            {tr("Stel bij Auto een wekelijks laaddoel in", "Set a weekly minimum in the Car tab")} →
          </button>
        ) : (
          // Full (Car view): the schedule editor is right below this card — no link needed.
          <p className="override-hint" data-testid="car-schedule-below">
            {tr("Stel je minimum in bij Thuisaccu en weekschema.", "Set your minimum under Home battery and schedule.")}
          </p>
        )}
        {carError}
      </section>
    );
  }

  const { plan, soc } = data;
  if (!plan || !soc || plan.deadlines.length === 0) return null; // defensive: contract guarantees this

  const nextDeadline = plan.deadlines[0];
  const hasJourney = !!data.journey && !soc.stale && !planUnavailable && !data.skip_today?.active;
  const Schedule = hasJourney && !compact ? "details" : "div";
  const signal = compact && hasJourney ? readiness(data, cableFresh) : null;
  const status = signal === "plug" || signal === "check"
    ? {cls:"car-tick-bad", badge:"badge-amber", label:departureTitle(signal, data)}
    : compact && hasJourney && data.journey?.recommended.status === "shortfall"
    ? {cls:"car-tick-bad", badge:"badge-danger", label:tr("Doel in gevaar","Target at risk")}
    : nextDeadline.already_met && estimatedLevel(soc)
      ? { cls: "car-tick", badge: "badge", label: tr("geschat", "estimated") }
      : deadlineStatus(nextDeadline);
  const { cells, startMs } = buildCells(Date.now(), plan.slots);
  const midnightTicks = midnightsIn(startMs, data.time_zone);
  const deadlineMarkers = plan.deadlines
    .map((d) => ({ d, pct: pctOf(Date.parse(d.ready_by), startMs) }))
    .filter((m): m is { d: Deadline; pct: number } => m.pct != null);
  const filledCount = cells.filter((c) => c.slot).length;
  const timelineLabel = locale().startsWith("nl")
    ? `Laadadvies voor de komende 48 uur. ${filledCount} van de ${cells.length} kwartieren ingepland. Vertrekmomenten: ${deadlineMarkers.length}.`
    : `Car-charging timeline for the next 48 hours: ${filledCount} of ${cells.length} ` +
    `15-minute slots allocated to charging` +
    (deadlineMarkers.length > 0
      ? `, with ${deadlineMarkers.length} upcoming deadline${deadlineMarkers.length > 1 ? "s" : ""} marked.`
      : ".");

  return (
    <section
      className={`car-card${compact ? " car-card-compact" : ""}`}
      data-testid="car-card"
      data-density-kind="card"
      data-compact={compact ? "true" : undefined}
    >
      <CardHead />

      {skipTodayRow}

      {!compact && data.effective_kw != null && data.effective_kw > 0 && (
        <p className="advisor-hint" data-testid="car-effective-power">
          {tr("Gepland met maximaal", "Planned at up to")} {Number(data.effective_kw.toFixed(2)).toLocaleString(locale())} kW
          {data.charging_phases === 1 ? tr(" op 1 fase", " on 1 phase")
            : data.charging_phases === 3 ? tr(" op 3 fasen", " on 3 phases")
            : data.charging_phases === null ? tr(" · Controleer de fasen bij Mijn huis", " · Check phases in My home") : ""}
          {data.minimum_kw != null && <span> · {tr("Zonneladen vanaf", "Solar charging from")} {data.minimum_kw.toLocaleString(locale())} kW</span>}
        </p>
      )}

      {!compact && !hasJourney && (planUnavailable ?
        <button type="button" className="btn-ghost" onClick={()=>refresh(n=>n+1)}>
          {locale().startsWith("nl") ? "Laadplan verouderd · opnieuw laden" : "Plan out of date · retry"}
        </button> :
        <TripOverview data={data} canOperate={canOperate} refresh={()=>refresh(n=>n+1)}/>)}
      <div className="car-soc-row" data-testid="car-soc-row">
        <span className="car-soc-value" data-testid="car-soc-value">
          {soc.soc_pct.toFixed(1)}%
        </span>
        <span className="car-soc-meta">
          {!Number.isFinite(soc.age_hours) ? tr("Ouderdom onbekend","Age unknown")
            : !estimatedLevel(soc) && soc.source_label
            ? `${soc.source_label} · ${Math.round(soc.age_hours * 60)} min`
            : tr(`schatting · ${Math.round(soc.age_hours)} uur sinds invoer`, `estimated · anchored ${Math.round(soc.age_hours)}h ago`)}
        </span>
        {soc.stale && (
          <span className="badge badge-amber" data-testid="car-soc-stale">
            {tr("Verouderd", "Out of date")}
          </span>
        )}
        {/* Re-anchoring is a full-view action — the compact dashboard card sends you to the Car
            tab instead (the pencil + inline form would crowd the one-glance summary). Reader read-only
            mode (auth slice 2 web) additionally hides this — POST /api/car/soc is OPERATE-tier. */}
        {!compact && canOperate && estimatedLevel(soc) && (
          <button
            type="button"
            className="car-edit-btn"
            aria-label={tr("Accustand bijwerken", "Update car battery level")}
            onClick={() => {
              setPctInput(Math.round(soc.soc_pct / 5) * 5);
              setErr(null);
              setEditingAnchor((v) => !v);
            }}
            data-testid="car-reanchor-btn"
          >
            <Icon name="edit" />
          </button>
        )}
      </div>
      {!compact && canOperate && editingAnchor && (
        <SocSetForm
          pct={pctInput}
          onChange={setPctInput}
          onSubmit={() => setSoc(pctInput)}
          onCancel={() => setEditingAnchor(false)}
          busy={busy}
        />
      )}
      {carError}

      {!compact && estimatedLevel(soc) && data.car_meter_configured === false && (
        <p className="advisor-hint" data-testid="car-meter-missing">
          No EV meter is configured, so this estimate only changes when you update it manually.
        </p>
      )}
      {data.battery_hold_recommendation && (
        <p className="advisor-hint" data-testid="car-battery-hold-advice">
          {data.battery_hold_recommendation.message}
        </p>
      )}

      <Schedule>
      {hasJourney && !compact && <summary>{tr("Weekschema zonder huisverbruik", "Weekly schedule without household use")}</summary>}
      {hasJourney && !compact && <TripOverview data={data} canOperate={canOperate} refresh={()=>refresh(n=>n+1)}/>}
      <div className="car-deadline-chip" data-testid="car-next-deadline">
        <Icon
          name={status.cls === "car-tick-bad" ? "alert" : "check"}
          className={`car-tick ${status.cls}`}
        />
        <span className="car-deadline-text">
          {dayTime(nextDeadline.ready_by, data.time_zone)} · ≥{nextDeadline.min_pct}%
        </span>
        <span className={`badge ${status.badge}`} data-testid="car-deadline-status">
          {status.label}
        </span>
      </div>

      <p className="car-advice" data-testid="car-advice">
        {data.effective_kw === 0 && plan.deadlines.some(d => !d.already_met)
          ? tr("Laden past niet binnen de ingestelde grenzen. Controleer de fasen en de laadgroep bij Mijn huis.",
               "Charging does not fit the configured limits. Check phases and circuit in My home.")
          : hasJourney && compact ? tr("Bekijk je laadadvies bij Auto.", "See Car for your charging advice.") : plan.advice}
      </p>

      {/* Compact stops here with a link into the full Car view; everything below (the negative-
          price hint, the window list and the 48h timeline) is full-view detail only. */}
      {compact ? (
        <button
          type="button"
          className="strategy-more"
          onClick={onOpenCar}
          data-testid="car-open-full"
        >
          Open Car →
        </button>
      ) : (
        <>
          {plan.negative_price_hint && (
            <p className="advisor-hint" data-testid="car-negative-price-hint">
              <Icon name="bolt" /> {plan.negative_price_hint}
            </p>
          )}

          {plan.windows.length > 0 && (
            <ul className="car-windows" data-testid="car-windows">
              {plan.windows.map((w) => (
                <li key={w.start} className="car-window-row" data-testid="car-window-row">
                  {dayTime(w.start, data.time_zone)}–{hm(w.end, data.time_zone)} · {w.battery_kwh.toFixed(1)} kWh · ≈€
                  {w.est_cost_eur.toFixed(2)} · {w.solar_share_pct}% sun
                </li>
              ))}
            </ul>
          )}

          <div className="timeline-heading">{tr("Laadadvies · komende 48 uur", "Charging advice · next 48 hours")}</div>
          <div className="car-timeline-wrap">
            <div
              className="car-timeline"
              data-testid="car-timeline"
              role="img"
              aria-label={timelineLabel}
            >
              <div className="car-timeline-track">
                {cells.map((c) => (
                  <span
                    key={c.startMs}
                    data-testid="car-timeline-cell"
                    className={`car-timeline-cell${
                      c.slot ? (c.slot.solar_surplus ? " car-cell-solar" : " car-cell-fill") : ""
                    }`}
                    title={
                      c.slot
                        ? `${fmtTime(c.startMs, data.time_zone)} · ${
                            c.slot.solar_surplus ? tr("overschot zon", "solar surplus") : tr("laden", "charging")
                          } · ${c.slot.battery_kwh.toFixed(1)} kWh`
                        : undefined
                    }
                  />
                ))}
                {midnightTicks.map((m) => (
                  <div
                    key={m.ms}
                    className="car-timeline-midnight"
                    style={{ left: `${pctOf(m.ms, startMs)}%` }}
                  >
                    <span className="car-timeline-day-label">{m.label}</span>
                  </div>
                ))}
                {deadlineMarkers.map(({ d, pct }) => (
                  <div
                    key={d.ready_by}
                    className="car-timeline-deadline"
                    style={{ left: `${pct}%` }}
                    title={`${dayTime(d.ready_by, data.time_zone)} · ≥${d.min_pct}%`}
                    data-testid="car-timeline-deadline"
                  >
                    <span className="car-timeline-flag" aria-hidden="true">
                      <Icon name="flag" />
                    </span>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </>
      )}
      </Schedule>
    </section>
  );
}
