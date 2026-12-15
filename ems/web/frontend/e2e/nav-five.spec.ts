import { expect, test } from "@playwright/test";

// UX review PR 8 — five nav items; since the Insights redesign (2026-12-13) Kansen lives inside
// Inzichten, so four. Trading lives under Inzichten, Inrichten under Beheer, Chat is a floating
// button; the old hashes keep working.
test.describe("Five-item navigation", () => {
  test("the main nav has exactly four items and chat floats", async ({ page }) => {
    await page.goto("/");
    const nav = page.getByRole("navigation", { name: "Weergaven" });
    await expect(nav.getByRole("button")).toHaveCount(4);
    await expect(page.getByTestId("nav-opportunities")).toHaveCount(0);
    await expect(nav.getByRole("button", { name: "Vandaag" })).toHaveAttribute("aria-current", "page");
    await expect(page.getByTestId("nav-trading")).toHaveCount(0);
    await expect(page.getByTestId("nav-setup")).toHaveCount(0);
    await page.getByTestId("nav-chat").click();
    await expect(page).toHaveURL(/#chat$/);
    await expect(page.getByTestId("chat")).toBeVisible();
    // On Chat itself the floating button steps aside; the main nav marks nothing current.
    await expect(page.getByTestId("nav-chat")).toHaveCount(0);
    await expect(nav.locator("[aria-current='page']")).toHaveCount(0);
  });

  test("the floating chat button has its own landmark and stays off Auto (save bar)", async ({ page }) => {
    await page.goto("/");
    await expect(page.getByRole("complementary", { name: "Stel een vraag" }).getByTestId("nav-chat")).toBeVisible();
    await page.goto("/#car");
    await expect(page.getByTestId("nav-chat")).toHaveCount(0);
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
    // No floating chat over Beheer's fixed save bar.
    await expect(page.getByTestId("nav-chat")).toHaveCount(0);
  });

  test("a cold load of #setup opens Beheer on the Inrichten tab", async ({ page }) => {
    await page.goto("/#setup");
    await expect(page.getByTestId("manage-tab-setup")).toHaveAttribute("aria-selected", "true");
    await expect(page.getByTestId("setup-checklist")).toBeVisible();
    await expect(page.getByTestId("nav-manage")).toHaveAttribute("aria-current", "page");
  });
});
