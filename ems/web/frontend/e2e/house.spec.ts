import { expect, test } from "./test";

// The shared test token is operate-only. Installation changes require a local admin.
test.beforeEach(async ({ page, request }) => {
  const login = await request.post("/api/auth/login", {
    data: { username: "e2e-admin", password: "e2e-password-1234" },
  });
  expect(login.ok()).toBeTruthy();
  const { token } = await login.json();
  await page.context().setExtraHTTPHeaders({});
  await page.addInitScript((t) => localStorage.setItem("ems.token", t), token);
});

for (const width of [390, 1440]) {
  test(
    "House settings keep edits and isolate incomplete drafts at " + width,
    async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      const node = {
        id: "grid",
        kind: "grid",
        location: "",
        name: "",
        parent: "",
        source: "grid",
        witness: "",
        balancing: false,
        group: false,
        external: false,
        phase: "unknown",
        scope: "",
        limits: {},
      };
      const initial = {
        nodes: [node],
        heating: "unknown",
        water: "unknown",
        comfort: "",
      };
      const actions: string[] = [];
      await page.route("**/api/settings/house", async (route) => {
        const body = route.request().postDataJSON();
        if (body) actions.push(body.action);
        const layout = body?.layout ?? initial;
        await route.fulfill({
          json: {
            layout,
            draft: body?.action === "draft",
            active: initial,
            revision: 0,
            editable: true,
            power: { grid: 7000 },
            labels: {},
            fuse: "3x25",
            report: {
              total: null,
              residual: {},
              issues: [{ code: "missing", node: layout.nodes.at(-1).id }],
            },
          },
        });
      });
      await page.goto("/#manage/settings/house");
      const editor = page.getByTestId("house-editor");
      await expect(editor).toBeVisible();
      await editor
        .getByRole("button", { name: /Draw a part|Onderdeel tekenen/i })
        .click();
      await editor
        .locator(".hh-options, .hh-editor")
        .getByRole("button", { name: /Submeter|Tussenmeter/i })
        .click();
      await editor.getByRole("textbox", { name: /Name|Naam/i }).fill("Garage");
      await editor
        .getByRole("button", { name: /Check layout|Controleer indeling/i })
        .click();
      await expect(editor.getByText(/Je hebt de indeling gewijzigd|You changed the layout/).filter({ visible: true })).toHaveCount(1);
      await expect(editor.locator(".hh-warning")).toContainText("Garage");
      await expect(
        editor.getByRole("button", {
          name: /Confirm layout|Indeling bevestigen/i,
        }),
      ).toHaveCount(0);
      await editor
        .getByRole("button", { name: /Save draft|Concept bewaren/i })
        .click();
      await expect(page.locator(".toast")).toContainText(
        /Draft saved|Concept bewaard/i,
      );
      await expect(
        editor.getByRole("button", { name: /Garage/ }),
      ).toBeVisible();
      expect(actions).toEqual(["preview", "draft"]);
      expect(
        await editor.evaluate((el) => el.scrollWidth - el.clientWidth),
      ).toBeLessThanOrEqual(2);
    },
  );
}

test("House preview checks a real local admin session without saving", async ({ page }) => {
  await page.goto("/#manage/settings/house");
  const editor = page.getByTestId("house-editor");
  await expect(
    editor.getByRole("button", { name: /Add device|Apparaat toevoegen/i }),
  ).toBeVisible();
  await expect(page.getByTestId("field-control.grid_fuse")).toHaveCount(0);
  await page.goto("/#manage/settings/grid");
  const grid = page.getByTestId("settings");
  await expect(page.getByTestId("house-connection")).toBeVisible();
  const fuse = grid.getByTestId("field-control.grid_fuse").locator("select");
  const original = await fuse.inputValue();
  await fuse.selectOption("custom");
  await expect(grid.getByTestId("field-control.grid_limit_w")).toBeVisible();
  await expect(grid.getByTestId("field-ev.circuit_a")).toBeVisible();
  await fuse.selectOption(original);
  await page.goBack();
  await expect(editor).toBeVisible();
  const result = page.waitForResponse(
    (r) =>
      r.url().endsWith("/api/settings/house") &&
      r.request().method() === "POST",
  );
  await editor
    .getByRole("button", { name: /Check layout|Controleer indeling/i })
    .click();
  const response = await result;
  expect(response.ok()).toBeTruthy();
  expect(response.request().postDataJSON().action).toEqual("preview");
  await expect(
    editor.getByRole("heading", {
      name: /Check your layout|Controleer je indeling/i,
    }),
  ).toBeVisible();
});

test("a linked Peblar stays manageable and can be disconnected", async ({ page }) => {
  let linked = true;
  const real = page.waitForResponse("**/api/settings/house");
  await page.goto("/#manage/settings/house");
  const data = await (await real).json();
  await page.route("**/api/settings/house", async (route) => {
    await route.fulfill({ json: { ...data, editable: true, commissioning: true, peblar: {
      source: "local", revision: 1, ip: linked ? "192.168.10.77" : null, state: linked ? "unplugged" : null } } });
  });
  await page.route("**/api/settings/house/peblar", (route) => {
    expect(route.request().postDataJSON()).toEqual({ action: "disconnect", revision: 1 });
    linked = false;
    return route.fulfill({ json: { ok: true } });
  });
  await page.reload();
  const panel = page.locator(".hh-peblar");
  await panel.getByRole("button", { name: /Manage|Beheren/ }).click();
  await expect(panel.locator("input[type=password]")).toHaveValue("");
  page.once("dialog", (dialog) => dialog.accept());
  await panel.getByRole("button", { name: /Disconnect|Ontkoppelen/ }).click();
  await expect(page.getByTestId("house-editor")).toBeVisible();
  await expect(panel).toHaveCount(0);
});

for (const width of [360, 1440]) {
  test(
    "Read tower settings before prefilling capacity at " + width,
    async ({ page }) => {
      await page.setViewportSize({ width, height: 820 });
      await page.route("**/api/settings/house", async (route) => {
        if (route.request().method() === "POST") {
          expect(route.request().postDataJSON()).toEqual({
            action: "battery_preview",
          });
          return route.fulfill({
            json: {
              towers: [
                {
                  ip: "192.168.10.21",
                  role: "none",
                  capacity_kwh: 5.4,
                  soc_pct: 0,
                  ac_limit_w: 1800,
                },
              ],
              total_kwh: 5.4,
              ems: {
                usable_kwh: 10.8,
                max_charge_w: 1800,
                max_discharge_w: 1800,
                min_reserve_soc: 5,
              },
            },
          });
        }
        const response = await route.fetch();
        await route.fulfill({
          json: {
            ...(await response.json()),
            editable: true,
            commissioning: true,
            peblar: { source: "local", revision: 0 },
          },
        });
      });
      await page.goto("/#manage/settings/house");
      await page
        .getByRole("button", {
          name: /Draw a part|Onderdeel tekenen/i,
        })
        .click();
      await page
        .locator(".hh-options")
        .getByRole("button", { name: /Home battery|Thuisaccu/ })
        .click();
      const panel = page.locator(".hh-devices");
      await expect(panel).toContainText("5.4 kWh");
      await expect(panel).toContainText("10.8 kWh");
      await panel.locator("summary").click();
      await expect(panel).toContainText("1800 W");
      expect(
        await panel.evaluate((el) => el.scrollWidth - el.clientWidth),
      ).toBeLessThanOrEqual(2);
      await panel.getByRole("checkbox").check();
      await panel
        .getByRole("button", { name: /Fill in capacity|Capaciteit invullen/ })
        .click();
      await expect(
        page.getByTestId("field-battery.usable_kwh").locator("input"),
      ).toHaveValue("5.4");
    },
  );
}
