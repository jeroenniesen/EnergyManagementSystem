// Vacation mode (homeowner review gap 3). The dashboard shows a short banner while it is coming up
// or running; Settings → Vakantie sets the days. EMS then plans for the house's always-on load
// only and, by default, gives no charging advice for the car. It never controls the car.
import { useEffect, useState } from "react";

import { apiFetch } from "./auth";
import { locale, localized } from "./i18n";

export type AwayStatus = {
  start: string;
  end: string;
  active: boolean;
  days_until: number;
  pause_car_advice: boolean;
};

const T = localized({
  nl: {
    active: (end: string) => `Vakantiestand tot en met ${end}`,
    upcoming: (start: string, end: string) => `Vakantiestand van ${start} tot en met ${end}`,
    body: "EMS plant alleen voor wat altijd aan staat en koopt dus minder stroom in.",
    car: "Geen laadadvies voor de auto.",
    title: "Vakantie",
    hint:
      "Ben je weg? Vul de dagen in. EMS plant dan alleen voor wat altijd aan staat, zoals de "
      + "koelkast en de router, en koopt dus minder stroom in.",
    from: "Eerste dag weg",
    until: "Laatste dag weg",
    pauseCar: "Geen laadadvies voor de auto",
    pauseCarHint: "EMS bedient de auto nooit; dit zet alleen het advies stil.",
    save: "Opslaan",
    clear: "Ik ben thuis",
    saved: "Opgeslagen.",
    failed: "Dat lukte niet.",
    invalid: "Controleer de data: de laatste dag na de eerste, hooguit 60 dagen.",
  },
  en: {
    active: (end: string) => `Away mode until ${end}`,
    upcoming: (start: string, end: string) => `Away mode from ${start} to ${end}`,
    body: "EMS plans for the always-on load only, so it buys less power.",
    car: "No charging advice for the car.",
    title: "Away",
    hint:
      "Going away? Enter the days. EMS then plans for what is always on, like the fridge and "
      + "the router, and buys less power.",
    from: "First day away",
    until: "Last day away",
    pauseCar: "No charging advice for the car",
    pauseCarHint: "EMS never controls the car; this only pauses the advice.",
    save: "Save",
    clear: "I'm home",
    saved: "Saved.",
    failed: "That didn't work.",
    invalid: "Check the dates: the last day after the first, at most 60 days.",
  },
});

export function fmtDay(iso: string): string {
  const d = new Date(`${iso}T12:00:00`);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString(locale(), { day: "numeric", month: "long" });
}

export function vacationTitle(a: AwayStatus): string {
  return a.active ? T.active(fmtDay(a.end)) : T.upcoming(fmtDay(a.start), fmtDay(a.end));
}

export function VacationBanner({ away }: { away: AwayStatus | null | undefined }) {
  if (!away) return null;
  return (
    <section className="card vacation-banner" role="status" data-testid="vacation-banner">
      <strong>{vacationTitle(away)}</strong>
      <p className="card-sub">
        {T.body}
        {away.pause_car_advice ? ` ${T.car}` : ""}
      </p>
    </section>
  );
}

/** Settings → Vakantie. Saves both dates together (the server checks the pair). */
export function VacationSettings({ values, onSaved }: {
  values: Record<string, unknown>;
  onSaved?: () => void;
}) {
  const [start, setStart] = useState(String(values["away.start"] ?? ""));
  const [end, setEnd] = useState(String(values["away.end"] ?? ""));
  const [pause, setPause] = useState(values["away.pause_car_advice"] !== false);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    setStart(String(values["away.start"] ?? ""));
    setEnd(String(values["away.end"] ?? ""));
    setPause(values["away.pause_car_advice"] !== false);
  }, [values]);

  async function save(body: Record<string, unknown>) {
    setBusy(true);
    setMsg(null);
    try {
      const r = await apiFetch("/api/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (!r.ok) {
        setMsg(r.status === 422 ? T.invalid : T.failed);
        return;
      }
      if (body["away.start"] === "") {
        setStart("");
        setEnd("");
      }
      setMsg(T.saved);
      onSaved?.();
    } catch {
      setMsg(T.failed);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="settings-group" data-testid="vacation-settings">
      <p className="settings-group-hint">{T.hint}</p>
      <label className="field-label" htmlFor="away-start">{T.from}</label>
      <input id="away-start" type="date" value={start} onChange={(e) => setStart(e.target.value)} />
      <label className="field-label" htmlFor="away-end">{T.until}</label>
      <input id="away-end" type="date" value={end} min={start || undefined}
        onChange={(e) => setEnd(e.target.value)} />
      <label className="field-label">
        <input type="checkbox" checked={pause} onChange={(e) => setPause(e.target.checked)} />{" "}
        {T.pauseCar}
      </label>
      <p className="settings-group-hint">{T.pauseCarHint}</p>
      <div className="remote-leave">
        <button type="button" className="btn-primary" disabled={busy || !start || !end}
          data-testid="vacation-save"
          onClick={() => void save({ "away.start": start, "away.end": end,
            "away.pause_car_advice": pause })}>{T.save}</button>
        <button type="button" className="btn-ghost" disabled={busy || (!start && !end)}
          data-testid="vacation-clear"
          onClick={() => void save({ "away.start": "", "away.end": "" })}>{T.clear}</button>
      </div>
      {msg && <p className="remote-detail" role="status">{msg}</p>}
    </section>
  );
}

export const VACATION_TITLE = T.title;
export const VACATION_HINT = T.hint;
