// Settings → Access & security → "Remote access" (#501): enrol this Mini with the EMS relay using
// an invite code, switch remote access on/off, and see the tunnel and certificate status. The
// user's requirement: no technical configuration on the Mini — enter the code and it works.
//
// Backend: GET/POST/DELETE /api/remote (ems/web/routes/remote.py), ADMIN + interactive session
// only. Settings mounts this only for admins; a 401/403 (e.g. an access token instead of a
// password session) shows a hint instead, and a 404 (an install without remote support) renders
// nothing. Split like ConsumersCard: `RemoteAccessView` is pure (unit-tested), `RemoteAccess`
// fetches and polls.
import { useCallback, useEffect, useRef, useState } from "react";

import { apiFetch } from "./auth";
import { locale, localized } from "./i18n";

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
    title: "Toegang op afstand",
    intro:
      "Bekijk je EMS ook buiten je eigen netwerk, via de EMS-relay. Alleen bekijken: bedienen op "
      + "afstand kan nog niet. De verbinding is versleuteld tot op deze Mini; de relay kan niet "
      + "meekijken.",
    sessionOnly: "Log in met je wachtwoord om toegang op afstand te beheren.",
    loadFailed: "De status van toegang op afstand kon niet worden geladen.",
    notEnrolled:
      "Vraag de beheerder van de relay om een uitnodigingscode en vul die hier in. Meer is niet "
      + "nodig.",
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
  },
  en: {
    title: "Remote access",
    intro:
      "View your EMS outside your home network too, through the EMS relay. View only: remote "
      + "control is not available yet. The connection is encrypted all the way to this Mini; the "
      + "relay cannot read it.",
    sessionOnly: "Sign in with your password to manage remote access.",
    loadFailed: "Could not load the remote access status.",
    notEnrolled:
      "Ask the relay's administrator for an invite code and enter it here. That's all it takes.",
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

/** How soon to fetch the status again: quickly while things are changing, slowly once settled. */
export function pollDelayMs(st: RemoteStatus | null): number | null {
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
  onCode: (v: string) => void;
  onEnroll: () => void;
  onToggle: (on: boolean) => void;
  onLeave: () => void;
  onConfirmLeave: (on: boolean) => void;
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
  const err = m.error && (
    <p className="field-err" role="alert" data-testid="remote-error">{m.error}</p>
  );
  const leave = m.confirmLeave ? (
    <div className="remote-leave" role="group" aria-label={T.leave}>
      <p className="settings-group-hint">{T.leaveConfirm}</p>
      <button type="button" className="btn-ghost" disabled={m.busy} data-testid="remote-leave-yes"
        onClick={m.onLeave}>{T.leaveYes}</button>
      <button type="button" className="btn-ghost" disabled={m.busy}
        onClick={() => m.onConfirmLeave(false)}>{T.cancel}</button>
    </div>
  ) : (
    <button type="button" className="btn-ghost" disabled={m.busy} data-testid="remote-leave"
      onClick={() => m.onConfirmLeave(true)}>{T.leave}</button>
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
            <p className="settings-group-hint">{T.notEnrolled}</p>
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
              {cert ? T.certValid(fmtDate(cert.not_after)) : T.certPending}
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
      {err}
      {leave}
    </div>
  );
}

async function detailOf(r: Response): Promise<string> {
  const b = await r.json().catch(() => ({}));
  return typeof b?.detail === "string" ? b.detail : `HTTP ${r.status}`;
}

export function RemoteAccess() {
  const [status, setStatus] = useState<RemoteStatus | null>(null);
  const [blocked, setBlocked] = useState<RemoteAccessModel["blocked"]>(null);
  const [hidden, setHidden] = useState(false);
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirmLeave, setConfirmLeave] = useState(false);
  const alive = useRef(true);

  const load = useCallback(async () => {
    try {
      const r = await apiFetch("/api/remote");
      if (!alive.current) return;
      if (r.status === 404) return setHidden(true);
      if (r.status === 401 || r.status === 403) return setBlocked("session");
      if (!r.ok) return setBlocked("load");
      setStatus(await r.json());
      setBlocked(null);
    } catch {
      if (alive.current) setBlocked("load");
    }
  }, []);

  useEffect(() => {
    alive.current = true;
    void load();
    return () => {
      alive.current = false;
    };
  }, [load]);

  // Poll while remote access is on: quickly until the tunnel and certificate are there.
  useEffect(() => {
    const delay = pollDelayMs(status);
    if (delay === null || busy) return;
    const t = window.setTimeout(() => void load(), delay);
    return () => window.clearTimeout(t);
  }, [status, busy, load]);

  async function act(path: string, method: string, body?: unknown) {
    setBusy(true);
    setError(null);
    try {
      const r = await apiFetch(path, {
        method,
        headers: body === undefined ? undefined : { "content-type": "application/json" },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
      if (!r.ok) {
        setError(errorText(await detailOf(r)));
        await load();
        return false;
      }
      if (alive.current) setStatus(await r.json());
      return true;
    } catch (e) {
      setError(errorText(e instanceof Error ? e.message : String(e)));
      return false;
    } finally {
      if (alive.current) setBusy(false);
    }
  }

  if (hidden) return null;
  return (
    <RemoteAccessView
      status={status}
      blocked={blocked}
      code={code}
      busy={busy}
      error={error}
      confirmLeave={confirmLeave}
      onCode={setCode}
      onEnroll={async () => {
        // Enter the code and it works: a successful enrolment switches remote access on at once.
        if (await act("/api/remote/enroll", "POST", { code: normalizeCode(code) })) {
          setCode("");
          await act("/api/remote/enabled", "POST", { enabled: true });
        }
      }}
      onToggle={(on) => void act("/api/remote/enabled", "POST", { enabled: on })}
      onLeave={async () => {
        await act("/api/remote", "DELETE");
        setConfirmLeave(false);
      }}
      onConfirmLeave={setConfirmLeave}
    />
  );
}
