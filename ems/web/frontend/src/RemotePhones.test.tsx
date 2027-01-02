import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, test } from "vitest";

import { setLangForTests } from "./i18n";
import {
  isLoopback,
  type PairedPhone,
  pairingLink,
  RemotePhonesView,
  type RemotePhonesModel,
} from "./RemotePhones";

const PAIRING = {
  code: "ABCDEFGHJKMNPQRSTUVWXYZ234",
  expires_at: "2026-12-10T18:10:00+00:00",
  remote_url: "https://abcdefghjkmn.home.example.test",
  pins: { primary: "cHJp+bWFy/eQ==", backup: "YmFja3Vw" },
};

const PHONE: PairedPhone = {
  id: "d_abc",
  name: "iPhone van Sam",
  username: "sam",
  created_at: "2026-12-10T18:00:00+00:00",
  last_used_at: null,
  expires_at: "2027-03-10T18:00:00+00:00",
  expired: false,
};

function model(over: Partial<RemotePhonesModel> = {}): RemotePhonesModel {
  return {
    scope: "mine",
    phones: [],
    qr: null,
    expiresAt: null,
    qrExpired: false,
    busy: false,
    error: null,
    loopback: false,
    paired: null,
    onPair: () => {},
    onDone: () => {},
    onRemove: () => {},
    ...over,
  };
}

afterEach(() => setLangForTests("nl"));

describe("pairingLink", () => {
  test("follows docs/remote-pairing.md §1 and escapes base64", () => {
    const link = pairingLink("http://192.168.1.20:8080", PAIRING);
    expect(link.startsWith("emscontrol://pair?v=1&c=ABCDEFGHJKMNPQRSTUVWXYZ234&")).toBe(true);
    const q = new URL(link.replace("emscontrol://pair", "https://x/")).searchParams;
    expect(q.get("lan")).toBe("http://192.168.1.20:8080");
    expect(q.get("r")).toBe(PAIRING.remote_url);
    expect(q.get("p")).toBe(PAIRING.pins.primary); // '+' and '/' survive
    expect(q.get("b")).toBe(PAIRING.pins.backup);
  });
});

describe("isLoopback", () => {
  test("only addresses a phone cannot reach", () => {
    for (const o of ["http://localhost:8080", "http://127.0.0.1:8080", "http://[::1]:8080",
      "http://ems.localhost"]) expect(isLoopback(o)).toBe(true);
    for (const o of ["http://192.168.1.20:8080", "http://mini.local:8080", "nonsense"])
      expect(isLoopback(o)).toBe(false);
  });
});

describe("RemotePhonesView", () => {
  test("on localhost it explains instead of offering a QR", () => {
    const html = renderToStaticMarkup(<RemotePhonesView {...model({ loopback: true })} />);
    expect(html).toContain('data-testid="remote-pair-loopback"');
    expect(html).not.toContain("remote-pair-start");
  });

  test("says which phone just paired", () => {
    const html = renderToStaticMarkup(<RemotePhonesView {...model({ paired: "iPhone van Sam" })} />);
    expect(html).toContain("iPhone van Sam is gekoppeld.");
  });

  test("offers pairing and says when nothing is paired", () => {
    const html = renderToStaticMarkup(<RemotePhonesView {...model()} />);
    expect(html).toContain("Telefoon koppelen");
    expect(html).toContain("Nog geen telefoons gekoppeld");
  });

  test("shows the QR with its expiry", () => {
    const html = renderToStaticMarkup(
      <RemotePhonesView {...model({ qr: "data:image/png;base64,x", expiresAt: PAIRING.expires_at })} />);
    expect(html).toContain('data-testid="remote-pair-qr"');
    expect(html).toContain("één keer te gebruiken");
    expect(html).not.toContain('data-testid="remote-pair-start"');
  });

  test("an expired code hides the QR and offers a new one", () => {
    const html = renderToStaticMarkup(<RemotePhonesView {...model({
      qr: "data:image/png;base64,x", expiresAt: PAIRING.expires_at, qrExpired: true })} />);
    expect(html).not.toContain("remote-pair-qr");
    expect(html).toContain("verlopen");
    expect(html).toContain("Nieuwe code");
  });

  test("lists phones with a labelled remove button and flags expired ones", () => {
    const html = renderToStaticMarkup(<RemotePhonesView {...model({
      phones: [PHONE, { ...PHONE, id: "d_old", name: "Oud", expired: true,
        last_used_at: "2026-11-01T08:00:00+00:00" }] })} />);
    expect(html).toContain("iPhone van Sam");
    expect(html).toContain("Nog niet gebruikt");
    expect(html).toContain('aria-label="iPhone van Sam verwijderen"');
    expect(html).toContain("Verlopen: koppel opnieuw");
  });

  test("the admin's list names each phone's user; your own list does not", () => {
    const all = renderToStaticMarkup(<RemotePhonesView {...model({ scope: "all", phones: [PHONE] })} />);
    expect(all).toContain("(sam)");
    expect(all).toContain("via hun eigen Profiel");
    const mine = renderToStaticMarkup(<RemotePhonesView {...model({ phones: [PHONE] })} />);
    expect(mine).not.toContain("(sam)");
    expect(mine).toContain("Je telefoon, ook onderweg");
  });

  test("English", () => {
    setLangForTests("en");
    const html = renderToStaticMarkup(<RemotePhonesView {...model({ phones: [PHONE] })} />);
    expect(html).toContain("Pair a phone");
    expect(html).toContain("Remove iPhone van Sam");
  });
});

describe("remote battery control switch", () => {
  test("the admin list shows the switch per phone, the own list never does", () => {
    const phones = [{ ...PHONE, control: true }];
    const all = renderToStaticMarkup(
      <RemotePhonesView {...model({ scope: "all", phones, onControl: () => {} })} />);
    expect(all).toContain('data-testid="remote-phone-control-d_abc"');
    expect(all).toContain("Mag de batterij op afstand bedienen");
    expect(all).toContain("checked");
    const mine = renderToStaticMarkup(
      <RemotePhonesView {...model({ scope: "mine", phones, onControl: () => {} })} />);
    expect(mine).not.toContain("remote-phone-control");
  });

  test("an older server without the field shows no switch", () => {
    const html = renderToStaticMarkup(
      <RemotePhonesView {...model({ scope: "all", phones: [PHONE], onControl: () => {} })} />);
    expect(html).not.toContain("remote-phone-control");
  });
});

test("full management needs an eligible phone in the admin list", () => {
  const render = (phone: PairedPhone, scope: "mine" | "all" = "all") =>
    renderToStaticMarkup(<RemotePhonesView {...model({
      scope, phones: [phone], onControl: () => {}, onManagement: () => {},
    })} />);
  const eligible = { ...PHONE, control: true, management: false };
  expect(render(eligible)).toContain("phone-management-d_abc");
  expect(render(eligible, "mine")).not.toContain("phone-management-");
  expect(render({ ...eligible, expired: true })).not.toContain("phone-management-");
  expect(render({ ...eligible, management: true })).not.toContain("remote-phone-control-");
  expect(render(PHONE)).not.toContain("phone-management-");
});
