// "Jouw zet vandaag" card (UX review PR 6) — see moveWindow.ts for the honesty rules. Advice only:
// nothing is switched; "Gedaan" is remembered on this device for the day, and the reminder is a
// local .ics file (no service, nothing leaves the device).
import { useEffect, useMemo, useState } from "react";

import { apiFetch } from "./auth";
import { eur } from "./format";
import { locale, localized } from "./i18n";
import { ASSUMED_KWH, findMove, moveIcs, type Move, type PriceSlot } from "./moveWindow";

const REFRESH_MS = 15 * 60 * 1000;
const DONE_KEY = "ems.move.done";

const T = localized({
  nl: {
    aria: "Jouw zet vandaag",
    title: "Jouw zet vandaag",
    shift: (from: string, to: string) => `Zet de was- of vaatwasser aan tussen ${from} en ${to}`,
    saving: (v: string) => `≈ ${v} goedkoper dan nu starten`,
    now: "Nu is een prima moment voor de was- of vaatwasser",
    nowDetail: "Later wordt het vandaag niet merkbaar goedkoper.",
    assumption: `Aanname: één wasbeurt van ${ASSUMED_KWH} kWh in 2 uur, op basis van de stroomprijs. Eigen zonnestroom kan het nog goedkoper maken.`,
    done: "Gedaan",
    doneMsg: "Top — gedaan voor vandaag.",
    undo: "Ongedaan maken",
    remind: "Zet in agenda",
    icsTitle: "Was- of vaatwasser aanzetten",
    icsBody: (v: string) => `Goedkoopste moment vandaag (≈ ${v} goedkoper). Aanname: ${ASSUMED_KWH} kWh in 2 uur.`,
    icsBodyNow: `Goed moment. Aanname: ${ASSUMED_KWH} kWh in 2 uur.`,
  },
  en: {
    aria: "Your move today",
    title: "Your move today",
    shift: (from: string, to: string) => `Run the washing machine or dishwasher between ${from} and ${to}`,
    saving: (v: string) => `≈ ${v} cheaper than starting now`,
    now: "Now is a fine time for the washing machine or dishwasher",
    nowDetail: "It won't get noticeably cheaper later today.",
    assumption: `Assumption: one run of ${ASSUMED_KWH} kWh over 2 hours, based on the power price. Your own solar can make it cheaper still.`,
    done: "Done",
    doneMsg: "Nice — done for today.",
    undo: "Undo",
    remind: "Add to calendar",
    icsTitle: "Start washing machine or dishwasher",
    icsBody: (v: string) => `Cheapest moment today (≈ ${v} cheaper). Assumption: ${ASSUMED_KWH} kWh over 2 hours.`,
    icsBodyNow: `Good moment. Assumption: ${ASSUMED_KWH} kWh over 2 hours.`,
  },
});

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

export function useTodaysMove(): Move | null {
  const [prices, setPrices] = useState<{ slots: PriceSlot[]; fixed: boolean } | null>(null);
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    let alive = true;
    const load = () =>
      apiFetch("/api/prices")
        .then((r) => (r.ok ? r.json() : null))
        .then((v: { slots?: PriceSlot[]; serving_fixed_backup?: boolean } | null) => {
          if (alive && v) setPrices({ slots: v.slots ?? [], fixed: Boolean(v.serving_fixed_backup) });
        })
        .catch(() => undefined);
    void load();
    const fetchId = window.setInterval(load, REFRESH_MS);
    // Re-evaluate every 5 min so a passed window doesn't linger as advice.
    const tickId = window.setInterval(() => setNow(new Date()), 5 * 60 * 1000);
    return () => {
      alive = false;
      window.clearInterval(fetchId);
      window.clearInterval(tickId);
    };
  }, []);
  return useMemo(
    () => (prices ? findMove({ slots: prices.slots, now, fixedBackup: prices.fixed }) : null),
    [prices, now],
  );
}

export function TodaysMove({ move }: { move: Move | null }) {
  const today = dayKey(new Date());
  const [done, setDone] = useState(() => readDone() === today);

  if (!move || move.kind === "none") return null;

  const setDoneState = (value: boolean) => {
    setDone(value);
    try {
      if (value) window.localStorage.setItem(DONE_KEY, today);
      else window.localStorage.removeItem(DONE_KEY);
    } catch {
      /* private mode: keep it for this session only */
    }
  };

  const downloadIcs = () => {
    const body = move.kind === "shift" ? T.icsBody(eur(move.savingEur)) : T.icsBodyNow;
    const blob = new Blob([moveIcs(move, T.icsTitle, body)], { type: "text/calendar" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "jouw-zet-vandaag.ics";
    document.body.appendChild(a);
    a.click();
    a.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  return (
    <section className="todays-move" data-testid="todays-move" aria-label={T.aria}>
      <h2 className="todays-move-title">{T.title}</h2>
      {done ? (
        <p className="todays-move-done" role="status" data-testid="todays-move-done">
          {T.doneMsg}{" "}
          <button type="button" className="btn-ghost" data-testid="todays-move-undo" onClick={() => setDoneState(false)}>
            {T.undo}
          </button>
        </p>
      ) : (
        <>
          {move.kind === "shift" ? (
            <>
              <p className="todays-move-main" data-testid="todays-move-window">
                {T.shift(hhmm(move.start), hhmm(move.end))}
              </p>
              <p className="todays-move-saving" data-testid="todays-move-saving">
                {T.saving(eur(move.savingEur))}
              </p>
            </>
          ) : (
            <>
              <p className="todays-move-main" data-testid="todays-move-now">{T.now}</p>
              <p className="todays-move-saving">{T.nowDetail}</p>
            </>
          )}
          <p className="todays-move-assumption">{T.assumption}</p>
          <div className="todays-move-actions">
            <button type="button" className="btn-primary" data-testid="todays-move-mark-done" onClick={() => setDoneState(true)}>
              {T.done}
            </button>
            <button type="button" className="btn-ghost" data-testid="todays-move-remind" onClick={downloadIcs}>
              {T.remind}
            </button>
          </div>
        </>
      )}
    </section>
  );
}
