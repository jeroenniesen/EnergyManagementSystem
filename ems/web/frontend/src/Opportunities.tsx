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

type Tried = {
  id: string;
  delta_eur: number | null;
  days_used: number;
  error?: boolean;
  reason?: "offered" | "superseded" | "loss" | "no_difference" | "too_few_days" | "error";
};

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
    tradingTitle: "Handelen op de stroombeurs",
    tradingText:
      "Voor gevorderden: de batterij laten terugleveren als de prijs hoog is. Staat standaard uit en vraagt je eigen bevestiging.",
    tradingOpen: "Naar handelen",
    noHistory: "Nog geen meetgeschiedenis — kansen verschijnen zodra er een paar dagen data is.",
    none: "Geen kansen gevonden: je huidige instellingen deden het de afgelopen dagen al het best.",
    insufficient: "Nog te weinig vergelijkbare dagen om kansen door te rekenen — kijk over een paar dagen opnieuw.",
    failed: "Doorrekenen lukte nu niet. Er is niets vergeleken; probeer het later nog eens.",
    windowHead: (v: string, n: number) => `≈ ${v} in ${n} ${n === 1 ? "dag" : "dagen"}`,
    window: (n: number) => `Simulatie op je eigen meetdata van de afgelopen ${n} ${n === 1 ? "dag" : "dagen"}.`,
    perYear: (v: string) =>
      `Doorgetrokken ≈ ${v} per jaar — alleen als deze dagen representatief zijn; het seizoen telt mee.`,
    lowConfidence: "weinig data",
    simStarted: "Simulator geopend voor deze kans.",
    simulate: "Reken door",
    toSettings: "Naar instellingen",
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
    triedWhy: {
      loss: (v: string) => `had ${v} meer gekost`,
      no_difference: () => "vrijwel geen verschil",
      too_few_days: () => "nog te weinig dagen om te vergelijken",
      error: () => "niet te berekenen",
    } as Record<string, (v: string) => string>,
  },
  en: {
    aria: "Opportunities to pay less",
    title: "Opportunities",
    intro:
      "What you could still change to pay less. Amounts are simulations on your own recent meter data — nothing changes until you confirm it.",
    loading: "Working out opportunities — this can take a moment…",
    error: "Opportunities couldn't be calculated right now. Please try again later.",
    tradingTitle: "Trading on the power exchange",
    tradingText:
      "For advanced users: let the battery export when the price is high. Off by default and needs your own confirmation.",
    tradingOpen: "Go to trading",
    noHistory: "No meter history yet — opportunities appear once there are a few days of data.",
    none: "No opportunities found: your current settings already did best over the last days.",
    insufficient: "Not enough comparable days yet to work out opportunities — check back in a few days.",
    failed: "Working this out failed right now. Nothing was compared; please try again later.",
    windowHead: (v: string, n: number) => `≈ ${v} in ${n} day${n === 1 ? "" : "s"}`,
    window: (n: number) => `Simulation on your own meter data from the last ${n} day${n === 1 ? "" : "s"}.`,
    perYear: (v: string) =>
      `Extrapolated ≈ ${v} per year — only if these days are representative; seasons matter.`,
    lowConfidence: "little data",
    simStarted: "Simulator opened for this opportunity.",
    simulate: "Work it out",
    toSettings: "Go to settings",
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
    triedWhy: {
      loss: (v: string) => `would have cost ${v} more`,
      no_difference: () => "almost no difference",
      too_few_days: () => "not enough days to compare yet",
      error: () => "couldn't be calculated",
    } as Record<string, (v: string) => string>,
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
  onOpenTrading,
}: {
  canOperate?: boolean;
  // Undefined for a non-admin (two-role model): the settings link is then left out.
  onOpenSettings?: (section: string) => void;
  // Trading left the main nav (UX review PR 8); Kansen is its home now.
  onOpenTrading?: () => void;
}) {
  const [data, setData] = useState<OpportunitiesResp | null>(null);
  const [error, setError] = useState(false);
  const [preset, setPreset] = useState<Preset | null>(null);
  const calcRef = useRef<HTMLDivElement>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [announce, setAnnounce] = useState("");

  useEffect(() => {
    let alive = true;
    setError(false);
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
  }, [reloadKey]);

  const simulate = (o: Opportunity) => {
    if (!o.overrides) return;
    setPreset({ key: `opportunity-${o.id}`, label: opportunityTitle(o.id), overrides: o.overrides });
    setAnnounce(T.simStarted);
    const reduce = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    window.requestAnimationFrame(() => {
      calcRef.current?.scrollIntoView({ behavior: reduce ? "auto" : "smooth", block: "start" });
      // Move keyboard / screen-reader focus to the simulator the result will appear in.
      calcRef.current?.focus({ preventScroll: true });
    });
  };

  // Only genuinely "no gain" candidates — never superseded gains or offered ones.
  const tried = (data?.tried ?? []).filter(
    (t) => t.reason != null && t.reason !== "offered" && t.reason !== "superseded",
  );
  const hasSettingItem = data?.items.some((i) => i.kind === "setting") ?? false;

  return (
    <section className="opportunities" data-testid="opportunities" aria-label={T.aria}>
      <h2 className="card-title">{T.title}</h2>
      <p className="opp-intro">{T.intro}</p>

      {error && <p className="fin-caveat" data-testid="opp-error">{T.error}</p>}
      {!error && !data && <p className="dist-msg" data-testid="opp-loading">{T.loading}</p>}
      {data && data.note === "no_history" && (
        <p className="dist-msg" data-testid="opp-no-history">{T.noHistory}</p>
      )}
      {data && !hasSettingItem && data.note === "no_gain" && (
        <p className="dist-msg" data-testid="opp-none">{T.none}</p>
      )}
      {data && !hasSettingItem && data.note === "insufficient_history" && (
        <p className="dist-msg" data-testid="opp-insufficient">{T.insufficient}</p>
      )}
      {data && !hasSettingItem && data.note === "replay_failed" && (
        <p className="fin-caveat" data-testid="opp-failed">{T.failed}</p>
      )}
      <p className="sr-only" role="status" aria-live="polite">{announce}</p>

      {data && data.items.length > 0 && (
        <ol className="opp-list" data-testid="opp-list">
          {data.items.map((o) => (
            <li key={o.id} className="opp-card" data-testid={`opp-${o.id}`}>
              <div className="opp-head">
                <h3 className="opp-title">{opportunityTitle(o.id)}</h3>
                {o.delta_eur != null && o.days_used != null && (
                  <span className="opp-annual" data-testid={`opp-${o.id}-window`}>
                    {T.windowHead(eur(o.delta_eur), o.days_used)}
                  </span>
                )}
              </div>
              <p className="opp-body">{opportunityBody(o)}</p>
              {o.delta_eur != null && o.days_used != null && (
                <p className="opp-evidence" data-testid={`opp-${o.id}-evidence`}>
                  {T.window(o.days_used)}{" "}
                  {o.confidence === "low" && <span className="badge badge-muted">{T.lowConfidence}</span>}
                </p>
              )}
              {o.annual_eur != null && o.annual_eur >= 5 && (
                <p className="opp-evidence" data-testid={`opp-${o.id}-annual`}>
                  {T.perYear(`€${Math.round(o.annual_eur)}`)}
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
                ) : onOpenSettings ? (
                  <button type="button" className="btn-primary" data-testid={`opp-${o.id}-settings`}
                    onClick={() => onOpenSettings("prices")}>
                    {T.toSettings}
                  </button>
                ) : null}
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
                {opportunityTitle(t.id)}:{" "}
                {(T.triedWhy[t.reason ?? "error"] ?? T.triedWhy.error)(eur(Math.abs(t.delta_eur ?? 0)))}
              </li>
            ))}
          </ul>
        </details>
      )}

      <div ref={calcRef} className="opp-calc" data-testid="opp-calc" tabIndex={-1}>
        <WhatIf
          canOperate={canOperate}
          initialPreset={preset}
          key={preset?.key ?? "none"}
          onApplied={() => setReloadKey((k) => k + 1)}
        />
      </div>

      <ConsumersCard />

      {onOpenTrading && (
        <div className="opp-trading" data-testid="opp-trading">
          <h3 className="opp-trading-title">{T.tradingTitle}</h3>
          <p className="fin-caveat">{T.tradingText}</p>
          <button type="button" className="btn-ghost" data-testid="opp-open-trading" onClick={onOpenTrading}>
            {T.tradingOpen} <span aria-hidden="true">→</span>
          </button>
        </div>
      )}
    </section>
  );
}
