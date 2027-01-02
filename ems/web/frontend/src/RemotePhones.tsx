// Pair the iOS app with a QR code and see / remove paired phones (#503). Two places:
// Settings → Access & security → Remote access (admin, every user's phones: scope "all") and
// Manage → Profile (any user, their own phones: scope "mine"). A pairing code is always minted for
// the signed-in user, so the phone belongs to whoever showed the QR. The QR carries the `emscontrol://pair` link from
// docs/remote-pairing.md §1 (a one-time code, valid 10 minutes, plus this page's LAN address, the
// remote URL and the TLS pins). Split like RemoteAccess: `RemotePhonesView` is pure.
import { useCallback, useEffect, useRef, useState } from "react";

import { apiFetch } from "./auth";
import { locale, localized } from "./i18n";
import { pollVisible } from "./pollVisible";

export type Pairing = {
  code: string;
  expires_at: string;
  remote_url: string;
  pins: { primary: string; backup: string };
};

export type PairedPhone = {
  id: string;
  name: string;
  username: string;
  created_at: string;
  last_used_at: string | null;
  expires_at: string;
  expired: boolean;
  /** Admin allowed battery control from this phone away from home (servers before it: absent). */
  control?: boolean;
  management?: boolean;
};

const T = localized({
  nl: {
    title: "Telefoons",
    titleMine: "Je telefoon, ook onderweg",
    intro: "Koppel je iPhone om EMS thuis en onderweg te gebruiken. De beheerder geeft per telefoon toestemming voor bediening.",
    introAll:
      "Alle gekoppelde telefoons van alle gebruikers. Met de knop koppel je een telefoon aan jouw "
      + "eigen account; anderen koppelen hun telefoon via hun eigen Profiel.",
    pair: "Telefoon koppelen",
    pairing: "Code maken…",
    scan:
      "Open de EMS-app, kies Koppelcode scannen en scan deze code. Je telefoon moet daarbij thuis "
      + "op hetzelfde netwerk zitten.",
    validUntil: (t: string) => `Geldig tot ${t}, één keer te gebruiken.`,
    expired: "Deze code is verlopen.",
    again: "Nieuwe code",
    done: "Klaar",
    alt: "QR-code om de EMS-app te koppelen",
    none: "Nog geen telefoons gekoppeld.",
    lastUsed: (t: string) => `Laatst gebruikt ${t}`,
    neverUsed: "Nog niet gebruikt",
    expiredBadge: "Verlopen: koppel opnieuw",
    remove: "Verwijderen",
    removeLabel: (name: string) => `${name} verwijderen`,
    failed: "Dat lukte niet. Probeer het opnieuw.",
    loopback:
      "Je hebt deze pagina via localhost geopend. Je telefoon kan de Mini zo niet vinden. Open "
      + "EMS via het netwerkadres van de Mini (bijvoorbeeld http://192.168.1.20:8080) en koppel "
      + "dan.",
    paired: (name: string) => `${name} is gekoppeld.`,
    manage: "Volledig beheer in de app",
    hint: "Thuis en onderweg instellingen wijzigen, apparaten koppelen, de batterij bedienen en stekkers schakelen.",
    confirm: (phone: string) => `Volledig beheer toestaan op ${phone}?`,
    retained: "Als je volledig beheer uitschakelt, blijft de aparte toestemming voor batterijbediening aan.",
    linked: "Gekoppeld op",
    arm: "Deze telefoon mag ook na bevestiging de actieve aansturing van de thuisaccu inschakelen.",
    allow: "Beheer toestaan",
    cancel: "Annuleren",
    control: "Mag de batterij op afstand bedienen",
    controlHint:
      "Beheerders kunnen op deze telefoon ook Elke nacht vol, de nachtreserve en het laadadvies aanpassen.",
    controlLabel: (name: string) => `${name} mag de batterij op afstand bedienen`,
  },
  en: {
    title: "Phones",
    titleMine: "Your phone, also away from home",
    intro: "Pair your iPhone to use EMS at home and away. An administrator grants control separately for each phone.",
    introAll:
      "Every paired phone of every user. The button pairs a phone to your own account; others pair "
      + "their phone from their own Profile.",
    pair: "Pair a phone",
    pairing: "Creating code…",
    scan:
      "Open the EMS app, choose Scan pairing code and scan this code. Your phone needs to be at "
      + "home, on the same network.",
    validUntil: (t: string) => `Valid until ${t}, single use.`,
    expired: "This code has expired.",
    again: "New code",
    done: "Done",
    alt: "QR code to pair the EMS app",
    none: "No phones paired yet.",
    lastUsed: (t: string) => `Last used ${t}`,
    neverUsed: "Not used yet",
    expiredBadge: "Expired: pair again",
    remove: "Remove",
    removeLabel: (name: string) => `Remove ${name}`,
    failed: "That didn't work. Please try again.",
    loopback:
      "You opened this page via localhost, so your phone can't find the Mini. Open EMS via the "
      + "Mini's network address (for example http://192.168.1.20:8080) and pair from there.",
    paired: (name: string) => `${name} is paired.`,
    manage: "Full management in the app",
    hint: "Change settings, connect devices, control the battery and switch plugs at home and away.",
    confirm: (phone: string) => `Allow full management on ${phone}?`,
    retained: "Turning off full management keeps the separate battery control permission enabled.",
    linked: "Paired on",
    arm: "This phone can also enable active home battery control after confirmation.",
    allow: "Allow management",
    cancel: "Cancel",
    control: "May control the battery away from home",
    controlHint: "Admins can also change Full every night, night reserve and charging advice on this phone.",
    controlLabel: (name: string) => `${name} may control the battery away from home`,
  },
});

/** The QR's link (docs/remote-pairing.md §1). `lan` is the address this page was opened on. */
export function pairingLink(lan: string, p: Pairing): string {
  const q = [
    ["v", "1"],
    ["c", p.code],
    ["lan", lan],
    ["r", p.remote_url],
    ["p", p.pins.primary],
    ["b", p.pins.backup],
  ].map(([k, v]) => `${k}=${encodeURIComponent(v)}`);
  return `emscontrol://pair?${q.join("&")}`;
}

/** True for an address only this computer can reach: a phone could not use it as `lan`. */
export function isLoopback(origin: string): boolean {
  try {
    const host = new URL(origin).hostname.replace(/^\[|\]$/g, "");
    return host === "localhost" || host.endsWith(".localhost") || host === "::1"
      || /^127\./.test(host);
  } catch {
    return false;
  }
}

function fmtTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" });
}

function fmtDate(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(locale(), { day: "numeric", month: "short", hour: "2-digit",
    minute: "2-digit" });
}

export type PhoneScope = "all" | "mine";

export type RemotePhonesModel = {
  scope: PhoneScope;
  phones: PairedPhone[] | null;
  qr: string | null;
  expiresAt: string | null;
  qrExpired: boolean;
  busy: boolean;
  error: string | null;
  /** This page was opened via localhost: no QR (the phone could not reach that address). */
  loopback: boolean;
  /** The phone that just paired with the shown code. */
  paired: string | null;
  onPair: () => void;
  onDone: () => void;
  onRemove: (id: string) => void;
  /** Admin list only: allow or stop battery control from a phone away from home. */
  onManagement?: (id: string, enabled: boolean) => void;
  onControl?: (id: string, enabled: boolean) => void;
};

export function RemotePhonesView(m: RemotePhonesModel) {
  const [confirm, setConfirm] = useState<string | null>(null);
  return (
    <section className="remote-phones" aria-labelledby="remote-phones-title"
      data-testid="remote-phones">
      <h3 id="remote-phones-title" className="settings-group-title">
        {m.scope === "all" ? T.title : T.titleMine}
      </h3>
      <p className="settings-group-hint">{m.scope === "all" ? T.introAll : T.intro}</p>
      {m.paired && <p className="remote-detail" role="status">{T.paired(m.paired)}</p>}
      {m.loopback ? (
        <p className="field-err" role="alert" data-testid="remote-pair-loopback">{T.loopback}</p>
      ) : m.qr && m.expiresAt ? (
        <div className="remote-pair" data-testid="remote-pair">
          <p className="settings-group-hint">{T.scan}</p>
          {m.qrExpired ? (
            <p className="field-err" role="status">{T.expired}</p>
          ) : (
            <>
              <img src={m.qr} alt={T.alt} width={240} height={240} data-testid="remote-pair-qr" />
              <p className="remote-detail" role="status">{T.validUntil(fmtTime(m.expiresAt))}</p>
            </>
          )}
          <div className="remote-leave">
            {m.qrExpired && (
              <button type="button" className="btn-primary" disabled={m.busy}
                onClick={m.onPair}>{T.again}</button>
            )}
            <button type="button" className="btn-ghost" onClick={m.onDone}>{T.done}</button>
          </div>
        </div>
      ) : (
        <button type="button" className="btn-primary" disabled={m.busy}
          data-testid="remote-pair-start" onClick={m.onPair}>
          {m.busy ? T.pairing : T.pair}
        </button>
      )}
      {m.error && <p className="field-err" role="alert">{m.error}</p>}
      {m.phones && m.phones.length === 0 && <p className="remote-detail">{T.none}</p>}
      {m.phones && m.phones.length > 0 && (
        <ul className="remote-phone-list" data-testid="remote-phone-list">
          {m.phones.map((p) => (
            <li key={p.id} data-testid={`remote-phone-${p.id}`}>
              <div>
                <strong>{p.name}</strong>
                {m.scope === "all" && <span className="remote-detail"> ({p.username})</span>}
                <div className="remote-detail">
                  {p.last_used_at ? T.lastUsed(fmtDate(p.last_used_at)) : T.neverUsed}
                  {p.expired && <> · <span className="badge badge-danger">{T.expiredBadge}</span></>}
                </div>
                {m.scope === "all" && m.onManagement && p.management !== undefined && !p.expired && (
                  <div className="remote-detail">
                    <label>
                      <input type="checkbox" checked={p.management} disabled={m.busy}
                        aria-label={`${T.manage} · ${p.name}`}
                        data-testid={`phone-management-${p.id}`}
                        onChange={() => {
                          setConfirm(p.management ? null : p.id);
                          if (p.management) m.onManagement?.(p.id, false);
                        }} />{" "}
                      {T.manage}
                    </label>
                    <small style={{ display: "block" }}>{T.hint}</small>
                    {p.management && p.control && <small style={{ display: "block" }}>{T.retained}</small>}
                    {confirm === p.id && !p.management && (
                      <div role="group" aria-label={T.confirm(p.name)}>
                        <p role="status">{T.confirm(p.name)} · {p.username}</p>
                        <p>{T.linked} {fmtDate(p.created_at)} · {p.id.slice(-6)}</p>
                        <p>{T.arm}</p>
                        <button type="button" disabled={m.busy} onClick={() => {
                          setConfirm(null);
                          m.onManagement?.(p.id, true);
                        }}>{T.allow}</button>
                        <button type="button" className="btn-ghost" onClick={() => setConfirm(null)}>
                          {T.cancel}
                        </button>
                      </div>
                    )}
                  </div>
                )}
                {m.scope === "all" && m.onControl && !p.management && p.control !== undefined && (
                  <label className="remote-detail" title={T.controlHint}>
                    <input type="checkbox" checked={p.control} disabled={m.busy}
                      aria-label={T.controlLabel(p.name)}
                      data-testid={`remote-phone-control-${p.id}`}
                      onChange={(e) => m.onControl?.(p.id, e.target.checked)} />{" "}
                    {T.control}
                    <small style={{ display: "block" }}>{T.controlHint}</small>
                  </label>
                )}
              </div>
              <button type="button" className="btn-ghost" disabled={m.busy}
                aria-label={T.removeLabel(p.name)} onClick={() => m.onRemove(p.id)}>
                {T.remove}
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

const ENDPOINTS: Record<PhoneScope, { list: string; remove: string }> = {
  all: { list: "/api/remote/devices", remove: "/api/remote/devices/" },
  mine: { list: "/api/remote/phones", remove: "/api/remote/phones/" },
};

/** `onAvailable` reports whether pairing is possible here (scope "mine": only when this Mini has
 *  remote access and the user is signed in with a password); the section hides itself when not. */
export function RemotePhones({ scope = "all", onAvailable }: {
  scope?: PhoneScope;
  onAvailable?: (available: boolean) => void;
} = {}) {
  const urls = ENDPOINTS[scope];
  const [available, setAvailable] = useState<boolean | null>(scope === "all" ? true : null);
  const [phones, setPhones] = useState<PairedPhone[] | null>(null);
  const [qr, setQr] = useState<string | null>(null);
  const [expiresAt, setExpiresAt] = useState<string | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [paired, setPaired] = useState<string | null>(null);
  const alive = useRef(true);
  // The phones present when the code was made: a new one means the code was just used.
  const known = useRef<Set<string> | null>(null);

  const loadPhones = useCallback(async () => {
    try {
      const r = await apiFetch(urls.list);
      if (!alive.current) return;
      if (scope === "mine" && (r.status === 401 || r.status === 403 || r.status === 404)) {
        setAvailable(false);  // no remote access here, or not a password session
        return;
      }
      if (!r.ok) {
        // "mine": an error before the first answer means "not here" (the Profile then shows the
        // LAN-only QR); later failures keep the last list.
        if (scope === "mine") setAvailable((a) => a ?? false);
        return;
      }
      const body = (await r.json()) as { devices?: unknown; available?: unknown };
      if (scope === "mine") setAvailable(body.available === true);
      if (!Array.isArray(body.devices)) return;
      const list = body.devices as PairedPhone[];
      setPhones(list);
      const before = known.current;
      const fresh = before ? list.find((p) => !before.has(p.id)) : undefined;
      if (fresh) {  // the shown code is spent: close the QR and say so
        known.current = null;
        setQr(null);
        setExpiresAt(null);
        setPaired(fresh.name);
      }
    } catch {
      // The list is informative; a failed refresh keeps the last one.
      if (alive.current && scope === "mine") setAvailable((a) => a ?? false);
    }
  }, [scope, urls.list]);

  useEffect(() => {
    if (available !== null) onAvailable?.(available);
  }, [available, onAvailable]);

  useEffect(() => {
    alive.current = true;
    void loadPhones();
    return () => {
      alive.current = false;
    };
  }, [loadPhones]);

  // While a code is shown: tick the expiry and pick up the phone as soon as it has paired.
  const qrExpired = expiresAt !== null && Date.parse(expiresAt) <= now;
  useEffect(() => {
    if (!qr || qrExpired) return;
    return pollVisible(() => {
      setNow(Date.now());
      void loadPhones();
    }, 3000, { now: false });
  }, [qr, qrExpired, loadPhones]);

  async function pair() {
    setBusy(true);
    setError(null);
    setPaired(null);
    try {
      const r = await apiFetch("/api/remote/pairing", { method: "POST" });
      if (!r.ok) throw new Error(String(r.status));
      const p = (await r.json()) as Pairing;
      const { toDataURL } = await import("qrcode");
      const image = await toDataURL(pairingLink(window.location.origin, p),
        { width: 240, margin: 4, errorCorrectionLevel: "M" });
      if (!alive.current) return;
      known.current = new Set((phones ?? []).map((ph) => ph.id));
      setQr(image);
      setExpiresAt(p.expires_at);
      setNow(Date.now());
    } catch {
      if (alive.current) setError(T.failed);
    } finally {
      if (alive.current) setBusy(false);
    }
  }

  async function remove(id: string) {
    setBusy(true);
    setError(null);
    try {
      const r = await apiFetch(`${urls.remove}${encodeURIComponent(id)}`,
        { method: "DELETE" });
      if (!r.ok && r.status !== 404) throw new Error(String(r.status));
    } catch {
      if (alive.current) setError(T.failed);
    } finally {
      await loadPhones();
      if (alive.current) setBusy(false);
    }
  }

  async function setControl(id: string, enabled: boolean, management = false) {
    setBusy(true);
    setError(null);
    try {
      const r = await apiFetch(`/api/remote/devices/${encodeURIComponent(id)}/${management ? "management" : "control"}`,
        { method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify(management && enabled ? { enabled, confirm: id } : { enabled }) });
      if (!r.ok) throw new Error(String(r.status));
    } catch {
      if (alive.current) setError(T.failed);
    } finally {
      await loadPhones();
      if (alive.current) setBusy(false);
    }
  }

  if (!available) return null;
  return (
    <RemotePhonesView
      scope={scope}
      phones={phones}
      qr={qr}
      expiresAt={expiresAt}
      qrExpired={qrExpired}
      busy={busy}
      error={error}
      loopback={isLoopback(window.location.origin)}
      paired={paired}
      onPair={() => void pair()}
      onDone={() => {
        known.current = null;
        setQr(null);
        setExpiresAt(null);
        void loadPhones();
      }}
      onRemove={(id) => void remove(id)}
      onManagement={scope === "all" ? (id, enabled) => void setControl(id, enabled, true) : undefined}
      onControl={scope === "all" ? (id, enabled) => void setControl(id, enabled) : undefined}
    />
  );
}
