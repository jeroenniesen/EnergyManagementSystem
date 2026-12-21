import { test, expect } from "@playwright/test";

test("Peblar shows only fresh measurements and keeps the two session meters separate", async ({ page }) => {
  const now = new Date();
  await page.clock.install({ time:now });
  const charger = {
    state:"charging", observed_at:new Date(+now - 120000).toISOString(), age_s:5, power_w:5320, limit_ma:8000, capacity_w:5520,
    home_limit:"confirmed", session_wh:2137, recent:[{ end:now.toISOString(), peblar_wh:16500, homewizard_wh:16450 }],
  };
  await page.route("**/api/car/plan", r => r.fulfill({ json:{enabled:true,needs_anchor:true,charger} }));
  await page.goto("/");
  await page.getByTestId("nav-car").click();
  const panel = page.getByTestId("charger");
  await expect(panel).toContainText("De auto laadt op");
  await expect(panel).toContainText("5,32 kW");
  await expect(panel).toContainText("ruimte voor het stroomverbruik");
  await expect(panel).toContainText("2,14 kWh");
  await expect(panel).toContainText("5,52 kW");
  await expect(panel).toContainText("accustand");
  await panel.locator("summary").click();
  await expect(panel.locator("table")).toContainText("16,45 kWh");
  await expect(panel.locator("table")).toContainText("16,5 kWh");
  for (const width of [320,375,768,1280]) {
    await page.setViewportSize({width,height:900});
    expect(await panel.evaluate(n=>n.scrollWidth-n.clientWidth)).toBeLessThanOrEqual(1);
  }
  charger.age_s = 105;
  await page.clock.fastForward(100000);
  await expect(panel).toContainText("Geen actuele meting");
  await expect(panel).not.toContainText("5,32 kW");
  await expect(panel).not.toContainText("ruimte voor het stroomverbruik");
  await expect(panel.locator("button,input")).toHaveCount(0);
});

test("Car uses the configured charger label and normalized session energy", async ({page}) => {
  const charger = {
    label:"Example meter", state:"connected", age_s:2, power_w:0,
    recent:[{end:new Date().toISOString(), charger_wh:5700, homewizard_wh:null}],
  };
  await page.route("**/api/car/plan", r => r.fulfill({ json:{enabled:false, charger} }));
  await page.goto("/");
  await page.getByTestId("nav-car").click();
  const panel = page.getByTestId("charger");
  await expect(panel).toContainText("Example meter");
  await panel.locator("summary").click();
  await expect(panel).toContainText("5,7 kWh");
  await expect(panel).not.toContainText("Peblar");
});

test("comparison selects a departure without issuing commands", async ({ page }) => {
  const calls:string[] = [];
  const session = {departure:"2026-12-19T13:00:00Z",target:80,reason:null,measured_eur:4.86,
    planned_eur:3.54,measured_kwh:20,planned_kwh:20,measured_solar:4,planned_solar:10};
  const parallel = {declared:true,tracking:false,meter:true,reader:true,source:"tibber",balancing:true,
    sessions:[session,{...session,departure:"2026-12-18T13:00:00Z",reason:"gap"}]};
  await page.route("**/api/car/plan",r=>r.fulfill({json:{enabled:true,needs_anchor:true,parallel,
    charger:{state:"charging",observed_at:new Date().toISOString(),age_s:1,currents_ma:[8100,8200,8000],recent:[]}}}));
  await page.goto("/");
  await page.getByTestId("nav-car").click();
  const panel = page.locator(".ev-trial");
  await expect(panel).toContainText("lager met EMS");
  page.on("request",r=>{if(r.method()!=="GET"&&r.url().includes("/api/car/")) calls.push(r.url())});
  await panel.locator("summary").click();
  await expect(panel).toContainText("10 kWh");
  for (const width of [320,375,768,1280]) {
    await page.setViewportSize({width,height:900});
    expect(await panel.evaluate(n=>n.scrollWidth-n.clientWidth)).toBeLessThanOrEqual(1);
  }
  await panel.locator("select").selectOption({index:2});
  await expect(panel).toContainText("Niet meegeteld");
  await expect(panel).not.toContainText("lager met EMS");
  await panel.getByRole("button",{name:"Koppelen"}).click();
  await expect(panel).toContainText("Tibber Data");
  expect(calls).toEqual([]);
});
