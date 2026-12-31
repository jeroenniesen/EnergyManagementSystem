import { expect, test } from "./test";
import AxeBuilder from "@axe-core/playwright";

test("the trial changes the drawing, preserves the original graph and sends no commands", async ({page})=>{
  const writes:string[]=[];
  page.on("request",r=>{
    if(r.method()!=="GET"&&/\/api\/(car|override|control|settings)/.test(r.url()))writes.push(r.url());
  });
  const first={at:"2027-07-05T09:00:00Z",date:"2027-07-05",day:"ma 5",time:"11:00",
    title:"Zon voor je thuisbatterij",why:"Je thuisbatterij is het eerst aan de beurt.",
    end:"ma 5 · 12:00",action:"home_solar",house_w:600,solar_w:2100,battery_w:1500,car_w:0,
    home_pct:20,home_end:35,car_pct:53,car_end:53,price:0.25};
  const second={...first,at:"2027-07-05T10:00:00Z",time:"12:00",title:"Auto op zon",action:"car_solar",
    why:"Het overschot gaat naar je auto.",home_pct:35,car_w:1500,battery_w:0,car_end:58};
  const tomorrow={...second,at:"2027-07-06T10:00:00Z",date:"2027-07-06",day:"di 6",time:"12:00"};
  const base={mode:"economic",title:"Slim combineren",cost:0.24,low_cost:0.43,solar_kwh:3,
    outlook:{title:"Ook bij minder zon haalbaar",note:"Uiterste start bij minder zon · di 6 · 13:15",
      assumptions:"Aannames · 1,5 kW",source:"Lage zonverwachting",
      days:{"2027-07-05":{solar:1.5,grid:0,cost:0.09},"2027-07-06":{solar:1.5,grid:0.5,cost:0.15}}},
    message:"Sluit je auto aan.",detail:"Klaar om 14:15",events:[first,second,tomorrow]};
  const household={replay:{title:"Hoe verhouden de plannen zich?",lines:[
      "Proefberekening zonder aansturing · 11:00","Laadstarts · 3 → 2",
      "Alleen het totaal is bekend. De belasting per fase is onzeker."]},
    as_of:new Date().toISOString(),target:63,due:"di 6 · 14:15",home_target:35,battery_due:"ma 5 · 12:00",
    plans:[base,{...base,mode:"immediate",title:"Zo snel mogelijk",cost:1.55,events:[second,tomorrow]}]};
  await page.route("**/api/battery-day?**",route=>route.fulfill({json:{
    date:"2027-07-05",duration:1440,now:660,events:[],household,
    points:[{minute:660,time:"11:00",kind:"actual",soc:20,price:0.25}],
  }}));
  await page.goto("/");
  await page.getByTestId("nav-day").click();
  const tabs=page.getByTestId("personal-day").locator(".bd-pages button");
  await expect(tabs).toHaveCount(2);
  await tabs.nth(1).click();
  await page.getByTestId("personal-day").locator(".bd-plan").click();
  const trial=page.getByTestId("household-plan");
  await expect(trial.locator(".flow-car b")).toHaveText("0 W");
  await trial.locator(".hp-step").nth(1).click();
  await expect(trial.locator(".flow-car b")).toHaveText("1,5 kW");
  await expect(trial.locator(".flow-battery b")).toHaveText("0 W");
  await trial.locator(".hp-days button").last().click();
  await expect(trial.locator(".hp-days button").last()).toHaveAttribute("aria-pressed","true");
  await expect(trial.locator(".hp-energy")).toContainText("0,5 kWh");
  await trial.getByTestId("parallel-replay").locator("summary").click();
  await expect(trial.getByTestId("parallel-replay")).toContainText("Laadstarts · 3 → 2");
  await trial.getByRole("button",{name:"Waarom?"}).click();
  await expect(trial.locator(".hp-info").filter({hasText:"13:15"})).toContainText("13:15");
  await trial.getByRole("button",{name:"Vergelijk"}).click();
  await trial.getByRole("button",{name:/Zo snel mogelijk/}).click();
  await expect(trial.locator(".hp-house")).toContainText("Zo snel mogelijk");
  await expect(trial.locator(".hp-days button").last()).toHaveAttribute("aria-pressed","true");
  for (const width of [320,390,635,720,950,1440]){
    await page.setViewportSize({width,height:900});
    expect(await trial.evaluate(el=>el.scrollWidth<=el.clientWidth+1)).toBe(true);
    if(process.env.EMS_SCREENSHOTS) await trial.screenshot({path:process.env.EMS_SCREENSHOTS+"/trial-"+width+".png"});
  }
  expect((await new AxeBuilder({page}).include(".hp").analyze()).violations).toEqual([]);
  await page.getByTestId("personal-day").getByRole("button",{name:"Gisteren"}).click();
  await expect(trial).toHaveCount(0);
  await expect(tabs).toHaveCount(2);
  await page.getByTestId("personal-day").locator(".bd-plan").click();
  await expect(trial).toBeVisible();
  expect(writes).toEqual([]);
});
