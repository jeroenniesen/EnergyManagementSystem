import AxeBuilder from "@axe-core/playwright";
import type { Page } from "@playwright/test";

import { expect, test } from "./test";

test.beforeEach(async ({ page, request }) => {
  const login = await request.post("/api/auth/login", { data: { username: "e2e-admin", password: "e2e-password-1234" } });
  const { token } = await login.json();
  await page.context().setExtraHTTPHeaders({});
  await page.addInitScript((t) => localStorage.setItem("ems.token", t), token);
});

// A request that is still running when the test ends is not a failure.
test.afterEach(({ page }) => page.unrouteAll({ behavior: "ignoreErrors" }));

const found = [
  { kind: "battery", ip: "192.168.1.51", brand: "Indevolt", model: "SolidFlex", detail: "5.4 kWh · slave", used: false },
  { kind: "battery", ip: "192.168.1.50", brand: "Indevolt", model: "SolidFlex", detail: "5.4 kWh · master", used: false },
  { kind: "p1", ip: "192.168.1.10", brand: "HomeWizard", model: "P1 meter", used: true },
  { kind: "kwh", ip: "192.168.1.12", brand: "HomeWizard", model: "kWh meter", used: false },
  { kind: "charger", ip: "192.168.1.30", brand: "Peblar", model: "REST API", used: false },
  { kind: "plug", ip: "192.168.1.40", brand: "HomeWizard", model: "Energy Socket", used: false },
  { kind: "plug", ip: "192.168.1.41", brand: "Shelly", model: "PlugSG3", used: false },
];
const KINDS = [{ id: "dryer", nl: "Wasdroger", en: "Dryer" }, { id: "other", nl: "Ander apparaat", en: "Other appliance" }];
const meter = { id: "m1", kind: "meter", name: "Meterkast", source: "device:homewizard:1", parent: "grid", limits: {} };

type Sent = { url: string; body: Record<string, unknown> };
/** An installation with live readings. Each test changes what its device answers. */
async function home(page: Page, opts: {
  devices?: unknown[];
  plug?: (body: Record<string, unknown>) => object;
  layout?: (body: Record<string, unknown>) => { status?: number; json: object } | undefined;
  charger?: (body: Record<string, unknown>) => { status?: number; json: object };
  restart?: boolean;
} = {}) {
  const sent: Sent[] = [];
  const state = { draft: false, restart: !!opts.restart, nodes: [{ id: "grid", kind: "grid", name: "", source: "grid", parent: "", limits: {} }] as object[] };
  const snapshot = () => ({
    layout: { nodes: state.nodes, heating: "unknown", water: "unknown", comfort: "" }, active: null, draft: state.draft, draft_auto: state.draft,
    revision: 4, fuse: "3x25", editable: true, commissioning: true, power: { grid: 800 }, labels: {}, at: new Date().toISOString(),
    charger: null, peblar: { source: "local", revision: 0, ip: null, state: null },
    report: { total: null, residual: {}, issues: [] as object[] },
  });
  await page.route("**/api/setup/discover?**", (r) => r.fulfill({ json: { devices: opts.devices ?? found, subnets: [], duration_ms: 1 } }));
  await page.route("**/api/auth/me", async (r) => {
    const real = await r.fetch();
    await r.fulfill({ json: { ...(await real.json()), restart_pending: state.restart, restart_available: { available: true, reason: "" } } });
  });
  await page.route("**/api/plugs?*", (r) => r.fulfill({ json: { editable: true, devices: [], others: [], house: null, other: null, conflict: false, parents: [], kinds: KINDS } }));
  await page.route("**/api/settings/house", async (r) => {
    if (r.request().method() === "GET") return r.fulfill({ json: snapshot() });
    const body = r.request().postDataJSON();
    sent.push({ url: "house", body });
    const own = opts.layout?.(body);
    if (own) return r.fulfill({ status: own.status ?? 200, json: own.json });
    if (body.action === "battery_preview")
      return r.fulfill({ json: { towers: body.addresses.map((ip: string) => ({ ip, capacity_kwh: 5.4, soc_pct: 60 })), total_kwh: 5.4 * body.addresses.length, ems: {} } });
    if (body.action === "device_check") return r.fulfill({ json: { source: "device:homewizard:2", model: "kWh meter", watts: 640, used: "" } });
    if (body.action === "meter_pair") {
      state.draft = true;
      state.nodes.push({ id: "m2", kind: "meter", name: body.name, source: body.source, parent: "grid", limits: {} });
    }
    return r.fulfill({ json: snapshot() });
  });
  await page.route("**/api/devices", (r) => r.fulfill({ json: { demo: false, editable: true, appliances_pending: false, devices: [] } }));
  await page.route("**/api/settings/house/peblar", (r) => {
    const body = r.request().postDataJSON();
    sent.push({ url: "peblar", body });
    const a = opts.charger!(body);
    return r.fulfill({ status: a.status ?? 200, json: a.json });
  });
  await page.route("**/api/settings/plugs", (r) => {
    const body = r.request().postDataJSON();
    sent.push({ url: "plugs", body });
    return r.fulfill({ json: opts.plug!(body) });
  });
  await page.route("**/api/setup/settings", (r) => {
    sent.push({ url: "settings", body: r.request().postDataJSON() });
    state.restart = true;
    return r.fulfill({ json: { ok: true, restart_required: true, values: {} } });
  });
  return { sent, state, snapshot };
}
const screen = (page: Page) => page.getByTestId("add-device");
const button = (page: Page, name: string | RegExp) => screen(page).getByRole("button", { name });

for (const [width, scheme] of [[320, "light"], [1280, "dark"]] as const) {
  test(`a battery with two towers takes three taps at ${width} in ${scheme}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.emulateMedia({ colorScheme: scheme });
    const { sent } = await home(page);
    await page.goto("/#manage/settings/devices");
    await page.getByRole("button", { name: "＋ Apparaat toevoegen" }).click();
    // Searching starts by itself, no address is shown, and a linked device is recognisable.
    await expect(button(page, /Thuisaccu/)).toContainText("2 torens");
    await expect(screen(page)).not.toContainText("192.168.");
    await expect(button(page, /Slimme meter/)).toBeDisabled();
    await expect(screen(page).locator(".add-later").filter({ hasText: "Al toegevoegd" })).toContainText("Slimme meter");
    const axe = async () => expect((await new AxeBuilder({ page }).include('[data-testid="add-device"]')
      .withTags(["wcag2a", "wcag2aa", "wcag21aa"]).analyze()).violations).toEqual([]);
    await axe();
    if (process.env.EMS_SHOTS) await page.screenshot({ path: `${process.env.EMS_SHOTS}/add-find-${width}.png`, fullPage: true });
    await button(page, /Thuisaccu/).click();
    await expect(screen(page)).toContainText("60% vol · 10,8 kWh · 2 torens");
    await axe();
    if (process.env.EMS_SHOTS) await page.screenshot({ path: `${process.env.EMS_SHOTS}/add-check-${width}.png`, fullPage: true });
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
    await button(page, "Toevoegen").click();
    await expect(screen(page)).toContainText("Thuisaccu is toegevoegd");
    expect(sent.at(-1)).toEqual({ url: "settings", body: {
      "connection.use_live_devices": true, "battery.indevolt_ip": "192.168.1.50", "battery.indevolt_ips_extra": "192.168.1.51" } });
    // One restart at the very end, not after each device.
    await button(page, "Klaar").click();
    await expect(screen(page)).toContainText("EMS moet één keer opnieuw starten");
    await button(page, "Later").click();
    await expect(page).toHaveURL(/#manage\/settings\/house$/);
  });
}

test("EMS waits for the button of a HomeWizard plug by itself", async ({ page }) => {
  let checks = 0;
  const { sent } = await home(page, { plug: (body) => {
    if (body.action === "discover") return { options: [
      { id: "other", name: "Socket · 1111", ip: "192.168.1.99", used: false, usable: true, watts: null, kwh: null },
      { id: "mine", name: "Socket · 2222", ip: "192.168.1.40", used: false, usable: true, watts: null, kwh: null }] };
    if (body.action === "check") return ++checks < 2 ? { confirm: true } : { watts: 85, kwh: 12 };
    return { id: "new" };
  } });
  await page.goto("/#manage/settings/add-device");
  await button(page, /HomeWizard Energy Socket/).click();
  await expect(screen(page)).toContainText("Druk op de knop van de stekker");
  await expect(screen(page)).toContainText("Meet nu: 85 W", { timeout: 10_000 });
  await expect(button(page, "Toevoegen")).toBeDisabled();
  await screen(page).getByLabel("Wat zit erop aangesloten?").selectOption("dryer");
  await expect(screen(page).getByLabel("Naam")).toHaveValue("Wasdroger");
  await button(page, "Toevoegen").click();
  await expect(screen(page)).toContainText("Wasdroger is toegevoegd");
  // The tapped plug, not another one, and switching stays off.
  expect(sent.at(-1)!.body).toEqual({ action: "save", platform: "homewizard", id: "mine", name: "Wasdroger", kind: "dryer", purpose: "appliance" });
  await button(page, "Klaar").click();
  await expect(page).toHaveURL(/#manage\/settings\/house$/);
});

test("a Shelly plug only asks for a password when it has one", async ({ page }) => {
  await home(page, { plug: (body) => {
    if (body.action === "discover") return { options: [{ id: "s", name: "Plug S", ip: "192.168.1.41", used: false, usable: true, watts: null, kwh: null }] };
    return body.password ? { watts: 90, kwh: 1 } : { password: true };
  } });
  await page.goto("/#manage/settings/add-device");
  await button(page, /Shelly/).click();
  await screen(page).getByLabel("Wachtwoord").fill("geheim");
  await button(page, "Verder").click();
  await expect(screen(page)).toContainText("Meet nu: 90 W");
});

test("an energy meter asks one question and joins the layout without a draft", async ({ page }) => {
  const { sent } = await home(page);
  await page.goto("/#manage/settings/add-device");
  await button(page, /Energiemeter/).click();
  await expect(screen(page)).toContainText("Meet nu: 640 W");
  await expect(button(page, "Toevoegen")).toBeDisabled();
  await screen(page).getByLabel("Iets anders").check();
  await screen(page).getByLabel("Naam").fill("Warmtepomp");
  await button(page, "Toevoegen").click();
  await expect(screen(page)).toContainText("Warmtepomp is toegevoegd");
  expect(sent.map((s) => s.body.action).filter((a) => a !== "device_check")).toEqual(["meter_pair", "activate"]);
});

test("one extra question when the readings do not fit", async ({ page }) => {
  let tries = 0;
  const { sent, state, snapshot } = await home(page, { layout: (body) => {
    if (body.action !== "activate") return undefined;
    return tries++ ? { json: {} } : { status: 422, json: { detail: "incomplete" } };
  } });
  state.nodes.push(meter);
  await page.route("**/api/settings/house", (r) => r.request().method() === "GET"
    ? r.fulfill({ json: { ...snapshot(), report: { total: null, residual: {}, issues: [{ code: "overlap", node: "grid" }] } } }) : r.fallback());
  await page.goto("/#manage/settings/add-device");
  await button(page, /Energiemeter/).click();
  await screen(page).getByLabel("Iets anders").check();
  await screen(page).getByLabel("Naam").fill("Garage");
  await button(page, "Toevoegen").click();
  await screen(page).getByLabel("Welke meter meet dit apparaat ook?").selectOption("m1");
  await button(page, "Verder").click();
  await expect(screen(page)).toContainText("Garage is toegevoegd");
  const layout = sent.at(-1)!.body.layout as { nodes: { id: string; parent: string }[] };
  expect(layout.nodes.find((n) => n.id === "m2")!.parent).toBe("m1");
});

test("a charger needs its access code and consent when that code may also write", async ({ page }) => {
  const { sent } = await home(page, { charger: (body) =>
    body.action === "pair" ? { json: { ok: true } }
      : body.observe ? { json: { proof: "p", power_w: 0, ev: true, conflict: null } } : { status: 412, json: { detail: "read_write" } } });
  await page.goto("/#manage/settings/add-device");
  await button(page, /Laadpaal/).click();
  await screen(page).getByLabel("Toegangscode", { exact: true }).fill("t".repeat(64));
  await button(page, "Verder").click();
  await screen(page).getByRole("checkbox").check();
  await button(page, "Verder").click();
  await expect(screen(page)).toContainText("Meet nu: 0 W");
  await expect(button(page, "Toevoegen")).toBeDisabled();
  await screen(page).getByRole("checkbox").check();
  await button(page, "Toevoegen").click();
  await expect(screen(page)).toContainText("Laadpaal is toegevoegd");
  expect(sent.find((s) => s.body.action === "pair")!.body).toMatchObject({ proof: "p", same_meter: true, observe: true, ip: "192.168.1.30" });
});

test("a device that is not found gets at most three checks, the address comes last", async ({ page }) => {
  await home(page, { devices: [] });
  await page.goto("/#manage/settings/add-device");
  await expect(screen(page)).toContainText("Geen nieuwe apparaten gevonden");
  await button(page, /staat er niet bij/).click();
  for (const type of ["Slimme meter", "Thuisaccu", "Energiemeter", "Slimme stekker", "Laadpaal", "Auto", "Home Assistant"])
    await expect(button(page, new RegExp("^" + type))).toBeVisible();
  await button(page, /^Slimme meter/).click();
  await expect(screen(page).locator(".add-tips li")).toHaveCount(3);
  await expect(screen(page).getByLabel("IP-adres van het apparaat")).toBeHidden();
  await screen(page).getByText("Geavanceerd").click();
  await screen(page).getByLabel("IP-adres van het apparaat").fill("8.8.8.8");
  await button(page, "Apparaat controleren").click();
  await expect(screen(page).getByRole("alert")).toContainText("geen adres op je thuisnetwerk");
  await screen(page).getByLabel("IP-adres van het apparaat").fill("192.168.1.10");
  await button(page, "Apparaat controleren").click();
  await expect(screen(page)).toContainText("Je huis gebruikt nu van het net: 640 W");
});

test("after the restart EMS returns to where the resident came from", async ({ page }) => {
  await home(page, { restart: true });
  await page.addInitScript(() => {
    Object.assign(window, { __EMS_RESTART_POLL__: { intervalMs: 50, timeoutMs: 3000 } });
  });
  let polls = 0;
  await page.route("**/api/system/restart", (r) => r.fulfill({ status: 202, json: { boot_id: "old" } }));
  await page.route("**/health/live", (r) => r.fulfill({ json: { boot_id: ++polls < 3 ? "old" : "new" } }));
  await page.goto("/#manage/settings/add-device");
  await button(page, "Nu opnieuw starten").click();
  await button(page, "Nu opnieuw starten").click();
  await expect(page).toHaveURL(/#manage\/settings\/house$/);
});

test("a charger behind another meter moves there, also when an EV meter measures it", async ({ page }) => {
  let tries = 0;
  const { sent, state, snapshot } = await home(page, {
    charger: (body) => {
      if (body.action === "inspect") return { json: { proof: "p", power_w: 0, ev: true, conflict: null } };
      state.draft = true;
      state.nodes.push({ id: "c1", kind: "charger", name: "", source: "ev", witness: "charger", parent: "grid" });
      return { json: {} };
    },
    layout: (body) => body.action !== "activate" ? undefined
      : tries++ ? { json: {} } : { status: 422, json: { detail: "incomplete" } },
  });
  state.nodes.push(meter);
  await page.route("**/api/settings/house", (r) => r.request().method() === "GET"
    ? r.fulfill({ json: { ...snapshot(), report: { total: null, residual: {}, issues: [{ code: "overlap", node: "grid" }] } } }) : r.fallback());
  await page.goto("/#manage/settings/add-device");
  await button(page, /Laadpaal/).click();
  await screen(page).getByLabel("Toegangscode").fill("code");
  await button(page, "Verder").click();
  await screen(page).getByLabel(/Dit is de laadpaal/).check();
  await button(page, "Toevoegen").click();
  await screen(page).getByLabel("Welke meter meet dit apparaat ook?").selectOption("m1");
  await button(page, "Verder").click();
  await expect(screen(page)).toContainText("Laadpaal is toegevoegd");
  const layout = sent.at(-1)!.body.layout as { nodes: { id: string; parent: string }[] };
  expect(layout.nodes.find((n) => n.id === "c1")!.parent).toBe("m1");
});

test("says so when EMS stops controlling after a replacement", async ({ page }) => {
  await home(page);
  await page.route("**/api/settings", (r) => r.fulfill({ json: { schema: [], values: { "control.dry_run": false, "battery.indevolt_ip": "192.168.1.9" } } }));
  await page.route("**/api/setup/settings", (r) => r.fulfill({ json: { values: { "control.dry_run": true }, restart_required: true } }));
  await page.goto("/#manage/settings/add-device");
  await button(page, /Thuisaccu/).click();
  await expect(screen(page)).toContainText("Dit apparaat vervangt");
  await button(page, "Toevoegen").click();
  await expect(screen(page)).toContainText("EMS kijkt daarom alleen mee");
});

test("a meter for the layout waits for the restart of a new solar meter", async ({ page }) => {
  await home(page, { restart: true });
  await page.route("**/api/settings", (r) => r.fulfill({ json: { schema: [], values: { "meters.solar_ip": "192.168.1.8" } } }));
  await page.goto("/#manage/settings/add-device");
  await button(page, /Energiemeter/).click();
  await screen(page).getByLabel("Iets anders").check();
  await screen(page).getByLabel("Naam").fill("Garage");
  await expect(screen(page)).toContainText("Start EMS eerst opnieuw");
  await expect(button(page, "Toevoegen")).toBeDisabled();
});

const option = (id: string, name: string, more: object = {}) => ({ id, name, used: false, usable: true, kwh: 1, watts: null, ...more });
const HUB = [
  option("a", "Smart Plug Overloop 2e", { watts: 0, detail: "Overloop 2e · Aqara Smart Plug EU", room: "Overloop 2e", other: false }),
  option("b", "Smart Plug Wasmachine", { watts: 412, detail: "Bijkeuken · Aqara Smart Plug EU", room: "Bijkeuken", other: false }),
  option("c", "Accu Power", { watts: 800, detail: "Indevolt", other: true }),
  option("d", "Tibber verbruik", { detail: "Tibber Pulse", other: true }),
];

test("links Home Assistant and adds several plugs together", async ({ page }) => {
  let tries = 0;
  const { sent } = await home(page, {
    devices: [{ kind: "ha", ip: "192.168.1.70", brand: "Home Assistant", model: "", detail: "http://192.168.1.70:8123", used: false }],
    plug: (body) => body.action === "discover" ? { options: HUB } : { id: "new", watts: 0, kwh: 1 },
  });
  let linked = false;
  await page.route("**/api/settings", (r) => {
    if (r.request().method() === "POST") {
      linked = true;
      sent.push({ url: "link", body: r.request().postDataJSON() });
    }
    return r.fulfill({ json: { schema: [], values: linked ? { "consumers.ha.token.__set": true, "consumers.ha.enabled": true } : {} } });
  });
  await page.route("**/api/consumers/ha/test-connection", (r) => r.fulfill({ json: r.request().postDataJSON().token === "good"
    ? { ok: true, url: "http://192.168.1.70:8123", devices: [] } : { ok: false, error: "invalid_token" } }));
  // One plug fails the first time. The other one is in, and only this one is tried again.
  await page.route("**/api/settings/plugs", (r) => {
    const body = r.request().postDataJSON();
    return body.action === "check" && body.id === "b" && tries++ < 3 ? r.fulfill({ status: 503, json: { detail: "unavailable" } }) : r.fallback();
  });
  await page.setViewportSize({ width: 320, height: 900 });
  await page.goto("/#manage/settings/add-device");
  await button(page, /Home Assistant/).click();
  await expect(screen(page).getByRole("link", { name: "Open Home Assistant" })).toHaveAttribute("href", "http://192.168.1.70:8123/profile/security");
  await screen(page).getByLabel("Toegangscode").fill("bad");
  await button(page, "Koppelen").click();
  await expect(screen(page).getByRole("alert")).toContainText("accepteert deze token niet");
  await screen(page).getByLabel("Toegangscode").fill("good");
  await button(page, "Koppelen").click();
  await expect(screen(page)).toContainText("Welke stekkers?");
  expect(sent.find((s) => s.url === "link")!.body).toEqual({
    "consumers.ha.url": "http://192.168.1.70:8123", "consumers.ha.token": "good", "consumers.ha.enabled": true });
  const axe = async () => expect((await new AxeBuilder({ page }).include('[data-testid="add-device"]').withTags(["wcag2a", "wcag2aa", "wcag21aa"]).analyze()).violations).toEqual([]);
  await expect(screen(page).getByLabel(/Accu Power/)).toBeHidden();
  await screen(page).getByText("Andere metingen uit Home Assistant (2)").click();
  await expect(screen(page).getByLabel(/Accu Power/)).toBeVisible();
  await axe();
  await button(page, "Alles kiezen").click();
  await button(page, "Verder met 2").click();
  // Name, room and kind are filled in already.
  await expect(screen(page).getByLabel("Naam").first()).toHaveValue("Smart Plug Overloop 2e");
  await expect(screen(page).getByLabel("Wat zit eraan?").first()).toHaveValue("other");
  await axe();
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
  await button(page, "2 stekkers toevoegen").click();
  await expect(screen(page)).toContainText("1 toegevoegd. Deze nog niet:", { timeout: 10_000 });
  await expect(screen(page)).toContainText("Reageert niet");
  await button(page, "Opnieuw proberen").click();
  await expect(screen(page)).toContainText("2 stekkers toegevoegd");
  const saves = sent.filter((s) => s.body.action === "save").map((s) => s.body);
  expect(saves.map((b) => [b.id, b.room])).toEqual([["a", "Overloop 2e"], ["b", "Bijkeuken"]]);
});

test("plugs of a linked Home Assistant are one line in the list", async ({ page }) => {
  await home(page, { devices: [], plug: () => ({ options: HUB }) });
  await page.route("**/api/settings", (r) => r.fulfill({ json: { schema: [], values: { "consumers.ha.token.__set": true, "consumers.ha.enabled": true } } }));
  await page.goto("/#manage/settings/add-device");
  await expect(button(page, /2 stekkers/)).toContainText("Via Home Assistant");
  await button(page, /2 stekkers/).click();
  await expect(screen(page)).toContainText("412 W");
});

test("says up front what has to wait for the smart meter", async ({ page }) => {
  const { snapshot } = await home(page);
  await page.route("**/api/settings/house", (r) => r.request().method() === "GET" ? r.fulfill({ json: { ...snapshot(), power: {} } }) : r.fallback());
  await page.goto("/#manage/settings/add-device");
  await expect(screen(page)).toContainText("Kan na je slimme meter");
  await expect(button(page, /Laadpaal/)).toBeDisabled();
  await expect(button(page, /Thuisaccu/)).toBeEnabled();
});

test("two energy meters are told apart by what they measure", async ({ page }) => {
  const kwh = (ip: string) => ({ kind: "kwh", ip, brand: "HomeWizard", model: "kWh meter", used: false });
  await home(page, { devices: [kwh("192.168.1.12"), kwh("192.168.1.13")], layout: (body) => body.action === "device_check"
    ? { json: { source: "device:homewizard:" + body.ip, model: "kWh meter", watts: body.ip === "192.168.1.12" ? -310 : 240, used: "" } } : undefined });
  await page.goto("/#manage/settings/add-device");
  await expect(button(page, /Energiemeter.*240 W/)).toBeVisible();
  await button(page, /Levert 310 W/).click();
  await expect(screen(page)).toContainText("Levert nu: 310 W");
  await expect(screen(page).getByLabel("Zonnepanelen")).toBeChecked();
});

test("EMS finishes the layout of its own earlier device, never that of the resident", async ({ page }) => {
  for (const mine of [true, false]) {
    const { sent, snapshot } = await home(page, { devices: [] });
    await page.route("**/api/settings/house", (r) => r.request().method() === "GET"
      ? r.fulfill({ json: { ...snapshot(), draft: true, draft_auto: mine } }) : r.fallback());
    await page.goto("/#manage/settings/add-device");
    await page.reload();
    await expect(screen(page)).toContainText("Geen nieuwe apparaten gevonden");
    expect(sent.some((s) => s.body.action === "activate")).toBe(mine);
    await page.unrouteAll({ behavior: "ignoreErrors" });
  }
});
