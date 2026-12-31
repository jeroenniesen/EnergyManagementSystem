import { expect, test } from "./test";

test("the trial explains an immediate start and separates departures from readings", async ({ page }) => {
  const writes:string[] = [];
  page.on("request",r=>{
    if (/\/api\/(car|peblar|settings|house|override)/.test(r.url()) && r.method()!=="GET") writes.push(r.url());
  });
  await page.route("**/api/car/plan",async route=>{
    const response=await route.fetch();
    const data=await response.json();
    data.parallel={declared:true,tracking:false,source:"tibber",sessions:[],meter:true,reader:true,
      capture:{code:"started",summary:{nl:"Laden begon zonder proefplan",en:"Already charging"},
        guide:{nl:"Laat Tibber gewoon doorladen.",en:"Leave Tibber in control."}},
      profile:{days:28,minimum:5,review_minimum:10,samples:1,departures:3,comparable:2,sessions:7,
        session_kwh:42,efficiency_pct:92,active_w:7100,low_w:7100,high_w:7100,learned:false,review:false}};
    await route.fulfill({response,json:data});
  });
  await page.goto("/");
  await page.getByTestId("nav-car").click();
  const banner=page.locator(".ic-capture");
  await expect(banner).toContainText("Laden begon zonder proefplan");
  await expect(banner).toContainText("2/10");
  for (const width of [320,390,678,852,1280]) {
    await page.setViewportSize({width,height:820});
    expect(await banner.evaluate(el=>el.scrollWidth-el.clientWidth)).toBeLessThanOrEqual(1);
  }
  await banner.getByRole("button",{name:"Installatiecheck"}).click();
  await expect(page.getByRole("dialog",{name:"Installatiecheck"})).toBeVisible();
  await page.keyboard.press("Escape");
  await page.getByRole("button",{name:"Bekijk meetgegevens"}).first().click();
  await expect(page.locator(".ev-trial")).toContainText("Profielmetingen · 1/5");
  expect(writes).toEqual([]);
});

test("completed charging without a recorded departure does not imply zero savings", async ({ page }) => {
  await page.route("**/api/car/plan",async route=>{
    const response=await route.fetch();
    const data=await response.json();
    data.parallel={declared:true,tracking:false,source:"tibber",sessions:[],meter:true,reader:true,
      capture:{code:"plug",summary:{nl:"Wachten op aansluiten",en:"Waiting for plug-in"},
        guide:{nl:"Tibber regelt het laden.",en:"Tibber controls charging."}},
      profile:{days:28,minimum:5,review_minimum:10,samples:0,departures:0,comparable:0,sessions:7,
        session_kwh:42,scope_known:true,learned:false,review:false}};
    await route.fulfill({response,json:data});
  });
  await page.goto("/");
  await page.getByTestId("nav-car").click();
  await page.getByRole("button",{name:"Meetgegevens",exact:true}).first().click();
  const panel=page.locator(".ev-trial");
  await expect(panel).toContainText("7 afgeronde laadbeurten");
  await expect(panel).toContainText("Nog geen vertrek met een vooraf vastgelegd plan");
  await expect(panel).toContainText("0/10");
  await expect(panel).toContainText("0/5");
  await expect(panel).not.toContainText("Gelijke kosten");
});

test("the car history and week agree when the last reading is below an earlier high", async ({page})=>{
  const departure="2026-03-29T05:00:00Z";
  const trip={matched:true,age_days:1,departure,target:80,start_pct:50,
    reached:"2026-03-29T04:20:00Z",level_at:"2026-03-29T04:58:00Z",level_pct:79,
    departure_status:"below",reason:"goal"};
  await page.route("**/api/car/plan*",async route=>{
    const response=await route.fetch();
    const data=await response.json();
    data.enabled=true;
    data.time_zone="Europe/Amsterdam";
    data.parallel={declared:true,tracking:false,source:"tibber",sessions:[trip],meter:true,reader:true,
      profile:{days:28,minimum:5,review_minimum:10,samples:0,departures:1,comparable:0,sessions:1,
        session_kwh:21,scope_known:true,learned:false,review:false}};
    await route.fulfill({response,json:data});
  });
  await page.route("**/api/finance?period=week&rolling=true*",r=>r.fulfill({
    json:{week_check:{slots:615,matched:610,share:66,tip:"solar",solar:18,expected_solar:21,home:40,expected_home:39,
      solar_error:110,home_error:112,battery_error:4,battery_samples:592},days:[{day:"2026-03-29",has_data:true,saved_eur:0.14,grid_cost_eur:2.1}]}
  }));
  await page.goto("/#car");
  await page.locator(".ev-trial select[aria-label='Vertrek']").selectOption(departure);
  const history=page.locator(".trial-result");
  await expect(history).toContainText("Laatste meting onder doel");
  await expect(history).toContainText("Eerst bevestigd");
  await history.getByRole("button",{name:/Bekijk in de week/}).click();
  const week=page.getByRole("dialog",{name:"Week tot vertrek"});
  await expect(week).toContainText("0/1 zichtbare vertrekken op tijd bevestigd");
  await expect(week).toContainText("Laatste meting onder doel");
  await expect(week).toContainText("Geen kostenvergelijking");
  await expect(week).not.toContainText("goedkoper");
  await week.getByText("Verwacht en gemeten").click();
  await expect(week.locator(".week-check")).toContainText("4 procentpunt");
  for (const width of [320,390,678,852,1280]) {
    await page.setViewportSize({width,height:820});
    if (process.env.EMS_SCREENSHOTS) await week.screenshot({path:process.env.EMS_SCREENSHOTS+"/week-"+width+".png"});
    expect(await week.locator(".week-check").evaluate(el=>el.scrollWidth-el.clientWidth)).toBeLessThanOrEqual(1);
  }
});

test("the 28-day card drills down and sends just one read per ZIP request", async ({ page }) => {
  let downloads = 0;
  await page.route("**/api/car/plan",async route=>{
    const response=await route.fetch();
    const data=await response.json();
    data.parallel={declared:true,tracking:false,source:"tibber",sessions:[],meter:true,reader:true,
      diagnosis:"meters",export_available:true,
      profile:{days:28,minimum:5,review_minimum:10,samples:4,departures:8,comparable:6,sessions:9,
        session_kwh:82,scope_known:true,learned:false,review:false,
        evaluation:{confirmed:6,below:1,unknown:1,compared:6,cheaper:4,dearer:2,
          measured_cents:3168,planned_cents:2826,excluded:{goal:2},
          candidate:{count:2,measured:875,initial:930,trial:945,cheaper:0,dearer:2,
            solar_wh:1300,measured_solar_wh:900,excluded:{missing:3,energy:1}},
          rolling:{count:3,measured:1580,initial:1160,revised:1267,excluded:{limit:1}}}}};
    await route.fulfill({response,json:data});
  });
  await page.route("**/api/car/trial-export",async route=>{
    expect(route.request().method()).toBe("GET");
    downloads++;
    if (downloads===1) return route.fulfill({status:403});
    await route.fulfill({contentType:"application/zip",body:Buffer.from([80,75,3,4])});
  });
  await page.goto("/");
  await page.getByTestId("nav-car").click();
  await page.getByRole("button",{name:"Terugblik",exact:true}).first().click();
  const card=page.getByRole("region",{name:"Hoe slim laden we?"});
  await expect(card).toContainText("3,42");
  await expect(card).toContainText("Controleer of de autometer");
  if (process.env.EMS_SCREENSHOTS) await card.screenshot({path:process.env.EMS_SCREENSHOTS+"/smart.png"});
  for (const width of [320,390,678,852,1280]) {
    await page.setViewportSize({width,height:820});
    expect(await card.evaluate(el=>el.scrollWidth-el.clientWidth)).toBeLessThanOrEqual(1);
  }
  await card.getByText("Vergelijk de kosten",{exact:false}).click();
  await expect(card).toContainText("31,68");
  await card.getByText("Nieuwe laadplanning",{exact:false}).click();
  await expect(card).toContainText("9,45");
  await expect(card).toContainText("0,9 → 1,3 kWh");
  await expect(card).toContainText("2× duurder");
  await expect(card).toContainText("3 × Geen nieuwe simulatie");
  await expect(card).toContainText("3 vertrekken met beide plannen");
  await expect(card).toContainText("12,67");
  await expect(card).toContainText("Bijsturing uitgesloten · 1 ×");
  for (const width of [320,390,678,852,1280]) {
    await page.setViewportSize({width,height:820});
    expect(await card.evaluate(el=>el.scrollWidth-el.clientWidth)).toBeLessThanOrEqual(1);
  }
  await card.getByText("Welke ritten",{exact:false}).click();
  await expect(card).toContainText("Meting onder doel");
  await card.getByText("Exporteer",{exact:false}).click();
  expect(downloads).toBe(0);
  await card.getByText("Download ZIP").click();
  await expect(card).toContainText("Download mislukt");
  const download=page.waitForEvent("download");
  await card.getByText("Download ZIP").click();
  expect((await download).suggestedFilename()).toBe("EMS-laadproef.zip");
  expect(downloads).toBe(2);
});
