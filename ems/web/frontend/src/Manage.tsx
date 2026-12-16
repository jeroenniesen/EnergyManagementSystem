// Activity shares the audit route so saved links and keyboard navigation keep working.
import { useRef, type ReactNode } from "react";

import { Icon, type IconName } from "./icons";
import { AuditView } from "./AuditView";
import { GoLive } from "./GoLive";
import { localized, useI18n } from "./i18n";
import { AccountTokens } from "./AccountTokens";
import { apiFetch, clearToken } from "./auth";
import { Profile } from "./Profile";
import { RemoteSection } from "./RemoteSection";
import { Settings } from "./Settings";
import { Setup } from "./Setup";
import { SystemView } from "./System";

// "setup" (Inrichten) joined Manage in the five-item nav (UX review PR 8); its hash stays #setup.
export type ManageTab = "settings" | "setup" | "golive" | "system" | "audit" | "profile";

const tabIcons: Record<ManageTab, IconName> = {
  settings: "sliders", setup: "check", golive: "bolt", system: "grid", audit: "activity", profile: "home",
};

const TABS: { key: ManageTab; testid: string }[] = [
  { key: "settings", testid: "manage-tab-settings" },
  { key: "setup", testid: "manage-tab-setup" },
  { key: "golive", testid: "manage-tab-golive" },
  { key: "system", testid: "manage-tab-system" },
  { key: "audit", testid: "manage-tab-audit" },
  { key: "profile", testid: "manage-tab-profile" },
];

export function Manage({
  tab,
  onTab,
  onSettingsSaved,
  settingsSection,
  settingsRevision = 0,
  canOperate = true,
  isAdmin = false,
  identityAuth = false,
  user = null,
  onHome,
  strategy,
}: {
  tab: ManageTab;
  // `section` is an optional second argument so this same callback can also carry a Settings
  // deep-link (System's health actions) without a second prop — plain tab clicks below just omit
  // it, which resets any pending section (see App.tsx's navigate()).
  onTab: (t: ManageTab, section?: string) => void;
  onSettingsSaved?: (values: Record<string, number | boolean | string>) => void;
  // Which Settings section to open on mount — threaded straight to Settings' `initialSection`.
  settingsSection?: string;
  /** Bumped by App after the strategy card saves, so Settings re-reads strategy.mode. */
  settingsRevision?: number;
  // Reader read-only mode + admin panel gating (auth slice 2 web) — threaded straight to Settings,
  // the only sub-tab with mutating controls or an admin-only surface (System/Audit are read-only).
  canOperate?: boolean;
  isAdmin?: boolean;
  // Identity auth active → hide the deprecated legacy shared-token knobs in Settings (design §8).
  identityAuth?: boolean;
  // Signed-in user (identity auth) for the Profile tab; null in legacy shared-token mode.
  user?: { username: string; role: string } | null;
  // Setup's end screen "Go to the overview" (#295).
  onHome?: () => void;
  // Settings embeds the seasonal controls alongside the installation readings.
  strategy?: ReactNode;
}) {
  const { s } = useI18n();
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  const idx = Math.max(0, TABS.findIndex((t) => t.key === tab));

  // Arrow keys move through the sub-nav like a native tablist (mirrors StrategyCard's segmented
  // control onKeyDown — roving tabindex, wraps around).
  function onKeyDown(e: React.KeyboardEvent) {
    const fwd = e.key === "ArrowRight" || e.key === "ArrowDown";
    const back = e.key === "ArrowLeft" || e.key === "ArrowUp";
    if (!fwd && !back) return;
    e.preventDefault();
    const next = (idx + (fwd ? 1 : -1) + TABS.length) % TABS.length;
    onTab(TABS[next].key);
    refs.current[next]?.focus();
  }

  return (
    <section className="manage-workspace" data-testid="manage">
      <nav
        className="manage-subnav glass-bar"
        role="tablist"
        aria-label={s.manage.aria}
        onKeyDown={onKeyDown}
      >
        {TABS.map((t, i) => (
          <button
            key={t.key}
            ref={(el) => {
              refs.current[i] = el;
            }}
            type="button"
            role="tab"
            id={`manage-tab-${t.key}`}
            aria-controls={`manage-panel-${t.key}`}
            className={`manage-tab${tab === t.key ? " active" : ""}`}
            aria-selected={tab === t.key}
            tabIndex={tab === t.key ? 0 : -1}
            data-testid={t.testid}
            onClick={() => onTab(t.key)}
          >
            <Icon name={tabIcons[t.key]} />{s.manage[t.key]}
          </button>
        ))}
      </nav>
      {/* One surface at a time; each is the exact same component the old top-level views mounted.
          SystemView's model-health action lines (B-37/production feedback) need to jump to another
          Manage sub-tab — `onTab` is already threaded in from App for the sub-nav above, so it's
          reused as-is (no App.tsx change needed) rather than adding a second navigation prop. */}
      <div
        className="manage-panel"
        role="tabpanel"
        id={`manage-panel-${tab}`}
        aria-labelledby={`manage-tab-${tab}`}
        data-testid="manage-panel"
      >
        {tab === "settings" && (
          <Settings
            revision={settingsRevision}
            strategy={strategy}
            onSaved={onSettingsSaved}
            initialSection={settingsSection}
            canOperate={canOperate}
            isAdmin={isAdmin}
            identityAuth={identityAuth}
            onOpenSetup={() => onTab("setup")}
          />
        )}
        {tab === "setup" && (
          <Setup onOpenSettings={(section) => onTab("settings", section)} onDone={onHome} />
        )}
        {tab === "golive" && <GoLive onOpenSettings={(section) => onTab("settings", section)} />}
        {tab === "system" && <SystemView onNavigate={onTab} />}
        {tab === "audit" && <AuditView />}
        {tab === "profile" && <Profile user={user} identityAuth={identityAuth} />}
      </div>
    </section>
  );
}

const ACCOUNT = localized({
  nl: { logout: "Uitloggen" },
  en: { logout: "Log out" },
});

/** Two-role model: what a signed-in non-admin gets in place of Manage. A user may only USE the
 *  app, so there is no Settings, Setup, Go live or System here — only their own account: language,
 *  pairing their own phone and their own access tokens. The Activity nav item shares the audit
 *  route, so `tab === "audit"` still shows the activity log. The server enforces the same split
 *  (ems/web/authz.py USER_SETTINGS_KEYS / ADMIN_PATHS); this only keeps the UI honest. */
export function UserAccount({
  tab,
  user,
}: {
  tab: ManageTab;
  user: { username: string; role: string } | null;
}) {
  if (tab === "audit") {
    return (
      <section className="manage-workspace" data-testid="manage">
        <div className="manage-panel" data-testid="manage-panel"><AuditView /></div>
      </section>
    );
  }
  return (
    <section className="manage-workspace" data-testid="user-account">
      <div className="manage-panel" data-testid="manage-panel">
        <Profile user={user} identityAuth canManage={false} />
        <RemoteSection isAdmin={false} identityAuth />
        <AccountTokens />
        <button
          type="button"
          className="btn-ghost"
          data-testid="logout"
          onClick={async () => {
            await apiFetch("/api/auth/logout", { method: "POST" });
            clearToken();
            location.reload();
          }}
        >
          {ACCOUNT.logout}
        </button>
      </div>
    </section>
  );
}
