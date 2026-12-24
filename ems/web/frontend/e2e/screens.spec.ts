import { expect, test } from "@playwright/test";

test("a screen that cannot be loaded offers a reload instead of a blank app", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("nav-car")).toBeVisible();
  // An upgrade replaced the files while this page was open; the one automatic reload was used.
  await page.evaluate(() => sessionStorage.setItem("ems.reloadedForNewVersion", String(Date.now())));
  await page.route("**/assets/Car-*.js", route => route.fulfill({ status: 404 }));
  await page.getByTestId("nav-car").click();
  const failed = page.getByTestId("screen-failed");
  await expect(failed).toContainText("Dit scherm kon niet worden geladen.");
  await expect(page.getByTestId("nav-dashboard")).toBeVisible();
  await page.unroute("**/assets/Car-*.js");
  await failed.getByRole("button", { name: "Opnieuw laden" }).click();
  await expect(page.getByTestId("car-view")).toBeVisible();
});

test("a page from before an upgrade loads the new version by itself", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("nav-car")).toBeVisible();
  let blocked = 0;
  await page.route("**/assets/Car-*.js", route => blocked++ ? route.continue() : route.fulfill({ status: 404 }));
  await page.getByTestId("nav-car").click();
  await expect(page.getByTestId("car-view")).toBeVisible();
  expect(blocked).toBeGreaterThan(1);
});

test("an outage while opening a screen keeps the app on the page", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("nav-car")).toBeVisible();
  await page.evaluate(() => { (window as { samePage?: boolean }).samePage = true; });
  await page.route("**/assets/Car-*.js", route => route.abort());
  await page.route("**/health/live", route => route.abort());
  await page.getByTestId("nav-car").click();
  await expect(page.getByTestId("screen-failed")).toBeVisible();
  await page.waitForTimeout(500);
  expect(await page.evaluate(() => (window as { samePage?: boolean }).samePage)).toBe(true);
});
