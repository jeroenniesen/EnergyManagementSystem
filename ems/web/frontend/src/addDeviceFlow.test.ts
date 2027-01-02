import { describe, expect, test } from "vitest";

import { candidates, guessKind, privateAddress, roleSettings, selectable, splitAddresses, waitsFor, waitsForRestart } from "./addDeviceFlow";

const tower = (ip: string, role: string, used = false) =>
  ({ kind: "battery", ip, brand: "Indevolt", model: "SolidFlex", detail: `5.4 kWh · ${role}`, used });

describe("add device", () => {
  test("all towers of one battery are one device, main tower first", () => {
    const list = candidates([tower("192.168.1.5", "slave"), tower("192.168.1.6", "master")]);
    expect(list).toHaveLength(1);
    expect(list[0].ips).toEqual(["192.168.1.6", "192.168.1.5"]);
  });

  test("two main towers are never joined by a guess", () => {
    const list = candidates([tower("192.168.1.5", "master"), tower("192.168.1.6", "master"), tower("192.168.1.7", "slave")]);
    expect(list.map((c) => c.ips.length)).toEqual([1, 1, 1]);
  });

  test("a battery with a new tower can be added again", () => {
    const [battery] = candidates([tower("192.168.1.6", "master", true), tower("192.168.1.5", "slave")]);
    expect(battery.used).toBe(false);
  });

  test("new devices come first and unknown kinds stay out", () => {
    const plug = { kind: "plug", ip: "192.168.1.9", brand: "Shelly", model: "Plug S" };
    const list = candidates([
      { kind: "p1", ip: "192.168.1.2", brand: "HomeWizard", model: "P1", used: true }, plug, { ...plug, kind: "toaster" }]);
    expect(list.map((c) => c.type)).toEqual(["plug", "p1"]);
    expect(list.map(selectable)).toEqual([true, false]);
  });

  test("a meter without its local API cannot be chosen", () => {
    const [meter] = candidates([{ kind: "kwh", ip: "192.168.1.2", brand: "HomeWizard", model: "kWh", needs_local_api: true }]);
    expect(selectable(meter)).toBe(false);
  });

  test("addresses must be on the home network", () => {
    expect(splitAddresses("192.168.1.2, 10.0.0.3")).toEqual(["192.168.1.2", "10.0.0.3"]);
    expect(["192.168.1.2", "10.0.0.3", "172.16.0.1"].every(privateAddress)).toBe(true);
    expect(["8.8.8.8", "172.32.0.1", "192.168.1", "192.168.1.300", "http://192.168.1.2"].some(privateAddress)).toBe(false);
  });

  test("a replaced battery does not keep the old extra towers", () => {
    expect(roleSettings("battery", ["192.168.1.6"])).toEqual({
      "connection.use_live_devices": true, "battery.indevolt_ip": "192.168.1.6", "battery.indevolt_ips_extra": "",
    });
    expect(roleSettings("solar", ["192.168.1.8"])).toEqual({
      "connection.use_live_devices": true, "meters.solar_ip": "192.168.1.8",
    });
  });

  test("a saved solar meter without a reading waits for the restart", () => {
    expect(waitsForRestart({ "meters.solar_ip": "192.168.1.8" }, { grid: 1 })).toBe(true);
    expect(waitsForRestart({ "meters.solar_ip": "192.168.1.8" }, { grid: 1, solar: 0 })).toBe(false);
    expect(waitsForRestart({}, { grid: 1 })).toBe(false);
  });

  test("says up front what has to happen first", () => {
    const now = { measuring: false, meter: false, restart: false, plugs: false };
    expect((["p1", "battery", "kwh"] as const).map((t) => waitsFor(t, now))).toEqual(["", "", ""]);
    expect((["charger", "plug", "ha"] as const).map((t) => waitsFor(t, now))).toEqual(["meter", "meter", "meter"]);
    expect(waitsFor("ha", { ...now, meter: true, restart: true })).toBe("restart");
    expect(waitsFor("charger", { ...now, meter: true })).toBe("silent");
    expect(waitsFor("charger", { measuring: true, meter: true, restart: false, plugs: true })).toBe("");
  });

  test("guesses the appliance from its name", () => {
    expect(["Smart Plug Wasmachine", "Droger", "Smart Plug TV", "Vaatwasser", "Smart Plug Overloop 2e", "Tv-lamp"].map(guessKind))
      .toEqual(["washer", "dryer", "tv", "dishwasher", "other", "tv"]);
  });
});
