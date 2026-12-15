// Settings → "Remote access" (#501; was the bottom of Access & security): enrol this Mini with the EMS relay using
// an invite code, switch remote access on/off, and see the tunnel and certificate status. The
// user's requirement: no technical configuration on the Mini — enter the code and it works.
//
// Backend: GET/POST/DELETE /api/remote (ems/web/routes/remote.py), ADMIN + interactive session
// only. Settings mounts this only for admins; a 401/403 (e.g. an access token instead of a
// password session) shows a hint instead, and a 404 (an install without remote support) renders
// nothing. Split like ConsumersCard: `RemoteAccessView` is pure (unit-tested), `RemoteAccess`
// fetches and polls.
import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";

import { apiFetch, clearToken } from "./auth";
import { locale, localized } from "./i18n";
import { RemotePhones } from "./RemotePhones";

export type TunnelState =
  | "off" | "starting" | "connecting" | "connected" | "error" | "clock_wrong" | "revoked";

export type RemoteStatus = {
  enrolled: boolean;
  enabled: boolean;
  relay: string;
  state_damaged?: boolean;
  mini_id?: string;
  url?: string;
  enrolled_at?: string;
  tunnel?: { state: TunnelState | string; detail: string | null; caddy_error?: string | null };
  certificate?: { not_after: string; issuer: string; spki_sha256: string } | null;
  pins?: { primary: string; backup: string } | null;
  pin_ok?: boolean | null;
};

const T = localized({
  nl: {
    title: "Ook buiten de deur",
    intro:
      "Bekijk je EMS ook buiten je eigen netwerk, via de EMS-relay. Alleen bekijken: bedienen op "
      + "afstand kan nog niet. De verbinding is versleuteld tot op deze Mini; de relay kan niet "
      + "meekijken.",
    sessionOnly:
      "Je bent ingelogd met een access token. Toegang op afstand beheer je alleen met je "
      + "wachtwoord: log uit en log opnieuw in met je gebruikersnaam en wachtwoord.",
    relogin: "Uitloggen en opnieuw inloggen",
    openRelay: (host: string) => `Open ${host}`,
    loadFailed: "De status van toegang op afstand kon niet worden geladen.",
    stepsTitle: "Zo zet je het aan",
    steps: [
      "Open de relay-website hieronder en maak een account (of log in).",
      "Klik daar op Koppelcode maken en kopieer de code.",
      "Plak de code hier en klik op Koppelen.",
    ],
    codeLabel: "Uitnodigingscode",
    enroll: "Koppelen",
    enrolling: "Koppelen…",
    damaged:
      "De koppelgegevens op deze Mini zijn beschadigd. Ontkoppel en koppel daarna opnieuw met een "
      + "nieuwe code.",
    enabledLabel: "Toegang op afstand aan",
    address: "Adres",
    status: "Status",
    certificate: "Certificaat",
    certValid: (d: string) => `Geldig tot ${d}`,
    certExpired: (d: string) => `Verlopen op ${d}. De Mini vernieuwt het zelf zodra de tunnel `
      + "verbonden is.",
    loadStale: "De status kon even niet worden bijgewerkt; EMS probeert het opnieuw.",
    enrolledNotEnabled: (reason: string) => `Gekoppeld, maar aanzetten lukte niet: ${reason}`,
    certPending:
      "Nog geen certificaat. Dat haalt de Mini zelf op zodra de tunnel verbonden is; dat kan een "
      + "paar minuten duren.",
    pinMismatch:
      "Het certificaat hoort niet bij de sleutel van deze Mini. De app zal de verbinding weigeren.",
    lastMessage: "Laatste melding",
    details: "Technische details",
    miniId: "Mini-ID",
    relay: "Relay",
    issuer: "Uitgegeven door",
    pinPrimary: "Pin (primair)",
    pinBackup: "Pin (reserve)",
    leave: "Ontkoppelen",
    leaveConfirm: "Zeker weten? Je hebt daarna een nieuwe uitnodigingscode nodig.",
    leaveYes: "Ja, ontkoppelen",
    cancel: "Annuleren",
    states: {
      off: "Uit",
      starting: "Opstarten…",
      connecting: "Verbinden met de relay…",
      connected: "Verbonden",
      error: "Probleem; EMS probeert het automatisch opnieuw",
      clock_wrong:
        "De klok van deze Mini loopt meer dan 4 minuten verkeerd. Zet datum en tijd op "
        + "automatisch.",
      revoked: "Deze Mini is van de relay verwijderd. Ontkoppel en vraag een nieuwe code.",
    } as Record<string, string>,
    errors: {
      invalid_code: "Deze code klopt niet, is verlopen of is al gebruikt.",
      already_enrolled: "Deze Mini is al gekoppeld.",
      not_enrolled: "Deze Mini is nog niet gekoppeld.",
      state_damaged: "De koppelgegevens zijn beschadigd. Ontkoppel eerst.",
      rate_limited: "Te veel pogingen. Probeer het over een paar minuten opnieuw.",
      unavailable: "De relay is tijdelijk niet beschikbaar. Probeer het later opnieuw.",
      unreachable: "De relay is niet bereikbaar. Controleer de internetverbinding van de Mini.",
      bad_response: "De relay gaf een onverwacht antwoord. Probeer het later opnieuw.",
      start_failed: "Toegang op afstand kon niet starten. Kijk in het log van EMS.",
    } as Record<string, string>,
    errorOther: (code: string) => `Er ging iets mis (${code}).`,
    network: "Geen verbinding met EMS. Controleer je netwerk en probeer het opnieuw.",
  },
  en: {
    title: "Away from home",
    intro:
      "View your EMS outside your home network too, through the EMS relay. View only: remote "
      + "control is not available yet. The connection is encrypted all the way to this Mini; the "
      + "relay cannot read it.",
    sessionOnly:
      "You are signed in with an access token. Remote access is managed with your password only: "
      + "log out and sign in again with your username and password.",
    relogin: "Log out and sign in again",
    openRelay: (host: string) => `Open ${host}`,
    loadFailed: "Could not load the remote access status.",
    stepsTitle: "How to switch it on",
    steps: [
      "Open the relay website below and create an account (or sign in).",
      "Click Make a connection code there and copy the code.",
      "Paste the code here and click Connect.",
    ],
    codeLabel: "Invite code",
    enroll: "Connect",
    enrolling: "Connecting…",
    damaged:
      "The connection details on this Mini are damaged. Disconnect, then connect again with a new "
      + "code.",
    enabledLabel: "Remote access on",
    address: "Address",
    status: "Status",
    certificate: "Certificate",
    certValid: (d: string) => `Valid until ${d}`,
    certExpired: (d: string) => `Expired on ${d}. The Mini renews it itself once the tunnel is `
      + "connected.",
    loadStale: "Could not update the status just now; EMS keeps trying.",
    enrolledNotEnabled: (reason: string) => `Connected, but switching it on failed: ${reason}`,
    certPending:
      "No certificate yet. The Mini gets one itself once the tunnel is connected; this can take a "
      + "few minutes.",
    pinMismatch:
      "The certificate does not match this Mini's key. The app will refuse to connect.",
    lastMessage: "Last message",
    details: "Technical details",
    miniId: "Mini ID",
    relay: "Relay",
    issuer: "Issued by",
    pinPrimary: "Pin (primary)",
    pinBackup: "Pin (backup)",
    leave: "Disconnect",
    leaveConfirm: "Are you sure? You will need a new invite code afterwards.",
    leaveYes: "Yes, disconnect",
    cancel: "Cancel",
    states: {
      off: "Off",
      starting: "Starting…",
      connecting: "Connecting to the relay…",
      connected: "Connected",
      error: "Problem; EMS retries automatically",
      clock_wrong:
        "This Mini's clock is more than 4 minutes off. Set date and time to automatic.",
      revoked: "This Mini was removed from the relay. Disconnect and ask for a new code.",
    } as Record<string, string>,
    errors: {
      invalid_code: "This code is wrong, has expired or was already used.",
      already_enrolled: "This Mini is already connected.",
      not_enrolled: "This Mini is not connected yet.",
      state_damaged: "The connection details are damaged. Disconnect first.",
      rate_limited: "Too many attempts. Try again in a few minutes.",
      unavailable: "The relay is temporarily unavailable. Try again later.",
      unreachable: "Cannot reach the relay. Check the Mini's internet connection.",
      bad_response: "The relay gave an unexpected answer. Try again later.",
      start_failed: "Remote access could not start. See the EMS log.",
    } as Record<string, string>,
    errorOther: (code: string) => `Something went wrong (${code}).`,
    network: "No connection to EMS. Check your network and try again.",
  },
});

/** Strip dashes/spaces and upper-case, like the backend's normalize_invite. */
export function normalizeCode(code: string): string {
  return code.replace(/[\s-]/g, "").toUpperCase();
}

export function codeLooksValid(code: string): boolean {
  return /^[A-Z2-9]{26}$/.test(normalizeCode(code));
}

export function errorText(code: string): string {
  return T.errors[code] ?? T.errorOther(code);
}

/** The message for a failed action: session-only and network failures in plain words too. */
export function failureText(httpStatus: number | null, detail: string | null): string {
  if (httpStatus === null) return T.network;
  if (httpStatus === 401 || httpStatus === 403) {
    return detail && detail in T.errors ? T.errors[detail] : T.sessionOnly;
  }
  return errorText(detail ?? `HTTP ${httpStatus}`);
}

/** The relay's website, from the bare host name EMS reports (`relay` in GET /api/remote). Only a
 *  plain host name becomes a link; anything else (empty, a URL, a path) gives null. */
export function relayHref(relay: string | undefined): string | null {
  if (!relay || !/^[a-z0-9.-]+(:\d+)?$/i.test(relay)) return null;
  return `https://${relay}/`;
}

export function certExpired(cert: { not_after: string } | null | undefined, now: number): boolean {
  const t = cert ? Date.parse(cert.not_after) : NaN;
  return !Number.isNaN(t) && t < now;
}

export function stateText(state: string): string {
  return T.states[state] ?? state;
}

type Tone = "live" | "amber" | "danger" | "muted";

export function stateTone(state: string): Tone {
  if (state === "connected") return "live";
  if (state === "error" || state === "clock_wrong" || state === "revoked") return "danger";
  if (state === "off") return "muted";
  return "amber";
}

function fmtDate(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString(locale(), { day: "numeric", month: "long", year: "numeric" });
}

/** How soon to fetch the status again: quickly while things are changing, slowly once settled,
 *  and again after a failed fetch. */
export function pollDelayMs(st: RemoteStatus | null, failed = false): number | null {
  if (failed) return 10_000;
  if (!st || !st.enrolled || !st.enabled) return null;
  const settled = st.tunnel?.state === "connected" && st.certificate;
  return settled ? 30_000 : 5_000;
}

export type RemoteAccessModel = {
  status: RemoteStatus | null;
  /** "session" = only an interactive password session may manage this. */
  blocked: "session" | "load" | null;
  code: string;
  busy: boolean;
  error: string | null;
  confirmLeave: boolean;
  /** The last refresh failed; the card keeps the last known status. */
  stale?: boolean;
  /** Put focus back where the user was: "Disconnect" after Cancel, the code field after
   *  disconnecting. */
  returnFocus?: boolean;
  now?: number;
  onCode: (v: string) => void;
  onEnroll: () => void;
  onToggle: (on: boolean) => void;
  onLeave: () => void;
  onConfirmLeave: (on: boolean) => void;
  /** Sign out so the user can sign in with a password (shown with the session-only hint). */
  onRelogin?: () => void;
  /** Paired phones (#503), shown once this Mini is connected; a slot keeps this view pure. */
  phones?: ReactNode;
};

export function RemoteAccessView(m: RemoteAccessModel) {
  const st = m.status;
  const head = (
    <>
      <h2 className="settings-group-title">{T.title}</h2>
      <p className="settings-group-hint">{T.intro}</p>
    </>
  );
  if (m.blocked === "session") {
    return (
      <div className="settings-access-bar" data-testid="remote-access">
        {head}
        <p className="settings-group-hint" data-testid="remote-session-hint">{T.sessionOnly}</p>
        {m.onRelogin && (
          <button type="button" className="btn-ghost" data-testid="remote-relogin"
            onClick={m.onRelogin}>{T.relogin}</button>
        )}
      </div>
    );
  }
  if (m.blocked === "load" || !st) {
    return (
      <div className="settings-access-bar" data-testid="remote-access">
        {head}
        {m.blocked === "load" && <p className="field-err" role="alert">{T.loadFailed}</p>}
      </div>
    );
  }
  const err = (m.error || m.stale) && (
    <p className="field-err" role="alert" data-testid="remote-error">{m.error ?? T.loadStale}</p>
  );
  // Focus follows the confirmation: onto "Yes" when it appears, back to "Disconnect" on Cancel.
  const leave = m.confirmLeave ? (
    <div className="remote-leave" role="group" aria-label={T.leave}
      aria-describedby="remote-leave-confirm">
      <p className="settings-group-hint" id="remote-leave-confirm">{T.leaveConfirm}</p>
      <button type="button" className="btn-ghost" disabled={m.busy} data-testid="remote-leave-yes"
        autoFocus onClick={m.onLeave}>{T.leaveYes}</button>
      <button type="button" className="btn-ghost" disabled={m.busy}
        onClick={() => m.onConfirmLeave(false)}>{T.cancel}</button>
    </div>
  ) : (
    <button type="button" className="btn-ghost" disabled={m.busy} data-testid="remote-leave"
      autoFocus={m.returnFocus} onClick={() => m.onConfirmLeave(true)}>{T.leave}</button>
  );

  if (!st.enrolled) {
    return (
      <div className="settings-access-bar" data-testid="remote-access">
        {head}
        {st.state_damaged ? (
          <>
            <p className="field-err" role="alert">{T.damaged}</p>
            {leave}
          </>
        ) : (
          <>
            <p className="settings-group-hint" id="remote-steps-title">{T.stepsTitle}</p>
            <ol className="settings-group-hint remote-steps" aria-labelledby="remote-steps-title"
              data-testid="remote-steps">
              {T.steps.map((step) => <li key={step}>{step}</li>)}
            </ol>
            {relayHref(st.relay) && (
              <p>
                <a className="btn-ghost" href={relayHref(st.relay) ?? undefined} target="_blank"
                  rel="noopener noreferrer" data-testid="remote-relay-link">
                  {T.openRelay(st.relay)} ↗
                </a>
              </p>
            )}
            <div className="admin-invite-create">
              <label className="admin-row-field-label" htmlFor="remote-code">{T.codeLabel}</label>
              <input
                id="remote-code"
                type="text"
                data-testid="remote-code"
                value={m.code}
                placeholder="XXXX-XXXX-XXXX-XXXX-XXXX-XXXX-XX"
                autoComplete="off"
                autoCapitalize="characters"
                spellCheck={false}
                autoFocus={m.returnFocus}
                disabled={m.busy}
                onChange={(e) => m.onCode(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && codeLooksValid(m.code)) m.onEnroll();
                }}
              />
              <button type="button" className="btn-primary" data-testid="remote-enroll"
                disabled={m.busy || !codeLooksValid(m.code)} onClick={m.onEnroll}>
                {m.busy ? T.enrolling : T.enroll}
              </button>
            </div>
          </>
        )}
        {err}
      </div>
    );
  }

  const state = st.enabled ? String(st.tunnel?.state ?? "starting") : "off";
  const detail = st.enabled && state !== "connected" ? st.tunnel?.detail : null;
  const cert = st.certificate;
  return (
    <div className="settings-access-bar" data-testid="remote-access">
      {head}
      <div className="field field-bool">
        <div className="field-bool-row">
          <label htmlFor="remote-enabled">{T.enabledLabel}</label>
          <input id="remote-enabled" className="switch-input" type="checkbox" role="switch"
            data-testid="remote-enabled" checked={st.enabled} disabled={m.busy}
            onChange={(e) => m.onToggle(e.target.checked)} />
        </div>
      </div>
      <dl className="remote-facts">
        <dt>{T.address}</dt>
        <dd data-testid="remote-url">{st.url}</dd>
        <dt>{T.status}</dt>
        <dd>
          <span className={`badge badge-${stateTone(state)}`} data-testid="remote-state"
            role="status">{stateText(state)}</span>
          {detail && <span className="remote-detail"> {T.lastMessage}: {detail}</span>}
        </dd>
        {st.enabled && (
          <>
            <dt>{T.certificate}</dt>
            <dd data-testid="remote-cert">
              {!cert
                ? T.certPending
                : certExpired(cert, m.now ?? Date.now())
                  ? T.certExpired(fmtDate(cert.not_after))
                  : T.certValid(fmtDate(cert.not_after))}
              {!cert && st.tunnel?.caddy_error && (
                <span className="remote-detail"> {T.lastMessage}: {st.tunnel.caddy_error}</span>
              )}
            </dd>
          </>
        )}
      </dl>
      {st.pin_ok === false && (
        <p className="field-err" role="alert" data-testid="remote-pin-mismatch">{T.pinMismatch}</p>
      )}
      <details className="remote-details">
        <summary>{T.details}</summary>
        <dl className="remote-facts">
          <dt>{T.miniId}</dt><dd>{st.mini_id}</dd>
          <dt>{T.relay}</dt><dd>{st.relay}</dd>
          {cert && (<><dt>{T.issuer}</dt><dd>{cert.issuer}</dd></>)}
          {st.pins && (
            <>
              <dt>{T.pinPrimary}</dt><dd><code>{st.pins.primary}</code></dd>
              <dt>{T.pinBackup}</dt><dd><code>{st.pins.backup}</code></dd>
            </>
          )}
        </dl>
      </details>
      {m.phones}
      {err}
      {leave}
    </div>
  );
}

async function detailOf(r: Response): Promise<string | null> {
  const b = await r.json().catch(() => ({}));
  return typeof b?.detail === "string" ? b.detail : null;
}

type Outcome = { ok: true; status: RemoteStatus } | { ok: false; message: string };

export function RemoteAccess() {
  const [status, setStatus] = useState<RemoteStatus | null>(null);
  const [blocked, setBlocked] = useState<RemoteAccessModel["blocked"]>(null);
  const [stale, setStale] = useState(false);
  const [hidden, setHidden] = useState(false);
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirmLeave, setConfirmLeave] = useState(false);
  const [returnFocus, setReturnFocus] = useState(false);
  const [tick, setTick] = useState(0); // bumps after every fetch, so the poll timer re-arms
  const alive = useRef(true);
  // Every fetch and action takes a number; an answer older than the newest action is dropped, so
  // a slow poll can never undo a switch or a disconnect.
  const seq = useRef(0);
  const actedAt = useRef(0);

  const load = useCallback(async () => {
    const mine = ++seq.current;
    let failed = false;
    try {
      const r = await apiFetch("/api/remote");
      if (!alive.current || mine < actedAt.current) return;
      if (r.status === 404) {
        setHidden(true);
      } else if (r.status === 401 || r.status === 403) {
        setBlocked("session");
      } else if (!r.ok) {
        failed = true;
      } else {
        const body = (await r.json()) as RemoteStatus;
        if (!alive.current || mine < actedAt.current) return;
        setStatus(body);
        setBlocked(null);
        setStale(false);
      }
    } catch {
      failed = true;
    }
    if (!alive.current) return;
    if (failed) {
      // Keep the last known status and say so; only an empty card shows the load error.
      setStale(true);
      setBlocked((b) => b ?? "load");
    }
    setTick((t) => t + 1);
  }, []);

  useEffect(() => {
    alive.current = true;
    void load();
    const onVisible = () => {
      if (!document.hidden) void load();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      alive.current = false;
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [load]);

  // Poll while remote access is on (quickly until the tunnel and certificate are there) and after a
  // failed fetch; never while an action runs or the browser tab is in the background.
  useEffect(() => {
    const delay = pollDelayMs(status, stale);
    if (delay === null || busy || blocked === "session") return;
    const t = window.setTimeout(() => {
      if (!document.hidden) void load();
    }, delay);
    return () => window.clearTimeout(t);
  }, [status, stale, busy, blocked, tick, load]);

  async function call(path: string, method: string, body?: unknown): Promise<Outcome> {
    actedAt.current = ++seq.current;
    try {
      const r = await apiFetch(path, {
        method,
        headers: body === undefined ? undefined : { "content-type": "application/json" },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
      if (!r.ok) return { ok: false, message: failureText(r.status, await detailOf(r)) };
      return { ok: true, status: (await r.json()) as RemoteStatus };
    } catch {
      return { ok: false, message: failureText(null, null) };
    }
  }

  /** Run one user action (one or more calls) with the controls disabled throughout. */
  async function run(steps: () => Promise<string | null>) {
    setBusy(true);
    setError(null);
    const message = await steps();
    if (!alive.current) return;
    setError(message);
    setBusy(false);
    if (message) void load(); // show the real state next to the error
  }

  function apply(o: Outcome): string | null {
    if (!o.ok) return o.message;
    if (alive.current) {
      setStatus(o.status);
      setStale(false);
      setBlocked(null);
    }
    return null;
  }

  if (hidden) return null;
  return (
    <RemoteAccessView
      status={status}
      blocked={status ? null : blocked}
      stale={stale && status !== null}
      code={code}
      busy={busy}
      error={error}
      confirmLeave={confirmLeave}
      returnFocus={returnFocus}
      onCode={setCode}
      onEnroll={() =>
        void run(async () => {
          const enrolled = await call("/api/remote/enroll", "POST", { code: normalizeCode(code) });
          const failed = apply(enrolled);
          if (failed) return failed;
          setCode("");
          // Enter the code and it works: a successful enrolment switches remote access on at once.
          const on = await call("/api/remote/enabled", "POST", { enabled: true });
          return on.ok ? apply(on) : T.enrolledNotEnabled(on.message);
        })
      }
      onToggle={(on) =>
        void run(async () => apply(await call("/api/remote/enabled", "POST", { enabled: on })))
      }
      onLeave={() =>
        void run(async () => {
          const failed = apply(await call("/api/remote", "DELETE"));
          setConfirmLeave(false);
          setReturnFocus(true); // the code field, or "Disconnect" again if it failed
          return failed;
        })
      }
      phones={status?.enrolled && status.pins ? <RemotePhones scope="all" /> : null}
      onRelogin={() => {
        // Only forget the token in this browser: /api/auth/logout would REVOKE it, and an access
        // token is usually shared with widgets or scripts.
        clearToken();
        location.reload();
      }}
      onConfirmLeave={(on) => {
        setConfirmLeave(on);
        setReturnFocus(!on);
      }}
    />
  );
}
