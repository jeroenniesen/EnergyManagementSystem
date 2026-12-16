import { useLayoutEffect, useRef, type ReactNode } from "react";
import { Icon, type IconName } from "./icons";
import { useI18n } from "./i18n";
import { NotificationBell } from "./Notifications";

const destinations = [
  ["dashboard", "home"],
  ["day", "planner"],
  ["car", "car"],
  ["insights", "insights"],
  ["chat", "chat"],
] as const satisfies ReadonlyArray<readonly [string, IconName]>;

type Destination = (typeof destinations)[number][0] | "manage";

export function AppNavigation({ current, onSelect, canOperate, canManage = true, children }: {
  current: Destination;
  onSelect: (key: Destination) => void;
  canOperate: boolean;
  // Two-role model: a non-admin's gear opens their own Profile instead of Manage.
  canManage?: boolean;
  children: ReactNode;
}) {
  const { s } = useI18n();
  const nav = useRef<HTMLElement>(null);
  const previous = useRef<HTMLElement | null>(null);
  const slide = useRef<Animation | undefined>(undefined);
  useLayoutEffect(() => {
    const next = nav.current?.querySelector<HTMLElement>(".nav-active .nav-selection") ?? null;
    const last = previous.current;
    previous.current = next;
    // Measure the in-flight pill before cancelling. Rapid tab changes continue from
    // the visible position, even when the labels have different widths.
    const from = last?.getBoundingClientRect();
    slide.current?.cancel();
    if (!next || !from || last === next || !next.animate ||
        window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const to = next.getBoundingClientRect();
    if (!from.width || !to.width || Math.abs(from.top - to.top) > 2) return;
    slide.current = next.animate([
      { transform: `translateX(${from.left - to.left}px) scaleX(${from.width / to.width})` },
      { transform: "none" },
    ], { duration: 230, easing: "cubic-bezier(.22, 1, .36, 1)" });
  }, [current]);

  function button(key: Destination, icon: IconName) {
    return (
      <button key={key} type="button" className={current === key ? "nav-btn nav-active" : "nav-btn"}
        aria-current={current === key ? "page" : undefined} data-testid={"nav-" + key}
        onClick={() => onSelect(key)}>
        {key !== "manage" && <span className="nav-selection" aria-hidden="true" />}
        <Icon name={icon} />
        <span className={key === "manage" ? "sr-only" : undefined}>
          {key === "manage" && !canManage ? s.manage.profile : s.nav[key]}
        </span>
      </button>
    );
  }
  return (
    <header className="topbar">
      <h1 aria-label={s.appTitle}>
        <svg viewBox="0 0 32 32" width="32" height="32" aria-hidden="true" fill="none" stroke="currentColor"
          strokeWidth="2.8" strokeLinejoin="round" strokeLinecap="round">
          <path d="M4 24V12L16 3l12 9v12q0 3-3 3h-5M4 23q0 4 4 4h3" />
          <path d="m18 9-9 11h6l-1 8 9-12h-6Z" fill="currentColor" stroke="none" />
        </svg>
        EMS
      </h1>
      <nav ref={nav} className="nav glass-bar" aria-label={s.nav.aria}>
        {destinations.map(([key, icon]) => button(key, icon))}
      </nav>
      <div className="nav-tools glass-bar">
        <NotificationBell canOperate={canOperate} onSelect={onSelect} />
        {button("manage", "settings")}
      </div>
      <div className="page-context">
        <h2 key={current}>{s.nav[current]}</h2>
        <div className="run-status">{children}</div>
      </div>
    </header>
  );
}
