import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { DeviceRow, flow, reading, summary, type Entity, type HomeDevice } from "./AllDevices";
import { RolesView, remaining, type Roles } from "./DeviceRoles";

const entity = (key: string, value: number | null, more: Partial<Entity> = {}): Entity => ({
  key, name: { nl: key, en: key }, unit: "W", extra: false, value, text: null, estimated: false,
  state: value == null ? "missing" : "fresh", at: null, ...more,
});
const plug: HomeDevice = {
  id: "plug-a", kind: "plug", name: { nl: "Droger", en: "Dryer" }, brand: "Shelly", model: "Plug S",
  room: "", state: "fresh", parts: [], plug: "a", purpose: "appliance", switching: false,
  entities: [entity("power", 85), entity("voltage", 231, { unit: "V", extra: true })],
  settings: [{ key: "power_on_state", name: { nl: "Na stroomuitval", en: "After a power cut" },
    value: "restore", confirm: "off", allowed: false, options: [{ key: "restore", name: { nl: "Laatste", en: "Last" } }] }],
  actions: [{ key: "turn_off", name: { nl: "Zet uit", en: "Turn off" }, confirm: true, allowed: false }],
};

describe("device overview", () => {
  it("shows unknown as a dash and zero as zero", () => {
    expect(reading(entity("power", null))).toBe("—");
    expect(reading(entity("power", 0))).toBe("0\u00a0W");
    expect(reading(entity("power", 999))).toBe("999\u00a0W");
    expect(reading(entity("power", 11040))).toBe("11,04\u00a0kW");
    expect(reading(entity("soc", 71.4, { unit: "%", estimated: true }))).toBe("≈ 71%");
  });
  it("says the direction in words", () => {
    expect(flow("grid", -420)).toBe("Teruglevering");
    expect(flow("battery", -420)).toBe("Laadt");
    expect(flow("battery", 420)).toBe("Ontlaadt");
    expect(flow("plug", 420)).toBe("");
  });
  it("keeps extra data apart and controls away from readers", () => {
    const view = renderToStaticMarkup(<DeviceRow device={plug} open />);
    expect(view).toContain("Meer gegevens");
    expect(view).not.toContain("Na stroomuitval");
  });
  it("offers no switch until the owner allows it", () => {
    const view = renderToStaticMarkup(<DeviceRow device={plug} open editable />);
    expect(view).not.toContain("Zet uit");
    expect(view).toContain("Schakelen staat uit");
    const on = { ...plug, actions: [{ ...plug.actions[0], allowed: true }] };
    expect(renderToStaticMarkup(<DeviceRow device={on} open editable />)).toContain("Zet uit");
  });
  it("offers only the switch that changes something", () => {
    const switched = (nl: string, en: string) => renderToStaticMarkup(<DeviceRow open editable device={{ ...plug,
      entities: [...plug.entities, entity("switch", null, { extra: true, state: "fresh", text: { nl, en } })],
      actions: [{ key: "turn_on", name: { nl: "Zet aan", en: "Turn on" }, confirm: false, allowed: true },
        { ...plug.actions[0], allowed: true }] }} />);
    expect(switched("Aan", "On")).toContain("Staat aan");
    expect(switched("Aan", "On")).not.toContain("Zet aan");
    expect(switched("Uit", "Off")).toContain("Zet aan");
    expect(switched("Uit", "Off")).not.toContain("Zet uit");
  });
  it("leaves a total without a name out of the list", () => {
    const today = entity("energy_today", 1.3, { unit: "kWh" });
    expect(summary({ ...plug, entities: [entity("power", 85), today] })).toBe("85\u00a0W");
    expect(summary({ ...plug, entities: [entity("power", null), today] })).toBe("—");
  });
});

describe("device roles", () => {
  const evidence = { since: "2027-01-01T12:00:00Z", hours: 20, min_days: 7, min_hours: 160,
    last_difference: null, passed: false,
    checks: { days: false, hours: false, outage: true, restart: false } };
  const roles: Roles = { available: true, editable: true, leading: false, evidence,
    chosen: { leading: false, solar: ["meter"], ev: ["meter"] } };
  const html = (data: Roles) => renderToStaticMarkup(<RolesView data={data} save={() => undefined} />);

  it("offers nothing before the proof is complete", () => {
    expect(remaining(evidence)).toEqual(["7 dagen meelopen", "een herstart van EMS"]);
    expect(html(roles)).not.toContain("<button");
  });
  it("can switch on after the proof, for an administrator", () => {
    const passed = { ...roles, evidence: { ...evidence, passed: true } };
    expect(html(passed)).toContain("Nieuwe rekenwijze gebruiken");
    expect(html({ ...passed, editable: false })).not.toContain("<button");
    // Saved but not restarted: no second invitation.
    const waiting = html({ ...passed, pending: true, chosen: { leading: true, solar: ["meter"], ev: ["meter"] } });
    expect(waiting).toContain("na een herstart");
    expect(waiting).not.toContain("steeds dezelfde uitkomst");
  });
  it("does not say that all is well when the choice cannot be read", () => {
    const view = html({ ...roles, broken: true, pending: true, chosen: null });
    expect(view).toContain("niet leesbaar");
    expect(view).not.toContain("niets te doen");
  });
  it("separates active and pending sources, and explains unavailable power", () => {
    const view = html({ ...roles, leading: true, pending: true, solar: ["meter"],
      chosen: { leading: true, solar: ["plug:a"], ev: ["meter"] },
      options: { solar: [{ key: "meter", name: "" }, { key: "plug:a", name: "Balkon" }],
        ev: [{ key: "plug:b", name: "Teller", issue: "power_required" }] } });
    expect(view).toMatch(/Nu in gebruik · .*De ingestelde meter.*Na herstart · .*Balkon/);
    expect(view).toContain("Actueel vermogen in watt nodig");
    expect(view).toMatch(/type="checkbox" disabled/);
  });
  it("lets solar come from another measured device", () => {
    const view = html({ ...roles, leading: true, chosen: { leading: true, solar: ["meter"], ev: ["meter"] },
      options: { solar: [{ key: "meter", name: "" }, { key: "plug:a", name: "Balkon" }], ev: [{ key: "meter", name: "" }] } });
    expect(view).toContain("Balkon");
    expect(view).toContain("Terug naar de oude rekenwijze");
  });
});
