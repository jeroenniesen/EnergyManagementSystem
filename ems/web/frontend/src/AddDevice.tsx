import { useEffect, useRef, useState } from "react";

import type { Snapshot } from "./HouseSettings";
import { PlugIcon, PlugList, lastReading } from "./SmartPlugs";
import {
  backFromAddDevice, candidates, guessKind, privateAddress, roleSettings, selectable, splitAddresses, waitsFor, waitsForRestart,
  type Candidate, type DeviceType,
} from "./addDeviceFlow";
import { apiFetch } from "./auth";
import { probeErrorMessage, tokenCreateUrl, validateHaUrlClient, type HaProbeResult } from "./haWizardHelpers";
import { locale, tr } from "./i18n";
import { Icon, type IconName } from "./icons";
import { watts } from "./power";
import { interpretRestartResponse, restartPollConfig } from "./setupFlow";
import "./smartPlugs.css";
import "./addDevice.css";

type Values = Record<string, string | number | boolean>;
type PlugOption = {
  id: string; name: string; ip?: string; used: boolean; usable: boolean;
  watts: number | null; kwh: number | null;
  detail?: string; room?: string; other?: boolean; old?: boolean;
};
/** One plug from Home Assistant on its way in. Everything is filled in and can be changed. */
type Item = { option: PlugOption; name: string; kind: string; failed: string };
/** What an energy meter measures right now, to tell two meters apart. */
type Live = { watts: number; source: string; used: string };
type Platform = "homewizard" | "shelly" | "matter" | "ha";
type PlugData = {
  editable: boolean;
  kinds: { id: string; nl: string; en: string }[];
  devices: { platform: string }[];
  others?: { platform: string }[];
};
type Tower = { capacity_kwh: number | null; soc_pct: number | null };
type Reading =
  | { type: "p1"; watts: number }
  | { type: "kwh"; watts: number; source: string }
  | { type: "battery"; towers: Tower[]; total: number | null }
  | { type: "plug"; watts: number | null; kwh: number | null; since?: string }
  | { type: "charger"; watts: number; proof: string; ev: boolean };
type Step = "find" | "missing" | "link" | "pick" | "batch" | "choose" | "access" | "check" | "fit" | "done" | "restart";
type Me = { restart_pending?: boolean; restart_available?: { available: boolean } };

class Refusal extends Error {
  constructor(public status: number, public code: string) {
    super(code);
  }
}
async function call<T>(path: string, body?: object): Promise<T> {
  const r = await apiFetch(path, body && {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) {
    const first = Object.values((data.errors ?? {}) as Record<string, string>)[0];
    throw new Refusal(r.status, String(first ?? data.detail ?? ""));
  }
  return data as T;
}
const house = <T,>(body?: object) => call<T>("/api/settings/house", body);
const plugs = <T,>(body: object) => call<T>("/api/settings/plugs", body);
const pause = (ms: number) => new Promise((done) => setTimeout(done, ms));

const symbols: Record<DeviceType, IconName | ""> = {
  p1: "grid", battery: "battery-level", kwh: "insights", plug: "", charger: "bolt", car: "car", ha: "home",
};
/** One word per device, the same on every screen. */
export function typeName(type: DeviceType): string {
  return {
    p1: tr("Slimme meter", "Smart meter"),
    battery: tr("Thuisaccu", "Home battery"),
    kwh: tr("Energiemeter", "Energy meter"),
    plug: tr("Slimme stekker", "Smart plug"),
    charger: tr("Laadpaal", "Charger"),
    car: tr("Auto", "Car"),
    ha: "Home Assistant",
  }[type];
}
function tips(type: DeviceType): string[] {
  const network = tr("Het apparaat zit op hetzelfde thuisnetwerk als EMS.", "The device is on the same home network as EMS.");
  const power = tr("Het apparaat staat aan en zit in het stopcontact.", "The device is switched on and plugged in.");
  const api = tr("In de HomeWizard-app staat bij deze meter 'Lokale API' aan.", "In the HomeWizard app, 'Local API' is on for this meter.");
  if (type === "p1")
    return [tr("De HomeWizard P1-meter zit in de slimme meter en het lampje brandt.", "The HomeWizard P1 meter is plugged into the smart meter and its light is on."), api, network];
  if (type === "kwh") return [power, api, network];
  if (type === "battery")
    return [tr("Alle torens van de Indevolt-accu staan aan.", "All towers of the Indevolt battery are switched on."),
      tr("De accu werkt in de Indevolt-app.", "The battery works in the Indevolt app."), network];
  if (type === "charger")
    return [tr("Het is een Peblar Business-laadpaal en hij staat aan.", "It is a Peblar Business charger and it is switched on."),
      tr("Op de webpagina van de laadpaal staat de lokale REST API aan.", "The local REST API is on in the charger's own web page."), network];
  return [power, network];
}
function explain(error: unknown, type?: DeviceType): string {
  const { status = 0, code = "" } = error instanceof Refusal ? error : {};
  if (status === 403 && code !== "managed")
    return tr("Apparaten toevoegen kan alleen thuis, aangemeld als beheerder.", "You can only add devices at home, signed in as an administrator.");
  if (code === "wrong_password") return tr("Dit wachtwoord klopt niet.", "That password is not correct.");
  if (code === "no_measurements") return tr("Deze stekker meet geen stroomverbruik.", "This plug does not measure energy.");
  if (code === "duplicate" || code === "already_used" || code === "meter_in_use")
    return tr("Dit apparaat staat al in EMS.", "This device is already in EMS.");
  if (code === "expired" || code === "connection_changed" || code === "layout_changed" || code === "review_changed")
    return tr("Er is intussen iets veranderd. Zoek het apparaat opnieuw.", "Something changed in the meantime. Search for the device again.");
  if (code === "access_denied")
    return tr("Deze code werkt niet meer. Maak een nieuwe aan.", "This code no longer works. Create a new one.");
  if (type === "ha" && status !== 429 && status !== 409)
    return tr("Home Assistant reageert niet. Staat hij aan?", "Home Assistant does not respond. Is it switched on?");
  if (code === "managed")
    return tr("Je laadpaal is al op een andere manier aan EMS gekoppeld.", "Your charger is already linked to EMS in another way.");
  if (code === "check_existing_meters")
    return tr("EMS kan een van je andere meters niet bereiken. Controleer of die aan staat en probeer opnieuw.", "EMS cannot reach one of your other meters. Check that it is on and try again.");
  if (status === 429 || status === 409)
    return tr("EMS is nog ergens mee bezig. Probeer het zo opnieuw.", "EMS is still busy. Try again in a moment.");
  if (type === "charger" && (status === 502 || status === 422))
    return tr("De laadpaal accepteert deze toegangscode niet. Kopieer de hele code en probeer opnieuw.", "The charger does not accept this access code. Copy the whole code and try again.");
  if (code === "charger_fault")
    return tr("De laadpaal meldt een storing. Los die eerst op.", "The charger reports a fault. Fix that first.");
  return tr("EMS krijgt geen antwoord van dit apparaat. Controleer of het aan staat en probeer opnieuw.", "EMS gets no answer from this device. Check that it is on and try again.");
}

const linkedHub = (values?: Values) => !!values?.["consumers.ha.token.__set"] && !!values["consumers.ha.enabled"];
/** Below zero is delivered power. A few watts is only noise. */
const delivers = (w: number) => w <= -10;
/** EMS handles one plug at a time and allows a limited number per minute. */
async function patient<T>(work: () => Promise<T>): Promise<T> {
  for (let tries = 1; ; tries++) {
    try {
      return await work();
    } catch (e) {
      if (!(e instanceof Refusal && (e.status === 429 || (e.status === 503 && tries < 3))) || tries > 20) throw e;
      await pause(e.status === 429 ? 3000 : 1000);
    }
  }
}

function Mark({ type }: { type: DeviceType }) {
  const name = symbols[type];
  return name ? <Icon name={name} /> : <PlugIcon />;
}

/** The one route for every device: find it, give access if it asks, check a live reading. */
export function AddDevice({ unsaved = false }: { unsaved?: boolean }) {
  const [home, setHome] = useState<Snapshot>();
  const [step, go] = useState<Step>("find");
  const [found, list] = useState<Candidate[]>();
  const [searching, search] = useState(false);
  const [type, pick] = useState<DeviceType>("p1");
  const [chosen, choose] = useState<Candidate>();
  const [busy, wait] = useState(false);
  const [error, fail] = useState("");
  const [reading, read] = useState<Reading>();
  const [plugData, setPlugs] = useState<PlugData>();
  const [platform, via] = useState<Platform>("homewizard");
  const [options, offer] = useState<PlugOption[]>([]);
  const [plug, setPlug] = useState("");
  const [access, ask] = useState<"button" | "password" | "code" | "late">();
  const [secret, type_] = useState("");
  const [observe, consent] = useState<boolean>();
  const [role, setRole] = useState<"" | "solar" | "car" | "heat" | "other">("");
  const [name, setName] = useState("");
  const [kind, setKind] = useState("");
  const [types, setTypes] = useState(true);
  const [distinct, confirmDistinct] = useState(false);
  const [same, confirmSame] = useState(false);
  const [parent, setParent] = useState("grid");
  const [fitting, fit] = useState<{ source: string; home: Snapshot }>();
  const [note, tell] = useState("");
  const [stopped, watching] = useState(false);
  const [title, call_] = useState("");
  const [plural, many] = useState(false);
  const [values, setValues] = useState<Values>();
  const [me, setMe] = useState<Me>({});
  const [restart, setRestart] = useState<"" | "busy" | "manual" | "late">("");
  const [hub, setHub] = useState<PlugOption[] | "silent">();
  const [picked, tick] = useState<string[]>([]);
  const [items, setItems] = useState<Item[]>([]);
  const [saved, count] = useState(0);
  const [twins, setTwins] = useState<"" | "no" | "yes">("");
  const [live, meter] = useState<Record<string, Live>>({});
  const [url, setUrl] = useState("");
  const alive = useRef(true);
  const attempt = useRef(0);
  const heading = useRef<HTMLHeadingElement>(null);
  const moved = useRef(false);

  async function load() {
    const [snapshot, usage, settings, who] = await Promise.all([
      house<Snapshot>(),
      call<PlugData>("/api/plugs?period=now").catch(() => undefined),
      call<{ values: Values }>("/api/settings").catch(() => undefined),
      call<Me>("/api/auth/me").catch(() => ({})),
    ]);
    if (!alive.current) return snapshot;
    setHome(snapshot);
    setPlugs(usage);
    if (settings) setValues(settings.values);
    setMe(who);
    return { ...snapshot, hub: usage?.editable && linkedHub(settings?.values) };
  }
  /** The plugs Home Assistant knows. No search on the network. */
  async function loadHub(): Promise<PlugOption[]> {
    try {
      const { options: list_ } = await plugs<{ options: PlugOption[] }>({ action: "discover", platform: "ha" });
      if (alive.current) setHub(list_);
      return list_;
    } catch (e) {
      // A list that is on screen stays when refreshing it fails.
      if (alive.current) setHub((now) => (Array.isArray(now) ? now : "silent"));
      throw e;
    }
  }
  async function find(first = false) {
    attempt.current++;
    if (!first) void load().then((s) => { if ("hub" in s && s.hub) return loadHub(); }).catch(() => undefined);
    go("find");
    fail("");
    list(undefined);
    search(true);
    try {
      for (let tries = 0; ; tries++) {
        try {
          const r = await call<{ devices: Parameters<typeof candidates>[0] }>(
            "/api/setup/discover?house=true&plugs=true", {});
          if (alive.current) list(candidates(r.devices ?? []));
          return;
        } catch (e) {
          // Another tab is searching. Wait for it instead of showing an error.
          if (!(e instanceof Refusal && e.status === 409) || tries > 9) throw e;
          await pause(2000);
          if (!alive.current) return;
        }
      }
    } catch (e) {
      if (alive.current) fail(e instanceof Refusal && e.status === 403 ? explain(e)
        : tr("Zoeken is niet gelukt. Probeer het opnieuw.", "Searching failed. Try again."));
    } finally {
      if (alive.current) search(false);
    }
  }
  useEffect(() => {
    alive.current = true;
    void load()
      // Search by itself on a real installation. The sample home first asks.
      .then((s) => {
        if (!alive.current) return;
        if (s.commissioning) void find(true);
        if ("hub" in s && s.hub) void loadHub().catch(() => undefined);
        // EMS added a device earlier but could not finish its own layout then.
        if (!unsaved && s.draft && s.draft_auto && s.report.issues.every((i) => i.code === "missing"))
          void house({ action: "activate", revision: s.revision, layout: s.layout }).then(load).catch(() => undefined);
      })
      .catch((e) => { if (alive.current) fail(explain(e)); });
    return () => {
      alive.current = false;
      attempt.current++;
    };
  }, []);
  useEffect(() => {
    if (moved.current) heading.current?.focus();
    moved.current = true;
  }, [step]);

  const meters = step === "find" ? (found ?? []).filter((c) => c.type === "kwh" && !c.used && !c.localApi).map((c) => c.ips[0]).join() : "";
  useEffect(() => {
    if (!meters) return;
    let on = true;
    void (async () => {
      // Long enough to switch a heat pump on and see which meter follows.
      for (let round = 0; on && round < 60; round++) {
        if (document.visibilityState !== "hidden")
          await Promise.all(meters.split(",").map((ip) => house<Live>({ action: "device_check", kind: "kwh", ip })
            .then((m) => { if (on) meter((all) => ({ ...all, [ip]: m })); }).catch(() => undefined)));
        await pause(5000);
      }
    })();
    return () => { on = false; };
  }, [meters]);

  function reset() {
    attempt.current++;
    fail("");
    read(undefined);
    ask(undefined);
    type_("");
    consent(undefined);
    setRole("");
    setName("");
    setKind("");
    confirmDistinct(false);
    confirmSame(false);
    fit(undefined);
    tell("");
    watching(false);
    offer([]);
    setPlug("");
    tick([]);
    setItems([]);
    count(0);
    setTwins("");
  }
  /** Run one request and turn a refusal into a sentence. */
  async function run(work: () => Promise<void>, t = type) {
    wait(true);
    fail("");
    try {
      await work();
    } catch (e) {
      if (alive.current) fail(explain(e, t));
    } finally {
      if (alive.current) wait(false);
    }
  }
  const meterReady = !!home?.commissioning && home.power?.grid != null;
  /** The layout only fits once the devices added just now give readings. */
  const restartFirst = !!me.restart_pending && waitsForRestart(values ?? {}, home?.power);
  const restartNote = () => tr(
    "Start EMS eerst opnieuw. Dan doen je vorige apparaten mee en past dit apparaat in je indeling.",
    "Restart EMS first. Your previous devices then join in and this device fits your layout.",
  );

  function start(c: Candidate) {
    reset();
    choose(c);
    pick(c.type);
    if (c.type === "ha") void openHub(c.url);
    else if (c.type === "charger") {
      if (home?.peblar?.ip || home?.peblar?.source === "environment") {
        fail(tr("Er is al een laadpaal gekoppeld. Beheer die bij Indeling en apparaten.", "A charger is already linked. Manage it under Layout and devices."));
      } else if (!meterReady) fail(needsMeter());
      else if (restartFirst) fail(restartNote());
      else {
        ask("code");
        go("access");
      }
    } else if (c.type === "plug") {
      if (!plugData?.editable) fail(needsMeter());
      else void findPlug(c.brand === "Shelly" ? "shelly" : "homewizard", c.ips[0]);
    } else void inspect(c);
  }
  function needsMeter() {
    return tr(
      "EMS heeft hiervoor eerst een meting van je slimme meter nodig. Voeg die toe of controleer of hij werkt.",
      "EMS first needs a reading from your smart meter. Add it or check that it works.",
    );
  }
  function inspect(c: Candidate) {
    return run(async () => {
      // Without the settings EMS cannot tell whether this replaces another device.
      if (!values) setValues((await call<{ values: Values }>("/api/settings")).values);
      if (c.type === "battery") {
        const b = await house<{ towers: Tower[]; total_kwh: number | null }>({ action: "battery_preview", addresses: c.ips });
        if (b.towers.every((t) => t.soc_pct == null && t.capacity_kwh == null)) throw new Refusal(0, "");
        read({ type: "battery", towers: b.towers, total: b.total_kwh });
      } else {
        const m = await house<{ source: string; watts: number; used: string }>({ action: "device_check", kind: c.type, ip: c.ips[0] });
        if (m.used) throw new Refusal(409, "already_used");
        read(c.type === "p1" ? { type: "p1", watts: m.watts } : { type: "kwh", watts: m.watts, source: m.source });
        if (c.type === "kwh" && delivers(m.watts) && !values?.["meters.solar_ip"]) setRole("solar");
      }
      go("check");
    }, c.type);
  }
  function findPlug(p: Platform, ip = "") {
    via(p);
    if (p === "ha") return openHub();
    return run(async () => {
      const r = await plugs<{ options: PlugOption[] }>({ action: "discover", platform: p });
      const match = ip ? r.options.filter((o) => o.ip === ip) : r.options;
      offer(match);
      if (ip && match.length === 1 && match[0].usable && !match[0].used) await checkPlug(match[0].id, p);
      else go("choose");
    }, "plug");
  }
  async function checkPlug(id: string, p = platform, password = ""): Promise<boolean> {
    setPlug(id);
    const r = await plugs<{ confirm?: boolean; password?: boolean; options?: PlugOption[]; watts?: number | null; kwh?: number | null; since?: string }>(
      { action: "check", platform: p, id, ...(password ? { password } : {}) });
    if (!alive.current) return true;
    if (r.options) {
      type_("");
      offer(r.options);
      go("choose");
    } else if (r.confirm || r.password) {
      ask(r.password ? "password" : "button");
      go("access");
      if (r.confirm) void waitForButton(id, p);
      return false;
    } else {
      type_("");
      read({ type: "plug", watts: r.watts ?? null, kwh: r.kwh ?? null, since: r.since });
      go("check");
    }
    return true;
  }
  /** The resident only presses the button. EMS keeps asking for a minute. */
  async function waitForButton(id: string, p: Platform) {
    const mine = ++attempt.current;
    const until = Date.now() + 60_000;
    while (Date.now() < until) {
      await pause(2500);
      if (mine !== attempt.current) return;
      try {
        const r = await plugs<{ confirm?: boolean; watts?: number | null; kwh?: number | null; since?: string }>({ action: "check", platform: p, id });
        if (mine !== attempt.current) return;
        if (r.confirm) continue;
        read({ type: "plug", watts: r.watts ?? null, kwh: r.kwh ?? null, since: r.since });
        go("check");
        return;
      } catch (e) {
        if (mine !== attempt.current) return;
        // Busy or briefly unreachable. The plug keeps its approval, so ask again.
        if (e instanceof Refusal && ![429, 503].includes(e.status)) {
          fail(explain(e, "plug"));
          break;
        }
      }
    }
    if (mine === attempt.current) ask("late");
  }
  function checkCharger(allow = observe) {
    return run(async () => {
      try {
        const r = await call<{ proof: string; power_w: number; ev: boolean; conflict: string | null }>("/api/settings/house/peblar", {
          action: "inspect", house_revision: home?.revision, revision: home?.peblar?.revision ?? 0,
          ip: chosen?.ips[0], token: secret.trim(), observe: allow === true,
        });
        if (r.conflict) {
          fail(tr("De laadpaal past niet bij je huidige indeling. Pas die eerst aan bij Indeling en apparaten.", "The charger does not fit your current layout. Change it first under Layout and devices."));
          return;
        }
        read({ type: "charger", watts: r.power_w, proof: r.proof, ev: r.ev });
        go("check");
      } catch (e) {
        if (e instanceof Refusal && e.status === 412) consent(false);
        else throw e;
      }
    }, "charger");
  }

  async function add() {
    if (!chosen && type !== "plug") return;
    await run(async () => {
      if (reading?.type === "plug") {
        await plugs({
          action: "save", platform, id: plug, name: name.trim(),
          kind: kind === "solar" || kind === "car" ? "other" : kind,
          purpose: kind === "solar" || kind === "car" ? kind : "appliance",
        });
        return finish(name.trim());
      }
      if (type === "charger" && reading?.type === "charger") {
        await call("/api/settings/house/peblar", {
          action: "pair", proof: reading.proof, same_meter: same, balance: false, auto: true,
          house_revision: home?.revision, revision: home?.peblar?.revision ?? 0,
          ip: chosen?.ips[0], token: secret.trim(), observe: observe === true,
        });
        type_("");
        return place("charger");
      }
      if (reading?.type === "kwh" && other) {
        await house({ action: "meter_pair", auto: true, ip: chosen?.ips[0], source: reading.source, name: name.trim(), parent: "grid", revision: home?.revision });
        return place(reading.source);
      }
      const target = reading?.type === "kwh" ? (role as "solar" | "car") : (type as "p1" | "battery");
      const saved = await call<{ values?: Values }>("/api/setup/settings", roleSettings(target, chosen!.ips));
      // EMS stops controlling when a device it relies on is replaced.
      const stopped = saved.values?.["control.dry_run"] === true && values?.["control.dry_run"] !== true;
      watching(stopped);
      return finish(target === "solar" ? tr("Zonnepanelen", "Solar panels") : target === "car" ? tr("Laadpaal", "Charger") : typeName(type));
    });
  }
  /** Put a new meter in the home layout right away when the readings fit. */
  async function place(source: string, below?: string) {
    const label = type === "charger" ? typeName("charger") : name.trim();
    const pending = tr(
      "Het apparaat is gekoppeld. Alleen je indeling is nog niet bevestigd. Controleer die bij Indeling en apparaten.",
      "The device is linked. Only your layout still needs a check under Layout and devices.",
    );
    let now: Snapshot;
    try {
      now = await house<Snapshot>();
    } catch {
      return finish(label, pending);
    }
    if (!now.draft) return finish(label);
    // The resident was still editing the layout. Confirming it here would confirm those edits too.
    if (!now.draft_auto) return finish(label, pending);
    const layout = below
      ? { ...now.layout, nodes: now.layout.nodes.map((n) => (n.source === source || n.witness === source ? { ...n, parent: below } : n)) }
      : now.layout;
    try {
      for (let tries = 1; ; tries++) {
        try {
          // EMS reads every meter again for this. One that is briefly silent gets another chance.
          await house({ action: "activate", revision: now.revision, layout });
          return finish(label);
        } catch (e) {
          if (!(e instanceof Refusal && e.code === "incomplete") || tries === 3
            || now.report.issues.some((i) => i.code !== "missing")) throw e;
          await pause(2500);
        }
      }
    } catch {
      const others = now.layout.nodes.some((n) => n.kind === "meter" && n.source !== source && n.witness !== source);
      if (!below && others && now.report.issues.some((i) => i.code === "overlap")) {
        fit({ source, home: now });
        go("fit");
        return;
      }
      return finish(label, pending);
    }
  }
  async function finish(label: string, message = "", n = 1) {
    many(n > 1);
    // The list stays as it was found, so the next device needs no new search.
    if (chosen && chosen.type !== "ha") list((all) => all?.map((c) => (c === chosen ? { ...c, used: true } : c)));
    window.dispatchEvent(new Event("ems-plugs-updated"));
    window.dispatchEvent(new Event("ems:restart-needed"));
    call_(label);
    tell(message);
    go("done");
    await load().catch(() => undefined);
  }
  const other = role === "other" || role === "heat";

  function openHub(address = "") {
    if (!plugData?.editable) return void fail(needsMeter());
    setUrl(address || url || String(values?.["consumers.ha.url"] || "") || "http://homeassistant.local:8123");
    pick("ha");
    via("ha");
    if (!linkedHub(values)) return void go("link");
    return run(async () => {
      try {
        if (!Array.isArray(hub)) await loadHub();
      } catch (e) {
        if (e instanceof Refusal && e.code === "access_denied") go("link");
        throw e;
      }
      go("pick");
    }, "ha");
  }
  function linkHub() {
    return run(async () => {
      const address = validateHaUrlClient(url);
      if (!address.ok) return fail(address.error ?? "");
      const r = await call<HaProbeResult>("/api/consumers/ha/test-connection", { url: address.normalized, token: secret.trim() });
      if (!r.ok) return fail(probeErrorMessage(r));
      await call("/api/settings", {
        "consumers.ha.url": r.url || address.normalized, "consumers.ha.token": secret.trim(), "consumers.ha.enabled": true,
      });
      type_("");
      await load();
      await loadHub();
      go("pick");
    }, "ha");
  }
  function review() {
    if (!Array.isArray(hub)) return;
    setItems(hub.filter((o) => picked.includes(o.id)).map((option) => ({
      option, name: option.name.slice(0, 40), kind: guessKind(option.name), failed: "" })));
    setTwins("");
    fail("");
    go("batch");
  }
  /** Save one by one. What fails stays on screen, the rest is in. */
  function addAll() {
    return run(async () => {
      let done = saved;
      const left: Item[] = [];
      for (const item of items) {
        try {
          await patient(() => plugs({ action: "check", platform: "ha", id: item.option.id }));
          await patient(() => plugs({
            action: "save", platform: "ha", id: item.option.id, name: item.name.trim(), room: item.option.room ?? "",
            kind: item.kind === "solar" || item.kind === "car" ? "other" : item.kind,
            purpose: item.kind === "solar" || item.kind === "car" ? item.kind : "appliance",
          }));
          done++;
          setHub((all) => (Array.isArray(all) ? all.map((o) => (o.id === item.option.id ? { ...o, used: true } : o)) : all));
        } catch (e) {
          if (!alive.current) return;
          // The list is only kept for ten minutes. Start over with a new one.
          if (e instanceof Refusal && e.code === "expired") {
            tick([]);
            setItems([]);
            count(0);
            window.dispatchEvent(new Event("ems-plugs-updated"));
            setHub("silent");
            go("find");
            await loadHub();
            go("pick");
            return fail(tr("Dit duurde te lang. Kies je stekkers opnieuw.", "This took too long. Choose your plugs again."));
          }
          left.push({ ...item, failed: e instanceof Refusal && e.code === "duplicate"
            ? tr("Staat al in EMS", "Already in EMS") : tr("Reageert niet", "Does not respond") });
        }
      }
      count(done);
      if (!left.length) return addedPlugs(done);
      setItems(left);
    }, "ha");
  }
  const addedPlugs = (n: number) => finish(
    n === 1 ? (items.find((i) => !i.failed) ?? items[0])?.name.trim() || typeName("plug") : `${n} ${tr("stekkers", "plugs")}`, "", n);

  const leave = () => { window.location.hash = backFromAddDevice(); };

  async function reboot() {
    if (me.restart_available?.available === false) return setRestart("manual");
    setRestart("busy");
    fail("");
    try {
      const r = await apiFetch("/api/system/restart", { method: "POST" });
      const answer = interpretRestartResponse(r.status, await r.json().catch(() => ({})));
      if (answer.kind === "not_supervised") return setRestart("manual");
      if (answer.kind !== "started") throw Error();
      const { intervalMs, timeoutMs } = restartPollConfig();
      const until = Date.now() + timeoutMs;
      while (Date.now() < until && alive.current) {
        await pause(intervalMs);
        const live = await fetch("/health/live").then((x) => x.json()).catch(() => null);
        if (live?.boot_id && live.boot_id !== answer.bootId) {
          leave();
          window.location.reload();
          return;
        }
      }
      if (alive.current) setRestart("late");
    } catch {
      if (!alive.current) return;
      setRestart("");
      fail(tr("Opnieuw starten lukt nu niet. Probeer het zo opnieuw.", "Restarting does not work right now. Try again in a moment."));
    }
  }

  const primary = (label: string, run_: () => void, disabled = false) => (
    <button type="button" className="sp-primary" disabled={disabled} onClick={run_}>{label}</button>
  );
  const missing = (
    <button type="button" onClick={() => { reset(); go("missing"); choose(undefined); pick("p1"); setTypes(true); }}>
      {tr("Mijn apparaat staat er niet bij", "My device is not in the list")} ›
    </button>
  );
  const stage = { find: 0, missing: 0, choose: 0, pick: 0, link: 1, access: 1, check: 2, batch: 2, fit: 2, done: 3, restart: 3 }[step];
  const mixed = (reading?.type === "plug" || step === "batch") && [...(plugData?.devices ?? []), ...(plugData?.others ?? [])].some(
    // Only Matter and Home Assistant can show a plug that is also linked directly.
    (d) => d.platform !== platform && [d.platform, platform].some((p) => p === "matter" || p === "ha"));

  const plugsHere = Array.isArray(hub) ? hub.filter((o) => !o.other && !o.used && o.usable) : [];
  const now = {
    measuring: meterReady, meter: !!values?.["connection.use_live_devices"] && !!values["meters.p1_ip"],
    restart: !!me.restart_pending && (!meterReady || restartFirst), plugs: !!plugData?.editable,
  };
  const hold = (c: Candidate) => waitsFor(c.type, now);
  const hubLinked = linkedHub(values);
  // Plugs from Home Assistant are one line, whether the network search finds it or not.
  const open_ = [
    ...(found ?? []).filter((c) => !c.used && !(c.type === "ha" && hubLinked)),
    ...(found && hubLinked && hub && (hub === "silent" || plugsHere.length)
      ? [{ type: "ha", ips: [], brand: "Home Assistant", model: "", used: false, localApi: false } as Candidate] : []),
  ];
  const same0 = open_.filter((c) => c.type === "kwh" && Math.round(live[c.ips[0]]?.watts ?? NaN) === 0).length > 1;
  const rows = (w: ReturnType<typeof hold>) => open_.filter((c) => hold(c) === w).map(row);
  function row(c: Candidate) {
    const reading_ = c.type === "kwh" ? live[c.ips[0]] : undefined;
    const title_ = c.type !== "ha" ? typeName(c.type) : !hubLinked || hub === "silent" ? "Home Assistant"
      : `${plugsHere.length} ${plugsHere.length === 1 ? tr("stekker", "plug") : tr("stekkers", "plugs")}`;
    const about = c.type === "ha"
      ? (!hubLinked ? tr("Gevonden, nog niet gekoppeld", "Found, not linked yet") : hub === "silent" ? tr("Reageert niet", "Does not respond") : tr("Via Home Assistant", "Through Home Assistant"))
      : c.type === "charger" ? "Peblar Business"
      : [`${c.brand} ${c.model}`.trim(), c.ips.length > 1 && `${c.ips.length} ${tr("torens", "towers")}`,
        c.type === "p1" && !c.used && !now.meter && tr("begin hiermee", "start here"),
        reading_ && delivers(reading_.watts) && !values?.["meters.solar_ip"] && tr("waarschijnlijk zonnepanelen", "probably solar panels"),
        same0 && reading_ && reading_.source.slice(-4).toUpperCase()].filter(Boolean).join(" · ");
    return (
      <button type="button" className="sp-line" key={c.type + c.ips[0]} disabled={!selectable(c) || !!hold(c)} onClick={() => start(c)}>
        <Mark type={c.type} />
        <span>
          <b>{title_}</b>
          <small>{about}</small>
          {c.localApi && (
            <small className="sp-warn">{tr("Zet 'Lokale API' aan in de HomeWizard-app, bij de instellingen van deze meter. Zoek daarna opnieuw.", "Turn on 'Local API' in the HomeWizard app, in this meter's settings. Then search again.")}</small>
          )}
        </span>
        {reading_ && !c.used && (
          <small className="add-live">{delivers(reading_.watts) ? `${tr("Levert", "Delivers")} ${watts(-reading_.watts)}` : watts(reading_.watts)}</small>
        )}
        {c.used ? <span className="add-in" aria-hidden="true">✓</span> : !c.localApi && !hold(c) && <Icon name="next" />}
      </button>
    );
  }

  if (!home?.editable)
    return (
      <div className="sp sp-flat add-device" data-testid="add-device">
        <p role={error ? "alert" : "status"}>
          {home ? explain(new Refusal(403, "")) : error || tr("Even geduld…", "One moment…")}
        </p>
        <button type="button" onClick={leave}>‹ {tr("Terug", "Back")}</button>
      </div>
    );

  if (unsaved && step === "find")
    return (
      <div className="sp sp-flat add-device" data-testid="add-device">
        <p role="status">{tr("Je indeling heeft wijzigingen die nog niet zijn bewaard. Bewaar die eerst.", "Your layout has unsaved changes. Save them first.")}</p>
        {primary(tr("Naar je indeling", "Go to your layout"), () => { window.location.hash = "manage/settings/house"; })}
      </div>
    );

  return (
    <div className="sp sp-flat add-device" data-testid="add-device" data-step={step}>
      {stage < 3 && (
        <ol className="add-steps" aria-label={tr("Stappen", "Steps")}>
          {[tr("Vinden", "Find"), tr("Toegang geven", "Give access"), tr("Controleren", "Check")].map((label, i) => (
            <li key={label} data-done={i < stage} aria-current={i === stage ? "step" : undefined}>{label}</li>
          ))}
        </ol>
      )}
      <fieldset className="sp-form" disabled={busy || restart === "busy"}>
        {step === "find" && (
          <>
            <h3 ref={heading} tabIndex={-1}>{tr("Welk apparaat wil je toevoegen?", "Which device do you want to add?")}</h3>
            {me.restart_pending && (
              <div className="sp-detail">
                <p>{tr("Je laatste wijziging werkt pas als EMS opnieuw is gestart.", "Your last change only works once EMS has restarted.")}</p>
                <button type="button" onClick={() => { fail(""); go("restart"); }}>{tr("Nu opnieuw starten", "Restart now")}</button>
              </div>
            )}
            {searching && <p role="status" className="add-search">{tr("EMS zoekt op je thuisnetwerk. Dit duurt ongeveer tien seconden.", "EMS is searching your home network. This takes about ten seconds.")}</p>}
            {!searching && !found && primary(tr("Zoek apparaten", "Search for devices"), () => void find())}
            {found && !open_.length && <p role="status">{tr("Geen nieuwe apparaten gevonden.", "No new devices found.")}</p>}
            {rows("")}
            {(["meter", "restart", "silent"] as const).map((w) => open_.some((c) => hold(c) === w) && (
              <section key={w} className="add-later">
                <h4>{{
                  meter: tr("Kan na je slimme meter", "After your smart meter"),
                  restart: tr("Kan na opnieuw starten", "After a restart"),
                  silent: tr("Kan zodra je slimme meter meet", "Once your smart meter measures"),
                }[w]}</h4>
                {rows(w)}
              </section>
            ))}
            {found?.some((c) => c.used) && (
              <section className="add-later">
                <h4>{tr("Al toegevoegd", "Already added")}</h4>
                {found.filter((c) => c.used).map(row)}
              </section>
            )}
            {found && <button type="button" onClick={() => void find()}>{tr("Opnieuw zoeken", "Search again")}</button>}
            {!searching && missing}
          </>
        )}

        {step === "missing" && types && (
          <>
            <h3 ref={heading} tabIndex={-1}>{tr("Wat voor apparaat is het?", "What kind of device is it?")}</h3>
            {(["p1", "battery", "kwh", "plug", "charger", "car", "ha"] as DeviceType[]).map((t) => (
              <button type="button" className="sp-line" key={t} onClick={() => { reset(); if (t === "ha") { choose(undefined); void openHub(); } else { pick(t); setTypes(false); } }}>
                <Mark type={t} />
                <span>
                  <b>{typeName(t)}</b>
                  <small>{{
                    p1: "HomeWizard P1", battery: "Indevolt", kwh: tr("HomeWizard kWh-meter", "HomeWizard kWh meter"),
                    plug: "HomeWizard · Shelly · Matter", charger: "Peblar Business", car: tr("Accustand via Tibber", "Battery level via Tibber"),
                    ha: tr("Stekkers van elk merk", "Plugs of any brand"),
                  }[t]}</small>
                </span>
                <Icon name="next" />
              </button>
            ))}
            <small>{tr("Een ander merk kan EMS nog niet uitlezen.", "EMS cannot read other brands yet.")}</small>
          </>
        )}
        {step === "missing" && !types && (
          <>
            <h3 ref={heading} tabIndex={-1}>{typeName(type)}</h3>
            {type === "plug" && (
              <>
                <p>{tr("Van welk merk is de stekker?", "Which brand is the plug?")}</p>
                {([["homewizard", "HomeWizard Energy Socket"], ["shelly", "Shelly"], ["matter", tr("Aqara of ander Matter-merk", "Aqara or another Matter brand")],
                  ["ha", tr("Via Home Assistant", "Through Home Assistant")]] as [Platform, string][]).map(([p, label]) => (
                  <button type="button" className="sp-line" key={p} onClick={() => { choose(undefined); if (plugData?.editable) void findPlug(p); else fail(needsMeter()); }}>
                    <PlugIcon /><span>{label}</span><Icon name="next" />
                  </button>
                ))}
              </>
            )}
            {type === "car" && (
              <>
                <p>{tr("EMS leest de accustand van je auto via Tibber. Je kiest je auto en koppelt Tibber bij Accustand en laadadvies.", "EMS reads your car's battery level through Tibber. You pick your car and link Tibber under Battery level and advice.")}</p>
                {primary(tr("Ga naar accustand en laadadvies", "Go to battery level and advice"), () => { window.location.hash = "manage/settings/ev"; })}
              </>
            )}
            {["p1", "battery", "kwh", "charger"].includes(type) && (
              <>
                <p>{tr("Controleer dit en zoek opnieuw.", "Check this and search again.")}</p>
                <ul className="add-tips">{tips(type).map((t) => <li key={t}>{t}</li>)}</ul>
                {primary(tr("Opnieuw zoeken", "Search again"), () => void find())}
                <Address type={type} use={(ips) => start({ type, ips, brand: "", model: "", used: false, localApi: false })} />
              </>
            )}
          </>
        )}

        {step === "link" && (
          <form className="sp-form" onSubmit={(e) => { e.preventDefault(); void linkHub(); }}>
            <h3 ref={heading} tabIndex={-1}>{tr("Koppel Home Assistant", "Link Home Assistant")}</h3>
            <ol className="add-tips">
              <li><a href={tokenCreateUrl(url)} target="_blank" rel="noreferrer">{tr("Open Home Assistant", "Open Home Assistant")}</a>{" "}<small className="add-url">{url}</small></li>
              <li>{tr("Kies onderaan Token aanmaken en noem hem EMS.", "At the bottom, choose Create token and name it EMS.")}</li>
              <li>{tr("Kopieer de code en plak hem hier.", "Copy the code and paste it here.")}</li>
            </ol>
            <label>{tr("Toegangscode", "Access code")}
              <input type="password" autoComplete="off" spellCheck={false} value={secret} onChange={(e) => type_(e.target.value)} />
            </label>
            <details>
              <summary>{tr("Gebruik je een ander adres?", "Do you use another address?")}</summary>
              <label>{tr("Adres van Home Assistant", "Home Assistant address")}
                <input value={url} autoComplete="off" spellCheck={false} onChange={(e) => setUrl(e.target.value)} />
              </label>
            </details>
            {validateHaUrlClient(url).httpLanWarning && (
              <p className="sp-warn">{tr("Dit adres is niet beveiligd. Gebruik https://.", "This address is not secured. Use https://.")}</p>
            )}
            <button type="submit" className="sp-primary" disabled={!secret.trim()}>{tr("Koppelen", "Link")}</button>
          </form>
        )}

        {step === "pick" && Array.isArray(hub) && (
          <>
            <h3 ref={heading} tabIndex={-1}>{tr("Welke stekkers?", "Which plugs?")}</h3>
            {hub.some((o) => !o.used && o.usable)
              ? plugsHere.length > 0 && <p>{tr("Herken je ze aan wat ze nu verbruiken?", "Do you recognise them by what they use now?")}</p>
              : <p role="status">{tr("Geen nieuwe stekkers gevonden.", "No new plugs found.")}</p>}
            <PlugList options={hub.filter((o) => !o.used && o.usable)} row={(o) => (
              <label className="sp-line sp-confirm" key={o.id}>
                <input type="checkbox" checked={picked.includes(o.id)}
                  onChange={(e) => tick((all) => (e.target.checked ? [...all, o.id] : all.filter((id) => id !== o.id)))} />
                <span><b>{o.name}</b><small>{o.detail}</small></span>
                {o.watts != null && !o.old && <small className="add-live">{watts(o.watts)}</small>}
              </label>
            )} />
            {plugsHere.length > 1 && (
              <button type="button" onClick={() => tick(plugsHere.every((o) => picked.includes(o.id)) ? [] : plugsHere.map((o) => o.id))}>
                {plugsHere.every((o) => picked.includes(o.id)) ? tr("Niets kiezen", "Select none") : tr("Alles kiezen", "Select all")}
              </button>
            )}
            <button type="button" onClick={() => void run(async () => { tick([]); await loadHub(); }, "ha")}>{tr("Lijst vernieuwen", "Refresh list")}</button>
            {primary(picked.length ? tr(`Verder met ${picked.length}`, `Continue with ${picked.length}`) : tr("Kies een stekker", "Choose a plug"), review, !picked.length)}
          </>
        )}

        {step === "batch" && (
          <>
            <h3 ref={heading} tabIndex={-1}>{tr("Klopt dit?", "Is this right?")}</h3>
            {saved > 0 && <p role="status">{saved} {tr("toegevoegd. Deze nog niet:", "added. Not these yet:")}</p>}
            {items.map((item, i) => {
              const change = (next: Partial<Item>) => setItems((all) => all.map((x, n) => (n === i ? { ...x, ...next } : x)));
              return (
                <div className="sp-detail sp-form" key={item.option.id}>
                  <small className="add-item">
                    <span>{item.option.room || tr("Via Home Assistant", "Through Home Assistant")}</span>
                    <span>{item.failed ? <b className="sp-warn" role="alert">{item.failed}</b>
                      : item.option.watts != null ? `${tr("Meet nu", "Measures now")} ${watts(item.option.watts)}`
                      : `${item.option.kwh?.toLocaleString(locale(), { maximumFractionDigits: 2 }) ?? "—"} kWh`}</span>
                  </small>
                  <label>{tr("Naam", "Name")}
                    <input value={item.name} maxLength={40} onChange={(e) => change({ name: e.target.value })} />
                  </label>
                  <label>{tr("Wat zit eraan?", "What is plugged in?")}
                    <Kinds value={item.kind} kinds={plugData?.kinds} onChange={(k) => change({ kind: k })} />
                  </label>
                </div>
              );
            })}
            {mixed && (
              <fieldset className="add-choice">
                <legend>{tr("Staat er hier een al in EMS, via een andere koppeling?", "Is one of these already in EMS through another link?")}</legend>
                <label className="sp-confirm"><input type="radio" name="twins" checked={twins === "no"} onChange={() => setTwins("no")} />{tr("Nee", "No")}</label>
                <label className="sp-confirm"><input type="radio" name="twins" checked={twins === "yes"} onChange={() => setTwins("yes")} />{tr("Ja", "Yes")}</label>
                {twins === "yes" && <p className="sp-warn">{tr("Ga terug en vink die stekker uit. Anders telt hij dubbel.", "Go back and untick that plug. Otherwise it counts twice.")}</p>}
              </fieldset>
            )}
            {primary(saved || items.some((i) => i.failed) ? tr("Opnieuw proberen", "Try again") : items.length === 1 ? tr("Toevoegen", "Add") : tr(`${items.length} stekkers toevoegen`, `Add ${items.length} plugs`),
              () => void addAll(), items.some((i) => !i.name.trim()) || (mixed && twins !== "no"))}
            {saved > 0 && <button type="button" onClick={() => void finish(`${saved} ${saved === 1 ? tr("stekker", "plug") : tr("stekkers", "plugs")}`, "", saved)}>{tr("Overslaan", "Skip")}</button>}
          </>
        )}

        {step === "choose" && (
          <>
            <h3 ref={heading} tabIndex={-1}>{tr("Welke stekker is het?", "Which plug is it?")}</h3>
            {!options.length && (
              <>
                <p role="status">{tr("Geen stekker gevonden.", "No plug found.")}</p>
                <ul className="add-tips">{(platform === "matter" ? [tr("De stekker is gedeeld met de Matter Server op de EMS-computer.", "The plug is shared with the Matter Server on the EMS computer.")]
                  : platform === "homewizard" ? [tips("plug")[0], tr("In de HomeWizard-app staat 'Lokale API' aan voor deze stekker.", "In the HomeWizard app, 'Local API' is on for this plug."), tips("plug")[1]]
                  : tips("plug")).map((t) => <li key={t}>{t}</li>)}</ul>
                {primary(tr("Opnieuw zoeken", "Search again"), () => void findPlug(platform, chosen?.ips[0]))}
              </>
            )}
            <PlugList options={options} row={(o) => (
              <button type="button" className="sp-line" key={o.id} disabled={o.used || !o.usable}
                onClick={() => void run(async () => { await checkPlug(o.id, platform); }, "plug")}>
                {o.other ? <Icon name="insights" /> : <PlugIcon />}
                <span><b>{o.name}</b><small>{o.usable ? o.detail : tr("Geen energiemeting", "No energy readings")}</small></span>
                {o.used && <small>{tr("Al toegevoegd", "Already added")}</small>}
                {!o.used && <Icon name="next" />}
              </button>
            )} />
          </>
        )}

        {step === "access" && (access === "button" || access === "late") && (
          <>
            <h3 ref={heading} tabIndex={-1}>{tr("Druk op de knop van de stekker", "Press the button on the plug")}</h3>
            <div className="add-press" aria-hidden="true"><PlugIcon /></div>
            <p>{tr("Zo weet de stekker dat EMS hem mag uitlezen. Er gaat niets aan of uit.", "This tells the plug that EMS may read it. Nothing is switched on or off.")}</p>
            {access === "button"
              ? <p role="status" className="add-search">{tr("EMS wacht op de knop…", "EMS is waiting for the button…")}</p>
              : primary(tr("Opnieuw proberen", "Try again"), () => void run(async () => { await checkPlug(plug); }, "plug"))}
          </>
        )}
        {step === "access" && access === "password" && (
          <form className="sp-form" onSubmit={(e) => { e.preventDefault(); void run(async () => { await checkPlug(plug, platform, secret); }, "plug"); }}>
            <h3 ref={heading} tabIndex={-1}>{tr("Vul het wachtwoord van de stekker in", "Enter the plug's password")}</h3>
            <p>{tr("Je hebt dit wachtwoord zelf ingesteld in de Shelly-app.", "You set this password yourself in the Shelly app.")}</p>
            <label>{tr("Wachtwoord", "Password")}
              <input type="password" autoComplete="off" maxLength={128} value={secret} onChange={(e) => type_(e.target.value)} />
            </label>
            <button type="submit" className="sp-primary" disabled={!secret}>{tr("Verder", "Continue")}</button>
          </form>
        )}
        {step === "access" && access === "code" && (
          <form className="sp-form" onSubmit={(e) => { e.preventDefault(); void checkCharger(); }}>
            <h3 ref={heading} tabIndex={-1}>{tr("Vul de toegangscode van de laadpaal in", "Enter the charger's access code")}</h3>
            <ol className="add-tips">
              <li><a href={`http://${chosen?.ips[0]}`} target="_blank" rel="noreferrer">{tr("Open de pagina van je laadpaal", "Open your charger's page")}</a></li>
              <li>{tr("Ga naar de instellingen voor de lokale REST API en kies alleen lezen (ReadOnly).", "Go to the local REST API settings and choose ReadOnly.")}</li>
              <li>{tr("Kopieer daar de toegangscode (API-token).", "Copy the access code (API token) there.")}</li>
            </ol>
            <label>{tr("Toegangscode", "Access code")}
              <input type="password" autoComplete="off" spellCheck={false} maxLength={128} value={secret} onChange={(e) => type_(e.target.value)} />
            </label>
            {observe !== undefined && (
              <>
                <p role="alert" className="sp-warn">{tr("Deze code mag de laadpaal ook bedienen. Kies liever alleen lezen op de laadpaal.", "This code may also control the charger. Prefer ReadOnly on the charger.")}</p>
                <label className="sp-confirm">
                  <input type="checkbox" checked={observe} onChange={(e) => consent(e.target.checked)} />
                  {tr("Toch gebruiken. EMS leest alleen uit.", "Use it anyway. EMS only reads.")}
                </label>
              </>
            )}
            <button type="submit" className="sp-primary" disabled={!secret.trim()}>{tr("Verder", "Continue")}</button>
          </form>
        )}

        {step === "check" && reading && (
          <>
            <h3 ref={heading} tabIndex={-1}>{tr("Klopt dit?", "Is this right?")}</h3>
            <div className="sp-detail add-proof" role="status">
              <Mark type={type} />
              <span><small>{typeName(type)}</small><Proof reading={reading} /></span>
            </div>
            {reading.type === "battery" && reading.total == null && (
              <p className="sp-warn">{chosen && chosen.ips.length > 1
                ? tr("Niet alle torens geven antwoord. Zet ze aan en zoek opnieuw.", "Not every tower responds. Switch them on and search again.")
                : tr("EMS ziet nog niet alle torens. Heb je er meer? Zet ze aan en zoek opnieuw.", "EMS does not see every tower yet. Do you have more? Switch them on and search again.")}</p>
            )}
            {(type === "p1" || type === "battery") && <Replaces current={String(values?.[type === "p1" ? "meters.p1_ip" : "battery.indevolt_ip"] ?? "")} ip={chosen?.ips[0]} />}
            {reading.type === "kwh" && (
              <fieldset className="add-choice">
                <legend>{tr("Wat meet deze meter?", "What does this meter measure?")}</legend>
                {([["solar", tr("Zonnepanelen", "Solar panels")], ["car", tr("Laadpaal van de auto", "Car charger")], ["heat", tr("Warmtepomp", "Heat pump")], ["other", tr("Iets anders", "Something else")]] as const).map(([r, label]) => (
                  <label key={r} className="sp-confirm"><input type="radio" name="meter-role" checked={role === r} onChange={() => { setRole(r); setName(r === "heat" ? label : ""); }} />{label}</label>
                ))}
              </fieldset>
            )}
            {(role === "solar" || role === "car") && <Replaces current={String(values?.[`meters.${role}_ip`] ?? "")} ip={chosen?.ips[0]} />}
            {reading.type === "plug" && (
              <label>{tr("Wat zit erop aangesloten?", "What is plugged in?")}
                <Kinds value={kind} kinds={plugData?.kinds} onChange={(id) => {
                  const next = plugData?.kinds.find((k) => k.id === id);
                  setKind(id);
                  setName(id === "solar" ? tr("Zonnepanelen", "Solar panels") : id === "car" ? tr("Auto", "Car")
                    : next && next.id !== "other" ? tr(next.nl, next.en) : "");
                }} />
              </label>
            )}
            {((reading.type === "plug" && kind) || other) && (
              <label>{tr("Naam", "Name")}
                <input value={name} maxLength={40} onChange={(e) => setName(e.target.value)} />
              </label>
            )}
            {mixed && (
              <label className="sp-confirm">
                <input type="checkbox" checked={distinct} onChange={(e) => confirmDistinct(e.target.checked)} />
                {tr("Deze stekker staat nog niet in EMS via een andere koppeling.", "This plug is not in EMS through another link yet.")}
              </label>
            )}
            {reading.type === "charger" && reading.ev && (
              <label className="sp-confirm">
                <input type="checkbox" checked={same} onChange={(e) => confirmSame(e.target.checked)} />
                {tr("Dit is de laadpaal die mijn energiemeter ook meet.", "This is the charger that my energy meter measures too.")}
              </label>
            )}
            {other && !meterReady && <p className="sp-warn">{needsMeter()}</p>}
            {other && meterReady && restartFirst && (
              <>
                <p className="sp-warn">{restartNote()}</p>
                <button type="button" onClick={() => { fail(""); go("restart"); }}>{tr("Nu opnieuw starten", "Restart now")}</button>
              </>
            )}
            {primary(tr("Toevoegen", "Add"), () => void add(),
              (reading.type === "kwh" && (!role || (other && (!meterReady || restartFirst || !name.trim())))) ||
              (reading.type === "plug" && (!kind || !name.trim() || (mixed && !distinct))) ||
              (reading.type === "charger" && reading.ev && !same) ||
              (reading.type === "battery" && reading.total == null && !!chosen && chosen.ips.length > 1))}
          </>
        )}

        {step === "fit" && fitting && (
          <>
            <h3 ref={heading} tabIndex={-1}>{tr("Nog één vraag", "One more question")}</h3>
            <p>{tr("Je meters tellen samen op tot meer dan je hele huis. Waarschijnlijk meet een andere meter dit apparaat ook.", "Your meters add up to more than your whole home. Another meter probably measures this device too.")}</p>
            <label>{tr("Welke meter meet dit apparaat ook?", "Which meter measures this device too?")}
              <select value={parent} onChange={(e) => setParent(e.target.value)}>
                <option value="grid">{tr("Geen, alleen de slimme meter", "None, only the smart meter")}</option>
                {fitting.home.layout.nodes.filter((n) => n.kind === "meter" && n.source !== fitting.source).map((n) => (
                  <option key={n.id} value={n.id}>{n.name || n.location || typeName("kwh")}</option>
                ))}
              </select>
            </label>
            {primary(tr("Verder", "Continue"), () => void run(() => place(fitting.source, parent)))}
          </>
        )}

        {step === "done" && (
          <>
            <h3 ref={heading} tabIndex={-1}>✓ {title} {plural ? tr("toegevoegd", "added") : tr("is toegevoegd", "has been added")}</h3>
            {note ? <p>{note} <a href="#manage/settings/house">{tr("Open je indeling", "Open your layout")}</a></p>
              : stopped ? <p role="alert" className="sp-warn">{tr("Je hebt een apparaat vervangen. EMS kijkt daarom alleen mee en stuurt je accu niet aan tot je opnieuw live gaat.", "You replaced a device. EMS therefore only watches and does not control your battery until you go live again.")} <a href="#manage/settings/control">{tr("Naar bediening", "Go to control")}</a></p>
              : me.restart_pending ? <p>{tr("Start EMS opnieuw als je alles hebt toegevoegd.", "Restart EMS once you have added everything.")}</p>
              : <p>{tr("Je ziet de meting bij Alle apparaten.", "You see the reading under All devices.")}</p>}
            <button type="button" onClick={() => { reset(); if (found) go("find"); else void find(); }}>{tr("Nog een apparaat toevoegen", "Add another device")}</button>
            {primary(tr("Klaar", "Done"), () => (me.restart_pending ? go("restart") : leave()))}
          </>
        )}

        {step === "restart" && (
          <>
            <h3 ref={heading} tabIndex={-1}>{tr("EMS moet één keer opnieuw starten", "EMS needs to restart once")}</h3>
            {restart === "manual" ? (
              <p role="status">{tr("Dat kan niet vanuit dit scherm. Stop EMS op de computer waarop het draait en start het daar opnieuw.", "That is not possible from this screen. Stop EMS on the computer that runs it and start it there again.")}</p>
            ) : restart === "busy" ? (
              <p role="status" className="add-search">{tr("EMS start opnieuw. Laat dit scherm open.", "EMS is restarting. Keep this screen open.")}</p>
            ) : restart === "late" ? (
              <p role="alert">{tr("Het duurt langer dan normaal. Herlaad deze pagina over een minuut.", "This takes longer than usual. Reload this page in a minute.")}</p>
            ) : (
              <>
                <p>{tr("Daarna doen je nieuwe apparaten mee. Het duurt ongeveer een minuut.", "Your new devices then join in. It takes about a minute.")}</p>
                {primary(tr("Nu opnieuw starten", "Restart now"), () => void reboot())}
              </>
            )}
            {restart !== "busy" && <button type="button" onClick={leave}>{tr("Later", "Later")}</button>}
          </>
        )}
        {busy && <p role="status">{tr("Even geduld…", "One moment…")}</p>}
      </fieldset>
      {error && <p role="alert" className="sp-warn">{error}</p>}
      {stage < 3 && step !== "fit" && (
        <button type="button" disabled={busy} onClick={() => {
          if (step === "find") return leave();
          if (step === "missing" && !types) { fail(""); return setTypes(true); }
          if (step === "batch" && !saved) { fail(""); return go("pick"); }
          const manual = step !== "missing" && !chosen?.brand && type !== "ha";
          const t = type;
          reset();
          if (manual) { pick(t); setTypes(false); go("missing"); } else go("find");
        }}>‹ {step === "find" ? tr("Annuleren", "Cancel") : tr("Terug", "Back")}</button>
      )}
    </div>
  );
}

function Kinds({ value, kinds = [], onChange }: { value: string; kinds?: PlugData["kinds"]; onChange: (kind: string) => void }) {
  return (
    <select value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="" disabled>{tr("Kies een apparaat", "Choose an appliance")}</option>
      <option value="solar">{tr("Zonnepanelen", "Solar panels")}</option>
      <option value="car">{tr("Auto", "Car")}</option>
      {kinds.map((k) => <option key={k.id} value={k.id}>{tr(k.nl, k.en)}</option>)}
    </select>
  );
}

function Proof({ reading }: { reading: Reading }) {
  if (reading.type === "battery") {
    const levels = reading.towers.filter((t) => t.soc_pct != null);
    const weight = levels.reduce((sum, t) => sum + (t.capacity_kwh ?? 1), 0);
    const level = levels.length ? Math.round(levels.reduce((sum, t) => sum + t.soc_pct! * (t.capacity_kwh ?? 1), 0) / weight) : null;
    return (
      <b>
        {[
          level != null && `${level}% ${tr("vol", "full")}`,
          reading.total != null && `${reading.total.toLocaleString(locale())} kWh`,
          reading.towers.length > 1 && `${reading.towers.length} ${tr("torens", "towers")}`,
        ].filter(Boolean).join(" · ")}
      </b>
    );
  }
  if (reading.type === "p1")
    return <b>{reading.watts < 0 ? tr("Je levert nu terug: ", "You export now: ") : tr("Je huis gebruikt nu van het net: ", "Your home now takes from the grid: ")}{watts(Math.abs(reading.watts))}</b>;
  if (reading.type === "plug" && reading.watts == null)
    return <b>{tr("Meterstand: ", "Meter reading: ")}{reading.kwh?.toLocaleString(locale(), { maximumFractionDigits: 2 }) ?? "—"} kWh</b>;
  if (reading.type === "plug" && reading.since)
    return <b>{lastReading(reading.since)}: {watts(reading.watts)}</b>;
  if (reading.type === "kwh" && delivers(reading.watts))
    return <b>{tr("Levert nu: ", "Delivers now: ")}{watts(-reading.watts)}</b>;
  return <b>{tr("Meet nu: ", "Measures now: ")}{watts(reading.watts)}</b>;
}

function Replaces({ current, ip }: { current: string; ip?: string }) {
  return current && current !== ip
    ? <p className="sp-warn">{tr("Dit apparaat vervangt het apparaat dat EMS nu hiervoor gebruikt.", "This device replaces the one EMS uses for this now.")}</p>
    : null;
}

/** Last resort for a device on another network segment. */
function Address({ type, use }: { type: DeviceType; use: (ips: string[]) => void }) {
  const [text, set] = useState("");
  const [wrong, warn] = useState(false);
  return (
    <details>
      <summary>{tr("Geavanceerd", "Advanced")}</summary>
      <form className="sp-form" onSubmit={(e) => {
        e.preventDefault();
        const ips = splitAddresses(text);
        const ok = ips.length > 0 && ips.length <= (type === "battery" ? 6 : 1) && ips.every(privateAddress) && new Set(ips).size === ips.length;
        warn(!ok);
        if (ok) use(ips);
      }}>
        <label>{tr("IP-adres van het apparaat", "IP address of the device")}
          <input value={text} autoComplete="off" spellCheck={false} placeholder="192.168.1.50" onChange={(e) => { set(e.target.value); warn(false); }} />
        </label>
        {type === "battery" && <small>{tr("Meer torens? Zet een komma tussen de adressen, de hoofdtoren eerst.", "More towers? Put a comma between the addresses, main tower first.")}</small>}
        {wrong && <p role="alert" className="sp-warn">{tr("Dit is geen adres op je thuisnetwerk. Het ziet eruit als 192.168.1.50.", "This is not an address on your home network. It looks like 192.168.1.50.")}</p>}
        <button type="submit">{tr("Apparaat controleren", "Check device")}</button>
      </form>
    </details>
  );
}
