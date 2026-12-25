import { expect, test } from "./test";

test("appearance preview, cancellation and a personal late day never change control",async({page,request})=>{
  const auth=await request.post("/api/auth/login",{data:{username:"e2e-admin",password:"e2e-password-1234"}});
  expect(auth.ok()).toBeTruthy();
  await page.context().setExtraHTTPHeaders({});
  await page.addInitScript(t=>localStorage.setItem("ems.token",t),(await auth.json()).token);
  // Isolate this household preference from other tests using the same server.
  const changes:unknown[]=[];
  await page.route("**/api/settings/house",async r=>{
    if(r.request().method()==="GET")return r.continue();
    changes.push(r.request().postDataJSON());
    await r.fulfill({json:{code:"1122",revision:1,action:"appearance"}})
  });
  const writes:string[]=[];
  page.on("request",r=>{if(r.method()!=="GET"&&/\/api\/(car|peblar|settings|house|override)/.test(r.url()))writes.push(r.url())});
  await page.setViewportSize({width:390,height:900});
  await page.goto("/#manage/settings/house");
  const editor=page.locator(".art-editor");
  await editor.locator("summary").click();
  await editor.getByRole("button",{name:/Zelf kiezen|Custom/}).click();
  await editor.locator("select").first().selectOption("1");
  await editor.locator("fieldset fieldset").first().locator("button").nth(1).click();
  expect(await editor.locator(".own-house").evaluate(e=>e.getBoundingClientRect().height)).toBeGreaterThan(110);
  const model = editor.locator("select").nth(1);
  for (const index of [0,1,3,4,2]) {
    await model.selectOption(String(index));
    await expect(editor.locator(".car-sample")).toHaveCount(index===4 ? 0 : 1);
    const images = editor.locator(".art-preview image");
    await expect(images).toHaveCount(index===4 ? 2 : 4);
    await images.evaluateAll(nodes => Promise.all(nodes.map(node => {
      const file = new Image();
      file.src = (node as SVGImageElement).href.baseVal;
      return file.decode();
    })));
  }
  await page.setViewportSize({width:950,height:700});
  await editor.getByRole("button",{name:/Bewaar uiterlijk|Save appearance/}).click();
  await expect(editor.getByText(/Bewaard voor je huishouden|Saved for your household/)).toBeVisible();
  expect(await page.evaluate(()=>localStorage.getItem("ems.art.v1"))).toBeNull();
  await page.route("**/api/dashboard",async route=>{
    const response=await route.fetch();
    await route.fulfill({response,json:{...await response.json(),appearance:{code:"1122",revision:1}}});
  });
  await editor.getByRole("button",{name:/Standaard|Original/}).click();
  await editor.getByRole("button",{name:/Annuleer|Cancel/}).click();
  await expect(editor.locator(".own-house")).toBeVisible();
  await page.clock.setFixedTime(new Date("2026-07-10T10:00:00Z"));
  await page.route("**/api/prices",async route=>{
    const response=await route.fetch();
    const data=await response.json();
    data.personal_day={generated_at:"2026-07-10T10:00:00Z",zone:"Europe/Amsterdam",day:"2026-07-10",away:false,weekend:false,
      windows:{late:{start:"2026-07-10T16:00:00Z",end:"2026-07-10T18:00:00Z",cost:0.21,baseline:0.24,saving:0.03}},
      tomorrow:{day:"2026-07-11",windows:{},away:false,weekend:true}};
    await route.fulfill({response,json:data});
  });
  await page.goto("/");await page.reload();
  await expect(page.locator(".flow-scene .own-house").first()).toBeVisible();
  const advice=page.locator(".personal-advice").first();
  await advice.locator(".routine summary").click();
  await advice.locator("select").selectOption("late");
  await expect(advice.getByRole("status")).toContainText(/0[.,]21/);
  await advice.getByRole("button",{name:/Onthoud|Remember/}).click();
  await page.reload();
  await expect(advice.getByRole("status")).toContainText(/0[.,]21/);
  for (const width of [320,390,680,820,1024,1440]){
    await page.setViewportSize({width,height:900});
    expect(await advice.evaluate(e=>e.scrollWidth<=e.clientWidth+1)).toBeTruthy();
  }
  expect(changes).toEqual([{action:"appearance",revision:0,code:"1122"}]);
  expect(writes.map(url=>new URL(url).pathname)).toEqual(["/api/settings/house"]);
});
