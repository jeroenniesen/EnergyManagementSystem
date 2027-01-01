import { describe, expect, it } from "vitest";
import { directory, fieldOwner, serviceLinks, topicFor, topics } from "./settingsMap";
import { SETTINGS_SECTION_IDS, parseAppHash, serialiseAppHash } from "./settingsRoute";

describe("settings directory", () => {
  it("keeps every section and service reachable and bookmarkable", () => {
    const tasks = Object.values(directory).flat();
    expect(new Set([...topics, ...tasks])).toEqual(new Set([...SETTINGS_SECTION_IDS, ...serviceLinks]));
    for (const id of SETTINGS_SECTION_IDS) {
      expect(parseAppHash(serialiseAppHash("manage", "settings", id))).toMatchObject({
        settingsSection: id, settingsSectionKnown: true,
      });
    }
  });

  it("links to one installation editor from several topics", () => {
    for (const id of ["grid", "charger"]) {
      expect(directory.vehicle).toContain(id);
      expect(topicFor(id)).toBe("home");
    }
    expect(topicFor("house")).toBe("home");
  });

  it.each([
    ["control.grid_fuse", "control", "grid"], ["control.grid_limit_w", "control", "grid"],
    ["ev.circuit_a", "ev", "grid"], ["ev.charger_kw", "ev", "charger"],
    ["house.charger_load_balancing", "house", "charger"], ["ev.soc_source", "ev", "ev"],
    ["connection.use_live_prices", "connection", "prices"], ["notify.apns_key", "notify", "delivery"],
    ["notify.ntfy_url", "notify", "delivery"], ["strategy.nightly_full", "strategy", "strategy"],
  ])("keeps %s in the intended editor", (key, group, expected) => {
    expect(fieldOwner({key, group})).toBe(expected);
  });
});
