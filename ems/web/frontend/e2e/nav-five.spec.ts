import { expect, test } from "./test";

// Five everyday destinations. Management and notifications remain separately accessible.
test.describe("Five-item navigation", () => {
  test("price notification opens the original four quarters without a stale prompt", async ({page})=>{
    const item = {id: 21, key:"negative_hour", read:true, ts:"2024-12-01T18:00:00Z",
      title:"Negatieve prijs", body:"Plan de vaatwasser", price_start:"2024-12-02T03:00:00+01:00"};
    await page.route("**/api/notifications?**", r=>r.fulfill({json:{unread:0,
      items:[item,{...item,id:20,price_start:null}]}}));
    await page.goto("/#day");
    await page.getByTestId("notif-bell").click();
    const hour=page.getByTestId("notif-item-21");
    await expect(hour).toContainText("Dit uur is voorbij");
    await hour.locator("summary").click();
    await expect(hour.locator("details > div")).toHaveCount(4);
    await expect(hour).not.toContainText("Plan de vaatwasser");
    const legacy=page.getByTestId("notif-item-20");
    await legacy.locator("summary").click();
    await expect(legacy).toContainText("Oorspronkelijk tijdvak niet beschikbaar");
    await expect(page.getByTestId("personal-day")).toBeVisible();
  });

  test("weekly breakdown keeps missing and negative savings distinct", async ({page})=>{
    await page.route("**/api/finance?period=week&rolling=true",r=>r.fulfill({json:{days:[
      {day:"2026-12-15",saved_eur:null,has_data:false},
      {day:"2026-12-16",saved_eur:-.32,has_data:true,baseline_cost_eur:1,grid_cost_eur:1.2,battery_cost_eur:.12},
    ]}}));
    await page.goto("/#day");
    await page.getByRole("button",{name:/Laatste 7 dagen/}).click();
    const bars = page.locator(".week-bars button");
    await expect(bars).toHaveCount(2);
    await bars.first().click();
    await expect(page.locator(".day-week")).toContainText("Geen metingen");
    await bars.last().click();
    await page.locator(".day-week").getByRole("button",{name:/Vraag het de assistent/}).click();
    await expect(page.getByTestId("chat")).toContainText("0,32");
    await page.getByRole("button",{name:/Terug naar mijn week/}).click();
    await expect(bars.last()).toHaveAttribute("aria-pressed","true");
    await bars.first().click();
    await page.locator(".day-week").getByRole("button",{name:/Vraag het de assistent/}).click();
    await expect(page.getByTestId("chat")).toContainText("Geen bedrag beschikbaar");
    await page.getByRole("button",{name:/Terug naar mijn week/}).click();
    await expect(bars.first()).toHaveAttribute("aria-pressed","true");
  });

  test("five everyday destinations keep Assistant selected", async ({ page }) => {
    await page.goto("/");
    const nav = page.getByRole("navigation", { name: "Weergaven" });
    await expect(nav.getByRole("button")).toHaveText(["Vandaag", "Mijn dag", "Auto", "Inzichten", "Assistent"]);
    await expect(page.getByTestId("nav-opportunities")).toHaveCount(0);
    await expect(nav.getByRole("button", { name: "Vandaag" })).toHaveAttribute("aria-current", "page");
    await expect(page.getByTestId("nav-trading")).toHaveCount(0);
    await expect(page.getByTestId("nav-setup")).toHaveCount(0);
    await page.getByTestId("nav-chat").click();
    await expect(page).toHaveURL(/#chat$/);
    await expect(page.getByTestId("chat")).toBeVisible();
    await expect(page.getByTestId("nav-chat")).toHaveAttribute("aria-current", "page");
    await expect(nav.locator("[aria-current='page']")).toHaveCount(1);
  });

  test("a goal notification opens today even when looking at yesterday", async ({page}) => {
    await page.route("**/api/notifications?*", r => r.fulfill({json: {unread: 1, items: [
      {id: 42, key: "charge_goal_risk", title: "Laaddoel", body: "Bekijk de planning", ts: new Date().toISOString()},
    ]}}));
    await page.goto("/#day");
    const day = page.getByTestId("personal-day");
    await day.getByRole("button", {name: "Gisteren"}).click();
    await expect(day.getByRole("button", {name: "Gisteren"})).toHaveAttribute("aria-pressed","true");
    await page.getByTestId("notif-bell").click();
    await page.getByTestId("notif-item-42").getByRole("link").click();
    await expect(day.getByRole("button", {name: "Vandaag"})).toHaveAttribute("aria-pressed","true");
    await day.getByRole("button", {name:"Batterij bedienen"}).click();
    await expect(page.getByTestId("control-sheet-close")).toBeVisible();
  });

  test("Activity opens the existing log and preserves browser history", async ({ page }) => {
    await page.goto("/#car");
    await expect(page.getByTestId("nav-chat")).toBeVisible();
    await page.getByTestId("nav-day").click();
    await expect(page.getByTestId("personal-day")).toBeVisible();
    await page.getByTestId("nav-activity").click();
    await expect(page).toHaveURL(/#manage\/audit$/);
    await expect(page.getByTestId("audit")).toBeVisible();
    await expect(page.getByTestId("nav-day")).toHaveAttribute("aria-current", "page");
    await expect(page.getByTestId("manage-tab-audit")).toHaveAttribute("aria-selected", "true");
    await page.goBack();
    await expect(page.getByTestId("nav-day")).toHaveAttribute("aria-current", "page");
    await page.goBack();
    await expect(page.getByTestId("nav-car")).toHaveAttribute("aria-current", "page");
  });

  test("the house and the planning row open the same battery plan without changing the route", async ({ page }) => {
    await page.goto("/");
    const plan = page.getByTestId("battery-plan-section");
    await page.getByTestId("flow-battery").click();
    await page.getByTestId("energy-home").getByRole("button", { name: "Batterijplan" }).click();
    await expect(plan).toBeFocused();
    await plan.getByRole("button", { name: "Terug naar Vandaag" }).click();
    await page.getByTestId("open-battery-plan").click();
    await expect(plan).toBeFocused();
    await expect(page).toHaveURL(/\/$/);
    await page.getByTestId("open-car-plan").click();
    await expect(page.getByTestId("car-view")).toBeVisible();
  });

  test("notification and profile shortcuts select the correct settings without a save", async ({ page }) => {
    await page.goto("/#manage/profile");
    await page.getByTestId("profile-theme-link").click();
    await expect(page.getByTestId("group-ui")).toHaveAttribute("aria-current", "page");
    await page.getByTestId("notif-bell").click();
    await page.getByRole("link", { name: "Meldingsvoorkeuren" }).click();
    await expect(page.getByTestId("notif-panel")).toHaveCount(0);
    await expect(page.getByTestId("group-notify")).toHaveAttribute("aria-current", "page");
    await expect(page.getByTestId("settings-save")).toHaveCount(0);
  });

  test("compact navigation and strategy stay inside the screen", async ({ page }) => {
    await page.goto("/#manage");
    await expect(page.getByTestId("strategy-card")).toBeVisible();
    for (const width of [320, 390, 768, 1024]) {
      await page.setViewportSize({ width, height: 860 });
      const clipped = await page.locator(".topbar button, .manage-tab, .strategy-seg button").evaluateAll(
        buttons => buttons.filter(button => {
          const box = button.getBoundingClientRect();
          return box.left < 0 || box.right > innerWidth || button.scrollWidth > button.clientWidth + 1;
        }).map(button => button.textContent),
      );
      expect(clipped, "viewport " + width).toEqual([]);
    }
  });

  test("Kansen leads to trading and back", async ({ page }) => {
    await page.goto("/#opportunities");
    await page.getByTestId("opp-open-trading").click();
    await expect(page).toHaveURL(/#trading$/);
    await expect(page.getByTestId("trading-view")).toBeVisible();
    await expect(page.getByTestId("nav-insights")).toHaveAttribute("aria-current", "page");
    await page.getByTestId("trading-back").click();
    await expect(page).toHaveURL(/#opportunities$/);
  });

  test("Inrichten is a Beheer tab and #setup still deep-links", async ({ page }) => {
    await page.goto("/#manage");
    await page.getByTestId("manage-tab-setup").click();
    await expect(page).toHaveURL(/#setup$/);
    await expect(page.getByTestId("setup-checklist")).toBeVisible();
    await expect(page.getByTestId("nav-manage")).toHaveAttribute("aria-current", "page");
    await expect(page.getByTestId("nav-chat")).toBeVisible();
  });

  test("a cold load of #setup opens Beheer on the Inrichten tab", async ({ page }) => {
    await page.goto("/#setup");
    await expect(page.getByTestId("manage-tab-setup")).toHaveAttribute("aria-selected", "true");
    await expect(page.getByTestId("setup-checklist")).toBeVisible();
    await expect(page.getByTestId("nav-manage")).toHaveAttribute("aria-current", "page");
  });
});
