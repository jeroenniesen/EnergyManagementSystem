import { expect, test } from "vitest";

import { alertCopy } from "./alertCopy";

const alert = (key: string, message: string, severity = "critical") => ({ key, message, severity, action: "act" });

test("only calls the battery's own control confirmed once it is", () => {
  const text = (m: string, watching = false) => alertCopy(alert("grid_missing", m), watching).text;
  expect(text("the battery is confirmed in its own self-use until it returns.")).toContain("regelt het nu zelf");
  expect(text("back to its own self-use (not yet confirmed).")).toContain("nog niet bevestigd");
  expect(text("back to its own self-use (not yet confirmed).", true)).toBe("Zit de meter nog goed vast?");
});

test("names the tower that does not follow and keeps an unknown alert", () => {
  expect(alertCopy(alert("battery_cluster_mismatch", "tower(s) 192.168.1.31 are not following")).title).toContain("192.168.1.31");
  expect(alertCopy(alert("new_one", "Something new"))).toEqual({ title: "Something new", text: "act" });
});
