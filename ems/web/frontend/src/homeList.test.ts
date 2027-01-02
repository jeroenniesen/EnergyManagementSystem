import { describe, expect, it } from "vitest";
import type { HomeDevice } from "./AllDevices";
import { belongs, houseHash, isHouseHash, keyFromHash, keyOf, loose, needsCheck } from "./homeList";
import { parseAppHash } from "./settingsRoute";

const d = (id: string, kind = id) => ({ id, kind }) as HomeDevice;
const n = (id: string, kind: string, source = "") => ({ id, kind, source });

describe("one list for the home", () => {
  it("gives every device an address, and keeps the old ones working", () => {
    expect(keyFromHash("#" + houseHash("plug-a b"))).toBe("plug-a b");
    expect(keyFromHash("#manage/settings/devices/plug-a")).toBe("plug-a");
    for (const hash of ["#manage/settings/house", "#manage/settings/devices", "#manage/settings/house/%E0%A4%A", "#manage"])
      expect(keyFromHash(hash)).toBe("");
    for (const hash of ["#manage/settings/devices", "#manage/settings/devices/grid", "#" + houseHash("grid")]) {
      expect(parseAppHash(hash)).toMatchObject({ settingsSection: "house", settingsSectionKnown: true });
      expect(isHouseHash(hash)).toBe(true);
    }
    for (const hash of ["#manage", "#manage/settings", "#manage/settings/home"]) expect(isHouseHash(hash)).toBe(true);
    for (const hash of ["#manage/settings/battery", "#manage/system", "#"]) expect(isHouseHash(hash)).toBe(false);
    expect(parseAppHash("#manage/settings/battery/x").settingsSection).toBeUndefined();
  });
  it("matches a part of the layout with the device that measures it", () => {
    expect(belongs(n("d1", "charger", "charger"), d("charger"))).toBe(true);
    expect(belongs(n("d1", "charger", "ev"), d("car-meter"))).toBe(true);
    expect(belongs(n("d1", "charger"), d("charger"))).toBe(false); // drawn, not linked
    expect(belongs(n("d2", "solar", "device:x"), d("solar"))).toBe(false);
    const nodes = [n("m1", "meter", "device:x"), n("h", "heat"), n("c1", "charger", "ev"), n("c2", "charger", "charger")];
    const all = [d("meter-m1", "meter"), d("grid"), d("charger")];
    expect(nodes.map((x) => keyOf(x, all, nodes))).toEqual(["meter-m1", "node-h", "charger", "node-c2"]);
  });
  it("loses no device that has no place in the layout", () => {
    const all = [d("grid"), d("solar"), d("car"), d("plug-a", "plug"), d("x", "appliance")];
    const rest = loose([n("grid", "grid", "grid")], all);
    expect(rest.energy.map((x) => x.id)).toEqual(["solar", "car"]);
    expect([rest.plugs.length, rest.appliances.length]).toEqual([1, 1]);
  });
  it("asks to check the layout only when that is needed", () => {
    const calm = { dirty: false, draft: false, active: {}, issues: [] };
    expect(needsCheck(calm)).toBe("");
    expect(needsCheck({ ...calm, issues: [{ code: "missing" }] })).toBe(""); // a meter that is silent for a moment
    expect(needsCheck({ ...calm, issues: [{ code: "overlap" }] })).toBe("mismatch");
    expect(needsCheck({ ...calm, draft: true })).toBe("unconfirmed");
    expect(needsCheck({ ...calm, active: null })).toBe("unconfirmed");
    expect(needsCheck({ ...calm, dirty: true })).toBe("changed");
  });
});
