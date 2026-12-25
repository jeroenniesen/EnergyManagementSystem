import { expect, test } from "./test";

test("guided setup resumes after a reload and cannot finish on a mock meter", async ({page,request})=>{
  const auth=await request.post("/api/auth/login",{data:{username:"e2e-admin",password:"e2e-password-1234"}});
  expect(auth.ok()).toBeTruthy();
  await page.context().setExtraHTTPHeaders({});
  await page.addInitScript(t=>localStorage.setItem("ems.token",t),(await auth.json()).token);
  let scans=0;
  await page.route("**/api/setup/discover?house=true",async r=>{
    scans++;
    await r.fulfill({json:{devices:[{kind:"p1",needs_local_api:true,ip:"192.0.2.1"}]}});
  });
  const writes:string[]=[];
  page.on("request",r=>{
    if(r.method()==="POST"&&/\/api\/(settings|car|override|peblar)/.test(r.url()))
      writes.push(r.postDataJSON()?.action);
  });
  await page.setViewportSize({width:390,height:900});
  await page.goto("/#manage/settings/house");
  const guide=page.locator(".home-journey");
  const next=guide.locator(".hh-primary");
  await page.getByRole("button",{name:/Begeleid instellen|Guided setup/}).click();
  await guide.getByText(/Peblar Business/).click();
  for(const width of [320,390,680,820,1024,1440]){
    await page.setViewportSize({width,height:900});
    expect(await guide.evaluate(e=>e.scrollWidth<=e.clientWidth+1)).toBeTruthy();
  }
  await guide.screenshot({path:"test-results/journey-wide.png"});
  await next.click();
  await expect(guide.locator("progress")).toHaveAttribute("value","2");
  expect(scans).toBe(0);
  await guide.getByRole("button",{name:/Zoek apparaten|Find devices/}).click();
  await expect(guide).toContainText(/lokale API|Local API/);
  await guide.getByRole("button",{name:/Bewaar voor later|Save for later/}).click();
  await expect(guide).toHaveCount(0);
  await page.reload();
  await page.setViewportSize({width:390,height:900});
  await page.getByRole("button",{name:/Installatie hervatten|Resume installation/}).click();
  await expect(guide.locator("progress")).toHaveAttribute("value","2");
  await expect(guide).toContainText("Tibber");
  expect(scans).toBe(1);
  await next.click();
  await expect(guide.locator("progress")).toHaveAttribute("value","3");
  await guide.getByRole("button",{name:/Metingen vernieuwen|Refresh readings/}).click();
  await expect(next).toBeEnabled();
  await expect(guide.locator("progress")).toHaveAttribute("value","3");
  await guide.screenshot({path:"test-results/journey-mobile.png"});
  await next.click();
  await expect(guide.locator("progress")).toHaveAttribute("value","4");
  await next.click();
  await expect(guide.getByRole("alert")).toContainText(/P1/);
  expect(writes).toEqual(Array(5).fill("journey"));
});

test("two browsers compare conflicting appearances before sharing again", async({page,request})=>{
  const auth=await request.post("/api/auth/login",{data:{username:"e2e-admin",password:"e2e-password-1234"}});
  expect(auth.ok()).toBeTruthy();
  await page.context().setExtraHTTPHeaders({});
  await page.addInitScript(t=>localStorage.setItem("ems.token",t),(await auth.json()).token);
  const attempts:number[]=[];
  let current={code:"standard",revision:1};
  await page.route("**/api/settings/house",async route=>{
    if(route.request().method()==="GET"){
      const response=await route.fetch();
      return route.fulfill({response,json:{...await response.json(),appearance:current}});
    }
    const change=route.request().postDataJSON();
    attempts.push(change.revision);
    if(change.revision!==current.revision)return route.fulfill({status:409,json:{detail:"home_changed"}});
    current={code:change.code,revision:current.revision+1};
    await route.fulfill({json:current});
  });
  await page.goto("/#manage/settings/house");
  const editor=page.locator(".art-editor");
  await editor.locator("summary").click();
  await editor.getByRole("button",{name:/Zelf kiezen|Custom/}).click();
  current={code:"2435",revision:2};
  const save=editor.getByRole("button",{name:/Bewaar uiterlijk|Save appearance/});
  await save.click();
  await expect(editor.locator(".art-preview")).toHaveCount(2);
  expect(attempts).toEqual([1]);
  await editor.getByRole("button",{name:/Bekijk voor je deelt|Preview before sharing/}).click();
  await save.click();
  await expect(editor.getByText(/Bewaard voor je huishouden|Saved for your household/)).toBeVisible();
  expect(attempts).toEqual([1,2]);
  expect(current).toEqual({code:"4022",revision:3});
});
