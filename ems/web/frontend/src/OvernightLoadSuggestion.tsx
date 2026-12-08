// Overnight-load self-calibration (#82 part 3): EMS measures what the house used at night and
// suggests a value for `battery.overnight_load_kwh`. Suggest-first: "Overnemen" is one tap on the
// normal, audited POST /api/settings writer — nothing is applied automatically, and the card is
// hidden when there is nothing worth suggesting.
import { useEffect, useState } from "react";

import { apiFetch } from "./auth";
import { locale, localized } from "./i18n";

export type OvernightSuggestion = {
  configured_kwh: number;
  nights: number;
  measured_avg_w: number | null;
  night_hours: number | null;
  season: "winter" | "summer" | "shoulder" | null;
  proposed_kwh: number | null;
  suggest: boolean;
};

const KEY = "battery.overnight_load_kwh";

/** Show the card only for a real, sane suggestion (nothing to nag about otherwise). */
export function shouldShowOvernight(s: OvernightSuggestion | null | undefined): boolean {
  return Boolean(
    s && s.suggest && typeof s.proposed_kwh === "number" && Number.isFinite(s.proposed_kwh) &&
      typeof s.measured_avg_w === "number",
  );
}

/** The one-tap body: exactly `{ "battery.overnight_load_kwh": <proposed> }`, or null. */
export function overnightSettingsBody(
  s: OvernightSuggestion | null | undefined,
): { [KEY]: number } | null {
  if (!shouldShowOvernight(s)) return null;
  return { [KEY]: s!.proposed_kwh as number };
}

const nl1 = (v: number) =>
  v.toLocaleString(locale(), { minimumFractionDigits: 1, maximumFractionDigits: 1 });

const T = localized({
  nl: {
    aria: "Voorstel overnachtverbruik",
    title: "Overnachtverbruik",
    badge: "Voorstel",
    main: (proposed: string, current: string) =>
      `EMS stelt ${proposed} kWh voor (nu ${current} kWh).`,
    evidence: (w: string, n: number) =>
      `Gemeten: gemiddeld ${w} W 's nachts over de laatste ${n} complete nachten. Over een nacht van 12 uur is dat het voorstel.`,
    winter:
      "Dit is gemeten in de winter, met lange nachten en meer verbruik. In de zomer ligt het meestal lager; EMS stelt dan opnieuw een waarde voor.",
    summer:
      "Dit is gemeten in de zomer. In de winter ligt het meestal hoger; EMS stelt dan opnieuw een waarde voor.",
    use: "EMS gebruikt deze waarde als verwacht nachtverbruik, onder meer om te bepalen hoe vol de batterij moet zijn als de zon ondergaat.",
    apply: (v: string) => `Overnemen (${v} kWh)`,
    saved: "Overgenomen. Je kunt het altijd terugzetten in Instellingen.",
    failed: "Overnemen lukte niet. Probeer het later opnieuw.",
    readonly: "Alleen een beheerder of bewoner met schrijfrechten kan dit overnemen.",
  },
  en: {
    aria: "Overnight load suggestion",
    title: "Overnight load",
    badge: "Suggestion",
    main: (proposed: string, current: string) =>
      `EMS suggests ${proposed} kWh (now ${current} kWh).`,
    evidence: (w: string, n: number) =>
      `Measured: on average ${w} W at night over the last ${n} complete nights. Over a 12-hour night that is the suggestion.`,
    winter:
      "This was measured in winter, with long nights and higher use. In summer it is usually lower; EMS will suggest a new value then.",
    summer:
      "This was measured in summer. In winter it is usually higher; EMS will suggest a new value then.",
    use: "EMS uses this value as the expected night load, among other things to decide how full the battery should be at sunset.",
    apply: (v: string) => `Apply (${v} kWh)`,
    saved: "Applied. You can always change it back in Settings.",
    failed: "Applying didn't work. Please try again later.",
    readonly: "Only an admin or a resident with write access can apply this.",
  },
});

export function OvernightLoadSuggestion({ canOperate = true }: { canOperate?: boolean }) {
  const [sug, setSug] = useState<OvernightSuggestion | null>(null);
  const [state, setState] = useState<"idle" | "saving" | "saved" | "error">("idle");

  useEffect(() => {
    let alive = true;
    apiFetch("/api/advisor/overnight-load")
      .then((r) => (r.ok ? r.json() : null))
      .then((v: { suggestion?: OvernightSuggestion } | null) => {
        if (alive && v?.suggestion) setSug(v.suggestion);
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, []);

  if (!sug) return null;
  if (state !== "saved" && !shouldShowOvernight(sug)) return null;
  const proposed = sug.proposed_kwh ?? sug.configured_kwh;

  const apply = () => {
    const payload = overnightSettingsBody(sug);
    if (!canOperate || state === "saving" || !payload) return;
    setState("saving");
    apiFetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    })
      .then((r) => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        setState("saved");
      })
      .catch(() => setState("error"));
  };

  return (
    <section className="charge-need reserve-advice" data-testid="overnight-load" aria-label={T.aria}>
      <div className="override-head">
        <span className="metric-label">{T.title}</span>
        <span className="badge badge-amber">{T.badge}</span>
      </div>
      {state === "saved" ? (
        <p className="advisor-hint" role="status" data-testid="overnight-load-saved">
          {T.saved}
        </p>
      ) : (
        <>
          <p className="reserve-advice-row" data-testid="overnight-load-main">
            {T.main(nl1(proposed), nl1(sug.configured_kwh))}
          </p>
          <p className="plan-reason" data-testid="overnight-load-evidence">
            {T.evidence((sug.measured_avg_w ?? 0).toLocaleString(locale()), sug.nights)}
          </p>
          {sug.season === "winter" && (
            <p className="advisor-hint" data-testid="overnight-load-season">{T.winter}</p>
          )}
          {sug.season === "summer" && (
            <p className="advisor-hint" data-testid="overnight-load-season">{T.summer}</p>
          )}
          <p className="advisor-hint">{T.use}</p>
          <div className="todays-move-actions">
            <button
              type="button"
              className="btn-primary"
              data-testid="overnight-load-apply"
              disabled={!canOperate || state === "saving"}
              onClick={apply}
            >
              {T.apply(nl1(proposed))}
            </button>
          </div>
          {!canOperate && <p className="advisor-hint">{T.readonly}</p>}
          {state === "error" && (
            <p className="fin-caveat" role="alert" data-testid="overnight-load-error">
              {T.failed}
            </p>
          )}
        </>
      )}
    </section>
  );
}
