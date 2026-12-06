import { expect, test } from "@playwright/test";

// SPEC §9.1: Dutch + English, picked per user in Manage → Profile and saved to the profile.
// The app server is shared across specs (workers: 1), so this spec always restores Dutch.
test.describe("UI language (profile)", () => {
  test.afterEach(async ({ request }) => {
    await request.patch("/api/auth/me/preferences", { data: { language: "nl" } });
  });

  test("switching to English relabels the app and is saved to the profile", async ({ page, request }) => {
    await page.goto("/#manage/profile");
    await expect(page.getByTestId("profile")).toBeVisible();
    await expect(page.getByTestId("nav-manage")).toHaveText("Beheer");
    await expect(page.locator("html")).toHaveAttribute("lang", "nl");

    // click (not check): the switch remounts the app, so the old radio never reports checked.
    await page.getByRole("radio", { name: "English" }).click();
    await expect(page.getByTestId("nav-manage")).toHaveText("Manage");
    await expect(page.getByTestId("nav-insights")).toHaveText("Insights");
    await expect(page.getByTestId("manage-tab-profile")).toHaveText("Profile");
    await expect(page.locator("html")).toHaveAttribute("lang", "en");

    const me = await (await request.get("/api/auth")).json();
    expect(me.user.language).toBe("en");

    // A fresh page load (new browser storage not needed — the profile wins) stays English.
    await page.evaluate(() => localStorage.removeItem("ems.lang"));
    await page.reload();
    await expect(page.getByTestId("nav-manage")).toHaveText("Manage");
  });

  test("profile tab is reachable by hash and keeps a 44px target", async ({ page }) => {
    await page.goto("/#manage/profile");
    const opt = page.locator(".seg-option").first();
    const box = await opt.boundingBox();
    expect(box?.height ?? 0).toBeGreaterThanOrEqual(44);
  });
});
