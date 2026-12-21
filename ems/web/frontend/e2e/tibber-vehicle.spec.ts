import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

for (const width of [320, 390, 768, 820, 1440]) {
  test("Tibber pairing, old reading and disconnect at " + width, async ({page,context,baseURL}) => {
    const local = width === 1440;
    const relay = width === 820;
    const relayURL = "https://relay.smart-energy-manager.com/v1/tibber";
    if (relay) await context.route(relayURL+"/start**", r=>r.fulfill({body:"Tibber approved"}));
    const origin = "http://localhost:8080";
    if (local) {
      // Model the Mac mini in Chromium without opening a real EMS instance.
      await context.route(origin + "/**", async route => {
        const path = route.request().url().slice(origin.length);
        const response = await route.fetch({url:baseURL + path});
        await route.fulfill({response});
      });
    }
    await page.emulateMedia({colorScheme: width < 600 ? "dark" : "light"});
    await page.setViewportSize({width,height:800});
    await page.route("**/api/settings", async route=>{
      const r=await route.fetch({url:baseURL+"/api/settings"});
      const data=await r.json();
      data.values["ev.soc_source"]="tibber";
      data.values["ev.advice_enabled"]=true;
      await route.fulfill({json:data});
    });
    let linked=false;
    const calls:string[]=[];
    await page.route("**/api/settings/tibber-vehicle", async route=>{
      const body=route.request().postDataJSON();
      calls.push(body.action);
      if (body.action==="begin" && relay) {
        expect(body.via).toBe("relay");
        return route.fulfill({json:{flow:"one",url:relayURL+"/start?state=t",relay:true,check:"012345"}});
      }
      if (body.action==="exchange" && width===320 && !body.callback.includes("?code="))
        return route.fulfill({status:422,json:{detail:"invalid_callback"}});
      if (body.action==="exchange" && width===768)
        return route.fulfill({status:502,json:{detail:"discovery_offline"}});
      if (body.action==="poll" && calls.filter(a=>a==="poll").length===1)
        return route.fulfill({json:{waiting:true,flow:"one"}});
      if(body.action==="begin") return route.fulfill({json:{flow:"one",url:"https://thewall.tibber.com/connect/authorize?state=t"}});
      if(["exchange","discover","poll"].includes(body.action)) return route.fulfill({json:{flow:"one",cars:[{key:"one",name:"Tesla Model Y"}]}});
      if(body.action==="select") linked=true;
      if(body.action==="disconnect") linked=false;
      return route.fulfill({json:{status:linked?"older":"unlinked",revision:"example",linked,relay_callback:relay?relayURL+"/return":null,
        ...(linked?{name:"Tesla Model Y",pct:0,estimated_pct:5,reported_at:"2026-12-21T12:23:00Z"}:{})}});
    });
    if (width === 390) {
      await page.route("**/api/notifications?*", r => r.fulfill({json:{unread:1,items:[
        {id:42,key:"ev_tibber_link",title:"Tibber",body:"Controleer je koppeling",ts:new Date().toISOString()}
      ]}}));
      await page.goto("/");
      await page.getByTestId("notif-bell").click();
      await page.getByTestId("notif-item-42").getByRole("link").click();
    } else {
      await page.goto((local ? origin : "")+"/#manage/settings/ev");
    }
    const panel=page.locator(".tv-panel");
    await panel.getByText("Verbind met Tibber").click();
    if (!relay) await panel.locator("summary").click();
    await expect(panel.locator("code")).toHaveText(relay ? relayURL+"/return" : "http://localhost:8080/tibber-return.html");
    const check = async () => {
      const result = await new AxeBuilder({page}).include(".tv-panel").analyze();
      expect(result.violations).toEqual([]);
      expect(await panel.evaluate(el=>el.scrollWidth-el.clientWidth)).toBeLessThanOrEqual(1);
    };
    await check();
    await panel.getByLabel("Client ID").fill("demo");
    await panel.getByText("Ga verder").press("Enter");
    const address = origin + "/tibber-return.html?code=x&state=t";
    if (relay) {
      await expect(panel.getByText("Controlecode · 012345")).toBeVisible();
      await check();
      const popup = context.waitForEvent("page");
      await panel.getByText("Open Tibber").click();
      await (await popup).close();
      await expect(panel.locator('input[type="password"]')).toHaveCount(0);
      await expect(panel.getByText("Tesla Model Y")).toBeVisible({timeout:12000});
    } else if (local) {
      await expect(panel.getByText("Niet automatisch teruggekeerd?")).toBeVisible();
      const popup = context.waitForEvent("page");
      await page.evaluate(url => { window.open(url); }, address);
      const reply = await popup;
      await expect.poll(() => reply.isClosed()).toBe(true);
    } else {
      if (width===320) {
        await panel.locator('input[type="password"]').fill(origin+"/tibber-return.html");
        await panel.getByText("Auto’s ophalen").click();
        await expect(panel.getByRole("alert")).toContainText("niet compleet");
      }
      await panel.locator('input[type="password"]').fill(address);
      await panel.getByText("Auto’s ophalen").click();
    }
    if(width===768) {
      await expect(panel.getByText("Toestemming ontvangen")).toBeVisible();
      await panel.getByText("Opnieuw zoeken").click();
      expect(calls.filter(a=>a==="discover")).toHaveLength(1);
    }
    await panel.getByText("Tesla Model Y").click();
    expect(calls.filter(action=>action==="exchange")).toHaveLength(relay?0:width===320?2:1);
    await expect(panel).toContainText("0% · Laatst bekend");
    await expect(panel).toContainText("Schatting met Peblar · 5%");
    expect(await panel.evaluate(el=>el.scrollWidth-el.clientWidth)).toBeLessThanOrEqual(1);
    await check();
    await panel.getByText("Controleer verbinding").click();
    await panel.getByText("Ontkoppel",{exact:true}).click();
    await panel.getByText("Annuleren").click();
    expect(calls).not.toContain("disconnect");
    await panel.getByText("Ontkoppel",{exact:true}).click();
    await panel.getByText("Ontkoppeling bevestigen").click();
    await expect(panel.getByText("Verbind met Tibber")).toBeVisible();
    expect(calls).toContain("disconnect");
  });
}

test("localhost callback removes the code and hands it to the waiting page", async ({context, page, request}) => {
  const origin = "http://localhost:8080";
  const html = await request.get("/tibber-return.html");
  const js = await request.get("/tibber-return.js");
  await context.route(origin + "/**", async route => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/tibber-return.js") return route.fulfill({response:js});
    if (path === "/tibber-return.html") return route.fulfill({response:html});
    return route.fulfill({contentType:"text/html", body:"<p>Waiting</p>"});
  });
  await page.goto(origin+"/");
  await page.evaluate(()=>{
    const listener = new BroadcastChannel("ems-tibber-vehicle");
    listener.onmessage = e => { document.title = new URL(e.data).searchParams.get("state") ?? ""; };
  });
  const reply = await context.newPage();
  await reply.goto(origin+"/tibber-return.html?code=test&state=unit");
  await expect(page).toHaveTitle("unit");
  await expect(reply).toHaveURL(origin+"/tibber-return.html");
  await expect(reply.locator("body")).not.toContainText("code=test");
});
