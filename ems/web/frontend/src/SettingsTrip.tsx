import { useEffect, useState } from "react";
import { apiFetch } from "./auth";
import { locale, tr } from "./i18n";

type Trip = { ready_by: string; min_pct: number };
type Plan = {
  enabled: boolean; can_operate: boolean; next_trip_supported: boolean; trip_revision?: number;
  tibber_vehicle?: {status:string};
  journey?: import("./Journey").JourneyData;
  soc?: { soc_pct?: number; stale?: boolean }; next_trip?: Trip;
  plan?: { deadlines: (Trip & { feasible: boolean })[] };
};

function localTime(date: Date) {
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

export function SettingsTrip({ capacity, canEdit, onSave }: { capacity: number; canEdit: boolean; onSave?: () => void }) {
  const [plan, setPlan] = useState<Plan>();
  const [time, setTime] = useState("");
  const [target, setTarget] = useState(80);
  const [reload, refresh] = useState(0);
  const [message, show] = useState("");
  const [busy, setBusy] = useState(false);
  const [verified, verify] = useState<number>();
  useEffect(() => {
    let current = true;
    setPlan(undefined);
    apiFetch("/api/car/plan").then(async r => {
      if (!r.ok) throw Error();
      const p: Plan = await r.json();
      if (!current) return;
      const next = p.next_trip ?? p.plan?.deadlines?.[0];
      setTime(localTime(next ? new Date(next.ready_by) : new Date(Date.now() + 43200000)));
      setTarget(next?.min_pct ?? 80);
      setPlan(p);
    }).catch(() => { if (current) show(tr("Laadplan niet beschikbaar.", "Charging plan unavailable.")); });
    return () => { current = false; };
  }, [reload]);
  const soc = plan?.soc?.soc_pct;
  const allowed = canEdit && plan?.enabled && plan.can_operate && plan.next_trip_supported &&
    plan.soc?.stale === false && typeof soc === "number" && (Number.isInteger(plan.trip_revision) || plan.plan == null);
  function reset() { verify(undefined); show(""); }

  async function submit(method: "GET" | "PUT" | "DELETE") {
    if (!plan || !allowed || busy || (method === "PUT" && verified == null)) return;
    if (method === "DELETE" && !window.confirm(tr("Weekschema herstellen?", "Restore weekly schedule?"))) return;
    setBusy(true);
    reset();
    try {
      if (method !== "DELETE" && (!time || localTime(new Date(time)) !== time)) throw Error();
      const ready = method === "DELETE" ? "" : new Date(time).toISOString();
      const query = method === "GET" ? "?" + new URLSearchParams({ ready_by: ready, min_pct: String(target) })
        : method === "DELETE" ? "?revision=" + plan.trip_revision : "";
      const result = await apiFetch("/api/car/next-trip" + query, {
        method, headers: method === "PUT" ? { "Content-Type": "application/json" } : {},
        body: method === "PUT" ? JSON.stringify({ ready_by: ready, min_pct: target, revision: verified }) : undefined,
      });
      if (result.status === 409) {
        show(tr("Controleer je laadniveau of vernieuw het plan. Je rit kan gewijzigd zijn.",
          "Check the charge level or reload the plan. Your departure may have changed."));
        return;
      }
      if (!result.ok) throw Error();
      if (method === "GET") {
        const p: Plan = await result.json();
        const ok = p.plan?.deadlines.some(d => Date.parse(d.ready_by) === Date.parse(ready) && d.feasible);
        const revision = plan.trip_revision ?? p.trip_revision;
        if (ok && !Number.isInteger(revision)) throw Error();
        if (ok) verify(revision);
        const trip = p.journey?.recommended;
        const risk = trip && Date.parse(trip.ready_by) === Date.parse(ready) && trip.status === "shortfall";
        show(ok && risk ? tr("Met de huidige grens verwachten we " + trip.end_pct + "%. Je kunt het doel wel bewaren.",
          "At the current limit we expect " + trip.end_pct + "%. You can still save the target.")
          : ok ? tr("Dit doel is haalbaar.", "This target is feasible.")
          : tr("Kies een lager doel of vertrek later.", "Lower the target or leave later."));
      } else {
        show(method === "PUT" ? tr("Rit opgeslagen.", "Trip saved.") : tr("Weekschema hersteld.", "Schedule restored."));
        onSave?.();
        refresh(n => n + 1);
      }
    } catch { show(tr("Controleer de vertrektijd en probeer opnieuw.", "Check the departure time and try again.")); }
    finally { setBusy(false); }
  }

  return <section className="install-note" data-testid="settings-trip">
    <b>{tr("Volgende rit", "Next trip")}{typeof soc === "number" && !plan?.soc?.stale && " · " + Math.round(soc) + "%"}</b>
    <p>{tr("Eenmalig laadadvies voor de komende zeven dagen. EMS bedient de laadpaal niet.",
      "One-time advice for the next seven days. You control the charger.")}</p>
    {allowed && typeof soc === "number" ? <fieldset disabled={busy}>
      <label>{tr("Gewenste lading", "Charge target")} · {target}%
        <input type="range" min="0" max="100" value={target} onChange={e => { setTarget(+e.target.value); reset(); }}/>
      </label>
      {capacity > 0 && <p>{(Math.max(0, target - soc) * capacity / 100).toLocaleString(locale(), { maximumFractionDigits: 1 })}
        {tr(" kWh nodig, exclusief laadverlies.", " kWh needed, excluding charging losses.")}</p>}
      <label>{tr("Vertrek in lokale tijd", "Departure in local time")}
        <input type="datetime-local" value={time} onChange={e => { setTime(e.target.value); reset(); }}/>
      </label>
      <div className="install-actions">
        <button type="button" className="btn-primary" disabled={!time} onClick={() => void submit(verified != null ? "PUT" : "GET")}>
          {verified != null ? tr("Rit opslaan", "Save trip") : tr("Haalbaarheid controleren", "Check feasibility")}</button>
        {plan?.next_trip && <button type="button" className="btn-ghost" onClick={() => void submit("DELETE")}>
          {tr("Weekschema herstellen", "Restore schedule")}</button>}
      </div>
    </fieldset> : plan && <p>{plan.next_trip && <b>{plan.next_trip.min_pct}% · {new Date(plan.next_trip.ready_by).toLocaleString(locale())} </b>}
      {plan.can_operate === false || !canEdit ? tr("Alleen lezen", "Read only") :
        plan.tibber_vehicle && !plan.soc ? tr("Voor je rit is een recente accustand van Tibber nodig.", "Your trip needs a recent battery level from Tibber.") :
        tr("Sla laadadvies op en werk je laadniveau bij onder Auto.", "Enable and save charging advice and update the charge level under Car.")}</p>}
    {message && <p role="status">{message}</p>}
    {message && verified == null && <button type="button" className="btn-ghost" disabled={busy}
      onClick={() => { reset(); refresh(n => n + 1); }}>{tr("Plan vernieuwen", "Reload plan")}</button>}
  </section>;
}
