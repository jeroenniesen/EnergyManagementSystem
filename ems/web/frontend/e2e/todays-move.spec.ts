import { expect, type Page, test } from "@playwright/test";

// UX review PR 6 — "Jouw zet vandaag": cheapest 2 h window for a flexible appliance run.
// Clock pinned to 10:07 Amsterdam (09:07 UTC, winter) so the windows are deterministic.
const NOW = new Date("2026-12-07T09:07:00Z");
const SLOT = 15 * 60 * 1000;

function slots(prices: number[]) {
  const first = new Date("2026-12-07T09:00:00Z").getTime();
  return prices.map((p, i) => ({ start: new Date(first + i * SLOT).toISOString(), eur_per_kwh: p, origin: "live" }));
}

async function mockPrices(page: Page, prices: number[], fixed = false) {
  await page.route("**/api/prices", (route) =>
    route.fulfill({
      contentType: "application/json",
      body: JSON.stringify({
        currency: "EUR", resolution: "quarter_hourly", current_eur_per_kwh: prices[0],
        serving_fixed_backup: fixed, slots: slots(prices),
      }),
    }),
  );
}

test.describe("Jouw zet vandaag", () => {
  test.beforeEach(async ({ page }) => {
    await page.clock.setFixedTime(NOW);
  });

  test("names the cheapest window and the saving, with the assumption", async ({ page }) => {
    // Expensive now, cheap 14:00–16:00 Amsterdam (13:00 UTC = slot 16).
    await mockPrices(page, [...Array(16).fill(0.32), ...Array(8).fill(0.12), ...Array(8).fill(0.3)]);
    await page.goto("/");
    const card = page.getByTestId("todays-move");
    await expect(card).toBeVisible();
    await expect(page.getByTestId("todays-move-window")).toContainText("tussen 14:00 en 16:00");
    await expect(page.getByTestId("todays-move-saving")).toContainText("≈ €0.20 goedkoper");
    await expect(card).toContainText("Aanname: één wasbeurt van 1 kWh");
  });

  test("done is remembered for the day and can be undone; reminder downloads a calendar file", async ({ page }) => {
    await mockPrices(page, [...Array(8).fill(0.32), ...Array(8).fill(0.12)]);
    await page.goto("/");
    const download = page.waitForEvent("download");
    await page.getByTestId("todays-move-remind").click();
    expect((await download).suggestedFilename()).toBe("jouw-zet-vandaag.ics");
    await page.getByTestId("todays-move-mark-done").click();
    await expect(page.getByTestId("todays-move-done")).toBeVisible();
    await page.reload();
    await expect(page.getByTestId("todays-move-done")).toBeVisible();
    await page.getByTestId("todays-move-undo").click();
    await expect(page.getByTestId("todays-move-window")).toBeVisible();
  });

  test("labels a window that falls tomorrow as tomorrow", async ({ page }) => {
    // Expensive until 04:00 UTC tomorrow (05:00 Amsterdam), then cheap: the best window is tomorrow.
    const firstCheap = (24 - 9 + 4) * 4; // 09:00 UTC today → 04:00 UTC tomorrow
    await mockPrices(page, [...Array(firstCheap).fill(0.32), ...Array(8).fill(0.05)]);
    await page.goto("/");
    await expect(page.getByTestId("todays-move-window")).toContainText("morgen tussen 05:00 en 07:00");
  });

  test("'done' clears itself at midnight without a reload", async ({ page }) => {
    await page.clock.install({ time: NOW });
    // 40 h of prices: expensive now and tomorrow morning, a cheap block in each afternoon.
    const day = [...Array(16).fill(0.32), ...Array(8).fill(0.12), ...Array(72).fill(0.32)];
    await mockPrices(page, [...day, ...day.slice(0, 64)]);
    await page.goto("/");
    await page.getByTestId("todays-move-mark-done").click();
    await expect(page.getByTestId("todays-move-done")).toBeVisible();
    await page.clock.fastForward("15:00:00"); // → 01:07 Amsterdam next day; the minute tick fires
    await expect(page.getByTestId("todays-move-done")).toHaveCount(0);
    await expect(page.getByTestId("todays-move-window")).toBeVisible();
  });

  test("says now is fine when later isn't meaningfully cheaper", async ({ page }) => {
    await mockPrices(page, Array(32).fill(0.25));
    await page.goto("/");
    await expect(page.getByTestId("todays-move-now")).toBeVisible();
    // No calendar reminder for "now" — its alarm would already be in the past.
    await expect(page.getByTestId("todays-move-remind")).toHaveCount(0);
  });

  test("stays away on the fixed backup price curve (no real prices)", async ({ page }) => {
    await mockPrices(page, [...Array(8).fill(0.32), ...Array(8).fill(0.12)], true);
    await page.goto("/");
    await expect(page.getByTestId("outcome-tiles")).toBeVisible();
    await expect(page.getByTestId("todays-move")).toHaveCount(0);
  });
});
