import { useEffect, useState } from "react";

import { apiFetch } from "./auth";
import { GoalPreview } from "./GoalProgress";
import { localized } from "./i18n";
import { MUST_CHARGE_OVERRIDE, humanize } from "./labels";

type OverrideState = {
  intent: string | null;
  expires_at: string | null;
  active: boolean;
  seconds_remaining: number;
  options: string[];
};

const T = localized({
  nl: {
    intent: {
      allow_self_consumption: "Terug naar het eigen plan van de batterij",
      grid_charge_to_target: "Batterij nu laden",
      hold_reserve: "Batterij vasthouden (niet laden of gebruiken)",
      discharge_for_load: "Huis nu op de batterij laten draaien",
      export_for_profit: "Terugleveren aan het net (geforceerd ontladen)",
    } as Record<string, string>,
    // What each action will actually do — so the choice is understood, not hidden behind friendly words.
    consequence: {
      allow_self_consumption: "Geeft de batterij meteen terug aan haar eigen zelfverbruik-stand.",
      grid_charge_to_target: "Dit kan nu stroom van het net kopen, ook als het niet het goedkoopste moment is.",
      hold_reserve: "De batterij laadt en ontlaadt niet: ze houdt vast wat erin zit.",
      discharge_for_load: "Het huis draait nu op de batterij, waardoor die eerder leeg kan zijn.",
      export_for_profit: "Ontlaadt de batterij op vol vermogen naar het net. Alleen als terugleveren is ingeschakeld.",
    } as Record<string, string>,
    title: "Zelf bijsturen",
    forcing: (what: string, min: number) => `${what} · nog ${min} min`,
    following: "volgt het plan",
    hint: "Neem tijdelijk het stuur over van het automatische plan. Je keuze loopt een vaste tijd en stopt dan vanzelf; daarna volgt EMS weer het plan.",
    readonly: "Zelf bijsturen kan alleen met een account van het type gebruiker of beheerder. Vraag een beheerder om toegang.",
    confirmTitle: (what: string, dur: string) => `${what} voor ${dur}?`,
    endsAround: (hhmm: string) => `Stopt vanzelf rond ${hhmm}; daarna volgt EMS weer het plan.`,
    confirm: "Bevestigen",
    cancel: "Annuleren",
    actionAria: "Wat de batterij moet doen",
    durationAria: "Hoe lang",
    choose: "Kies wat de batterij doet…",
    unavailable: " (niet beschikbaar: gegevens onbetrouwbaar)",
    apply: "Toepassen",
    clear: "Terug naar automatisch",
    blocked: "Laden en ontladen staan stil zolang de batterij- of metergegevens onbetrouwbaar zijn. De batterij is veilig en regelt zichzelf. Je kunt wel terug naar het plan.",
    invalid: "ongeldige keuze",
    durations: ["30 min", "1 uur", "2 uur", "4 uur", "8 uur"],
  },
  en: {
    intent: {
      allow_self_consumption: "Return to the battery's own plan",
      grid_charge_to_target: "Charge the battery now",
      hold_reserve: "Hold the battery (don't charge or use it)",
      discharge_for_load: "Power the house from the battery",
      export_for_profit: "Sell to the grid (forced discharge)",
    } as Record<string, string>,
    consequence: {
      allow_self_consumption: "Hands control straight back to the battery's own self-use mode.",
      grid_charge_to_target: "This may buy power from the grid now, even if it isn't the cheapest time.",
      hold_reserve: "The battery will neither charge nor discharge — it just holds what it has.",
      discharge_for_load: "This runs the house from the battery now, which may empty it sooner.",
      export_for_profit: "Forces the battery to discharge at full power into the grid — only when export is armed.",
    } as Record<string, string>,
    title: "Manual control",
    forcing: (what: string, min: number) => `forcing ${what} · ${min}m left`,
    following: "following plan",
    hint: "Temporarily take over from the automatic plan. Your choice runs for a set time, then ends on its own and EMS goes back to following the plan.",
    readonly: "Manual control needs a \"user\" or \"admin\" account — ask an admin for access.",
    confirmTitle: (what: string, dur: string) => `${what} for ${dur}?`,
    endsAround: (hhmm: string) => `Ends automatically around ${hhmm}, then EMS follows the plan again.`,
    confirm: "Confirm",
    cancel: "Cancel",
    actionAria: "Override action",
    durationAria: "Override duration",
    choose: "Choose a mode…",
    unavailable: " — unavailable (data unsafe)",
    apply: "Apply",
    clear: "Back to automatic",
    blocked: "Charging and discharging are paused while battery/meter data is unsafe — the battery is safe and managing itself. You can still return control to the plan.",
    invalid: "invalid override",
    durations: ["30 min", "1 hour", "2 hours", "4 hours", "8 hours"],
  },
});
// Charge/discharge meaningfully change cost or comfort → confirm first. Hold / return-to-plan don't.
const RISKY = new Set(["grid_charge_to_target", "discharge_for_load", "export_for_profit"]);
const intentLabel = (intent: string): string => T.intent[intent] ?? humanize(intent);
type MustChargeState = {
  active: boolean;
  scheduled?: boolean;
  target_soc: number | null;
  deadline_hhmm: string | null;
  unreachable_reason: string | null;
  warning: string | null;
  watch_only: boolean;
  execution: string | null;
};

export function MustChargePanel({
  state,
  canOperate,
  target,
  hour,
  busy,
  error,
  onTarget,
  onHour,
  onSubmit,
  onCancel,
}: {
  state: MustChargeState | null;
  canOperate: boolean;
  target: string;
  hour: string;
  busy: boolean;
  error: string | null;
  onTarget: (value: string) => void;
  onHour: (value: string) => void;
  onSubmit: () => void;
  onCancel: () => void;
}) {
  const warning = state?.unreachable_reason || state?.warning || null;
  const watch = state?.watch_only ? state.execution || MUST_CHARGE_OVERRIDE.watchOnly : null;
  return (
    <div className="must-charge" data-testid="must-charge">
      <h3>{MUST_CHARGE_OVERRIDE.title}</h3>
      <p className="override-hint">{MUST_CHARGE_OVERRIDE.hint}</p>
      {canOperate && target && hour && <GoalPreview target={Number(target)} deadline={hour}
        choose={value => onTarget(String(value))} later={onHour}/>}
      {watch && (
        <p className="badge badge-muted" data-testid="must-charge-watch-only">
          {watch}
        </p>
      )}
      {(state?.active || state?.scheduled) && state.target_soc != null && state.deadline_hhmm && (
        <p className="badge badge-amber" data-testid="must-charge-active">
          {MUST_CHARGE_OVERRIDE.active(state.target_soc, state.deadline_hhmm)}
        </p>
      )}
      {warning && (
        <p className="field-err must-charge-warning" data-testid="must-charge-warning" role="status">
          {warning}
        </p>
      )}
      {canOperate && (
        <div className="override-controls">
          <label>
            {MUST_CHARGE_OVERRIDE.targetLabel}
            <input
              type="number"
              min={1}
              max={100}
              step={1}
              value={target}
              aria-label={MUST_CHARGE_OVERRIDE.targetLabel}
              data-testid="must-charge-target"
              onChange={(e) => onTarget(e.target.value)}
            />
          </label>
          <label>
            {MUST_CHARGE_OVERRIDE.hourLabel}
            <input
              type="time"
              value={hour}
              aria-label={MUST_CHARGE_OVERRIDE.hourLabel}
              data-testid="must-charge-hour"
              onChange={(e) => onHour(e.target.value)}
            />
          </label>
          <button
            className="btn-primary"
            type="button"
            disabled={busy || target === "" || hour === ""}
            onClick={onSubmit}
            data-testid="must-charge-submit"
          >
            {MUST_CHARGE_OVERRIDE.submit}
          </button>
          {(state?.active || state?.scheduled) && (
            <button
              className="btn-ghost"
              type="button"
              disabled={busy}
              onClick={onCancel}
              data-testid="must-charge-cancel"
            >
              {MUST_CHARGE_OVERRIDE.cancel}
            </button>
          )}
        </div>
      )}
      {error && (
        <p className="field-err" data-testid="must-charge-error">
          {error}
        </p>
      )}
    </div>
  );
}

const DURATION_MINUTES = [30, 60, 120, 240, 480];
const durations = () => DURATION_MINUTES.map((minutes, i) => ({ minutes, label: T.durations[i] }));

function endsAt(minutes: number): string {
  const t = new Date(Date.now() + minutes * 60_000);
  return t.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
}

export function OverrideCard({
  dataQuality,
  canOperate = true,
}: {
  dataQuality?: string;
  // Reader read-only mode (auth slice 2 web): manual override is an OPERATE-tier action
  // (design §5) — a reader would get 403 from the API, so the controls are hidden here rather
  // than left clickable and failing. Defaults true so every other caller is unaffected.
  canOperate?: boolean;
}) {
  const [state, setState] = useState<OverrideState | null>(null);
  const [intent, setIntent] = useState("");
  const [minutes, setMinutes] = useState(60);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  // When set, we're awaiting confirmation for a risky action (charge/discharge).
  const [confirming, setConfirming] = useState<{ intent: string; minutes: number } | null>(null);
  const [mustCharge, setMustCharge] = useState<MustChargeState | null>(null);
  const [mcTarget, setMcTarget] = useState("80");
  const [mcHour, setMcHour] = useState("07:00");
  const [mcBusy, setMcBusy] = useState(false);
  const [mcErr, setMcErr] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    async function load() {
      try {
        const r = await apiFetch("/api/override");
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        const b = await r.json();
        if (alive) setState(b);
      } catch {
        // A failed poll shouldn't blank the card; keep the last known state.
      }
      try {
        const r = await apiFetch("/api/override/must-charge");
        if (!r.ok) return;
        const b = (await r.json()) as MustChargeState;
        if (alive) setMustCharge(b);
      } catch {
        // Must-charge is additive; a failed poll keeps the mode-override card usable.
      }
    }
    load();
    // Re-poll so the countdown stays current and an expired override flips back to "following plan".
    const id = setInterval(load, 10000);
    return () => {
      alive = false;
      clearInterval(id);
    };
  }, []);

  async function apply(payload: { intent: string | null; minutes?: number }) {
    setBusy(true);
    setErr(null);
    setConfirming(null);
    try {
      const r = await apiFetch("/api/override", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(payload),
      });
      const b = await r.json();
      if (r.status === 401) {
        // apiFetch already cleared the (now-invalid) token and triggered the central 401 handler,
        // which bounces to <Login/> — nothing to show here (dead paste-token-box copy removed).
      } else if (r.status === 422) {
        setErr(Object.values(b.errors ?? {}).join("; ") || T.invalid);
      } else if (!r.ok) {
        throw new Error(b.detail ?? `HTTP ${r.status}`);
      } else {
        setState(b);
        setIntent("");
      }
    } catch (e) {
      setErr(String(e));
    } finally {
      setBusy(false);
    }
  }

  // Apply directly for safe actions; for a risky one, ask for confirmation first.
  function onApply() {
    if (!intent) return;
    if (RISKY.has(intent)) setConfirming({ intent, minutes });
    else apply({ intent, minutes });
  }

  async function submitMustCharge() {
    setMcBusy(true);
    setMcErr(null);
    try {
      const r = await apiFetch("/api/override/must-charge", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ target_soc: Number(mcTarget), deadline: mcHour }),
      });
      const b = await r.json();
      if (r.status === 422) {
        const errors = b.errors ? Object.values(b.errors).join("; ") : "";
        setMcErr(errors || b.detail || T.invalid);
      } else if (!r.ok) {
        throw new Error(b.detail ?? `HTTP ${r.status}`);
      } else {
        setMustCharge(b);
      }
    } catch (e) {
      setMcErr(String(e));
    } finally {
      setMcBusy(false);
    }
  }

  async function cancelMustCharge() {
    setMcBusy(true);
    setMcErr(null);
    try {
      const r = await apiFetch("/api/override/must-charge", { method: "DELETE" });
      const b = await r.json();
      if (!r.ok) throw new Error(b.detail ?? `HTTP ${r.status}`);
      setMustCharge(b);
    } catch (e) {
      setMcErr(String(e));
    } finally {
      setMcBusy(false);
    }
  }

  if (!state) return null;
  const unsafe = dataQuality === "unsafe";
  const riskyBlocked = unsafe && intent !== "" && RISKY.has(intent);

  return (
    <section className="override" data-testid="override">
      <div className="override-head">
        <span className="metric-label">{T.title}</span>
        {state.active ? (
          <span className="badge badge-amber" data-testid="override-active">
            {T.forcing(intentLabel(state.intent ?? ""), Math.ceil(state.seconds_remaining / 60))}
          </span>
        ) : (
          <span className="badge badge-muted" data-testid="override-inactive">
            {T.following}
          </span>
        )}
      </div>
      <p className="override-hint">
        {T.hint}
      </p>

      {!canOperate ? (
        <p className="advisor-hint" data-testid="override-readonly-hint">
          {T.readonly}
        </p>
      ) : confirming ? (
        <div className="override-confirm" data-testid="override-confirm-panel">
          <p className="override-confirm-title">
            {T.confirmTitle(intentLabel(confirming.intent), durations().find((d) => d.minutes ===
              confirming.minutes)?.label ?? `${confirming.minutes} min`)}
          </p>
          <p className="override-consequence" data-testid="override-consequence">
            {T.consequence[confirming.intent]}
          </p>
          <p className="override-reassure">
            {T.endsAround(endsAt(confirming.minutes))}
          </p>
          <div className="override-controls">
            <button
              className="btn-primary"
              disabled={busy}
              onClick={() => apply({ intent: confirming.intent, minutes: confirming.minutes })}
              data-testid="override-confirm"
            >
              {T.confirm}
            </button>
            <button
              className="btn-ghost"
              disabled={busy}
              onClick={() => setConfirming(null)}
              data-testid="override-cancel"
            >
              {T.cancel}
            </button>
          </div>
        </div>
      ) : (
        <>
          <div className="override-controls">
            <select
              aria-label={T.actionAria}
              value={intent}
              onChange={(e) => setIntent(e.target.value)}
              data-testid="override-intent"
            >
              <option value="">{T.choose}</option>
              {state.options.map((o) => (
                <option key={o} value={o} disabled={unsafe && RISKY.has(o)}>
                  {intentLabel(o)}
                  {unsafe && RISKY.has(o) ? T.unavailable : ""}
                </option>
              ))}
            </select>
            <select
              aria-label={T.durationAria}
              value={minutes}
              onChange={(e) => setMinutes(Number(e.target.value))}
              data-testid="override-minutes"
            >
              {durations().map((d) => (
                <option key={d.minutes} value={d.minutes}>
                  {d.label}
                </option>
              ))}
            </select>
            <button
              className="btn-primary"
              disabled={!intent || busy || riskyBlocked}
              onClick={onApply}
              data-testid="override-apply"
            >
              {T.apply}
            </button>
            {state.active && (
              <button
                className="btn-ghost"
                disabled={busy}
                onClick={() => apply({ intent: null })}
                data-testid="override-clear"
              >
                {T.clear}
              </button>
            )}
          </div>
          {intent && T.consequence[intent] && (
            <p className="override-consequence" data-testid="override-consequence">
              {T.consequence[intent]}
            </p>
          )}
          {riskyBlocked && (
            <p className="field-err" data-testid="override-blocked">
              {T.blocked}
            </p>
          )}
        </>
      )}
      {err && (
        <p className="field-err" data-testid="override-error">
          {err}
        </p>
      )}
      <MustChargePanel
        state={mustCharge}
        canOperate={canOperate}
        target={mcTarget}
        hour={mcHour}
        busy={mcBusy}
        error={mcErr}
        onTarget={setMcTarget}
        onHour={setMcHour}
        onSubmit={() => void submitMustCharge()}
        onCancel={() => void cancelMustCharge()}
      />
    </section>
  );
}
