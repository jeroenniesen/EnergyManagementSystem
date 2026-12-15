// Homeowner review gap 6: how hard the battery works, in equivalent full cycles (EFC) from the
// daily history, against a typical 6000-cycle rating. Read-only (/api/battery/cycles). No state of
// health: the battery does not report one.
import { useEffect, useState } from "react";

import { apiFetch } from "./auth";
import { locale, localized } from "./i18n";

export type BatteryCycles = {
  total_efc: number;
  days_counted: number;
  full_days?: number;
  since: string | null;
  avg_per_day: number | null;
  last_30_days_efc: number;
  warranty_cycles: number;
  warranty_used: number | null;
  years_to_warranty: number | null;
};

const T = localized({
  nl: {
    title: "Batterijcycli",
    total: (n: string) => `${n} volle cycli`,
    since: (d: string) => `sinds ${d}`,
    perDay: (n: string) => `Gemiddeld ${n} per dag`,
    recent: (n: string) => `Laatste 30 dagen: ${n}`,
    used: (pct: string, rated: string) => `${pct}% van ${rated} cycli, wat een thuisbatterij doorgaans meegaat`,
    years: (y: string) => `In dit tempo duurt het nog ongeveer ${y} jaar voordat die grens bereikt is.`,
    note: "Eén volle cyclus = de hele batterij één keer laden en ontladen.",
  },
  en: {
    title: "Battery cycles",
    total: (n: string) => `${n} full cycles`,
    since: (d: string) => `since ${d}`,
    perDay: (n: string) => `On average ${n} a day`,
    recent: (n: string) => `Last 30 days: ${n}`,
    used: (pct: string, rated: string) => `${pct}% of the ${rated} cycles a home battery typically lasts`,
    years: (y: string) => `At this pace it takes about ${y} more years to reach that.`,
    note: "One full cycle = charging and discharging the whole battery once.",
  },
});

function num(v: number, digits = 1): string {
  return v.toLocaleString(locale(), { maximumFractionDigits: digits, minimumFractionDigits: 0 });
}

function fmtDate(iso: string): string {
  const d = new Date(`${iso}T12:00:00`);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString(locale(), { day: "numeric", month: "long", year: "numeric" });
}

export function BatteryCyclesView({ data }: { data: BatteryCycles }) {
  if (!data.since || data.days_counted === 0) return null;
  return (
    <div className="w-card" data-testid="battery-cycles" aria-label={T.title}>
      <div className="bill-label">{T.title} · {T.since(fmtDate(data.since))}</div>
      <div className="bill-big" data-testid="battery-cycles-total">{T.total(num(data.total_efc))}</div>
      {data.avg_per_day != null && <div className="bill-note">{T.perDay(num(data.avg_per_day, 2))}</div>}
      <div className="bill-note">{T.recent(num(data.last_30_days_efc))}</div>
      {data.warranty_used != null && (
        <div className="bill-note">
          {T.used(num(data.warranty_used * 100, 1), num(data.warranty_cycles, 0))}
        </div>
      )}
      {data.years_to_warranty != null && <div className="bill-note">{T.years(num(data.years_to_warranty, 0))}</div>}
      <p className="bill-note">{T.note}</p>
    </div>
  );
}

export function BatteryCyclesCard() {
  const [data, setData] = useState<BatteryCycles | null>(null);
  useEffect(() => {
    let alive = true;
    apiFetch("/api/battery/cycles")
      .then((r) => (r.ok ? (r.json() as Promise<BatteryCycles>) : null))
      .then((v) => alive && setData(v))
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, []);
  return data ? <BatteryCyclesView data={data} /> : null;
}
