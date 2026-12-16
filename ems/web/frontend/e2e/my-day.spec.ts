import { expect, test } from "@playwright/test";

test("personal cards persist, and history is requested only when opened", async ({ page }) => {
  let reads = 0;
  await page.route("**/api/audit?category=battery_decision&limit=5", route => {
    reads++;
    return route.fulfill({ json: { entries: [{
      id: 4, ts: "2026-06-10T09:00:00Z", summary: "Preview", category: "battery_decision",
      state: "not_applied", explanation: "Reserve 15%", detail: { decision_reason: { expected_benefit: { eur: 1.32 } } },
    }, {
      id: 3, ts: "2026-06-10T08:00:00Z", category: "battery_decision", state: "applied",
      summary: "Confirmed", explanation: "Peak", detail: { from_mode: "auto", desired_mode: "charge" },
    }] } });
  });
  await page.setViewportSize({ width: 320, height: 740 });
  await page.goto("/");
  const day = page.getByTestId("my-day");
  const cards = day.locator("[data-day]");
  const editor = day.locator(".day-heading button");
  await editor.click();
  await day.locator(".day-editor input").first().uncheck();
  await day.locator(".day-editor > div").nth(2).locator("button").first().click();
  await editor.click();
  await page.reload();
  await expect(cards.first()).toHaveAttribute("data-day", "advice");
  await expect(cards).toHaveCount(3);
  expect(reads).toBe(0);
  for (const button of await day.locator(".my-day-periods button").all()) {
    const box = await button.boundingBox();
    expect(box!.width).toBeGreaterThan(54);
    expect(await button.evaluate(el => el.scrollHeight <= el.clientHeight)).toBe(true);
  }
  await day.locator(".my-day-periods button").first().click();
  await day.locator("summary").first().click();
  await expect(day.getByText("Reserve 15%")).toBeVisible();
  await expect(day.getByText(/1[,.]32/)).toBeVisible();
  await day.locator("summary").last().click();
  await expect(day.getByText(/Automati.* → /)).toBeVisible();
  expect(reads).toBe(1);
  await day.locator(".my-day-periods button").last().click();
  await expect(day.getByText("Reserve 15%")).toHaveCount(0);
  await editor.click();
  await day.locator(".day-editor > button").click();
  await expect(cards.first()).toHaveAttribute("data-day","summary");
  await expect(cards).toHaveCount(4);
  expect(await day.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
});
