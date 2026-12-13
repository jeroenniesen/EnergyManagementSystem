import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, test } from "vitest";

import { type BatteryCycles, BatteryCyclesView } from "./BatteryCycles";
import { setLangForTests } from "./i18n";

afterEach(() => setLangForTests("nl"));

const BASE: BatteryCycles = {
  total_efc: 120.5, days_counted: 200, since: "2026-05-01", avg_per_day: 0.6,
  last_30_days_efc: 21, warranty_cycles: 6000, warranty_used: 0.0201, years_to_warranty: 27,
};

describe("battery cycles", () => {
  test("total, share of the rating and the pace", () => {
    setLangForTests("nl");
    const html = renderToStaticMarkup(<BatteryCyclesView data={BASE} />);
    expect(html).toContain("120,5 volle cycli");
    expect(html).toContain("27 jaar");
    expect(html).toContain("Eén volle cyclus");
  });

  test("nothing without history", () => {
    expect(renderToStaticMarkup(
      <BatteryCyclesView data={{ ...BASE, since: null, days_counted: 0, avg_per_day: null }} />,
    )).toBe("");
  });
});
