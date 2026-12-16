// One small inline-SVG icon set for the whole UI — replaces the earlier mix of emoji, Unicode
// glyphs and CSS dots with a single consistent visual language. Self-hosted (no CDN, per SPEC),
// 16px, stroke = currentColor so each icon inherits its surrounding text colour. Icons are
// decorative (the text label carries the meaning), so they are aria-hidden.

export type IconName =
  | "battery-level"
  | "home"
  | "insights"
  | "activity"
  | "settings"
  | "next"
  | "grid"
  | "solar"
  | "bolt"
  | "bulb"
  | "sliders"
  | "euro"
  | "auto"
  | "winter"
  | "car"
  | "check"
  | "alert"
  | "bell"
  | "chat"
  | "battery-tower"
  | "edit"
  | "planner"
  | "flag"
  | "cross";

const PATHS: Record<IconName, React.ReactNode> = {
  // Battery outline (how full it is) — body fills the canvas, terminal nub flush to its right.
  "battery-level": (
    <>
      <rect x="1" y="7" width="18" height="10" rx="2" />
      <line x1="23" y1="10" x2="23" y2="14" />
    </>
  ),
  insights: <path d="M3 13h3v7H3z M10 8h3v12h-3z M17 3h3v17h-3z" />,
  planner: <><rect x="3" y="5" width="18" height="16" rx="3"/><path d="M7 3v4M17 3v4M3 10h18M8 15h3"/></>,
  activity: <path d="M3 11a9 9 0 1 1 2 7M3 5v6h6M12 7v5l3 2" />,
  settings: (
    <>
      <path d="m10 2-.6 2.8-2.1.9-2.5-1.3-2.4 3.4 1.9 2-.3 2.5-2 1.7 1.8 4 2.7-.5 2 1.6.5 2.7h6l.5-2.7 2-1.6 2.7.5 1.8-4-2-1.7-.3-2.5 1.9-2-2.4-3.4-2.5 1.3-2.1-.9L14 2z" />
      <circle cx="12" cy="12" r="3.5" />
    </>
  ),
  next: <path d="m9 6 6 6-6 6" />,
  // House (whole-home load).
  home: (
    <>
      <path d="M3 9l9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" />
      <path d="M9 22V12h6v10" />
    </>
  ),
  // Plug (the grid connection).
  grid: (
    <>
      <path d="M9 8V2" />
      <path d="M15 8V2" />
      <path d="M18 8v5a4 4 0 0 1-4 4h-4a4 4 0 0 1-4-4V8z" />
      <path d="M12 21v-4" />
    </>
  ),
  // Sun (solar).
  solar: (
    <>
      <circle cx="12" cy="12" r="4" />
      <path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41" />
    </>
  ),
  // Lightning bolt (battery power flow).
  bolt: <path d="M13 2L3 14h9l-1 8 10-12h-9z" />,
  // Lightbulb (home use / consumption).
  bulb: (
    <>
      <path d="M15 14c.2-1 .7-1.7 1.5-2.5C17.7 10.6 18 9.3 18 8A6 6 0 0 0 6 8c0 1.3.3 2.6 1.5 3.5.8.8 1.3 1.5 1.5 2.5" />
      <path d="M9 18h6" />
      <path d="M10 22h4" />
    </>
  ),
  // Sliders (the battery's running mode).
  sliders: (
    <>
      <line x1="21" y1="6" x2="14" y2="6" />
      <line x1="10" y1="6" x2="3" y2="6" />
      <line x1="21" y1="12" x2="12" y2="12" />
      <line x1="8" y1="12" x2="3" y2="12" />
      <line x1="21" y1="18" x2="16" y2="18" />
      <line x1="12" y1="18" x2="3" y2="18" />
      <line x1="14" y1="4" x2="14" y2="8" />
      <line x1="8" y1="10" x2="8" y2="14" />
      <line x1="16" y1="16" x2="16" y2="20" />
    </>
  ),
  // Euro (money saved).
  euro: (
    <>
      <path d="M4 10h12" />
      <path d="M4 14h9" />
      <path d="M19 6a7.7 7.7 0 0 0-5.2-2A7.9 7.9 0 0 0 6 12a7.9 7.9 0 0 0 7.8 8 7.7 7.7 0 0 0 5.2-2" />
    </>
  ),
  // Circular arrows (Auto / follows the season).
  auto: (
    <>
      <path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8" />
      <path d="M21 3v5h-5" />
      <path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16" />
      <path d="M3 21v-5h5" />
    </>
  ),
  // Circle-check (a plan check that passed).
  check: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="m8.5 12 2.5 2.5 4.5-5" />
    </>
  ),
  // Alert triangle (a plan check that needs attention).
  alert: (
    <>
      <path d="M10.3 4.3 2.6 17.8a1.5 1.5 0 0 0 1.3 2.2h16.2a1.5 1.5 0 0 0 1.3-2.2L13.7 4.3a1.5 1.5 0 0 0-2.6 0Z" />
      <path d="M12 9v4" />
      <path d="M12 17h.01" />
    </>
  ),
  // Car (EV charging).
  car: (
    <>
      <path d="M3 13l2-5.2A2 2 0 0 1 6.9 6.5h10.2a2 2 0 0 1 1.9 1.3L21 13v3a1 1 0 0 1-1 1h-1" />
      <path d="M5 17H4a1 1 0 0 1-1-1v-3" />
      <path d="M3 13h18" />
      <circle cx="7.5" cy="17" r="1.8" />
      <circle cx="16.5" cy="17" r="1.8" />
      <path d="M9.3 17h5.4" />
    </>
  ),
  // Bell (notifications).
  bell: (
    <>
      <path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9" />
      <path d="M13.73 21a2 2 0 0 1-3.46 0" />
    </>
  ),
  // Snowflake (winter strategy).
  winter: (
    <>
      <line x1="2" y1="12" x2="22" y2="12" />
      <line x1="12" y1="2" x2="12" y2="22" />
      <path d="m20 16-4-4 4-4" />
      <path d="m4 8 4 4-4 4" />
      <path d="m16 4-4 4-4-4" />
      <path d="m8 20 4-4 4 4" />
    </>
  ),
  // Speech bubble (Vraag EMS).
  chat: <path d="M21 12a8 8 0 0 1-11.6 7.1L4 20.5l1.4-4.9A8 8 0 1 1 21 12Z" />,
  // The home battery as it stands in the hall: a tall tower of stacked modules (Indevolt cluster).
  "battery-tower": (
    <>
      <rect x="7" y="2" width="10" height="20" rx="2" />
      <line x1="7" y1="9" x2="17" y2="9" />
      <line x1="7" y1="15.5" x2="17" y2="15.5" />
      <line x1="10.5" y1="5.5" x2="13.5" y2="5.5" />
    </>
  ),
  // Pencil (change a value).
  edit: (
    <>
      <path d="M17 3a2.8 2.8 0 0 1 4 4L7.5 20.5 2 22l1.5-5.5Z" />
    </>
  ),
  // Cross (a condition not met).
  cross: (
    <>
      <path d="M18 6 6 18" />
      <path d="m6 6 12 12" />
    </>
  ),
  // Flag (a deadline on a timeline).
  flag: (
    <>
      <path d="M4 22V4" />
      <path d="M4 4h13l-2 4 2 4H4" />
    </>
  ),
};

export function Icon({ name, className }: { name: IconName; className?: string }) {
  return (
    <svg
      className={className}
      width="16"
      height="16"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      {PATHS[name]}
    </svg>
  );
}

// Settings menu: one glyph per section group, same stroke language as the icons above (merged from
// settingsIcons.tsx on 2026-12-14 so the UI has one icon set).
const SECTION_PATHS: Record<string, React.ReactNode> = {
  // Overview — a checklist (what still stands between EMS and live writing).
  diagnostics: <path d="M2 12h5l3-9 4 18 3-9h5" />,
  overview: (
    <>
      <path d="m4.5 7 1.5 1.5L8.5 6" />
      <path d="M11 7.5h8.5" />
      <path d="m4.5 13 1.5 1.5 2.5-2.5" />
      <path d="M11 13.5h8.5" />
      <path d="M11 19h8.5" />
    </>
  ),
  // Away (vacation mode) — a suitcase.
  away: (
    <>
      <rect x="3" y="7" width="18" height="13" rx="2" />
      <path d="M9 7V5a2 2 0 0 1 2-2h2a2 2 0 0 1 2 2v2" />
    </>
  ),
  // Remote access — a phone.
  remote: (
    <>
      <rect x="7" y="3" width="10" height="18" rx="2" />
      <path d="M11 17.5h2" />
    </>
  ),
  // Connection — two chain links (device/service wiring).
  connection: (
    <>
      <path d="M9 12h6" />
      <path d="M8.5 8H7a4 4 0 0 0 0 8h1.5" />
      <path d="M15.5 8H17a4 4 0 0 1 0 8h-1.5" />
    </>
  ),
  // Meters — a gauge dial with a needle.
  meters: (
    <>
      <path d="M4 18a8 8 0 1 1 16 0" />
      <path d="M12 14a1.6 1.6 0 1 0 0-3.2 1.6 1.6 0 0 0 0 3.2z" />
      <path d="m12.9 11.4 2.6-2.9" />
    </>
  ),
  // Battery — outline + terminal (matches the shared battery glyph).
  battery: (
    <>
      <rect x="3" y="8" width="15" height="9" rx="2" />
      <line x1="21" y1="11" x2="21" y2="14" />
    </>
  ),
  // Prices — euro sign with the two bars.
  prices: (
    <>
      <path d="M16.5 7a5 5 0 1 0 0 10" />
      <path d="M5 10.5h8" />
      <path d="M5 14h6" />
    </>
  ),
  // Appliances (consumers) — washing-machine drum.
  consumers: (
    <>
      <rect x="5" y="4" width="14" height="16" rx="2" />
      <circle cx="12" cy="13" r="4" />
      <path d="M8 7h2" />
    </>
  ),
  // Site — map pin (location + array).
  site: (
    <>
      <path d="M12 21s7-5.5 7-11a7 7 0 1 0-14 0c0 5.5 7 11 7 11z" />
      <circle cx="12" cy="10" r="2.5" />
    </>
  ),
  // Strategy — compass needle.
  strategy: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="m15.5 8.5-2 5.2-5.2 2 2-5.2z" />
    </>
  ),
  // Planner — calendar.
  planner: (
    <>
      <rect x="4" y="5" width="16" height="16" rx="2" />
      <path d="M4 9.5h16" />
      <path d="M8.5 3v4" />
      <path d="M15.5 3v4" />
    </>
  ),
  // Control — shield (safety limits).
  control: <path d="M12 3.2 5 6v5c0 4.5 3 7.4 7 8.8 4-1.4 7-4.3 7-8.8V6z" />,
  // Car (ev) — simple car body with wheels.
  ev: (
    <>
      <path d="M5 13.5 6.4 9.4A2 2 0 0 1 8.3 8h7.4a2 2 0 0 1 1.9 1.4l1.4 4.1V17h-2" />
      <path d="M7 17H5v-3.5" />
      <path d="M5 13.5h14" />
      <circle cx="8" cy="17" r="1.6" />
      <circle cx="16" cy="17" r="1.6" />
    </>
  ),
  // AI — a spark/sparkle.
  ai: (
    <>
      <path d="M12 3.5 13.7 8 18 9.5 13.7 11 12 15.5 10.3 11 6 9.5 10.3 8z" />
      <path d="M18 15.5 18.8 17.6 21 18.4 18.8 19.2 18 21.5 17.2 19.2 15 18.4 17.2 17.6z" />
    </>
  ),
  // Reporting — bar chart.
  reporting: (
    <>
      <path d="M4 20h16" />
      <path d="M7 20v-6" />
      <path d="M12 20V8" />
      <path d="M17 20v-9" />
    </>
  ),
  // Notifications — a bell (matches the header bell glyph).
  notify: (
    <>
      <path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9" />
      <path d="M13.73 21a2 2 0 0 1-3.46 0" />
    </>
  ),
  // Access — padlock.
  access: (
    <>
      <rect x="5" y="11" width="14" height="9" rx="2" />
      <path d="M8 11V8a4 4 0 0 1 8 0v3" />
    </>
  ),
  // Appearance (ui) — an eye (how it looks).
  ui: (
    <>
      <path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z" />
      <circle cx="12" cy="12" r="3" />
    </>
  ),
  // Fallback for any future/unknown group — sliders.
  _fallback: (
    <>
      <line x1="4" y1="8" x2="20" y2="8" />
      <line x1="4" y1="16" x2="20" y2="16" />
      <circle cx="9" cy="8" r="2" />
      <circle cx="15" cy="16" r="2" />
    </>
  ),
};

export function SectionIcon({ group, className }: { group: string; className?: string }) {
  return (
    <svg
      className={className}
      width="16"
      height="16"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      {SECTION_PATHS[group] ?? SECTION_PATHS._fallback}
    </svg>
  );
}
