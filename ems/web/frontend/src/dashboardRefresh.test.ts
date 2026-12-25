import { describe, expect, it, vi } from "vitest";

import { dashboardRefresh, part } from "./dashboardRefresh";

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

function setup(answers: (url: string) => unknown) {
  const plan = vi.fn();
  const need = vi.fn();
  const needFailed = vi.fn();
  const urls: string[] = [];
  const refresh = dashboardRefresh(
    [part("plan", "/api/battery-plan", plan), part("need", "/api/charge-need", need, needFailed)],
    {
      day: () => "2026-12-24",
      alive: () => true,
      getJson: async (url) => {
        urls.push(url);
        const value = answers(url);
        if (value instanceof Error) throw value;
        return value;
      },
    },
  );
  return { plan, need, needFailed, urls, refresh };
}

describe("dashboardRefresh", () => {
  it("asks each endpoint first and then sends one request with what is on screen", async () => {
    const plan = { soc: 50 };
    let round = 0;
    const t = setup((url) => {
      if (!url.startsWith("/api/dashboard/refresh")) return { url };
      round += 1;
      return round === 1
        ? { parts: { plan: { hash: "a1", data: plan }, need: { hash: "b1", data: 1 } } }
        : { parts: { plan: { hash: "a1" }, need: { hash: "b2", data: 2 } } };
    });
    await t.refresh();
    await flush();
    expect(t.urls).toEqual(["/api/battery-plan", "/api/charge-need"]);
    await t.refresh();
    expect(t.urls.slice(2)).toEqual(["/api/dashboard/refresh?day=2026-12-24&have="]);
    await t.refresh();
    expect(t.urls[3]).toContain(encodeURIComponent("plan:a1,need:b1"));
    expect(t.plan.mock.calls.at(-1)?.[0]).toBe(plan); // the same object, so nothing redraws
    expect(t.need.mock.calls.at(-1)?.[0]).toBe(2);
  });

  it("asks a slow part separately, once, and shows the rest", async () => {
    let done: (value: unknown) => void = () => undefined;
    let slow = false;
    const t = setup((url) => {
      if (url === "/api/charge-need") return slow ? new Promise((resolve) => { done = resolve; }) : 0;
      return url.startsWith("/api/dashboard/refresh")
        ? { parts: { plan: { hash: "a1", data: 1 }, need: { pending: true } } } : 0;
    });
    await t.refresh();
    await flush();
    slow = true;
    t.urls.length = 0;
    await t.refresh();
    await t.refresh();
    expect(t.plan).toHaveBeenLastCalledWith(1);
    expect(t.needFailed).not.toHaveBeenCalled();
    expect(t.urls.filter((u) => u === "/api/charge-need")).toHaveLength(1);
    expect(t.urls.at(-1)).toContain(encodeURIComponent("need:wait"));
    done(7);
    await flush();
    expect(t.need).toHaveBeenLastCalledWith(7);
    await t.refresh();
    expect(t.urls.filter((u) => u === "/api/charge-need")).toHaveLength(2);
  });

  it("tells only the part that failed", async () => {
    const t = setup((url) => (url.startsWith("/api/dashboard/refresh")
      ? { parts: { plan: { hash: "a1", data: 1 }, need: { status: 204 } } }
      : 0));
    await t.refresh();
    await flush();
    t.plan.mockClear();
    await t.refresh();
    expect(t.plan).toHaveBeenCalledWith(1);
    expect(t.needFailed).toHaveBeenCalledTimes(1);
  });

  it.each([["HTTP 404", 0], ["HTTP 500", 1]])("falls back to the endpoints after %s", async (message, again) => {
    const t = setup((url) => (url.startsWith("/api/dashboard/refresh") ? new Error(message) : 0));
    await t.refresh();
    await t.refresh();
    await flush();
    expect(t.plan).toHaveBeenCalledTimes(2);
    t.urls.length = 0;
    await t.refresh();
    expect(t.urls.filter((u) => u.startsWith("/api/dashboard/refresh"))).toHaveLength(again as number);
  });
});
