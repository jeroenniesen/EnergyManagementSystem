import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "./test";

test.beforeEach(async ({ page, request }) => {
  const login = await request.post("/api/auth/login", {
    data: { username: "e2e-admin", password: "e2e-password-1234" },
  });
  const { token } = await login.json();
  await page.context().setExtraHTTPHeaders({});
  await page.addInitScript((t) => localStorage.setItem("ems.token", t), token);
});

const w = (nl: string, en = nl) => ({ nl, en });
const entity = (key: string, nl: string, value: number | null, unit = "W", extra = false, text: unknown = null) => ({
  key, name: w(nl), unit, extra, value, text, estimated: false,
  state: value == null && !text ? "missing" : "fresh", at: "2027-01-01T12:00:00Z",
});
const device = (id: string, kind: string, name: string, entities: unknown[], more = {}) => ({
  id, kind, name: w(name), brand: "HomeWizard", model: "", room: "", state: "fresh",
  entities, parts: [], settings: [], actions: [], ...more,
});
const overview = {
  demo: false, editable: true, appliances_pending: false,
  devices: [
    device("grid", "grid", "Slimme meter", [entity("power", "Vermogen", -420), entity("voltage_l1", "Spanning fase 1", 231, "V", true)]),
    device("solar", "solar", "Zonnepanelen", [entity("power", "Vermogen", null)], { state: "missing" }),
    device("plug-a", "plug", "Droger op zolder met een lange naam", [entity("power", "Vermogen", 85), entity("switch", "Schakelaar", null, "", true, w("Aan", "On"))], {
      brand: "Shelly", plug: "a", purpose: "appliance", switching: false, guard: "direct", appliance: "lamp",
      settings: [{ key: "power_on_state", name: w("Na stroomuitval"), value: "restore", confirm: "off", allowed: true,
        options: [{ key: "restore", name: w("Laatste stand") }, { key: "off", name: w("Uit") }] }],
      actions: [{ key: "turn_off", name: w("Zet uit"), confirm: true, allowed: true }],
    }),
  ],
};
/** What the server answers after a plug was switched. */
function flip(plug: Record<string, unknown>, on: boolean) {
  plug.entities = (plug.entities as { key: string }[]).map((e) => e.key === "switch"
    ? entity("switch", "Schakelaar", null, "", true, on ? w("Aan", "On") : w("Uit", "Off")) : e);
  plug.actions = [{ key: on ? "turn_off" : "turn_on", name: w(on ? "Zet uit" : "Zet aan"), confirm: true, allowed: true,
    ask: plug.guard === "ask" }];
}
const roles = {
  available: true, editable: true, leading: false, pending: false,
  chosen: { leading: false, solar: ["meter"], ev: ["meter"] },
  evidence: { since: "2027-01-01T12:00:00Z", hours: 5, min_days: 7, min_hours: 160, last_difference: null,
    checks: { days: false, hours: false, outage: false, restart: true }, passed: false },
};

for (const [width, scheme] of [[390, "light"], [1440, "dark"]] as const) {
  test(`every device opens the same way and a plug switches in the list at ${width} in ${scheme}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.emulateMedia({ colorScheme: scheme });
    const answer = structuredClone(overview) as { devices: Record<string, unknown>[] };
    const plug = answer.devices[2];
    await page.route("**/api/devices", (r) => r.fulfill({ json: answer }));
    await page.route("**/api/roles", (r) => r.fulfill({ json: roles }));
    const sent: Record<string, unknown>[] = [];
    await page.route("**/api/settings/plugs/command", (r) => {
      const body = r.request().postDataJSON();
      sent.push(body);
      if (body.allow) plug.switching = true;
      flip(plug, body.action === "turn_on");
      return r.fulfill({ json: { ok: true } });
    });
    // An old bookmark opens the same list.
    await page.goto("/#manage/settings/devices");
    const list = page.getByTestId("house-editor");
    await expect(list.locator('[data-device="grid"]')).toContainText("Teruglevering 420 W");
    await expect(list.locator('[data-device="solar"]')).toContainText("Geen meting");
    const toggle = list.getByRole("switch", { name: /Droger op zolder/ }).first();
    const ask = page.getByRole("dialog");
    const axe = async (...parts: string[]) => {
      const scan = new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa"]);
      parts.forEach((part) => scan.include(part));
      expect((await scan.analyze()).violations).toEqual([]);
    };
    // The first tap asks once for permission, and No changes nothing.
    await toggle.click();
    await expect(ask).toContainText("Mag EMS Droger op zolder");
    await axe(".ps-ask");
    await ask.getByRole("button", { name: "Nee" }).click();
    await expect(toggle).toBeFocused();
    expect(sent).toEqual([]);
    await toggle.click();
    await ask.getByRole("button", { name: "Ja, en zet uit" }).click();
    await expect(toggle).toHaveAttribute("aria-checked", "false");
    // From now on one tap is enough, and it can be undone.
    await page.getByRole("button", { name: "Ongedaan maken" }).click();
    await expect(toggle).toHaveAttribute("aria-checked", "true");
    expect(sent).toEqual([
      { id: "a", action: "turn_off", confirm: true, allow: true },
      { id: "a", action: "turn_on", confirm: true },
    ]);
    await axe('[data-testid="house-editor"]');
    await list.locator('[data-device="plug-a"]').click();
    await expect(page).toHaveURL(/#manage\/settings\/house\/plug-a$/);
    const panel = page.getByTestId("device-page");
    await expect(panel.getByText("Staat aan")).toBeVisible();
    await expect(list.locator('[data-device="plug-a"]')).toBeVisible({ visible: width > 700 });
    await panel.getByText("Alle metingen").click();
    await axe('[data-testid="device-page"]');
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
    if (process.env.EMS_SHOTS) await page.screenshot({ path: `${process.env.EMS_SHOTS}/devices-${width}.png`, fullPage: true });
    await page.goBack();
    await expect(list.locator('[data-device="plug-a"]')).toBeFocused();
    await list.getByTestId("open-sources").click();
    await expect(page.getByTestId("device-roles")).toContainText("7 dagen meelopen");
    await axe('[data-testid="device-roles"]');
  });
}

test("the plugs on Vandaag switch too, and a locked or risky one is careful", async ({ page }) => {
  const kinds = [["a", "Lamp", "direct", false], ["b", "Strijkijzer", "ask", true], ["c", "Vriezer", "locked", false]] as const;
  const plugs = kinds.map(([id, name, guard, off]) => {
    const p = device("plug-" + id, "plug", name, [entity("power", "Vermogen", 20), { key: "switch" }], {
      plug: id, purpose: "appliance", switching: true, guard, appliance: id === "b" ? "iron" : "other" }) as Record<string, unknown>;
    flip(p, !off);
    return p;
  });
  await page.route("**/api/devices", (r) => r.fulfill({ json: { ...overview, devices: plugs } }));
  const sent: unknown[] = [];
  await page.route("**/api/settings/plugs/command", (r) => {
    sent.push(r.request().postDataJSON());
    return r.fulfill({ status: sent.length > 1 ? 503 : 200, json: { ok: true } });
  });
  await page.goto("/");
  const strip = page.getByTestId("destinations-plugs");
  await expect(strip.getByRole("listitem")).toHaveCount(3);
  await expect(strip.getByRole("switch")).toHaveCount(2);
  await expect(strip.getByRole("img", { name: /Op slot/ })).toBeVisible();
  await strip.getByRole("switch", { name: /Strijkijzer/ }).click();
  await expect(page.getByRole("dialog")).toContainText("wordt heet");
  await page.getByRole("button", { name: "Zet aan" }).click();
  await expect(page.getByText("Strijkijzer staat aan")).toBeVisible();
  // A refused tap says so, and the switch goes back.
  await strip.getByRole("switch", { name: /Lamp/ }).click();
  await expect(page.locator(".toast")).not.toContainText("staat");
  await expect(strip.getByRole("switch", { name: /Lamp/ })).toHaveAttribute("aria-checked", "true");
  expect(sent).toHaveLength(2);
  const { violations } = await new AxeBuilder({ page }).include('[data-testid="destinations-plugs"]').withTags(["wcag2a", "wcag2aa"]).analyze();
  expect(violations).toEqual([]);
  await strip.getByRole("link", { name: /Vriezer/ }).click();
  await expect(page.getByTestId("device-page")).toContainText("Vriezer");
});

test("an unfinished change in the layout survives looking at another device", async ({ page }) => {
  await page.goto("/#manage/settings/house");
  const editor = page.getByTestId("house-editor");
  await editor.getByRole("button", { name: /Onderdeel tekenen/ }).click();
  await editor.getByRole("button", { name: /Tussenmeter/ }).click();
  const bar = editor.getByText("Je hebt de indeling gewijzigd.").filter({ visible: true });
  await expect(bar).toHaveCount(1);
  let asked = 0;
  page.on("dialog", (d) => { asked++; void d.dismiss(); });
  await page.getByTestId("house-node-grid").click();
  await expect(bar).toHaveCount(1);
  expect(asked).toBe(0);
  await editor.getByRole("button", { name: "Toch niet" }).filter({ visible: true }).click();
  await expect(bar).toHaveCount(0);
});

test("the page of a plug keeps up when permission goes off and on again", async ({ page }) => {
  const plug = device("plug-a", "plug", "Lamp", [entity("power", "Vermogen", 5), { key: "switch" }], {
    plug: "a", purpose: "appliance", platform: "shelly", appliance: "lamp", switching: true, guard: "direct" }) as Record<string, unknown>;
  flip(plug, true);
  let slow = 0;
  await page.route("**/api/devices", async (r) => {
    const json = structuredClone({ ...overview, devices: [plug] });
    if (slow) await new Promise((done) => setTimeout(done, slow));
    await r.fulfill({ json });
  });
  await page.route("**/api/plugs?*", (r) => r.fulfill({ json: { editable: true, devices: [], others: [], parents: [], kinds: [] } }));
  await page.route("**/api/settings/plugs", (r) => {
    plug.switching = r.request().postDataJSON().switching;
    return r.fulfill({ json: { ok: true } });
  });
  const sent: Record<string, unknown>[] = [];
  await page.route("**/api/settings/plugs/command", (r) => {
    const body = r.request().postDataJSON();
    sent.push(body);
    if (body.allow) plug.switching = true;
    flip(plug, body.action === "turn_on");
    return r.fulfill({ json: { ok: true } });
  });
  await page.goto("/#manage/settings/house/plug-a");
  const panel = page.getByTestId("device-page");
  const toggle = panel.getByRole("switch", { name: "Lamp aan of uit" });
  const allowed = panel.getByLabel("Aan en uit zetten in EMS");
  await allowed.click();
  await expect(allowed).not.toBeChecked();
  slow = 700;
  await toggle.click();
  await page.getByRole("button", { name: "Ja, en zet uit" }).click();
  await expect(page.getByText("Lamp staat uit")).toBeVisible();
  await expect(toggle).toHaveAttribute("aria-checked", "false", { timeout: 200 }); // also before the list is read again
  await expect(allowed).toBeChecked();
  await toggle.click();
  await expect.poll(() => sent.length).toBe(2);
  expect(sent[1]).not.toHaveProperty("allow");
});

test("back from the settings page closes a device, and a part stays open while its meter changes", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/#manage");
  const editor = page.getByTestId("house-editor");
  await editor.locator('[data-row="battery"]').click();
  await expect(page.getByTestId("device-page")).toHaveAttribute("aria-label", /accu/i);
  await page.goBack();
  await expect(page).toHaveURL(/#manage$/);
  await expect(page.getByTestId("device-page")).toHaveAttribute("aria-label", /meter/i);
  await editor.locator('[data-row="battery"]').click();
  await editor.getByLabel("Meten via").selectOption({ index: 0 });
  await expect(editor.getByLabel("Aangesloten achter")).toBeVisible();
});

test("a phone says why a layout was not saved", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 900 });
  await page.goto("/#manage/settings/house");
  const editor = page.getByTestId("house-editor");
  await editor.getByRole("button", { name: /Onderdeel tekenen/ }).click();
  await editor.getByRole("button", { name: /Tussenmeter/ }).click();
  await page.route("**/api/settings/house", (r) => r.request().method() === "POST"
    ? r.fulfill({ status: 409, json: { detail: "changed" } }) : r.fallback());
  await editor.getByRole("button", { name: "Controleer indeling" }).filter({ visible: true }).click();
  await expect(page.getByRole("alert").filter({ hasText: "elders iets gewijzigd" })).toBeVisible();
});

test("a long value never squeezes the name on a phone", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 900 });
  const charger = device("charger", "charger", "Laadpaal op de oprit", [
    entity("state", "Status", null, "", false, w("Aangesloten, wacht op de auto")), entity("power", "Vermogen", 11040)]);
  await page.route("**/api/devices", (r) => r.fulfill({ json: { ...overview, devices: [charger] } }));
  await page.goto("/#manage/settings/devices");
  const name = page.locator('[data-device="charger"] span').first();
  await expect(name).toBeVisible();
  expect((await name.boundingBox())!.width).toBeGreaterThan(80);
});

test("a plug without access is linked again from the list", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 900 });
  const lost = device("plug-a", "plug", "Droger", [entity("power", "Vermogen", null)],
    { state: "missing", access_lost: true, plug: "a", purpose: "appliance" });
  await page.route("**/api/devices", (r) => r.fulfill({ json: { ...overview, devices: [lost] } }));
  await page.route("**/api/plugs?*", (r) => r.fulfill({ json: { editable: true, others: [], house: null, other: null,
    conflict: false, parents: [], kinds: [], devices: [{ id: "a", name: "Droger", kind: "dryer", room: "", parent: "",
      platform: "shelly", purpose: "appliance", switching: false, value: null, watts: null, cost: null,
      estimated: false, partial: false, offline: true, credential_error: true, series: [] }] } }));
  const sent: Record<string, unknown>[] = [];
  await page.route("**/api/settings/plugs", (r) => {
    sent.push(r.request().postDataJSON());
    return r.fulfill({ json: { options: [] } });
  });
  await page.goto("/#manage/settings/devices");
  await page.locator('[data-device="plug-a"]').click();
  await page.getByRole("button", { name: "Opnieuw koppelen", exact: true }).click();
  await page.getByRole("button", { name: /^Shelly/ }).click();
  await expect(page.getByText("Zit de stekker in het stopcontact", { exact: false })).toBeVisible();
  expect(sent[0]).toMatchObject({ action: "discover", target: "a" });
  await page.getByRole("button", { name: "Annuleer" }).click();
  await page.getByRole("button", { name: "‹ Mijn huis" }).click();
  await expect(page.locator('[data-device="plug-a"]')).toBeVisible();
});

test("a Shelly plug asks for its password and can be replaced", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 900 });
  const sent: Record<string, unknown>[] = [];
  const plug = { id: "a", name: "Droger", kind: "dryer", room: "", parent: "", platform: "shelly", purpose: "appliance",
    switching: false, value: 85, watts: 85, cost: null, estimated: false, partial: false, offline: false, series: [] };
  await page.route("**/api/plugs?*", (r) => r.fulfill({ json: { editable: true, devices: [plug], others: [], house: 500,
    other: 415, conflict: false, parents: [], kinds: [{ id: "other", nl: "Anders", en: "Other" }] } }));
  await page.route("**/api/settings/plugs", (r) => {
    const body = r.request().postDataJSON();
    sent.push(body);
    if (body.action === "discover")
      return r.fulfill({ json: { options: [{ id: "x", name: "Plug S", watts: null, kwh: null, used: false, usable: true, locked: true, linked: "" }] } });
    if (body.action === "check")
      return r.fulfill({ json: body.password ? { watts: 90, kwh: 12 } : { password: true } });
    return r.fulfill({ json: { id: "a" } });
  });
  await page.route("**/api/devices", (r) => r.fulfill({ json: { ...overview, devices: [device("plug-a", "plug", "Droger",
    [entity("power", "Vermogen", 85)], { plug: "a", platform: "shelly", purpose: "appliance", appliance: "dryer" })] } }));
  await page.goto("/#manage/settings/house");
  await page.locator('[data-device="plug-a"]').click();
  await page.getByRole("button", { name: "Opnieuw koppelen of vervangen" }).click();
  await page.getByRole("button", { name: /^Shelly/ }).click();
  await page.getByRole("button", { name: /Plug S/ }).click();
  await page.getByLabel("Wachtwoord uit de Shelly-app").fill("geheim");
  await page.getByRole("button", { name: "Verbinden" }).click();
  await page.getByRole("button", { name: "Koppelen en geschiedenis houden" }).click();
  await expect.poll(() => sent.at(-1)).toMatchObject({ action: "relink", id: "x", target: "a" });
  expect(sent.at(-1)).not.toHaveProperty("password");
});

test("a pending source is distinct from the active one until restart", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 850 });
  await page.route("**/api/devices", (r) => r.fulfill({ json: overview }));
  let restarted = false;
  await page.route("**/api/roles", (r) => r.fulfill({ json: {
    ...roles, leading: true, pending: !restarted, ev: ["meter"],
    solar: [restarted ? "plug:a" : "meter"],
    chosen: { leading: true, solar: ["plug:a"], ev: ["meter"] },
    options: { solar: [{ key: "meter", name: "" }, { key: "plug:a", name: "Balkon" }],
      ev: [{ key: "meter", name: "" }, { key: "plug:b", name: "Teller", issue: "power_required" }] },
  } }));
  await page.goto("/#manage/settings/house/sources");
  const section = page.getByTestId("device-roles");
  await expect(section).toContainText("Nu in gebruik · De ingestelde meter");
  await expect(section).toContainText("Na herstart · Balkon");
  await expect(section.getByRole("checkbox", { name: /Teller/ })).toBeDisabled();
  restarted = true;
  await page.reload();
  await expect(section.locator("dl")).toContainText("Balkon");
  await expect(section).not.toContainText("Na herstart");
});

test("a device is set up on its own page and saves at once", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 850 });
  const sent: unknown[] = [];
  const solar = device("solar", "solar", "Zonnepanelen", [entity("power", "Vermogen", 410)], { alerts: { offline: false } });
  const washer = device("plug-a", "plug", "Was", [entity("power", "Vermogen", 85)], { plug: "a", purpose: "appliance",
    platform: "shelly", appliance: "other", switching: false, alerts: { offline: false } });
  await page.route("**/api/devices", (r) => r.fulfill({ json: { ...overview, manage: true, devices: [solar, washer] } }));
  await page.route("**/api/plugs?*", (r) => r.fulfill({ json: { editable: true, devices: [], others: [], parents: [],
    kinds: [{ id: "other", nl: "Anders", en: "Other" }, { id: "washer", nl: "Wasmachine", en: "Washer" }] } }));
  // Keep the switch request pending until the next field has rejected its input.
  let finishAlert!: () => void;
  const pendingAlert = new Promise<void>((resolve) => { finishAlert = resolve; });
  for (const url of ["**/api/settings/devices", "**/api/settings/plugs"])
    await page.route(url, async (r) => {
      const change = r.request().postDataJSON();
      sent.push(change);
      if (change.action === "alert") await pendingAlert;
      return r.fulfill({ json: { ok: true } });
    });
  await page.goto("/#manage/settings/devices/solar");
  const panel = page.getByTestId("device-page");
  await panel.getByLabel("Naam").fill("Dak achter");
  await panel.getByLabel("Naam").press("Enter");
  await expect(panel.getByText("Opgeslagen")).toBeVisible();
  await panel.getByLabel("Bericht als hij wegvalt").click();
  await expect.poll(() => sent).toEqual([
    { id: "solar", action: "label", name: "Dak achter" },
    { id: "solar", action: "alert", alert: "offline", on: true },
  ]);
  const power = panel.getByLabel("Vermogen panelen");
  const original = await power.inputValue();
  try {
    await power.fill("99");
    await power.press("Enter");
    await expect(panel.getByRole("alert")).toContainText("geldig getal");
  } finally {
    finishAlert();
  }
  await expect(panel.getByLabel("Bericht als hij wegvalt")).toBeChecked();
  await expect(panel.getByRole("alert")).toContainText("geldig getal");
  await expect(power).toHaveValue(original);
  await expect(panel.getByText("Opgeslagen")).toHaveCount(0);
  await panel.getByLabel("Bericht als hij wegvalt").click();
  await expect(panel.getByLabel("Bericht als hij wegvalt")).not.toBeChecked();
  await expect(panel.getByRole("alert")).toHaveCount(0);
  await expect(panel.getByText("Opgeslagen")).toBeVisible();
  await panel.getByRole("button", { name: "‹ Mijn huis" }).click();
  await page.locator('[data-device="plug-a"]').click();
  await panel.getByLabel("Soort apparaat").selectOption("washer");
  await expect.poll(() => sent.at(-1)).toMatchObject({ action: "edit", id: "a", kind: "washer", name: "Was", switching: false });
});

test("a reader sees readings and no settings", async ({ page }) => {
  await page.route("**/api/devices", (r) => r.fulfill({ json: { ...overview, editable: false, manage: false } }));
  await page.goto("/#manage/settings/devices/grid");
  const panel = page.getByTestId("device-page");
  await expect(panel.getByText("Teruglevering 420 W").first()).toBeVisible();
  await expect(panel.getByRole("heading", { name: "Instellen" })).toHaveCount(0);
});
