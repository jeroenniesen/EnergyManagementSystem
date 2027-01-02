import { expect, test } from "./test";

test("review a signed version, keep the selected time across rotation and cancel", async ({ page }) => {
  const snapshot = {
    version: "1.0.0",
    zone: "Europe/Amsterdam",
    fresh: true,
    managed: true,
    nightly: true,
    tibber: true,
    alerts: false,
    pending: false,
    can_manage: true,
    watching: true,
    health: "healthy",
    phase: "idle",
    available: "1.0.1",
    trusted: true,
    enabled: true,
    revision: 3,
    sequence: "9223372036854775806",
    planned: 0,
    observed: Math.floor(Date.now() / 1000),
    receipt: { id: "", accepted: false },
    events: [{ code: "healthy", at: Math.floor(Date.now() / 1000) }],
  };
  const writes: string[] = [];
  await page.route("**/api/system/software", (route) => route.fulfill({ json: snapshot }));
  await page.route("**/api/system/software/approval", (route) => {
    const body = route.request().postDataJSON();
    expect(body.sequence).toBe(snapshot.sequence);
    expect(body.revision).toBe(snapshot.revision);
    expect(body.confirmed).toBe(true);
    writes.push(body.action);
    snapshot.planned = body.at;
    snapshot.phase = body.at ? "scheduled" : "idle";
    snapshot.revision++;
    snapshot.receipt = { id: "test-" + snapshot.revision, accepted: true };
    return route.fulfill({ status: 202, json: { ticket: snapshot.receipt.id } });
  });
  const button = (name: string) => page.getByRole("button", { name, exact: true });
  await page.goto("/#system");
  await button("Update bekijken").click();
  await button("Inplannen").click();
  const field = page.locator('dialog input[type="datetime-local"]');
  const date = await field.inputValue();
  await page.setViewportSize({ width: 350, height: 710 });
  await expect(field).toHaveValue(date);
  await button("Planning bevestigen").click();
  await button("Planning annuleren").click();
  await button("Ja, planning annuleren").click();
  await expect(button("Update bekijken")).toBeVisible();
  await button("Herstel").click();
  await expect(page.locator(".sw-details").getByText("EMS gereed")).toBeVisible();
  for (const blocked of [{ can_manage: false }, { can_manage: true, watching: false }]) {
    Object.assign(snapshot, blocked);
    await page.reload();
    await button("Update bekijken").click();
    await expect(page.getByRole("dialog")).toBeVisible();
    await expect(button("Nu bijwerken")).toHaveCount(0);
    await expect(button("Inplannen")).toHaveCount(0);
  }
  expect(writes).toEqual(["schedule", "cancel"]);
});
