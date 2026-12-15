import { afterEach, describe, expect, test, vi } from "vitest";

const apiFetch = vi.fn();
vi.mock("./auth", () => ({ apiFetch: (...a: unknown[]) => apiFetch(...a) }));

import { fuseLabel, loadTibberHome } from "./tibberHome";

function respond(status: number, body: unknown) {
  apiFetch.mockResolvedValueOnce({ ok: status < 400, status, json: async () => body });
}

describe("loadTibberHome", () => {
  afterEach(() => apiFetch.mockReset());

  test("returns the home when Tibber answered", async () => {
    respond(200, { available: true, error: null, home: { main_fuse_a: 25, fuse_suggestions: ["1x25"] } });
    expect((await loadTibberHome())?.main_fuse_a).toBe(25);
    expect(apiFetch).toHaveBeenCalledWith("/api/tibber/home");
  });

  test("null without a token, on HTTP errors and on network errors", async () => {
    respond(200, { available: false, error: "no_token", home: null });
    expect(await loadTibberHome()).toBeNull();
    respond(500, {});
    expect(await loadTibberHome()).toBeNull();
    apiFetch.mockRejectedValueOnce(new Error("offline"));
    expect(await loadTibberHome()).toBeNull();
  });
});

test("fuseLabel shows a multiplication sign and amps", () => {
  expect(fuseLabel("3x25")).toBe("3×25 A");
});
