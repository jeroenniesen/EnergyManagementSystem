// Activity shares the audit route so saved links and keyboard navigation keep working.
import { AllDevices } from "./AllDevices";
import { type ReactNode } from "react";

import { AuditView } from "./AuditView";
import { GoLive } from "./GoLive";
import { localized, useI18n, tr } from "./i18n";
import { AccountTokens } from "./AccountTokens";
import { apiFetch, clearToken } from "./auth";
import { Profile } from "./Profile";
import { RemoteSection } from "./RemoteSection";
import { Settings } from "./Settings";
import { Setup } from "./Setup";
import { Software } from "./Software";
import { SystemView } from "./System";

// "setup" (Inrichten) joined Manage in the five-item nav (UX review PR 8); its hash stays #setup.
export type ManageTab = "settings" | "setup" | "golive" | "system" | "audit" | "profile";

export function Manage({
  tab,
  onTab,
  onSettingsSaved,
  guard, settingsSection,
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
  guard: React.MutableRefObject<null | ((hash: string) => boolean)>;
  settingsSection?: string;
  /** Bumped by App after the strategy card saves, so Settings re-reads strategy.mode. */
  settingsRevision?: number;
  // Reader read-only mode + admin panel gating (auth slice 2 web) — threaded straight to Settings,
  // the only sub-tab with mutating controls or an admin-only surface (software permissions come from the server).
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
  return (
    <section className="manage-workspace" data-testid="manage">
      {tab !== "settings" && (
        <button type="button" className="btn-ghost" data-testid="manage-tab-settings"
          onClick={() => onTab("settings", tab === "profile" ? "personal" : "admin")}>
          ‹ {s.manage.settings}
        </button>
      )}
      <div className="manage-panel" role="region" aria-label={s.manage[tab]} data-testid="manage-panel">
        {tab === "settings" && (
          <Settings
            guard={guard} openTab={onTab}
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
        {tab === "system" && <><Software /><SystemView onNavigate={onTab} /></>}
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
        <h2>{tr("Alle apparaten", "All devices")}</h2>
        <AllDevices />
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
