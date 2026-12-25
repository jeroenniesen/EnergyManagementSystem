// "Stroom nu" (dashboard alignment): the price right now, whether that is cheap / normal /
// expensive for the day, and when the next cheap and expensive hours are. The labels come from the
// server (/api/prices `now`, `bands`, slot `tier`; ems/price_tiers.py) so the web dashboard, the
// iOS app and the chart agree. Pure: response in, view model out.

export type PriceTier = "cheap" | "normal" | "expensive";

export type PriceBand = {
  start: string;
  end: string;
  tier: PriceTier;
  min_eur_per_kwh: number;
  max_eur_per_kwh: number;
};

export type PriceNowBlock = {
  eur_per_kwh: number | null;
  tier: PriceTier | null;
  until: string | null;
  next_change: PriceBand | null;
  next_cheap: PriceBand | null;
  next_expensive: PriceBand | null;
};

export type PricesResponse = {
  personal_day?: import("./PersonalAdvice").PersonalDayData;
  current_eur_per_kwh: number | null;
  serving_fixed_backup?: boolean;
  now?: PriceNowBlock | null;
  bands?: PriceBand[];
};

export type PriceNowModel =
  | { kind: "none" }
  | { kind: "fixed"; eurPerKwh: number }
  | {
      kind: "dynamic";
      eurPerKwh: number;
      tier: PriceTier | null;
      // "Goedkoop tot 06:00" when we are in a cheap run, else the next cheap window.
      cheap: { start: Date; end: Date; minEur: number; current: boolean } | null;
      expensive: { start: Date; end: Date; current: boolean } | null;
    };

function date(iso: string | null | undefined): Date | null {
  if (!iso) return null;
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? null : d;
}

export function priceNowModel(res: PricesResponse | null): PriceNowModel {
  if (!res) return { kind: "none" };
  const price = res.now?.eur_per_kwh ?? res.current_eur_per_kwh;
  if (typeof price !== "number" || !Number.isFinite(price)) return { kind: "none" };
  if (res.serving_fixed_backup) return { kind: "fixed", eurPerKwh: price };
  const now = res.now;
  if (!now) return { kind: "dynamic", eurPerKwh: price, tier: null, cheap: null, expensive: null };
  const until = date(now.until);
  let cheap: Extract<PriceNowModel, { kind: "dynamic" }>["cheap"] = null;
  if (now.tier === "cheap" && until) {
    cheap = { start: new Date(), end: until, minEur: price, current: true };
  } else if (now.next_cheap) {
    const s = date(now.next_cheap.start);
    const e = date(now.next_cheap.end);
    if (s && e) cheap = { start: s, end: e, minEur: now.next_cheap.min_eur_per_kwh, current: false };
  }
  let expensive: Extract<PriceNowModel, { kind: "dynamic" }>["expensive"] = null;
  if (now.tier === "expensive" && until) {
    expensive = { start: new Date(), end: until, current: true };
  } else if (now.next_expensive) {
    const s = date(now.next_expensive.start);
    const e = date(now.next_expensive.end);
    if (s && e) expensive = { start: s, end: e, current: false };
  }
  return { kind: "dynamic", eurPerKwh: price, tier: now.tier ?? null, cheap, expensive };
}

// "vandaag" / "morgen" / weekday for a time relative to `now` (local calendar days).
export function dayOffset(d: Date, now: Date): number {
  const a = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const b = new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  return Math.round((b - a) / 86_400_000);
}
