import { test, expect } from "@playwright/test";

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
