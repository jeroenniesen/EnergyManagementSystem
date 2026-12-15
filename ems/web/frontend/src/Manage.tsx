import type { ReactNode } from "react";
// Manage view (feat/ux-batch-3): folds the three operator surfaces — Settings, System, Audit —
// behind one top-level nav item with a slim segmented sub-nav. The user's words: they're "often
// used together and eat menu space." Settings/AuditView are mounted UNCHANGED. SystemView gets one
// optional prop (`onNavigate`, production feedback: its action lines needed a real destination) —
// this is purely a container + sub-router otherwise; it never reaches into their internals. The
// active sub-tab + hash routing (#manage, #manage/system, #manage/audit) live in App.tsx; this
// component just renders the tab it's told to.
import { useRef } from "react";

import { AuditView } from "./AuditView";
import { GoLive } from "./GoLive";
import { useI18n } from "./i18n";
import { Profile } from "./Profile";
import { Settings } from "./Settings";
import { Setup } from "./Setup";
import { SystemView } from "./System";

// "setup" (Inrichten) joined Manage in the five-item nav (UX review PR 8); its hash stays #setup.
export type ManageTab = "settings" | "setup" | "golive" | "system" | "audit" | "profile";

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
  // The season strategy control (Automatisch / Zomer / Winter) lives at the top of Settings, not
  // on Thuis: it is a setting, not today's battery control (dashboard redesign 2026-12-13).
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
    <section data-testid="manage">
      <nav
        className="manage-subnav"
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
            {s.manage[t.key]}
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
        {tab === "settings" && strategy}
        {tab === "settings" && (
          <Settings
            key={settingsRevision}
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
