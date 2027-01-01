import { useEffect, useState } from "react";

import { apiFetch } from "./auth";
import { Backups } from "./Backups";
import { MeterCheck } from "./MeterCheck";
import { locale, tr } from "./i18n";
import { DecisionReasonDetails } from "./DecisionReasonDetails";
import type { DecisionReason } from "./decisionWhy";
import { modeBlockRecovery } from "./controlArming";
import {
  HEALTH_ROW_LABEL,
  HEALTH_STATUS,
  INCIDENT_TYPE_ACTION,
  INCIDENT_TYPE_LABEL,
  INTELLIGENCE_COPY,
  SYSTEM_OVERALL,
} from "./labels";
import { pollVisible } from "./pollVisible";

// Manage sub-tabs a System-page action line can jump to (kept local rather than importing
// Manage's ManageTab — Manage.tsx already imports FROM this file, so re-importing its type here
// would be circular; "settings"/"audit" are the only two destinations these actions ever need).
type NavTarget = "settings" | "audit";

type Check = { key: string; label: string; status: "ok" | "warn" | "fail"; detail: string };
type Readiness = {
  control_ready: boolean;
  sensing_ready: boolean;
  summary: string;
};
// The two ops signals (B-76) borrowed from /api/diagnostics's existing `storage`/`recorder` reads
// — no new measurement, just surfaced alongside Model health so "is the data layer healthy" has
// one home. Kept loose (only the fields this page reads) rather than mirroring the full contract.
type BackupState = {
  last_backup_ts: string | null;
  last_backup_ok: boolean | null;
};
type ControlLoopCounters = {
  cycles: number;
  cycle_latency_ms_last: number | null;
  cycle_latency_ms_avg: number | null;
  stale_sensor_cycles: number;
  http_retries: number;
  mode_applies: number;
  validator_rejects: number;
  outcomes?: {
    idempotent?: number;
    dry_run?: number;
    fail_safe?: number;
    applied?: number;
  };
  last_outcome: string | null;
};
type Diag = {
  supervisor?: "managed" | "detached" | "external";
  overall: "ok" | "warn" | "fail";
  checks: Check[];
  readiness?: Readiness;
  storage?: { backup?: BackupState | null } | null;
  recorder?: { clamped_samples: number } | null;
  control_loop?: ControlLoopCounters | null;
  // B-74 / #84 slice 2: same DecisionReason object as /api/battery-plan `reason`.
  decision_reason?: DecisionReason | null;
  caught_errors?: {
    since: string;
    total: number;
    parts: { part: string; count: number; last_type: string; last_at: string }[];
  } | null;
};
type IncidentRollup = {
  total: number;
  by_type: Record<string, number>;
  // Windowed the SAME as `last_7_days` — the System panel's breakdown reads THIS, never
  // `by_type` (full audit window), so the headline count and the by-type rows always describe
  // the same period. `by_type` (full window) is still carried for the export manifest.
  by_type_last_7_days: Record<string, number>;
  by_day: Record<string, number>;
  most_recent: string | null;
  last_7_days: number;
};

// /api/accuracy's synthesized B-76 health block + the three headline numbers it was derived from.
type HealthStatusValue = "ok" | "warn" | "unknown";
type ModelHealth = {
  solar: HealthStatusValue;
  load: HealthStatusValue;
  plan_execution: HealthStatusValue;
  notes: string[];
};
// `stable` (production hardening): the advisor's p25 recommendation can flip day-to-day when the
// forecast bias is noisy. When the backend reports `stable === false` we hold — same gate the
// weekly digest applies — and the action line explains it instead of naming a number to chase.
// Absent (older payload) reads as "not explicitly unstable", so the number is shown as before.
type SolarAdvice = {
  recommended_pct: number;
  current_pct: number | null;
  stable?: boolean;
  spread_pp?: number | null;
  window_days?: number;
} | null;
type Accuracy = {
  solar: { bias_w: number | null } | null;
  // The advisor's concrete suggestion — lets the solar action name the numbers instead of
  // sending the user hunting for "a calibrated setting" (production feedback).
  solar_advice?: SolarAdvice;
  load: { mape_pct: number | null } | null;
  plan_execution: PlanExecution;
  health: ModelHealth;
};

// Intent-aware plan follow-through (follow-through fix). `hit_rate_pct` is the combined headline
// (backward-compatible); `commitments` / `reserve` are the per-class breakdown — each `null` means
// "insufficient evidence" (fewer than the per-class minimum of scorable deadlines), rendered
// gracefully rather than as a misleading blended percentage. Both per-class keys are optional so
// an older payload (headline only) still renders.
type PlanClass = { hit_rate_pct: number; n_deadlines: number } | null;
type PlanExecution =
  | {
      hit_rate_pct: number | null;
      n_deadlines?: number;
      commitments?: PlanClass;
      reserve?: PlanClass;
    }
  | null;

const HEALTH_ROW_ORDER: (keyof Omit<ModelHealth, "notes">)[] = ["solar", "load", "plan_execution"];

// notes[] holds one entry per WARN row, in solar/load/plan_execution order, skipping ok/unknown —
// this walks the same order to attribute each note back to the row it belongs to.
function noteForRow(health: ModelHealth, row: keyof Omit<ModelHealth, "notes">): string | null {
  let i = 0;
  for (const key of HEALTH_ROW_ORDER) {
    if (health[key] !== "warn") continue;
    if (key === row) return health.notes[i] ?? null;
    i++;
  }
  return null;
}

function headlineFor(row: keyof Omit<ModelHealth, "notes">, acc: Accuracy): string | null {
  if (row === "solar") {
    const v = acc.solar?.bias_w;
    return v == null ? null : `${v} W bias`;
  }
  if (row === "load") {
    const v = acc.load?.mape_pct;
    return v == null ? null : `${v}% MAPE`;
  }
  const pe = acc.plan_execution;
  if (pe == null) return null;
  // Prefer the per-class breakdown when the payload carries it: reserve-kept + commitments-kept,
  // each reading "insufficient evidence" when that class is null (report rec 3). Fall back to the
  // combined hit rate for an older payload that only has the headline number.
  if (pe.commitments !== undefined || pe.reserve !== undefined) {
    const fmt = (c: PlanClass, label: string) =>
      c == null ? `${label}: insufficient evidence` : `${label} ${c.hit_rate_pct}% kept`;
    return `${fmt(pe.reserve ?? null, "Reserve")} · ${fmt(pe.commitments ?? null, "Commitments")}`;
  }
  return pe.hit_rate_pct == null ? null : `${pe.hit_rate_pct}% hit rate`;
}

// A plain verdict for the solar row (B-37): replaces the technical diagnosis as the visible
// primary line — the threshold text ("beyond 25% ... fewer than 60%...") moves to a title
// tooltip (see the health-note rendering below) instead of reading as a wall of jargon.
// `bias_w` is mean(actual − expected) (ems/analysis.py forecast_error) over the last ~14 days:
// negative means the forecast over-promised ("ran hot"), positive means it under-promised
// ("ran cool").
function solarVerdict(biasW: number | null | undefined): string | null {
  if (biasW == null) return null;
  const mag = Math.round(Math.abs(biasW));
  return `Forecasts ran ${biasW < 0 ? "hot" : "cool"} by ~${mag} W these two weeks`;
}

// B-37: each warn row gets a short ACTION line, not just a diagnosis. Solar and plan-execution
// point at something concrete to check; load has no dial to tune (household routines just vary),
// so its copy stays in the same honest "still collecting evidence" register the unknown state
// already uses, rather than inventing a fix.
// Production feedback ("don't know what action I need to take here"): solar/plan_execution's
// destination phrase (the bit naming where to go) is split out of the sentence so it can render
// as a real link/button when a live `onNavigate` is available — `before`/`after` are the sentence,
// `link`/`target` are the clickable destination. `load` has nowhere to send you, so it stays a
// single `before` string (no link, no `after`).
// `section` (settings-only) names the Settings section the link should deep-link straight into —
// "planner" for solar, so the advisor's own field is on-screen the moment you land, not just the
// Settings tab in general.
type HealthActionCopy = {
  before: string;
  link?: string;
  after?: string;
  target?: NavTarget;
  section?: string;
};
const HEALTH_ACTION: Record<keyof Omit<ModelHealth, "notes">, HealthActionCopy> = {
  solar: {
    before: "Check the solar forecast advisor in ",
    link: "Settings → Home battery → Planner",
    after: " — it suggests a calibrated setting.",
    target: "settings",
    section: "planner",
  },
  load: {
    before: "This usually settles as more weeks of your routine are recorded — no setting to "
      + "change, just more evidence.",
  },
  plan_execution: {
    before: "Often caused by weeks with manual overrides or missed cheap windows — see the ",
    link: "Audit log",
    after: "; recovery now catches these.",
    target: "audit",
  },
};

// Renders a HEALTH_ACTION entry, turning its `link` phrase into a real button when the page can
// navigate (`onNavigate` present) — otherwise it falls back to the exact same sentence as plain
// text, so a mount without the prop (or a row with no link, like `load`) is unchanged.
function HealthActionLine({
  row,
  onNavigate,
  solarAdvice,
}: {
  row: keyof Omit<ModelHealth, "notes">;
  onNavigate?: (tab: NavTarget, section?: string) => void;
  solarAdvice?: SolarAdvice;
}) {
  let { before, link, after, target, section } = HEALTH_ACTION[row];
  if (row === "solar") {
    // Name the numbers when the advisor has them; be honest when it doesn't yet.
    if (solarAdvice?.stable === false) {
      // The recommendation is still moving day-to-day — hold rather than send the user chasing a
      // number that changes next week (mirrors the weekly digest's stability gate).
      before =
        "The advisor's suggestion is still settling (it's been moving day to day), so we're " +
        "holding off on a number for now — check back via ";
      after = ".";
    } else if (solarAdvice?.recommended_pct != null) {
      before =
        `The advisor suggests ${solarAdvice.recommended_pct}% solar confidence` +
        (solarAdvice.current_pct != null ? ` (you're at ${solarAdvice.current_pct}%)` : "") +
        " — open ";
      after = " and tap Apply next to the Solar forecast confidence slider.";
    } else {
      before = "The advisor needs a few more sunny days of evidence before it can suggest a "
        + "number — check back via ";
      after = ".";
    }
  }
  return (
    <span className="health-action" data-testid={`health-action-${row}`}>
      {before}
      {link &&
        (target && onNavigate ? (
          <button
            type="button"
            className="health-action-link"
            data-testid={`health-action-link-${row}`}
            onClick={() => onNavigate(target, section)}
          >
            {link}
          </button>
        ) : (
          link
        ))}
      {after}
    </span>
  );
}

// Production feedback: this sentence must COUNT the flagged rows, not always say "One part" —
// a screenshot showed the singular sentence sitting above two warn rows.
function healthSummary(health: ModelHealth): string {
  const states = [health.solar, health.load, health.plan_execution];
  if (states.every((state) => state === "unknown")) {
    return "We’re gathering enough history to give you a trustworthy answer.";
  }
  const warnCount = states.filter((state) => state === "warn").length;
  if (warnCount > 0) {
    const count = warnCount === 1 ? "One" : warnCount === 2 ? "Two" : "Three";
    const noun = warnCount === 1 ? "part" : "parts";
    const verb = warnCount === 1 ? "needs" : "need";
    return `${count} ${noun} of the picture ${verb} a look; safe planning continues in the meantime.`;
  }
  if (states.every((state) => state === "ok")) {
    return "Recent forecasts and plans are tracking well for your home.";
  }
  return "Some evidence is still being collected; the safe baseline remains active.";
}

function when(ts: string): string {
  const d = new Date(ts);
  return Number.isNaN(d.getTime()) ? ts : d.toLocaleString([], { dateStyle: "medium" });
}

const STATUS_LABEL: Record<string, string> = { ok: "OK", warn: "Check", fail: "Problem" };
const OVERALL_DQ: Record<string, string> = { ok: "complete", warn: "degraded", fail: "unsafe" };

// Group checks by what the homeowner actually cares about (emotional review: System status).
const GROUPS: { title: string; match: (key: string) => boolean }[] = [
  { title: "Your home's data", match: (k) => k.startsWith("sensor.") || k === "data_quality" },
  { title: "Forecast & prices", match: (k) => k === "prices" || k === "forecast" },
  { title: "Battery & control", match: (k) => ["battery", "mode", "planner", "auth", "grid_fuse"].includes(k) },
  { title: "App storage", match: (k) => k === "history_store" || k === "settings_store" },
];
const groupOf = (key: string) => GROUPS.find((g) => g.match(key))?.title ?? "Other";

// For a warn/fail check: what's wrong + what the user can do (or that EMS is already safe).
const RECOVERY: Record<string, string> = {
  history_store: "Restart the app; if it persists, check the /data volume has space.",
  settings_store: "Settings can't be read or written — restart the app.",
  prices: "Live prices are unavailable, so EMS uses a fallback curve and avoids price-based charging.",
  forecast: "Solar forecast unavailable — EMS falls back to its built-in model curve.",
  // Default when detail is absent; prefer batteryRecovery() so "no driver" ≠ "unreachable".
  battery:
    "Battery driver not ready — see the detail above. EMS will not command until a live Indevolt driver probes successfully.",
  data_quality:
    "Some data is stale — see the sensor rows. EMS aims for the battery's own self-use until it returns.",
  planner: "No plan yet — usually prices/forecast are still loading. EMS holds self-consumption.",
  "sensor.grid": "Critical — check the P1 meter. EMS won't control until grid data returns.",
  "sensor.soc": "Critical — check the battery connection. EMS won't control until SoC returns.",
  "sensor.solar": "Non-critical — solar accounting degrades until the meter returns.",
  "sensor.ev": "Non-critical — the car guard is paused until the meter returns.",
  "sensor.battery": "The battery power reading is delayed; SoC-based decisions may lag.",
  grid_fuse:
    "Open Settings → My home → Grid connection and charger circuit to choose your main fuse (1×25 / 1×35 / 3×25 / 3×35, or " +
    "custom watts). Until then EMS keeps the conservative 1×25 A (5750 W) ceiling.",
};

/** Recovery copy for the battery check — never call a working read path "unreachable". */
export function batteryRecovery(detail: string): string {
  const d = detail.toLowerCase();
  if (d.includes("unreachable") || d.includes("probe failed")) {
    return (
      "Battery probe failed — check the Indevolt IP and power. Mode is unknown until it " +
      "reconnects; EMS cannot confirm control. (Live SoC from meters can still look fine.)"
    );
  }
  if (d.includes("no battery driver")) {
    return (
      "No write-capable battery driver is wired — enable Use live devices, set the Indevolt IP " +
      "under Settings → Home battery → Capacity and reserves, then Apply & restart. Sensing can still show SoC without this."
    );
  }
  return RECOVERY.battery;
}

/** #364 — Dutch run-mode recovery; file-level tokens stay behind Meer. */
function ModeBlockRecovery() {
  const [open, setOpen] = useState(false);
  const { sentence, more } = modeBlockRecovery();
  return (
    <>
      <span data-testid="recovery-mode-sentence">{sentence}</span>{" "}
      <button
        type="button"
        className="help-more"
        data-testid="recovery-mode-more"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        {open ? "Minder" : "Meer"}
      </button>
      {open ? <span data-testid="recovery-mode-more-body"> {more}</span> : null}
    </>
  );
}

export function SystemView({
  onNavigate,
}: { onNavigate?: (tab: NavTarget, section?: string) => void } = {}) {
  const [diag, setDiag] = useState<Diag | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [incidents, setIncidents] = useState<IncidentRollup | null>(null);
  const [accuracy, setAccuracy] = useState<Accuracy | null>(null);
  const [intelligence, setIntelligence] = useState<
    { state: string; last_evaluated_at: string | null; last_result: string | null; reason: string } | null
  >(null);

  useEffect(() => {
    let alive = true;
    async function load() {
      try {
        const r = await apiFetch("/api/diagnostics");
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        const b = await r.json();
        if (alive) {
          setDiag(b);
          setErr(null);
        }
      } catch (e) {
        if (alive) setErr(String(e));
      }
    }
    const stop = pollVisible(load, 10000);
    return () => {
      alive = false;
      stop();
    };
  }, []);

  // Control-incident rollup (command failures, cluster mismatches, fallbacks, reverts) — a
  // separate, best-effort fetch so a hiccup here never blocks the readiness checks above.
  useEffect(() => {
    let alive = true;
    async function load() {
      try {
        const r = await apiFetch("/api/incidents");
        if (!r.ok) return;
        const b = await r.json();
        if (alive) setIncidents(b.incidents ?? null);
      } catch {
        // best-effort — the panel simply stays hidden
      }
    }
    const stop = pollVisible(load, 30000);
    return () => {
      alive = false;
      stop();
    };
  }, []);

  // Model health (B-76): the synthesized solar/load/plan-execution verdict — one extra, best-effort
  // fetch (same pattern as incidents above); a hiccup here never blocks the readiness checks.
  useEffect(() => {
    let alive = true;
    async function load() {
      try {
        const r = await apiFetch("/api/accuracy");
        if (!r.ok) return;
        const b = await r.json();
        if (alive) setAccuracy(b);
      } catch {
        // best-effort — the panel simply stays hidden
      }
    }
    const stop = pollVisible(load, 30000);
    return () => {
      alive = false;
      stop();
    };
  }, []);

  // Planning-intelligence status (B-79): the runtime-derived scenario/ML evaluation state, one
  // more best-effort fetch (same pattern as incidents/accuracy above) — a hiccup here just leaves
  // the health row muted/unknown rather than blocking the readiness checks.
  useEffect(() => {
    let alive = true;
    async function load() {
      try {
        const r = await apiFetch("/api/intelligence");
        if (!r.ok) return;
        const b = await r.json();
        if (alive) setIntelligence(b);
      } catch {
        /* health row degrades to muted/unknown if this read fails */
      }
    }
    load();
    return () => {
      alive = false;
    };
  }, []);

  if (err) {
    return (
      <div className="error" data-testid="system-error">
        Cannot load diagnostics: {err}
      </div>
    );
  }
  if (!diag) return <div className="loading">Checking the system…</div>;

  const r = diag.readiness;
  // Tone the control-readiness sentence: safe-and-watching is reassuring, sensing-down needs attention.
  const tone = r ? (!r.sensing_ready ? "attention" : r.control_ready ? "good" : "watching") : "watching";
  // S5 (security review): the Write-protection row is only benign at OK while EMS is watching
  // only. Once battery control is ARMED (operational — the backend's run-mode check reads
  // "dry-run off") AND writes are still OPEN (no token), an unauthenticated LAN request could
  // drive the battery — so escalate that row to a warning. Derived from the existing diagnostics
  // fields (the backend builds these rows; this page can't reach the check builder).
  const controlArmed = diag.checks.some(
    (c) => c.key === "mode" && /dry-run off/i.test(c.detail),
  );
  const checks = diag.checks.map((c) =>
    c.key === "auth" && controlArmed && c.detail.startsWith("open")
      ? {
          ...c,
          status: "warn" as const,
          detail: "writes are open and battery control is armed — set a Web access token",
        }
      : c,
  );
  const groups = GROUPS.map((g) => ({
    title: g.title,
    checks: checks.filter((c) => groupOf(c.key) === g.title),
  })).filter((g) => g.checks.length > 0);

  return (
    <section data-testid="system">
      <div className="override-head">
        <span className="metric-label">System status</span>
        <span
          className={`badge badge-dq dq-${OVERALL_DQ[diag.overall] ?? "degraded"}`}
          data-testid="system-overall"
          title={SYSTEM_OVERALL[diag.overall]?.title}
        >
          {SYSTEM_OVERALL[diag.overall]?.label ?? diag.overall}
        </span>
      </div>

      {r && (
        <p className={`system-readiness home-${tone}`} data-testid="system-readiness">
          {r.summary}
        </p>
      )}

      {diag.supervisor && diag.supervisor !== "external" && (
        <p className="system-readiness" role="status">
          {diag.supervisor === "managed"
            ? tr("EMS Supervisor bewaakt deze installatie.", "EMS Supervisor monitors this installation.")
            : tr("EMS draait. De verbinding met Supervisor is verbroken. Controleer de installatie.",
                "EMS is running. Supervisor disconnected. Check the host.")}
        </p>
      )}

      <div data-testid="checks">
      {groups.map((g) => (
        <div key={g.title} className="check-group" data-testid={`check-group-${g.title}`}>
          <h2 className="check-group-title">{g.title}</h2>
          <ul className="checks">
            {g.checks.map((c) => (
              <li key={c.key} className={`check check-${c.status}`} data-testid={`check-${c.key}`}>
                <span className={`check-dot dot-${c.status}`} aria-hidden="true" />
                <span className="check-label">{c.label}</span>
                <span className="check-detail">{c.detail}</span>
                <span className="check-status" data-status={c.status}>
                  {STATUS_LABEL[c.status] ?? c.status}
                </span>
                {c.status !== "ok" && (c.key === "battery" || c.key === "mode" || RECOVERY[c.key]) && (
                  <span className="check-recovery" data-testid={`recovery-${c.key}`}>
                    {c.key === "battery"
                      ? batteryRecovery(c.detail)
                      : c.key === "mode"
                        ? <ModeBlockRecovery />
                        : RECOVERY[c.key]}
                  </span>
                )}
              </li>
            ))}
          </ul>
        </div>
      ))}
      </div>

      {incidents && (
        <div
          className={`incidents ${incidents.total === 0 ? "incidents-calm" : "incidents-warn"}`}
          data-testid="incidents"
        >
          <span className="metric-label">Control health</span>
          {incidents.total === 0 ? (
            <p className="incidents-summary incidents-calm-text">
              No control incidents recorded
            </p>
          ) : (
            <>
              <p className="incidents-summary incidents-warn-text">
                {incidents.last_7_days} incident{incidents.last_7_days === 1 ? "" : "s"} in the
                last 7 days — most recent{" "}
                {incidents.most_recent ? when(incidents.most_recent) : "unknown"}
              </p>
              <ul className="incident-types" data-testid="incident-types">
                {Object.entries(incidents.by_type_last_7_days).map(([type, count]) => (
                  <li key={type} className="incident-type-row">
                    <div className="incident-type-head">
                      <span className="incident-type-label">
                        {INCIDENT_TYPE_LABEL[type] ?? type}
                      </span>
                      <span className="incident-type-count">{count}</span>
                    </div>
                    {/* B-37 parity: a short, honest "what to do" line per incident TYPE — only
                        for types actually present this window, never a wall of every possible
                        type. */}
                    {INCIDENT_TYPE_ACTION[type] && (
                      <p
                        className="incident-type-action"
                        data-testid={`incident-type-action-${type}`}
                      >
                        {INCIDENT_TYPE_ACTION[type]}
                      </p>
                    )}
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>
      )}

      {accuracy && (
        <div className="model-health" data-testid="model-health">
          <span className="metric-label">Model health</span>
          <p className="settings-group-hint" data-testid="model-health-intro">
            This is the system learning how well its forecasts match your home. Low confidence
            never overrides safety — the dependable baseline remains in charge.
          </p>
          <p className="health-summary" data-testid="model-health-summary">
            {healthSummary(accuracy.health)}
          </p>
          <ul className="health-rows" data-testid="health-rows">
            {/* Planning intelligence (feat/ux-batch-3, CLAUDE.md honesty ask; B-79 made this
                runtime-derived): the scenario/ML layer (ems/intelligence/planning.py) is built —
                whether it's evaluating/steering is now read live from GET /api/intelligence
                (`intelligence` state above), not assumed. Muted/unknown dot + "—" value while
                `not_active` (or before the fetch resolves); the label/value/detail strings come
                from labels.ts's shared INTELLIGENCE_COPY, keyed by the runtime state. */}
            <li
              className={`health-row ${
                intelligence && intelligence.state !== "not_active" ? "health-ok" : "health-unknown"
              }`}
              data-testid="health-planning-intelligence"
            >
              <span
                className={`check-dot ${
                  intelligence && intelligence.state !== "not_active" ? "dot-ok" : "dot-unknown"
                }`}
                aria-hidden="true"
              />
              <span className="health-label">
                {INTELLIGENCE_COPY[intelligence?.state ?? "not_active"]?.label ??
                  "Planning intelligence"}
              </span>
              <span className="health-value">
                {INTELLIGENCE_COPY[intelligence?.state ?? "not_active"]?.short ?? "—"}
              </span>
              <span
                className="health-note planning-intelligence-note"
                data-testid="planning-intelligence-note"
              >
                {INTELLIGENCE_COPY[intelligence?.state ?? "not_active"]?.detail}
              </span>
            </li>
            {HEALTH_ROW_ORDER.map((row) => {
              const status = accuracy.health[row];
              const note = status === "warn" ? noteForRow(accuracy.health, row) : null;
              const headline = status === "unknown" ? null : headlineFor(row, accuracy);
              // Solar's note gets softened to a plain verdict; the raw technical note becomes a
              // hover tooltip instead of visible text. Load/plan-execution notes are already
              // plain-language, so they render as-is.
              const verdict =
                row === "solar" && status === "warn"
                  ? solarVerdict(accuracy.solar?.bias_w)
                  : null;
              const displayNote = verdict ?? note;
              const noteTooltip = verdict ? (note ?? undefined) : undefined;
              return (
                <li
                  key={row}
                  className={`health-row health-${status}`}
                  data-testid={`health-${row}`}
                >
                  <span className={`check-dot dot-${status}`} aria-hidden="true" />
                  <span className="health-label">{HEALTH_ROW_LABEL[row]}</span>
                  <span className="health-value">{headline ?? "—"}</span>
                  <span className="health-status" data-status={status}>
                    {HEALTH_STATUS[status]?.label ?? status}
                  </span>
                  {displayNote && (
                    <span
                      className="health-note"
                      data-testid={`health-note-${row}`}
                      title={noteTooltip}
                    >
                      {displayNote}
                    </span>
                  )}
                  {status === "warn" && (
                    <HealthActionLine row={row} onNavigate={onNavigate} solarAdvice={accuracy?.solar_advice} />
                  )}
                </li>
              );
            })}
          </ul>

          <ul className="health-ops" data-testid="health-ops">
            <li className="health-ops-row" data-testid="health-backups">
              <span className="health-ops-label">Backups</span>
              <span className="health-ops-value">
                {diag.storage?.backup?.last_backup_ts
                  ? `${when(diag.storage.backup.last_backup_ts)} — ` +
                    (diag.storage.backup.last_backup_ok ? "ok" : "failed")
                  : "No backup has run yet — first run happens with tonight's maintenance " +
                    "(~03:00)"}
              </span>
            </li>
            <li className="health-ops-row" data-testid="health-clamped-samples">
              <span className="health-ops-label">Clamped samples</span>
              <span className="health-ops-value">
                {diag.recorder ? diag.recorder.clamped_samples : "—"}
              </span>
            </li>
            <li className="health-ops-row" data-testid="health-control-loop">
              <span className="health-ops-label">Control loop (since boot)</span>
              <span className="health-ops-value">
                {diag.control_loop
                  ? (() => {
                      const c = diag.control_loop;
                      const last =
                        c.cycle_latency_ms_last != null
                          ? `${Math.round(c.cycle_latency_ms_last)} ms`
                          : "—";
                      const o = c.outcomes ?? {};
                      return (
                        `${c.cycles} cycles · last ${last}` +
                        ` · applies ${c.mode_applies}` +
                        ` · rejects ${c.validator_rejects}` +
                        ` · HTTP retries ${c.http_retries}` +
                        ` · stale cycles ${c.stale_sensor_cycles}` +
                        ` · outcomes idempotent/${o.idempotent ?? 0}` +
                        ` dry_run/${o.dry_run ?? 0}` +
                        ` fail_safe/${o.fail_safe ?? 0}` +
                        ` applied/${o.applied ?? 0}`
                      );
                    })()
                  : "—"}
              </span>
            </li>
          </ul>

          <p className="health-footer">
            We collect more history before calling a forecast dependable. Detailed measurements
            are available in the export package.
          </p>
        </div>
      )}

      {!!diag.caught_errors?.parts.length && (
        <div className="model-health" data-testid="caught-errors">
          <span className="metric-label">{tr("Opgevangen fouten", "Caught errors")}</span>
          <p className="settings-group-hint">
            {tr(
              `EMS ving ${diag.caught_errors.total} fouten op en ging door. Een enkele fout is normaal. Loopt één onderdeel snel op, dan werkt daar iets niet. De telling begint opnieuw als EMS herstart.`,
              `EMS caught ${diag.caught_errors.total} errors and carried on. A few are normal. If one part climbs fast, something there does not work. The count starts again when EMS restarts.`,
            )}
          </p>
          <ul className="health-ops">
            {diag.caught_errors.parts.slice(0, 8).map((p) => (
              <li className="health-ops-row" key={p.part}>
                <span className="health-ops-label">{p.part}</span>
                <span className="health-ops-value">
                  {p.count} × · {tr("laatst", "last")} {p.last_type},{" "}
                  {new Date(p.last_at).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" })}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {diag.decision_reason && (
        <div className="decision-reason-panel" data-testid="diagnostics-decision-reason">
          <span className="metric-label">Current decision reason</span>
          <p className="settings-group-hint">
            Same structured reason as the dashboard and the export-package manifest
            (<code>decision_reason</code>).
          </p>
          <DecisionReasonDetails reason={diag.decision_reason} />
        </div>
      )}

      <MeterCheck />

      <Backups />

      <div className="export" data-testid="export">
        <span className="metric-label">Export &amp; replay</span>
        <p className="settings-group-hint">
          The full <strong>export package</strong> is one ZIP of your history as spreadsheets
          (energy, prices, solar forecast vs. actual, plan history, daily savings, gas &amp; CO₂,
          decision log) plus a manifest and a plain-language validation summary — for your own
          analytics, or to share for a health check. Or grab a single CSV / the plan replay below.
        </p>
        <div className="export-links">
          <a className="btn-primary" href="/api/export/package" data-testid="export-package">
            Download export package (ZIP)
          </a>
          <a className="btn-ghost" href="/api/export?kind=raw&format=csv" data-testid="export-raw">
            Raw meters (CSV)
          </a>
          <a
            className="btn-ghost"
            href="/api/export?kind=derived&format=csv"
            data-testid="export-derived"
          >
            Reconstructed load (CSV)
          </a>
          <a className="btn-ghost" href="/api/replay" download="plan-replay.json"
             data-testid="export-replay">
            Plan replay (JSON)
          </a>
        </div>
      </div>
    </section>
  );
}
