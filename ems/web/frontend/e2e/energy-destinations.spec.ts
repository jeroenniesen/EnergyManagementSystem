import AxeBuilder from "@axe-core/playwright";
import type { Page } from "@playwright/test";
import { expect, test } from "./test";

const flows = {
  has_data: true, period: "day", unit: "kWh",
  solar_to_home: 3.6, solar_to_car: 0.6, solar_to_battery: 4.8, solar_to_grid: 2.2,
  battery_to_home: 4.6, battery_to_car: 0, battery_to_grid: 0,
  grid_to_home: 2.2, grid_to_car: 6.9, grid_to_battery: 0.3,
};
const now = {
  has_data: true, period: "now", unit: "W", solar_to_home: 300, battery_to_home: 1850, grid_to_home: 150,
};
const plug = (name: string, value: number | null, more = {}) => ({
  id: name, name, kind: "other", room: "", parent: "", purpose: "appliance", switching: false, platform: "shelly",
  value, watts: 50, cost: 0.58, estimated: false, partial: false, offline: false, series: [], ...more,
});

async function mock(page: Page, devices: unknown[], editable = true) {
  const asked: string[] = [];
  await page.route("**/api/energy-distribution*", (route) => {
    const url = new URL(route.request().url());
    asked.push(url.search);
    const period = url.searchParams.get("period");
    return route.fulfill({ json: period === "now" ? now : { ...flows, period: period ?? "day" } });
  });
  await page.route("**/api/plugs?*", (route) => {
    const live = route.request().url().includes("period=now");
    return route.fulfill({ json: {
      editable, others: [], house: null, other: null, conflict: false, parents: [], kinds: [],
      devices: live ? [plug("Wasdroger", 1450), plug("Lamp", null, { offline: true })] : devices,
    } });
  });
  return asked;
}

for (const [width, scheme] of [[1280, "light"], [1280, "dark"], [390, "light"], [390, "dark"]] as const) {
  test(`where the energy goes is readable at ${width} in ${scheme}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.emulateMedia({ colorScheme: scheme });
    const asked = await mock(page, [plug("Wasdroger", 2.1), plug("Thuiskantoor op zolder met een lange naam", 0.7)]);
    await page.goto("/");
    const block = page.getByTestId("energy-destinations");
    await expect(block.getByTestId("destinations-summary")).toContainText("17,9 kWh");
    await expect(block.getByTestId("destinations-diagram")).toHaveCount(width > 800 ? 1 : 0);
    await block.getByRole("button", { name: /^Wasdroger/ }).click();
    await expect(block.getByTestId("destination-detail")).toContainText("20% van het verbruik in huis");
    await expect(block).toContainText("Samen zijn ze 27%");
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
    const found = await new AxeBuilder({ page }).include('[data-testid="energy-destinations"]')
      .withTags(["wcag2a", "wcag2aa", "wcag21aa"]).analyze();
    expect(found.violations).toEqual([]);

    await block.getByRole("button", { name: "Nu", exact: true }).click();
    await expect(block.getByTestId("destinations-summary")).toContainText("2,3 kW");
    await expect(block).toContainText("Geen meting van: Lamp.");
    expect(asked).toContain("?period=now");
  });
}

test("the car and battery lead to their own plans", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await mock(page, []);
  await page.goto("/");
  const block = page.getByTestId("energy-destinations");
  await expect(block).toContainText("Met een slimme stekker zie je hier wat één apparaat gebruikt.");
  await block.getByRole("button", { name: /^Batterij laden/ }).click();
  await block.getByRole("button", { name: "Bekijk batterijplan" }).click();
  await expect(page.getByTestId("battery-plan-section")).toBeFocused();
  await block.getByRole("button", { name: /^Auto/ }).click();
  await block.getByRole("button", { name: "Bekijk laadplan" }).click();
  await expect(page).toHaveURL(/#car/);
});

test("adding a plug is offered only where it can be done", async ({ page }) => {
  await mock(page, [plug("Wasdroger", 2.1)], false);
  await page.goto("/");
  const block = page.getByTestId("energy-destinations");
  await expect(block).toContainText("1 apparaat heeft een eigen meting");
  await expect(block.getByRole("button", { name: "Stekker toevoegen" })).toHaveCount(0);
});
