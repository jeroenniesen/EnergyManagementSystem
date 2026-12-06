// UI language (SPEC §9.1: Dutch + English, chosen per user in their profile).
//
// Two access paths over ONE module-level "current language":
//   - `useI18n()` in components (re-renders on change), and
//   - `strings()` for pure helpers (labels/framing functions) that run during render.
// The provider remounts its subtree on a language switch (`key={lang}`), so pure helpers that read
// `strings()` during render can never show a mix of the old and new language.
//
// Resolution order: the signed-in user's saved profile language (App adopts it from /api/auth) →
// this browser's last choice (localStorage) → the browser language ("en*" → English, else Dutch).
import { Fragment, createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";

import { apiFetch } from "../auth";
import { en } from "./en";
import { nl, type Strings } from "./nl";

export type Lang = "nl" | "en";
export const LANGS: readonly Lang[] = ["nl", "en"] as const;
const STORAGE_KEY = "ems.lang";
const DICTS: Record<Lang, Strings> = { nl, en };

export function isLang(v: unknown): v is Lang {
  return v === "nl" || v === "en";
}

export function detectLang(
  stored: string | null,
  browser: string | undefined,
): Lang {
  if (isLang(stored)) return stored;
  return (browser ?? "").toLowerCase().startsWith("en") ? "en" : "nl";
}

function readStored(): string | null {
  try {
    return localStorage.getItem(STORAGE_KEY);
  } catch {
    return null;
  }
}

function writeStored(lang: Lang): void {
  try {
    localStorage.setItem(STORAGE_KEY, lang);
  } catch {
    /* storage disabled — the choice just won't survive a reload */
  }
}

let current: Lang = detectLang(
  readStored(),
  typeof navigator !== "undefined" ? navigator.language : undefined,
);

/** Active dictionary for pure helpers. Components should prefer `useI18n()`. */
export function strings(): Strings {
  return DICTS[current];
}

export function currentLang(): Lang {
  return current;
}

/** Inline pick for sentence builders: `tr("Laadt nu", "Charging now")`. */
export function tr(nl: string, en: string): string {
  return current === "en" ? en : nl;
}

/** Test hook: switch the module-level language without a provider. */
export function setLangForTests(lang: Lang): void {
  current = lang;
}

/** BCP-47 locale for Intl formatting of the active language. */
export function locale(lang: Lang = current): string {
  return lang === "en" ? "en-GB" : "nl-NL";
}

/**
 * A constant that follows the active language. Returns a read-only view whose properties resolve
 * against `byLang[currentLang()]` on every access, so existing `FOO.bar` call sites keep working
 * and pick up the language after a switch (the provider remounts the tree, re-running renders).
 * Both variants must have the same shape (`en` is typed against `nl`).
 */
export function localized<T extends object>(byLang: { nl: T; en: NoInfer<T> }): T {
  const pick = () => byLang[current] as T;
  return new Proxy({} as T, {
    get: (_t, key) => Reflect.get(pick(), key),
    has: (_t, key) => Reflect.has(pick(), key),
    ownKeys: () => Reflect.ownKeys(pick()),
    getOwnPropertyDescriptor: (_t, key) => {
      const d = Reflect.getOwnPropertyDescriptor(pick(), key);
      return d ? { ...d, configurable: true } : undefined;
    },
    set: () => false,
  });
}

type Ctx = {
  lang: Lang;
  s: Strings;
  /**
   * Switch language. `persist` saves it to the signed-in user's profile (and NOT to this browser,
   * so the next person on a shared device keeps their own language); without it the choice is
   * remembered in this browser (legacy shared-token mode). `adopt` applies a profile language
   * without storing anything locally.
   */
  setLang: (lang: Lang, opts?: { persist?: boolean; adopt?: boolean }) => Promise<boolean>;
};

const I18nContext = createContext<Ctx>({
  lang: current,
  s: DICTS[current],
  setLang: async () => false,
});

export function I18nProvider({ children }: { children: ReactNode }) {
  const [lang, setLangState] = useState<Lang>(current);

  const apply = useCallback((next: Lang, store: boolean) => {
    current = next;
    if (store) writeStored(next);
    setLangState(next);
  }, []);

  useEffect(() => {
    document.documentElement.lang = lang;
  }, [lang]);

  const setLang = useCallback(
    async (next: Lang, opts?: { persist?: boolean; adopt?: boolean }) => {
      if (opts?.persist) {
        // Save to the profile BEFORE switching: the switch remounts the app, which re-reads
        // /api/auth — applying first would let that read race the PATCH and revert the choice.
        try {
          const r = await apiFetch("/api/auth/me/preferences", {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ language: next }),
          });
          if (!r.ok) return false;
        } catch {
          return false;
        }
      }
      if (next !== current) apply(next, !opts?.persist && !opts?.adopt);
      return true;
    },
    [apply],
  );

  const value = useMemo(() => ({ lang, s: DICTS[lang], setLang }), [lang, setLang]);
  return (
    <I18nContext.Provider value={value}>
      <Fragment key={lang}>{children}</Fragment>
    </I18nContext.Provider>
  );
}

export function useI18n(): Ctx {
  return useContext(I18nContext);
}
