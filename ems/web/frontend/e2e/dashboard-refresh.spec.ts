import { expect, test } from "@playwright/test";

// Uses the real single request, so not the shared ./test fixture.
test("an open dashboard refreshes with one request and a hidden tab with none", async ({ page }) => {
  await page.clock.install();
  const asked: string[] = [];
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (url.pathname.startsWith("/api/")) asked.push(url.pathname);
  });
  await page.goto("/");
  await expect(page.getByRole("main")).toBeVisible();
  await page.waitForLoadState("networkidle");
  expect(asked).toContain("/api/battery-plan");
  expect(asked).toContain("/api/plugs");

  asked.length = 0;
  const answer = page.waitForResponse("**/api/dashboard/refresh?*");
  await page.clock.runFor(10_100);
  const first = await (await answer).json();
  expect(Object.keys(first.parts)).toHaveLength(11);
  expect(first.parts.dashboard.data.status).toBeTruthy();
  await page.waitForLoadState("networkidle");
  expect(asked).toEqual(["/api/dashboard/refresh"]);

  // The next one only carries what changed.
  const next = page.waitForResponse("**/api/dashboard/refresh?*");
  await page.clock.runFor(10_100);
  const second = await (await next).json();
  expect(second.parts.strategy).toEqual({ hash: first.parts.strategy.hash });

  const show = (state: string) => page.evaluate((value) => {
    Object.defineProperty(document, "visibilityState", { value, configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
  }, state);
  await show("hidden");
  asked.length = 0;
  await page.clock.runFor(20 * 60_000);
  expect(asked).toEqual([]);
  const back = page.waitForResponse("**/api/dashboard/refresh?*");
  const plugs = page.waitForResponse("**/api/plugs?period=now");
  await show("visible");
  await Promise.all([back, plugs]);
  await page.waitForLoadState("networkidle");
  expect(asked.filter((path) => path === "/api/plugs")).toHaveLength(1);
});
