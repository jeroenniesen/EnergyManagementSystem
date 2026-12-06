// "Live gaan" tab (UX review PR 7) — a guided, READ-ONLY route from watching to live control:
//  1. where you are (demo / watching / starting / live),
//  2. what EMS would have earned while you watched (a replay simulation, /api/counterfactual),
//     against a multi-day acceptance bar (CLAUDE.md: dry-run before every live strategy),
//  3. the floors that still block live writing, each linking to the exact setting,
//  4. once live: what it measured since (vs the battery's own AUTO, /api/finance vs_auto).
// It NEVER arms anything: every floor is still changed in Settings or config.yaml.
import { useEffect, useState } from "react";

import { apiFetch } from "./auth";
import { eur } from "./format";
import { ACCEPTANCE_DAYS, dryRunEvidence, goLiveStage, type Counterfactual } from "./goLiveModel";
import { localized } from "./i18n";
import { LIVE_WRITING_PANEL } from "./labels";
import { liveWritingConditions, type LiveWritingStatus } from "./topbarChips";

const T = localized({
  nl: {
    aria: "Live gaan",
    title: "Live gaan",
    intro:
      "Van meekijken naar echt sturen, in je eigen tempo. Deze pagina verandert niets — je zet elke stap zelf in Instellingen.",
    stage: {
      demo: "Je bekijkt een demo. Koppel je eigen apparaten om te beginnen.",
      watching: "EMS kijkt nu alleen mee en stuurt de batterij niet.",
      starting: "EMS start op en controleert sensoren en plan (1–2 min).",
      live: "EMS stuurt de batterij nu live.",
    },
    evidenceTitle: "Wat EMS had opgeleverd terwijl je meekeek",
    evidence: (n: number, vsAuto: string, vsNone: string) =>
      `De afgelopen ${n} ${n === 1 ? "dag" : "dagen"} had het plan ${vsAuto} meer opgeleverd dan de standaardstand van de batterij, en ${vsNone} ten opzichte van geen batterij.`,
    evidenceLoss: (n: number, v: string) =>
      `De afgelopen ${n} ${n === 1 ? "dag" : "dagen"} had het plan ${v} minder opgeleverd dan de standaardstand van de batterij. Live gaan levert nu waarschijnlijk niets op.`,
    simulation: "Simulatie op je eigen meetdata — er is niets aan de batterij veranderd.",
    progress: (n: number, of: number) => `${Math.min(n, of)} van ${of} dagen vergeleken`,
    ready: "Genoeg dagen vergeleken en het plan doet het minstens zo goed: je kunt live gaan.",
    notReady: (of: number) =>
      `Kijk liever eerst ${of} dagen mee en vergelijk het plan met wat er echt gebeurde.`,
    forecastGap: "Er ontbreekt een zonverwachting voor de gemeten dagen — vergelijken kan nog niet.",
    noEvidence: "Nog geen meetdagen om mee te vergelijken.",
    checklistTitle: "Wat nog moet gebeuren",
    checklistDone: "Alle voorwaarden zijn voldaan.",
    retroTitle: "Sinds je live bent",
    retro: (v: string, label: string) => `${v} ten opzichte van de standaardstand van de batterij (${label}).`,
    retroNone: "Nog geen gemeten vergelijking — die verschijnt na een paar dagen live sturen.",
    safety:
      "Veilig terug: zet ‘Alleen kijken’ weer aan in Instellingen, dan valt de batterij terug op haar eigen stand.",
  },
  en: {
    aria: "Go live",
    title: "Go live",
    intro:
      "From watching to real control, at your own pace. This page changes nothing — you take each step yourself in Settings.",
    stage: {
      demo: "You're looking at a demo. Connect your own devices to get started.",
      watching: "EMS is only watching and isn't controlling the battery.",
      starting: "EMS is starting and checking sensors and the plan (1–2 min).",
      live: "EMS is controlling the battery live.",
    },
    evidenceTitle: "What EMS would have earned while you watched",
    evidence: (n: number, vsAuto: string, vsNone: string) =>
      `Over the last ${n} day${n === 1 ? "" : "s"} the plan would have earned ${vsAuto} more than the battery's own default, and ${vsNone} compared with no battery.`,
    evidenceLoss: (n: number, v: string) =>
      `Over the last ${n} day${n === 1 ? "" : "s"} the plan would have earned ${v} less than the battery's own default. Going live probably gains nothing right now.`,
    simulation: "Simulation on your own meter data — nothing was changed on the battery.",
    progress: (n: number, of: number) => `${Math.min(n, of)} of ${of} days compared`,
    ready: "Enough days compared and the plan does at least as well: you can go live.",
    notReady: (of: number) => `Better watch for ${of} days first and compare the plan with what really happened.`,
    forecastGap: "A solar forecast is missing for the measured days — comparing isn't possible yet.",
    noEvidence: "No measured days to compare yet.",
    checklistTitle: "What's still needed",
    checklistDone: "All conditions are met.",
    retroTitle: "Since you went live",
    retro: (v: string, label: string) => `${v} compared with the battery's own default (${label}).`,
    retroNone: "No measured comparison yet — it appears after a few days of live control.",
    safety: "Safe way back: turn ‘Watch only’ on again in Settings and the battery falls back to its own mode.",
  },
});

type VsAuto = { saved_eur: number | null; label: string };

async function getJson<V>(url: string): Promise<V | null> {
  try {
    const r = await apiFetch(url);
    return r.ok ? ((await r.json()) as V) : null;
  } catch {
    return null;
  }
}

export function GoLive({ onOpenSettings }: { onOpenSettings: (section: string) => void }) {
  const [status, setStatus] = useState<LiveWritingStatus | null>(null);
  const [values, setValues] = useState<Record<string, unknown> | null>(null);
  const [cf, setCf] = useState<Counterfactual | null>(null);
  const [vsAuto, setVsAuto] = useState<VsAuto | null>(null);

  useEffect(() => {
    let alive = true;
    void (async () => {
      const [st, set, counter] = await Promise.all([
        getJson<LiveWritingStatus>("/api/status"),
        getJson<{ values?: Record<string, unknown> }>("/api/settings"),
        getJson<Counterfactual>("/api/counterfactual?days=14"),
      ]);
      if (!alive) return;
      setStatus(st);
      setValues(set?.values ?? null);
      setCf(counter);
      if (goLiveStage(st) === "live") {
        const d = new Date();
        const ymd = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
        const fin = await getJson<{ vs_auto?: VsAuto | null }>(`/api/finance?period=month&date=${ymd}`);
        if (alive) setVsAuto(fin?.vs_auto ?? null);
      }
    })();
    return () => {
      alive = false;
    };
  }, []);

  const stage = goLiveStage(status);
  const ev = dryRunEvidence(cf);
  const rows = liveWritingConditions(values, status);
  const open = rows.filter((r) => !r.ok);

  return (
    <section className="go-live" data-testid="go-live" aria-label={T.aria}>
      <h2 className="settings-group-title">{T.title}</h2>
      <p className="settings-group-hint">{T.intro}</p>
      <p className={`go-live-stage stage-${stage}`} data-testid="go-live-stage" data-stage={stage}>
        {T.stage[stage]}
      </p>

      {stage !== "live" && stage !== "demo" && (
        <div className="go-live-block" data-testid="go-live-evidence">
          <h3 className="go-live-h">{T.evidenceTitle}</h3>
          {!ev || (ev.daysUsed === 0 && !ev.forecastGap) ? (
            <p className="fin-caveat">{T.noEvidence}</p>
          ) : ev.forecastGap ? (
            <p className="fin-caveat" data-testid="go-live-forecast-gap">{T.forecastGap}</p>
          ) : (
            <>
              {ev.vsAuto != null && ev.vsNone != null && (
                <p data-testid="go-live-evidence-text">
                  {ev.vsAuto >= 0
                    ? T.evidence(ev.daysUsed, eur(ev.vsAuto), eur(ev.vsNone))
                    : T.evidenceLoss(ev.daysUsed, eur(Math.abs(ev.vsAuto)))}
                </p>
              )}
              <p className="fin-caveat">{T.simulation}</p>
              <div className="go-live-progress">
                <progress
                  max={ACCEPTANCE_DAYS}
                  value={Math.min(ev.daysUsed, ACCEPTANCE_DAYS)}
                  aria-label={T.progress(ev.daysUsed, ACCEPTANCE_DAYS)}
                />
                <span>{T.progress(ev.daysUsed, ACCEPTANCE_DAYS)}</span>
              </div>
              <p data-testid="go-live-verdict" data-ready={ev.supportsLive ? "yes" : "no"}>
                {ev.supportsLive ? T.ready : T.notReady(ACCEPTANCE_DAYS)}
              </p>
            </>
          )}
        </div>
      )}

      {stage !== "live" && (
        <div className="go-live-block" data-testid="go-live-checklist">
          <h3 className="go-live-h">{T.checklistTitle}</h3>
          {open.length === 0 ? (
            <p>{T.checklistDone}</p>
          ) : (
            <ul className="live-writing-list">
              {rows.map((row) => (
                <li key={row.id} className={`live-writing-row ${row.ok ? "is-ok" : "is-missing"}`}
                  data-testid={`go-live-cond-${row.id}`} data-ok={row.ok ? "true" : "false"}>
                  <span aria-hidden="true">{row.ok ? "✓" : "✗"}</span>
                  <span className="sr-only">{row.ok ? LIVE_WRITING_PANEL.met : LIVE_WRITING_PANEL.unmet}</span>{" "}
                  <strong>{row.label}</strong> — {row.detail}
                  {!row.ok && row.id !== "yaml" && (
                    <button type="button" className="btn-ghost go-live-open"
                      aria-label={`${LIVE_WRITING_PANEL.openSection}: ${row.label}`}
                      onClick={() => onOpenSettings(row.section)}>
                      {LIVE_WRITING_PANEL.openSection}
                    </button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {stage === "live" && (
        <div className="go-live-block" data-testid="go-live-retro">
          <h3 className="go-live-h">{T.retroTitle}</h3>
          {vsAuto?.saved_eur != null ? (
            <p data-testid="go-live-retro-text">{T.retro(eur(vsAuto.saved_eur), vsAuto.label)}</p>
          ) : (
            <p className="fin-caveat">{T.retroNone}</p>
          )}
        </div>
      )}

      {stage !== "demo" && <p className="fin-caveat go-live-safety">{T.safety}</p>}
    </section>
  );
}

const N = localized({
  nl: {
    text: "EMS kijkt alleen mee. Bekijk wat live sturen had opgeleverd en wat er nog nodig is.",
    open: "Bekijk Live gaan",
    dismiss: "Niet nu",
  },
  en: {
    text: "EMS is only watching. See what live control would have earned and what's still needed.",
    open: "See Go live",
    dismiss: "Not now",
  },
});

const NUDGE_KEY = "ems.golive.nudge.dismissed";

/** Calm Home pointer to "Live gaan" — only while watching for a reason the resident can clear in
 * Settings (see shouldNudgeGoLive); dismissable for the session. Never arms anything. */
export function GoLiveNudge({ show, onOpen }: { show: boolean; onOpen: () => void }) {
  const [dismissed, setDismissed] = useState(() => {
    try {
      return window.sessionStorage.getItem(NUDGE_KEY) === "1";
    } catch {
      return false;
    }
  });
  if (!show || dismissed) return null;
  return (
    <div className="go-live-nudge" data-testid="go-live-nudge">
      <p>{N.text}</p>
      <div className="go-live-nudge-actions">
        <button type="button" className="btn-primary" data-testid="go-live-nudge-open" onClick={onOpen}>
          {N.open}
        </button>
        <button
          type="button"
          className="btn-ghost"
          data-testid="go-live-nudge-dismiss"
          onClick={() => {
            setDismissed(true);
            try {
              window.sessionStorage.setItem(NUDGE_KEY, "1");
            } catch {
              /* private mode: dismissed for this render tree only */
            }
          }}
        >
          {N.dismiss}
        </button>
      </div>
    </div>
  );
}
