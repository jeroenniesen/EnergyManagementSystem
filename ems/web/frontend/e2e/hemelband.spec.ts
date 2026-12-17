import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

// Dashboard redesign phase 2 (2026-12-13): the status band carries the battery ring with its
// "genoeg tot" promise and one control pill that opens the control sheet.

const OPTIONS = ["allow_self_consumption", "grid_charge_to_target", "hold_reserve", "discharge_for_load"];

async function mockOverride(page: import("@playwright/test").Page) {
  const state = { hold: false, charge: null as number | null, posts: [] as unknown[] };
  await page.route("**/api/override", async (route) => {
    if (route.request().method() === "POST") {
      const body = JSON.parse(route.request().postData() || "{}");
      state.posts.push(body);
      state.hold = body.intent === "hold_reserve";
    }
    await route.fulfill({
      contentType: "application/json",
      body: JSON.stringify({
        intent: state.hold ? "hold_reserve" : null, expires_at: null, active: state.hold,
        seconds_remaining: state.hold ? 4 * 3600 : 0, options: OPTIONS,
      }),
    });
  });
  await page.route("**/api/override/must-charge", async (route) => {
    const m = route.request().method();
    if (m === "POST") {
      const body = JSON.parse(route.request().postData() || "{}");
      state.posts.push(body);
      state.charge = body.target_soc;
    } else if (m === "DELETE") {
      state.charge = null;
    }
    await route.fulfill({
      contentType: "application/json",
      body: JSON.stringify({ active: false, target_soc: state.charge, watch_only: true }),
    });
  });
  return state;
}

test.describe("Hemelband", () => {
  test("the ring shows the charge and what the plan promises", async ({ page }) => {
    await page.route("**/api/battery-plan", async (route) => {
      const res = await route.fetch();
      const body = await res.json();
      const at = new Date(Date.now() + 3 * 3600 * 1000);
      at.setMinutes(0, 0, 0);
      body.enough_until = { at: at.toISOString(), kind: "refill" };
      await route.fulfill({ response: res, json: body });
    });
    await page.goto("/");
    const ring = page.getByTestId("battery-ring");
    await expect(ring).toBeVisible();
    await expect(page.getByTestId("battery-ring-pct")).toHaveText(/\d+%/);
    await expect(page.getByTestId("battery-ring-caption")).toContainText("genoeg tot");
    await expect(ring).toHaveAttribute("aria-label", /Batterij \d+%, genoeg tot/);
  });

  test("an older server without the field shows the ring without a promise", async ({ page }) => {
    await page.route("**/api/battery-plan", async (route) => {
      const res = await route.fetch();
      const body = await res.json();
      delete body.enough_until;
      await route.fulfill({ response: res, json: body });
    });
    await page.goto("/");
    await expect(page.getByTestId("battery-ring")).toBeVisible();
    await expect(page.getByTestId("battery-ring-caption")).toHaveCount(0);
  });

  test("the pill opens the sheet; hold full is sent and confirmed honestly", async ({ page }) => {
    const state = await mockOverride(page);
    await page.goto("/");
    const pill = page.getByTestId("control-pill");
    await expect(pill).toContainText("Automatisch");
    await expect(pill).toContainText("Bedienen");
    await pill.click();
    const sheet = page.getByTestId("control-sheet");
    await expect(sheet).toBeVisible();
    // Automatic is the current choice: no "back to automatic" button yet.
    await expect(page.getByTestId("control-back-auto")).toHaveCount(0);
    await page.getByTestId("control-hold-hours").selectOption("2");
    await page.getByTestId("control-hold-go").click();
    // The hermetic server runs in watch-only, so the sheet says it was saved, not steered.
    await expect(page.getByTestId("control-result")).toContainText("Bewaard");
    expect(state.posts).toContainEqual({ intent: "hold_reserve", minutes: 120 });
    await expect(pill).toContainText("Vasthouden");
    await expect(pill).toHaveClass(/control-pill-manual/);
    await expect(page.getByTestId("home-state")).toHaveAttribute("data-band", "manual");

    // Back to automatic clears both the hold and any charge-now.
    await page.getByTestId("control-back-auto").click();
    await expect(pill).toContainText("Automatisch");
    expect(state.posts).toContainEqual({ intent: null });

    await page.getByTestId("control-sheet-close").click();
    await expect(sheet).toBeHidden();
  });

  test("shows the saved overnight target and its planning warning", async ({ page }) => {
    await mockOverride(page);
    await page.route("**/api/override/must-charge", route => route.fulfill({ json: {
      active: true, scheduled: true, target_soc: 50, deadline_hhmm: "04:30",
      unreachable_reason: "Prijsplafond bereikt", watch_only: false,
    } }));
    await page.goto("/");
    await page.getByTestId("control-pill").click();
    await expect(page.getByTestId("control-goal")).toHaveText("Laaddoel van 50% om 04:30");
    await expect(page.getByTestId("control-charge")).toContainText("Prijsplafond bereikt");
  });

  test("charge now sends a target and a moment", async ({ page }) => {
    const state = await mockOverride(page);
    await page.goto("/");
    await page.getByTestId("control-pill").click();
    await page.getByTestId("control-charge-target").selectOption("90");
    await page.getByTestId("control-charge-ready").selectOption("06:30");
    await page.getByTestId("control-charge-go").click();
    await expect(page.getByTestId("control-result")).toContainText("Bewaard");
    const post = state.posts.find((p) => (p as { target_soc?: number }).target_soc === 90) as
      { target_soc: number; deadline: string } | undefined;
    expect(post).toBeTruthy();
    // A bare HH:MM: the server reads it in the home's time zone.
    expect(post!.deadline).toBe("06:30");
    expect(post).toMatchObject({ keep_until_deadline: true });
    await expect(page.getByTestId("control-pill")).toContainText("Laaddoel 90%");
  });

  test("a failed send says nothing changed", async ({ page }) => {
    await page.route("**/api/override", async (route) => {
      if (route.request().method() === "POST") {
        await route.fulfill({ status: 500, contentType: "application/json", body: "{}" });
      } else {
        await route.fulfill({ contentType: "application/json",
          body: JSON.stringify({ intent: null, active: false, seconds_remaining: 0, options: OPTIONS }) });
      }
    });
    await page.goto("/");
    await page.getByTestId("control-pill").click();
    await page.getByTestId("control-hold-go").click();
    await expect(page.getByTestId("control-result")).toContainText("Er is niets veranderd");
  });

  test("a battery that does not answer gets its own calm state", async ({ page }) => {
    await page.route("**/api/dashboard", async (route) => {
      const res = await route.fetch();
      const body = await res.json();
      body.status.battery_reachable = false;
      await route.fulfill({ response: res, json: body });
    });
    await page.goto("/");
    await expect(page.getByTestId("home-state")).toHaveAttribute("data-band", "fault");
    await expect(page.getByTestId("hero-band-state")).toContainText("De batterij reageert niet");
  });

  for (const theme of ["light", "dark"] as const) {
    test(`the open sheet passes axe in ${theme}`, async ({ page }) => {
      await mockOverride(page);
      await page.emulateMedia({ colorScheme: theme });
      await page.goto("/");
      await page.getByTestId("control-pill").click();
      await expect(page.getByTestId("control-sheet")).toBeVisible();
      const results = await new AxeBuilder({ page }).include("[data-testid=control-sheet]")
        .withTags(["wcag2a", "wcag2aa"]).analyze();
      expect(results.violations).toEqual([]);
    });
  }
});

test.describe("Hemelband sky and daily moment (2026-12-14)", () => {
  test("the band is a strip of sky that follows the sun at home", async ({ page }) => {
    const now = Date.now();
    await page.route("**/api/sky", (route) => route.fulfill({
      contentType: "application/json",
      body: JSON.stringify({
        now: new Date(now).toISOString(),
        sunrise: new Date(now - 6 * 3600_000).toISOString(),
        sunset: new Date(now + 6 * 3600_000).toISOString(),
        cloud_cover: null,
      }),
    }));
    await page.goto("/");
    const band = page.getByTestId("home-state");
    await expect(band).toHaveAttribute("data-sky", "day");
    await expect(band).toHaveClass(/sky-band-day/);
    // White text on the sky, never the frosted panel.
    await expect(band.locator(".hero-band-body").first()).toBeVisible();
    const results = await new AxeBuilder({ page }).include('[data-testid="home-state"]')
      .withRules(["color-contrast"]).analyze();
    expect(results.violations).toEqual([]);
  });

  test("a moment shows once, in sky style, and hides for the day", async ({ page }) => {
    await page.route("**/api/moment", (route) => route.fulfill({
      contentType: "application/json",
      body: JSON.stringify({ moment: { kind: "slept_on_sun", battery_kwh: 3.4 } }),
    }));
    await page.goto("/");
    const card = page.getByTestId("moment-card");
    await expect(card).toBeVisible();
    await expect(card).toHaveAttribute("data-kind", "slept_on_sun");
    await expect(card).toContainText("3,4 kWh");
    const results = await new AxeBuilder({ page }).include('[data-testid="moment-card"]').analyze();
    expect(results.violations).toEqual([]);
    await page.getByTestId("moment-dismiss").click();
    await expect(card).toHaveCount(0);
    await page.reload();
    await expect(page.getByTestId("home-state")).toBeVisible();
    await expect(page.getByTestId("moment-card")).toHaveCount(0);
  });

  test("no moment, no card", async ({ page }) => {
    await page.route("**/api/moment", (route) => route.fulfill({
      contentType: "application/json", body: JSON.stringify({ moment: null }),
    }));
    await page.goto("/");
    await expect(page.getByTestId("home-state")).toBeVisible();
    await expect(page.getByTestId("moment-card")).toHaveCount(0);
  });
});


test("comparing charge options requires explicit confirmation", async ({page}) => {
  const state = await mockOverride(page);
  const ts = "2026-12-17T15:00:00Z", deadline = "2026-12-17T17:00:00Z";
  const option = (higher:boolean) => ({
    kind:higher?"higher":"base", deadline, limit:higher?.35:.30, ready_at:higher?deadline:null,
    import_kwh:higher?1.35:0,cost_eur:higher?.46:0,
    moments:[{ts, price:.34, grid_w:2400,battery_w:-1800,load_w:600,solar_w:0}],
    forecast:[{ts,soc_pct:68},{ts:deadline,soc_pct:higher?80:68}]
  });
  await page.route("**/api/override/must-charge?**", route => route.fulfill({json:{preview:{
    state:"risk",reason:"price", revision:"none", options:[option(false),option(true)]
  }}}));
  await page.goto("/");
  await page.getByTestId("control-pill").click();
  await page.getByRole("button",{name:/Op tijd klaar/}).click();
  await page.getByTestId("control-charge-go").click();
  expect(state.posts).toHaveLength(0);
  await page.getByRole("button",{name:"Bevestig laaddoel"}).click();
  await expect.poll(()=>state.posts.length).toBe(1);
  expect(state.posts[0]).toMatchObject({choice:"higher",deadline,price_limit:.35,revision:"none"});
});

test("charge preview suggests an achievable alternative without submitting it", async ({page}) => {
  const state = await mockOverride(page);
  await page.route("**/api/override/must-charge?**", route => {
    const target = new URL(route.request().url()).searchParams.get("target_soc");
    return route.fulfill({ json: { preview: target === "43" ?
      {state:"on_track", ready_at:"2026-12-16T05:30:00Z"} :
      {state:"risk", reason:"time", suggested_pct:43, projected_pct:43.5, suggested_hhmm:"09:00"} } });
  });
  await page.goto("/");
  await page.getByTestId("control-pill").click();
  const sheet = page.getByTestId("control-sheet");
  await sheet.getByRole("button", {name:"Kies 09:00"}).click();
  await expect(sheet.getByTestId("control-charge-ready")).toHaveValue("09:00");
  await sheet.getByRole("button", {name:"Kies 43%"}).click();
  await expect(sheet.getByTestId("control-charge-target")).toHaveValue("43");
  await expect(sheet).toContainText("Verwacht rond");
  expect(state.posts).toHaveLength(0);
});

test("charge progress keeps the house and shows both plans and the reason", async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  const start = "2026-12-16T12:30:00Z", now = "2026-12-16T13:00:00Z", end = "2026-12-16T15:00:00Z";
  const first = {ts:start,soc_pct:5}, current = {ts:now,soc_pct:17}, last = {ts:end,soc_pct:50};
  await page.route("**/api/battery-plan", async route => {
    const response = await route.fetch();
    const data = await response.json();
    data.graph.goal_progress = {
      created:start,updated:now,deadline:end,target_soc_pct:50,state:"adjusted",soc_pct:17,
      expected_pct:21,ready_at:"2026-12-16T14:40:00Z",original:[first,last],
      actual:[first,current],forecast:[current,last],events:[
        {...first,state:"on_track"}, {...current,state:"adjusted",reason:"slow"}]
    };
    await route.fulfill({response,json:data});
  });
  await page.goto("/");
  const summary = page.locator(".gp-summary");
  await expect(summary).toContainText("Bijgestuurd");
  await expect(summary).toContainText("20 min speling");
  await summary.click();
  const dialog = page.locator(".gp-dialog");
  await expect(dialog).toContainText("De batterij laadt langzamer");
  await expect(dialog.locator("polyline")).toHaveCount(3);
  expect(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
  await dialog.getByRole("button",{name:"Doel instellen"}).click();
  await expect(page.getByTestId("control-sheet")).toBeVisible();
});


test("a price example remains distinct from the current target and does not change it", async ({ page }) => {
  await page.setViewportSize({width: 320, height: 760});
  const now = "2026-12-16T13:00:00Z", deadline = "2026-12-16T17:00:00Z";
  const current = {ts: now, soc_pct: 42};
  const writes: string[] = [];
  page.on("request", r => {
    if (r.method() !== "GET" && /api\/(settings|override)/.test(r.url())) writes.push(r.url());
  });
  await page.route("**/api/battery-plan", async route => {
    const response = await route.fetch();
    const data = await response.json();
    data.graph.goal_progress = {
      created: now, updated: now, deadline, target_soc_pct: 80, state: "risk", reason: "price",
      projected_pct: 68, soc_pct: 42, events: [], original: [], actual: [current],
      forecast: [current, {ts: deadline, soc_pct: 68}],
      price_example: {moment: {ts: "2026-12-16T15:30:00Z", battery_w: -1350, grid_w: 1650, solar_w: 0, load_w: 300},
        current_limit: 0.30, example_limit: 0.35, ready_at: "2026-12-16T16:30:00Z",
        cost_delta_eur: 0.46, import_delta_kwh: 1.35, forecast: [current, {ts: deadline, soc_pct: 80}]}
    };
    await route.fulfill({response, json:data});
  });
  await page.goto("/");
  const summary = page.locator(".gp-summary");
  await expect(summary).toContainText("68%");
  await summary.click();
  const example = page.getByTestId("goal-example");
  await expect(example).toContainText("0,46");
  await expect(example).toContainText("1,35 kWh");
  await expect(example).toContainText("80%");
  await example.getByRole("button", {name: "Bekijk voorbeeld in huis"}).click();
  await expect(example.locator(".flow-scene img")).toBeVisible();
  await expect(example).toContainText("1.350 W");
  await page.keyboard.press("Escape");
  await expect(summary).toContainText("68%");
  expect(writes).toEqual([]);
});
