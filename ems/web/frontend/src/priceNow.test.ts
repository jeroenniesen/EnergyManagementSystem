import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, test } from "vitest";

import { setLangForTests } from "./i18n";
import { msToNextQuarter, PriceNowView } from "./PriceNow";
import { dayOffset, priceNowModel, type PricesResponse } from "./priceNowModel";

const band = (start: string, end: string, tier: "cheap" | "normal" | "expensive", min = 0.08) => ({
  start, end, tier, min_eur_per_kwh: min, max_eur_per_kwh: min,
});

const evening: PricesResponse = {
  current_eur_per_kwh: 0.12,
  serving_fixed_backup: false,
  now: {
    eur_per_kwh: 0.12,
    tier: "normal",
    until: "2026-12-12T00:00:00+01:00",
    next_change: band("2026-12-12T00:00:00+01:00", "2026-12-12T06:00:00+01:00", "cheap"),
    next_cheap: band("2026-12-12T00:00:00+01:00", "2026-12-12T06:00:00+01:00", "cheap"),
    next_expensive: band("2026-12-12T07:00:00+01:00", "2026-12-12T09:00:00+01:00", "expensive", 0.32),
  },
};

afterEach(() => setLangForTests("nl"));

describe("priceNowModel", () => {
  test("normal now, next cheap and expensive windows", () => {
    const m = priceNowModel(evening);
    expect(m.kind).toBe("dynamic");
    if (m.kind !== "dynamic") return;
    expect(m.tier).toBe("normal");
    expect(m.cheap?.current).toBe(false);
    expect(m.cheap?.minEur).toBe(0.08);
    expect(m.expensive?.current).toBe(false);
  });

  test("inside a cheap run says until when", () => {
    const m = priceNowModel({
      ...evening,
      now: { ...evening.now!, eur_per_kwh: 0.08, tier: "cheap", until: "2026-12-12T06:00:00+01:00" },
    });
    expect(m.kind === "dynamic" && m.cheap?.current).toBe(true);
  });

  test("older servers (no now block) still show the price, without labels", () => {
    const m = priceNowModel({ current_eur_per_kwh: 0.21 });
    expect(m).toEqual({ kind: "dynamic", eurPerKwh: 0.21, tier: null, cheap: null, expensive: null });
  });

  test("fixed backup tariff gets no cheap/expensive advice", () => {
    expect(priceNowModel({ ...evening, serving_fixed_backup: true }).kind).toBe("fixed");
  });

  test("no price → nothing", () => {
    expect(priceNowModel(null).kind).toBe("none");
    expect(priceNowModel({ current_eur_per_kwh: null }).kind).toBe("none");
  });
});

describe("PriceNowView", () => {
  test("Dutch card names the next cheap window and the expensive one", () => {
    setLangForTests("nl");
    const now = new Date("2026-12-11T21:57:00Z");
    const html = renderToStaticMarkup(createElement(PriceNowView, { model: priceNowModel(evening), now }));
    expect(html).toContain("Stroom nu");
    expect(html).toContain("€\u00a00,12");
    expect(html).toContain("normaal");
    expect(html).toMatch(/Goedkoop (morgen )?\d\d:\d\d–\d\d:\d\d, vanaf € 0,08\/kWh/);
    expect(html).toContain('data-testid="price-now-expensive"');
  });

  test("renders nothing without a price", () => {
    const html = renderToStaticMarkup(
      createElement(PriceNowView, { model: { kind: "none" }, now: new Date() }),
    );
    expect(html).toBe("");
  });
});

describe("helpers", () => {
  test("dayOffset counts local calendar days", () => {
    const now = new Date(2026, 11, 11, 23, 0);
    expect(dayOffset(new Date(2026, 11, 12, 0, 15), now)).toBe(1);
    expect(dayOffset(new Date(2026, 11, 11, 23, 30), now)).toBe(0);
  });

  test("refresh lands just after the next quarter-hour", () => {
    const at = Date.UTC(2026, 11, 11, 21, 57, 0);
    expect(msToNextQuarter(at)).toBe(3 * 60_000 + 5000);
  });
});
