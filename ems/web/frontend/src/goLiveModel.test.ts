import { describe, expect, it } from "vitest";

import { dryRunEvidence, goLiveStage, shouldNudgeGoLive } from "./goLiveModel";

describe("goLiveStage / shouldNudgeGoLive", () => {
  it("classifies demo, starting, live and watching", () => {
    expect(goLiveStage({ dev_mode: "mock" })).toBe("demo");
    expect(goLiveStage({ dry_run_cause: "mock" })).toBe("demo");
    expect(goLiveStage({ live_writing_state: "starting" })).toBe("starting");
    expect(goLiveStage({ live_writing_state: "yes", live_writing: true })).toBe("live");
    // "yes" without live_writing true is not trusted as live (fail-safe).
    expect(goLiveStage({ live_writing_state: "yes", live_writing: false })).toBe("watching");
    expect(goLiveStage(null)).toBe("watching");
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
  });

  it("is honest about a missing forecast and no data", () => {
    const e = dryRunEvidence(cf(0, null, 4))!;
    expect(e.forecastGap).toBe(true);
    expect(e.vsAuto).toBeNull();
    expect(dryRunEvidence(null)).toBeNull();
  });
});
