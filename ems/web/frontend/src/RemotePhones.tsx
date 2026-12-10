// Settings → Access & security → Remote access → Phones (#503): pair the iOS app with a QR code
// and see / remove the paired phones. The QR carries the `emscontrol://pair` link from
// docs/remote-pairing.md §1 (a one-time code, valid 10 minutes, plus this page's LAN address, the
// remote URL and the TLS pins). Split like RemoteAccess: `RemotePhonesView` is pure.
import { useCallback, useEffect, useRef, useState } from "react";

import { apiFetch } from "./auth";
import { locale, localized } from "./i18n";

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
};

const T = localized({
  nl: {
    title: "Telefoons",
    intro:
      "Koppel de EMS-app op je iPhone. Daarna werkt de app thuis en onderweg. Op afstand kan de "
      + "app alleen kijken, niet bedienen.",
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
  },
  en: {
    title: "Phones",
    intro:
      "Pair the EMS app on your iPhone. It then works at home and away. Away, the app can only "
      + "view, not control.",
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

export type RemotePhonesModel = {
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
};

export function RemotePhonesView(m: RemotePhonesModel) {
  return (
    <section className="remote-phones" aria-labelledby="remote-phones-title"
      data-testid="remote-phones">
      <h3 id="remote-phones-title" className="settings-group-title">{T.title}</h3>
      <p className="settings-group-hint">{T.intro}</p>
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
                <strong>{p.name}</strong> <span className="remote-detail">({p.username})</span>
                <div className="remote-detail">
                  {p.last_used_at ? T.lastUsed(fmtDate(p.last_used_at)) : T.neverUsed}
                  {p.expired && <> · <span className="badge badge-danger">{T.expiredBadge}</span></>}
                </div>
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

export function RemotePhones() {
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
      const r = await apiFetch("/api/remote/devices");
      if (!r.ok || !alive.current) return;
      const body = (await r.json()) as { devices?: unknown };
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
      /* the list is informative; a failed refresh keeps the last one */
    }
  }, []);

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
    const t = window.setInterval(() => {
      setNow(Date.now());
      void loadPhones();
    }, 3000);
    return () => window.clearInterval(t);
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
      const r = await apiFetch(`/api/remote/devices/${encodeURIComponent(id)}`,
        { method: "DELETE" });
      if (!r.ok && r.status !== 404) throw new Error(String(r.status));
    } catch {
      if (alive.current) setError(T.failed);
    } finally {
      await loadPhones();
      if (alive.current) setBusy(false);
    }
  }

  return (
    <RemotePhonesView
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
    />
  );
}
