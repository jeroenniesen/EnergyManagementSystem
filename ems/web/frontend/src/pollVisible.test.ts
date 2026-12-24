import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { pollVisible, whenVisible } from "./pollVisible";

let state: DocumentVisibilityState = "visible";
const page = new EventTarget();
Object.defineProperty(page, "visibilityState", { get: () => state });
function show(next: DocumentVisibilityState) {
  state = next;
  page.dispatchEvent(new Event("visibilitychange"));
}

beforeEach(() => {
  vi.useFakeTimers();
  state = "visible";
  vi.stubGlobal("document", page);
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("pollVisible", () => {
  it("runs now, on the interval, and stops", () => {
    const task = vi.fn();
    const stop = pollVisible(task, 1000);
    expect(task).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(3000);
    expect(task).toHaveBeenCalledTimes(4);
    stop();
    show("hidden");
    show("visible");
    vi.advanceTimersByTime(5000);
    expect(task).toHaveBeenCalledTimes(4);
  });

  it("does nothing in a hidden tab and refreshes at once when it is shown", () => {
    const task = vi.fn();
    const stop = pollVisible(task, 1000);
    show("hidden");
    vi.advanceTimersByTime(60_000);
    expect(task).toHaveBeenCalledTimes(1);
    show("visible");
    expect(task).toHaveBeenCalledTimes(2);
    vi.advanceTimersByTime(1000);
    expect(task).toHaveBeenCalledTimes(3);
    stop();
  });

  it("fills a tab opened in the background once", () => {
    state = "hidden";
    const task = vi.fn();
    const stop = pollVisible(task, 1000);
    vi.advanceTimersByTime(10_000);
    expect(task).toHaveBeenCalledTimes(1);
    stop();
  });

  it("can wait for the first interval", () => {
    const task = vi.fn();
    const stop = pollVisible(task, () => 500, { now: false });
    expect(task).not.toHaveBeenCalled();
    vi.advanceTimersByTime(500);
    expect(task).toHaveBeenCalledTimes(1);
    stop();
  });
});

describe("whenVisible", () => {
  it("waits for the tab and can be cancelled", () => {
    state = "hidden";
    const task = vi.fn();
    const cancelled = vi.fn();
    whenVisible(task);
    whenVisible(cancelled)();
    expect(task).not.toHaveBeenCalled();
    show("visible");
    show("visible");
    expect(task).toHaveBeenCalledTimes(1);
    expect(cancelled).not.toHaveBeenCalled();
  });
});
