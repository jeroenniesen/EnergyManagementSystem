import type { Parallel } from "./CarTrial";

export type WeekDay = {
  day: string;
  has_data: boolean;
  grid_cost_eur?: number | null;
  import_cost_eur?: number | null;
  export_credit_eur?: number | null;
  tax_refund_eur?: number | null;
  baseline_cost_eur?: number | null;
  battery_cost_eur?: number | null;
  saved_eur?: number | null;
  provisional?: boolean;
  price_coverage?: number | null;
  sample_coverage?: number | null;
};

let clock: {zone: string; format: Intl.DateTimeFormat} | undefined;

export function homeZone(zone?: string) {
  if (!zone) return undefined;
  if (clock?.zone === zone) return zone;
  try {
    clock = {zone, format: new Intl.DateTimeFormat("en-GB", {timeZone:zone, hour:"2-digit", hourCycle:"h23"})};
    return zone;
  } catch {
    return undefined;
  }
}

export function homeHour(zone?: string, now = new Date()) {
  return homeZone(zone) ? Number(clock!.format.format(now)) : now.getHours();
}

export function homeDate(date: Date, zone?: string) {
  return date.toLocaleDateString("sv-SE", {timeZone:zone});
}

// Keep the first crossing for the timeline. Only older servers lack the
// independent assessment of the last reading before departure.
export function confirmedTrips(trial: Parallel | undefined, dates: Set<string>, zone?: string, now = new Date()) {
  if (!trial?.declared || !homeZone(zone)) return [];
  return trial.sessions.flatMap(row => {
    const departure = new Date(row.departure);
    if (!row.matched || !(departure <= now) || !dates.has(homeDate(departure, zone))) return [];
    const first = row.reached ? new Date(row.reached) : null;
    const confirmed = first && first <= now ? first : null;
    return [{session:row, departure, confirmed, target:row.target, onTime:row.departure_status != null
      ? row.departure_status==="confirmed" : !!confirmed && confirmed <= departure}];
  }).sort((a,b) => b.departure.getTime() - a.departure.getTime());
}

export function homeWeek(days: WeekDay[]) {
  // Both figures must cover exactly the same days. Round the sum of daily cents.
  const week = days.slice(-7);
  const priced = week.filter(d => d.has_data && Number.isFinite(d.grid_cost_eur) && Number.isFinite(d.saved_eur));
  const sum = (field:"grid_cost_eur"|"saved_eur"|"import_cost_eur"|"export_credit_eur"|"baseline_cost_eur"|"battery_cost_eur") => priced.length && priced.every(d=>Number.isFinite(d[field]))
    ? Math.round(priced.reduce((n,d) => n + d[field]!, 0)*100)/100 : null;
  return {count:priced.length, grid:sum("grid_cost_eur"), saved:sum("saved_eur"),
    buy:sum("import_cost_eur"), credit:sum("export_credit_eur"), wear:sum("battery_cost_eur"), baseline:sum("baseline_cost_eur"),
    // Absent unless the supplier refunds; those days simply have nothing to add.
    refund:Math.round(priced.reduce((n,d)=>n+(d.tax_refund_eur ?? 0),0)*100)/100,
    partial:priced.some(d=>(d.price_coverage ?? 1)<1 || (d.sample_coverage ?? 1)<1),
    provisional:priced.some(d=>d.provisional), dates:new Set(week.map(d=>d.day))};
}
