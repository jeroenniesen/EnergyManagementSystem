// #130 (epic #482): adopt tonight's night-reserve advice with one tap. Tonight only: the backend
// keeps it until tomorrow's sunrise, then your own setting applies again. Undo is always available
// while it is active. This is a planner input; it never writes the battery or your settings.
import { useState } from "react";

import { apiFetch } from "./auth";
import { locale, localized } from "./i18n";

export type TonightReserve = { soc_pct: number; until: string; set_at?: string | null };

const T = localized({
  nl: {
    adopt: (p: string) => `Overnemen voor vannacht (${p}%)`,
    active: (p: string, t: string) => `Vannacht aangehouden: ${p}% tot ${t}. Daarna geldt je eigen instelling weer.`,
    undo: "Terugdraaien",
    hint: "Alleen voor vannacht — je instellingen veranderen niet.",
    failed: "Lukt nu niet — probeer het zo nog eens.",
  },
  en: {
    adopt: (p: string) => `Use for tonight (${p}%)`,
    active: (p: string, t: string) => `Holding ${p}% tonight until ${t}. After that your own setting applies again.`,
    undo: "Undo",
    hint: "Tonight only — your settings don't change.",
    failed: "That didn't work right now — try again shortly.",
  },
});

/** Parse the `tonight` field of /api/advisor/reserve; anything malformed counts as "none". */
export function parseTonight(v: unknown): TonightReserve | null {
  if (v == null || typeof v !== "object") return null;
  const o = v as Record<string, unknown>;
  if (typeof o.soc_pct !== "number" || !Number.isFinite(o.soc_pct)) return null;
  if (typeof o.until !== "string" || Number.isNaN(Date.parse(o.until))) return null;
  return { soc_pct: o.soc_pct, until: o.until, set_at: typeof o.set_at === "string" ? o.set_at : null };
}

/** Offer the button only when the advice would actually change tonight's plan. */
export function shouldOfferAdopt(recommendedPct: number, currentTargetPct: number, tonight: TonightReserve | null): boolean {
  return tonight == null && Math.round(recommendedPct) !== Math.round(currentTargetPct);
}

export function adoptBody(recommendedPct: number): { soc_pct: number } {
  return { soc_pct: Math.round(recommendedPct * 10) / 10 };
}

export function ReserveTonightAction({
  recommendedPct,
  currentTargetPct,
  tonight,
  onChanged,
}: {
  recommendedPct: number;
  currentTargetPct: number;
  tonight: TonightReserve | null;
  onChanged: (t: TonightReserve | null) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);

  const call = async (method: "POST" | "DELETE") => {
    setBusy(true);
    setError(false);
    try {
      const r = await apiFetch("/api/advisor/reserve/tonight", {
        method,
        headers: { "Content-Type": "application/json" },
        body: method === "POST" ? JSON.stringify(adoptBody(recommendedPct)) : undefined,
      });
      if (!r.ok) throw new Error(String(r.status));
      const v = (await r.json()) as { tonight?: unknown };
      onChanged(parseTonight(v.tonight));
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  };

  if (tonight) {
    const until = new Date(tonight.until).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" });
    return (
      <p className="advisor-hint" role="status" data-testid="reserve-tonight-active">
        {T.active(tonight.soc_pct.toFixed(0), until)}{" "}
        <button type="button" className="btn-ghost" disabled={busy} data-testid="reserve-tonight-undo" onClick={() => void call("DELETE")}>
          {T.undo}
        </button>
        {error && <span data-testid="reserve-tonight-error"> {T.failed}</span>}
      </p>
    );
  }
  if (!shouldOfferAdopt(recommendedPct, currentTargetPct, tonight)) return null;
  return (
    <div className="todays-move-actions" data-testid="reserve-tonight">
      <button type="button" className="btn-primary" disabled={busy} data-testid="reserve-tonight-adopt" onClick={() => void call("POST")}>
        {T.adopt(recommendedPct.toFixed(0))}
      </button>
      <span className="advisor-hint">{T.hint}</span>
      {error && <span className="advisor-hint" role="alert" data-testid="reserve-tonight-error">{T.failed}</span>}
    </div>
  );
}
