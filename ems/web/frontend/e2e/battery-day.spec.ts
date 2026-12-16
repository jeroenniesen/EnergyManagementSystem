import { expect, test } from "@playwright/test";

test("the day opens on demand, links decisions to the chart, and returns to now", async ({page})=>{
  let reads=0;
  await page.route("**/api/battery-day?**",route=>{
    reads++;
    const yesterday = new URL(route.request().url()).searchParams.get("day")==="yesterday";
    const choices=yesterday
      ? [[270,"outcome","Doel gemist",44,"Prijsgrens"]]
      : [[615,"decision","Minder zon verwacht",5,"Vergelijking"],
         [765,"planned","Goedkoop bijladen",27,"18 cent"],
         [945,"goal","Jouw laaddoel",83,"15 minuten"]];
    const time=(m:number)=>String(Math.floor(m/60)).padStart(2,"0")+":"+String(m%60).padStart(2,"0");
    const events=choices.map(([minute,kind,title,measured,detail])=>({
      minute,kind,title,measured,detail,icon:"goal",why:"Uitleg",time:time(+minute),
      target:yesterday?50:null,
    }));
    return route.fulfill({ json:{
      date:yesterday?"2026-12-15":"2026-12-16",duration:1440,now:yesterday?null:615,
      goal:null, events,
      points:Array.from({length:96},(_,i)=>({
        minute:i*15,time:time(i*15),kind:yesterday||i*15<=615?"actual":"planned",
        soc:events.find(e=>e.minute===i*15)?.measured??null, price:i<10?-0.02:0.18,
      })),
    }});
  });
  await page.goto("/");
  const open=page.getByRole("button",{name:/Bekijk dagverloop/});
  await expect(open).toBeVisible();
  expect(reads).toBe(0);
  await open.click();
  const day=page.getByTestId("battery-day");
  const slider=day.getByRole("slider");
  await expect(slider).toHaveValue("615");
  await day.getByRole("button",{name:/Goedkoop bijladen/}).click();
  await expect(slider).toHaveValue("765");
  await slider.press("ArrowRight");
  await expect(slider).toHaveValue("780");
  await day.getByRole("button",{name:"Gisteren"}).click();
  await expect(slider).toHaveValue("270");
  await expect(day.locator(".bd-reading")).toContainText("Doel gemist");
  await day.locator("summary").click();
  await expect(day.locator(".bd-reading")).toContainText("Prijsgrens");
  await day.getByRole("button",{name:"Nu",exact:true}).click();
  await expect(slider).toHaveValue("615");
  for (const width of [320,390,780,1440]) {
    await page.setViewportSize({width,height:840});
    expect(await day.evaluate(el=>el.scrollWidth<=el.clientWidth+1)).toBe(true);
  }
  await page.keyboard.press("Escape");
  await expect(day).toHaveCount(0);
});

test("older EMS hosts leave the original timeline usable", async ({page})=>{
  await page.route("**/api/battery-day?**",r=>r.fulfill({status:404}));
  await page.goto("/");
  await page.getByRole("button",{name:/Bekijk dagverloop/}).click();
  const dialog=page.getByTestId("battery-day");
  await expect(dialog.getByRole("alert")).toBeVisible();
  await dialog.getByRole("button",{name:"Sluiten"}).click();
  await expect(page.getByTestId("day-decisions")).toBeVisible();
});

test("the day dialog renders the EMS response for both calendar days", async ({page})=>{
  await page.goto("/");
  const dialog=page.getByTestId("battery-day");
  await page.getByRole("button",{name:/Bekijk dagverloop/}).click();
  const slider=dialog.getByRole("slider");
  await expect(slider).toBeVisible();
  await expect(slider).toHaveAttribute("aria-valuetext", /\d\d:\d\d/);
  await dialog.getByRole("button",{name:"Gisteren"}).click();
  await expect(dialog.getByRole("button",{name:"Nu",exact:true})).toBeVisible();
  await expect(slider).toHaveAttribute("aria-valuetext", /\d\d:\d\d/);
  await dialog.getByRole("button",{name:"Sluiten"}).click();
  await expect(dialog).toHaveCount(0);
});
