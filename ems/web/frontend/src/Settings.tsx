import { TibberVehicle } from "./TibberVehicle";
import { BatteryOptions } from "./BatteryOptions";
import { type ReactNode, useEffect, useRef, useState } from "react";

import { HouseSettings } from "./HouseSettings";
import { InstallationStatus, ContractExample } from "./InstallationStatus";
import { SettingsTrip } from "./SettingsTrip";
import { AccountTokens } from "./AccountTokens";
import { SETTINGS_SETUP_LINK } from "./setupCopy";
import { SETUP_FOCUS_KEY, writeSessionFlag } from "./setupFlow";
import {
  ExportModelConfirmBanner,
  exportModelFromSettingsValues,
} from "./ExportModelConfirmBanner";
import { AdminAccess } from "./Admin";
import { RemoteSection } from "./RemoteSection";
import { locale, localized, tr } from "./i18n";
import { installationSections, installationText } from "./installationSections";
import { AutomationBoundsCard } from "./AutomationBounds";
import { SUPPLIER_CARD_KEYS, SupplierCard, exportFeeKey, exportFee, wireFee } from "./SupplierCard";
import { apiFetch, clearToken } from "./auth";
import {
  SETTINGS_SECTION_IDS,
  parseAppHash,
  resolveSettingsSection,
  serialiseAppHash,
} from "./settingsRoute";
import { type CarModel, type CarsResp } from "./ev";
import { HaWizard } from "./HaWizard.tsx";
import {
  draftNeedsControlConfirm,
  restartPendingStatusLabel,
  savedApplyStatusText,
} from "./controlArming";
import {
  CONTROL_ARM_CONFIRM_CANCEL,
  CONTROL_ARM_CONFIRM_LABEL,
  CONTROL_ARM_CONFIRM_TITLE,
  CONTROL_ARM_CONSEQUENCE,
  CONTROL_SECTION_HINT,
  DAILY_GRID_CHARGE_CAP,
  PAYBACK_FIELDS,
  RESTART_PENDING_LABEL,
  GO_LIVE_SAVE_REFUSED,
  MAX_BUY_PRICE_CAP,
  HOME_NIGHT_RESERVE,
  LIVE_WRITING_PANEL,
  learnedNightKwhFromAdvice,
  nightReserveComfortHours,
  nightReserveUiActive,
  humanize,
} from "./labels";
import { attachNumberInputWheel, resolveNumberBlur } from "./numberInput";
import { liveWritingConditions, type LiveWritingStatus } from "./topbarChips";
import { Icon, SectionIcon, type IconName } from "./icons";
import { VacationSettings } from "./VacationCard";
import { fuseLabel, loadTibberHome } from "./tibberHome";

/** Display labels for setting enum tokens that humanize() alone would mangle. */
const SETTING_OPTION_LABEL: Record<string, string> = {
  forecast_solar: "Forecast.Solar",
  solcast: "Solcast",
  rule_based: "Rule-based",
  ml: "ML (arrives in M6)",
  advisory: "Advisory (arrives in M6)",
  unset: "Not set yet — choose your fuse",
  "1x25": "1×25 A ≈ 5750 W",
  "1x35": "1×35 A ≈ 8050 W",
  "3x25": "3×25 A ≈ 17250 W",
  "3x35": "3×35 A ≈ 24150 W",
  custom: "Custom (watts)",
};

/** Preset fuse → watt ceiling (mirrors `GRID_FUSE_PRESET_W` in ems/settings.py). */
const GRID_FUSE_PRESET_W: Record<string, number> = {
  "1x25": 5750,
  "1x35": 8050,
  "3x25": 17250,
  "3x35": 24150,
};

export type SettingField = {
  key: string;
  label: string;
  type: "number" | "int" | "bool" | "enum" | "text" | "secret";
  default: number | boolean | string;
  group: string;
  help: string;
  min: number | null;
  max: number | null;
  options: string[] | null;
  step: number | null;
  unit: string;
  advanced: boolean;
  applies: "live" | "restart";
  slider?: boolean;
  /** Show only when every key matches the current edited value (e.g. Solcast creds). */
  visible_when?: Record<string, string> | null;
  /** Enum tokens shown greyed out and not selectable (e.g. planner.mode ml/advisory until M6). */
  disabled_options?: string[] | null;
};
type SettingsResp = { schema: SettingField[]; values: Record<string, number | boolean | string> };
type Values = Record<string, number | boolean | string>;
type PlanMetrics = {
  summary: string;
  savings_eur: number;
  charge_slots: number;
  discharge_slots: number;
};
type Impact = { current: PlanMetrics | null; proposed: PlanMetrics | null };
// Evidence-based advisory for `planner.solar_confidence` (GET /api/advisor/solar-confidence) —
// never applied automatically; rendered as a hint under that field, the user decides.
type SolarConfidenceAdvice = {
  recommended_pct: number;
  n_slots: number;
  median_ratio_pct: number;
  p25_ratio_pct: number;
  current_pct: number | null;
  delta_pct: number | null;
  // Production hardening: the p25 suggestion flips day-to-day when the forecast bias is noisy.
  // When the backend reports `stable === false` the hint HOLDS — it explains it's still settling
  // and offers no Apply, so the user isn't sent chasing a number that changes next week. Absent
  // (older payload) reads as "not explicitly unstable" and the Apply flow is unchanged.
  stable?: boolean;
  spread_pp?: number | null;
  window_days?: number;
};

/** B-67 / #74 + #335 — read-only night-reserve advice next to configured values (never writes). */
type ReserveAdvicePayload = {
  current_night_reserve_kwh: number;
  night_demand_kwh: number | null;
};

// I3 "Apply & restart": server-computed capability, surfaced on GET /api/auth/me (I2) alongside
// `restart_pending` — never inferred client-side. `available` = the process is supervised AND this
// caller is an interactive ADMIN session (an access token can never restart, even an admin one).
type RestartAvailability = { available: boolean; reason: string };
// Phase of an in-progress restart request, driving the banner's body:
//   idle        — nothing in flight (button, or the confirm panel, or a 409 busy message)
//   requesting  — POST /api/system/restart awaiting a response
//   restarting  — 202 received; polling /health/live for a changed boot_id before reload
//   timeout     — polling exceeded the ~60s budget; offer a manual reload
type RestartPhase = "idle" | "requesting" | "restarting" | "timeout";
// Poll cadence + overall budget for the post-restart /health/live boot_id check (spec §B.4: a
// timeout + "reload manually" fallback so a slow/failed restart never leaves a dead screen).
const RESTART_POLL_MS = 1500;
const RESTART_POLL_TIMEOUT_MS = 60000;
// Injectable so tests don't need to wait the full production budget: if
// `window.__EMS_RESTART_POLL__ = {intervalMs, timeoutMs}` is present (set by an e2e init script),
// its numeric fields override the defaults; otherwise the production values are used.
function restartPollConfig(): { intervalMs: number; timeoutMs: number } {
  const inj =
    typeof window !== "undefined"
      ? (window as unknown as {
          __EMS_RESTART_POLL__?: { intervalMs?: number; timeoutMs?: number };
        }).__EMS_RESTART_POLL__
      : undefined;
  return {
    intervalMs: typeof inj?.intervalMs === "number" ? inj.intervalMs : RESTART_POLL_MS,
    timeoutMs: typeof inj?.timeoutMs === "number" ? inj.timeoutMs : RESTART_POLL_TIMEOUT_MS,
  };
}

// Two-pane menu: sidebar sections grouped under intent headers. This order REPLACES the old flat
// GROUP_ORDER for navigation; any unknown/future group appends under "App" (see below). "overview"
// and "remote" are chrome-only sections (no schema fields): the live-writing checklist, and the
// phone app + relay (moved out of Access & security so people can find it).
const NAV_GROUPS: { id: string; sections: string[] }[] = [
  { id: "top", sections: ["overview", "house", "strategy", "prices"] },
  { id: "personal", sections: ["ev", "notify", "away"] },
  { id: "manage", sections: ["diagnostics", "connection", "meters", "battery", "site", "consumers", "planner", "control"] },
  { id: "app", sections: ["ai", "reporting", "remote", "access", "ui"] },
];
const NAV_HEADER = localized<Record<string, string>>({
  nl: { top: "Je installatie", personal: "Persoonlijk", manage: "Beheer", app: "App" },
  en: { top: "Your setup", personal: "Personal", manage: "Management", app: "App" },
});
const GROUP_TITLE = localized<Record<string, string>>({
  nl: {
    house: "Mijn huis", overview: "Installatiestatus", diagnostics: "Diagnose",
    strategy: "Batterijstrategie",
    connection: "Verbinding",
    meters: "Energiemeters (HomeWizard)",
    battery: "Thuisaccu",
    prices: "Energiecontract",
    consumers: "Apparaten",
    site: "Zon & locatie",
    control: "Bediening & veiligheid",
    planner: "Planner-economie",
    ai: "AI-uitleg & chat",
    remote: "Toegang op afstand",
    access: "Toegang & beveiliging",
    ui: "Weergave",
    reporting: "Inzichten & rapportage",
    notify: "Meldingen",
    ev: "Auto en laden",
    away: "Vakantie",
  },
  en: {
    house: "My home", overview: "Installation status", diagnostics: "Diagnostics",
    strategy: "Battery strategy",
    connection: "Connection",
    meters: "Energy meters (HomeWizard)",
    battery: "Home battery",
    prices: "Energy contract",
    consumers: "Appliances",
    site: "Solar & location",
    control: "Control & safety",
    planner: "Planner economics",
    ai: "AI explanations & chat",
    remote: "Remote access",
    access: "Access & security",
    ui: "Appearance",
    reporting: "Insights & reporting",
    notify: "Notifications",
    ev: "Car and charging",
    away: "Away",
  },
});
const GROUP_HINT = localized<Record<string, string>>({
  nl: {
    overview: "De laatste metingen van je batterij en meters.",
    diagnostics: "Controleer je batterij en de laatste meterstanden.",
    strategy: "Hoe de batterij wordt ingezet. De rest werkt prima op de standaardwaarden.",
    connection: "Lees je echte apparaten uit, of gebruik de ingebouwde simulator.",
    meters: "Je HomeWizard-meters en de netaansluiting van je huis.",
    battery: "Adres, capaciteit en reserves van de batterij.",
    prices: "Leverancier, kosten voor afname en vergoeding voor teruglevering.",
    consumers:
      "Koppel wasmachines en drogers uit Home Assistant (alleen lezen). URL en token vragen "
      + "Toepassen & herstarten; welke apparaten je kiest geldt zodra je opslaat.",
    site: "Locatie en panelen: hiermee wordt de zonnevoorspelling gemaakt.",
    control: CONTROL_SECTION_HINT,
    planner: "De rekensom achter handelen. Geldt zodra je opslaat; het volgende plan gebruikt het.",
    ai: "Optioneel, standaard uit. Zet aan voor uitleg in gewone taal en de chat. Er gaat een kleine, "
      + "geanonimiseerde samenvatting naar MiniMax; nooit je adres, historie of tokens.",
    remote: "Verbind de iPhone-app, thuis en onderweg.",
    away: "Ben je weg? Dan plant EMS alleen voor wat altijd aan staat.",
    access: "Optioneel. Stel een token in om opslaan en bediening af te schermen. Leeg = open op je "
      + "netwerk. Als je bent ingelogd, log je hier uit en beheer je API-tokens.",
    ui: "Hoe het dashboard eruitziet.",
    reporting: "CO₂-factoren en de gasprijs voor de tab Inzichten.",
    notify: "Kies welke tips en waarschuwingen EMS verstuurt. Stel pushmeldingen per iPhone in via "
      + "de EMS-app of gebruik ntfy. Via de bel zie je altijd je meldingen.",
    ev: "Optioneel, standaard uit. Een kaart op het dashboard met het goedkoopste moment om de auto "
      + "te laden. Alleen advies: EMS bedient de auto nooit. Schema en auto kies je in de tab Auto.",
  },
  en: {
    overview: "Latest readings from your battery and meters.",
    diagnostics: "Check your battery and the latest meter readings.",
    strategy: "How the battery is run. The rest is fine on defaults — tune only if you want to.",
    connection: "Read your real devices, or run the built-in simulator.",
    meters: "Your HomeWizard meters and home grid connection.",
    battery: "Battery address, capacity and reserves.",
    prices: "Supplier, import fees and feed-in payments.",
    consumers:
      "Link washers and dryers from Home Assistant (read-only). URL and token need Apply & restart; "
      + "which appliances you select apply as soon as you save.",
    site: "Location & array — these drive the solar forecast.",
    control: CONTROL_SECTION_HINT,
    planner: "Arbitrage maths — these apply as soon as you save; the next plan uses them (active now).",
    ai: "Optional. Off by default. Turn on to get natural-language explanations and the chat — a tiny, "
      + "redacted summary is sent to MiniMax; never your address, history or tokens.",
    remote: "Connect the iPhone app, at home and away.",
    away: "Going away? EMS then plans for what is always on only.",
    access: "Optional. Set a token to require it for saving/control. Blank = open on your LAN. "
      + "When signed in, log out and manage API tokens from this page.",
    ui: "How the dashboard looks.",
    reporting: "CO₂ accounting factors and the gas price used by the Insights tab.",
    notify: "Choose which tips and alerts EMS sends. Set up push notifications on each iPhone in "
      + "the EMS app or use ntfy. The bell always shows your notifications.",
    ev: "Optional. Off by default. Shows a dashboard card suggesting the cheapest window to plug "
      + "in the car — advisory only, the EMS never controls the car. Schedule & car choice live in "
      + "the Car tab.",
  },
});
const SHELL = localized({
  nl: {
    search: "Instellingen zoeken…",
    back: "← Alle instellingen",
    noMatch: (q: string) => `Geen instellingen gevonden voor “${q}”.`,
    accountTitle: "Account",
    accountHint:
      "Je bent ingelogd. Log uit om de sessie in deze browser te beëindigen. Access tokens "
      + "(widgets, scripts) maak en trek je apart in; die blijven werken.",
    logout: "Uitloggen",
  },
  en: {
    search: "Search settings…",
    back: "← All settings",
    noMatch: (q: string) => `No settings match “${q}”.`,
    accountTitle: "Account",
    accountHint:
      "Signed in. Log out to end this browser's session — machine/access tokens (widgets, "
      + "scripts) are minted and revoked separately and are unaffected.",
    logout: "Log out",
  },
});

/** Main fuse hint when Tibber knows the amperage (phases are not known, so offer both). */
const TIBBER_FUSE = localized({
  nl: {
    known: (amps: number) =>
      `Volgens Tibber heeft je huis een hoofdzekering van ${amps} A. Kies hieronder de juiste: `
      + "1× bij één fase, 3× bij drie fasen (zie de groepenkast). Daarna opslaan.",
    pick: (label: string) => `Kies ${label}`,
  },
  en: {
    known: (amps: number) =>
      `According to Tibber your home has a ${amps} A main fuse. Pick the right one below: `
      + "1× for single phase, 3× for three phases (check the fuse box). Then save.",
    pick: (label: string) => `Pick ${label}`,
  },
});

/** Identity-auth Access blurb — shared by the section hint and settings search chrome matching. */
const ACCESS_IDENTITY = localized({
  nl: {
    hint: "Beheer wie kan inloggen, log uit in deze browser en maak access tokens voor widgets en "
      + "scripts. Elk verzoek vraagt al een ingelogde gebruiker of een access token.",
  },
  en: {
    hint: "Manage who can sign in, log out of this browser, and mint access tokens "
      + "for widgets and scripts. Every request already requires a signed-in "
      + "user or an access token.",
  },
});

/**
 * Extra Access chrome searchable when signed in (Account / API tokens live there; legacy
 * web.auth_token fields are hidden under identity auth so field search alone would drop the
 * section for every query). Keep these short and intentional — do not pin Access for unrelated
 * searches like "efficiency".
 */
const ACCESS_SIGNED_IN_SEARCH_TERMS = [
  "account",
  "log out",
  "logout",
  "api token",
  "api tokens",
] as const;

/** Remote access has no schema fields; these keep it findable in the settings search. */
const REMOTE_SEARCH_TERMS = [
  "remote", "remote access", "op afstand", "relay", "iphone", "app", "telefoon", "phone",
  "koppelen", "pair", "qr",
] as const;

// Fields moved OUT of Settings into the Car tab: the weekly schedule, the car picker, and the
// battery capacity the picker autofills (feat/ux-batch-3); plus, since feat/car-charge-modes, the
// "while the car charges" battery-mode master switch, mode picker and discharge wattage — now their
// own dedicated radio-card section there (see Car.tsx), immediate-save rather than the sticky
// save-bar draft flow the rest of Settings uses. Settings still loads their VALUES (the AC hint
// below reads the chosen car), it just doesn't render them as editable fields here.
const CAR_TAB_KEYS = new Set([
  "ev.schedule", "ev.car_id", "ev.battery_kwh",
  "control.hold_battery_when_car_charging", "control.car_charging_battery_mode",
  "control.car_discharge_w",
]);

// Legacy shared-token knobs, DEPRECATED once identity auth (users/roles) is active: require_auth is
// implicitly always-on and the shared token is migrated into an access token at onboarding (design
// §8). They stay in the backend schema for compat, but the UI hides them from the "access" section
// so they aren't mistaken for live controls. They are filtered at RENDER (not out of `schema`), so
// the "access" section itself stays in the nav (Account logout, API tokens, and admin Users/
// Invites all live in that section's content pane — not above the Settings menu).
const LEGACY_SHARED_TOKEN_KEYS = new Set(["web.auth_token", "web.require_auth"]);

// #296: show effective connections and location here, but keep editing in guided setup.
export const COMMISSIONING_KEYS = new Set([
  "battery.indevolt_ip", "battery.indevolt_ips_extra", "battery.indevolt_port",
  "meters.p1_ip", "meters.solar_ip", "meters.car_ip",
  "site.lat", "site.lon",
]);

type ConnectionRow = [label: string, value: string | undefined, icon?: IconName];

function connectionRows(group: string, values: Values): ConnectionRow[] {
  function address(key: string) {
    return values[key]?.toString().trim();
  }
  function degrees(key: string) {
    const n = values[key];
    return typeof n === "number"
      ? n.toLocaleString(locale(), { maximumFractionDigits: 8 }) + "°"
      : undefined;
  }
  switch (group) {
    case "meters":
      return [
        [tr("Netmeter (P1)", "Grid meter (P1)"), address("meters.p1_ip"), "grid"],
        [tr("Zonnemeter", "Solar meter"), address("meters.solar_ip"), "solar"],
        [tr("Laadpaalmeter", "EV meter"), address("meters.car_ip"), "car"],
      ];
    case "battery": {
      const extra = address("battery.indevolt_ips_extra")?.split(",").map(ip => ip.trim()).filter(Boolean) ?? [];
      return [
        [tr("Hoofdbatterij", "Main tower"), address("battery.indevolt_ip"), "battery-tower"],
        ...extra.map((ip, i): ConnectionRow => [tr("Batterij", "Tower") + " " + (i + 2), ip, "battery-tower"]),
        [tr("API-poort", "API port"), address("battery.indevolt_port"), "grid"],
      ];
    }
    case "site":
      return [
        [tr("Breedtegraad", "Latitude"), degrees("site.lat")],
        [tr("Lengtegraad", "Longitude"), degrees("site.lon")],
      ];
    default:
      return [];
  }
}

function SetupSummary({ group, values, schema, onOpenSetup }: {
  group: "battery" | "meters" | "site";
  values: Values;
  schema: SettingField[];
  onOpenSetup?: () => void;
}) {
  // Effective values include schema defaults. A matching pair need not be a saved pin.
  const matchesDefaults = group === "site" && ["site.lat", "site.lon"].every(key =>
    typeof values[key] === "number" && values[key] === schema.find(f => f.key === key)?.default
  );
  const rows = connectionRows(group, values);
  return (
    <section className="settings-connections" data-testid="settings-setup-link">
      <div className="connection-heading">
        <h3 className="settings-group-title">{SETTINGS_SETUP_LINK[group]}</h3>
        {onOpenSetup && (
          <button type="button" data-testid="settings-rerun-setup"
            onClick={() => {
              writeSessionFlag(SETUP_FOCUS_KEY, true);
              onOpenSetup();
            }}>
            <Icon name="settings" />
            {SETTINGS_SETUP_LINK.button}
          </button>
        )}
      </div>
      <dl className={rows.length % 3 ? "connection-pairs" : undefined}>
        {rows.map(([label, value, icon]) => (
          <div key={label}>
            <dt>{icon && <Icon name={icon} />}{label}</dt>
            <dd>{value || <span>{value === undefined
              ? tr("Niet beschikbaar", "Unavailable") : tr("Niet ingesteld", "Not configured")}</span>}</dd>
          </div>
        ))}
      </dl>
      {group === "site" && <p className="settings-group-hint">{SETTINGS_SETUP_LINK.locationHint}</p>}
      {matchesDefaults && <p className="settings-group-hint">{SETTINGS_SETUP_LINK.defaultHint}</p>}
    </section>
  );
}

// First sentence of the help (always shown) + the remainder (behind a "More" disclosure). Splits
// on the FIRST sentence-ending punctuation that is followed by whitespace, so mid-word dots
// (developer.tibber.com, MiniMax-M2.7) never split the text.
function splitHelp(help: string): { first: string; rest: string } {
  const m = help.match(/^([\s\S]*?[.!?])(\s+)([\s\S]+)$/);
  if (!m) return { first: help.trim(), rest: "" };
  return { first: m[1].trim(), rest: m[3].trim() };
}

function FieldHelp({ help }: { help: string }) {
  const { first, rest } = splitHelp(help);
  const [open, setOpen] = useState(false);
  if (!rest) return <p className="field-help">{first}</p>;
  return (
    <p className="field-help">
      {first}
      {open ? ` ${rest}` : ""}{" "}
      <button
        type="button"
        className="help-more"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        {open ? tr("Minder", "Less") : tr("Meer", "More")}
      </button>
    </p>
  );
}

function NumberInput({
  field,
  value,
  disabled,
  onChange,
}: {
  field: SettingField;
  value: number;
  disabled: boolean;
  onChange: (v: number) => void;
}) {
  // Hold the raw text locally so the user can transiently clear/retype without it snapping to 0.
  const [raw, setRaw] = useState(String(value));
  const inputRef = useRef<HTMLInputElement>(null);
  useEffect(() => {
    setRaw(String(value));
  }, [value]);
  useEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    return attachNumberInputWheel(el);
  }, []);
  // A drag slider (opt-in via field.slider, needs a min+max) — easier to dial than typing, with a
  // live numeric read-out beside it since a range input shows no value of its own.
  if (field.slider && field.min != null && field.max != null) {
    return (
      <div className="slider-row">
        <input
          id={`set-${field.key}`}
          type="range"
          className="slider"
          value={value}
          disabled={disabled}
          min={field.min}
          max={field.max}
          step={field.step ?? 1}
          onChange={(e) => onChange(Number(e.target.value))}
        />
        <output className="slider-value" htmlFor={`set-${field.key}`}>
          {value}
          {field.unit ? ` ${field.unit}` : ""}
        </output>
      </div>
    );
  }
  const unitId = field.unit ? `unit-${field.key}` : undefined;
  return (
    <span className="number-with-unit">
      <input
        ref={inputRef}
        id={`set-${field.key}`}
        type="number"
        value={raw}
        disabled={disabled}
        min={field.min ?? undefined}
        max={field.max ?? undefined}
        step={field.step ?? (field.type === "int" ? 1 : "any")}
        aria-describedby={unitId}
        onChange={(e) => setRaw(e.target.value)}
        onBlur={(e) => {
          // Empty keeps the draft. Out of range stays typed so Save still hits the field error.
          const result = resolveNumberBlur(e.target.value, {
            min: field.min,
            max: field.max,
            integer: field.type === "int",
          });
          if (result.action === "restore") {
            setRaw(String(value));
            return;
          }
          setRaw(String(result.value));
          if (result.value !== value) onChange(result.value);
        }}
      />
      {field.unit && (
        <span className="number-unit-suffix" id={unitId} data-testid={`unit-${field.key}`}>{field.unit}</span>
      )}
    </span>
  );
}

function Field({
  field,
  value,
  error,
  disabled,
  secretSet,
  restartPending,
  onChange,
}: {
  field: SettingField;
  value: number | boolean | string;
  error?: string;
  disabled: boolean;
  secretSet?: boolean;
  restartPending?: boolean;
  onChange: (v: number | boolean | string) => void;
}) {
  const id = `set-${field.key}`;
  // Number boxes show the unit inside the field (#366). Sliders keep the label unit.
  const unitInField =
    Boolean(field.unit) && !field.slider && (field.type === "number" || field.type === "int");
  const copy = installationText(field);
  const restartLabel = restartPendingStatusLabel(Boolean(restartPending));
  const installation = ["battery", "site", "notify"].includes(field.group);
  const labelText =
    field.key === "planner.max_daily_grid_charge_kwh"
      ? DAILY_GRID_CHARGE_CAP.label
      : field.key === "planner.max_buy_eur_per_kwh"
        ? MAX_BUY_PRICE_CAP.label
        : field.key in PAYBACK_FIELDS
          ? PAYBACK_FIELDS[field.key as keyof typeof PAYBACK_FIELDS].label
          : copy.label;
  const helpText =
    field.key === "planner.max_daily_grid_charge_kwh"
      ? DAILY_GRID_CHARGE_CAP.help
      : field.key === "planner.max_buy_eur_per_kwh"
        ? MAX_BUY_PRICE_CAP.help
        : field.key in PAYBACK_FIELDS
          ? PAYBACK_FIELDS[field.key as keyof typeof PAYBACK_FIELDS].help
          : copy.help;
  const label = (
    <label htmlFor={id} className="field-label">
      {labelText}
      {field.unit && !unitInField && <span className="field-unit"> ({field.unit})</span>}
      {field.applies === "restart" ? (
        <span
          className={`field-badge field-badge-restart${restartPending ? " field-badge-pending" : ""}`}
          data-testid={`apply-${field.key}`}
          title={
            restartPending
              ? tr("Opgeslagen. De oude waarde blijft actief tot de herstart.", "Saved, but still running the old value until Apply & restart")
              : tr("Deze waarde wordt actief na toepassen en herstarten.", "Takes effect after Apply & restart — saved ≠ live yet")
          }
        >
          {installation ? (restartPending ? tr(RESTART_PENDING_LABEL, "Pending restart") : tr("Na herstart", restartLabel)) : restartLabel}
        </span>
      ) : (
        <span
          className="field-badge field-badge-live"
          data-testid={`apply-${field.key}`}
          title={tr("Direct actief zodra je opslaat.", "Takes effect as soon as you save — no restart")}
        >
          {tr("Direct na opslaan", "On save")}
        </span>
      )}
    </label>
  );
  // Booleans render as a proper toggle switch, laid out as a row (label left, switch right). It's
  // still an <input type=checkbox> under the hood (role=switch), so it stays keyboard-togglable.
  if (field.type === "bool") {
    return (
      <div className={`field field-bool${error ? " field-error" : ""}`} data-testid={`field-${field.key}`}>
        <div className="field-bool-row">
          {label}
          <input
            id={id}
            className="switch-input"
            type="checkbox"
            role="switch"
            checked={Boolean(value)}
            disabled={disabled}
            onChange={(e) => onChange(e.target.checked)}
          />
        </div>
        {helpText && <FieldHelp help={helpText} />}
        {error && <p className="field-err" data-testid={`err-${field.key}`}>{error}</p>}
      </div>
    );
  }
  let control;
  if (field.type === "enum") {
    const blocked = new Set(field.disabled_options ?? []);
    control = (
      <select id={id} value={String(value)} disabled={disabled}
        onChange={(e) => onChange(e.target.value)}>
        {(field.options ?? []).map((o) => (
          // Humanise the raw token for display; the submitted VALUE stays the token.
          // Disabled options stay visible (greyed) so future modes are discoverable.
          <option key={o} value={o} disabled={blocked.has(o)}>
            {field.key === "ev.soc_source"
              ? (o === "manual" ? tr("Zelf invullen", "Manual") : o === "tibber" ? "Tibber" : "Home Assistant")
              : SETTING_OPTION_LABEL[o] ?? humanize(o)}
          </option>
        ))}
      </select>
    );
  } else if (field.type === "text" || field.type === "secret") {
    control = (
      <input
        id={id}
        type={field.type === "secret" ? "password" : "text"}
        value={String(value)}
        disabled={disabled}
        placeholder={field.type === "secret" && secretSet
          ? tr("•••• leeg laten om te behouden", "•••• set (leave blank to keep)") : ""}
        autoComplete={field.type === "secret" ? "new-password" : "off"}
        onChange={(e) => onChange(e.target.value)}
      />
    );
  } else {
    control = (
      <NumberInput field={field} value={Number(value)} disabled={disabled} onChange={onChange} />
    );
  }
  return (
    <div className={`field${error ? " field-error" : ""}`} data-testid={`field-${field.key}`}>
      {label}
      {control}
      {helpText && <FieldHelp help={helpText} />}
      {error && (
        <p className="field-err" data-testid={`err-${field.key}`}>{error}</p>
      )}
    </div>
  );
}

// Rendered under `planner.solar_confidence` only, when 14 days of forecast-vs-actual evidence
// support a recommendation. The sentence itself never touches the field's value (B-60): adopting
// the suggestion is an explicit "Apply" tap that calls the SAME set() the field's own control
// uses — it makes the section dirty and raises the existing sticky save bar, so Save is the one
// confirm and Discard cancels it, exactly like any other settings edit (audit-logged server-side,
// reversible, never automatic).
/** #335 — learned vs configured night reserve + comfort-hours example (advice-only). */
export function NightReserveSettingsHint({
  nightReserveKwh,
  overnightLoadKwh,
  learnedKwh,
}: {
  nightReserveKwh: number;
  overnightLoadKwh: number;
  learnedKwh: number | null;
}) {
  const hours = nightReserveComfortHours(nightReserveKwh, overnightLoadKwh);
  return (
    <div className="night-reserve-hints" data-testid="night-reserve-hints">
      <p className="advisor-hint" data-testid="night-reserve-learned">
        {learnedKwh != null
          ? `${HOME_NIGHT_RESERVE.learnedTonight(learnedKwh)} · ${HOME_NIGHT_RESERVE.configuredAside(nightReserveKwh)}`
          : HOME_NIGHT_RESERVE.learnedUnavailable}
      </p>
      {hours != null && (
        <p className="advisor-hint" data-testid="night-reserve-example">
          {HOME_NIGHT_RESERVE.exampleHours(nightReserveKwh, hours)}
        </p>
      )}
    </div>
  );
}

/** EMS-42 — winter path does not size from night_reserve_kwh. */
export function NightReserveWinterInactiveHint() {
  return (
    <p
      className="advisor-hint"
      role="status"
      data-testid="night-reserve-winter-inactive"
    >
      {HOME_NIGHT_RESERVE.winterInactiveExplainer}
    </p>
  );
}

function SolarConfidenceHint({
  advice,
  currentPct,
  applied,
  disabled,
  onApply,
}: {
  advice: SolarConfidenceAdvice;
  currentPct: number;
  applied: boolean;
  disabled: boolean;
  onApply: (pct: number) => void;
}) {
  if (advice.stable === false) {
    // Still moving day-to-day — hold and explain, no Apply (matches the weekly digest gate).
    const spread =
      typeof advice.spread_pp === "number"
        ? `spread ${Math.round(advice.spread_pp)}pp over ${advice.window_days ?? 7} days`
        : "not enough daily history yet";
    return (
      <p className="advisor-hint" data-testid="advisor-solar-confidence">
        Based on {advice.n_slots} matched daytime slots over the last 14 days, the suggestion is
        still settling ({spread}) — holding until it settles rather than nudging you toward a number
        that keeps moving. You never need to act on this.
      </p>
    );
  }
  const matches = Math.abs(currentPct - advice.recommended_pct) < 0.01;
  return (
    <>
      <p className="advisor-hint" data-testid="advisor-solar-confidence">
        Based on {advice.n_slots} matched daytime slots over the last 14 days, forecasts delivered{" "}
        <strong>{advice.median_ratio_pct}%</strong> (typical) / <strong>{advice.p25_ratio_pct}%</strong>{" "}
        (disappointing quarter). Suggestion: <strong>{advice.recommended_pct}%</strong>. You decide —
        this is never applied automatically.
      </p>
      <div className="advisor-hint-action">
        {applied ? (
          <span className="advisor-hint-applied" data-testid="advisor-solar-confidence-applied">
            applied — save to confirm
          </span>
        ) : matches ? (
          <span className="advisor-hint-match" data-testid="advisor-solar-confidence-match">
            <Icon name="check" className="status-mark" /> matches your setting
          </span>
        ) : (
          <button
            type="button"
            className="advisor-hint-apply"
            data-testid="advisor-solar-confidence-apply"
            aria-label={`Apply suggested solar confidence ${advice.recommended_pct} percent`}
            disabled={disabled}
            onClick={() => onApply(advice.recommended_pct)}
          >
            Apply {advice.recommended_pct}%
          </button>
        )}
      </div>
    </>
  );
}

/** #314 — read-only checklist. Links only change which section is open; they never POST. */
function LiveWritingPanel({
  values,
  status,
  onOpen,
}: {
  values: Record<string, unknown>;
  status: LiveWritingStatus | null;
  onOpen: (section: string, highlight: string | null) => void;
}) {
  const rows = liveWritingConditions(values, status);
  return (
    <section
      className="settings-access-bar"
      data-testid="live-writing-panel"
      aria-label={LIVE_WRITING_PANEL.title}
    >
      <h2 className="settings-group-title">{LIVE_WRITING_PANEL.title}</h2>
      <p className="settings-group-hint">{LIVE_WRITING_PANEL.intro}</p>
      <ul className="admin-list">
        {rows.map((row) => (
          <li
            key={row.id}
            className="admin-row"
            data-testid={`live-writing-row-${row.id}`}
            data-ok={row.ok ? "yes" : "no"}
          >
            <span className="admin-row-main">
              <Icon name={row.ok ? "check" : "cross"} className="status-mark" />
              <span className="sr-only">{row.ok ? LIVE_WRITING_PANEL.met : LIVE_WRITING_PANEL.unmet}</span>
              <span className="admin-row-name">{row.label}</span>
              <span>{row.detail}</span>
            </span>
            <button
              type="button"
              className="btn-ghost"
              data-testid={`live-writing-link-${row.id}`}
              aria-label={`${LIVE_WRITING_PANEL.openSection}: ${row.label}`}
              onClick={() => onOpen(row.section, row.highlight)}
            >
              {LIVE_WRITING_PANEL.openSection}
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}

export function Settings({
  strategy,
  onSaved,
  initialSection,
  canOperate = true,
  isAdmin = false,
  identityAuth = false,
  onOpenSetup,
  revision = 0,
}: {
  strategy?: ReactNode;
  // Bumped by App after the strategy card above saves: re-read the settings in place. A remount
  // (the old `key`) showed "Loading settings…" and took the card with it, so keyboard focus fell
  // to <body> and the next arrow key in the card went nowhere.
  revision?: number;
  onSaved?: (values: Values) => void;
  // #295: "Run setup again" — opens the guided setup on its first step that is not green.
  onOpenSetup?: () => void;
  // Deep-link: open this section (#manage/settings/<id>, e.g. System's solar action → "planner",
  // or Car's "Manage → Settings → Car" → "ev"). Kept in sync with the hash, including back/forward.
  initialSection?: string;
  // Reader read-only mode (auth slice 2 web): every field renders disabled and the save bar never
  // appears — mirrors the API's 403 on writes rather than inventing a new client-side rule.
  // Defaults true so every other caller (and every existing test) is unaffected.
  canOperate?: boolean;
  // Admin-only "Users" + "Invites" panel (design §7 Access & security). Defaults false.
  isAdmin?: boolean;
  // When identity auth (users/roles) is active, the legacy shared-token knobs (`web.auth_token`,
  // `web.require_auth`) are DEAD — require_auth is implicitly always-on and the shared token is
  // migrated away (design §8, deprecated). Hide them from the "access" section so they aren't
  // mistaken for live controls; the backend schema keeps them for compat. Defaults false (legacy
  // shared-token deployments and existing tests still show them).
  identityAuth?: boolean;
} = {}) {
  const [schema, setSchema] = useState<SettingField[] | null>(null);
  const [liveStatus, setLiveStatus] = useState<LiveWritingStatus | null>(null);
  const [values, setValues] = useState<Values>({});
  const [houseDirty,setHouseDirty] = useState(false);
  const [edited, setEdited] = useState<Values>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [status, setStatus] = useState<"idle" | "saving" | "saved" | "error">("idle");
  // #246: bump after a successful save so the read-only bounds card refetches.
  const [boundsRefreshKey, setBoundsRefreshKey] = useState(0);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [auth, setAuth] = useState<{ required: boolean; authenticated: boolean } | null>(null);
  const [impact, setImpact] = useState<Impact | null>(null);
  const [solarAdvice, setSolarAdvice] = useState<SolarConfidenceAdvice | null>(null);
  const [reserveAdvice, setReserveAdvice] = useState<ReserveAdvicePayload | null>(null);
  const [tibberFuse, setTibberFuse] = useState<{ amps: number; options: string[] } | null>(null);
  /** Resolved season from /api/strategy — winter disables night-reserve control (EMS-42). */
  const [strategyActive, setStrategyActive] = useState<string | null>(null);
  // True right after the solar-confidence hint's "Apply" is tapped, until: the field is edited
  // manually again, the pending edit is discarded, or it's saved (B-60) — see SolarConfidenceHint.
  const [solarAdviceApplied, setSolarAdviceApplied] = useState(false);
  const [cars, setCars] = useState<CarModel[] | null>(null);
  // --- Two-pane shell navigation state ---
  // Seed from the hash-driven prop so a reload paints the bookmarked section (mobile included).
  const [activeSection, setActiveSection] = useState<string | null>(() =>
    initialSection
      ? (resolveSettingsSection(initialSection, SETTINGS_SECTION_IDS) ?? initialSection)
      : null,
  );
  // Tracks which hash section has been applied. Compared during render (below, once mobileList
  // exists) so browser-back updates the open section in the same pass as the prop.
  const [appliedSection, setAppliedSection] = useState(initialSection);
  const [search, setSearch] = useState("");
  // Which sections have their in-place "Advanced" disclosure expanded (collapsed by default).
  const [advancedOpen, setAdvancedOpen] = useState<Set<string>>(new Set());
  // Field flashed after a search-driven jump (brief highlight + scroll-into-view).
  const [highlightKey, setHighlightKey] = useState<string | null>(null);
  // Sections / keys whose saved changes need a restart to take effect (client-side, this session).
  const [restartPending, setRestartPending] = useState<Set<string>>(new Set());
  const [restartPendingKeys, setRestartPendingKeys] = useState<Set<string>>(new Set());
  const [lastSaveRestart, setLastSaveRestart] = useState(false);
  // #364: extra confirm before a draft that arms live control is posted.
  const [armConfirming, setArmConfirming] = useState(false);
  // Mobile drill-in (≤700px): start on the section list, then drill into one section.
  // A hash with a section opens that section; bare #manage stays on the list.
  const [mobileList, setMobileList] = useState(() => !initialSection);
  if (initialSection !== appliedSection) {
    setAppliedSection(initialSection);
    if (!initialSection) {
      setMobileList(true);
      setActiveSection(null);
    } else {
      setActiveSection(
        resolveSettingsSection(initialSection, SETTINGS_SECTION_IDS) ?? initialSection,
      );
      setMobileList(false);
    }
  }

  // --- I3 "Apply & restart" (spec §B.4) ---
  // Server-computed capability + pending flag (GET /api/auth/me — I2). Independent of the
  // client-tracked `restartPending`/`lastSaveRestart` above (this-session UI hints): these mirror
  // the SERVER's boot-fingerprint comparison, so a restart still marked pending from an earlier
  // session (page reload, different browser) surfaces correctly on load, not only right after a
  // save in this tab.
  const [restartAvailable, setRestartAvailable] = useState<RestartAvailability | null>(null);
  const [restartPendingLive, setRestartPendingLive] = useState(false);
  const [restartConfirming, setRestartConfirming] = useState(false);
  const [restartPhase, setRestartPhase] = useState<RestartPhase>("idle");
  // 409-busy (or any other failed-request) message — the button/banner stays, per spec.
  const [restartBusyMsg, setRestartBusyMsg] = useState<string | null>(null);
  // Guards the /health/live poll's setState calls against firing after unmount (the poll is a
  // plain async loop, not itself inside an effect, so it needs its own liveness flag).
  const restartAliveRef = useRef(true);
  // True after this view pushed #manage/settings/<id>. The mobile "All settings" button pops that
  // entry (browser-back). A section opened from a copied URL did not push, so the button writes
  // #manage instead of leaving the app.
  const sectionPushedRef = useRef(false);
  useEffect(() => {
    // Reset to true on setup (not just false on cleanup): under React.StrictMode dev runs
    // setup→cleanup→setup, so without this the ref would stay false after the first cleanup and
    // pollForRestart would skip its timeout/manual-reload branch, stranding the UI on "Restarting…".
    restartAliveRef.current = true;
    return () => {
      restartAliveRef.current = false;
    };
  }, []);

  async function refreshRestartCapability() {
    try {
      const r = await apiFetch("/api/auth/me");
      if (!r.ok) return; // fail toward hiding the control, never toward a stale/wrong capability
      const b = await r.json();
      if (b.restart_available) setRestartAvailable(b.restart_available);
      if (typeof b.restart_pending === "boolean") setRestartPendingLive(b.restart_pending);
    } catch {
      /* best-effort — leave the last-known capability (matches AccountTokens' fail-quiet style) */
    }
  }

  useEffect(() => {
    refreshRestartCapability();
  }, []);

  // Poll /health/live until it answers with a DIFFERENT boot_id than the one the 202 carried —
  // proof the NEW process is up (a plain "alive" could still be the old one mid-shutdown) — then
  // reload. Bounded by RESTART_POLL_TIMEOUT_MS so a stalled/failed restart never leaves a dead
  // "Restarting…" screen; falls back to a manual-reload prompt instead.
  async function pollForRestart(initialBootId: string) {
    const { intervalMs, timeoutMs } = restartPollConfig();
    const start = Date.now();
    while (Date.now() - start < timeoutMs) {
      await new Promise((resolve) => setTimeout(resolve, intervalMs));
      try {
        const r = await fetch("/health/live");
        if (r.ok) {
          const b = await r.json();
          if (typeof b.boot_id === "string" && b.boot_id !== initialBootId) {
            window.location.reload();
            return;
          }
        }
      } catch {
        /* the process is mid-restart (connection refused) — keep polling, it'll come back */
      }
    }
    if (restartAliveRef.current) setRestartPhase("timeout");
  }

  async function requestRestart() {
    setRestartPhase("requesting");
    setRestartBusyMsg(null);
    try {
      const r = await apiFetch("/api/system/restart", { method: "POST" });
      const b = await r.json().catch(() => ({}));
      if (r.status === 202 && typeof b.boot_id === "string") {
        setRestartConfirming(false);
        setRestartPhase("restarting");
        pollForRestart(b.boot_id);
        return;
      }
      if (r.status === 409) {
        setRestartConfirming(false);
        setRestartPhase("idle");
        // Discriminate on an EXPLICIT reason, not the mere PRESENCE of one. Every BUSY 409 carries
        // a reason (single-flight `in_progress`, or an idle-and-safe `outstanding_write` /
        // `last_command_unconfirmed` / `last_action_not_auto` / `draining`) and must keep the
        // button + show the retry toast. ONLY an explicit `not_supervised` falls back to the
        // manual-restart hint (a race — the button is normally hidden when unsupervised).
        if (b.reason === "not_supervised") {
          setRestartAvailable({ available: false, reason: "not_supervised" });
        } else {
          // Busy (controller mid-operation / a restart already in flight) — friendly retry copy,
          // button stays for another try.
          setRestartBusyMsg("The system is mid-adjustment — try again in a few seconds.");
        }
        return;
      }
      throw new Error(b.detail ?? `HTTP ${r.status}`);
    } catch (e) {
      setRestartConfirming(false);
      setRestartPhase("idle");
      setRestartBusyMsg(e instanceof Error ? e.message : String(e));
    }
  }

  // Keys never rendered as editable fields: the car-tab knobs (owned by Car.tsx) always, plus the
  // deprecated legacy shared-token knobs when identity auth is active (design §8).
  const hiddenFieldKeys = identityAuth
    ? new Set([...CAR_TAB_KEYS, ...LEGACY_SHARED_TOKEN_KEYS, ...COMMISSIONING_KEYS])
    : new Set([...CAR_TAB_KEYS, ...COMMISSIONING_KEYS]);

  function isFieldVisible(f: SettingField): boolean {
    if (hiddenFieldKeys.has(f.key) || SUPPLIER_CARD_KEYS.has(f.key)) return false;
    const rules = f.visible_when;
    if (!rules) return true;
    return Object.entries(rules).every(([k, need]) => edited[k] === need);
  }

  async function refreshAuth() {
    try {
      const r = await apiFetch("/api/auth");
      if (r.ok) setAuth(await r.json());
    } catch {
      /* leave auth as-is */
    }
  }

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const r = await apiFetch("/api/settings");
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        const b: SettingsResp = await r.json();
        if (!alive) return;
        setSchema(b.schema);
        setValues(b.values);
        setEdited(b.values);
      } catch (e) {
        if (alive) setLoadError(String(e));
      }
    })();
    refreshAuth();
    return () => {
      alive = false;
    };
  }, []);

  // Follow the hash (reload, deep link, browser back/forward). Does not write the hash — a click
  // already pushed it, and writing here would replace that history entry.
  useEffect(() => {
    if (!initialSection) {
      sectionPushedRef.current = false;
      setMobileList(true);
      setActiveSection(null);
      return;
    }
    const resolved = resolveSettingsSection(initialSection, SETTINGS_SECTION_IDS) ?? initialSection;
    setActiveSection(resolved);
    setMobileList(false);
  }, [initialSection]);

  // Best-effort advisory fetch — hide the hint entirely on error or when there's not yet enough
  // evidence (null), never surface it as a load error.
  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const r = await apiFetch("/api/advisor/solar-confidence");
        if (!r.ok) return;
        const b: { advice: SolarConfidenceAdvice | null } = await r.json();
        if (alive) setSolarAdvice(b.advice ?? null);
      } catch {
        /* best-effort — leave the hint hidden */
      }
    })();
    return () => {
      alive = false;
    };
  }, []);

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const r = await apiFetch("/api/advisor/reserve");
        if (!r.ok) return;
        const b: { advice?: ReserveAdvicePayload | null } = await r.json();
        const a = b.advice;
        if (
          !alive ||
          !a ||
          typeof a.current_night_reserve_kwh !== "number"
        ) {
          return;
        }
        setReserveAdvice(a);
      } catch {
        /* best-effort — hints stay hidden */
      }
    })();
    return () => {
      alive = false;
    };
  }, []);

  useEffect(() => {
    let alive = true;
    void loadTibberHome().then((home) => {
      if (!alive || !home?.main_fuse_a || home.fuse_suggestions.length === 0) return;
      setTibberFuse({ amps: home.main_fuse_a, options: home.fuse_suggestions });
    });
    return () => {
      alive = false;
    };
  }, []);

  const firstRevision = useRef(revision);
  useEffect(() => {
    if (revision === firstRevision.current) return;
    let alive = true;
    (async () => {
      try {
        const r = await apiFetch("/api/settings");
        if (!r.ok) return;
        const b: SettingsResp = await r.json();
        if (!alive) return;
        // Same values a remount would load (unsaved edits are dropped, as before).
        setSchema(b.schema);
        setValues(b.values);
        setEdited(b.values);
      } catch {
        /* keep what is shown; the next save or visit reads again */
      }
    })();
    refreshStrategyActive();
    return () => {
      alive = false;
    };
  }, [revision]); // eslint-disable-line react-hooks/exhaustive-deps

  async function refreshStrategyActive() {
    try {
      const r = await apiFetch("/api/strategy");
      if (!r.ok) return;
      const b: { active?: string } = await r.json();
      if (typeof b.active === "string") setStrategyActive(b.active);
    } catch {
      /* best-effort — treat as non-winter until known */
    }
  }

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const r = await apiFetch("/api/strategy");
        if (!r.ok) return;
        const b: { active?: string } = await r.json();
        if (alive && typeof b.active === "string") setStrategyActive(b.active);
      } catch {
        /* best-effort — treat as non-winter until known */
      }
    })();
    return () => {
      alive = false;
    };
  }, []);

  function set(key: string, v: number | boolean | string) {
    setEdited((prev) => ({ ...prev, [key]: v }));
    setStatus("idle");
  }

  // The car database is static (ems/cars.py) — fetched once, lazily, the first time the Car
  // section is opened (not on every Settings load, since most homes never open it).
  useEffect(() => {
    if (activeSection !== "ev" || cars !== null) return;
    let alive = true;
    (async () => {
      try {
        const r = await apiFetch("/api/cars");
        if (!r.ok) return;
        const b: CarsResp = await r.json();
        if (alive) setCars(b.cars);
      } catch {
        /* best-effort — the picker degrades to "Custom" only */
      }
    })();
    return () => {
      alive = false;
    };
  }, [activeSection, cars]);
  const selectedCar = (cars ?? []).find((c) => c.id === String(edited["ev.car_id"] ?? "")) ?? null;

  // Only send schema keys whose value actually changed (skip the "<key>.__set" secret flags).
  const schemaKeys = new Set((schema ?? []).map((f) => f.key));
  const changed: Values = {};
  for (const k of Object.keys(edited)) {
    if (schemaKeys.has(k) && edited[k] !== values[k]) changed[k] = edited[k];
  }
  const changeCount = Object.keys(changed).length;
  const dirty = changeCount > 0;
  // Did any changed field require a restart to take effect?
  const restartChanged = (schema ?? []).some(
    (f) => f.applies === "restart" && f.key in changed,
  );
  const armsLive = draftNeedsControlConfirm(values, edited);
  const showArmConfirm = armsLive && armConfirming;
  useEffect(() => {
    if (!armsLive) setArmConfirming(false);
  }, [armsLive]);

  // Live "impact on the algorithm": when planner economics are edited, recompute the plan with the
  // proposed values (debounced, read-only) and show the before/after so the effect is visible.
  const plannerEdits = Object.fromEntries(
    Object.entries(changed).filter(([k]) => k.startsWith("planner.")),
  );
  const plannerKey = JSON.stringify(plannerEdits);
  useEffect(() => {
    if (plannerKey === "{}") {
      setImpact(null);
      return;
    }
    let alive = true; // ignore a stale/in-flight result if the edit changes or we unmount
    const id = setTimeout(async () => {
      try {
        const r = await apiFetch("/api/plan-preview", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: plannerKey,
        });
        const b = r.ok ? await r.json() : null;
        if (alive && b) setImpact(b);
      } catch {
        /* ignore preview errors */
      }
    }, 450);
    return () => {
      alive = false;
      clearTimeout(id);
    };
  }, [plannerKey]);

  // A save error in a collapsed/off-screen section would be invisible — jump to the first section
  // with an error and reveal its Advanced group if the offending field lives there.
  useEffect(() => {
    const errKeys = Object.keys(errors).filter((k) => k !== "_");
    if (!errKeys.length || !schema) return;
    const errField = schema.find((f) => errKeys.includes(f.key));
    if (!errField) return;
    setActiveSection(errField.group);
    setMobileList(false);
    if (errField.advanced) setAdvancedOpen((prev) => new Set([...prev, errField.group]));
  }, [errors, schema]);

  // Scroll the highlighted (search-jumped) field into view once its section + advanced state have
  // rendered.
  useEffect(() => {
    if (!highlightKey) return;
    const el = document.querySelector(`[data-testid="field-${highlightKey}"]`);
    if (el) {
      const reduce = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
      el.scrollIntoView({ block: "center", behavior: reduce ? "auto" : "smooth" });
    }
  }, [highlightKey, activeSection, advancedOpen]);

  function matchedKeys(group: string): string[] {
    const q = search.trim().toLowerCase();
    if (!q) return [];
    return (schema ?? [])
      .filter((f) => f.group === group && isFieldVisible(f))
      .filter(f => {
        const copy = installationText(f);
        return [f.label, f.help, copy.label, copy.help, f.key].some(text => text?.toLowerCase().includes(q));
      })
      .map((f) => f.key);
  }

  /** Title / hint / signed-in Access chrome — independent of hidden legacy schema fields. */
  function sectionChromeMatches(group: string): boolean {
    const q = search.trim().toLowerCase();
    if (!q) return false;
    const title = (GROUP_TITLE[group] ?? group).toLowerCase();
    if (title.includes(q)) return true;
    const hint = (
      group === "access" && identityAuth ? ACCESS_IDENTITY.hint : (GROUP_HINT[group] ?? "")
    ).toLowerCase();
    if (hint.includes(q)) return true;
    if (group === "site" && SETTINGS_SETUP_LINK.locationHint.toLowerCase().includes(q)) return true;
    if (connectionRows(group, values).some(([label]) => label.toLowerCase().includes(q))) return true;
    if (group === "access" && auth?.authenticated) {
      return ACCESS_SIGNED_IN_SEARCH_TERMS.some((term) => term.includes(q));
    }
    if (group === "remote") return REMOTE_SEARCH_TERMS.some((term) => term.includes(q));
    if (group === "away") {
      return ["vakantie", "weg", "away", "vacation", "holiday"].some((t) => t.includes(q));
    }
    return false;
  }

  function openSection(group: string, highlight: string | null = null) {
    setActiveSection(group);
    setMobileList(false);
    setHighlightKey(highlight);
    if (highlight) {
      const f = (schema ?? []).find((x) => x.key === highlight);
      if (f?.advanced) setAdvancedOpen((prev) => new Set([...prev, group]));
    }
    // Push #manage/settings/<id>. Dispatch hashchange in this turn: the browser's own event can
    // land after a later back/forward and would otherwise leave the previous section on screen.
    const next = serialiseAppHash("manage", "settings", group);
    const current = window.location.hash.replace(/^#\/?/, "");
    if (current !== next) {
      sectionPushedRef.current = true;
      window.location.hash = next;
    }
    window.dispatchEvent(new Event("hashchange"));
  }

  // Mobile "← All settings": pop the section entry this view pushed. A bookmarked section was
  // not pushed here, so point the hash at bare #manage (still a history step, still the list).
  function backToAllSettings() {
    if (sectionPushedRef.current) {
      sectionPushedRef.current = false;
      window.history.back();
      return;
    }
    if (parseAppHash(window.location.hash).settingsSection) {
      window.location.hash = serialiseAppHash("manage", "settings");
      window.dispatchEvent(new Event("hashchange"));
      return;
    }
    setMobileList(true);
  }

  function handleNavClick(group: string) {
    // In search mode, selecting a result jumps to (and highlights) the first matching field.
    const keys = search.trim() ? matchedKeys(group) : [];
    openSection(group, keys[0] ?? null);
  }

  async function save() {
    if (draftNeedsControlConfirm(values, edited) && !armConfirming) {
      setArmConfirming(true);
      return;
    }
    setStatus("saving");
    setErrors({});
    const restartGroups = (schema ?? [])
      .filter((f) => f.applies === "restart" && f.key in changed)
      .map((f) => f.group);
    const restartKeys = (schema ?? [])
      .filter((f) => f.applies === "restart" && f.key in changed)
      .map((f) => f.key);
    try {
      const r = await apiFetch("/api/settings", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(changed),
      });
      // apiFetch already cleared the (now-invalid) token and triggered the central 401 handler on
      // a 401, which bounces to <Login/> — nothing to show here (Important-1 review fix: this used
      // to point at a paste-token box that no longer exists).
      if (r.status === 401) {
        setStatus("idle");
        return;
      }
      const b = await r.json();
      if (r.status === 422) {
        setErrors(b.errors ?? {});
        setStatus("error");
        return;
      }
      // In-app go-live gate: the server refuses Watch only OFF / control ON unless an admin
      // session asks and the readiness checks pass. Show it in words, not as an error code.
      if (b.detail === "go_live_admin_only" || b.detail === "go_live_not_ready") {
        setErrors({
          _: b.detail === "go_live_admin_only"
            ? GO_LIVE_SAVE_REFUSED.adminOnly
            : GO_LIVE_SAVE_REFUSED.notReady,
        });
        setArmConfirming(false);
        setStatus("error");
        return;
      }
      if (!r.ok) throw new Error(b.detail ?? `HTTP ${r.status}`);
      setValues(b.values);
      setEdited(b.values);
      setSolarAdviceApplied(false);
      setArmConfirming(false);
      setStatus("saved");
      setBoundsRefreshKey((k) => k + 1);
      // EMS-42 follow-up: season can change in this same Settings visit — refresh resolved
      // active so the night-reserve lock tracks winter/summer without remounting Manage.
      if ("strategy.mode" in changed) {
        await refreshStrategyActive();
      }
      if (restartGroups.length) {
        setRestartPending((prev) => new Set([...prev, ...restartGroups]));
        setRestartPendingKeys((prev) => new Set([...prev, ...restartKeys]));
        setLastSaveRestart(true);
        // Re-derive the SERVER's restart_pending against the fresh boot fingerprint — a
        // restart-tagged save is exactly when the "Apply & restart" control can newly appear.
        await refreshRestartCapability();
      } else {
        setLastSaveRestart(false);
      }
      onSaved?.(b.values);
    } catch (e) {
      setErrors({ _: String(e) });
      setStatus("error");
    }
  }

  function reset() {
    setEdited(values);
    setErrors({});
    setStatus("idle");
    setSolarAdviceApplied(false);
    setArmConfirming(false);
  }

  if (loadError) {
    return (
      <div className="error" data-testid="settings-error">
        Cannot load settings: {loadError}
      </div>
    );
  }
  if (!schema) return <div className="loading">Loading settings…</div>;

  // Build the navigation: known sections under their headers + any unknown/future group appended
  // under "App". Only sections actually present in the schema are shown —
  // except Appliances (#263): wizard-only, no schema fields, always listed; and Access when the
  // user is signed in (Account / API tokens live there even if legacy shared-token fields are
  // hidden under identity auth).
  const present = new Set(schema.map((f) => f.group));
  present.add("consumers");
  if (auth?.authenticated) present.add("access");
  present.add("overview");
  present.add("house");
  present.add("diagnostics");
  present.add("remote");
  present.add("away");
  const known = new Set(NAV_GROUPS.flatMap((g) => g.sections));
  const unknown = [...present].filter((g) => !known.has(g));
  const navGroups = NAV_GROUPS.map((g, i) => ({
    id: g.id,
    header: NAV_HEADER[g.id] ?? "",
    sections: (i === NAV_GROUPS.length - 1 ? [...g.sections, ...unknown] : g.sections).filter((s) =>
      present.has(s),
    ),
  }));
  const orderedSections = navGroups.flatMap((g) => g.sections);

  const q = search.trim().toLowerCase();
  const matchCount: Record<string, number> = {};
  const chromeMatch: Record<string, boolean> = {};
  if (q) {
    for (const s of orderedSections) {
      matchCount[s] = matchedKeys(s).length;
      chromeMatch[s] = sectionChromeMatches(s);
    }
  }
  // Field matches drive the nav count badge; chrome matches keep sections like Access visible
  // when their only schema fields are hidden under identity auth (Account / API tokens chrome).
  const visibleSections = q
    ? orderedSections.filter((s) => matchCount[s] > 0 || chromeMatch[s])
    : orderedSections;

  // Effective active section: keep the selection valid, else fall back to the first section.
  const active =
    activeSection && present.has(activeSection) ? activeSection : orderedSections[0] ?? null;

  function setFuse(v: string) {
    // Keep the watt field aligned in the draft so Save posts a consistent pair and the
    // custom number input (when shown) matches the preset (#197).
    const nextW = v in GRID_FUSE_PRESET_W ? GRID_FUSE_PRESET_W[v] : v === "unset" ? 5750 : null;
    setEdited((prev) => ({
      ...prev,
      "control.grid_fuse": v,
      ...(nextW != null ? { "control.grid_limit_w": nextW } : {}),
    }));
    setStatus("idle");
  }

  function renderField(f: SettingField) {
    const highlighted = f.key === highlightKey ? " field-highlight" : "";
    const nightReserveEditable = nightReserveUiActive(strategyActive);
    const nightReserveWinterLocked =
      f.key === "battery.night_reserve_kwh" && !nightReserveEditable;
    return (
      <div className={`field-with-hint${highlighted}`} key={f.key}>
        <Field
          field={f}
          value={f.key === exportFeeKey ? exportFee(edited) : edited[f.key]}
          error={errors[f.key]}
          disabled={status === "saving" || !canOperate || nightReserveWinterLocked}
          secretSet={Boolean(values[`${f.key}.__set`])}
          restartPending={restartPendingKeys.has(f.key)}
          onChange={(v) => {
            if (f.key === "control.grid_fuse" && typeof v === "string") {
              setFuse(v);
              return;
            }
            set(f.key, f.key === exportFeeKey && typeof v === "number" ? wireFee(edited, v) : v);
            // A manual edit (drag/type) after an "Apply" tap returns the hint to normal.
            if (f.key === "planner.solar_confidence") setSolarAdviceApplied(false);
          }}
        />
        {f.key === "control.grid_fuse" && edited["control.grid_fuse"] === "unset" && (
          <p className="advisor-hint" role="status" data-testid="grid-fuse-unset-hint">
            Not confirmed yet — EMS is using the conservative 1×25 A (5750 W) default until you
            choose your real main fuse. Three-phase homes are usually 3×25 or 3×35.
          </p>
        )}
        {f.key === "control.grid_fuse" && edited["control.grid_fuse"] === "unset" && tibberFuse && (
          <div className="advisor-hint" role="status" data-testid="grid-fuse-tibber-hint">
            <p>{TIBBER_FUSE.known(tibberFuse.amps)}</p>
            {tibberFuse.options.map((opt) => (
              <button
                key={opt}
                type="button"
                className="btn secondary"
                data-testid={`grid-fuse-tibber-${opt}`}
                disabled={status === "saving" || !canOperate}
                onClick={() => setFuse(opt)}
              >
                {TIBBER_FUSE.pick(fuseLabel(opt))}
              </button>
            ))}
          </div>
        )}
        {f.key === "battery.min_reserve_soc" && (
          <p className="advisor-hint" data-testid="min-reserve-vs-night-hint">
            {typeof edited["battery.usable_kwh"] === "number" &&
              <strong>{(Number(edited["battery.min_reserve_soc"]) * Number(edited["battery.usable_kwh"]) / 100)
                .toLocaleString(locale(), { maximumFractionDigits: 2 })} kWh · </strong>}
            {HOME_NIGHT_RESERVE.minReserveExplainer}
          </p>
        )}
        {f.key === "battery.night_reserve_kwh" && (
          nightReserveEditable ? (
            <NightReserveSettingsHint
              nightReserveKwh={Number(edited[f.key] ?? f.default)}
              overnightLoadKwh={Number(
                edited["battery.overnight_load_kwh"] ??
                  schema?.find((x) => x.key === "battery.overnight_load_kwh")?.default ??
                  6,
              )}
              learnedKwh={learnedNightKwhFromAdvice(reserveAdvice?.night_demand_kwh)}
            />
          ) : (
            <NightReserveWinterInactiveHint />
          )
        )}
        {f.key === "planner.solar_confidence" && solarAdvice && (
          <SolarConfidenceHint
            advice={solarAdvice}
            currentPct={Number(edited[f.key] ?? f.default)}
            applied={solarAdviceApplied}
            disabled={status === "saving" || !canOperate}
            onApply={(pct) => {
              set(f.key, pct); // same set() the field's own control uses — dirty ⇒ sticky save bar
              setSolarAdviceApplied(true);
            }}
          />
        )}
        {/* Read-only, honesty-first info callout (CLAUDE.md, feat/ux-batch-3): this dial is what
            the planner ACTUALLY uses today. No toggle here — scenario-based planning
            (ems/intelligence/planning.py) is built but not wired into the live path, so there is
            nothing to switch on. */}
        {f.key === "planner.solar_confidence" && (
          <p className="advisor-hint" data-testid="scenario-intelligence-hint">
            This is the forecast dial the planner actually uses today. Scenario-based planning
            (pessimistic/expected/optimistic futures) will appear here once it is wired in.
          </p>
        )}
        {f.key === "ev.charger_kw" && selectedCar && (
          <p className="advisor-hint" data-testid="car-ac-hint">
            {selectedCar.model}'s onboard AC charger tops out at{" "}
            <strong>{selectedCar.max_ac_kw} kW</strong> — the car, not the wallbox, caps the charge
            speed above that. This field is your wallbox and is left as-is.
          </p>
        )}
      </div>
    );
  }

  const sectionFields = active
    ? schema.filter((f) => f.group === active && isFieldVisible(f))
    : [];
  const basicFields = sectionFields.filter((f) => !f.advanced);
  const advancedFields = sectionFields.filter((f) => f.advanced);
  const blocks = installationSections(active ?? "", basicFields);
  const installation = ["battery", "meters", "site", "notify", "strategy", "prices", "ev", "overview", "house", "diagnostics"].includes(active ?? "");
  const advIsOpen = active ? advancedOpen.has(active) : false;
  const showSaveBar = canOperate && (dirty || status === "saved");

  // Immediate strategy changes remount Settings, so protect any unsaved fields.
  const season = strategy && (
    <fieldset className="settings-immediate" disabled={dirty || status === "saving"}>
      {strategy}
    </fieldset>
  );

  return (
    <>
    <section
      data-testid="settings"
      className="settings-shell"
      data-mobile={mobileList ? "list" : "section"}
      data-density-surface="manage"
    >
      {/* I3 "Apply & restart" (spec §B.4): server-computed capability + pending flag — never
          client-inferred. Shown only when BOTH are true; an unsupervised-but-pending instance gets
          a manual hint instead (no button, since a self-restart with no supervisor would just take
          the process down for good). Sits above the section panes so it's visible regardless of
          which section is open or the mobile drill-in state. */}
      {restartAvailable?.available && restartPendingLive && (
        <div className="settings-access-bar" data-testid="restart-banner">
          <h2 className="settings-group-title">Apply changes</h2>
          {restartPhase === "restarting" ? (
            <p className="settings-group-hint" data-testid="restart-restarting">
              Restarting… the app comes back on its own in a few seconds.
            </p>
          ) : restartPhase === "timeout" ? (
            <>
              <p className="settings-group-hint" data-testid="restart-timeout">
                Still restarting — this is taking longer than expected.
              </p>
              <button
                type="button"
                className="btn-ghost"
                data-testid="restart-reload-manual"
                onClick={() => window.location.reload()}
              >
                Reload now
              </button>
            </>
          ) : restartConfirming ? (
            <div className="override-confirm" data-testid="restart-confirm-panel">
              <p className="override-confirm-title">Restart to apply your changes?</p>
              <p className="override-consequence" data-testid="restart-consequence">
                This restarts the EMS to apply the changes. It only restarts when the battery is
                already in its safe AUTO mode; if the system is mid-adjustment it&apos;ll ask you
                to try again in a moment. If a cheap-charge window is active, a restart hands the
                battery back to AUTO and can abort that charge — prefer waiting until the window
                ends when flipping Watch only / live control.
              </p>
              <p className="override-reassure">
                The app comes back on its own in a few seconds.
              </p>
              <div className="override-controls">
                <button
                  type="button"
                  className="btn-danger"
                  data-testid="restart-confirm"
                  disabled={restartPhase === "requesting"}
                  onClick={requestRestart}
                >
                  {restartPhase === "requesting" ? "Restarting…" : "Confirm"}
                </button>
                <button
                  type="button"
                  className="btn-ghost"
                  data-testid="restart-cancel"
                  disabled={restartPhase === "requesting"}
                  onClick={() => setRestartConfirming(false)}
                >
                  Cancel
                </button>
              </div>
            </div>
          ) : (
            <>
              <p className="settings-group-hint">
                Some saved changes need a restart to take effect.
              </p>
              <button
                type="button"
                className="btn-primary"
                data-testid="restart-apply-button"
                onClick={() => setRestartConfirming(true)}
              >
                Apply &amp; restart
              </button>
            </>
          )}
          {restartBusyMsg && (
            <p className="settings-msg-err" data-testid="restart-busy-toast" role="alert">
              {restartBusyMsg}
            </p>
          )}
        </div>
      )}
      {!restartAvailable?.available
        && restartAvailable?.reason === "not_supervised"
        && restartPendingLive && (
        <div className="settings-access-bar" data-testid="restart-manual-hint">
          <h2 className="settings-group-title">Apply changes</h2>
          <p className="settings-group-hint">
            Some saved changes need a restart to take effect, but this instance isn&apos;t
            supervised for a safe automatic restart. Restart it manually:{" "}
            <code>scripts/restart.sh</code>.
          </p>
        </div>
      )}


      <div className="settings-panes">
        <aside className="settings-sidebar">
          <div className="settings-search-wrap">
            <input
              className="settings-search"
              data-testid="settings-search"
              type="search"
              value={search}
              placeholder={SHELL.search}
              aria-label={SHELL.search}
              onChange={(e) => setSearch(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Escape") setSearch("");
              }}
            />
          </div>
          <nav className="settings-nav" aria-label="Settings sections">
            {navGroups.map((grp) => {
              const secs = grp.sections.filter((s) => visibleSections.includes(s));
              if (!secs.length) return null;
              return (
                <div className="settings-nav-group" key={grp.id}>
                  {grp.header && <p className="settings-nav-header">{grp.header}</p>}
                  {secs.map((s) => {
                    const secDirty = schema.some((f) => f.group === s && f.key in changed);
                    const secRestart = restartPending.has(s);
                    const isActive = s === active;
                    return (
                      <button
                        key={s}
                        type="button"
                        className={`settings-nav-item${isActive ? " active" : ""}`}
                        data-testid={`group-${s}`}
                        aria-current={isActive ? "page" : undefined}
                        onClick={() => handleNavClick(s)}
                      >
                        <SectionIcon group={s} className="settings-nav-icon" />
                        <span className="settings-nav-label">{GROUP_TITLE[s] ?? s}</span>
                        {q && matchCount[s] > 0 && (
                          <span className="settings-nav-count" data-testid={`nav-count-${s}`}>
                            {matchCount[s]}
                          </span>
                        )}
                        {secDirty && <span className="settings-nav-dot" title="unsaved changes" />}
                        {secRestart && (
                          <span className="settings-nav-restart" title="restart to apply">
                            restart
                          </span>
                        )}
                      </button>
                    );
                  })}
                </div>
              );
            })}
            {q && visibleSections.length === 0 && (
              <p className="settings-nav-empty" data-testid="settings-search-empty">
                {SHELL.noMatch(search)}
              </p>
            )}
          </nav>
        </aside>

        <div className="settings-content">
          <button
            type="button"
            className="settings-back"
            data-testid="settings-back"
            onClick={backToAllSettings}
          >
            {SHELL.back}
          </button>

          {active && (
            <div className="settings-content-inner" data-density-kind="selected-section"
              data-installation={installation || undefined}>
              <header className="settings-section-head">
                <span className="settings-section-icon">
                  <SectionIcon group={active} />
                </span>
                <div className="settings-section-headtext">
                  <h2 className="settings-section-title">{GROUP_TITLE[active] ?? active}</h2>
                  {/* The legacy "access" hint talks about a shared token + the retired Access box;
                      under identity auth that's dead advice, so show the truthful blurb instead. */}
                  {(() => {
                    const hint =
                      active === "access" && identityAuth
                        ? ACCESS_IDENTITY.hint
                        : GROUP_HINT[active];
                    return hint ? <p className="settings-section-hint">{hint}</p> : null;
                  })()}
                </div>
              </header>

              {active === "house" && (isAdmin || !identityAuth) && (
                <details className="install-note" data-testid="house-connection">
                  <summary>
                    {tr("Netaansluiting en laadgroep", "Grid connection and charger circuit")}
                    {values["ev.circuit_a"] != null && <small aria-live="polite">
                      {" · "}{tr("Opgeslagen laadgroep", "Saved charger circuit")}{" · "}
                      {Number(values["ev.circuit_a"]) > 0
                        ? String(values["ev.circuit_a"]) + tr(" A per fase", " A per phase")
                        : tr("Onbekend", "Unknown")}
                    </small>}
                  </summary>
                  <p>{tr("Controleer de waarden in de meterkast. Kies Opslaan onder aan het scherm. De hoofdzekering begrenst ook de thuisbatterij.",
                    "Check the ratings at the meter. Choose Save at the bottom of the screen. The main fuse also limits home battery charging.")}</p>
                  {schema.filter(f => ["control.grid_fuse", "control.grid_limit_w", "ev.circuit_a"].includes(f.key)
                    && isFieldVisible(f)).map(renderField)}
                </details>
              )}
              {(active === "house" || houseDirty) && <div hidden={active !== "house"}><HouseSettings
                setup={isAdmin && !dirty && status !== "saving" ? onOpenSetup : undefined}
                onCapacity={canOperate && !dirty && status !== "saving" ? kwh => {
                  setEdited(prev => ({ ...prev, "battery.usable_kwh": kwh }));
                  openSection("battery", "battery.usable_kwh");
                } : undefined}
                savedFuse={values["control.grid_fuse"] === "custom" ? String(values["control.grid_limit_w"]) + " W"
                  : values["control.grid_fuse"] === "unset" ? tr("Nog niet bevestigd", "Unconfirmed")
                  : values["control.grid_fuse"] ? fuseLabel(String(values["control.grid_fuse"])) : undefined} onDirty={setHouseDirty} canEdit={canOperate && !("house.charger_load_balancing" in changed) && (!identityAuth || isAdmin)}
                onBalance={enabled => {
                  const value = { "house.charger_load_balancing": enabled };
                  setValues(prev => ({ ...prev, ...value }));
                  setEdited(prev => ({ ...prev, ...value }));
                }} /></div>}
              {(active === "overview" || active === "diagnostics") && (
                <InstallationStatus values={values} diagnostic={active === "diagnostics"}
                  open={openSection} onStatus={setLiveStatus} />
              )}
              {(active === "battery" || active === "strategy") && (
                <BatteryOptions disabled={dirty || status === "saving"} winter={strategyActive === "winter"}
                  onSaved={patch => {
                    const next = { ...values, ...patch };
                    setValues(next);
                    setEdited(next);
                    onSaved?.(next);
                  }} />
              )}
              {active === "strategy" && season}
              {active === "strategy" && (
                <section className="install-note">
                  <b>{tr("Strategie", "Strategy")} · {strategyActive === "summer" ? tr("Zomer", "Summer")
                    : strategyActive === "winter" ? tr("Winter", "Winter") : "—"}</b>
                  <p>{tr("Na een wijziging van de bediening moet je EMS herstarten.",
                    "Restart EMS after changing battery control.")}</p>
                  {schema.filter(f => ["battery.min_reserve_soc", "control.dry_run", "control.operational"].includes(f.key)
                    && isFieldVisible(f)).map(renderField)}
                  {present.has("control") && <button type="button" className="btn-ghost" onClick={() => openSection("control")}>
                    {GROUP_TITLE.control}</button>}
                </section>
              )}
              {active === "ev" && <SettingsTrip key={String(values["ev.advice_enabled"])}
                capacity={Number(values["ev.battery_kwh"])} canEdit={canOperate} />}
              {active === "notify" && <details className="install-note">
                <summary>{tr("Testmelding bekijken", "Preview notification")}</summary>
                <p>{tr("Voorbeeld · Je batterijplan voor morgen staat klaar.", "Preview · Tomorrow’s battery plan is ready.")}</p>
                <small>{tr("Stel stille uren en pushmeldingen per iPhone in via Instellingen → Meldingen in de app.",
                  "Set quiet hours and push preferences on each iPhone in Settings → Notifications in the app.")}</small>
              </details>}
              {active === "overview" && (
                <LiveWritingPanel
                  values={values}
                  status={liveStatus}
                  onOpen={(section, highlight) => openSection(section, highlight)}
                />
              )}
              {active === "remote" && <RemoteSection isAdmin={isAdmin} identityAuth={identityAuth} />}
              {active === "away" && (
                <VacationSettings
                  values={values}
                  onSaved={async () => {
                    const r = await apiFetch("/api/settings");
                    if (r.ok) {
                      const body = (await r.json()) as { values: Values };
                      setValues(body.values);
                    }
                  }}
                />
              )}

              {/* Account + API tokens live inside Access & security (not above the Settings menu).
                  Every logged-in role manages its OWN tokens — role-agnostic, unlike AdminAccess. */}
              {active === "access" && auth?.authenticated && (
                <div className="settings-access-bar" data-testid="settings-access">
                  <h2 className="settings-group-title">{SHELL.accountTitle}</h2>
                  <p className="settings-group-hint">{SHELL.accountHint}</p>
                  <button
                    className="btn-ghost"
                    data-testid="logout"
                    onClick={async () => {
                      await apiFetch("/api/auth/logout", { method: "POST" });
                      clearToken();
                      location.reload();
                    }}
                  >
                    {SHELL.logout}
                  </button>
                </div>
              )}
              {active === "access" && auth?.authenticated && <AccountTokens />}
              {active === "access" && isAdmin && <AdminAccess />}

              {(active === "battery" || active === "meters" || active === "site") && (
                <SetupSummary group={active} values={values} schema={schema}
                  onOpenSetup={isAdmin ? onOpenSetup : undefined} />
              )}

              {/* #246 / B-35 slice 1: read-only "what EMS may do" before editable control fields. */}
              {active === "control" && <AutomationBoundsCard refreshKey={boundsRefreshKey} />}
              {active === "consumers" && (
                <HaWizard
                  values={values}
                  canOperate={canOperate}
                  onSaved={() => {
                    void (async () => {
                      try {
                        const r = await apiFetch("/api/settings");
                        if (r.ok) {
                          const b = (await r.json()) as SettingsResp;
                          setValues(b.values);
                          setEdited(b.values);
                        }
                      } catch {
                        /* ignore */
                      }
                      void refreshRestartCapability();
                    })();
                  }}
                />
              )}

              {active === "prices" && (
                <SupplierCard
                  values={edited}
                  canOperate={canOperate}
                  onPatch={(patch) => setEdited((prev) => ({ ...prev, ...patch }))}
                />
              )}

              {active === "prices" && <ContractExample values={edited} />}
              {active === "meters" && (
                <p className="settings-group-hint">
                  {tr("De P1-meter meet afname en teruglevering. De andere meters tonen de opbrengst van je panelen en het verbruik van je laadpaal.",
                    "The P1 meter records grid imports and exports. The other meters measure solar production and EV charging.")}
                </p>
              )}
              {blocks.map(block => block.title ? (
                <section key={block.title} className="installation-block">
                  <h3 className="settings-group-title">{block.title}</h3>
                  <div className="installation-fields">{block.fields.map(renderField)}</div>
                  {block.fields.some(f=>f.key==="ev.soc_source") && (edited["ev.soc_source"] ?? values["ev.soc_source"])==="tibber" &&
                    <TibberVehicle key={String(values["ev.car_id"])} ready={!dirty && !!values["ev.advice_enabled"] && status!=="saving"} />}
                </section>
              ) : (
                <div key="other" className="settings-section-fields">{block.fields.map(renderField)}</div>
              ))}

              {advancedFields.length > 0 && (
                <div className="settings-advanced">
                  <button
                    type="button"
                    className={`settings-advanced-toggle${advIsOpen ? " open" : ""}`}
                    data-testid="settings-advanced-toggle"
                    aria-expanded={advIsOpen}
                    onClick={() =>
                      setAdvancedOpen((prev) => {
                        const next = new Set(prev);
                        if (next.has(active)) next.delete(active);
                        else next.add(active);
                        return next;
                      })
                    }
                  >
                    <span className="settings-advanced-line" aria-hidden="true" />
                    <span className="settings-advanced-label">{tr("Geavanceerd", "Advanced")}</span>
                    <span className="settings-advanced-count">{advancedFields.length}</span>
                    <span className="settings-advanced-chevron" aria-hidden="true">▾</span>
                  </button>
                  {advIsOpen && (
                    <div className="settings-section-fields" data-testid="settings-advanced-body">
                      {advancedFields.map((f) => renderField(f))}
                    </div>
                  )}
                </div>
              )}

              {active === "planner" && impact?.current && impact?.proposed && (
                <div className="impact" data-testid="settings-impact">
                  <span className="metric-label">Impact on the plan (next 24h)</span>
                  <div className="impact-row">
                    <span className="impact-col">
                      <span className="impact-tag">now</span>
                      <span className="impact-text">{impact.current.summary}</span>
                      <span className="impact-savings">
                        ~€{impact.current.savings_eur.toFixed(2)}/day · {impact.current.charge_slots}{" "}
                        charge / {impact.current.discharge_slots} discharge
                      </span>
                    </span>
                    <span className="impact-arrow">→</span>
                    <span className="impact-col">
                      <span className="impact-tag impact-tag-new">after save</span>
                      <span className="impact-text" data-testid="impact-proposed">
                        {impact.proposed.summary}
                      </span>
                      <span className="impact-savings">
                        ~€{impact.proposed.savings_eur.toFixed(2)}/day ·{" "}
                        {impact.proposed.charge_slots} charge / {impact.proposed.discharge_slots}{" "}
                        discharge
                      </span>
                    </span>
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      </div>

      {/* These actions save immediately. Do not let a refresh discard a draft. */}
      <fieldset className="settings-immediate" disabled={dirty || status === "saving" || !canOperate}>
        <ExportModelConfirmBanner
          values={active === "prices" ? exportModelFromSettingsValues(values) : null}
          ended={schema ? schema.some((f) => f.key === "prices.export_price_model"
            && (f.disabled_options ?? []).includes("net_metering")) : undefined}
          onSaved={(patch) => {
            const next: Values = {
              ...values,
              ...(patch.exportPriceModel !== undefined
                ? { "prices.export_price_model": patch.exportPriceModel }
                : {}),
              ...(patch.exportModelConfirmed !== undefined
                ? { "prices.export_model_confirmed": patch.exportModelConfirmed }
                : {}),
            };
            setValues(next);
            setEdited(next);
            onSaved?.(next);
          }}
        />
      </fieldset>
      {showSaveBar && (
        <div className="settings-savebar" data-testid="settings-savebar">
          <div className="settings-savebar-inner">
            {armsLive && (
              <p
                id="control-arm-consequence"
                className="override-consequence settings-arm-consequence"
                data-testid="control-arm-consequence"
                role="status"
                aria-live="polite"
              >
                {CONTROL_ARM_CONSEQUENCE}
              </p>
            )}
            <div className="settings-savebar-msg">
              {dirty && !showArmConfirm && (
                <span className="settings-dirty" data-testid="settings-dirty">
                  {tr(
                    changeCount === 1 ? "1 niet-opgeslagen wijziging" : changeCount + " niet-opgeslagen wijzigingen",
                    changeCount + (changeCount === 1 ? " unsaved change" : " unsaved changes")
                  )}
                  {restartChanged && tr(" · herstart nodig", " · some apply on restart")}
                </span>
              )}
              {status === "saved" && (
                <span className="settings-msg-ok" data-testid="settings-saved">
                  {lastSaveRestart
                    ? tr(`Opgeslagen · ${RESTART_PENDING_LABEL}. De oude waarden blijven actief tot je herstart.`,
                        "Saved · Pending restart. The previous values remain active until you apply and restart.")
                    : tr("Opgeslagen en actief", savedApplyStatusText(false))}
                </span>
              )}
              {status === "error" && errors._ && (
                <span className="settings-msg-err">{errors._}</span>
              )}
            </div>
            {showArmConfirm ? (
              <div
                className="override-confirm settings-arm-confirm"
                data-testid="control-arm-confirm"
                role="dialog"
                aria-labelledby="control-arm-confirm-title"
              >
                <p className="override-confirm-title" id="control-arm-confirm-title">
                  {CONTROL_ARM_CONFIRM_TITLE}
                </p>
                <div className="override-controls">
                  <button
                    type="button"
                    className="btn-primary"
                    data-testid="control-arm-confirm-save"
                    aria-describedby="control-arm-consequence"
                    disabled={status === "saving"}
                    onClick={() => void save()}
                  >
                    {status === "saving" ? "Saving…" : CONTROL_ARM_CONFIRM_LABEL}
                  </button>
                  <button
                    type="button"
                    className="btn-ghost"
                    data-testid="control-arm-cancel"
                    disabled={status === "saving"}
                    onClick={() => setArmConfirming(false)}
                  >
                    {CONTROL_ARM_CONFIRM_CANCEL}
                  </button>
                </div>
              </div>
            ) : (
              <div className="settings-savebar-actions">
                <button className="btn-ghost" data-testid="settings-discard" onClick={reset}
                  disabled={!dirty}>
                  {tr("Negeren", "Discard")}
                </button>
                <button
                  className="btn-primary"
                  data-testid="settings-save"
                  disabled={!dirty || status === "saving"}
                  onClick={() => {
                    if (armsLive) {
                      setArmConfirming(true);
                      return;
                    }
                    void save();
                  }}
                >
                  {status === "saving" ? tr("Opslaan…", "Saving…") : tr("Opslaan", "Save")}
                </button>
              </div>
            )}
          </div>
        </div>
      )}
    </section>
    {active === "overview" && season}
    </>
  );
}
