import { describe, expect, it } from "vitest";
import { deviceRows } from "./InstallationStatus";

describe("installation readings", () => {
  const values = { "battery.indevolt_ip": "a", "battery.indevolt_ips_extra": " b, ",
    "meters.car_ip": "c", "meters.solar_ip": "", "meters.p1_ip": "d" };
  const fresh = { state: "fresh" };
  const signals = { grid: fresh, solar: fresh, ev: fresh, battery: fresh };
  const status = { soc_pct: 68, grid_power_w: 0, house_load_w: 1000, non_ev_load_w: 400 };
  it("uses each tower's reading rather than copying the aggregate", () => {
    const rows = deviceRows(values, signals, status, [
      { ip: "b", online: false, soc_pct: 75 }, { ip: "a", online: true, soc_pct: 50 },
    ]);
    expect(rows.map(r => r.reading)).toEqual(["50%", null, "0 W", "600 W"]);
    expect(rows[1].state).toBe("missing");
    expect(deviceRows(values, signals, status)[0].reading).toBeNull();
  });
  it("does not mistake old or absent meter readings for zero", () => {
    const rows = deviceRows(values, { ...signals, grid: { state: "stale" } }, status);
    expect(rows.every(r => r.reading === null)).toBe(true);
    expect(deviceRows({}, signals, status)).toEqual([]);
  });
});
