// Manage → Profile: personal preferences for the signed-in user. Today only the UI language
// (SPEC §9.1 — Dutch + English, per user). With identity auth the choice is saved to the user's
// profile (PATCH /api/auth/me/preferences); in legacy shared-token mode it stays in this browser.
import { useState } from "react";

import { LANGS, useI18n, type Lang } from "./i18n";
import { RemotePhones } from "./RemotePhones";

export function Profile({
  user,
  identityAuth,
}: {
  user: { username: string; role: string } | null;
  identityAuth: boolean;
}) {
  const { s, lang, setLang } = useI18n();
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [pairingQR, setPairingQR] = useState<string>();
  const [qrState, setQRState] = useState<"idle" | "loading" | "failed">("idle");
  // #503: once this Mini has remote access, pairing goes through RemotePhones (a one-time code for
  // this user's own phone); the older LAN-only QR below is then not shown.
  const [remotePairing, setRemotePairing] = useState<boolean | null>(null);
  const pairing = lang === "nl" ? {
    title: "Verbind de iPhone-app",
    show: "Toon koppelcode",
    loading: "Koppelcode maken…",
    hint: "Open EMS op je iPhone en kies Scan koppelcode. Meld je daarna aan met je eigen account.",
    alt: "QR-code met het EMS-serveradres",
    failed: "Koppelcode maken is mislukt. Vul het serveradres handmatig in.",
  } : {
    title: "Connect the iPhone app",
    show: "Show pairing code",
    loading: "Creating pairing code…",
    hint: "Open EMS on iPhone and choose Scan pairing code. Then sign in with your own account.",
    alt: "QR code containing the EMS server address",
    failed: "Couldn't create a pairing code. Enter the server address manually.",
  };

  async function showPairingCode() {
    setQRState("loading");
    try {
      const { toDataURL } = await import("qrcode");
      const payload = JSON.stringify({ base_url: window.location.origin });
      setPairingQR(await toDataURL(payload, { width: 240, margin: 4, errorCorrectionLevel: "M" }));
      setQRState("idle");
    } catch {
      setQRState("failed");
    }
  }

  async function choose(next: Lang) {
    if (next === lang || busy) return;
    setBusy(true);
    setFailed(false);
    const ok = await setLang(next, { persist: identityAuth });
    // On success the provider remounts the app in the new language, so no "saved" state is needed.
    if (!ok) {
      setFailed(true);
      setBusy(false);
    }
  }

  return (
    <section className="profile" data-testid="profile">
      <h2 className="settings-group-title">{s.profile.title}</h2>
      {user && (
        <p className="card-sub" data-testid="profile-user">
          {s.profile.signedInAs(user.username, s.profile.roles[user.role] ?? user.role)}
        </p>
      )}
      <fieldset className="profile-lang" aria-describedby="profile-lang-hint">
        <legend className="field-label" id="profile-lang-legend">{s.profile.languageLabel}</legend>
        <div className="seg-control" role="radiogroup" aria-labelledby="profile-lang-legend">
          {LANGS.map((l) => (
            <label key={l} className={`seg-option${lang === l ? " active" : ""}`}>
              <input
                type="radio"
                name="ui-language"
                value={l}
                checked={lang === l}
                disabled={busy}
                onChange={() => void choose(l)}
                data-testid={`profile-lang-${l}`}
              />
              <span lang={l}>{s.languages[l]}</span>
            </label>
          ))}
        </div>
        <p id="profile-lang-hint" className="field-hint">
          {identityAuth ? s.profile.languageHint : s.profile.languageHintShared}
        </p>
        {failed && (
          <p className="field-error" role="alert" data-testid="profile-lang-error">
            {s.profile.saveFailed}
          </p>
        )}
      </fieldset>
      {identityAuth && <RemotePhones scope="mine" onAvailable={setRemotePairing} />}
      {/* Only once it is known that remote pairing is not available here (no flash of the old QR). */}
      {(!identityAuth || remotePairing === false) && (
        <section className="profile-lang" aria-labelledby="ios-pairing-title">
          <h3 id="ios-pairing-title" className="settings-group-title">{pairing.title}</h3>
          <p className="field-hint">{pairing.hint}</p>
          {pairingQR ? (
            <img src={pairingQR} alt={pairing.alt} width={240} height={240} />
          ) : (
            <button type="button" className="btn-primary" disabled={qrState === "loading"}
              onClick={() => void showPairingCode()}>
              {qrState === "loading" ? pairing.loading : pairing.show}
            </button>
        )}
        {qrState === "failed" && <p role="alert">{pairing.failed}</p>}
      </section>
      )}
    </section>
  );
}
