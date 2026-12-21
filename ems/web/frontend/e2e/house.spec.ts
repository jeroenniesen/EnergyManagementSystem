import { expect, test } from "@playwright/test";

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
        .getByRole("button", { name: /Add meter|Meter of apparaat/i })
        .click();
      await editor
        .getByRole("button", { name: /Submeter|Tussenmeter/i })
        .click();
      await editor.getByRole("textbox", { name: /Name|Naam/i }).fill("Garage");
      await editor
        .getByRole("button", { name: /Check layout|Controleer indeling/i })
        .click();
      await expect(editor.locator(".hh-warning")).toContainText("Garage");
      await expect(
        editor.getByRole("button", {
          name: /Confirm layout|Indeling bevestigen/i,
        }),
      ).toHaveCount(0);
      await editor
        .getByRole("button", { name: /Save draft|Concept bewaren/i })
        .click();
      await expect(editor.locator(".hh-state")).toContainText(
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

test("House preview checks a real local admin session without saving", async ({
  page,
  request,
}) => {
  const login = await request.post("/api/auth/login", {
    data: { username: "e2e-admin", password: "e2e-password-1234" },
  });
  expect(login.ok()).toBeTruthy();
  const { token } = await login.json();
  await page.context().setExtraHTTPHeaders({});
  await page.addInitScript((t) => localStorage.setItem("ems.token", t), token);
  await page.goto("/#manage/settings/house");
  const editor = page.getByTestId("house-editor");
  await expect(
    editor.getByRole("button", { name: /Add meter|Meter of apparaat/i }),
  ).toBeVisible();
  const grid = page.getByTestId("house-connection");
  await grid.locator("summary").click();
  const fuse = grid.getByTestId("field-control.grid_fuse").locator("select");
  const original = await fuse.inputValue();
  await fuse.selectOption("custom");
  await expect(grid.getByTestId("field-control.grid_limit_w")).toBeVisible();
  await expect(grid.getByTestId("field-ev.circuit_a")).toBeVisible();
  await fuse.selectOption(original);
  await grid.locator("summary").click();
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

for (const width of [390, 1440]) {
  test(
    "Peblar tests before connecting and forgets the token at " + width,
    async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      let linked = false;
      let attempts = 0;
      await page.route("**/api/settings/house", async (route) => {
        const response = await route.fetch();
        const data = await response.json();
        await route.fulfill({
          json: {
            ...data,
            editable: true,
            peblar: {
              source: "local",
              revision: linked ? 1 : 0,
              ip: linked ? "192.168.10.77" : null,
              state: linked ? "unplugged" : null,
            },
          },
        });
      });
      await page.route("**/api/settings/house/peblar", async (route) => {
        attempts++;
        const body = route.request().postDataJSON();
        if (body.action === "disconnect") {
          expect(body).toEqual({ action: "disconnect", revision: 1 });
          linked = false;
        } else {
          expect(body.ip).toBe("192.168.10.77");
          expect(body.token).toBe("t".repeat(64));
          if (!body.observe) return route.fulfill({ status: 412, json: {} });
          linked = true;
        }
        await route.fulfill({ json: { ok: true } });
      });
      await page.goto("/#manage/settings/house");
      const panel = page.locator(".hh-peblar");
      const connect = panel.getByRole("button", {
        name: /Connect charger|Laadpaal koppelen/,
      });
      await connect.click();
      await panel.locator("input[type=text]").fill("192.168.10.77");
      const token = panel.locator("input[type=password]");
      await token.fill("t".repeat(64));
      const submit = panel.getByRole("button", {
        name: /Test and connect|Testen en koppelen/,
      });
      await submit.click();
      await expect(panel.getByRole("alert")).toBeVisible();
      await expect(submit).toBeDisabled();
      await panel.getByRole("checkbox").check();
      await submit.click();
      await expect(panel).toContainText("192.168.10.77");
      await panel.getByRole("button", { name: /Manage|Beheren/ }).click();
      await expect(token).toHaveValue("");
      expect(
        await panel.evaluate((el) => el.scrollWidth <= el.clientWidth + 1),
      ).toBe(true);
      page.once("dialog", (dialog) => dialog.accept());
      await panel
        .getByRole("button", { name: /Disconnect|Ontkoppelen/ })
        .click();
      await expect(connect).toBeVisible();
      expect(attempts).toBe(3);
    },
  );
}
