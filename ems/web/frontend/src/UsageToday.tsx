// "Vandaag verbruikt" (dashboard alignment): how much energy the house used today and how much of
// it came from the battery, the sun and the grid. Read from /api/energy-distribution — a rollup of
// recorded history (no device reads), fetched every 10 minutes, never on the dashboard poll.
import { useEffect, useState } from "react";

import { apiFetch } from "./auth";
import { locale, localized } from "./i18n";

const REFRESH_MS = 10 * 60 * 1000;

export type Distribution = {
  has_data?: boolean;
  home_kwh?: number;
  car_kwh?: number;
  solar_to_home?: number;
  battery_to_home?: number;
  grid_to_home?: number;
};

export const USAGE_COPY = localized({
  nl: {
    title: (kwh: string) => `Vandaag ${kwh} kWh verbruikt`,
    battery: "Batterij",
    solar: "Zon",
    grid: "Net",
    car: (kwh: string) => `Plus ${kwh} kWh voor de auto`,
    aria: (b: string, s: string, g: string) => `Uit de batterij ${b} kWh, van de zon ${s} kWh, van het net ${g} kWh`,
  },
  en: {
    title: (kwh: string) => `${kwh} kWh used today`,
    battery: "Battery",
    solar: "Solar",
    grid: "Grid",
    car: (kwh: string) => `Plus ${kwh} kWh for the car`,
    aria: (b: string, s: string, g: string) => `From the battery ${b} kWh, solar ${s} kWh, grid ${g} kWh`,
  },
});

export type UsageModel = {
  totalKwh: number;
  parts: { key: "battery" | "solar" | "grid"; kwh: number; pct: number }[];
  carKwh: number;
} | null;

const num = (v: unknown) => (typeof v === "number" && Number.isFinite(v) && v > 0 ? v : 0);

export function usageModel(d: Distribution | null): UsageModel {
  if (!d || d.has_data === false) return null;
  const battery = num(d.battery_to_home);
  const solar = num(d.solar_to_home);
  const grid = num(d.grid_to_home);
  const sum = battery + solar + grid;
  const total = num(d.home_kwh) || sum;
  if (total < 0.05 || sum <= 0) return null;
  const parts = ([
    ["battery", battery],
    ["solar", solar],
    ["grid", grid],
  ] as const).map(([key, kwh]) => ({ key, kwh, pct: (kwh / sum) * 100 }));
  return { totalKwh: total, parts, carKwh: num(d.car_kwh) };
}

function kwh(v: number): string {
  return v.toLocaleString(locale(), { minimumFractionDigits: 1, maximumFractionDigits: 1 });
}

export function useUsageToday(): Distribution | null {
  const [d, setD] = useState<Distribution | null>(null);
  useEffect(() => {
    let alive = true;
    const load = () =>
      apiFetch("/api/energy-distribution")
        .then((r) => (r.ok ? r.json() : null))
        .then((body) => {
          if (alive && body) setD(body as Distribution);
        })
        .catch(() => {});
    load();
    const id = window.setInterval(load, REFRESH_MS);
    // Yesterday's total must not sit under "today": reload just after local midnight too.
    const midnight = new Date();
    midnight.setHours(24, 0, 30, 0);
    const atMidnight = window.setTimeout(() => {
      setD(null);
      load();
    }, midnight.getTime() - Date.now());
    const onVisible = () => {
      if (document.visibilityState === "visible") load();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      alive = false;
      window.clearInterval(id);
      window.clearTimeout(atMidnight);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, []);
  return d;
}

export function UsageTodayView({ model }: { model: UsageModel }) {
  if (!model) return null;
  const T = USAGE_COPY;
  const label = { battery: T.battery, solar: T.solar, grid: T.grid };
  const byKey = Object.fromEntries(model.parts.map((p) => [p.key, kwh(p.kwh)]));
  return (
    <section className="usage-today" data-testid="usage-today">
      <h2 className="usage-today-title">{T.title(kwh(model.totalKwh))}</h2>
      <div
        className="usage-bar"
        role="img"
        aria-label={T.aria(byKey.battery, byKey.solar, byKey.grid)}
      >
        {model.parts.map((p) =>
          p.pct > 0 ? (
            <span key={p.key} className={`usage-seg usage-${p.key}`} style={{ width: `${p.pct}%` }} />
          ) : null,
        )}
      </div>
      <p className="usage-legend">
        {model.parts.map((p) => (
          <span key={p.key} className="usage-legend-item" data-testid={`usage-${p.key}`}>
            <span className={`usage-dot usage-${p.key}`} aria-hidden="true" />
            {label[p.key]} {kwh(p.kwh)} kWh
          </span>
        ))}
      </p>
      {model.carKwh >= 0.05 && <p className="usage-car">{T.car(kwh(model.carKwh))}</p>}
    </section>
  );
}

export function UsageToday({ distribution }: { distribution: Distribution | null }) {
  return <UsageTodayView model={usageModel(distribution)} />;
}
