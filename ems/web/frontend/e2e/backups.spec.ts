import type { Page } from "@playwright/test";
import { expect, test } from "./test";

const overview = {
  backups: [{ name: "ems-20261223.sqlite", bytes: 5e7, made_at: "2026-12-23T02:00:00Z" }],
  free_bytes: 5e9,
};

/** Opens Manage → System with a daily backup, and answers the restore and the restart as given. */
async function confirmRestore(
  page: Page, restore: { status: number; json: object }, restart: { status: number; json: object },
) {
  const calls: string[] = [];
  await page.route("**/api/backups", route => route.fulfill({ json: overview }));
  await page.route("**/api/backups/restore", route => {
    calls.push(`restore ${route.request().postData()}`);
    return route.fulfill(restore);
  });
  await page.route("**/api/system/restart", route => {
    calls.push("restart");
    return route.fulfill(restart);
  });
  await page.goto("/#manage/system");
  await page.getByTestId("backup-restore").click();
  await expect(page.getByTestId("backup-confirm")).toContainText("kijkt EMS alleen mee");
  expect(calls).toEqual([]);
  await page.getByTestId("backup-confirm-yes").click();
  return calls;
}

test("restoring asks first and explains a battery that is busy", async ({ page }) => {
  const calls = await confirmRestore(page, { status: 200, json: { prepared: true } },
    { status: 409, json: { reason: "last_action_not_auto" } });
  await expect(page.getByTestId("backups")).toContainText("Lukt herstarten niet");
  expect(calls).toEqual([`restore ${JSON.stringify({ name: "ems-20261223.sqlite" })}`, "restart"]);
});

test("a prepared restore is shown after a reload and can be dropped", async ({ page }) => {
  let dropped = false;
  await page.route("**/api/backups", route => route.fulfill({ json: { ...overview, prepared: true } }));
  await page.route("**/api/backups/restore", route => {
    dropped = route.request().method() === "DELETE";
    return route.fulfill({ json: { prepared: false } });
  });
  await page.goto("/#manage/system");
  await expect(page.getByTestId("backups")).toContainText("Er staat een back-up klaar");
  await page.getByTestId("backup-cancel").click();
  await expect(page.getByTestId("backup-restore")).toBeVisible();
  expect(dropped).toBe(true);
});

test("a backup that cannot be restored says why and does not restart", async ({ page }) => {
  const calls = await confirmRestore(page, { status: 422, json: { reason: "newer_version" } },
    { status: 202, json: {} });
  await expect(page.getByTestId("backups").getByRole("alert")).toContainText("nieuwere versie");
  expect(calls).toHaveLength(1);
});

test("without a supervisor the owner restarts EMS", async ({ page }) => {
  await confirmRestore(page, { status: 200, json: { prepared: true } },
    { status: 409, json: { reason: "not_supervised" } });
  await expect(page.getByTestId("backups")).toContainText("./scripts/restart.sh");
});

test("the backup card fits a phone", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 800 });
  await page.route("**/api/backups", route => route.fulfill({ json: overview }));
  await page.goto("/#manage/system");
  const box = await page.getByTestId("backups").boundingBox();
  expect(box!.x + box!.width).toBeLessThanOrEqual(320);
});
