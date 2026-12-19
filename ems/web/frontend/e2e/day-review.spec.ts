import { test, expect } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

test("yesterday compares the original plan with readings without hiding the timeline",async({page})=>{
  const review = {
    summary:"€ 0,48 goedkoper dan in de automatische stand",
    note:"Schatting op basis van metingen en een simulatie, inclusief batterijslijtage.",
    coverage:"92 van 96 kwartieren vergeleken",
    details:[
      {kind:"home",title:"Verbruik thuis",value:"8,40 kWh gemeten · 9,10 verwacht",text:"Apart gemeten autoladen telt niet mee."},
      {kind:"solar",title:"Zonnestroom",value:"12,70 kWh gemeten · 11,90 verwacht",text:"Alleen vergelijkbare kwartieren."},
      {kind:"peak",title:"Grootste verschil",text:"Rond 18:15 gebruikte je thuis gemiddeld 470 W meer dan verwacht."},
      {kind:"profile",title:"Je persoonlijke profiel zat dichterbij",text:"Gemiddelde afwijking over dezelfde 92 kwartieren. Persoonlijk 90 W, standaard 140 W. Het profiel stuurt niets aan."}
    ],
  };
  await page.route("**/api/battery-day?**",route=>route.fulfill({json:{
    date:"2026-12-18",duration:1440,now:null,events:[],review,
    points:[{minute:660,time:"11:00",kind:"actual",soc:20,price:0.25}],
  }}));
  await page.goto("/");
  await page.getByTestId("nav-day").click();
  const day=page.getByTestId("personal-day"),card=day.getByTestId("day-review");
  await expect(card).toHaveCount(0);
  await day.getByRole("button",{name:"Gisteren"}).click();
  await expect(card).toContainText("92 van 96");
  await card.locator("summary").focus();
  await page.keyboard.press("Enter");
  await expect(card.getByText("Je persoonlijke profiel zat dichterbij")).toBeVisible();
  for(const width of [320,390,635,720,950,1440]){
    await page.setViewportSize({width,height:900});
    expect(await card.evaluate(node=>node.scrollWidth<=node.clientWidth+1)).toBe(true);
    if(process.env.EMS_SCREENSHOTS)await card.screenshot({path:process.env.EMS_SCREENSHOTS+"/review-"+width+".png"});
  }
  expect((await new AxeBuilder({page}).include(".day-review").analyze()).violations).toEqual([]);
  await day.getByRole("button",{name:"Vandaag"}).click();
  await expect(card).toHaveCount(0);
});
