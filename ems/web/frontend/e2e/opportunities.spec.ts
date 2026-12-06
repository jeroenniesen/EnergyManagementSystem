import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

// UX review PR 5 — Kansen: ranked, simulated opportunities; nothing is written from this view.
const OPPS = {
  window_days: 14,
  simulation: true,
  items: [
    { id: "export_model_unconfirmed", kind: "check", annual_eur: null, action: "settings:prices" },
    {
      id: "solar_confidence_up", kind: "setting", annual_eur: 35,
      overrides: { "planner.solar_confidence": 90 }, current: { "planner.solar_confidence": 80 },
      window_days: 14, days_used: 14, delta_eur: 1.4, confidence: "ok", trade_off: "forecast_risk",
      simulation: true,
    },
    {
      id: "negative_price_soak", kind: "setting", annual_eur: 20,
      overrides: { "planner.negative_price_soak": true }, current: { "planner.negative_price_soak": false },
      window_days: 14, days_used: 5, delta_eur: 0.3, confidence: "low", trade_off: null, simulation: true,
    },
  ],
  tried: [
    { id: "solar_confidence_up", delta_eur: 1.4, days_used: 14, reason: "offered" },
    { id: "solar_confidence_down", delta_eur: -0.6, days_used: 14, reason: "loss" },
    { id: "negative_price_soak", delta_eur: 0.3, days_used: 5, reason: "offered" },
  ],
};

test.describe("Kansen (opportunities)", () => {
  test.beforeEach(async ({ page }) => {
    await page.route("**/api/opportunities", (route) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(OPPS) }),
    );
  });

  test("ranks opportunities with yearly figure, evidence, trade-off and what was tried", async ({ page }) => {
    await page.goto("/");
    await page.getByTestId("nav-opportunities").click();
    await expect(page).toHaveURL(/#opportunities$/);
    const list = page.getByTestId("opp-list");
    await expect(list.locator("> li")).toHaveCount(3);
    await expect(list.locator("> li").first()).toHaveAttribute("data-testid", "opp-export_model_unconfirmed");
    // Headline is the measured-window simulation; the yearly figure is a visible, caveated extrapolation.
    await expect(page.getByTestId("opp-solar_confidence_up-window")).toHaveText("≈ €1.40 in 14 dagen");
    await expect(page.getByTestId("opp-solar_confidence_up-evidence")).toContainText("Simulatie");
    await expect(page.getByTestId("opp-solar_confidence_up-annual")).toContainText("≈ €35 per jaar");
    await expect(page.getByTestId("opp-solar_confidence_up-annual")).toContainText("seizoen");
    await expect(page.getByTestId("opp-solar_confidence_up")).toContainText("80% naar 90%");
    await expect(page.getByTestId("opp-solar_confidence_up")).toContainText("Afweging");
    await expect(page.getByTestId("opp-negative_price_soak-evidence")).toContainText("weinig data");
    await page.getByTestId("opp-tried").locator("summary").click();
    await expect(page.getByTestId("opp-tried")).toContainText(
      "Wees voorzichtiger met de zonverwachting: had €0.60 meer gekost",
    );
    // Offered items never appear under "without a gain".
    await expect(page.getByTestId("opp-tried")).not.toContainText("Laad bij negatieve prijzen");
    const results = await new AxeBuilder({ page }).include("[data-testid='opportunities']").analyze();
    expect(results.violations).toEqual([]);
  });

  test("'Reken door' runs that scenario in the simulator; nothing is written", async ({ page }) => {
    let body: unknown = null;
    const writes: string[] = [];
    await page.route("**/api/whatif", (route) => {
      body = route.request().postDataJSON();
      route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({
          simulation: true, days: 14, days_used: 14, days_skipped: 0, days_missing_forecast: 0,
          overrides: { "planner.solar_confidence": 90 }, baseline: { cost_eur: 20 },
          variant: { cost_eur: 18.6 }, delta_eur: 1.4, per_day: [], note: "",
        }),
      });
    });
    page.on("request", (r) => {
      if (r.method() === "POST" && r.url().includes("/api/settings")) writes.push(r.url());
    });
    await page.goto("/#opportunities");
    await page.getByTestId("opp-solar_confidence_up-simulate").click();
    await expect(page.getByTestId("opp-calc")).toBeFocused();
    await expect(page.getByTestId("whatif-verdict")).toContainText("≈ €1.40 bespaard");
    await expect(page.getByTestId("whatif-verdict")).toHaveAttribute("role", "status");
    expect(body).toEqual({ overrides: { "planner.solar_confidence": 90 }, days: 14 });
    expect(writes).toEqual([]);
  });

  test("the export check opens the price settings", async ({ page }) => {
    await page.goto("/#opportunities");
    await page.getByTestId("opp-export_model_unconfirmed-settings").click();
    await expect(page).toHaveURL(/#manage\/settings\/prices/);
  });

  for (const [note, testId] of [
    ["insufficient_history", "opp-insufficient"],
    ["replay_failed", "opp-failed"],
    ["no_gain", "opp-none"],
  ] as const) {
    test(`an empty list explains itself truthfully (${note})`, async ({ page }) => {
      await page.unroute("**/api/opportunities");
      await page.route("**/api/opportunities", (route) =>
        route.fulfill({ status: 200, contentType: "application/json",
          body: JSON.stringify({ window_days: 14, items: [], tried: [], note }) }),
      );
      await page.goto("/#opportunities");
      await expect(page.getByTestId(testId)).toBeVisible();
      for (const other of ["opp-insufficient", "opp-failed", "opp-none"].filter((t) => t !== testId)) {
        await expect(page.getByTestId(other)).toHaveCount(0);
      }
    });
  }

  test("is honest with no history and passes axe", async ({ page }) => {
    await page.unroute("**/api/opportunities");
    await page.route("**/api/opportunities", (route) =>
      route.fulfill({ status: 200, contentType: "application/json",
        body: JSON.stringify({ window_days: 14, items: [], tried: [], note: "no_history" }) }),
    );
    await page.goto("/#opportunities");
    await expect(page.getByTestId("opp-no-history")).toBeVisible();
    const results = await new AxeBuilder({ page }).include("[data-testid='opportunities']").analyze();
    expect(results.violations).toEqual([]);
  });
});
