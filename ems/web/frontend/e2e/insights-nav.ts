import { expect, type Page } from "@playwright/test";

// Redesign 2026-12-13: Kansen is no longer its own tab; the full list lives under
// Inzichten → "Wat je kunt doen" → "Alle kansen". #opportunities still deep-links there.
export async function openKansen(page: Page): Promise<void> {
  await page.getByTestId("nav-insights").click();
  const more = page.getByTestId("insights-all-opps");
  await expect(more).toBeVisible();
  if (!(await more.evaluate((el) => (el as HTMLDetailsElement).open))) {
    await more.locator("summary").click();
  }
  await expect(page.getByTestId("opportunities")).toBeVisible();
}

// "Energie in detail" (charts, flows, money breakdown, gas) is collapsed by default.
export async function openInsightsDetail(page: Page): Promise<void> {
  const detail = page.getByTestId("insights-detail");
  await expect(detail).toBeVisible();
  if (!(await detail.evaluate((el) => (el as HTMLDetailsElement).open))) {
    await detail.locator("summary").first().click();
  }
}
