// Kansen / Opportunities (UX review PR 5): "what could I still change to pay less?".
// Reads /api/opportunities — each € figure is a read-only replay of ONE economic setting vs the
// current settings over recent days (ems/opportunities.py), annualised and labelled as an
// extrapolation. Nothing here writes settings: "Reken door" opens the What-if simulator on that
// scenario, where the existing confirm (old → new, #337 / F-38) is the only way to apply it.
// What was tried without a gain is listed too (explainability: also say why NOT to act).
import { useEffect, useRef, useState } from "react";

import { apiFetch } from "./auth";
import { ConsumersCard } from "./ConsumersCard";
import { eur } from "./format";
import { localized } from "./i18n";
import { WhatIf, type Preset } from "./WhatIf";

export type Opportunity = {
  id: string;
  kind: "check" | "setting";
  annual_eur: number | null;
  overrides?: Record<string, unknown>;
  current?: Record<string, unknown>;
  window_days?: number;
  days_used?: number;
  delta_eur?: number;
  confidence?: "ok" | "low";
  trade_off?: string | null;
};

type Tried = { id: string; delta_eur: number | null; days_used: number; error?: boolean };

export type OpportunitiesResp = {
  window_days: number;
  items: Opportunity[];
  tried: Tried[];
  note?: string;
};

const T = localized({
  nl: {
    aria: "Kansen om minder te betalen",
    title: "Kansen",
    intro:
      "Wat je nog kunt veranderen om minder te betalen. Bedragen zijn simulaties op je eigen recente meetdata — er verandert niets totdat jij het bevestigt.",
    loading: "Kansen worden doorgerekend — dit kan even duren…",
    error: "Kansen konden nu niet worden berekend. Probeer het later nog eens.",
    noHistory: "Nog geen meetgeschiedenis — kansen verschijnen zodra er een paar dagen data is.",
    none: "Geen kansen gevonden: je huidige instellingen deden het de afgelopen dagen al het best.",
    perYear: (v: string) => `≈ ${v} per jaar`,
    perYearNote: "als de afgelopen dagen representatief zijn",
    window: (v: string, n: number) => `Had de afgelopen ${n} ${n === 1 ? "dag" : "dagen"} ${v} gescheeld (simulatie).`,
    lowConfidence: "weinig data",
    simulate: "Reken door",
    toSettings: "Naar instellingen",
    rank: (n: number) => `Kans ${n}`,
    titles: {
      export_model_unconfirmed: "Bevestig hoe je teruglevering wordt betaald",
      solar_confidence_up: "Vertrouw de zonverwachting meer",
      solar_confidence_down: "Wees voorzichtiger met de zonverwachting",
      negative_price_soak: "Laad bij negatieve prijzen",
    } as Record<string, string>,
    bodies: {
      export_model_unconfirmed:
        "Elke € in deze app hangt af van je terugleverregeling (saldering of het model na 2027). Bevestig die eerst, dan kloppen alle bedragen.",
      solar_confidence_up: (from: string, to: string) =>
        `Zonverwachting van ${from} naar ${to}: er wordt minder stroom van het net bijgekocht.`,
      solar_confidence_down: (from: string, to: string) =>
        `Zonverwachting van ${from} naar ${to}: er wordt eerder bijgekocht om de nacht zeker te halen.`,
      negative_price_soak: "Laad de batterij als stroom negatief geprijsd is — je krijgt dan geld toe.",
    },
    tradeOff: {
      forecast_risk: "Afweging: op een tegenvallende zonnige dag kan de batterij 's avonds iets eerder leeg zijn.",
      buys_more: "Afweging: er wordt vaker van het net geladen, ook op dagen dat de zon het had gekund.",
    } as Record<string, string>,
    triedTitle: "Ook doorgerekend, zonder voordeel",
    triedRow: (label: string, v: string | null) => (v == null ? `${label}: niet te berekenen` : `${label}: ${v}`),
  },
  en: {
    aria: "Opportunities to pay less",
    title: "Opportunities",
    intro:
      "What you could still change to pay less. Amounts are simulations on your own recent meter data — nothing changes until you confirm it.",
    loading: "Working out opportunities — this can take a moment…",
    error: "Opportunities couldn't be calculated right now. Please try again later.",
    noHistory: "No meter history yet — opportunities appear once there are a few days of data.",
    none: "No opportunities found: your current settings already did best over the last days.",
    perYear: (v: string) => `≈ ${v} per year`,
    perYearNote: "if the last days are representative",
    window: (v: string, n: number) => `Would have made ${v} difference over the last ${n} day${n === 1 ? "" : "s"} (simulation).`,
    lowConfidence: "little data",
    simulate: "Work it out",
    toSettings: "Go to settings",
    rank: (n: number) => `Opportunity ${n}`,
    titles: {
      export_model_unconfirmed: "Confirm how your export is paid",
      solar_confidence_up: "Trust the solar forecast more",
      solar_confidence_down: "Be more cautious with the solar forecast",
      negative_price_soak: "Charge on negative prices",
    } as Record<string, string>,
    bodies: {
      export_model_unconfirmed:
        "Every € in this app depends on your export arrangement (net metering or the post-2027 model). Confirm it first so all amounts are right.",
      solar_confidence_up: (from: string, to: string) =>
        `Solar forecast from ${from} to ${to}: less power is bought from the grid.`,
      solar_confidence_down: (from: string, to: string) =>
        `Solar forecast from ${from} to ${to}: it buys earlier to be sure of the night.`,
      negative_price_soak: "Charge the battery when power is negatively priced — you get paid to use it.",
    },
    tradeOff: {
      forecast_risk: "Trade-off: on a disappointing sunny day the battery may run out a little earlier in the evening.",
      buys_more: "Trade-off: it charges from the grid more often, also on days the sun could have done it.",
    } as Record<string, string>,
    triedTitle: "Also worked out, without a gain",
    triedRow: (label: string, v: string | null) => (v == null ? `${label}: couldn't be calculated` : `${label}: ${v}`),
  },
});

function pct(v: unknown): string {
  return typeof v === "number" ? `${Math.round(v)}%` : "—";
}

export function opportunityBody(o: Opportunity): string {
  const knob = "planner.solar_confidence";
  if (o.id === "solar_confidence_up" || o.id === "solar_confidence_down") {
    return T.bodies[o.id](pct(o.current?.[knob]), pct(o.overrides?.[knob]));
  }
  if (o.id === "export_model_unconfirmed" || o.id === "negative_price_soak") return T.bodies[o.id];
  return "";
}

export function opportunityTitle(id: string): string {
  return T.titles[id] ?? id;
}

export function Opportunities({
  canOperate = true,
  onOpenSettings,
}: {
  canOperate?: boolean;
  onOpenSettings: (section: string) => void;
}) {
  const [data, setData] = useState<OpportunitiesResp | null>(null);
  const [error, setError] = useState(false);
  const [preset, setPreset] = useState<Preset | null>(null);
  const calcRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let alive = true;
    apiFetch("/api/opportunities")
      .then((r) => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        return r.json();
      })
      .then((v: OpportunitiesResp) => alive && setData(v))
      .catch(() => alive && setError(true));
    return () => {
      alive = false;
    };
  }, []);

  const simulate = (o: Opportunity) => {
    if (!o.overrides) return;
    setPreset({ key: `opportunity-${o.id}`, label: opportunityTitle(o.id), overrides: o.overrides });
    const reduce = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    window.requestAnimationFrame(() =>
      calcRef.current?.scrollIntoView({ behavior: reduce ? "auto" : "smooth", block: "start" }),
    );
  };

  const offered = new Set(data?.items.map((i) => i.id) ?? []);
  const tried = (data?.tried ?? []).filter((t) => !offered.has(t.id));

  return (
    <section className="opportunities" data-testid="opportunities" aria-label={T.aria}>
      <h2 className="card-title">{T.title}</h2>
      <p className="opp-intro">{T.intro}</p>

      {error && <p className="fin-caveat" data-testid="opp-error">{T.error}</p>}
      {!error && !data && <p className="dist-msg" data-testid="opp-loading">{T.loading}</p>}
      {data && data.note === "no_history" && (
        <p className="dist-msg" data-testid="opp-no-history">{T.noHistory}</p>
      )}
      {data && data.note !== "no_history" && data.items.length === 0 && (
        <p className="dist-msg" data-testid="opp-none">{T.none}</p>
      )}

      {data && data.items.length > 0 && (
        <ol className="opp-list" data-testid="opp-list">
          {data.items.map((o, i) => (
            <li key={o.id} className="opp-card" data-testid={`opp-${o.id}`} aria-label={T.rank(i + 1)}>
              <div className="opp-head">
                <h3 className="opp-title">{opportunityTitle(o.id)}</h3>
                {o.annual_eur != null && (
                  <span className="opp-annual" data-testid={`opp-${o.id}-annual`} title={T.perYearNote}>
                    {T.perYear(eur(o.annual_eur))}
                  </span>
                )}
              </div>
              <p className="opp-body">{opportunityBody(o)}</p>
              {o.delta_eur != null && o.days_used != null && (
                <p className="opp-evidence" data-testid={`opp-${o.id}-evidence`}>
                  {T.window(eur(o.delta_eur), o.days_used)}{" "}
                  {o.confidence === "low" && <span className="badge badge-muted">{T.lowConfidence}</span>}
                </p>
              )}
              {o.trade_off && T.tradeOff[o.trade_off] && (
                <p className="opp-tradeoff">{T.tradeOff[o.trade_off]}</p>
              )}
              <div className="opp-actions">
                {o.kind === "setting" ? (
                  <button type="button" className="btn-primary" data-testid={`opp-${o.id}-simulate`}
                    onClick={() => simulate(o)}>
                    {T.simulate}
                  </button>
                ) : (
                  <button type="button" className="btn-primary" data-testid={`opp-${o.id}-settings`}
                    onClick={() => onOpenSettings("prices")}>
                    {T.toSettings}
                  </button>
                )}
              </div>
            </li>
          ))}
        </ol>
      )}

      {tried.length > 0 && (
        <details className="opp-tried" data-testid="opp-tried">
          <summary>{T.triedTitle}</summary>
          <ul>
            {tried.map((t) => (
              <li key={t.id}>
                {T.triedRow(opportunityTitle(t.id), t.error || t.delta_eur == null ? null : eur(t.delta_eur))}
              </li>
            ))}
          </ul>
        </details>
      )}

      <div ref={calcRef} className="opp-calc" data-testid="opp-calc">
        <WhatIf canOperate={canOperate} initialPreset={preset} key={preset?.key ?? "none"} />
      </div>

      <ConsumersCard />
    </section>
  );
}
