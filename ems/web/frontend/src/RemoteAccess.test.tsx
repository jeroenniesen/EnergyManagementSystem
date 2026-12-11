import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, test } from "vitest";

import { setLangForTests } from "./i18n";
import {
  certExpired,
  relayHref,
  codeLooksValid,
  errorText,
  failureText,
  normalizeCode,
  pollDelayMs,
  RemoteAccessView,
  type RemoteAccessModel,
  type RemoteStatus,
  stateText,
  stateTone,
} from "./RemoteAccess";

const ENROLLED: RemoteStatus = {
  enrolled: true,
  enabled: true,
  relay: "relay.example.test",
  mini_id: "abcdefghjkmn",
  url: "https://abcdefghjkmn.home.example.test",
  enrolled_at: "2026-12-10T18:00:00+00:00",
  tunnel: { state: "connected", detail: null, caddy_error: null },
  certificate: {
    not_after: "2027-03-10T12:00:00+00:00",
    issuer: "CN=R11,O=Let's Encrypt,C=US",
    spki_sha256: "pin1",
  },
  pins: { primary: "pin1", backup: "pin2" },
  pin_ok: true,
};

function model(over: Partial<RemoteAccessModel> = {}): RemoteAccessModel {
  return {
    status: ENROLLED,
    blocked: null,
    code: "",
    busy: false,
    error: null,
    confirmLeave: false,
    onCode: () => {},
    onEnroll: () => {},
    onToggle: () => {},
    onLeave: () => {},
    onConfirmLeave: () => {},
    ...over,
  };
}

const html = (over: Partial<RemoteAccessModel> = {}) =>
  renderToStaticMarkup(<RemoteAccessView {...model(over)} />);

afterEach(() => setLangForTests("nl"));

describe("invite code", () => {
  test("is normalised like the backend and checked before sending", () => {
    expect(normalizeCode("abcd-efgh jkmn-pqrs-tuvw-xyz2-34")).toBe("ABCDEFGHJKMNPQRSTUVWXYZ234");
    expect(codeLooksValid("abcd-efgh-jkmn-pqrs-tuvw-xyz2-34")).toBe(true);
    expect(codeLooksValid("ABCD")).toBe(false);
    expect(codeLooksValid("ABCDEFGHJKMNPQRSTUVWXYZ230")).toBe(false); // 0 is not in the alphabet
  });
});

describe("not enrolled", () => {
  const st: RemoteStatus = { enrolled: false, enabled: false, relay: "relay.example.test" };

  test("asks for the code; the button waits for a valid one", () => {
    const out = html({ status: st, code: "ABC" });
    expect(out).toContain("Uitnodigingscode");
    expect(out).toMatch(/data-testid="remote-enroll"[^>]*disabled/);
    const ok = html({ status: st, code: "ABCDEFGHJKMNPQRSTUVWXYZ234" });
    expect(ok).not.toMatch(/data-testid="remote-enroll"[^>]*disabled/);
  });

  test("shows the three steps and links to the relay", () => {
    const out = html({ status: st });
    expect(out).toContain('data-testid="remote-steps"');
    expect(out).toContain('href="https://relay.example.test/"');
    expect(out).toContain("Open relay.example.test");
  });

  test("damaged state offers only disconnecting", () => {
    const out = html({ status: { ...st, state_damaged: true } });
    expect(out).toContain("beschadigd");
    expect(out).toContain('data-testid="remote-leave"');
    expect(out).not.toContain('data-testid="remote-code"');
  });

  test("errors are shown in plain words", () => {
    expect(html({ status: st, error: errorText("invalid_code") }))
      .toContain("Deze code klopt niet");
    expect(errorText("weird")).toBe("Er ging iets mis (weird).");
  });
});

describe("enrolled", () => {
  test("connected: address, status, certificate, no warning", () => {
    const out = html();
    expect(out).toContain("https://abcdefghjkmn.home.example.test");
    expect(out).toContain("Verbonden");
    expect(out).toContain("badge-live");
    expect(out).toContain("Geldig tot 10 maart 2027");
    expect(out).not.toContain("remote-pin-mismatch");
    expect(out).toMatch(/data-testid="remote-enabled"[^>]*checked/);
  });

  test("a certificate for another key is flagged", () => {
    expect(html({ status: { ...ENROLLED, pin_ok: false } })).toContain("remote-pin-mismatch");
  });

  test("on a tunnel error, the last message and the pending certificate are shown", () => {
    const out = html({
      status: {
        ...ENROLLED,
        tunnel: { state: "error", detail: "relay refused (503 unavailable)", caddy_error: "x" },
        certificate: null,
      },
    });
    expect(out).toContain("badge-danger");
    expect(out).toContain("relay refused (503 unavailable)");
    expect(out).toContain("Nog geen certificaat");
  });

  test("switched off shows Off and no certificate line", () => {
    const out = html({ status: { ...ENROLLED, enabled: false, tunnel: { state: "off", detail: null } } });
    expect(out).toContain(">Uit<");
    expect(out).not.toContain('data-testid="remote-cert"');
    expect(out).not.toMatch(/data-testid="remote-enabled"[^>]*checked/);
  });

  test("revoked and clock states explain what to do", () => {
    expect(stateText("revoked")).toContain("Ontkoppel");
    expect(stateText("clock_wrong")).toContain("klok");
    expect(stateTone("revoked")).toBe("danger");
    expect(stateTone("connecting")).toBe("amber");
  });

  test("disconnecting asks first", () => {
    expect(html()).toContain('data-testid="remote-leave"');
    const out = html({ confirmLeave: true });
    expect(out).toContain('data-testid="remote-leave-yes"');
    expect(out).toContain("nieuwe uitnodigingscode");
  });
});

test("an access token instead of a password session gets a hint, not the controls", () => {
  const out = html({ status: null, blocked: "session" });
  expect(out).toContain("remote-session-hint");
  expect(out).not.toContain("remote-code");
  expect(out).not.toContain("remote-relogin");
  expect(html({ status: null, blocked: "session", onRelogin: () => {} })).toContain("remote-relogin");
});

test("a failed refresh keeps the last known status and says so", () => {
  const out = html({ stale: true });
  expect(out).toContain("https://abcdefghjkmn.home.example.test");
  expect(out).toContain("kon even niet worden bijgewerkt");
});

test("an expired certificate is not shown as valid", () => {
  const now = Date.parse("2027-04-01T00:00:00Z");
  expect(certExpired(ENROLLED.certificate, now)).toBe(true);
  expect(certExpired(ENROLLED.certificate, Date.parse("2027-01-01T00:00:00Z"))).toBe(false);
  expect(certExpired(null, now)).toBe(false);
  const out = html({ now });
  expect(out).toContain("Verlopen op 10 maart 2027");
  expect(out).not.toContain("Geldig tot");
});

test("failed actions are explained in plain words", () => {
  expect(failureText(null, null)).toContain("Geen verbinding met EMS");
  expect(failureText(403, null)).toContain("log opnieuw in met je gebruikersnaam en wachtwoord");
  expect(failureText(400, "invalid_code")).toContain("Deze code klopt niet");
  expect(failureText(502, "unreachable")).toContain("niet bereikbaar");
  expect(failureText(500, null)).toBe("Er ging iets mis (HTTP 500).");
});

test("focus moves to the confirmation and back", () => {
  expect(html({ confirmLeave: true })).toMatch(/data-testid="remote-leave-yes"[^>]*autofocus/i);
  expect(html({ returnFocus: true })).toMatch(/data-testid="remote-leave"[^>]*autofocus/i);
  expect(html()).not.toMatch(/autofocus/i);
});

test("polling: fast while changing, slow when settled, none when off", () => {
  expect(pollDelayMs(null, true)).toBe(10_000); // retry after a failed fetch
  expect(pollDelayMs(ENROLLED)).toBe(30_000);
  expect(pollDelayMs({ ...ENROLLED, certificate: null })).toBe(5_000);
  expect(pollDelayMs({ ...ENROLLED, tunnel: { state: "connecting", detail: null } })).toBe(5_000);
  expect(pollDelayMs({ ...ENROLLED, enabled: false })).toBeNull();
  expect(pollDelayMs(null)).toBeNull();
});

test("English copy", () => {
  setLangForTests("en");
  const out = html();
  expect(out).toContain("Away from home");
  expect(out).toContain("Connected");
  expect(out).toContain("Valid until 10 March 2027");
  expect(errorText("unreachable")).toContain("Cannot reach the relay");
});

test("the relay link is built from a bare host name only", () => {
  expect(relayHref("relay.example.test")).toBe("https://relay.example.test/");
  expect(relayHref("relay.example.test:8443")).toBe("https://relay.example.test:8443/");
  expect(relayHref("")).toBeNull();
  expect(relayHref(undefined)).toBeNull();
  expect(relayHref("https://evil.test/x")).toBeNull();
  expect(relayHref("javascript:alert(1)")).toBeNull();
});
