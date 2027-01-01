import { expect, test } from "./test";

// SPEC §9.1: Dutch + English, picked per user in Manage → Profile and saved to the profile.
// The app server is shared across specs (workers: 1), so this spec restores the admin's profile to
// "no language chosen" (null) — the state it started in — so later specs keep testing detection.
test.describe("UI language (profile)", () => {
  test.afterEach(async ({ request }) => {
    await request.patch("/api/auth/me/preferences", { data: { language: null } });
  });

  test("switching to English relabels the app and is saved to the profile", async ({ page, request }) => {
    await page.goto("/#manage/profile");
    await expect(page.getByTestId("profile")).toBeVisible();
    await expect(page.getByTestId("nav-manage")).toHaveText("Instellingen");
    await expect(page.locator("html")).toHaveAttribute("lang", "nl");

    // click (not check): the switch remounts the app, so the old radio never reports checked.
    await page.getByRole("radio", { name: "English" }).click();
    await expect(page.getByTestId("nav-manage")).toHaveText("Settings");
    await expect(page.getByTestId("nav-insights")).toHaveText("Insights");
    await expect(page.getByTestId("manage-panel")).toHaveAccessibleName("Profile");
    await expect(page.locator("html")).toHaveAttribute("lang", "en");

    const me = await (await request.get("/api/auth")).json();
    expect(me.user.language).toBe("en");

    // A saved profile choice is not written to this browser (shared devices keep their own
    // language), yet a reload still comes up English because the profile is adopted.
    expect(await page.evaluate(() => localStorage.getItem("ems.lang"))).not.toBe("en");
    await page.reload();
    await expect(page.getByTestId("nav-manage")).toHaveText("Settings");

    // The journey screens follow: Home tiles and Insights read English.
    await page.goto("/#dashboard");
    await expect(page.getByTestId("outcome-savings")).toContainText("Saved");
    await page.getByTestId("nav-insights").click();
    await expect(page.getByTestId("insights")).toContainText("How well your system did");
  });

  test("profile tab is reachable by hash and keeps a 44px target", async ({ page }) => {
    await page.goto("/#manage/profile");
    const opt = page.locator(".seg-option").first();
    const box = await opt.boundingBox();
    expect(box?.height ?? 0).toBeGreaterThanOrEqual(44);
  });
});
