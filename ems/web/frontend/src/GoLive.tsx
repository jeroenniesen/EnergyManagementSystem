// "Live gaan" tab (UX review PR 7) — a guided, READ-ONLY route from watching to live control:
//  1. where you are (unknown / demo / watching / blocked / starting / live) + the server's reason,
//  2. a REPLAY of the current settings over recorded days (/api/counterfactual) against a
//     multi-day bar — a supporting signal, not a log of dry-run decisions (said in the copy),
//  3. the floors that still block live writing, each linking to the exact setting,
//  4. once live: the rolling 90-day comparison with a simulated AUTO (/api/finance vs_auto),
//     labelled as such — it is not "since you went live".
//  5. the SERVER's go-live checks (/api/control/go-live) — the same checks POST /api/settings
//     enforces when an admin turns Watch only off or control on (ems/control/go_live.py).
// It NEVER arms anything: the floors are still changed in Settings; config.yaml is only an
// optional host lock now.
import { useEffect, useState } from "react";

import { apiFetch } from "./auth";
import { eur } from "./format";
import {
  ACCEPTANCE_DAYS,
  direction,
  dryRunEvidence,
  goLiveCheckRows,
  goLiveStage,
  type Counterfactual,
  type Direction,
  type GoLiveServerReadiness,
} from "./goLiveModel";
import { localized } from "./i18n";
import { LIVE_WRITING_PANEL } from "./labels";
import { liveWritingConditions, type LiveWritingStatus } from "./topbarChips";
import { Icon } from "./icons";

const dagen = (n: number) => `${n} ${n === 1 ? "dag" : "dagen"}`;
const days = (n: number) => `${n} day${n === 1 ? "" : "s"}`;

const T = localized({
  nl: {
    aria: "Live gaan",
    title: "Live gaan",
    intro:
      "Van meekijken naar echt sturen, in je eigen tempo. Deze pagina verandert niets — je zet elke stap zelf in Instellingen.",
    stage: {
      unknown: "De status van EMS is nog niet bekend.",
      demo: "Je bekijkt een demo. Koppel je eigen apparaten om te beginnen.",
      watching: "EMS kijkt nu alleen mee en stuurt de batterij niet.",
      blocked: "‘Alleen kijken’ staat uit, maar EMS stuurt de batterij nog niet.",
      starting: "EMS start op en controleert sensoren en plan (1–2 min).",
      live: "EMS stuurt de batterij nu live.",
    },
    reason: (r: string) => `Reden: ${r}`,
    evidenceTitle: "Wat je huidige instellingen hadden opgeleverd",
    vsAuto: {
      more: (v: string) => `${v} meer dan de standaardstand van de batterij`,
      less: (v: string) => `${v} minder dan de standaardstand van de batterij`,
      same: () => "ongeveer hetzelfde als de standaardstand van de batterij",
    } as Record<Direction, (v: string) => string>,
    vsNone: {
      more: (v: string) => `${v} meer dan zonder batterij`,
      less: (v: string) => `${v} minder dan zonder batterij`,
      same: () => "ongeveer hetzelfde als zonder batterij",
    } as Record<Direction, (v: string) => string>,
    evidence: (n: number, a: string, b: string) =>
      `Nagespeeld over de afgelopen ${dagen(n)}: ${a}, en ${b}.`,
    simulation:
      "Dit is een simulatie: je huidige instellingen nagespeeld op je eigen meetdata. Er is niets aan de batterij veranderd, en het is geen verslag van wat EMS tijdens het meekijken besloot.",
    progress: (n: number, of: number) => `${Math.min(n, of)} van ${of} dagen nagespeeld`,
    ready: "Genoeg dagen nagespeeld en het plan doet het duidelijk beter dan de standaardstand.",
    notReady: (of: number) => `Voor een betrouwbaar beeld zijn minstens ${of} dagen meetdata nodig, met een duidelijke winst.`,
    dwell: "Net je instellingen veranderd? Kijk dan eerst een paar dagen mee voordat je live gaat.",
    forecastGap: "Er ontbreekt een zonverwachting voor de gemeten dagen — naspelen kan nog niet.",
    noEvidence: "Nog geen meetdagen om na te spelen.",
    gateTitle: "Veiligheidscontroles",
    gateIntro: (days: number) =>
      `EMS laat een beheerder de batterijsturing pas aanzetten als deze controles groen zijn. We raden aan om ${days} dagen mee te kijken.`,
    gateReady: "Alle controles zijn groen. Een beheerder kan nu ‘Alleen kijken’ uitzetten in Instellingen.",
    checklistTitle: "Wat nog moet gebeuren",
    checklistDone: "Alle voorwaarden in Instellingen zijn voldaan.",
    checklistDoneBlocked: "Alle voorwaarden in Instellingen zijn voldaan — de reden hierboven zegt waarom EMS toch nog niet stuurt.",
    retroTitle: "Vergeleken met de standaardstand (laatste 90 dagen)",
    retro: (d: Direction, v: string) =>
      d === "more"
        ? `EMS leverde ${v} meer op dan de batterij in haar eigen standaardstand zou hebben gedaan.`
        : d === "less"
          ? `EMS leverde ${v} minder op dan de batterij in haar eigen standaardstand zou hebben gedaan.`
          : "EMS leverde ongeveer hetzelfde op als de batterij in haar eigen standaardstand.",
    retroCaveat:
      "Gemeten kosten tegenover een gesimuleerde standaardstand, over de laatste 90 dagen — dagen waarop EMS alleen meekeek tellen mee.",
    retroNone: "Nog geen vergelijking beschikbaar — die verschijnt na een paar dagen met meetdata.",
    safety:
      "Veilig terug: zet ‘Alleen kijken’ weer aan in Instellingen, dan valt de batterij terug op haar eigen stand.",
  },
  en: {
    aria: "Go live",
    title: "Go live",
    intro:
      "From watching to real control, at your own pace. This page changes nothing — you take each step yourself in Settings.",
    stage: {
      unknown: "EMS status isn't known yet.",
      demo: "You're looking at a demo. Connect your own devices to get started.",
      watching: "EMS is only watching and isn't controlling the battery.",
      blocked: "‘Watch only’ is off, but EMS isn't controlling the battery yet.",
      starting: "EMS is starting and checking sensors and the plan (1–2 min).",
      live: "EMS is controlling the battery live.",
    },
    reason: (r: string) => `Reason: ${r}`,
    evidenceTitle: "What your current settings would have earned",
    vsAuto: {
      more: (v: string) => `${v} more than the battery's own default`,
      less: (v: string) => `${v} less than the battery's own default`,
      same: () => "about the same as the battery's own default",
    } as Record<Direction, (v: string) => string>,
    vsNone: {
      more: (v: string) => `${v} more than without a battery`,
      less: (v: string) => `${v} less than without a battery`,
      same: () => "about the same as without a battery",
    } as Record<Direction, (v: string) => string>,
    evidence: (n: number, a: string, b: string) => `Replayed over the last ${days(n)}: ${a}, and ${b}.`,
    simulation:
      "This is a simulation: your current settings replayed on your own meter data. Nothing was changed on the battery, and it isn't a record of what EMS decided while watching.",
    progress: (n: number, of: number) => `${Math.min(n, of)} of ${of} days replayed`,
    ready: "Enough days replayed and the plan clearly beats the battery's own default.",
    notReady: (of: number) => `A reliable picture needs at least ${of} days of meter data, with a clear gain.`,
    dwell: "Just changed your settings? Watch for a few days first before going live.",
    forecastGap: "A solar forecast is missing for the measured days — replaying isn't possible yet.",
    noEvidence: "No measured days to replay yet.",
    gateTitle: "Safety checks",
    gateIntro: (days: number) =>
      `EMS only lets an admin turn on battery control once these checks pass. We recommend watching for ${days} days.`,
    gateReady: "All checks pass. An admin can now turn off ‘Watch only’ in Settings.",
    checklistTitle: "What's still needed",
    checklistDone: "All conditions in Settings are met.",
    checklistDoneBlocked: "All conditions in Settings are met — the reason above says why EMS still isn't controlling.",
    retroTitle: "Compared with the default (last 90 days)",
    retro: (d: Direction, v: string) =>
      d === "more"
        ? `EMS earned ${v} more than the battery in its own default mode would have.`
        : d === "less"
          ? `EMS earned ${v} less than the battery in its own default mode would have.`
          : "EMS earned about the same as the battery in its own default mode.",
    retroCaveat:
      "Measured costs against a simulated default, over the last 90 days — days when EMS was only watching are included.",
    retroNone: "No comparison available yet — it appears after a few days of meter data.",
    safety: "Safe way back: turn ‘Watch only’ on again in Settings and the battery falls back to its own mode.",
  },
});

type VsAuto = { saved_eur: number | null };

async function getJson<V>(url: string): Promise<V | null> {
  try {
    const r = await apiFetch(url);
    return r.ok ? ((await r.json()) as V) : null;
  } catch {
    return null;
  }
}

function signed(dir: Direction, v: number, words: Record<Direction, (v: string) => string>): string {
  return words[dir](eur(Math.abs(v)));
}

export function GoLive({ onOpenSettings }: { onOpenSettings: (section: string) => void }) {
  const [status, setStatus] = useState<LiveWritingStatus | null>(null);
  const [values, setValues] = useState<Record<string, unknown> | null>(null);
  const [cf, setCf] = useState<Counterfactual | null>(null);
  const [vsAuto, setVsAuto] = useState<VsAuto | null>(null);
  const [gate, setGate] = useState<GoLiveServerReadiness | null>(null);

  useEffect(() => {
    let alive = true;
    void (async () => {
      const [st, set] = await Promise.all([
        getJson<LiveWritingStatus>("/api/status"),
        getJson<{ values?: Record<string, unknown> }>("/api/settings"),
      ]);
      if (!alive) return;
      setStatus(st);
      setValues(set?.values ?? null);
      const stage = goLiveStage(st);
      // Only fetch what the stage shows: the 14-day replay is not free.
      if (stage === "watching" || stage === "blocked") {
        const [counter, readiness] = await Promise.all([
          getJson<Counterfactual>("/api/counterfactual?days=14"),
          getJson<GoLiveServerReadiness>("/api/control/go-live"),
        ]);
        if (alive) {
          setCf(counter);
          setGate(readiness);
        }
      } else if (stage === "live") {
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
  const reason = status?.dry_run_reason?.trim();
  const showReason = (stage === "watching" || stage === "blocked") && !!reason;

  return (
    <section className="go-live" data-testid="go-live" aria-label={T.aria}>
      <h2 className="settings-group-title">{T.title}</h2>
      <p className="settings-group-hint">{T.intro}</p>
      <p className={`go-live-stage stage-${stage}`} data-testid="go-live-stage" data-stage={stage}>
        {T.stage[stage]}
      </p>
      {showReason && (
        <p className="fin-caveat" data-testid="go-live-reason">{T.reason(reason!)}</p>
      )}

      {(stage === "watching" || stage === "blocked") && (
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
                  {T.evidence(
                    ev.daysUsed,
                    signed(direction(ev.vsAuto), ev.vsAuto, T.vsAuto),
                    signed(direction(ev.vsNone), ev.vsNone, T.vsNone),
                  )}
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
              <p className="fin-caveat">{T.dwell}</p>
            </>
          )}
        </div>
      )}

      {(stage === "watching" || stage === "blocked") && gate && (
        <div className="go-live-block" data-testid="go-live-gate" data-ready={gate.ready ? "yes" : "no"}>
          <h3 className="go-live-h">{T.gateTitle}</h3>
          <p className="fin-caveat">{T.gateIntro(gate.recommended_watch_days)}</p>
          <ul className="live-writing-list">
            {goLiveCheckRows(gate).map((row) => (
              <li key={row.id} className={`live-writing-row ${row.ok ? "is-ok" : "is-missing"}`}
                data-testid={`go-live-gate-${row.id}`} data-ok={row.ok ? "true" : "false"}>
                <Icon name={row.ok ? "check" : "cross"} className="status-mark" />
                <span className="sr-only">{row.ok ? LIVE_WRITING_PANEL.met : LIVE_WRITING_PANEL.unmet}</span>{" "}
                {row.text}
              </li>
            ))}
          </ul>
          {gate.ready && <p data-testid="go-live-gate-ready">{T.gateReady}</p>}
        </div>
      )}

      {stage !== "live" && stage !== "unknown" && stage !== "demo" && (
        <div className="go-live-block" data-testid="go-live-checklist">
          <h3 className="go-live-h">{T.checklistTitle}</h3>
          {open.length === 0 ? (
            <p data-testid="go-live-checklist-done">{stage === "blocked" ? T.checklistDoneBlocked : T.checklistDone}</p>
          ) : (
            <ul className="live-writing-list">
              {rows.map((row) => (
                <li key={row.id} className={`live-writing-row ${row.ok ? "is-ok" : "is-missing"}`}
                  data-testid={`go-live-cond-${row.id}`} data-ok={row.ok ? "true" : "false"}>
                  <Icon name={row.ok ? "check" : "cross"} className="status-mark" />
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
            <>
              <p data-testid="go-live-retro-text">
                {T.retro(direction(vsAuto.saved_eur), eur(Math.abs(vsAuto.saved_eur)))}
              </p>
              <p className="fin-caveat">{T.retroCaveat}</p>
            </>
          ) : (
            <p className="fin-caveat">{T.retroNone}</p>
          )}
        </div>
      )}

      {stage !== "demo" && stage !== "unknown" && <p className="fin-caveat go-live-safety">{T.safety}</p>}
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
