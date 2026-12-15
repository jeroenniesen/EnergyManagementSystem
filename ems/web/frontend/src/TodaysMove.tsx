// "Jouw zet vandaag" card (UX review PR 6). Advice only: nothing is switched; "Gedaan" is
// remembered on this device for the day, and the reminder is a local .ics file (nothing leaves the
// device). Dashboard alignment: the advice itself now comes from the server
// (/api/appliance-tip?horizon=24h, ems/detectors.py appliance_advice_ahead) — the same scoring as
// the morning push and the iOS app (own solar, quiet hours), instead of a browser-side estimate.
import { useEffect, useMemo, useState } from "react";

import { apiFetch } from "./auth";
import { eur } from "./format";
import { locale, localized } from "./i18n";
import { moveIcs, type Move } from "./moveWindow";

const REFRESH_MS = 15 * 60 * 1000;
const DONE_KEY = "ems.move.done";

export const MOVE_COPY = localized({
  nl: {
    title: "Handig moment",
    shift: (day: string, from: string, to: string) => `Zet de was- of vaatwasser aan ${day} tussen ${from} en ${to}`,
    today: "vandaag",
    tomorrow: "morgen",
    saving: (v: string) => `≈ ${v} goedkoper dan een gemiddeld moment`,
    solar: "grotendeels op eigen zonnestroom",
    now: "Nu is een prima moment voor de was- of vaatwasser",
    nowDetail: "Goedkoper wordt het de komende 24 uur niet.",
    flat: "Het maakt de komende 24 uur weinig uit wanneer je wast",
    flatDetail: "De prijzen liggen dicht bij elkaar.",
    assumption: (kwh: string, quiet: boolean) =>
      `Aanname: een was- én een vaatwasbeurt samen (${kwh} kWh) in 2 uur. ${
        quiet ? "Je eigen zon en stille uren zijn meegerekend." : "Je eigen zon is meegerekend."}`,
    done: "Gedaan",
    doneMsg: "Top — gedaan voor vandaag.",
    undo: "Ongedaan maken",
    remind: "Zet in agenda",
    icsTitle: "Was- of vaatwasser aanzetten",
    icsBody: (v: string) => `Goedkoopste moment in de komende 24 uur (≈ ${v} goedkoper dan gemiddeld).`,
  },
  en: {
    title: "Good time to run appliances",
    shift: (day: string, from: string, to: string) =>
      `Run the washing machine or dishwasher ${day} between ${from} and ${to}`,
    today: "today",
    tomorrow: "tomorrow",
    saving: (v: string) => `≈ ${v} cheaper than an average time`,
    solar: "mostly on your own solar",
    now: "Now is a fine time for the washing machine or dishwasher",
    nowDetail: "It won't get cheaper in the next 24 hours.",
    flat: "It hardly matters when you run it in the next 24 hours",
    flatDetail: "Prices are close together.",
    assumption: (kwh: string, quiet: boolean) =>
      `Assumption: one washing machine and one dishwasher run together (${kwh} kWh) over 2 hours. ${
        quiet ? "Your own solar and quiet hours are included." : "Your own solar is included."}`,
    done: "Done",
    doneMsg: "Nice — done for today.",
    undo: "Undo",
    remind: "Add to calendar",
    icsTitle: "Start washing machine or dishwasher",
    icsBody: (v: string) => `Cheapest moment in the next 24 hours (≈ ${v} cheaper than average).`,
  },
});
const T = MOVE_COPY;

/** Server advice (/api/appliance-tip?horizon=24h). */
export type ApplianceAdvice = {
  kind: "now" | "shift" | "flat";
  start: string;
  end: string;
  saving_eur: number;
  avg_eur_per_kwh: number;
  assumed_kwh: number;
  uses_solar: boolean;
  quiet_hours?: string;
};

export type DashboardMove =
  | { kind: "shift" | "now"; start: Date; end: Date; savingEur: number; avgEur: number; usesSolar: boolean; kwh: number; quiet: boolean }
  | { kind: "flat"; kwh: number; quiet: boolean }
  | { kind: "none" };

export function moveFromAdvice(advice: ApplianceAdvice | null | undefined, now: Date): DashboardMove {
  if (!advice) return { kind: "none" };
  const kwh = Number.isFinite(advice.assumed_kwh) ? advice.assumed_kwh : 2.2;
  const quiet = Boolean(advice.quiet_hours?.trim());
  if (advice.kind === "flat") return { kind: "flat", kwh, quiet };
  const start = new Date(advice.start);
  const end = new Date(advice.end);
  if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime())) return { kind: "none" };
  // A window that has already ended is no advice; one that has started is "now".
  if (end.getTime() <= now.getTime()) return { kind: "none" };
  const kind = advice.kind === "shift" && start.getTime() > now.getTime() ? "shift" : "now";
  return { kind, start, end, savingEur: advice.saving_eur, avgEur: advice.avg_eur_per_kwh, usesSolar: advice.uses_solar, kwh, quiet };
}

function dayKey(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function readDone(): string | null {
  try {
    return window.localStorage.getItem(DONE_KEY);
  } catch {
    return null;
  }
}

function hhmm(d: Date): string {
  return d.toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" });
}

export type TodaysMoveState = { move: DashboardMove | null; now: Date };

export function useTodaysMove(): TodaysMoveState {
  const [advice, setAdvice] = useState<ApplianceAdvice | null | undefined>(undefined);
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    let alive = true;
    const load = () =>
      apiFetch("/api/appliance-tip?horizon=24h")
        .then((r) => (r.ok ? r.json() : null))
        .then((v: { advice?: ApplianceAdvice | null } | null) => {
          if (alive && v) setAdvice(v.advice ?? null);
        })
        .catch(() => undefined);
    void load();
    const fetchId = window.setInterval(load, REFRESH_MS);
    // Re-evaluate every minute, and immediately when the tab/PWA comes back, so a window that has
    // started or passed never lingers as advice.
    const tickId = window.setInterval(() => setNow(new Date()), 60 * 1000);
    const onVisible = () => {
      if (document.visibilityState === "visible") {
        setNow(new Date());
        void load();
      }
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      alive = false;
      window.clearInterval(fetchId);
      window.clearInterval(tickId);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, []);
  const move = useMemo(() => (advice === undefined ? null : moveFromAdvice(advice, now)), [advice, now]);
  return { move, now };
}

export function TodaysMove({ move, now }: TodaysMoveState) {
  const today = dayKey(now);
  // Store WHICH day was marked done; "done" is derived, so it clears itself at midnight even on a
  // Home screen that is never reloaded (kiosk / wall tablet).
  const [doneDay, setDoneDay] = useState<string | null>(() => readDone());
  const done = doneDay === today;

  if (!move || move.kind === "none") return null;

  const setDoneState = (value: boolean) => {
    setDoneDay(value ? today : null);
    try {
      if (value) window.localStorage.setItem(DONE_KEY, today);
      else window.localStorage.removeItem(DONE_KEY);
    } catch {
      /* private mode: keep it for this session only */
    }
  };

  const downloadIcs = () => {
    if (move.kind !== "shift") return;
    const icsMove: Extract<Move, { kind: "shift" }> = {
      kind: "shift", start: move.start, end: move.end, avgEur: move.avgEur, nowAvgEur: move.avgEur,
      savingEur: move.savingEur,
    };
    const blob = new Blob([moveIcs(icsMove, T.icsTitle, T.icsBody(eur(move.savingEur)))], {
      type: "text/calendar;charset=utf-8",
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "jouw-zet-vandaag.ics";
    document.body.appendChild(a);
    a.click();
    a.remove();
    // iOS Safari opens the file asynchronously — keep the URL alive long enough.
    window.setTimeout(() => URL.revokeObjectURL(url), 60 * 1000);
  };

  return (
    <section className="todays-move" data-testid="todays-move" aria-labelledby="todays-move-title">
      <h2 className="todays-move-title" id="todays-move-title">{T.title}</h2>
      {done ? (
        <div className="todays-move-done" data-testid="todays-move-done">
          <p role="status">{T.doneMsg}</p>
          <button type="button" className="btn-ghost" data-testid="todays-move-undo" onClick={() => setDoneState(false)}>
            {T.undo}
          </button>
        </div>
      ) : (
        <>
          {move.kind === "shift" && (
            <>
              <p className="todays-move-main" data-testid="todays-move-window">
                {T.shift(dayKey(move.start) === today ? T.today : T.tomorrow, hhmm(move.start), hhmm(move.end))}
              </p>
              <p className="todays-move-saving" data-testid="todays-move-saving">
                {T.saving(eur(move.savingEur))}
                {move.usesSolar ? ` · ${T.solar}` : ""}
              </p>
            </>
          )}
          {move.kind === "now" && (
            <>
              <p className="todays-move-main" data-testid="todays-move-now">{T.now}</p>
              <p className="todays-move-saving">
                {T.nowDetail}
                {move.usesSolar ? ` · ${T.solar}` : ""}
              </p>
            </>
          )}
          {move.kind === "flat" && (
            <>
              <p className="todays-move-main" data-testid="todays-move-flat">{T.flat}</p>
              <p className="todays-move-saving">{T.flatDetail}</p>
            </>
          )}
          <p className="todays-move-assumption">{T.assumption(move.kwh.toLocaleString(locale()), move.quiet)}</p>
          <div className="todays-move-actions">
            <button type="button" className="btn-primary" data-testid="todays-move-mark-done" onClick={() => setDoneState(true)}>
              {T.done}
            </button>
            {/* A reminder only makes sense for a later window, not for "now". */}
            {move.kind === "shift" && (
              <button type="button" className="btn-ghost" data-testid="todays-move-remind" onClick={downloadIcs}>
                {T.remind}
              </button>
            )}
          </div>
        </>
      )}
    </section>
  );
}
