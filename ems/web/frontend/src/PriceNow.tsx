// "Stroom nu" card (dashboard alignment) — see priceNowModel.ts. Read-only: one fetch just after each
// quarter-hour boundary (prices change per quarter-hour; served from memory, no device reads).
import { useEffect, useState } from "react";

import { apiFetch } from "./auth";
import { eur } from "./format";
import { locale, localized } from "./i18n";
import {
  dayOffset,
  priceNowModel,
  type PriceNowModel,
  type PricesResponse,
  type PriceTier,
} from "./priceNowModel";

const QUARTER_MS = 15 * 60 * 1000;

// Milliseconds until a few seconds past the next quarter-hour, so the price shown flips with it.
export function msToNextQuarter(nowMs: number): number {
  return QUARTER_MS - (nowMs % QUARTER_MS) + 5000;
}

export const PRICE_NOW_COPY = localized({
  nl: {
    title: "Stroom nu",
    perKwh: "/kWh",
    tier: { cheap: "goedkoop", normal: "normaal", expensive: "duur" } as Record<PriceTier, string>,
    cheapUntil: (to: string) => `Goedkoop tot ${to}`,
    cheapFrom: (day: string, from: string, to: string, price: string) =>
      `Goedkoop ${day}${from}–${to}, vanaf ${price}/kWh`,
    expensiveUntil: (to: string) => `Duur tot ${to}`,
    expensiveFrom: (day: string, from: string, to: string) => `Duur ${day}${from}–${to}`,
    today: "",
    tomorrow: "morgen ",
    fixed: "Vaste reserveprijs: er zijn nu geen actuele marktprijzen.",
    aria: (price: string, tier: string) => `Stroomprijs nu ${price} per kWh${tier ? `, ${tier}` : ""}`,
  },
  en: {
    title: "Power price now",
    perKwh: "/kWh",
    tier: { cheap: "cheap", normal: "normal", expensive: "expensive" } as Record<PriceTier, string>,
    cheapUntil: (to: string) => `Cheap until ${to}`,
    cheapFrom: (day: string, from: string, to: string, price: string) =>
      `Cheap ${day}${from}–${to}, from ${price}/kWh`,
    expensiveUntil: (to: string) => `Expensive until ${to}`,
    expensiveFrom: (day: string, from: string, to: string) => `Expensive ${day}${from}–${to}`,
    today: "",
    tomorrow: "tomorrow ",
    fixed: "Fixed backup price: no live market prices right now.",
    aria: (price: string, tier: string) => `Power price now ${price} per kWh${tier ? `, ${tier}` : ""}`,
  },
});

function clock(d: Date): string {
  return d.toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" });
}

function dayWord(d: Date, now: Date): string {
  const off = dayOffset(d, now);
  if (off <= 0) return PRICE_NOW_COPY.today;
  if (off === 1) return PRICE_NOW_COPY.tomorrow;
  return `${d.toLocaleDateString(locale(), { weekday: "short" })} `;
}

export function usePrices(): PricesResponse | null {
  const [res, setRes] = useState<PricesResponse | null>(null);
  useEffect(() => {
    let alive = true;
    const load = () =>
      apiFetch("/api/prices")
        .then((r) => (r.ok ? r.json() : null))
        .then((body) => {
          if (alive && body) setRes(body as PricesResponse);
        })
        .catch(() => {});
    let timer = 0;
    const schedule = () => {
      timer = window.setTimeout(() => {
        load();
        schedule();
      }, msToNextQuarter(Date.now()));
    };
    load();
    schedule();
    const onVisible = () => {
      if (document.visibilityState === "visible") load();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      alive = false;
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, []);
  return res;
}

export function PriceNowView({ model, now }: { model: PriceNowModel; now: Date }) {
  if (model.kind === "none") return null;
  const T = PRICE_NOW_COPY;
  const tier = model.kind === "dynamic" ? model.tier : null;
  return (
    <section
      className="price-now"
      data-testid="price-now"
      data-tier={tier ?? undefined}
      aria-label={T.aria(eur(model.eurPerKwh), tier ? T.tier[tier] : "")}
    >
      <h2 className="price-now-title">{T.title}</h2>
      <p className="price-now-value">
        <span className="price-now-price" data-testid="price-now-price">{eur(model.eurPerKwh)}</span>
        <span className="price-now-unit">{T.perKwh}</span>
        {tier && (
          <span className={`price-tier-chip price-tier-${tier}`} data-testid="price-now-tier">
            {T.tier[tier]}
          </span>
        )}
      </p>
      {model.kind === "fixed" && <p className="price-now-line">{T.fixed}</p>}
      {model.kind === "dynamic" && model.cheap && (
        <p className="price-now-line" data-testid="price-now-cheap">
          {model.cheap.current
            ? T.cheapUntil(clock(model.cheap.end))
            : T.cheapFrom(
                dayWord(model.cheap.start, now),
                clock(model.cheap.start),
                clock(model.cheap.end),
                eur(model.cheap.minEur),
              )}
        </p>
      )}
      {model.kind === "dynamic" && model.expensive && (
        <p className="price-now-line" data-testid="price-now-expensive">
          {model.expensive.current
            ? T.expensiveUntil(clock(model.expensive.end))
            : T.expensiveFrom(
                dayWord(model.expensive.start, now),
                clock(model.expensive.start),
                clock(model.expensive.end),
              )}
        </p>
      )}
    </section>
  );
}

export function PriceNow({ prices }: { prices: PricesResponse | null }) {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const t = window.setInterval(() => setNow(new Date()), 60 * 1000);
    return () => window.clearInterval(t);
  }, []);
  return <PriceNowView model={priceNowModel(prices)} now={now} />;
}
