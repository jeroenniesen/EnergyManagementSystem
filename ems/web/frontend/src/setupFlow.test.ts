import { beforeAll, describe, expect, test, vi } from "vitest";

import {
  clearSetupPersistence,
  interpretRestartResponse,
  SETUP_STEP_STORAGE_KEY,
} from "./setupFlow";

// Vitest runs in Node, which has no sessionStorage.
beforeAll(() => {
  const store = new Map<string, string>();
  vi.stubGlobal("sessionStorage", {
    getItem: (key: string) => store.get(key) ?? null,
    setItem: (key: string, value: string) => { store.set(key, value); },
    removeItem: (key: string) => { store.delete(key); },
  });
});

describe("setupFlow (#291)", () => {
  test("clearSetupPersistence removes wizard session keys", () => {
    sessionStorage.setItem(SETUP_STEP_STORAGE_KEY, "battery");
    sessionStorage.setItem("ems.setup.batteryIp", "192.168.1.1");
    clearSetupPersistence();
    expect(sessionStorage.getItem(SETUP_STEP_STORAGE_KEY)).toBeNull();
    expect(sessionStorage.getItem("ems.setup.batteryIp")).toBeNull();
  });

  test("interpretRestartResponse (#291 AC 11)", () => {
    expect(interpretRestartResponse(202, { boot_id: "abc" })).toEqual({
      kind: "started",
      bootId: "abc",
    });
    expect(interpretRestartResponse(409, { reason: "busy" })).toEqual({ kind: "busy" });
    expect(interpretRestartResponse(409, { reason: "not_supervised" })).toEqual({
      kind: "not_supervised",
    });
    expect(interpretRestartResponse(500, { detail: "kapot" }).kind).toBe("error");
  });
});
