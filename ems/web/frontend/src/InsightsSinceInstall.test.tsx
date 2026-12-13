import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, test } from "vitest";

import { setLangForTests } from "./i18n";
import { paybackLine, type SinceInstall, SinceInstallView } from "./InsightsSinceInstall";

afterEach(() => setLangForTests("nl"));

const BASE: SinceInstall = {
  saved_eur: 412.5, days_counted: 120, since: "2026-08-15", install_date: null,
  since_install: false, purchase_eur: null, payback: null,
  wear_cost: { configured_eur_per_kwh: 0.05, suggested: null },
};

describe("since install", () => {
  test("without a price: the total and a hint to enter it", () => {
    setLangForTests("nl");
    const html = renderToStaticMarkup(<SinceInstallView data={BASE} />);
    expect(html).toContain("Bespaard sinds EMS meekijkt");
    expect(html).toContain("aankoopprijs");
  });

  test("with a price: a range of years, never one date", () => {
    setLangForTests("nl");
    expect(paybackLine({ status: "estimate", per_year_eur: 700, remaining_eur: 5000,
      share_paid: 0.1, earliest: "2032-01-01", latest: "2034-06-01", earliest_year: 2032,
      latest_year: 2034 })).toBe("Terugverdiend tussen 2032 en 2034");
    expect(paybackLine({ status: "too_early", days_needed: 1 })).toContain("1 dag ");
    const html = renderToStaticMarkup(<SinceInstallView data={{ ...BASE, purchase_eur: 6000,
      payback: { status: "paid_back", per_year_eur: 800 },
      wear_cost: { configured_eur_per_kwh: 0.05, suggested: { eur_per_kwh: 0.11 } } }} />);
    expect(html).toContain("terugverdiend");
    expect(html).toContain('data-testid="since-install-wear"');
  });

  test("nothing counted yet: nothing shown", () => {
    expect(renderToStaticMarkup(<SinceInstallView data={{ ...BASE, since: null,
      days_counted: 0 }} />)).toBe("");
  });
});
