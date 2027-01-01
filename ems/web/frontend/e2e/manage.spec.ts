// Settings directory, legacy bookmarks and management destinations.
import type { Page, Route } from "@playwright/test";
import { expect, test } from "./test";

import { isStaleRouteError } from "./stale-route-helper";

const CORE_FAIL = {
  status: 500,
  contentType: "application/json",
  body: '{"detail":"down"}',
};

async function mockCoreReachability(page: Page, reachable: { value: boolean }) {
  // Passthrough must not call route.fetch(): that holds a body navigation or
  // teardown can dispose ("Fetch response has been disposed" / "route.fetch: Test ended").
  const handler = async (route: Route) => {
    if (reachable.value) {
      await route.continue();
      return;
    }
    await route.fulfill(CORE_FAIL);
  };
  await page.route("**/api/dashboard", handler);
  await page.route("**/api/status", handler);
}

// Drop handlers before the page/context closes, so nothing is still routed — and no
// in-flight fulfill/continue can reject into the result — after the test ends (#401).
test.afterEach(async ({ page }) => {
  try {
    await page.unrouteAll({ behavior: "ignoreErrors" });
  } catch (error) {
    if (!isStaleRouteError(error)) throw error;
  }
});

test.describe("Manage view + hash routing", () => {
  test("legacy #settings redirects to Manage → Settings", async ({ page }) => {
    await page.goto("/#settings");
    await expect(page.getByTestId("nav-manage")).toHaveClass(/nav-active/);
    await expect(page.getByTestId("settings")).toBeVisible();
  });

  test("legacy #system redirects to Manage → System", async ({ page }) => {
    await page.goto("/#system");
    await expect(page.getByTestId("nav-manage")).toHaveClass(/nav-active/);
    await expect(page.getByTestId("system")).toBeVisible();
  });

  test("legacy #audit redirects to Manage → Audit", async ({ page }) => {
    await page.goto("/#audit");
    await expect(page.getByTestId("audit")).toBeVisible();
  });

  test("canonical #manage opens the Settings sub-tab by default", async ({ page }) => {
    await page.goto("/#manage");
    await expect(page.getByTestId("settings")).toBeVisible();
  });

  test("canonical #manage/system deep-links straight to the System sub-tab", async ({ page }) => {
    await page.goto("/#manage/system");
    await expect(page.getByTestId("system")).toBeVisible();
  });

  test("an unknown hash falls back to the dashboard", async ({ page }) => {
    await page.goto("/#definitely-not-a-view");
    await expect(page.getByTestId("nav-dashboard")).toHaveClass(/nav-active/);
    await expect(page.getByTestId("plan-story")).toBeVisible();
  });

  test("the sub-nav switches between Settings, System and Audit", async ({ page }) => {
    await page.goto("/#manage");
    await expect(page.getByTestId("settings")).toBeVisible();

    await page.getByTestId("topic-admin").click();
    await page.getByTestId("manage-tab-system").click();
    await expect(page.getByTestId("system")).toBeVisible();
    await expect(page.getByTestId("settings")).toHaveCount(0);

    await page.getByTestId("manage-tab-settings").click();
    await page.getByTestId("manage-tab-audit").click();
    await expect(page.getByTestId("audit")).toBeVisible();

    await page.getByTestId("manage-tab-settings").click();
    await expect(page.getByTestId("settings")).toBeVisible();
  });

  test("switching sub-tab updates the hash so it round-trips (back/forward + reload)", async ({
    page,
  }) => {
    await page.goto("/#manage");
    await page.getByTestId("topic-admin").click();
    await page.getByTestId("manage-tab-system").click();
    await expect(page).toHaveURL(/#manage\/system$/);
    // A reload at the deep-link lands on the same sub-tab.
    await page.reload();
    await expect(page.getByTestId("system")).toBeVisible();
  });

  test("deep-link to a Settings section still works inside Manage", async ({ page }) => {
    // The Settings two-pane section navigation must survive being mounted inside Manage — clicking
    // a sidebar section opens it in the content pane exactly as before the restructure.
    await page.goto("/#manage");
    await expect(page.getByTestId("settings")).toBeVisible();
    await page.getByTestId("topic-storage").click();
    await page.getByTestId("group-planner").click();
    await expect(page.getByTestId("settings")).toContainText("Planner-economie");
    // And a real field of that section is rendered (the section actually opened, not just its nav).
    await expect(page.getByTestId("field-planner.solar_confidence")).toBeVisible();
  });

  test("topics and management destinations support keyboard navigation", async ({ page }) => {
    await page.goto("/#manage");
    const home = page.getByTestId("topic-home");
    await home.focus();
    await home.press("Tab");
    await expect(page.getByTestId("topic-storage")).toBeFocused();
    await page.getByTestId("topic-admin").press("Enter");
    await expect(page.getByTestId("topic-admin")).toHaveAttribute("aria-current", "page");
    const panel = page.getByTestId("manage-panel");
    await expect(panel).toHaveRole("region");
    await expect(panel).toHaveAccessibleName("Instellingen");
    await page.getByTestId("manage-tab-system").press("Enter");
    await expect(panel).toHaveAccessibleName("Systeem");
    await expect(page.getByTestId("system")).toBeVisible();
    await page.getByTestId("manage-tab-settings").press("Enter");
    await expect(page.getByTestId("hub-admin")).toBeVisible();
  });

  test("Tibber search distinguishes vehicle data, control and electricity prices", async ({ page }) => {
    await page.goto("/#manage");
    await page.getByTestId("settings-search").fill("Tibber");
    const results = page.locator(".settings-nav button");
    await expect(results).toHaveText(["Accustand auto", "Wie regelt het laden?", "Stroomprijzen"]);
    await results.nth(1).click();
    await expect(page).toHaveURL(/#manage\/settings\/ev$/);
    await expect(page.getByTestId("field-ev.tibber_smart_charging")).toBeVisible();
    await page.getByTestId("settings-search").fill("Tibber prijs");
    await expect(results).toHaveText(["Stroomprijzen"]);
    await results.last().click();
    await expect(page).toHaveURL(/#manage\/settings\/prices$/);
    await expect(page.getByTestId("field-prices.tibber_token")).toBeVisible();
  });
});

test.describe("EMS unreachable banner outside dashboard (#369 NAV-03)", () => {
  test("shows on Manage and Insights while core APIs fail, then clears on recovery", async ({
    page,
  }) => {
    const reachable = { value: false };
    await mockCoreReachability(page, reachable);

    await page.goto("/#manage");
    const banner = page.getByTestId("alert-ems_unreachable");
    await expect(banner).toBeVisible();
    await expect(banner).toContainText("niet bereikbaar");

    await page.getByTestId("nav-insights").click();
    await expect(page.getByTestId("insights")).toBeVisible();
    await expect(page.getByTestId("alert-ems_unreachable")).toBeVisible();

    reachable.value = true;
    await page.getByTestId("nav-manage").click();
    await expect(page.getByTestId("alert-ems_unreachable")).toHaveCount(0);
  });

  test("shows on Trading and Car while core APIs fail", async ({ page }) => {
    await mockCoreReachability(page, { value: false });
    await page.goto("/#trading");
    await expect(page.getByTestId("trading-view")).toBeVisible();
    await expect(page.getByTestId("alert-ems_unreachable")).toBeVisible();

    await page.getByTestId("nav-car").click();
    await expect(page.getByTestId("alert-ems_unreachable")).toBeVisible();
  });
});

test.describe("Audit load error (#369 AUD-01)", () => {
  test("keeps the filter visible with retry when /api/audit fails", async ({ page }) => {
    let auditCalls = 0;
    await page.route("**/api/audit**", (route) => {
      auditCalls += 1;
      if (auditCalls < 3) {
        return route.fulfill({ status: 500, contentType: "application/json", body: '{"detail":"down"}' });
      }
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          entries: [{ id: 1, ts: "2026-06-01T12:00:00Z", category: "config_change", summary: "OK", detail: {} }],
        }),
      });
    });
    await page.goto("/#manage/audit");
    const filter = page.getByTestId("audit-filter");
    await expect(filter).toBeVisible();
    await expect(page.getByTestId("audit-error")).toBeVisible();
    await filter.selectOption("battery_decision");
    await expect(filter).toHaveValue("battery_decision");
    await expect(page.getByTestId("audit-error")).toBeVisible();
    await page.getByTestId("audit-retry").click();
    await expect(page.getByTestId("audit-list")).toContainText("OK");
    await expect(page.getByTestId("audit-error")).toHaveCount(0);
  });
});

test.describe("Settings section hash (#368)", () => {
  test("opening Control & safety sets #manage/settings/control and survives reload", async ({
    page,
  }) => {
    await page.goto("/#manage");
    await page.getByTestId("topic-admin").click();
    await page.getByTestId("group-control").click();
    await expect(page).toHaveURL(/#manage\/settings\/control$/);
    await expect(page.getByRole("heading", { name: "Bediening & veiligheid" })).toBeVisible();
    await page.reload();
    await expect(page).toHaveURL(/#manage\/settings\/control$/);
    await expect(page.getByRole("heading", { name: "Bediening & veiligheid" })).toBeVisible();
    await expect(page.getByTestId("topic-admin")).toHaveAttribute("aria-current", "page");
  });

  test("a copied #manage/settings/ev URL opens the Car section", async ({ page }) => {
    await page.goto("/#manage/settings/ev");
    await expect(page.getByTestId("settings")).toBeVisible();
    await expect(page.getByTestId("topic-vehicle")).toHaveAttribute("aria-current", "page");
    await expect(page.getByRole("heading", { level: 2, name: "Accustand en laadadvies", exact: true })).toBeVisible();
    await expect(page.getByRole("heading", { level: 3, name: "Accustand auto", exact: true })).toBeVisible();
    await expect(page.getByTestId("field-ev.advice_enabled")).toBeVisible();
  });

  test("switching sections pushes history so browser back shows the previous section", async ({
    page,
  }) => {
    await page.goto("/#manage");
    await page.getByTestId("topic-admin").click();
    await page.getByTestId("group-control").click();
    await expect(page).toHaveURL(/#manage\/settings\/control$/);
    await page.getByTestId("topic-storage").click();
    await page.getByTestId("group-planner").click();
    await expect(page).toHaveURL(/#manage\/settings\/planner$/);
    await expect(page.getByRole("heading", { name: "Planner-economie" })).toBeVisible();
    await page.goBack();
    await expect(page.getByTestId("hub-storage")).toBeVisible();
    await page.goBack();
    await expect(page).toHaveURL(/#manage\/settings\/control$/);
    await expect(page.getByRole("heading", { name: "Bediening & veiligheid" })).toBeVisible();
    await expect(page.getByTestId("topic-admin")).toHaveAttribute("aria-current", "page");
  });

  test("Inrichten, Car and System deep links open the section and set the hash", async ({ page }) => {
    await page.goto("/#manage/settings/battery");
    await expect(page.getByTestId("settings")).toBeVisible();
    await expect(page.getByTestId("topic-storage")).toHaveAttribute("aria-current", "page");
    await expect(page.getByRole("heading", { name: "Capaciteit en reserves", exact: true })).toBeVisible();
    await expect(page).toHaveURL(/#manage\/settings\/battery$/);

    await page.goto("/#manage");
    await page.getByTestId("topic-storage").click();
    await page.getByTestId("group-battery").click();
    await expect(page).toHaveURL(/#manage\/settings\/battery$/);
    await expect(page.getByTestId("topic-storage")).toHaveAttribute("aria-current", "page");
    await expect(page.getByRole("heading", { name: "Capaciteit en reserves", exact: true })).toBeVisible();

    await page.goto("/#setup");
    await page.getByTestId("setup-btn-battery").click();
    await expect(page.getByTestId("setup-battery-wizard")).toBeVisible();
    await expect(page.getByTestId("setup-battery-ip")).toBeVisible();
    await expect(page).toHaveURL(/#setup$/);

    await page.goto("/#car");
    await page.locator(".ride-settings > summary").click();
    await page.getByTestId("car-config-settings-link").click();
    await expect(page).toHaveURL(/#manage\/settings\/ev$/);
    await expect(page.getByTestId("topic-vehicle")).toHaveAttribute("aria-current", "page");

    await page.route("**/api/accuracy**", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          solar: { bias_w: -12, n_slots: 10 },
          load: { mape_pct: 8, n_hours: 10 },
          plan_execution: { hit_rate_pct: 90, n_deadlines: 4 },
          health: {
            solar: "warn",
            load: "ok",
            plan_execution: "ok",
            notes: ["Solar forecast bias is beyond 25% of typical output over the last 14 days."],
          },
        }),
      }),
    );
    await page.goto("/#manage/system");
    await page.getByTestId("health-action-link-solar").click();
    await expect(page).toHaveURL(/#manage\/settings\/planner$/);
    await expect(page.getByTestId("topic-storage")).toHaveAttribute("aria-current", "page");
    await expect(page.getByTestId("field-planner.solar_confidence")).toBeVisible();
  });

  test("mobile browser back from a section shows the section list", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/#manage");
    await expect(page.getByTestId("settings")).toHaveAttribute("data-mobile", "list");
    await expect(page.getByTestId("settings-back")).toBeHidden();
    await page.getByTestId("topic-admin").click();
    await page.getByTestId("group-control").click();
    await expect(page).toHaveURL(/#manage\/settings\/control$/);
    await expect(page.getByTestId("settings")).toHaveAttribute("data-mobile", "section");
    await expect(page.locator(".task-parent")).toBeVisible();
    await page.goBack();
    await expect(page.getByTestId("hub-admin")).toBeVisible();
    await page.goBack();
    await expect(page).toHaveURL(/#manage$/);
    await expect(page.getByTestId("settings")).toHaveAttribute("data-mobile", "list");
    await expect(page.getByTestId("topic-admin")).toBeVisible();
    await expect(page.getByTestId("settings-back")).toBeHidden();
    await expect(page.getByRole("heading", { name: "Bediening & veiligheid" })).toBeHidden();
  });

  test("an unknown section id opens the first section; manage routes stay put", async ({ page }) => {
    await page.goto("/#manage/settings/not-a-real-section");
    await expect(page).toHaveURL(/#manage\/settings\/not-a-real-section$/);
    await expect(page.getByTestId("settings-error")).toHaveCount(0);
    await expect(page.getByTestId("topic-admin")).toHaveAttribute("aria-current", "page");
    await expect(page.getByRole("heading", { name: "Installatiestatus" })).toBeVisible();

    await page.goto("/#manage");
    await expect(page).toHaveURL(/#manage$/);
    await expect(page.getByTestId("settings")).toBeVisible();

    await page.goto("/#manage/system");
    await expect(page).toHaveURL(/#manage\/system$/);
    await expect(page.getByTestId("system")).toBeVisible();

    await page.goto("/#manage/audit");
    await expect(page).toHaveURL(/#manage\/audit$/);
    await expect(page.getByTestId("audit")).toBeVisible();
  });
});
