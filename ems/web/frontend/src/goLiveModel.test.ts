import { describe, expect, it } from "vitest";

import { direction, dryRunEvidence, goLiveCheckRows, goLiveStage, shouldNudgeGoLive } from "./goLiveModel";

describe("goLiveStage / shouldNudgeGoLive", () => {
  it("classifies demo, starting, live and watching", () => {
    expect(goLiveStage({ dev_mode: "mock" })).toBe("demo");
    expect(goLiveStage({ dry_run_cause: "mock" })).toBe("demo");
    expect(goLiveStage({ live_writing_state: "starting" })).toBe("starting");
    expect(goLiveStage({ live_writing_state: "yes", live_writing: true })).toBe("live");
    // "yes" without live_writing true is not trusted as live (fail-safe).
    expect(goLiveStage({ live_writing_state: "yes", live_writing: false, dry_run: true })).toBe("watching");
    // Unknown status asserts nothing (no "isn't controlling" claim while loading / unreachable).
    expect(goLiveStage(null)).toBe("unknown");
  });

  it("separates armed-but-not-writing from watch-only", () => {
    expect(goLiveStage({ dev_mode: "live", dry_run: true, dry_run_cause: "settings_dry_run" })).toBe("watching");
    expect(goLiveStage({ dev_mode: "live", dry_run: false, dry_run_cause: "unarmed" })).toBe("watching");
    // Watch only off, but safety not ready → the server's reason, not "only watching".
    expect(goLiveStage({ dev_mode: "live", dry_run: false, dry_run_cause: null, live_writing_state: "no" })).toBe("blocked");
    expect(goLiveStage({ live_writing_state: "yes", live_writing: false, dry_run: false })).toBe("blocked");
  });

  it("nudges only for causes the resident can clear in the UI, never in demo", () => {
    expect(shouldNudgeGoLive({ dry_run: true, dry_run_cause: "settings_dry_run" })).toBe(true);
    expect(shouldNudgeGoLive({ dry_run: true, dry_run_cause: "unarmed" })).toBe(true);
    expect(shouldNudgeGoLive({ dry_run: true, dry_run_cause: "config_dry_run" })).toBe(false);
    expect(shouldNudgeGoLive({ dry_run: true, dry_run_cause: "no_live_prices" })).toBe(false);
    expect(shouldNudgeGoLive({ dev_mode: "mock", dry_run_cause: "settings_dry_run" })).toBe(false);
    expect(shouldNudgeGoLive({ live_writing_state: "yes", live_writing: true })).toBe(false);
  });
});

describe("dryRunEvidence", () => {
  const cf = (days: number, vsAuto: number | null, missing = 0) => ({
    days_used: days, days_missing_forecast: missing,
    deltas: { planner_vs_no_battery: vsAuto == null ? null : vsAuto + 5, planner_vs_auto: vsAuto },
  });

  it("supports going live only after enough days AND not losing to AUTO", () => {
    expect(dryRunEvidence(cf(14, 3.2))!.supportsLive).toBe(true);
    expect(dryRunEvidence(cf(5, 3.2))!.supportsLive).toBe(false);
    expect(dryRunEvidence(cf(14, -0.8))!.supportsLive).toBe(false);
    // Exactly equal to AUTO (or sub-cent) is no reason to switch.
    expect(dryRunEvidence(cf(14, 0))!.supportsLive).toBe(false);
    expect(dryRunEvidence(cf(14, 0.004))!.supportsLive).toBe(false);
  });

  it("words sub-cent differences as 'same'", () => {
    expect(direction(1.2)).toBe("more");
    expect(direction(-1.2)).toBe("less");
    expect(direction(-0.004)).toBe("same");
    expect(direction(0.004)).toBe("same");
  });

  it("is honest about a missing forecast and no data", () => {
    const e = dryRunEvidence(cf(0, null, 4))!;
    expect(e.forecastGap).toBe(true);
    expect(e.vsAuto).toBeNull();
    expect(dryRunEvidence(null)).toBeNull();
  });
});

describe("goLiveCheckRows (server go-live gate)", () => {
  const base = {
    ready: false,
    blocking: ["watched_long_enough"],
    watched_hours: 5.7,
    min_watch_hours: 24,
    recommended_watch_days: 3,
    host_locked: false,
  };

  it("returns nothing without a readiness payload", () => {
    expect(goLiveCheckRows(null)).toEqual([]);
  });

  it("maps known ids to homeowner copy and shows watched hours", () => {
    const rows = goLiveCheckRows({
      ...base,
      checks: [
        { id: "live_prices", ok: true, detail: "x" },
        { id: "watched_long_enough", ok: false, detail: "x" },
      ],
    });
    expect(rows.map((r) => r.id)).toEqual(["live_prices", "watched_long_enough"]);
    expect(rows[0].ok).toBe(true);
    expect(rows[0].text).not.toBe("x");
    expect(rows[1].text).toMatch(/5/);
    expect(rows[1].text).toMatch(/24/);
  });

  it("falls back to the server detail for an unknown check", () => {
    const rows = goLiveCheckRows({ ...base, checks: [{ id: "new_check", ok: false, detail: "server says" }] });
    expect(rows[0].text).toBe("server says");
  });
});
