// Manage → Profile: personal preferences for the signed-in user. Today only the UI language
// (SPEC §9.1 — Dutch + English, per user). With identity auth the choice is saved to the user's
// profile (PATCH /api/auth/me/preferences); in legacy shared-token mode it stays in this browser.
// Pairing the phone moved to Settings → Remote access; Profile links there.
import { useState } from "react";

import { LANGS, useI18n, type Lang } from "./i18n";

export function Profile({
  user,
  identityAuth,
  canManage = true,
}: {
  user: { username: string; role: string } | null;
  identityAuth: boolean;
  // Two-role model: a non-admin has no Settings, so the links into it are left out (the phone
  // pairing is shown right below this panel instead — see UserAccount in Manage.tsx).
  canManage?: boolean;
}) {
  const { s, lang, setLang } = useI18n();
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  const pairing = lang === "nl" ? {
    title: "Je telefoon",
    text: "De iPhone-app koppel je nu onder Instellingen → Toegang op afstand.",
    link: "Naar Toegang op afstand",
  } : {
    title: "Your phone",
    text: "You now connect the iPhone app under Settings → Remote access.",
    link: "Go to Remote access",
  };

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
      {canManage && (
        <>
      <section className="profile-lang" aria-labelledby="profile-appearance-title">
        <h3 id="profile-appearance-title" className="settings-group-title">
          {lang === "nl" ? "Weergave" : "Appearance"}
        </h3>
        <a className="btn-ghost" href="#manage/settings/ui" data-testid="profile-theme-link">
          {lang === "nl" ? "Licht, donker of automatisch" : "Light, dark or automatic"}
        </a>
      </section>
      <section className="profile-lang" aria-labelledby="profile-phone-title">
        <h3 id="profile-phone-title" className="settings-group-title">{pairing.title}</h3>
        <p className="field-hint">{pairing.text}</p>
        <a className="btn-ghost" href="#manage/settings/remote" data-testid="profile-remote-link">
          {pairing.link}
        </a>
      </section>
        </>
      )}
    </section>
  );
}
