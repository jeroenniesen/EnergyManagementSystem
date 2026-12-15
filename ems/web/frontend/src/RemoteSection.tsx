// Settings → "Remote access" (#manage/settings/remote): the one place to connect the phone app and,
// for an admin, to switch on access from outside the home through the EMS relay. It used to sit at
// the bottom of Access & security (admins only) with the phone QR in Manage → Profile, where people
// could not find it. Shown to every signed-in user:
//   - everyone: pair their own phone (RemotePhones scope "mine" once this Mini has remote access,
//     else the LAN-only QR with this page's address, the format older app builds read);
//   - admins: the relay card (RemoteAccess), which also lists every user's phones;
//   - others: one line saying an admin switches on remote access.
// The APIs and QR payloads are unchanged; only where they are shown moved.
import { useEffect, useState } from "react";

import { apiFetch } from "./auth";
import { localized } from "./i18n";
import { RemoteAccess } from "./RemoteAccess";
import { RemotePhones } from "./RemotePhones";

const T = localized({
  nl: {
    phoneTitle: "Verbind de iPhone-app",
    phoneHint:
      "Open de EMS-app op je iPhone en kies QR-code scannen. Je telefoon moet thuis op hetzelfde "
      + "netwerk zitten. Meld je daarna in de app aan met je eigen account.",
    show: "Toon koppelcode",
    loading: "Koppelcode maken…",
    alt: "QR-code met het EMS-serveradres",
    failed: "Koppelcode maken is mislukt. Vul het serveradres in de app handmatig in.",
    adminOnly:
      "Toegang buiten je eigen netwerk zet een beheerder aan, op deze pagina. Daarna kun je hier "
      + "je telefoon koppelen voor thuis én onderweg.",
    needsUsers:
      "Toegang buiten je eigen netwerk werkt alleen met gebruikersaccounts: log in met een "
      + "gebruikersnaam en wachtwoord.",
  },
  en: {
    phoneTitle: "Connect the iPhone app",
    phoneHint:
      "Open the EMS app on your iPhone and choose Scan QR code. Your phone needs to be at home, on "
      + "the same network. Then sign in in the app with your own account.",
    show: "Show pairing code",
    loading: "Creating pairing code…",
    alt: "QR code containing the EMS server address",
    failed: "Couldn't create a pairing code. Enter the server address in the app manually.",
    adminOnly:
      "An admin switches on access from outside your home network, on this page. After that you "
      + "can pair your phone here for home and away.",
    needsUsers:
      "Access from outside your home network needs user accounts: sign in with a username and "
      + "password.",
  },
});

/** The LAN-only QR: `{"base_url": <this page's origin>}`, read by every app build so far. */
function LanPairing() {
  const [qr, setQr] = useState<string>();
  const [state, setState] = useState<"idle" | "loading" | "failed">("idle");

  async function show() {
    setState("loading");
    try {
      const { toDataURL } = await import("qrcode");
      const payload = JSON.stringify({ base_url: window.location.origin });
      setQr(await toDataURL(payload, { width: 240, margin: 4, errorCorrectionLevel: "M" }));
      setState("idle");
    } catch {
      setState("failed");
    }
  }

  return (
    <section className="settings-access-bar" aria-labelledby="ios-pairing-title"
      data-testid="lan-pairing">
      <h2 id="ios-pairing-title" className="settings-group-title">{T.phoneTitle}</h2>
      <p className="settings-group-hint">{T.phoneHint}</p>
      {qr ? (
        <img src={qr} alt={T.alt} width={240} height={240} />
      ) : (
        <button type="button" className="btn-primary" disabled={state === "loading"}
          data-testid="lan-pairing-show" onClick={() => void show()}>
          {state === "loading" ? T.loading : T.show}
        </button>
      )}
      {state === "failed" && <p role="alert">{T.failed}</p>}
    </section>
  );
}

/** Whether this user can pair through the relay here (same rule as RemotePhones scope "mine": this
 *  Mini has remote access and this is a password session). null while unknown. */
function useRemotePairing(enabled: boolean): boolean | null {
  const [available, setAvailable] = useState<boolean | null>(enabled ? null : false);
  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    apiFetch("/api/remote/phones")
      .then(async (r) => {
        const body = r.ok ? ((await r.json()) as { available?: unknown }) : null;
        if (alive) setAvailable(body?.available === true);
      })
      .catch(() => {
        if (alive) setAvailable(false);
      });
    return () => {
      alive = false;
    };
  }, [enabled]);
  return available;
}

export function RemoteSection({ isAdmin, identityAuth }: { isAdmin: boolean; identityAuth: boolean }) {
  const remotePairing = useRemotePairing(identityAuth);
  return (
    <div data-testid="remote-section">
      {/* An admin's phones (and everyone else's) are in the relay card below; others pair here. */}
      {remotePairing === true && !isAdmin && (
        <div className="settings-access-bar">
          <RemotePhones scope="mine" />
        </div>
      )}
      {remotePairing === false && <LanPairing />}
      {isAdmin ? (
        <RemoteAccess />
      ) : (
        remotePairing === false && (
          <p className="settings-group-hint" data-testid="remote-admin-only">
            {identityAuth ? T.adminOnly : T.needsUsers}
          </p>
        )
      )}
    </div>
  );
}
