import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, test } from "vitest";

import { setLangForTests } from "./i18n";
import { usageModel, UsageTodayView } from "./UsageToday";

describe("usageModel", () => {
  test("splits the house's use by source", () => {
    const m = usageModel({ has_data: true, home_kwh: 9.6, battery_to_home: 4.8, solar_to_home: 2.1, grid_to_home: 2.7, car_kwh: 0 });
    expect(m?.totalKwh).toBe(9.6);
    expect(m?.parts.map((p) => Math.round(p.pct))).toEqual([50, 22, 28]);
  });
  test("nothing yet → no card", () => {
    expect(usageModel(null)).toBeNull();
    expect(usageModel({ has_data: false })).toBeNull();
    expect(usageModel({ has_data: true, home_kwh: 0.01, grid_to_home: 0.01 })).toBeNull();
  });
  test("renders the Dutch title and car line", () => {
    setLangForTests("nl");
    const html = renderToStaticMarkup(
      createElement(UsageTodayView, {
        model: usageModel({ has_data: true, home_kwh: 9.6, battery_to_home: 4.8, solar_to_home: 2.1, grid_to_home: 2.7, car_kwh: 5 }),
      }),
    );
    expect(html).toContain("Vandaag 9,6 kWh verbruikt");
    expect(html).toContain("Batterij 4,8 kWh");
    expect(html).toContain("Plus 5,0 kWh voor de auto");
  });
});
