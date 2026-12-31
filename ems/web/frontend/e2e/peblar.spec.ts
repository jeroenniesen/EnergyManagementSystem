import { test, expect } from "./test";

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
  await expect(panel.locator(".trial-total")).toHaveText("Simulatie · € 1,32 lager in het proefplan");
  page.on("request",r=>{if(r.method()!=="GET"&&r.url().includes("/api/car/")) calls.push(r.url())});
  await panel.locator("summary").click();
  await expect(panel).toContainText("10 kWh");
  for (const width of [320,375,768,1280]) {
    await page.setViewportSize({width,height:900});
    expect(await panel.evaluate(n=>n.scrollWidth-n.clientWidth)).toBeLessThanOrEqual(1);
  }
  await panel.locator("select").selectOption({index:2});
  await expect(panel).toContainText("Niet meegeteld");
  await expect(panel.locator(".trial-total")).toHaveCount(0);
  await panel.getByRole("button",{name:"Koppelen"}).click();
  await expect(panel).toContainText("Tibber Data");
  expect(calls).toEqual([]);
});

test("trial preserves the plan across postures, with separate actual ERE and no writes", async ({page})=>{
  const start="2026-12-19T13:00:00Z",departure="2026-12-20T06:00:00Z";
  const windows=[{start,end:"2026-12-19T14:00:00Z",solar:true}];
  const scenarios=[100,0,50,125].map(sun_pct=>({sun_pct,complete:sun_pct!==0,windows,
    generation_kwh:10,home_kwh:2,battery_kwh:1,solar_kwh:5,grid_kwh:4,cost_eur:1.75}));
  const active={start,departure,target:80,soc:40,restored:true,scenarios};
  const session={start,departure,target:80,reached:windows[0].end,measured_eur:4.15,planned_eur:3.55,
    measured_kwh:9,planned_kwh:9,measured_solar:2,planned_solar:5,measured_windows:windows,
    planned_windows:windows,charger_kwh:9,receipt:{state:"matched",joulo_wh:9000,fee:90,cost:300,transactions:2}};
  const parallel={declared:true,tracking:true,meter:true,reader:true,source:"tibber",balancing:true,
    active,sessions:[session]};
  const writes:string[]=[];
  page.on("request",r=>{if(r.method()!=="GET"&&r.url().includes("/api/car/")) writes.push(r.url())});
  await page.route("**/api/car/plan",r=>r.fulfill({json:{enabled:true,needs_anchor:true,parallel,
    tibber_vehicle:{pct:41,reported_at:"2020-01-01T00:00:00Z",status:"current"},
    charging_costs:{status:"online",months:[],access:"unknown"}}}));
  await page.goto("/");
  await page.getByTestId("nav-car").click();
  const panel=page.getByRole("region",{name:"Laadproef"});
  await expect(panel).toContainText("2,10");
  const click=(name:string)=>panel.getByRole("button",{name,exact:true}).click();
  await click("Tijden");
  await expect(panel.locator(".trial-bands i")).toHaveCount(2);
  await click("Proefplan");
  await click("0%");
  await expect(panel).toContainText("Doel niet haalbaar");
  await expect(panel).not.toContainText("Joulo");
  for (const [width,height] of [[320,720],[393,852],[368,742],[742,368],[630,980],[980,630],[884,720],[755,590],[1280,920]]) {
    await page.setViewportSize({width,height});
    await expect(panel).toContainText("Rekenvoorbeeld");
    expect(await panel.evaluate(n=>n.scrollWidth-n.clientWidth)).toBeLessThanOrEqual(1);
  }
  await click("Terug naar het vaste plan");
  await expect(panel).toContainText("1,75");
  await click("Meetgegevens");
  await expect(panel).toContainText("Laatst bekend");
  await expect(panel).toContainText("2 registraties");
  await click("Terugblik");
  await expect(panel).toContainText("0,60");
  expect(writes).toEqual([]);
});
