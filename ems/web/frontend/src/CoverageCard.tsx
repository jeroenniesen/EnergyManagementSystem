// #130 rework (epic #482): "What the battery has to cover" — winter: tonight's evening peak
// (17–22 h); summer: the coming night. Expected load split into battery / grid / solar from the
// SAME forward projection the plan uses, next to what the house really used in that window over
// the last days. Read-only: nothing here changes control.
import { useEffect, useState } from "react";

import { apiFetch } from "./auth";
import { locale, localized } from "./i18n";

const REFRESH_MS = 5 * 60 * 1000;

export type CoverageResp = {
  available: boolean;
  reason?: string;
  season?: "summer" | "winter";
  kind?: "evening_peak" | "night";
  window_start?: string;
  window_end?: string;
  in_progress?: boolean;
  expected?: {
    available: boolean;
    load_kwh?: number;
    battery_kwh?: number;
    grid_kwh?: number;
    solar_kwh?: number;
    covered_until?: string | null;
    partial?: boolean;
  };
  measured?: {
    days: number;
    median_load_kwh: number;
    min_load_kwh: number;
    max_load_kwh: number;
    median_grid_kwh: number;
  } | null;
  drift?: "higher" | "lower" | null;
};

const T = localized({
  nl: {
    aria: "Wat de batterij moet dekken",
    titlePeak: (from: string, to: string) => `Avondpiek ${from}–${to}`,
    titleNight: (from: string, to: string) => `Komende nacht ${from}–${to}`,
    now: "nu bezig",
    expected: (load: string) => `Verwacht verbruik ${load} kWh`,
    split: (bat: string, grid: string) => `batterij ${bat} · net ${grid} kWh`,
    solar: (s: string) => ` · zon ${s} kWh`,
    partial: (t: string) => `Prijzen voor later zijn nog niet bekend — de verwachting loopt tot ${t}.`,
    measured: (n: number, med: string, lo: string, hi: string, grid: string) =>
      `Gemeten, laatste ${n} ${n === 1 ? "dag" : "dagen"}: meestal ${med} kWh (${lo}–${hi}), waarvan ${grid} kWh van het net.`,
    noMeasured: "Nog geen volledige metingen van dit venster.",
    driftHigher: "Je verbruikt de laatste dagen duidelijk méér dan verwacht. Het verbruiksprofiel past zich vanzelf aan, maar de batterij kan krapper uitkomen.",
    driftLower: "Je verbruikt de laatste dagen duidelijk minder dan verwacht. Het verbruiksprofiel past zich vanzelf aan.",
    barAria: (bat: string, grid: string) => `Batterij ${bat} kWh, net ${grid} kWh`,
  },
  en: {
    aria: "What the battery has to cover",
    titlePeak: (from: string, to: string) => `Evening peak ${from}–${to}`,
    titleNight: (from: string, to: string) => `Coming night ${from}–${to}`,
    now: "in progress",
    expected: (load: string) => `Expected use ${load} kWh`,
    split: (bat: string, grid: string) => `battery ${bat} · grid ${grid} kWh`,
    solar: (s: string) => ` · solar ${s} kWh`,
    partial: (t: string) => `Later prices aren't published yet — the expectation runs until ${t}.`,
    measured: (n: number, med: string, lo: string, hi: string, grid: string) =>
      `Measured, last ${n} ${n === 1 ? "day" : "days"}: typically ${med} kWh (${lo}–${hi}), of which ${grid} kWh from the grid.`,
    noMeasured: "No complete measurements of this window yet.",
    driftHigher: "You've used clearly more than expected these last days. The load profile adapts by itself, but the battery may come up short.",
    driftLower: "You've used clearly less than expected these last days. The load profile adapts by itself.",
    barAria: (bat: string, grid: string) => `Battery ${bat} kWh, grid ${grid} kWh`,
  },
});

/** kWh with one decimal in the UI language (6,1 / 6.1). */
export function kwh(v: number): string {
  return v.toLocaleString(locale(), { minimumFractionDigits: 1, maximumFractionDigits: 1 });
}

function hhmm(iso: string): string {
  return new Date(iso).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" });
}

/** Show the card only for a usable payload with a positive expected load. */
export function shouldShowCoverage(c: CoverageResp | null | undefined): c is CoverageResp {
  const e = c?.expected;
  return Boolean(
    c?.available && e?.available && typeof e.load_kwh === "number" && Number.isFinite(e.load_kwh) &&
      e.load_kwh > 0 && c.window_start && c.window_end,
  );
}

/** Bar segment widths (%) for battery and grid out of the expected load. */
export function coverageBar(e: NonNullable<CoverageResp["expected"]>): { battery: number; grid: number } {
  const load = Math.max(0, e.load_kwh ?? 0);
  if (load <= 0) return { battery: 0, grid: 0 };
  const pct = (v: number | undefined) => Math.max(0, Math.min(100, ((v ?? 0) / load) * 100));
  const battery = pct(e.battery_kwh);
  return { battery, grid: Math.min(100 - battery, pct(e.grid_kwh)) };
}

export function CoverageCard() {
  const [data, setData] = useState<CoverageResp | null>(null);
  useEffect(() => {
    let alive = true;
    const load = () =>
      apiFetch("/api/advisor/coverage")
        .then((r) => (r.ok ? r.json() : null))
        .then((v: CoverageResp | null) => {
          if (alive) setData(v);
        })
        .catch(() => undefined);
    void load();
    const id = window.setInterval(load, REFRESH_MS);
    return () => {
      alive = false;
      window.clearInterval(id);
    };
  }, []);

  if (!shouldShowCoverage(data)) return null;
  const e = data.expected!;
  const from = hhmm(data.window_start!);
  const to = hhmm(data.window_end!);
  const bar = coverageBar(e);
  const m = data.measured;
  return (
    <section className="charge-need coverage-card" data-testid="coverage-card" aria-label={T.aria}>
      <div className="override-head">
        <span className="metric-label">
          {data.kind === "night" ? T.titleNight(from, to) : T.titlePeak(from, to)}
        </span>
        {data.in_progress && <span className="badge badge-live">{T.now}</span>}
      </div>
      <p className="reserve-advice-row" data-testid="coverage-expected">
        <strong>{T.expected(kwh(e.load_kwh!))}</strong>
        {" — "}
        {T.split(kwh(e.battery_kwh ?? 0), kwh(e.grid_kwh ?? 0))}
        {(e.solar_kwh ?? 0) >= 0.05 && T.solar(kwh(e.solar_kwh ?? 0))}
      </p>
      <div className="coverage-bar" role="img" aria-label={T.barAria(kwh(e.battery_kwh ?? 0), kwh(e.grid_kwh ?? 0))}>
        <div className="coverage-bar-battery" style={{ width: `${bar.battery}%` }} />
        <div className="coverage-bar-grid" style={{ left: `${bar.battery}%`, width: `${bar.grid}%` }} />
      </div>
      {e.partial && e.covered_until && (
        <p className="advisor-hint" data-testid="coverage-partial">{T.partial(hhmm(e.covered_until))}</p>
      )}
      <p className="plan-reason" data-testid="coverage-measured">
        {m
          ? T.measured(m.days, kwh(m.median_load_kwh), kwh(m.min_load_kwh), kwh(m.max_load_kwh), kwh(m.median_grid_kwh))
          : T.noMeasured}
      </p>
      {data.drift && (
        <p className="advisor-hint" role="status" data-testid="coverage-drift">
          {data.drift === "higher" ? T.driftHigher : T.driftLower}
        </p>
      )}
    </section>
  );
}
