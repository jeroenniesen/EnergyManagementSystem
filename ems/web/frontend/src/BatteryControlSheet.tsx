// The battery control sheet (dashboard redesign phase 2, owner decision 2026-12-13): opened from
// the "Batterij: Automatisch · Bedienen" pill in the status band. Three choices, the same as the
// app: Automatisch, Vol houden (1–8 h) and Nu bijladen (to a level by a time). Each choice shows
// what it does before it is sent, then an honest confirmation: "Doorgegeven" when the system steers
// the battery, "Bewaard" when it only watches. The detailed Handmatig card stays under "Meer".
import { useEffect, useRef, useState } from "react";

import { apiFetch } from "./auth";
import { Icon } from "./icons";
import { GoalPreview, type ChargeSelection } from "./GoalProgress";
import { localized, tr } from "./i18n";

const MAX_HOLD_HOURS = 8;

const T = localized({
  nl: {
    title: "Batterij bedienen",
    close: "Sluiten",
    auto: "Automatisch",
    autoHint: "Het systeem kiest zelf wanneer de batterij laadt en ontlaadt.",
    backToAuto: "Terug naar automatisch",
    hold: "Vasthouden",
    holdHint: "De batterij laadt en ontlaadt niet en houdt vast wat erin zit. Daarna gaat ze vanzelf terug naar automatisch.",
    hours: (h: number) => (h === 1 ? "1 uur" : `${h} uur`),
    holdGo: (h: number) => `Houd ${h === 1 ? "1 uur" : `${h} uur`} vast`,
    charge: "Laden op tijd",
    chargeHint: "EMS plant het laden in de goedkoopste beschikbare periodes binnen je prijs- en batterijlimieten.",
    requested: "Laadopdracht opgeslagen.",
    met: "Doel bereikt. EMS blijft tot het gekozen tijdstip controleren.",
    goal: (pct: number, time: string) => `Laaddoel van ${pct}% om ${time}`,
    target: "Tot",
    readyAt: "Klaar om",
    chargeGo: (pct: number, t: string) => `Laad tot ${pct}% vóór ${t}`,
    sending: "Doorgeven…",
    sent: "Doorgegeven. De batterij neemt het binnen een paar minuten over.",
    saved: "Bewaard. Het systeem kijkt nu alleen mee, dus de batterij wordt niet aangestuurd.",
    failed: "Dat lukte niet. Er is niets veranderd.",
    partial: "Dat lukte maar half. Kijk hierboven wat de batterij nu doet.",
    forbidden: "Je mag de batterij niet bedienen met dit account.",
    readOnly: "Alleen lezen: bedienen kan met een account dat mag bedienen.",
  },
  en: {
    title: "Battery control",
    close: "Close",
    auto: "Automatic",
    autoHint: "The system decides when the battery charges and discharges.",
    backToAuto: "Back to automatic",
    hold: "Hold charge",
    holdHint: "The battery neither charges nor discharges and keeps what it has. Then it returns to automatic by itself.",
    hours: (h: number) => (h === 1 ? "1 hour" : `${h} hours`),
    holdGo: (h: number) => `Hold for ${h === 1 ? "1 hour" : `${h} hours`}`,
    charge: "Charge by a set time",
    chargeHint: "EMS plans charging in the cheapest available periods within your price and battery limits.",
    requested: "Charge request saved.",
    met: "Target reached. EMS will keep checking until the selected time.",
    goal: (pct: number, time: string) => `Target of ${pct}% by ${time}`,
    target: "To",
    readyAt: "Ready by",
    chargeGo: (pct: number, t: string) => `Charge to ${pct}% by ${t}`,
    sending: "Sending…",
    sent: "Sent. The battery takes over within a few minutes.",
    saved: "Saved. The system is only watching, so the battery isn't steered.",
    failed: "That didn't work. Nothing changed.",
    partial: "That only partly worked. Check above what the battery is doing now.",
    forbidden: "This account can't control the battery.",
    readOnly: "Read only: control needs an account that may operate.",
  },
});

export type ControlState = {
  /** Any /api/override is running (hold or another intent set under Handmatig). */
  overrideActive: boolean;
  holdActive: boolean;
  holdSecondsLeft: number;
  chargeActive: boolean;
  chargeTarget: number | null;
  deadline?: string | null;
  targetMet?: boolean;
  priceLimit?: number;
  notifyRisk?: boolean;
  notifySuccess?: boolean;
  warning?: string | null;
};

type Phase = "idle" | "sending" | "sent" | "requested" | "saved" | "failed" | "partial" | "forbidden";

function send(path: string, method: string, body?: unknown): Promise<Response> {
  return apiFetch(path, {
    method,
    headers: body === undefined ? undefined : { "content-type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

export function BatteryControlSheet({
  open,
  onClose,
  state,
  watchOnly,
  canOperate,
  reservePct,
  onChanged,
}: {
  open: boolean;
  onClose: () => void;
  state: ControlState;
  watchOnly: boolean;
  canOperate: boolean;
  reservePct?: number | null;
  onChanged: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [hours, setHours] = useState(4);
  const [risk, setRisk] = useState(true);
  const [success, setSuccess] = useState(false);
  const [target, setTarget] = useState(80);
  const [readyAt, setReadyAt] = useState("07:00");
  const [phase, setPhase] = useState<Phase>("idle");
  const [selection, select] = useState<ChargeSelection>();
  const [review, setReview] = useState(false);
  const [revision, retry] = useState(0);
  const [detail, setDetail] = useState<string | null>(null);

  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) {
      setPhase("idle");
      setRisk(state.notifyRisk ?? true);
      setSuccess(state.notifySuccess ?? false);
      if (state.chargeTarget != null) setTarget(state.chargeTarget);
      if (state.deadline) setReadyAt(state.deadline);
      d.showModal?.();
      if (!d.showModal) d.setAttribute("open", "");
    } else if (!open && d.open) {
      d.close?.();
    }
  }, [open, state.chargeTarget, state.deadline, state.notifyRisk, state.notifySuccess]);

  useEffect(()=>{select(undefined);setReview(false);},[open, target, readyAt, revision]);
  async function run(steps: Array<[string, string, unknown?]>) {
    setPhase("sending");
    setDetail(null);
    let done = 0;
    try {
      for (const [path, method, body] of steps) {
        const r = await send(path, method, body);
        if (r.status === 403) {
          setPhase("forbidden");
          if (done > 0) onChanged();
          return;
        }
        if (!r.ok) {
          if(r.status===409) {
            setDetail(tr("Het plan is gewijzigd. Controleer je opties opnieuw.","The plan changed. Review your options again."));
            retry(n=>n+1);
          }
          // A refusal (422) names why; show that rather than a bare "failed".
          if (r.status === 422) {
            const b = await r.json().catch(() => null);
            const msg = b?.errors ? Object.values(b.errors).join(" ") : b?.detail;
            if (typeof msg === "string" && msg) setDetail(msg);
          }
          // A later step failing after an earlier one went through: say so, and refresh.
          setPhase(done > 0 ? "partial" : "failed");
          if (done > 0) onChanged();
          return;
        }
        done += 1;
      }
      const charging = steps.some(([path, method]) => path.endsWith("/must-charge") && method === "POST");
      retry(n=>n+1);
      setPhase(watchOnly ? "saved" : charging ? "requested" : "sent");
      onChanged();
    } catch {
      setPhase(done > 0 ? "partial" : "failed");
      if (done > 0) onChanged();
    }
  }

  const manual = state.overrideActive || state.chargeActive;
  // The server refuses a charge target below the floor + 5 %, so do not offer one.
  const minTarget = Math.min(100, Math.ceil(((reservePct ?? 0) + 5) / 10) * 10);
  const targets = Array.from(new Set([50, 60, 70, 80, 90, 100, target]))
    .filter(p => p >= (p === target ? (reservePct ?? 0) + 5 : minTarget)).sort((a,b)=>a-b);
  const effectiveTarget = targets.includes(target) ? target : (targets[0] ?? 100);
  const busy = phase === "sending";
  const disabled = busy || !canOperate;

  return (
    <dialog
      ref={ref}
      className="control-sheet"
      data-testid="control-sheet"
      aria-labelledby="control-sheet-title"
      onClose={onClose}
      onCancel={onClose}
    >
      <div className="control-sheet-head">
        <h2 id="control-sheet-title">{T.title}</h2>
        <button type="button" className="control-sheet-close" onClick={onClose} aria-label={T.close}
          data-testid="control-sheet-close">
          ×
        </button>
      </div>

      <section className={`control-option${!manual ? " control-option-current" : ""}`}
        data-testid="control-auto">
        <h3><Icon name="check" /> {T.auto}</h3>
        <p>{T.autoHint}</p>
        {manual && (
          <button type="button" className="btn-primary" disabled={disabled}
            data-testid="control-back-auto"
            onClick={() => run([["/api/override", "POST", { intent: null }],
              ["/api/override/must-charge", "DELETE"]])}>
            {T.backToAuto}
          </button>
        )}
      </section>

      <section className={`control-option${state.holdActive ? " control-option-current" : ""}`}
        data-testid="control-hold">
        <h3>{T.hold}</h3>
        <p>{T.holdHint}</p>
        <div className="control-row">
          <label className="control-field">
            <span className="sr-only">{T.hold}</span>
            <select value={hours} onChange={(e) => setHours(Number(e.target.value))}
              data-testid="control-hold-hours" disabled={disabled}>
              {Array.from({ length: MAX_HOLD_HOURS }, (_, i) => i + 1).map((h) => (
                <option key={h} value={h}>{T.hours(h)}</option>
              ))}
            </select>
          </label>
          <button type="button" className="btn-secondary" disabled={disabled}
            data-testid="control-hold-go"
            onClick={() => run([["/api/override", "POST", { intent: "hold_reserve", minutes: hours * 60 }]])}>
            {T.holdGo(hours)}
          </button>
        </div>
      </section>

      <section className={`control-option${state.chargeActive ? " control-option-current" : ""}`}
        data-testid="control-charge">
        <h3>{T.charge}</h3>
        <p>{T.chargeHint}</p>
        {state.chargeActive && state.chargeTarget != null && state.deadline && (
          <p data-testid="control-goal">{T.goal(state.chargeTarget, state.deadline)}</p>
        )}
        {state.priceLimit!=null && <p>{tr("Prijsgrens voor dit doel","Price limit for this goal")} · € {state.priceLimit}/kWh</p>}
        {state.targetMet && <p>{T.met}</p>}
        {state.warning && <p className="field-err" role="status">{state.warning}</p>}
        <div className="control-row">
          <label className="control-field">
            {T.target}
            <select value={effectiveTarget} onChange={(e) => setTarget(Number(e.target.value))}
              data-testid="control-charge-target" disabled={disabled}>
              {targets.map((p) => <option key={p} value={p}>{p}%</option>)}
            </select>
          </label>
          <label className="control-field">
            {T.readyAt}
            {/* A select, not <input type="time">: that follows the browser locale ("07:00 AM"). */}
            <select value={readyAt} onChange={(e) => setReadyAt(e.target.value)}
              data-testid="control-charge-ready" disabled={disabled}>
              {!/:(00|15|30|45)$/.test(readyAt) && <option value={readyAt}>{readyAt}</option>}
              {Array.from({ length: 96 }, (_, i) =>
                `${String(Math.floor(i / 4)).padStart(2, "0")}:${String(i % 4 * 15).padStart(2, "0")}`).map((t) => (
                <option key={t} value={t}>{t}</option>
              ))}
            </select>
          </label>
        </div>
        {open && canOperate && <GoalPreview key={effectiveTarget+"-"+readyAt+"-"+revision}
          select={s=>{select(s);setReview(false);}} target={effectiveTarget} deadline={readyAt} choose={setTarget} later={setReadyAt}/>}
        {!watchOnly && canOperate && <>
          <label className="goal-notice"><input type="checkbox" checked={risk} onChange={e=>setRisk(e.target.checked)}/>
            {tr("Waarschuw als het doel in gevaar is", "Warn if the target is at risk")}</label>
          <label className="goal-notice"><input type="checkbox" checked={success} onChange={e=>setSuccess(e.target.checked)}/>
            {tr("Meld als het doel gehaald is", "Notify when the target is reached")}</label>
        </>}
        {review && selection && <div className="goal-preview" role="status">
          <strong>{tr("Controleer je nieuwe doel","Review your new goal")}</strong>
          <div>{effectiveTarget}% · {new Date(selection.option.deadline).toLocaleString()}</div>
          <div>{tr("Prijsgrens voor dit doel","Price limit for this goal")} · € {selection.option.limit}/kWh</div>
          <div>{tr("Geschatte laadkosten","Estimated charge cost")} · € {selection.option.cost_eur.toFixed(2)}</div>
          {!selection.option.ready_at && <b>{tr("Dit plan haalt je doel mogelijk niet.","This plan may miss your target.")}</b>}
          <button type="button" className="btn-secondary" onClick={()=>setReview(false)}>{tr("Terug","Back")}</button>
        </div>}
        <div className="control-row">
          <button type="button" className="btn-secondary" disabled={disabled || !readyAt}
            data-testid="control-charge-go"
            // A bare HH:MM: the server reads it in the home's time zone, whatever the browser's.
            onClick={() => selection && !review ? setReview(true) : run([["/api/override/must-charge", "POST",
              { target_soc: effectiveTarget, deadline: selection?.option.deadline ?? readyAt, keep_until_deadline: true,
                ...(selection && {choice:selection.option.kind,price_limit:selection.option.limit,revision:selection.revision}),
                ...(!risk && {notify_risk:false}), ...(success && {notify_success:true}) }]])}>
            {selection ? review ? tr("Bevestig laaddoel","Confirm charge target") : tr("Bekijk keuze","Review choice") : T.chargeGo(effectiveTarget, readyAt)}
          </button>
        </div>
      </section>

      <p className={`control-result control-result-${phase}`} role="status" aria-live="polite"
        data-testid="control-result">
        {!canOperate ? T.readOnly
          : phase === "sending" ? T.sending
          : phase === "sent" ? T.sent
          : phase === "requested" ? T.requested
          : phase === "saved" ? T.saved
          : phase === "failed" ? (detail ? `${T.failed} ${detail}` : T.failed)
          : phase === "partial" ? T.partial
          : phase === "forbidden" ? T.forbidden
          : ""}
      </p>
    </dialog>
  );
}

/** Polls the two manual-control endpoints while the dashboard shows, for the pill and the sheet. */
export function useControlState(enabled: boolean, refreshKey: number): ControlState {
  const [state, setState] = useState<ControlState>({
    overrideActive: false, holdActive: false, holdSecondsLeft: 0, chargeActive: false, chargeTarget: null,
  });
  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    async function load() {
      const next: Partial<ControlState> = {};
      try {
        const r = await apiFetch("/api/override");
        if (r.ok) {
          const b = await r.json();
          next.overrideActive = !!b.active;
          next.holdActive = !!b.active && b.intent === "hold_reserve";
          next.holdSecondsLeft = Number(b.seconds_remaining) || 0;
        }
      } catch { /* keep the last known state */ }
      try {
        const r = await apiFetch("/api/override/must-charge");
        if (r.ok) {
          const b = await r.json();
          // A charge-now that waits for its moment is stored ("scheduled") but not yet "active";
          // older servers only send target_soc while it engages.
          next.chargeTarget = typeof b.target_soc === "number" ? b.target_soc : null;
          next.deadline = b.deadline_hhmm ?? null;
          next.priceLimit = b.price_limit;
          next.notifyRisk = b.notify_risk;
          next.notifySuccess = b.notify_success;
          next.targetMet = b.target_met === true && b.keep_until_deadline === true;
          next.warning = b.unreachable_reason || b.warning || null;
          next.chargeActive = !!b.active || !!b.scheduled || next.chargeTarget != null;
        }
      } catch { /* keep the last known state */ }
      if (alive) setState((s) => ({ ...s, ...next }));
    }
    load();
    const id = setInterval(load, 10000);
    return () => {
      alive = false;
      clearInterval(id);
    };
  }, [enabled, refreshKey]);
  return state;
}
