// Dutch UI strings — the source dictionary. `Strings` (below) is derived from this object, so
// en.ts must provide every key with the same shape (tsc enforces it). Functions are allowed for
// interpolation; keep them pure.
export const nl = {
  appTitle: "Smart Energy Manager",
  nav: {
    aria: "Weergaven",
    dashboard: "Vandaag",
    insights: "Inzichten",
    opportunities: "Kansen",
    car: "Auto",
    chat: "Chat",
    trading: "Handelen",
    setup: "Inrichten",
    manage: "Beheer",
    chatFab: "Vraag EMS",
    tradingBack: "Terug naar Kansen",
  },
  manage: {
    aria: "Beheeronderdelen",
    settings: "Instellingen",
    setup: "Inrichten",
    golive: "Live gaan",
    system: "Systeem",
    audit: "Logboek",
    profile: "Profiel",
  },
  profile: {
    title: "Profiel",
    signedInAs: (user: string, role: string) => `Ingelogd als ${user} (${role})`,
    roles: { reader: "kijker", user: "gebruiker", admin: "beheerder" } as Record<string, string>,
    languageLabel: "Taal",
    languageHint:
      "Geldt alleen voor jouw account. Andere gebruikers kiezen hun eigen taal.",
    languageHintShared:
      "Opgeslagen in deze browser (er zijn geen gebruikersaccounts ingesteld).",
    saveFailed: "Opslaan mislukt — probeer het opnieuw.",
  },
  languages: { nl: "Nederlands", en: "English" },
};

export type Strings = typeof nl;
