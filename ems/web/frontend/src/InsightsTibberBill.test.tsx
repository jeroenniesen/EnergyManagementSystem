import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, test } from "vitest";

import { setLangForTests } from "./i18n";
import { type TibberBill, TibberBillLine } from "./InsightsMoney";

afterEach(() => setLangForTests("nl"));

const BILL: TibberBill = {
  available: true, days_in_window: 31, days_with_data: 14, through: "2026-12-14",
  import_kwh: 140, cost_eur: 35, export_kwh: 56, profit_eur: 7, net_eur: 28,
};

describe("Tibber line in Je rekening", () => {
  test("shows net, coverage and the split in Dutch", () => {
    setLangForTests("nl");
    const html = renderToStaticMarkup(<TibberBillLine bill={BILL} />);
    expect(html).toContain("Volgens Tibber");
    expect(html).toContain("netto");
    expect(html).toContain("14 van 31 dagen");
    expect(html).toContain("140 kWh");
    expect(html).toContain("zonder vaste kosten");
  });

  test("English copy", () => {
    setLangForTests("en");
    const html = renderToStaticMarkup(<TibberBillLine bill={BILL} />);
    expect(html).toContain("According to Tibber");
    expect(html).toContain("14 of 31 days");
  });

  test("hidden without billed days", () => {
    expect(renderToStaticMarkup(<TibberBillLine bill={null} />)).toBe("");
    expect(renderToStaticMarkup(<TibberBillLine bill={{ ...BILL, days_with_data: 0 }} />)).toBe("");
  });
});
