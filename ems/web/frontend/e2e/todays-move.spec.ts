import type { Page } from "@playwright/test";
import { expect, test } from "./test";

// UX review PR 6 — "Jouw zet vandaag": cheapest 2 h window for a flexible appliance run.
// Dashboard alignment: the advice comes from the server (/api/appliance-tip?horizon=24h, the
// same scoring as the morning push and the app). Clock pinned to 10:07 Amsterdam (09:07 UTC).
const NOW = new Date("2026-12-07T09:07:00Z");

type Advice = {
  kind: "now" | "shift" | "flat";
  start: string;
  end: string;
  saving_eur: number;
  uses_solar?: boolean;
  quiet_hours?: string;
};

async function mockAdvice(page: Page, advice: Advice | null) {
  await page.route("**/api/appliance-tip*", (route) =>
    route.fulfill({
      contentType: "application/json",
      body: JSON.stringify({
        horizon_hours: 24,
        advice: advice && {
          avg_eur_per_kwh: 0.12, assumed_kwh: 2.2, uses_solar: false, time_zone: "Europe/Amsterdam",
          ...advice,
        },
      }),
    }),
  );
}

const afternoon: Advice = {
  kind: "shift", start: "2026-12-07T13:00:00Z", end: "2026-12-07T15:00:00Z", saving_eur: 0.44,
};

test.describe("Jouw zet vandaag", () => {
  test.beforeEach(async ({ page }) => {
    await page.clock.setFixedTime(NOW);
  });

  test("names the server's window and saving, with the assumption", async ({ page }) => {
    await mockAdvice(page, { ...afternoon, uses_solar: true, quiet_hours: "22:00-07:00" });
    await page.goto("/");
    const card = page.getByTestId("todays-move");
    await expect(card).toBeVisible();
    await expect(page.getByTestId("todays-move-window")).toContainText("tussen 14:00 en 16:00");
    await expect(page.getByTestId("todays-move-saving")).toContainText("≈ €\u00a00,44 goedkoper");
    await expect(page.getByTestId("todays-move-saving")).toContainText("eigen zonnestroom");
    await expect(card).toContainText("Aanname: een was- én een vaatwasbeurt samen");
    await expect(card).toContainText("stille uren zijn meegerekend");
  });

  test("done is remembered for the day and can be undone; reminder downloads a calendar file", async ({ page }) => {
    await mockAdvice(page, afternoon);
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
    await mockAdvice(page, {
      kind: "shift", start: "2026-12-08T04:00:00Z", end: "2026-12-08T06:00:00Z", saving_eur: 0.3,
    });
    await page.goto("/");
    await expect(page.getByTestId("todays-move-window")).toContainText("morgen tussen 05:00 en 07:00");
  });

  test("'done' clears itself at midnight without a reload", async ({ page }) => {
    await page.clock.install({ time: NOW });
    await mockAdvice(page, {
      kind: "shift", start: "2026-12-08T13:00:00Z", end: "2026-12-08T15:00:00Z", saving_eur: 0.3,
    });
    await page.goto("/");
    await page.getByTestId("todays-move-mark-done").click();
    await expect(page.getByTestId("todays-move-done")).toBeVisible();
    await page.clock.fastForward("15:00:00"); // → 01:07 Amsterdam next day; the minute tick fires
    await expect(page.getByTestId("todays-move-done")).toHaveCount(0);
    await expect(page.getByTestId("todays-move-window")).toBeVisible();
  });

  test("says now is fine when the cheapest window starts now", async ({ page }) => {
    await mockAdvice(page, {
      kind: "now", start: "2026-12-07T09:00:00Z", end: "2026-12-07T11:00:00Z", saving_eur: 0.2,
    });
    await page.goto("/");
    await expect(page.getByTestId("todays-move-now")).toBeVisible();
    // No calendar reminder for "now" — its alarm would already be in the past.
    await expect(page.getByTestId("todays-move-remind")).toHaveCount(0);
  });

  test("says it hardly matters on a flat price day", async ({ page }) => {
    await mockAdvice(page, {
      kind: "flat", start: "2026-12-07T09:00:00Z", end: "2026-12-07T11:00:00Z", saving_eur: 0.01,
    });
    await page.goto("/");
    await expect(page.getByTestId("todays-move-flat")).toBeVisible();
    await expect(page.getByTestId("todays-move-remind")).toHaveCount(0);
  });

  test("stays away when the server has no advice (fixed backup / no prices)", async ({ page }) => {
    await mockAdvice(page, null);
    await page.goto("/");
    await expect(page.getByTestId("outcome-tiles")).toBeVisible();
    await expect(page.getByTestId("todays-move")).toHaveCount(0);
  });
});
