import { expect, test } from "./test";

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
  const editor = day.locator(".day-heading button[aria-expanded]");
  await editor.click();
  await day.getByLabel("Dagoverzicht", { exact: true }).uncheck();
  const advice = day.locator(".day-editor > div").filter({hasText:"Advies"});
  await advice.locator("button").first().click();
  await advice.locator("button").first().click();
  await editor.click();
  await page.reload();
  await expect(cards.first()).toHaveAttribute("data-day", "advice");
  await expect(cards).toHaveCount(3);
  expect(reads).toBe(0);
  const decisions = day.getByTestId("day-decisions");
  await expect(decisions.locator(".decision-line .is-current")).toBeVisible();
  const earlier = decisions.getByRole("button", { name: "Eerdere keuzes" });
  await earlier.click();
  await decisions.locator(".day-detail summary").first().click();
  await expect(day.getByText("Reserve 15%")).toBeVisible();
  await expect(day.getByText(/1[,.]32/)).toBeVisible();
  await decisions.locator(".day-detail summary").last().click();
  await expect(day.getByText(/Automati.* → /)).toBeVisible();
  expect(reads).toBe(1);
  await decisions.getByRole("button", {name:"Geschiedenis sluiten"}).click();
  await expect(day.getByText("Reserve 15%")).toHaveCount(0);
  await editor.click();
  await expect(day.getByRole("button", { name: /Uiterlijk van mijn huis/ })).toBeVisible();
  await day.getByRole("button", { name: "Herstel standaard", exact: true }).click();
  await expect(cards.first()).toHaveAttribute("data-day","decisions");
  await expect(cards).toHaveCount(4);
  expect(await day.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
});


test("charge graph and timeline distinguish planned and requested times", async ({ page }) => {
  const ms = Date.now();
  const stamp = (minutes: number) => new Date(ms + minutes * 60000).toISOString();
  const goal = {
    target_soc_pct: 50, state: "planned", charge_start: stamp(30),
    ready_at: stamp(85), deadline: stamp(105),
    points: [[0, 20], [30, 20], [45, 28], [60, 36], [75, 44], [85, 50], [105, 50]]
      .map(([offset, soc_pct]) => ({ts:stamp(offset), soc_pct})),
  };
  await page.route("**/api/override/must-charge", route => route.fulfill({ json: {
    active: true, scheduled: true, target_soc: 50, deadline: goal.deadline
  } }));
  await page.route("**/api/battery-plan", async route => {
    const response = await route.fetch();
    const plan = await response.json();
    plan.status = "on_track";
    plan.current_action = "self_consume";
    plan.current_reason = "no-trade: spread below break-even (€0.33/kWh)";
    plan.graph.charge_goal = goal;
    await route.fulfill({ response, json: plan });
  });
  await page.route("**/api/energy-story?window=next", async route => {
    const response = await route.fetch();
    const data = await response.json();
    // Only the start has a matching forecast. Do not invent a reading for the deadline.
    data.slots = [{ start: goal.charge_start, action: "grid_charge", battery_w: -2000,
      load_w: 400, solar_w: 0, grid_w: 2400, soc_pct: 23, eur_per_kwh: 0.15 }];
    await route.fulfill({ response, json: data });
  });
  await page.goto("/");
  const line = page.getByTestId("day-decisions");
  await expect(line).toContainText("Gepland laden");
  await expect(line).toContainText("Jouw laaddoel · 50%");
  await expect(line).toContainText("Verwacht rond");
  await line.getByRole("button", { name: /Gepland laden/ }).click();
  await expect(page.getByTestId("flow-battery")).toContainText("2,0 kW");
  await expect(page.getByTestId("energy-home")).toContainText("Batterij 20%");
  await expect(line.getByRole("button", { name: /Jouw laaddoel/ })).toHaveCount(0);
  await expect(line).not.toContainText("break-even");
  await expect(page.getByTestId("charge-goal-marks")).toHaveCount(2);
  await expect(page.getByTestId("plan-story-target-label")).toHaveCount(0);
  for (const width of [320, 920, 1440]) {
    await page.setViewportSize({width, height: 900});
    expect(await line.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
  }
});


test("zero battery power and a small price spread explain the idle state in plain language", async ({ page }) => {
  await page.route("**/api/dashboard", async route => {
    const response = await route.fetch();
    const data = await response.json();
    Object.assign(data.status, {
      battery_power_w: 0, grid_power_w: 589, solar_power_w: 169,
      house_load_w: 758, soc_pct: 5, live_writing: true, battery_reachable: true,
    });
    Object.assign(data.freshness, { battery: "fresh", grid: "fresh", solar: "fresh" });
    await route.fulfill({ response, json: data });
  });
  await page.route("**/api/decision", async route => {
    const response = await route.fetch();
    const data = await response.json();
    data.home_state = {headline: "All good — the battery is running the house", tone:"ok", simulated:false};
    await route.fulfill({ response, json: data });
  });
  await page.route("**/api/battery-plan", async route => {
    const response = await route.fetch();
    const data = await response.json();
    Object.assign(data, {
      status: "on_track", current_action: "self_consume", current_soc_pct: 5, reserve_soc_pct: 5,
      current_reason: "no-trade: spread below break-even (€0.33/kWh)",
    });
    await route.fulfill({ response, json: data });
  });
  await page.goto("/");
  await expect(page.getByTestId("hero-verdict")).toHaveText("De batterij is in rust");
  const live = page.getByTestId("day-decisions").locator(".is-current");
  await expect(live).toContainText("De batterij is in rust");
  await expect(live).toContainText("Stroom inkopen voor later levert nu te weinig op");
  await expect(live).toContainText("Zon 169 W · Uit het net 589 W");
  await expect(live).not.toContainText("no-trade");
});


test("day separates extra cost from a plan estimate and preserves unknown data", async ({page}) => {
  await page.route("**/api/finance?period=day&**", route =>
    route.fulfill({ json: { totals: { saved_eur: -1.90 } } }));
  await page.goto("/");
  const summary=page.locator(".day-summary");
  await expect(summary.locator(".day-values").first()).toContainText("Extra kosten tot nu toe");
  await expect(summary.locator(".day-values strong").first()).toHaveText(/€\s*1,90/);
  await expect(summary).toContainText("Geschat prijsvoordeel");
  await summary.locator(".day-money summary").click();
  await expect(summary.getByText(/hetzelfde huis zonder batterij/)).toBeVisible();
  await page.getByTestId("nav-day").click();
  const day=page.getByTestId("personal-day");
  await page.route("**/api/battery-day?**", route => route.fulfill({json:{
    date:"2026-12-19",duration:1440,now:660,events:[],points:[
      {minute:660,time:"11:00",kind:"actual",soc:79.99,price:0.25}],
  }}));
  await day.getByRole("button",{name:"Energieplan"}).click();
  await day.getByRole("button",{name:"Vernieuwen"}).click();
  await expect(day.getByText("Nog geen actueel energieplan")).toBeVisible();
  await day.getByRole("button",{name:"Opnieuw proberen"}).click();
  await expect(day.getByRole("button",{name:"Energieplan"})).toHaveAttribute("aria-pressed","true");
  await day.getByRole("button",{name:"Vandaag",exact:true}).click();
  await expect(day.locator(".bd-soc")).toHaveText("79,9%");
});
