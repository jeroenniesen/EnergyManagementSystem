import { expect, test } from "./test";

test("Today balances the house and a multi-step plan without losing controls", async ({ page }) => {
  const now = new Date("2026-12-16T19:15:00Z");
  await page.clock.setFixedTime(now);
  await page.emulateMedia({ colorScheme: "dark", reducedMotion: "reduce" });
  const hour = (n: number) => new Date(+now + n * 3600000).toISOString();
  const steps = ["grid_charge", "hold", "discharge"].map((action, i) => ({
    action, start: hour(i + 6), end: hour(i + 7),
  }));
  await page.route("**/api/dashboard", async route => {
    const response = await route.fetch();
    const data = await response.json();
    Object.assign(data.status, {
      battery_power_w: 0, grid_power_w: 2900, solar_power_w: 0, house_load_w: 2900, non_ev_load_w: 2900,
      soc_pct: 5, live_writing: true, battery_reachable: true,
    });
    Object.assign(data.freshness, { battery: "fresh", grid: "fresh", solar: "fresh" });
    await route.fulfill({ response, json: data });
  });
  await page.route("**/api/energy-distribution", route => route.fulfill({ json: {
    battery_to_home: 3.8, solar_to_home: 0.9, grid_to_home: 15.9,
  } }));
  await page.route("**/api/decision", async route => {
    const response = await route.fetch();
    const data = await response.json();
    data.home_state = { headline: "Holding the battery for later", tone: "ok", simulated: false };
    await route.fulfill({ response, json: data });
  });
  await page.route("**/api/battery-plan", async route => {
    const response = await route.fetch();
    const data = await response.json();
    Object.assign(data, { target_deadline: null, target_soc_pct: null, status: "on_track", current_action: "hold", current_soc_pct: 5 });
    data.graph.planned_actions = steps;
    await route.fulfill({ response, json: data });
  });
  await page.route("**/api/energy-story?window=next", async route => {
    const response = await route.fetch();
    const data = await response.json();
    data.recent_review = { matched_solar: { actual_kwh: 0, forecast_kwh: 0, samples: 1 } };
    data.recent = [{ start: hour(-0.25), battery_w: 0, solar_w: 0, soc_pct: 5, load_w: 2900, grid_w: 2900 }];
    data.current_price_eur_per_kwh = 0.34;
    data.slots = Array.from({ length: 36 }, (_, i) => {
      const hourIndex = Math.floor(i / 4) - 6;
      const battery = [-1000, 0, 500][hourIndex] ?? 0;
      const charged = Math.max(0, Math.min(4, i - 24));
      const discharged = Math.max(0, i - 32);
      return {
        start: hour(i / 4), action: steps[hourIndex]?.action ?? "hold",
        battery_w: battery, soc_pct: 5 + charged * 2.5 - discharged * 1.25,
        solar_w: 0, grid_w: 500 - battery, load_w: 500,
        eur_per_kwh: [0.27, 0.27, 0.38][hourIndex] ?? 0.34,
      };
    });
    await route.fulfill({ response, json: data });
  });
  await page.route("**/api/appliance-tip*", route => route.fulfill({ json: { horizon_hours: 24, advice: {
    kind: "shift", start: hour(4), end: hour(6), saving_eur: 0.13, avg_eur_per_kwh: 0.27, assumed_kwh: 2.2,
    uses_solar: false, time_zone: "Europe/Amsterdam",
  }}}));
  await page.route("**/api/finance?period=month&date=*", route => route.fulfill({ json: {
    totals: { saved_eur: 8.03, grid_cost_eur: 40 }, days: [], outlook: { projection_eur: 23, days_used: 14 },
  }}));
  await page.route("**/api/savings", route => route.fulfill({ json: { today_eur: 0.42 } }));
  await page.setViewportSize({ width: 1242, height: 950 });
  await page.goto("/");
  const line = page.getByTestId("day-decisions");
  await expect(line).toContainText("Laden uit het net");
  await expect(page.getByTestId("todays-move")).toBeVisible();
  await expect(page.getByTestId("money-card")).toBeVisible();
  await expect(page.getByTestId("price-now")).toBeVisible();
  await expect(page.getByTestId("energy-destinations")).toBeVisible();
  const stepsList = line.locator(".decision-line > li");
  const more = line.getByRole("button", { name: "Meer uitleg" });
  await expect(stepsList).toHaveCount(4);
  await expect(more).toHaveAttribute("aria-expanded", "false");
  await expect(page.locator(".day-summary")).not.toContainText("dezelfde kwartieren");

  const layout = page.locator(".energy-layout");
  for (const width of [1242, 920, 768, 660, 375, 320]) {
    await page.setViewportSize({ width, height: 950 });
    const bounds = await layout.evaluate(el => {
      const box = (selector: string) => el.querySelector(selector)!.getBoundingClientRect();
      return {
        overflow: el.scrollWidth - el.clientWidth,
        house: box(".energy-hero"), day: box(".energy-brief"), plans: box(".plan-links"),
        price: box(".price-now"), energy: box(".ed"),
      };
    });
    expect(bounds.overflow, "width " + width).toBeLessThanOrEqual(1);
    if (width >= 768) {
      expect(bounds.day.left).toBeGreaterThanOrEqual(bounds.house.right);
      expect(Math.abs(bounds.plans.left - bounds.house.left)).toBeLessThan(2);
      expect(Math.abs(bounds.energy.right - bounds.day.right)).toBeLessThan(2);
    } else {
      expect(bounds.day.top).toBeGreaterThanOrEqual(bounds.house.bottom);
    }
    // The three main parts come first: home and plan, price and day, where the energy goes.
    expect(bounds.price.top).toBeGreaterThanOrEqual(Math.max(bounds.house.bottom, bounds.day.bottom));
    expect(bounds.energy.top).toBeGreaterThanOrEqual(bounds.price.bottom);
    expect(bounds.plans.top).toBeGreaterThanOrEqual(bounds.energy.bottom);
  }

  const home = page.getByTestId("energy-home");
  const charge = line.getByRole("button", { name: /Laden uit het net/ });
  await expect(page.getByTestId("flow-compare")).toBeHidden();
  await expect(line.locator(".time-picks .step-preview")).toHaveCount(4);
  await expect(line.locator(".is-current .step-level")).toHaveText("5%");
  await expect(line.locator(".time-picks li p").first()).toBeHidden();
  const rowTop = () => charge.evaluate(el => el.getBoundingClientRect().top + window.scrollY);
  const liveTop = await rowTop();
  await charge.click();
  await expect(home).toBeInViewport();
  await expect(home).toContainText("Verwacht");
  const comparison = line.getByTestId("flow-compare");
  await expect(page.getByTestId("flow-compare").filter({ visible: true })).toHaveCount(1);
  await expect(comparison.locator("tbody tr").nth(1)).toContainText("Van net 2,9 kW");
  await expect(comparison.locator("tbody tr").nth(1)).toContainText("Van net 1,5 kW");
  await expect(comparison.locator("tbody tr").last()).toContainText("0,34");
  await expect(charge).toHaveAttribute("aria-pressed", "true");
  expect(Math.abs(await rowTop() - liveTop)).toBeLessThan(2);
  await expect(page.getByTestId("flow-battery")).toContainText("Laden");
  await expect(page.getByTestId("flow-grid")).toContainText("1,5 kW");
  await line.getByRole("slider").press("End");
  const discharge = line.getByRole("button", { name: /De batterij gebruiken/ });
  await expect(discharge).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByTestId("flow-battery")).toContainText("500 W");
  await line.getByRole("button", { name: /^Nu/ }).click();
  await expect(home).not.toContainText("Verwacht");
  await expect(page.getByTestId("flow-grid")).toContainText("2,9 kW");

  await more.click();
  await expect(stepsList).toHaveCount(5);
  await expect(line.locator(".is-current p").first()).toBeVisible();
  await expect(stepsList.first()).toContainText("Gemeten");
  await stepsList.first().getByRole("button").click();
  await expect(home).toContainText("Gemeten");
  await home.getByText("Terug naar nu").click();
  await page.setViewportSize({ width: 1242, height: 950 });
  const less = line.getByRole("button", { name: "Minder tonen" });
  await expect(less).toHaveAttribute("aria-expanded", "true");
  await less.click();
  await expect(stepsList).toHaveCount(4);

  const editor = page.locator(".day-heading button[aria-expanded]");
  await editor.click();
  const timeline = page.getByLabel("Besluiten", { exact: true });
  await timeline.uncheck();
  await expect(home.getByRole("slider")).toBeVisible();
  await expect(line).toHaveCount(0);
  await timeline.check();
  await expect(line.getByRole("slider")).toBeVisible();
  await expect(home.getByRole("slider")).toHaveCount(0);
  await page.getByLabel("Dagoverzicht", { exact: true }).uncheck();
  await page.getByLabel("Advies", { exact: true }).uncheck();
  await page.getByLabel("Maandoverzicht", { exact: true }).uncheck();
  await editor.click();
  const house = await layout.locator(".energy-hero").boundingBox();
  const plans = await layout.locator(".plan-links").boundingBox();
  expect(plans!.x).toBeGreaterThan(house!.x + house!.width);
  expect(plans!.y).toBeLessThan(house!.y + house!.height);
});
