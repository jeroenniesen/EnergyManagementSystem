import type { Strings } from "./nl";

// English UI strings — must mirror nl.ts key-for-key (typed as `Strings`).
export const en: Strings = {
  appTitle: "Smart Energy Manager",
  nav: {
    aria: "Views",
    dashboard: "Today",
    insights: "Insights",
    opportunities: "Opportunities",
    car: "Car",
    chat: "Chat",
    trading: "Trading",
    setup: "Setup",
    manage: "Manage",
    chatFab: "Ask EMS",
    tradingBack: "Back to Opportunities",
  },
  manage: {
    aria: "Manage sections",
    settings: "Settings",
    setup: "Setup",
    golive: "Go live",
    system: "System",
    audit: "Audit",
    profile: "Profile",
  },
  profile: {
    title: "Profile",
    signedInAs: (user: string, role: string) => `Signed in as ${user} (${role})`,
    roles: { reader: "viewer", user: "user", admin: "admin" },
    languageLabel: "Language",
    languageHint: "Applies to your account only. Other users pick their own language.",
    languageHintShared: "Stored in this browser (no user accounts are set up).",
    saveFailed: "Couldn't save — please try again.",
  },
  languages: { nl: "Nederlands", en: "English" },
};
