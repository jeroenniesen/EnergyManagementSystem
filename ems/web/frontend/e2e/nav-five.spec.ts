import { expect, test } from "@playwright/test";

// Five everyday destinations. Management and notifications remain separately accessible.
test.describe("Five-item navigation", () => {
  test("five everyday destinations keep Help selected", async ({ page }) => {
    await page.goto("/");
    const nav = page.getByRole("navigation", { name: "Weergaven" });
    await expect(nav.getByRole("button")).toHaveCount(5);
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

  test("Activity opens the existing log and preserves browser history", async ({ page }) => {
    await page.goto("/#car");
    await expect(page.getByTestId("nav-chat")).toBeVisible();
    await page.getByTestId("nav-activity").click();
    await expect(page).toHaveURL(/#manage\/audit$/);
    await expect(page.getByTestId("audit")).toBeVisible();
    await expect(page.getByTestId("nav-activity")).toHaveAttribute("aria-current", "page");
    await expect(page.getByTestId("manage-tab-audit")).toHaveAttribute("aria-selected", "true");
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
