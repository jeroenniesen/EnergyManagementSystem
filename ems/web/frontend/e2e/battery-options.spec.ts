import { expect, test } from "@playwright/test";

test("night plan saves only after confirmation and reconciles stale settings", async ({page}) => {
  let saved = { mode:"auto", value:0, reserve:2, advice:false };
  const old = saved;
  let revision = "a", posts = 0;
  await page.route(/\/api\/battery-options(\?|$)/, async route => {
    const req = route.request();
    if (req.method() === "POST") {
      posts++;
      if(posts === 1) {
        revision = "b";
        return route.fulfill({status:409,json:{detail:"plan changed"}});
      }
      const {revision:base, ...payload} = req.postDataJSON();
      expect(base).toBe("b");
      saved = payload;
      revision = "c";
      return route.fulfill({json:{saved}});
    }
    const mode = new URL(req.url()).searchParams.get("mode") ?? saved.mode;
    const points = [{time:"01:00",pct:50,buy:true,price:.18},{time:"01:15",pct:58,buy:false}];
    const current = {state:"planned",pct:58,points,cost:.18,kwh:1};
    const preview = mode==="full"?{...current,state:"limited",target:100}:current;
    return route.fulfill({json:{saved,active:saved,revision,editable:true,trial:mode==="trip",
      current,preview,watch:true,history:posts>1?[{...old,at:"2026-12-19T23:15:00Z"}]:[]}});
  });
  await page.goto("/#manage/settings/battery");
  await page.getByRole("button",{name:"Batterijmodi vergelijken"}).click();
  const dialog = page.getByRole("dialog",{name:"Batterijmodus"});
  const button = (name:string)=>dialog.getByRole("button",{name,exact:true});
  await dialog.getByRole("button",{name:/Elke nacht vol/}).click();
  await expect(dialog).toContainText("Doel · 100%");
  const plot = dialog.locator(".bo-chart");
  await plot.getByRole("button", {name:"01:00"}).click();
  await expect(plot).toContainText("Laden uit het net");
  await plot.getByRole("slider").press("End");
  await expect(plot).toContainText("Einde nachtplan");
  expect(posts).toBe(0);
  await button("Opslaan").click();
  expect(posts).toBe(0);
  await button("Bevestigen").click();
  await expect(dialog.getByRole("alert")).toBeVisible();
  await button("Haal plan op").click();
  await button("Opslaan").click();
  await button("Bevestigen").click();
  await expect(dialog).toContainText("Opgeslagen op de Mac mini");
  await button("Herstel").click();
  await expect(dialog.getByRole("button",{name:/Automatisch/})).toHaveAttribute("aria-pressed","true");
  expect(posts).toBe(2);
  for(const [width,height] of [[320,680],[440,956],[734,358],[706,980],[980,706],[1280,900]]){
    await page.setViewportSize({width,height});
    expect(await dialog.evaluate(el=>el.scrollWidth-el.clientWidth)).toBeLessThanOrEqual(1);
  }
  await dialog.getByRole("button",{name:/Vakantie/}).click();
  await expect(dialog).toContainText("Proefplan · niet actief");
  await expect(dialog).toContainText("Huidig plan · 58%");
  await dialog.getByText("Voorkeuren",{exact:true}).click();
  await dialog.getByRole("checkbox",{name:"Laadadvies auto"}).click();
  await button("Proefplan bewaren").click();
  await expect(dialog).toContainText("Wijzigingen aan je voorkeuren gelden wel direct.");
  expect(posts).toBe(2);
  await button("Sluiten").click();
  await expect(dialog).toBeHidden();
});
