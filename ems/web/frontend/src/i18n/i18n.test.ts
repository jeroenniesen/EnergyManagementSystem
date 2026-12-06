import { describe, expect, it } from "vitest";

import { en } from "./en";
import { detectLang, locale, localized, setLangForTests, strings } from "./index";
import { nl } from "./nl";

function shape(o: unknown): unknown {
  if (typeof o === "function") return "fn";
  if (o && typeof o === "object") {
    return Object.fromEntries(Object.keys(o).sort().map((k) => [k, shape((o as never)[k])]));
  }
  return typeof o;
}

describe("i18n", () => {
  it("en mirrors nl key-for-key", () => {
    expect(shape(en)).toEqual(shape(nl));
  });

  it("detects language: stored wins, then browser, default Dutch", () => {
    expect(detectLang("en", "nl-NL")).toBe("en");
    expect(detectLang(null, "en-US")).toBe("en");
    expect(detectLang(null, "de-DE")).toBe("nl");
    expect(detectLang("xx", undefined)).toBe("nl");
  });

  it("strings() follows the active language", () => {
    setLangForTests("en");
    expect(strings().nav.insights).toBe("Insights");
    expect(locale()).toBe("en-GB");
    setLangForTests("nl");
    expect(strings().nav.insights).toBe("Inzichten");
    expect(locale()).toBe("nl-NL");
  });

  it("localized() resolves per access and supports keys/spread", () => {
    const L = localized({ nl: { a: "ja", b: (n: number) => `${n} dagen` }, en: { a: "yes", b: (n: number) => `${n} days` } });
    setLangForTests("nl");
    expect(L.a).toBe("ja");
    expect(L.b(2)).toBe("2 dagen");
    expect(Object.keys(L)).toEqual(["a", "b"]);
    setLangForTests("en");
    expect(L.a).toBe("yes");
    expect({ ...L }.a).toBe("yes");
    setLangForTests("nl");
  });
});
