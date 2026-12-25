import { expect, test } from "./test";

const amounts = (kwh: number, eur: number) => ({
  grid_import_kwh: kwh, grid_export_kwh: 0, grid_cost_eur: eur, saved_eur: 0.5,
});

test("Manage > System compares the meter readings and counts caught errors", async ({ page }) => {
  await page.route("**/api/diagnostics/meter-check", (route) => route.fulfill({ json: {
    active: false,
    ready: false,
    days: [
      { day: "2026-12-22", ok: true, samples: amounts(9.6, 2.4), meter: amounts(10.5, 2.63) },
      { day: "2026-12-23", ok: false, samples: amounts(8, 2), meter: amounts(8, 2) },
    ],
  } }));
  await page.route("**/api/diagnostics", async (route) => {
    const body = await (await route.fetch()).json();
    await route.fulfill({ json: { ...body, caught_errors: {
      since: "2026-12-24T08:00:00Z", total: 12,
      parts: [{ part: "ems.sources.tibber", count: 12, last_type: "TimeoutError", last_at: "2026-12-24T09:30:00Z" }],
    } } });
  });
  await page.goto("/#manage/system");
  const check = page.getByTestId("meter-check");
  await expect(check).toContainText("kloppen op 1 van de 7 dagen");
  await check.getByText("Vergelijk per dag").click();
  await expect(check.getByRole("row").nth(1)).toContainText("10,5 kWh");
  const errors = page.getByTestId("caught-errors");
  await expect(errors).toContainText("ems.sources.tibber");
  await expect(errors).toContainText("12 × · laatst TimeoutError, 10:30");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});
