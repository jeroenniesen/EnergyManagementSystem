import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

for (const width of [320, 390, 768, 820, 1440]) {
  test("Tibber pairing, old reading and disconnect at " + width, async ({page,context,baseURL}) => {
    const local = width === 1440;
    const relay = width === 820;
    const relayURL = "https://relay.smart-energy-manager.com/v1/tibber";
    if (relay) await context.route(relayURL+"/start**", r=>r.fulfill({body:"Tibber approved"}));
    const lan = width===320 || relay;
    const origin = lan ? "http://mini.local:8080" : "http://localhost:8080";
    if (local || lan) {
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
      if (body.action==="begin") {
        expect(body.client_secret).toBe("unit-secret");
        expect(body.confirm_http).toBe(lan ? true : undefined);
      } else {
        expect(body.client_secret).toBeUndefined();
        expect(body.confirm_http).toBeUndefined();
      }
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
      return route.fulfill({json:{status:linked?"older":"unlinked",revision:"example",linked,can_submit_secret:!lan,allow_http_secret:lan,relay_callback:relay?relayURL+"/return":null,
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
      await page.goto((local || lan ? origin : "")+"/#manage/settings/ev");
    }
    const panel=page.locator(".tv-panel");
    await panel.getByText("Verbind met Tibber").click();
    await expect(panel.getByText("Heb je al een client-ID voor EMS?")).toBeVisible();
    await expect(panel.getByText("Mijn Tibber-client gebruikt localhost")).not.toBeVisible();
    if (width===320 || relay) {
      await panel.getByText("Help me aan een client-ID").click();
      await expect(panel.getByText("Beheer clients bij Tibber")).toBeVisible();
      await panel.getByText("Ik heb mijn client-ID").click();
    } else await panel.getByText("Ik heb al een client-ID").click();
    await expect(panel.locator("code")).toHaveText(relay ? relayURL+"/return" : "http://localhost:8080/tibber-return.html");
    const check = async () => {
      const result = await new AxeBuilder({page}).include(".tv-panel").analyze();
      expect(result.violations).toEqual([]);
      expect(await panel.evaluate(el=>el.scrollWidth-el.clientWidth)).toBeLessThanOrEqual(1);
    };
    await check();
    const warning=panel.getByRole("note");
    if (lan) {
      expect(await page.evaluate(()=>window.isSecureContext)).toBe(false);
      await expect(warning).toContainText("Onversleutelde verbinding");
      await expect(panel.getByText("Ga verder",{exact:true})).toHaveCount(0);
    } else await expect(warning).toHaveCount(0);
    await panel.getByLabel("Client ID").fill("demo");
    await panel.getByLabel("Client Secret",{exact:true}).fill("unit-secret");
    expect(calls).not.toContain("begin");
    await panel.getByText(lan?"Toch via HTTP versturen":"Ga verder").press("Enter");
    const address = "http://localhost:8080/tibber-return.html?code=x&state=t";
    if (relay) {
      await expect(panel.getByText("Controlecode · 012345")).toBeVisible();
      await check();
      const popup = context.waitForEvent("page");
      await panel.getByText("Controleer de code").click();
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
        await panel.getByLabel("Terugkeeradres van Tibber").fill("http://localhost:8080/tibber-return.html");
        await panel.getByText("Auto’s ophalen").click();
        await expect(panel.getByRole("alert")).toContainText("niet compleet");
      }
      await panel.getByLabel("Terugkeeradres van Tibber").fill(address);
      await panel.getByText("Auto’s ophalen").click();
    }
    if(width===768) {
      await expect(panel.getByText("Toestemming ontvangen")).toBeVisible();
      await panel.getByText("Opnieuw zoeken").click();
      expect(calls.filter(a=>a==="discover")).toHaveLength(1);
    }
    await expect(panel.getByText("Tesla Model Y")).toBeVisible();
    await check();
    await panel.getByText("Ja, koppel deze auto").click();
    await expect(panel.getByText("Verbonden met Tibber")).toBeVisible();
    await expect(panel.getByText("Bekijk mijn auto")).toHaveAttribute("href","#car");
    expect(calls.filter(action=>action==="exchange")).toHaveLength(relay?0:width===320?2:1);
    await expect(panel).toContainText("0% · Laatst bekend");
    await expect(panel).toContainText("Schatting met Peblar · 5%");
    expect(await panel.evaluate(el=>el.scrollWidth-el.clientWidth)).toBeLessThanOrEqual(1);
    await check();
    await panel.getByText("Verbinding beheren").click();
    await panel.getByText("Controleer verbinding").click();
    await panel.getByText("Ontkoppel",{exact:true}).click();
    await panel.getByText("Annuleren").click();
    expect(calls).not.toContain("disconnect");
    await panel.getByText("Verbinding beheren").click();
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

for (const state of ["approved","waiting","expired","rejected"]) {
  test("resume Tibber after refresh · " + state, async ({page}) => {
    await page.route("**/api/settings", async route=>{
      const response=await route.fetch();
      const data=await response.json();
      data.values["ev.soc_source"]="tibber";
      data.values["ev.advice_enabled"]=true;
      await route.fulfill({json:data});
    });
    let handled=false;
    const calls:string[]=[];
    const initial={revision:"current",status:"unlinked",linked:false};
    await page.route("**/api/settings/tibber-vehicle", async route=>{
      const body=route.request().postDataJSON();
      calls.push(body.action);
      if (body.action==="status" && state==="rejected") return route.fulfill({json:{...initial,failed_flow:"old",resume_error:"client_auth"}});
      if (body.action==="status") return route.fulfill({json:handled?initial:{
        ...initial,resume_flow:"old",check:state==="approved"?undefined:"056789"
      }});
      expect(body.flow).toBe("old");
      expect(body.revision).toBe("current");
      if (state==="rejected" && body.action==="cancel") return route.fulfill({json:initial});
      if (state==="expired") {
        handled=true;
        return route.fulfill({status:409,json:{detail:"expired"}});
      }
      if (body.action==="poll" && !handled) {
        handled=true;
        return route.fulfill({json:{flow:"old",relay:true,waiting:true,check:"056789"}});
      }
      if (body.action==="select") {
        expect(body.choice).toBe("y");
        return route.fulfill({json:{revision:"updated",linked:true,status:"current",pct:0,name:"Model Y"}});
      }
      return route.fulfill({json:{flow:"old",cars:[{key:"3",name:"Model 3"},{key:"y",name:"Model Y"}]}});
    });
    await page.goto("/#manage/settings/ev");
    const panel=page.locator(".tv-panel");
    if (state==="rejected") {
      await expect(panel.getByRole("alert")).toContainText("Client Secret");
      await panel.getByText("Controleer instellingen").click();
      await expect(panel.getByText("Ik heb al een client-ID")).toBeVisible();
      expect(calls).toEqual(["status","cancel"]);
      return;
    }
    if (state==="approved") await expect(panel.getByRole("button",{name:/Model Y/})).toBeVisible();
    else await expect(panel.getByText("Verder met koppelen")).toBeVisible();
    await page.reload();
    if (state==="expired") {
      await panel.getByText("Poging annuleren").click();
      await expect(panel.getByText("Verbind met Tibber")).toBeVisible();
    } else {
      if (state==="waiting") await panel.getByText("Verder met koppelen").click();
      if (state==="waiting") await expect(panel.getByText(/Wachten op Tibber/)).toBeVisible();
      await panel.getByRole("button",{name:/Model Y/}).click();
      await expect(panel.getByText("0% · Tibber")).toBeVisible();
      await expect(panel.getByText("Verbonden met Tibber")).toBeVisible();
      expect(calls).toContain(state==="approved"?"discover":"poll");
    }
    expect(calls).not.toContain("begin");
    expect(calls).not.toContain("exchange");
  });
}

test("cancel while the Mini is checking permission ignores a late car list", async ({page})=>{
  await page.route("**/api/settings", async route=>{
    const response=await route.fetch();
    const data=await response.json();
    data.values["ev.soc_source"]="tibber";
    data.values["ev.advice_enabled"]=true;
    await route.fulfill({json:data});
  });
  let release!: () => void;
  const paused = new Promise<void>(resolve => {release=resolve;});
  let polls=0;
  let cancelled=false;
  await page.route("**/api/settings/tibber-vehicle", async route=>{
    const {action,flow}=route.request().postDataJSON();
    const status={revision:"current",status:"unlinked",linked:false};
    if (action==="status") return route.fulfill({json:{...status,resume_flow:"first",check:"012345"}});
    expect(flow).toBe("first");
    if (action==="cancel") {
      cancelled=true;
      return route.fulfill({json:status});
    }
    expect(action).toBe("poll");
    if (++polls===1) return route.fulfill({json:{waiting:true,flow,relay:true,check:"012345"}});
    await paused;
    return route.fulfill({json:{flow,cars:[{name:"Late car",key:"late"}]}});
  });
  await page.goto("/#manage/settings/ev");
  const panel=page.locator(".tv-panel");
  await panel.getByText("Verder met koppelen").click();
  await expect.poll(()=>polls,{timeout:8000}).toBe(2);
  try {
    await panel.getByRole("button",{name:"Annuleren",exact:true}).click({timeout:2000});
  } finally { release(); }
  await expect(panel.getByText("Verbind met Tibber")).toBeVisible();
  expect(cancelled).toBe(true);
  await expect(panel.getByText("Late car")).toHaveCount(0);
});

for (const mode of ["new tab", "page restored", "interrupted check"]) {
  test("return from Tibber · " + mode, async ({page,context})=>{
    const relay="https://relay.smart-energy-manager.com/v1/tibber";
    let approved=false;
    let interrupted=false;
    const calls:string[]=[];
    await context.route(relay+"/start**", r=>r.fulfill({body:"Return to EMS to choose your car."}));
    await page.route("**/api/settings", async route=>{
      const response=await route.fetch();
      const data=await response.json();
      data.values["ev.soc_source"]="tibber";
      data.values["ev.advice_enabled"]=true;
      await route.fulfill({json:data});
    });
    await page.route("**/api/settings/tibber-vehicle", async route=>{
      const body=route.request().postDataJSON();
      calls.push(body.action);
      if (body.action==="status") return route.fulfill({json:{
        status:"unlinked",revision:"current",linked:false,can_submit_secret:true,relay_callback:relay+"/return",
        ...(approved?{resume_flow:"flow1"}:{})
      }});
      if (body.action==="begin") return route.fulfill({json:{
        relay:true,check:"012345",flow:"flow1",url:relay+"/start?state=demo"
      }});
      expect(body.flow).toBe("flow1");
      expect(body.revision).toBe("current");
      if (!approved) return route.fulfill({json:{waiting:true,flow:"flow1",relay:true,check:"012345"}});
      if (mode==="interrupted check" && !interrupted) {
        interrupted=true;
        return route.abort();
      }
      return route.fulfill({json:{flow:"flow1",cars:[{key:"y",name:"Model Y"}]}});
    });
    await page.goto("/#manage/settings/ev");
    const panel=page.locator(".tv-panel");
    await panel.getByText("Verbind met Tibber").click();
    await panel.getByText("Ik heb al een client-ID").click();
    await panel.getByLabel("Client ID").fill("demo");
    await panel.getByLabel("Client Secret",{exact:true}).fill("unit-secret");
    await panel.getByText("Ga verder").click();
    const link=panel.getByRole("link",{name:/Controleer de code/});
    // Browser context-menu navigation does not dispatch a click to React.
    const other=await context.newPage();
    await other.goto((await link.getAttribute("href"))!);
    approved=true;
    await page.bringToFront();
    if (mode==="page restored") await page.reload();
    await other.close();
    await expect(panel.getByText("Is dit jouw auto?")).toBeVisible({timeout:8000});
    expect(calls.filter(action=>action==="begin")).toHaveLength(1);
    expect(calls).not.toContain("select");
    expect(calls).not.toContain("exchange");
    if (mode==="interrupted check") expect(interrupted).toBe(true);
  });
}

for (const secure of [true,false]) {
  test("client credentials after relay approval · secure=" + secure, async ({page})=>{
    const relay="https://relay.smart-energy-manager.com/v1/tibber";
    const fakeSecret="test-only-private-value";
    const status={status:"unlinked",revision:"current",linked:false,relay_callback:relay+"/return",can_submit_secret:secure};
    let attempts=0;
    await page.route("**/api/settings", async route=>{
      const response=await route.fetch();
      const data=await response.json();
      data.values["ev.soc_source"]="tibber";
      data.values["ev.advice_enabled"]=true;
      await route.fulfill({json:data});
    });
    await page.route("**/api/settings/tibber-vehicle", async route=>{
      const body=route.request().postDataJSON();
      if(body.action==="begin"){
        attempts++;
        expect(body.client_secret).toBe(attempts===2?fakeSecret:undefined);
        return route.fulfill({json:{flow:"flow"+attempts,relay:true,check:"012345",url:relay+"/start?state=demo"}});
      }
      expect(body.client_secret).toBeUndefined();
      if (body.action==="poll") {
        if (attempts===1) return route.fulfill({status:409,json:{detail:"client_without_secret"}});
        return route.fulfill({json:{flow:"flow2",cars:[{key:"y",name:"Model Y"}]}});
      }
      expect(["status","cancel"]).toContain(body.action);
      return route.fulfill({json:status});
    });
    await page.goto("/#manage/settings/ev");
    const panel=page.locator(".tv-panel");
    await panel.getByText("Verbind met Tibber").click();
    await panel.getByText("Ik heb al een client-ID").click();
    if (!secure) {
      await expect(panel.getByText("Koppel je auto op de Mac mini")).toBeVisible();
      await expect(panel.locator("code")).toHaveText("http://localhost:8080/#manage/settings/ev");
      await expect(panel.locator("input")).toHaveCount(0);
      await expect(panel.getByText("Ga verder")).toHaveCount(0);
      await panel.getByRole("button",{name:"Mijn client werkt zonder geheim"}).click();
      await panel.getByLabel("Client ID").fill("demo");
    } else {
      await panel.getByLabel("Client ID").fill("demo");
      await panel.getByText("Ga verder").click();
      await expect(panel.getByRole("alert")).toContainText("Vul het Client Secret in");
      await expect(panel.getByLabel("Client Secret",{exact:true})).toBeFocused();
      await panel.getByLabel("Mijn client werkt zonder geheim").check();
      await expect(panel.locator('input[type="password"]')).toHaveCount(0);
    }
    expect(attempts).toBe(0);
    await panel.getByText("Ga verder").click();
    await panel.getByText(/Al toestemming gegeven/).click();
    await expect(panel.getByRole("alert")).toContainText("zonder Client Secret");
    await panel.getByText("Controleer instellingen").click();
    if (!secure) {
      await expect(panel.locator("input")).toHaveCount(0);
      await expect(panel.getByText("Koppel je auto op de Mac mini")).toBeVisible();
      return;
    }
    await expect(panel.getByLabel("Client ID")).toHaveValue("demo");
    const input=panel.getByLabel("Client Secret",{exact:true});
    await expect(input).toHaveAttribute("type","password");
    await input.fill(fakeSecret);
    await panel.getByText("Ga verder").click();
    await panel.getByText(/Al toestemming gegeven/).click();
    await expect(panel.getByText("Is dit jouw auto?")).toBeVisible();
    expect(attempts).toBe(2);
    expect(await page.evaluate(()=>JSON.stringify([localStorage,sessionStorage,document.body.innerHTML,location.href]))).not.toContain(fakeSecret);
  });
}
