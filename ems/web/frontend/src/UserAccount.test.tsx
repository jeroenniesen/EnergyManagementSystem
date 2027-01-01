// Two-role model (S1): a non-admin gets no Manage tab — the gear says "Profile"/"Profiel" and opens only
// their own account (no Settings, Setup, Go live or System).
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, test } from "vitest";

import { AppNavigation } from "./AppNavigation";
import { setLangForTests } from "./i18n";
import { UserAccount } from "./Manage";

afterEach(() => setLangForTests("nl"));

describe("non-admin account instead of Manage", () => {
  // Without a provider useI18n falls back to English.
  test("the gear is labelled Profile for a non-admin and Settings for an admin", () => {
    const nav = (canManage: boolean) => renderToStaticMarkup(
      <AppNavigation current="dashboard" onSelect={() => {}} canOperate canManage={canManage}>
        {null}
      </AppNavigation>,
    );
    expect(nav(false)).toContain(">Profile<");
    expect(nav(false)).not.toContain(">Settings<");
    expect(nav(true)).toContain(">Settings<");
  });

  test("the account page has no Manage sub-tabs or Settings", () => {
    setLangForTests("nl");
    const html = renderToStaticMarkup(
      <UserAccount tab="settings" user={{ username: "sam", role: "user" }} />,
    );
    expect(html).toContain('data-testid="user-account"');
    expect(html).toContain('data-testid="profile"');
    expect(html).toContain('data-testid="remote-section"');
    expect(html).not.toContain("manage-tab-settings");
    expect(html).not.toContain('data-testid="profile-theme-link"');
    expect(html).not.toContain('data-testid="profile-remote-link"');
  });
});
