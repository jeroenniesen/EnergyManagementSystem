import AxeBuilder from "@axe-core/playwright";
import type { Page } from "@playwright/test";
import { expect, test } from "./test";

// UX review PR 7 — "Live gaan": a read-only route from watching to live. Nothing here writes.
const WATCHING = {
  dry_run: true, dry_run_cause: "settings_dry_run", dry_run_reason: "Watch only",
  live_writing: false, live_writing_state: "no", dev_mode: "live",
};
const LIVE = { ...WATCHING, dry_run: false, dry_run_cause: null, live_writing: true, live_writing_state: "yes" };

async function mockStatus(page: Page, status: Record<string, unknown>) {
  await page.route("**/api/status", async (route) => {
    const res = await route.fetch();
    const body = await res.json();
    await route.fulfill({ response: res, json: { ...body, ...status } });
  });
  await page.route("**/api/dashboard", async (route) => {
    const res = await route.fetch();
    const body = await res.json();
    await route.fulfill({ response: res, json: { ...body, status: { ...body.status, ...status } } });
  });
}

async function mockSettings(page: Page, values: Record<string, unknown>, writes: string[]) {
  await page.route("**/api/settings", async (route) => {
    if (route.request().method() !== "GET") writes.push(route.request().method());
    const res = await route.fetch();
    const body = await res.json();
    await route.fulfill({ response: res, json: { ...body, values: { ...body.values, ...values } } });
  });
}

const CF = (days: number, vsAuto: number) => ({
  window: null, days_used: days, days_skipped: 0, days_missing_forecast: 0,
  scenarios: {}, deltas: { planner_vs_no_battery: vsAuto + 6, planner_vs_auto: vsAuto }, note: "",
});

const GATE = {
  ready: false, watched_hours: 5.2, min_watch_hours: 24, recommended_watch_days: 3,
  host_locked: false, blocking: ["watched_long_enough"],
  checks: [
    { id: "host_unlocked", ok: true, detail: "" },
    { id: "live_devices", ok: true, detail: "" },
    { id: "live_prices", ok: true, detail: "" },
    { id: "battery_reachable", ok: true, detail: "" },
    { id: "data_ok", ok: true, detail: "" },
    { id: "watched_long_enough", ok: false, detail: "" },
  ],
};

test.describe("Live gaan", () => {
  test.afterEach(async ({ page }) => {
    // Pages keep polling; don't let an in-flight route.fetch outlive the test.
    await page.unrouteAll({ behavior: "ignoreErrors" });
  });

  test("watching: evidence vs AUTO, acceptance progress and the open floors with links; no writes", async ({ page }) => {
    const writes: string[] = [];
    await mockStatus(page, WATCHING);
    await mockSettings(page, { "control.dry_run": true, "control.operational": false }, writes);
    await page.route("**/api/counterfactual**", (route) =>
      route.fulfill({ contentType: "application/json", body: JSON.stringify(CF(9, 2.4)) }),
    );
    await page.route("**/api/control/go-live", (route) =>
      route.fulfill({ contentType: "application/json", body: JSON.stringify(GATE) }),
    );
    await page.goto("/");
    // Home nudge for a cause the resident can clear in Settings.
    await expect(page.getByTestId("go-live-nudge")).toBeVisible();
    await page.getByTestId("go-live-nudge-open").click();
    await expect(page).toHaveURL(/#manage\/golive$/);
    await expect(page.getByTestId("go-live-stage")).toHaveAttribute("data-stage", "watching");
    await expect(page.getByTestId("go-live-evidence-text")).toContainText("€\u00a02,40 meer");
    await expect(page.getByTestId("go-live-evidence")).toContainText("7 van 7 dagen nagespeeld");
    await expect(page.getByTestId("go-live-verdict")).toHaveAttribute("data-ready", "yes");
    await expect(page.getByTestId("go-live-cond-watch_only")).toHaveAttribute("data-ok", "false");
    await expect(page.getByTestId("go-live-cond-operational")).toHaveAttribute("data-ok", "false");
    // Server go-live gate (/api/control/go-live): shown read-only, here still 5 of 24 hours.
    await expect(page.getByTestId("go-live-gate")).toHaveAttribute("data-ready", "no");
    await expect(page.getByTestId("go-live-gate-watched_long_enough")).toHaveAttribute("data-ok", "false");
    await expect(page.getByTestId("go-live-gate-watched_long_enough")).toContainText("5 van minstens 24 uur");
    await expect(page.getByTestId("go-live-gate-live_prices")).toHaveAttribute("data-ok", "true");
    const results = await new AxeBuilder({ page }).include("[data-testid='go-live']").analyze();
    expect(results.violations).toEqual([]);
    await page.getByTestId("go-live-cond-watch_only").getByRole("button").click();
    await expect(page).toHaveURL(/#manage\/settings\/control/);
    expect(writes).toEqual([]);
  });

  test("losing to AUTO or too few days does not suggest going live", async ({ page }) => {
    await mockStatus(page, WATCHING);
    await page.route("**/api/counterfactual**", (route) =>
      route.fulfill({ contentType: "application/json", body: JSON.stringify(CF(14, -1.1)) }),
    );
    await page.goto("/#manage/golive");
    await expect(page.getByTestId("go-live-evidence-text")).toContainText("€\u00a01,10 minder");
    await expect(page.getByTestId("go-live-verdict")).toHaveAttribute("data-ready", "no");
  });

  test("live: a measured look-back instead of the checklist; no nudge on Home", async ({ page }) => {
    await mockStatus(page, LIVE);
    await page.route("**/api/finance**", (route) =>
      route.fulfill({
        contentType: "application/json",
        body: JSON.stringify({
          period: "month", label: "x", partial: true, days: [],
          totals: { saved_eur: 4, grid_cost_eur: 20, battery_cost_eur: 1, days_with_prices: 5, days_with_data: 5 },
          vs_auto: { saved_eur: 3.45, label: "gesimuleerd", days_window: 90 },
        }),
      }),
    );
    await page.goto("/");
    await expect(page.getByTestId("outcome-tiles")).toBeVisible();
    await expect(page.getByTestId("go-live-nudge")).toHaveCount(0);
    await page.goto("/#manage/golive");
    await expect(page.getByTestId("go-live-stage")).toHaveAttribute("data-stage", "live");
    await expect(page.getByTestId("go-live-retro-text")).toContainText("€\u00a03,45 meer");
    // Honest window: the rolling 90-day comparison, not "since you went live".
    await expect(page.getByTestId("go-live-retro")).toContainText("laatste 90 dagen");
    await expect(page.getByTestId("go-live-checklist")).toHaveCount(0);
  });

  test("armed but not writing: the server's reason, not 'only watching'", async ({ page }) => {
    await mockStatus(page, {
      ...WATCHING, dry_run: false, dry_run_cause: null, live_writing_state: "no",
      dry_run_reason: "Battery unreachable",
    });
    await mockSettings(page, { "control.dry_run": false, "control.operational": true }, []);
    await page.route("**/api/counterfactual**", (route) =>
      route.fulfill({ contentType: "application/json", body: JSON.stringify(CF(14, 0)) }),
    );
    await page.goto("/#manage/golive");
    await expect(page.getByTestId("go-live-stage")).toHaveAttribute("data-stage", "blocked");
    await expect(page.getByTestId("go-live-reason")).toContainText("Battery unreachable");
    // Exactly equal to AUTO is no reason to switch.
    await expect(page.getByTestId("go-live-evidence-text")).toContainText("ongeveer hetzelfde");
    await expect(page.getByTestId("go-live-verdict")).toHaveAttribute("data-ready", "no");
  });

  test("the nudge can be dismissed for the session", async ({ page }) => {
    await mockStatus(page, WATCHING);
    await page.goto("/");
    await page.getByTestId("go-live-nudge-dismiss").click();
    await expect(page.getByTestId("go-live-nudge")).toHaveCount(0);
    await page.reload();
    await expect(page.getByTestId("outcome-tiles")).toBeVisible();
    await expect(page.getByTestId("go-live-nudge")).toHaveCount(0);
  });

  test("demo: no nudge, the page says it's a demo", async ({ page }) => {
    await page.goto("/");
    await expect(page.getByTestId("outcome-tiles")).toBeVisible();
    await expect(page.getByTestId("go-live-nudge")).toHaveCount(0);
    await page.goto("/#manage/golive");
    await expect(page.getByTestId("go-live-stage")).toHaveAttribute("data-stage", "demo");
  });
});
