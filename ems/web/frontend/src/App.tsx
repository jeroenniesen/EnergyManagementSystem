import {receiveArt,type Appearance} from "./PersonalArt";
import "./screenStyles";
import { batteryPercent } from "./format";
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";

import type { GuidePage } from "./HomeGuide";
import { MyDay, measuredTitle, actionReason } from "./MyDay";
import { currentFlows } from "./energyFlow";
import { AcceptInvite } from "./AcceptInvite";
import { apiFetch, setUnauthorizedHandler } from "./auth";
import { BatteryActionWhy } from "./BatteryActionWhy";
import { type Battery, BatteryChips } from "./BatteryChips";
import {
  EveningPeakCoverageCard,
  applyEveningPeakTrustMarkerPolicy,
  isEveningPeakCovered,
} from "./EveningPeakCoverage";
import { EnergyDistribution } from "./EnergyDistribution";
import type {
  BatteryPlanData,
  EnergyStoryData,
  PlanConfidence,
  SavedToday,
} from "./EnergyStory";
import type { DecisionReason } from "./decisionWhy";
import { buildHeroSynthesis } from "./heroSynthesis";
import { Icon, type IconName } from "./icons";
import { DeviceHealthStrip } from "./DeviceHealth";
import {
  ExportModelConfirmBanner,
  exportModelFromSettingsValues,
  type ExportModelBannerValues,
} from "./ExportModelConfirmBanner";
import { type AwayStatus, VacationBanner } from "./VacationCard";
import { SalderingCard, salderingEndedFrom, type ExportChange } from "./SalderingCard";
import { liveWritingChip, showTopbarDataQuality, showTopbarDataSource } from "./topbarChips";
import {
  CAR_BADGE,
  CHARGE_BLOCKED_BY_CAP,
  DATA_QUALITY,
  DATA_SOURCE,
  type DeviceHealth,
  EMS_UNREACHABLE,
  FRESHNESS_STATE,
  formatLaatstBekend,
  HOME_ACT,
  HOME_CONFIDENCE_CHIP,
  HOME_HERO,
  HOME_MORE_NEST,
  trustMarkerLabel,
  HOME_NIGHT_RESERVE,
  homeConfidenceReasonNl,
  homeHeadlineNl,
  humanize,
  nightReserveUiActive,
  OUTCOME_LABEL,
  pickDeviceHealthAlert,
  SIGNAL_NAME,
} from "./labels";
import { Login } from "./Login";
import { AppNavigation } from "./AppNavigation";
import { Onboarding } from "./Onboarding";
import { HomeMoreNest } from "./HomeMoreNest";
import { OverrideCard } from "./Override";
import { CarCard, type CarPlanResp } from "./CarCard";
import type { ManageTab } from "./Manage";
import {
  readSessionFlag,
  SETUP_AUTO_OPENED_KEY,
  SETUP_FOCUS_KEY,
  shouldAutoOpenSetup,
  writeSessionFlag,
  type SetupChecklistLike,
} from "./setupFlow";
import { MoneyCard, useMoneySummary } from "./MoneyCard";
import { PersonalAdvice, usePersonalAdvice, UsageNote } from "./PersonalAdvice";
import { PriceNow, usePrices } from "./PriceNow";
import { EnergyDestinations } from "./EnergyDestinations";
import { TodaysMove, useTodaysMove } from "./TodaysMove";
import { GoLiveNudge } from "./GoLive";
import { shouldNudgeGoLive } from "./goLiveModel";
import { type Strategy, StrategyCard } from "./StrategyCard";
import { AiValidationCard } from "./AiValidationCard";
import type { Period as InsightsPeriod } from "./Insights";
import { ScreenBoundary } from "./ScreenBoundary";
import type { Report } from "./reportTypes";
import { OutcomeTiles, type TileFreshness } from "./OutcomeTiles";
import { PlanStory } from "./PlanStory";
import { homeSummary } from "./scoreCopy";
import { MomentCard } from "./MomentCard";
import { SkyBackdrop, useSkyPhase } from "./SkyBackdrop";
import { BatteryControlSheet, controlState, type LiveControl } from "./BatteryControlSheet";
import { EnergyHome, FlowComparison, type EnergyPreview } from "./EnergyHome";
import { BatteryRing } from "./BatteryRing";
import { BAND_COPY, bandState, controlModeLabel, enoughUntilLabel, type ControlMode } from "./hemelband";
import { Advanced } from "./Advanced";
import { parseAppHash, serialiseAppHash } from "./settingsRoute";
import { isLang, locale, localized, tr, useI18n } from "./i18n";
import { applyTheme, readStoredTheme, storeTheme, type Theme } from "./theme";
import { dashboardRefresh, part, type DashboardPart } from "./dashboardRefresh";
import { pollVisible } from "./pollVisible";

type Status = {
  dry_run: boolean;
  dry_run_reason?: string | null;
  dry_run_cause?: string | null;
  /** #314 additive display fields. Missing on older servers — the chip fail-safes to NEE. */
  live_writing?: boolean | null;
  live_writing_state?: string | null;
  dev_mode: string;
  soc_pct: number;
  grid_power_w: number;
  solar_power_w: number;
  battery_power_w: number;
  house_load_w: number;
  non_ev_load_w: number;
  battery_reachable?: boolean | null;
};

type FreshnessMap = Record<string, string>;

type Decision = {
  intent: string | null;
  desired_mode: string | null;
  applied: boolean;
  outcome: string;
  reason: string;
  plan_reason?: string | null;
  plan_reason_explained?: string | null;
  explanation_source?: string;
  car_charging?: boolean;
  target_soc?: number | null;
  override_active?: boolean;
  home_state?: { headline: string; tone: string; simulated: boolean };
  decision_reason?: import("./decisionWhy").DecisionReason;
  buy_pool?: import("./planStoryModel").BuyPool | null;
  solar_basis?: string | null;
};

type ChargeNeed = {
  current_soc_pct: number;
  target_soc_pct: number;
  deficit_kwh: number;
  on_track: boolean;
  reason: string;
};

/** B-67 / #74 — advice-only night-reserve recommendation. Never writes settings. */
type ReserveAdvice = {
  recommended_soc_pct: number;
  min_reserve_soc: number;
  current_night_reserve_kwh: number;
  current_target_soc_pct: number;
  night_demand_kwh: number | null;
  label: string | null;
  reason: string;
  automatic: boolean;
};

/** True when a charge-need payload has the finite fields ChargeTarget.toFixed needs (#134 B2). */
export function isUsableChargeNeed(n: unknown): n is ChargeNeed {
  if (n == null || typeof n !== "object") return false;
  const o = n as Record<string, unknown>;
  return (
    typeof o.current_soc_pct === "number" &&
    typeof o.target_soc_pct === "number" &&
    typeof o.deficit_kwh === "number" &&
    typeof o.on_track === "boolean" &&
    typeof o.reason === "string"
  );
}

// `safe`, `action`, and `ems_doing` are optional structured sub-lines (B-37 / B-09): "is my home
// safe", "what can I do", and "what EMS is doing". The UI renders each only when present, else
// falls back to the bare message — so an alert without the fields still renders as before.
type AlertItem = {
  key: string;
  severity: string;
  message: string;
  safe?: string;
  action?: string;
  ems_doing?: string;
};
type AlertsResp = { data_quality: string; alerts: AlertItem[] };
// The nav restructure (feat/ux-batch-3): five top-level views. Settings/System/Audit are no longer
// top-level — they are sub-tabs of "manage" (see Manage.tsx + `ManageTab`). "car" is a first-class
// view because the weekly schedule changes often and car config/insight was scattered before.
const HomeGuide = lazy(() => import("./HomeGuide"));
const PersonalDay = lazy(() => import("./BatteryDay"));
// Screens beyond Today load when someone opens them, so the first visit stays small.
const Manage = lazy(() => import("./Manage").then(m => ({ default: m.Manage })));
const UserAccount = lazy(() => import("./Manage").then(m => ({ default: m.UserAccount })));
const CarView = lazy(() => import("./Car").then(m => ({ default: m.CarView })));
const Insights = lazy(() => import("./Insights").then(m => ({ default: m.Insights })));
const TradingView = lazy(() => import("./Trading").then(m => ({ default: m.TradingView })));
const ChatPanel = lazy(() => import("./ChatPanel").then(m => ({ default: m.ChatPanel })));

type ViewName = "day" | "dashboard" | "insights" | "opportunities" | "car" | "chat" | "trading" | "manage" | "setup";
// A route is the top-level view plus, for "manage", which sub-tab is showing. The manage tab is
// carried even on other views so returning to Manage can be deterministic, and so the hash router
// (below) can round-trip `#manage/system` etc.
type Route = { view: ViewName; tab: ManageTab };

// Dashboard refresh cadence. Device reads (battery cluster, meters) are coalesced server-side to
// at most once per ~30 s regardless of this, so a snappy poll no longer floods the hardware; 10 s
// keeps the UI lively while halving HTTP chatter vs. the old 5 s.
const POLL_MS = 10000;
// Local-calendar "today" (matches the same convention Insights/EnergyDistribution use for their
// day anchors) — used to ask /api/finance for B-03b's measured "Saved today" figure.
function todayStr(): string {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(
    d.getDate(),
  ).padStart(2, "0")}`;
}
// Alert hierarchy: control-blocking (critical) above degraded (warning) above info (energy review).
const SEVERITY_RANK: Record<string, number> = { critical: 3, warning: 2, info: 1 };
// B-68 + B-98: plain-language confidence chip (Dutch-first Home).
const CONFIDENCE_CHIP_LABEL: Record<PlanConfidence["level"], string> = HOME_CONFIDENCE_CHIP;

// Hash → route. Canonical hashes: #dashboard #insights #car #chat #trading #manage #manage/system
// #manage/audit #manage/settings/<section>. LEGACY hashes still work so old bookmarks don't break:
// bare #settings|#system|#audit redirect to the matching Manage sub-tab. Anything unknown falls
// back to the dashboard (a mistyped hash must never blank the app). The section id itself is
// parsed by settingsSectionFromHash — routeFromHash stays {view, tab} so existing callers keep
// their exact shape.
export function routeFromHash(hash: string): Route {
  const parsed = parseAppHash(hash);
  return { view: parsed.view, tab: parsed.tab };
}

// Settings section carried in #manage/settings/<id>. Undefined for bare #manage and for every
// other view. Unknown ids are returned raw; Settings resolves them to the first section.
function settingsSectionFromHash(hash: string): string | undefined {
  const parsed = parseAppHash(hash);
  if (parsed.view !== "manage" || parsed.tab !== "settings") return undefined;
  return parsed.settingsSection;
}

function fmtW(w: number): string {
  return Math.abs(w) >= 1000 ? `${(w / 1000).toFixed(2)} kW` : `${Math.round(w)} W`;
}

function Metric({
  label,
  value,
  hint,
  title,
  icon,
  accent,
  onClick,
  testId,
}: {
  label: string;
  value: string;
  hint?: string;
  title?: string;
  icon?: IconName;
  accent?: boolean;
  onClick?: () => void;
  testId?: string;
}) {
  const inner = (
    <>
      <span className="metric-label-row">
        {icon && <Icon name={icon} className="metric-icon" />}
        <span className="metric-label">{label}</span>
      </span>
      <span className="metric-value">{value}</span>
      {hint && <span className="metric-hint">{hint}</span>}
    </>
  );
  const cls = `metric${accent ? " metric-accent" : ""}${onClick ? " metric-clickable" : ""}`;
  if (onClick) {
    return (
      <button type="button" className={cls} title={title} onClick={onClick} data-testid={testId}>
        {inner}
      </button>
    );
  }
  return (
    <div className={cls} title={title} data-testid={testId}>
      {inner}
    </div>
  );
}

function Modal({
  title,
  onClose,
  children,
  testId,
}: {
  title: string;
  onClose: () => void;
  children: React.ReactNode;
  testId?: string;
}) {
  const closeRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    closeRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div
        className="modal"
        role="dialog"
        aria-modal="true"
        aria-label={title}
        onClick={(e) => e.stopPropagation()}
        data-testid={testId}
      >
        <div className="modal-head">
          <span className="metric-label">{title}</span>
          <button
            ref={closeRef}
            type="button"
            className="modal-close"
            onClick={onClose}
            aria-label={HOME_DETAIL.close}
            data-testid="modal-close"
          >
            ×
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}

// Home detail copy (SPEC §9.1). Reasons/labels inside these cards come from the API.
const HOME_DETAIL = localized({
  nl: {
    close: "Sluiten",
    chargeTarget: "Laaddoel voor vannacht",
    onTrack: "op schema",
    need: (k: string) => `nog ${k} kWh nodig`,
    barAria: (cur: string, tgt: string) => `Batterij op ${cur}%, doel ${tgt}%`,
    target: (t: string) => `doel ${t}%`,
    nightReserve: "Nacht-reserve",
    yourSetting: "Jouw instelling:",
    advice: "Advies:",
    carry: "meenemen",
    usualPlan: (p: string) => `(gebruikelijk plan ${p}%)`,
    adviceOnly: "Alleen advies — dit verandert je instellingen nooit.",
    houseLoad: "Huisverbruik",
    houseLoadHint: "wat je huis nu gebruikt",
    houseLoadTitle: "Alles wat je huis nu verbruikt, uit zon, batterij en net samen.",
    grid: "Net",
    fromGrid: "van het net",
    toGrid: "naar het net",
    gridTitle: "Stroom die van het net komt (inkopen) of terug het net op gaat (verkopen).",
    solar: "Zon",
    fromPanels: "van je panelen",
    battery: "Batterij",
    seeEach: "bekijk elke batterij →",
    powering: "voedt het huis",
    charging: "laadt op",
    batteryTitleDetail: "Stroom uit de batterij naar het huis, of erin om te laden — klik om elke batterij te zien.",
    batteryTitle: "Stroom uit de batterij naar het huis, of erin om te laden.",
    homeUse: "Woningverbruik",
    exclCar: "zonder de auto",
    homeUseTitle: "Wat de woning gebruikt, zonder het laden van de auto.",
    controller: "Regelaar",
    targetSoc: (t: number) => ` · doel ${t}%`,
    plan: "plan:",
    aiTag: "Door AI verwoord op basis van de eigen beslissing van het systeem — de getallen zijn echt.",
    dataStatus: "Datastatus",
    dataStatusTitle: "Of elk stuk live data actueel is.",
    dataQualityTitle: "Hoe actueel en volledig de data achter het plan is.",
    perTowerPower: "Batterijvermogen — per toren",
    perTower: "Batterij — per toren",
  },
  en: {
    close: "Close",
    chargeTarget: "Tonight's charge target",
    onTrack: "on track",
    need: (k: string) => `need ${k} kWh`,
    barAria: (cur: string, tgt: string) => `Battery at ${cur}%, target ${tgt}%`,
    target: (t: string) => `target ${t}%`,
    nightReserve: "Night reserve",
    yourSetting: "Your setting:",
    advice: "Advice:",
    carry: "carry",
    usualPlan: (p: string) => `(usual plan ${p}%)`,
    adviceOnly: "Advice only — this never changes your settings.",
    houseLoad: "House load",
    houseLoadHint: "what your home is using now",
    houseLoadTitle: "Everything your home is drawing right now, from solar, battery and the grid combined.",
    grid: "Grid",
    fromGrid: "from the grid",
    toGrid: "to the grid",
    gridTitle: "Power flowing in from the grid (buying) or back out to it (selling).",
    solar: "Solar",
    fromPanels: "from your panels",
    battery: "Battery",
    seeEach: "see each battery →",
    powering: "powering the house",
    charging: "charging up",
    batteryTitleDetail: "Power leaving the battery to run the house, or going in to charge it — click to see each battery.",
    batteryTitle: "Power leaving the battery to run the house, or going in to charge it.",
    homeUse: "Home use",
    exclCar: "excluding the car",
    homeUseTitle: "What the home uses, not counting car charging.",
    controller: "Controller",
    targetSoc: (t: number) => ` · target SoC ${t}%`,
    plan: "plan:",
    aiTag: "Phrased by AI from the system's own decision — the numbers are the real ones.",
    dataStatus: "Data status",
    dataStatusTitle: "Whether each piece of live data is current.",
    dataQualityTitle: "How fresh and complete the data behind the plan is.",
    perTowerPower: "Battery power — per tower",
    perTower: "Battery — per tower",
  },
});

function ChargeTarget({ n }: { n: ChargeNeed }) {
  return (
    <section className="charge-need" data-testid="charge-need">
      <div className="override-head">
        <span className="metric-label">{HOME_DETAIL.chargeTarget}</span>
        <span
          className={`badge ${n.on_track ? "badge-live" : "badge-amber"}`}
          data-testid="charge-need-status"
        >
          {n.on_track ? HOME_DETAIL.onTrack : HOME_DETAIL.need(n.deficit_kwh.toFixed(1))}
        </span>
      </div>
      <div
        className="charge-bar"
        role="img"
        aria-label={HOME_DETAIL.barAria(n.current_soc_pct.toFixed(0), n.target_soc_pct.toFixed(0))}
      >
        <div className="charge-bar-fill" style={{ width: `${n.current_soc_pct}%` }} />
        <div
          className="charge-bar-target"
          // Clamp so the 2px marker stays visible inside the clipped bar at a 100% target.
          style={{ left: `min(${n.target_soc_pct}%, calc(100% - 2px))` }}
          title={HOME_DETAIL.target(n.target_soc_pct.toFixed(0))}
        />
      </div>
      <p className="plan-reason" data-testid="charge-need-reason">
        {n.reason}
      </p>
    </section>
  );
}

/** Advice-only night reserve (B-67 / #74) — shown next to the configured buffer; never applied. */
function NightReserveAdvice({ advice }: { advice: ReserveAdvice }) {
  return (
    <section className="charge-need reserve-advice" data-testid="reserve-advice">
      <div className="override-head">
        <span className="metric-label">{HOME_DETAIL.nightReserve}</span>
        {advice.label && (
          <span className="badge badge-amber" data-testid="reserve-advice-label">
            {advice.label}
          </span>
        )}
      </div>
      <p className="reserve-advice-row" data-testid="reserve-advice-current">
        {HOME_DETAIL.yourSetting}{" "}
        <strong>{advice.current_night_reserve_kwh.toFixed(1)} kWh</strong>
        {" · "}
        {HOME_DETAIL.advice} <strong>{advice.recommended_soc_pct.toFixed(0)}%</strong>{" "}
        {HOME_DETAIL.carry}
        {advice.recommended_soc_pct !== advice.current_target_soc_pct && (
          <span className="reserve-advice-delta">
            {" "}
            {HOME_DETAIL.usualPlan(advice.current_target_soc_pct.toFixed(0))}
          </span>
        )}
      </p>
      <p className="plan-reason" data-testid="reserve-advice-reason">
        {advice.reason}
      </p>
      <p className="advisor-hint">{HOME_DETAIL.adviceOnly}</p>
    </section>
  );
}

/** EMS-42: winter does not use night_reserve_kwh — explain instead of summer advice. */
function NightReserveWinterNote() {
  return (
    <section className="charge-need reserve-advice" data-testid="reserve-advice-winter">
      <div className="override-head">
        <span className="metric-label">{HOME_NIGHT_RESERVE.winterCardLabel}</span>
        <span className="badge badge-amber" data-testid="reserve-advice-winter-badge">
          {HOME_NIGHT_RESERVE.winterCardBadge}
        </span>
      </div>
      <p className="plan-reason" data-testid="reserve-advice-winter-reason">
        {HOME_NIGHT_RESERVE.winterInactiveExplainer}
      </p>
    </section>
  );
}


// Discovery payload shape from GET /api/auth (identity mode) — see docs/superpowers/specs/
// 2026-07-17-auth-users-roles-design.md §5. `null` until the first fetch resolves. `user` (auth
// slice 2 web) carries the signed-in principal's role, which drives both the admin panel
// (Settings → Access & security) and reader read-only mode (`canOperate` below) — `null` when
// unauthenticated.
type AuthState = {
  required: boolean;
  authenticated: boolean;
  onboarding_needed: boolean;
  shared_token_required: boolean;
  user: { username: string; role: string; language?: string | null } | null;
} | null;

// Invite-accept route (auth slice 2 web, design §7): `/#/accept-invite?code=<raw>` must be
// reachable while logged out. Checked directly against the raw hash rather than through
// `routeFromHash`/`Route` (below), which only models the five authenticated app views and would
// otherwise fold an unrecognised hash into the dashboard fallback.
function isAcceptInviteHash(hash: string): boolean {
  return /^#\/?accept-invite(\?|$)/.test(hash);
}

// Which signed-in user's profile language has been adopted (see App). Module-level on purpose.
const adoptedProfileFor: { user: string | null } = { user: null };

/** The Hemelband: the dashboard hero is itself a strip of sky that follows the sun at home
 *  (night, dawn, day, dusk; /api/sky with a clock fallback). Its own component so the sky is only
 *  fetched once the user is signed in. */
function HeroSkySection(
  { tone, band, children }: { tone: string; band: string; children: React.ReactNode },
) {
  const phase = useSkyPhase();
  return (
    <section
      className={`hero energy-hero sky-band-${phase} home-${tone} band-${band}`}
      data-testid="home-state"
      data-density-kind="hero"
      data-tone={tone}
      data-band={band}
      data-sky={phase}
    >
      {children}
    </section>
  );
}

export function App() {
  // Auth gate (Task 10). Kept as plain hooks at the top, unconditionally called on every render —
  // the gating itself happens ONLY in the final JSX below (never via an early `return` mid-function),
  // because every other hook in this component is declared further down: an early return here would
  // make this component call a different NUMBER of hooks between the "gated" renders (auth
  // unresolved/onboarding/login) and the "app" render (all hooks below reached) — a Rules-of-Hooks
  // violation ("Rendered more hooks than during the previous render") that would throw exactly when
  // onboarding/login completes and the app tries to render for the first time.
  const [auth, setAuth] = useState<AuthState>(null);
  const refreshAuth = useCallback(async () => {
    try {
      const r = await apiFetch("/api/auth");
      setAuth(await r.json());
    } catch {
      /* leave auth as-is; the next poll tick or user action can retry */
    }
  }, []);
  useEffect(() => {
    refreshAuth();
  }, [refreshAuth]);
  // #295: after an interactive login (or first-admin onboarding) open the guided setup once, but
  // only while its checklist is not complete. Page loads with a remembered session never redirect.
  const justLoggedInRef = useRef(false);
  const onInteractiveLogin = useCallback(async () => {
    justLoggedInRef.current = true;
    await refreshAuth();
  }, [refreshAuth]);
  useEffect(() => {
    if (!auth?.authenticated || !justLoggedInRef.current) return;
    justLoggedInRef.current = false;
    let alive = true;
    void (async () => {
      try {
        const r = await apiFetch("/api/setup/checklist");
        if (!r.ok || !alive) return;
        const checklist = (await r.json()) as SetupChecklistLike;
        const open = shouldAutoOpenSetup({
          justLoggedIn: true,
          role: auth.user?.role ?? null,
          checklist,
          alreadyOpenedThisSession: readSessionFlag(SETUP_AUTO_OPENED_KEY),
        });
        if (open && alive) {
          writeSessionFlag(SETUP_AUTO_OPENED_KEY, true);
          writeSessionFlag(SETUP_FOCUS_KEY, true);
          navigate("setup");
        }
      } catch {
        /* the dashboard is a fine landing page when the checklist can't load */
      }
    })();
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [auth?.authenticated]);
  // UI language: adopt the signed-in user's saved profile language (SPEC §9.1) once per signed-in
  // user — never on later auth refreshes, because a switch remounts the app (open edits would be
  // lost). Same-device changes go through Profile → setLang directly. The ref lives at module
  // level so it survives the remount the adoption itself triggers.
  const { s, setLang, lang } = useI18n();
  const profileLang = auth?.user?.language;
  const username = auth?.user?.username ?? null;
  useEffect(() => {
    if (username == null || adoptedProfileFor.user === username) return;
    adoptedProfileFor.user = username;
    if (isLang(profileLang) && profileLang !== lang) void setLang(profileLang, { adopt: true });
  }, [username, profileLang, lang, setLang]);
  // Central 401 handler (Task 11): apiFetch already clears the (now-invalid) token on any 401 —
  // this just re-resolves auth, which falls back to <Login/> once `auth.authenticated` flips false.
  useEffect(() => {
    setUnauthorizedHandler(() => refreshAuth());
    return () => setUnauthorizedHandler(null);
  }, [refreshAuth]);

  const [status, setStatus] = useState<Status | null>(null);
  const [freshness, setFreshness] = useState<FreshnessMap | null>(null);
  const [deviceHealth, setDeviceHealth] = useState<DeviceHealth | null>(null);
  const [firstWeek,setFirstWeek]=useState<number>();
  const [exportChange, setExportChange] = useState<ExportChange | null>(null);
  const [dayPlanStale, setDayPlanStale] = useState(true);
  const [dayStoryStale, setDayStoryStale] = useState(true);
  const [story, setStory] = useState<EnergyStoryData | null>(null);
  const [batteryPlan, setBatteryPlan] = useState<
    BatteryPlanData | null
  >(null);
  const [strategy, setStrategy] = useState<Strategy | null>(null);
  const [settingsRevision, setSettingsRevision] = useState(0);
  const [controlOpen, setControlOpen] = useState(false);
  const [dayVisit, setDayVisit] = useState(0);
  const [controlRevision, setControlRevision] = useState(0);
  const [liveControl, setLiveControl] = useState<LiveControl>({});
  const [battery, setBattery] = useState<Battery | null>(null);
  // Which per-tower breakdown is open (if any): "soc" from the Battery level tile, "power" from the
  // Battery (power) tile. Both open the same modal, emphasising the metric you clicked.
  const [batteryDetail, setBatteryDetail] = useState<"soc" | "power" | null>(null);
  const [decision, setDecision] = useState<Decision | null>(null);
  const [alertsData, setAlertsData] = useState<AlertsResp | null>(null);
  const [chargeNeed, setChargeNeed] = useState<ChargeNeed | null>(null);
  const [reserveAdvice, setReserveAdvice] = useState<ReserveAdvice | null>(null);
  // B-03b: MEASURED (from /api/finance), not a plan estimate — null until the first successful
  // fetch (OutcomeTiles show "—" / measuring; a later failure keeps the last-known value,
  // same best-effort convention as the other polled cards below).
  const [savedToday, setSavedToday] = useState<SavedToday | null>(null);
  // Money-first Home: measured € paid for grid energy today (same /api/finance day call).
  const [gridCostToday, setGridCostToday] = useState<number | null>(null);
  // "Jouw zet vandaag": cheapest window for a flexible appliance run (advice only).
  const todaysMove = useTodaysMove();
  const [weekAnswer,setWeekAnswer] = useState<import("./RecentWeek").Day>();
  const prices = usePrices();
  const personal = usePersonalAdvice(prices?.personal_day);
  const [report, setReport] = useState<Report | null>(null);
  const emptyFreshness = (): TileFreshness => ({ updatedAt: null, stale: true });
  const [tileFreshness, setTileFreshness] = useState({
    report: emptyFreshness(), status: emptyFreshness(), finance: emptyFreshness(),
  });
  const batteryFreshness = useRef<string | null>(null);
  // True while the latest poll concluded EMS is unreachable — blocks late fills of stale alerts/hero.
  const unreachableRef = useRef(false);
  const [error, setError] = useState<string | null>(null);
  // B-09: wall-clock of the last successful dashboard/status contact — drives "Laatst bekend".
  // Null until a successful contact (cold fail → "Laatst bekend —", never a fabricated time).
  const [lastReachableAt, setLastReachableAt] = useState<number | null>(null);
  const [route, setRoute] = useState<Route>(() => routeFromHash(window.location.hash));
  const view = route.view;
  useEffect(()=>{ if(view!=="chat" && view!=="day")setWeekAnswer(undefined); },[view]);
  // Insights owns its selected period. Do not poll Today's monthly summary in parallel.
  const money = useMoneySummary(view === "dashboard" && !!auth?.authenticated);
  const manageTab = route.tab;
  // Activity shares the existing audit route and its history, permissions and filters.
  const navSection = view === "trading" || view === "opportunities" ? "insights"
    : view === "setup" ? "manage"
    : view === "manage" && manageTab === "audit" ? "day" : view;
  const [guide, setGuide] = useState<GuidePage | null>(null);
  const carDraft = useRef(false);
  const markDraft = useCallback((dirty:boolean)=>{carDraft.current=dirty},[]);
  const mayLeaveCar = (destination:ViewName) => {
    if (!carDraft.current || destination==="car") return true;
    if (!window.confirm(tr("Je wijzigingen bij Auto verwerpen?", "Discard your changes in Car?"))) return false;
    carDraft.current=false;
    return true;
  };
  const [carSummary, setCarSummary] = useState<CarPlanResp | null>(null);
  const nextTrip = !error && carSummary?.enabled && !carSummary.skip_today?.active && !carSummary.needs_anchor && !carSummary.paused_for_away && carSummary.soc && !carSummary.soc.stale
    ? carSummary.plan?.deadlines[0] : undefined;
  const planRef = useRef<HTMLDivElement>(null);
  const todayRef = useRef<HTMLDivElement>(null);
  function jumpTo(target: HTMLDivElement | null) {
    target?.focus({ preventScroll: true });
    target?.scrollIntoView({ block: "start" });
  }
  // Which Settings section the hash asked to open (#manage/settings/<id>). Seeded from the URL so
  // a reload or a copied link opens that section. Reset whenever navigate() is called without one,
  // so a plain nav click never leaves a stale section behind. The hashchange listener keeps this
  // in step with back/forward.
  const settingsGuard = useRef<null | ((hash: string) => boolean)>(null);
  const [settingsSection, setSettingsSection] = useState<string | undefined>(() =>
    settingsSectionFromHash(window.location.hash),
  );
  const [homeMoreOpen, setHomeMoreOpen] = useState<boolean>(() => {
    try {
      return localStorage.getItem("ems.dash.homeMoreOpen") === "1";
    } catch {
      return false;
    }
  });
  // The demo-home nudge dismisses for the session only (sessionStorage) — gone for this visit, back
  // next time, so it can't be permanently lost while the app is still running on demo data.
  const [demoDismissed, setDemoDismissed] = useState<boolean>(() => {
    try {
      return sessionStorage.getItem("ems.demoCtaDismissed") === "1";
    } catch {
      return false;
    }
  });
  // Seed from the localStorage cache so the first paint matches the saved theme (no flash);
  // the fetch below reconciles with the server's canonical value.
  const [theme, setTheme] = useState<Theme>(readStoredTheme);
  const [exportModelBanner, setExportModelBanner] = useState<ExportModelBannerValues | null>(null);
  const [away, setAway] = useState<AwayStatus | null>(null);
  // While a strategy write is in flight, suppress the background poll's strategy update so the
  // optimistic selection doesn't flicker back to the old value mid-request.
  const strategyPending = useRef(false);

  useEffect(() => {
    let alive = true;
    apiFetch("/api/settings")
      .then((r) => (r.ok ? r.json() : null))
      .then((b) => {
        if (!alive || !b?.values) return;
        if (b.values["ui.theme"]) setTheme(b.values["ui.theme"] as Theme);
        setExportModelBanner(exportModelFromSettingsValues(b.values));
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, []);
  useEffect(() => {
    const onHash = () => {
      if (settingsGuard.current && !settingsGuard.current(window.location.hash)) return;
      const next = routeFromHash(window.location.hash);
      if (!mayLeaveCar(next.view)) {
        window.history.replaceState(null,"","#car");
        return;
      }
      setRoute(next);
      setSettingsSection(settingsSectionFromHash(window.location.hash));
    };
    // hashchange covers location.hash writes; popstate covers browser back/forward when the
    // traversal only updates the session history entry.
    window.addEventListener("hashchange", onHash);
    window.addEventListener("popstate", onHash);
    return () => {
      window.removeEventListener("hashchange", onHash);
      window.removeEventListener("popstate", onHash);
    };
  }, []);
  // Keep <html data-theme> in sync and cache the choice for the next load's first paint.
  useEffect(() => {
    storeTheme(theme);
    return applyTheme(theme);
  }, [theme]);

  // The day report is deliberately low-frequency: calculating it touches historical storage.
  // Its last successful value remains useful, while /api/freshness supplies the later stale signal.
  useEffect(() => {
    let alive = true;
    // Merge: keep the calm-dashboard's tile-freshness tracking, but route through apiFetch so the
    // read carries the bearer token / central 401 handling (auth slice 1).
    apiFetch("/api/report?period=day")
      .then((r) => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json(); })
      .then((v: Report) => { if (alive) {
        setReport(v);
        setTileFreshness((current) => ({ ...current, report: { updatedAt: Date.now(), stale: false } }));
      } })
      .catch(() => { if (alive) setTileFreshness((current) => ({
        ...current, report: { ...current.report, stale: true },
      })); });
    return () => { alive = false; };
  }, []);

  useEffect(() => {
    try {
      localStorage.setItem("ems.dash.homeMoreOpen", homeMoreOpen ? "1" : "0");
    } catch {
      /* private-mode / storage-disabled: the toggle still works in-session */
    }
  }, [homeMoreOpen]);

  function dismissDemoCta() {
    setDemoDismissed(true);
    try {
      sessionStorage.setItem("ems.demoCtaDismissed", "1");
    } catch {
      /* best-effort; the dismiss still holds in memory for this render */
    }
  }

  // Navigate to a view (and, for "manage", a sub-tab). Assigning location.hash pushes a history
  // entry when the hash changes, so back/forward round-trips. The hashchange listener re-derives
  // the route; setting state here too keeps the switch instant. `tab` defaults to "settings" so a
  // bare `navigate("manage")` opens the Settings sub-tab and the hash stays #manage. `section`
  // deep-links a Settings section (`#manage/settings/<id>`, e.g. "planner", "ev"); omitting it
  // clears any section a previous deep-link left pending.
  // The Home money card opens Insights on the month it summarises; other entries start on "day".
  const [insightsPeriod, setInsightsPeriod] = useState<InsightsPeriod>("day");

  function navigate(next: ViewName, tab: ManageTab = "settings", section?: string) {
    if (!mayLeaveCar(next)) return;
    if (settingsGuard.current && !settingsGuard.current("#" + serialiseAppHash(next, tab, section))) return;
    // A link from a low dashboard card must not land halfway down the destination.
    if (next !== view || next === "day") window.scrollTo(0, 0);
    if (next === "day" && view === "day") setDayVisit(v => v + 1);
    if (next === "insights" && view !== "insights") setInsightsPeriod("day");
    const hash = serialiseAppHash(next, next === "manage" ? tab : "settings", section);
    if (window.location.hash.replace(/^#\/?/, "") !== hash) {
      window.location.hash = hash;
    }
    setRoute({ view: next, tab: next === "manage" ? tab : route.tab });
    setSettingsSection(next === "manage" && tab === "settings" ? section : undefined);
  }

  useEffect(() => {
    // Only poll the dashboard endpoints while the dashboard is visible — Settings has no need
    // for them and System runs its own poll. Avoids wasted load and a cross-tab error banner.
    if (view !== "dashboard" && view !== "day") return;
    let alive = true;
    async function getJson(url: string, init?: RequestInit) {
      // Global 401 handler (Task 11): apiFetch clears the (now-invalid) token and notifies the
      // central handler (registered above), which re-resolves auth and falls back to <Login/>.
      const r = await apiFetch(url, init);
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      return r.json();
    }
    function fill<T>(url: string, apply: (v: T) => void) {
      getJson(url).then((v) => { if (alive) apply(v as T); }).catch(() => undefined);
    }
    // Liveness hinges on the snapshot and /api/status: only when both fail the banner shows.
    const applyCore = (value: {
      status: Status;
      freshness: FreshnessMap;
      alerts: AlertsResp;
      device_health?: DeviceHealth | null;
      away?: AwayStatus | null;
      export_change?: ExportChange | null; appearance?:Appearance; first_week_day?:number;
    }) => {
      unreachableRef.current = false;
      setAway(value.away ?? null);
      setExportChange(value.export_change ?? null);receiveArt(value.appearance);setFirstWeek(value.first_week_day);
      setStatus(value.status);
      setFreshness(value.freshness);
      batteryFreshness.current = value.freshness.battery ?? null;
      setAlertsData(value.alerts);
      if (value.device_health) setDeviceHealth(value.device_health);
      setError(null);
      setLastReachableAt(Date.now());
      setTileFreshness((current) => ({
        ...current,
        status: { updatedAt: Date.now(), stale: batteryFreshness.current === "stale" },
      }));
      if (value.freshness.battery === "stale" || value.freshness.battery === "missing") {
        setTileFreshness((current) => ({ ...current, status: { ...current.status, stale: true } }));
      }
    };
    // Older EMS servers do not expose the snapshot yet; retain the proven fan-out path.
    function snapshotFailed(snapshotError?: unknown) {
      getJson("/api/status")
        .then((v) => {
          if (alive) {
            unreachableRef.current = false;
            setStatus(v);
            setError(null);
            setLastReachableAt(Date.now());
          }
        })
        .catch((e) => { if (alive) {
          unreachableRef.current = true;
          setError(String(e ?? snapshotError));
          // Cold fail: leave lastReachableAt null → "Laatst bekend —" (never invent a time).
          // Demote stale live state so old alerts/hero aren't shown as current under the banner.
          setStatus(null);
          setAlertsData(null);
          setDecision(null);
          setTileFreshness((current) => ({ ...current, status: { ...current.status, stale: true } }));
        } });
      fill("/api/freshness", (value: FreshnessMap) => {
        setFreshness(value);
        batteryFreshness.current = value.battery ?? null;
      });
      fill("/api/device-health", (value: DeviceHealth) => setDeviceHealth(value));
      // Older servers / snapshot-unavailable: still fan out /api/alerts. Skip applying if
      // status also failed (unreachable) so stale alerts never sit under the outage banner.
      fill("/api/alerts", (value: AlertsResp) => {
        if (!unreachableRef.current) setAlertsData(value);
      });
    }
    // Every part of the dashboard: where it comes from and what to do with it.
    const parts: DashboardPart[] = [
      part("dashboard", "/api/dashboard", applyCore, snapshotFailed),
      part("story", "/api/energy-story?window=next",
        (v: EnergyStoryData) => { setStory(v); setDayStoryStale(false); }, () => setDayStoryStale(true)),
      part("plan", "/api/battery-plan",
        (v: BatteryPlanData) => { setBatteryPlan(v); setDayPlanStale(false); }, () => setDayPlanStale(true)),
      part("strategy", "/api/strategy", (v: Strategy) => { if (!strategyPending.current) setStrategy(v); }),
      part("battery", "/api/battery", setBattery),
      part("decision", "/api/decision", (v: Decision) => {
        if (!unreachableRef.current) setDecision(v);
      }),
      // B-03b: the measured figure, not the old plan-estimate tile — never a fake €0.00. finance's
      // totals.saved_eur is null until a day of prices has been recorded, in which case OutcomeTiles
      // show measuring (—) instead of inventing a number.
      part(
        "finance",
        () => `/api/finance?period=day&date=${todayStr()}`,
        (v: { totals?: { saved_eur: number | null; grid_cost_eur?: number | null; baseline_cost_eur?: number | null; battery_cost_eur?: number | null } }) => {
          const eurVal = v?.totals?.saved_eur;
          setGridCostToday(v?.totals?.grid_cost_eur ?? null);
          setSavedToday(eurVal == null ? { status: "measuring" } : { status: "measured", eur: eurVal, baseline:v.totals?.baseline_cost_eur, wear:v.totals?.battery_cost_eur });
          setTileFreshness((current) => ({
            ...current,
            finance: eurVal == null ? current.finance : { updatedAt: Date.now(), stale: false },
          }));
        },
        () => setTileFreshness((current) => ({ ...current, finance: { ...current.finance, stale: true } })),
      ),
      part(
        "charge_need",
        "/api/charge-need",
        (v: ChargeNeed) => setChargeNeed(isUsableChargeNeed(v) ? v : null),
        () => setChargeNeed(null),
      ),
      part(
        "reserve",
        "/api/advisor/reserve",
        (v: { advice?: ReserveAdvice | null }) => {
          const a = v?.advice;
          setReserveAdvice(
            a &&
              typeof a.recommended_soc_pct === "number" &&
              typeof a.current_night_reserve_kwh === "number" &&
              typeof a.reason === "string"
              ? a
              : null,
          );
        },
        () => setReserveAdvice(null),
      ),
      part("override", "/api/override",
        (v: object) => setLiveControl((live) => ({ ...live, override: { ...v } }))),
      part("must_charge", "/api/override/must-charge",
        (v: object) => setLiveControl((live) => ({ ...live, mustCharge: { ...v } }))),
    ];
    // First visit: each card fills as its own endpoint resolves, so a slow one never blocks the
    // rest. After that one request brings every part that changed.
    const refresh = dashboardRefresh(parts, { getJson, day: todayStr, alive: () => alive });
    const stop = pollVisible(refresh, POLL_MS);
    return () => {
      alive = false;
      stop();
    };
  }, [view, controlRevision]);

  // B-09 / #369 NAV-03: same /api/dashboard → /api/status liveness check on non-dashboard views
  // so the unreachable banner is not dashboard-only. Dashboard keeps the full poll above unchanged.
  useEffect(() => {
    if (view === "dashboard" || view === "day") return;
    let alive = true;
    async function getJson(url: string) {
      const r = await apiFetch(url);
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      return r.json();
    }
    function touchReachability() {
      const applyCore = (value: {
        status: Status;
        freshness: FreshnessMap;
        alerts: AlertsResp;
        device_health?: DeviceHealth | null;
        away?: AwayStatus | null;
        export_change?: ExportChange | null; appearance?:Appearance; first_week_day?:number;
      }) => {
        unreachableRef.current = false;
        setAway(value.away ?? null);
        setExportChange(value.export_change ?? null);receiveArt(value.appearance);setFirstWeek(value.first_week_day);
        setStatus(value.status);
        setFreshness(value.freshness);
        batteryFreshness.current = value.freshness.battery ?? null;
        setAlertsData(value.alerts);
        if (value.device_health) setDeviceHealth(value.device_health);
        setError(null);
        setLastReachableAt(Date.now());
        setTileFreshness((current) => ({
          ...current,
          status: { updatedAt: Date.now(), stale: batteryFreshness.current === "stale" },
        }));
        if (value.freshness.battery === "stale" || value.freshness.battery === "missing") {
          setTileFreshness((current) => ({ ...current, status: { ...current.status, stale: true } }));
        }
      };
      getJson("/api/dashboard")
        .then((value: {
          status: Status;
          freshness: FreshnessMap;
          alerts: AlertsResp;
          device_health?: DeviceHealth | null;
          away?: AwayStatus | null;
          export_change?: ExportChange | null; appearance?:Appearance; first_week_day?:number;
        }) => {
          if (!alive) return;
          applyCore(value);
        })
        .catch(() => {
          getJson("/api/status")
            .then((v) => {
              if (!alive) return;
              unreachableRef.current = false;
              setStatus(v);
              setError(null);
              setLastReachableAt(Date.now());
            })
            .catch((e) => {
              if (!alive) return;
              unreachableRef.current = true;
              setError(String(e ?? "unreachable"));
              setStatus(null);
              setAlertsData(null);
              setDecision(null);
              setTileFreshness((current) => ({ ...current, status: { ...current.status, stale: true } }));
            });
        });
    }
    const stop = pollVisible(touchReachability, POLL_MS);
    return () => {
      alive = false;
      stop();
    };
  }, [view]);

  // Save a strategy setting live: apply an optimistic patch (instant, self-consistent card), POST
  // it, then reconcile from the server — reverting if the write fails. The pending guard stops the
  // 5 s poll clobbering the change mid-flight.
  // The season strategy sits at the top of Beheer → Instellingen (dashboard redesign 2026-12-13).
  // The dashboard poll is off there, so load it (and the battery floor it shows) on arrival —
  // also when Beheer is opened directly by URL.
  useEffect(() => {
    if (view !== "manage" || manageTab !== "settings") return;
    let alive = true;
    const load = () => {
      for (const [url, apply] of [
        ["/api/strategy", (v: unknown) => { if (!strategyPending.current) setStrategy(v as Strategy); }],
        ["/api/battery", (v: unknown) => setBattery(v as Battery)],
        // The same snapshot the dashboard reads, so Beheer and Vandaag never disagree on SoC.
        ["/api/dashboard", (v: unknown) => {
          const st = (v as { status?: Status }).status;
          if (st) setStatus(st);
        }],
      ] as const) {
        apiFetch(url)
          .then((r) => (r.ok ? r.json() : null))
          .then((v) => { if (alive && v) apply(v); })
          .catch(() => { /* the card simply stays hidden; Settings still shows the same fields */ });
      }
    };
    const stop = pollVisible(load, POLL_MS);
    return () => {
      alive = false;
      stop();
    };
  }, [view, manageTab]);

  async function patchStrategy(body: Record<string, unknown>, optimistic: Partial<Strategy>) {
    const prev = strategy;
    strategyPending.current = true;
    setStrategy((s) => (s ? { ...s, ...optimistic } : s));
    try {
      const res = await apiFetch("/api/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const r = await apiFetch("/api/strategy");
      if (r.ok) setStrategy(await r.json());
      else setStrategy(prev);
      // Settings below the card holds its own copy of strategy.mode: remount it so it re-reads.
      setSettingsRevision((n) => n + 1);
      // Drops a dashboard refresh that started before the change and still holds the old strategy.
      setControlRevision((n) => n + 1);
    } catch {
      setStrategy(prev); // revert on any failure
    } finally {
      strategyPending.current = false;
    }
  }

  function setStrategyMode(mode: string) {
    // A forced mode runs that season; auto keeps the current season until the refetch confirms.
    const optimistic: Partial<Strategy> = { mode, auto: mode === "auto" };
    if (mode !== "auto") optimistic.active = mode;
    return patchStrategy({ "strategy.mode": mode }, optimistic);
  }

  function setGridTopup(on: boolean) {
    return patchStrategy({ "strategy.summer_grid_topup": on }, { grid_topup: on });
  }

  // The battery tile opens a per-tower breakdown only when there's a cluster to break down.
  const batteryHasDetail = !!(battery && (battery.aggregate || battery.towers.length > 0));

  // --- Hero synthesis (B-32 + B-96): one verdict, one plain sentence, one act-line. ------------
  const home = decision?.home_state ?? null;
  const summary = report ? homeSummary(report.scores) : null;
  // B-68: the plan-confidence score rides on the already-polled /api/battery-plan response — no
  // extra fetch. Calm stays calm: the reason sub-line only renders when confidence isn't high.
  const confidence = batteryPlan?.confidence ?? null;
  // B-96: one human sentence only — planner jargon stays under Waarom? / DecisionReasonDetails.
  // F-13 (#313): a manual override always wins the hero verdict/tone — the fail-safe copy would
  // otherwise mask "You're in manual control" when both are true at once.
  const priceFallbackActive =
    alertsData?.data_quality === "price_fallback" && !decision?.override_active;
  const synthesis = buildHeroSynthesis({
    currentReason: batteryPlan?.current_reason,
    onTrackMessage: story?.on_track?.message,
    scoreSummary: summary?.text,
    priceFallback: priceFallbackActive,
    expectedTodayEur: money?.expectedToday ?? null,
  });
  const heroTone = priceFallbackActive ? "watching" : (home?.tone ?? "watching");
  // Hemelband (dashboard redesign phase 2): ring, control pill and one of six designed states.
  const control = useMemo(() => controlState(liveControl), [liveControl]);
  const flows = status ? currentFlows(status, freshness) : null;
  const batteryFlow = flows?.battery ?? null;
  const liveHeadline = home && /running the house/i.test(home.headline) && !home.simulated
    ? measuredTitle(batteryFlow) : home ? homeHeadlineNl(home.headline) : "";
  const goal = dayPlanStale || !control.chargeActive ? null : batteryPlan?.graph?.charge_goal;
  const controlMode: ControlMode = control.chargeActive
    ? { kind: "charge", targetSoc: control.chargeTarget ?? 0 }
    : control.holdActive
      ? { kind: "hold", secondsLeft: control.holdSecondsLeft }
      : control.overrideActive || decision?.override_active
        ? { kind: "manual" }
        : { kind: "auto" };
  const band = bandState({
    batteryReachable: status?.battery_reachable,
    dataQuality: alertsData?.data_quality,
    manual: controlMode.kind !== "auto",
    // First day only on a real plan with no recorded SoC yet; a fallback plan (no projection,
    // incomplete prices) also has an empty graph and must not read as day one.
    hasHistory: !(
      batteryPlan
      && ["on_track", "needs_topup", "behind_target"].includes(batteryPlan.status)
      && (batteryPlan.graph?.actual_soc?.length ?? 1) === 0
    ),
  });
  // The plan's promise only holds while the plan runs: not during a manual hold or charge.
  const ringCaption = band === "ok"
    ? enoughUntilLabel(batteryPlan?.enough_until, new Date())
    : null;
  // B-98 fix: confidence reason under the chip is Dutch-mapped; hide unmapped EN API copy.
  const confidenceReasonNl = confidence?.reasons?.[0]
    ? homeConfidenceReasonNl(confidence.reasons[0])
    : null;
  const confidenceTitleNl = confidence
    ? confidence.reasons
        .map((r) => homeConfidenceReasonNl(r))
        .filter((r): r is string => !!r)
        .join(" ")
    : "";
  // B-95: one evening-peak surface — covered → hero trust-marker; at-risk → risk banner
  // only (strip the API's discharge-based "covers" chip so it never stacks with amber).
  const eveningPeakCoverage = batteryPlan?.evening_peak_coverage;
  const eveningPeakCovered = isEveningPeakCovered(eveningPeakCoverage?.probability);
  const trustMarkers = applyEveningPeakTrustMarkerPolicy(
    (story?.trust_markers ?? []).filter(
      (marker) =>
        !(story?.on_track?.status === "behind" && marker === "No grid top-up needed"),
    ),
    eveningPeakCoverage,
    { injectCoveredMarker: !!home && eveningPeakCovered },
  );
  // Hero owns the covered marker whenever the hero section can render (home present).
  const heroOwnsEveningPeakMarker = !!home && eveningPeakCovered;

  // "Do I need to act?" — answered explicitly. Nothing to do unless an override is running, the
  // system is on unsafe data (self-use failsafe), or a warning/critical alert is live. Info
  // notes (e.g. watch-only) are calm by design and never raise the act line. Never claim
  // "safe mode" without a confirmed AUTO (B-09 / #73).
  const alerts = alertsData?.alerts ?? [];
  const topActionable = [...alerts]
    .filter((a) => a.severity === "warning" || a.severity === "critical")
    .sort((a, b) => (SEVERITY_RANK[b.severity] ?? 0) - (SEVERITY_RANK[a.severity] ?? 0))[0];
  const actLine: { text: string; calm: boolean } = decision?.override_active
    ? { text: HOME_ACT.override, calm: false }
    : alertsData?.data_quality === "unsafe"
      ? {
          text: HOME_ACT.unsafe,
          calm: false,
        }
      : priceFallbackActive
        ? { text: HOME_ACT.priceFallback, calm: false }
        : topActionable
          ? { text: topActionable.action || topActionable.message, calm: false }
          : { text: HOME_ACT.calm, calm: true };

  const confidenceBadge = confidence && (
    <span
      className={`badge confidence-chip confidence-${confidence.level}`}
      data-testid="confidence-chip"
      data-density-kind="badge"
      data-level={confidence.level}
      title={confidenceTitleNl || undefined}
    >
      {CONFIDENCE_CHIP_LABEL[confidence.level]}
    </span>
  );

  // B-57: on demo/mock data, a persistent friendly nudge into real onboarding (Settings opens on
  // the Connection section by default). Dismissible for the session; back on next visit.
  const demoActive = !!home?.simulated && !demoDismissed;
  const writingChip = liveWritingChip(status, decision?.reason ?? null);
  const demo = status?.dev_mode === "mock" && writingChip.state !== "yes";
  const visibleAlerts = alertsData?.alerts.filter(a=>!(demo && a.key==="dry_run_active" && a.severity==="info")) ?? [];

  // Auth gate (Task 10). Placed here — AFTER every hook above has already been called
  // unconditionally on every render — rather than at the top of the component: an early return
  // BEFORE the rest of this component's hooks would make React call a different number of hooks
  // between the gated renders and the first "app" render, which throws (Rules of Hooks). Putting
  // the branch here, once all hooks are done, is the safe equivalent.
  if (auth === null) return null; // splash while the first GET /api/auth is in flight
  if (auth.onboarding_needed) {
    return (
      <Onboarding sharedTokenRequired={auth.shared_token_required} onDone={onInteractiveLogin} />
    );
  }
  // Reachable while logged out (BEFORE the login gate below), like Onboarding — but onboarding
  // still wins when both are true (a fresh install has no invites to accept yet anyway).
  if (isAcceptInviteHash(window.location.hash)) {
    return <AcceptInvite onDone={refreshAuth} />;
  }
  if (!auth.authenticated) return <Login onDone={onInteractiveLogin} />;

  // Reader read-only mode + admin panel gating (auth slice 2 web, design §7): a reader gets every
  // OPERATE control hidden/disabled (mirrors the API's 403); an admin additionally sees the
  // Settings → Access & security panel. An unknown/missing role defaults to `canOperate: true` —
  // permissive, so a role-less legacy shape can't silently lock everyone out of controls that
  // worked before this slice.
  const role = auth.user?.role ?? null;
  const canOperate = role !== "reader";
  const isAdmin = role === "admin";
  // Two-role model (S1): only an admin configures. A signed-in non-admin gets no Manage tab —
  // the gear opens their own Profile (UserAccount) — and no links into Settings. Legacy
  // shared-token installs (no role) keep the single-owner behaviour. The server enforces this.
  const canManage = role === null || isAdmin;
  // #314: one chip. Idle tooltip is the latest /api/decision reason; grace copy is separate.


  // Shown under the time picker, never above it: a line that appears while someone drags through
  // the day would push the house and the picker away from under their finger.
  const previewReason = (preview: EnergyPreview) => preview.frame && band === "ok" && actLine.calm && (
    <p className="hero-synthesis" data-testid="preview-reason">
      {preview.frame.kind === "forecast" && preview.frame.action
        ? actionReason(preview.frame.action, preview.frame.price, preview.livePrice)
        : preview.frame.kind === "measured"
          ? tr("Eerder gemeten. Kies Nu om terug te gaan.", "Recorded earlier. Choose Now to return.")
          : tr("Verwachting op basis van het huidige plan.", "Forecast based on the current plan.")}
    </p>
  );

  // The dashboard has three main parts (owner, 2027-01-01): the home with what the battery will do,
  // then the day with its prices, then where the energy goes. Everything else comes after those.
  const dayParts = (
    <>
      {/* Nu/Waarom and evening-peak sit below the chart, not above it (B-101 / B-87). */}
      {/* B-97: SoC / Saved live in OutcomeTiles only — PlanStory no longer repeats them. */}
      <div ref={planRef} tabIndex={-1} className="battery-plan-section" data-testid="battery-plan-section">
      <div className="plan-heading">
        <h2>{s.nav.battery}</h2>
        <button type="button" className="btn-ghost" onClick={() => jumpTo(todayRef.current)}>{s.nav.back}</button>
      </div>
      <PriceNow prices={prices} />
      <PlanStory
        goal={goal}
        nightly={dayPlanStale || control.chargeActive || batteryPlan?.current_action === "paused" ? null : batteryPlan?.graph?.nightly}
        story={story?.window === "next" ? story : null}
        provenance={batteryPlan?.provenance}
        recentReview={story?.recent_review?.message ?? null}
        dataQuality={alertsData?.data_quality}
        nightReserveConfiguredKwh={
          nightReserveUiActive(strategy?.active)
            ? (reserveAdvice?.current_night_reserve_kwh ?? null)
            : null
        }
        nightReserveLearnedKwh={
          nightReserveUiActive(strategy?.active)
            ? (reserveAdvice?.night_demand_kwh ?? null)
            : null
        }
        buyPool={
          decision?.buy_pool
          ?? batteryPlan?.reason?.buy_pool
          ?? null
        }
        solarBasis={decision?.solar_basis ?? null}
      />
      {/* B-33 / #85: waarom voor batterij-acties + pauze/reserve (slice 1–2) — één tik, niet
          standaard open. Tekst uit battery-plan `reason` (#84), dry-run zegt "zou". */}
      <BatteryActionWhy
        currentAction={batteryPlan?.current_action}
        reason={batteryPlan?.reason as DecisionReason | undefined}
        dryRun={status?.dry_run ?? true}
        overrideActive={Boolean(decision?.override_active)}
        capBlockedAlert={alerts.some((a) => a.key === "charge_blocked_by_cap")}
      />
      {/* B-63 / #88 + B-95: risk banner only when coverage is below the covered
          threshold; covered/100% is the hero trust-marker (one surface). */}
      <EveningPeakCoverageCard
        coverage={batteryPlan?.evening_peak_coverage}
        heroOwnsCoveredMarker={heroOwnsEveningPeakMarker}
      />
      </div>
      {!error && <EnergyDestinations
        open={{
          device: () => navigate("insights"),
          grid: () => navigate("insights"),
          car: () => navigate("car"),
          battery: () => jumpTo(planRef.current),
        }}
        addPlug={canManage ? () => navigate("manage", "settings", "devices") : undefined}
      />}
    </>
  );

  return (
    <>
      <SkyBackdrop compact={view !== "dashboard"} />
      <div className={view === "dashboard" ? "app energy-dashboard" : "app"}>
      <AppNavigation current={navSection} canOperate={canOperate} canManage={canManage}
        onSelect={(key) => navigate(key)}>
        <span
          className={`badge ${writingChip.state === "yes" ? "badge-live" : "badge-dryrun"}`}
          data-testid="run-mode-badge"
          data-state={writingChip.state}
          data-cause={writingChip.cause ?? undefined}
          title={writingChip.title}
        >
          {demo ? tr("Demo · Je bedient geen apparaten","Demo · No device control") : writingChip.label}
        </span>
        {/* B-99: demote redundant "Live sensoren"; keep Demo/mock as attention. */}
        {!demo && status && showTopbarDataSource(status.dev_mode)
          && !showTopbarDataQuality(alertsData?.data_quality) && (
          <span
            className="badge badge-muted"
            data-testid="data-source"
            title={status.dev_mode === "live" ? DATA_SOURCE.live.title : DATA_SOURCE.sim.title}
          >
            {status.dev_mode === "live" ? DATA_SOURCE.live.label : DATA_SOURCE.sim.label}
          </span>
        )}
        {/* B-99: data-quality chip only when not complete (DeviceHealth covers "Alles actueel"). */}
        {alertsData && showTopbarDataQuality(alertsData.data_quality) && (
          <span
            className={`badge badge-dq dq-${alertsData.data_quality}`}
            data-testid="data-quality"
            title={
              DATA_QUALITY[alertsData.data_quality]?.title ??
              HOME_DETAIL.dataQualityTitle
            }
          >
            {DATA_QUALITY[alertsData.data_quality]?.label ?? humanize(alertsData.data_quality)}
          </span>
        )}
      </AppNavigation>

      {/* Single <main> landmark wrapping all routed view content (a11y: landmark-one-main + region).
          Plain block with no box styling, so the calm-dashboard card spacing is unchanged. */}
      <main className="app-main">

      {/* Server alerts only while reachable — never above the unreachable banner as "live". */}
      {!error && visibleAlerts.length > 0 && (
        <section className="alerts" data-testid="alerts">
          {/* Sort by severity so a control-blocking issue never sits below a watch-only note. */}
          {[...visibleAlerts]
            .sort((a, b) => (SEVERITY_RANK[b.severity] ?? 0) - (SEVERITY_RANK[a.severity] ?? 0))
            .map((a) => (
              <div
                key={a.key}
                className={`alert-item alert-${a.severity}`}
                data-severity={a.severity}
                data-testid={`alert-${a.key}`}
              >
                <span className="alert-message">
                  {a.key === "charge_blocked_by_cap" ? CHARGE_BLOCKED_BY_CAP.banner
                    : a.key === "dry_run_active" && a.severity === "info"
                    ? tr("Alleen advies. EMS stuurt de batterij niet aan.", "Advice only. EMS is not controlling the battery.") : a.message}
                </span>
                {/* B-37 / B-09 structured sub-lines — only for warning/critical. Info-level
                    notices (watch-only, dry-run) stay one calm line; their reassurance would
                    otherwise out-shout the hero's "Nothing needed from you." */}
                {a.severity !== "info" && a.ems_doing && (
                  <span className="alert-ems-doing" data-testid="alert-ems-doing">
                    {a.ems_doing}
                  </span>
                )}
                {a.severity !== "info" && a.safe && (
                  <span className="alert-safe" data-testid="alert-safe">
                    <Icon name="check" /> {a.safe}
                  </span>
                )}
                {a.severity !== "info" && a.action && (
                  <span className="alert-action" data-testid="alert-action">
                    → {a.action}
                  </span>
                )}
              </div>
            ))}
        </section>
      )}

      {/* B-09 / #73: unreachable EMS uses the same alert-item anatomy (message + failsafe +
          Laatst bekend) — never a bare "Cannot reach EMS API: …" error code. */}
      {error && (
        <section className="alerts" data-testid="error">
          <div
            className="alert-item alert-critical"
            data-severity="critical"
            data-testid="alert-ems_unreachable"
            title={error}
          >
            <span className="alert-message">{EMS_UNREACHABLE.message}</span>
            <span className="alert-ems-doing" data-testid="alert-ems-doing">
              {EMS_UNREACHABLE.ems_doing}
            </span>
            <span className="alert-action" data-testid="alert-laatst-bekend">
              {formatLaatstBekend(lastReachableAt)}
            </span>
          </div>
        </section>
      )}

      {view === "day" && <Suspense fallback={<progress/>}>
        <PersonalDay initialDay={weekAnswer?.day} chat={answer=>{setWeekAnswer(answer);navigate("chat");}} key={dayVisit} solar={dayStoryStale || error ? null : story?.recent_review?.matched_solar}
          live={measuredTitle(error ? null : batteryFlow)}
          progress={dayPlanStale || error ? null : batteryPlan?.graph?.goal_progress}
          edit={() => setControlOpen(true)} revision={controlRevision}/>
      </Suspense>}
      {(view === "day" || view === "insights") && (
        <div className="personal-links">
          {view === "insights" && <button className="btn-ghost" onClick={() => navigate("day")}><Icon name="planner"/>{s.nav.day}</button>}
          {canManage && <button className="btn-ghost" data-testid="nav-activity" onClick={() => navigate("manage","audit")}><Icon name="activity"/>{s.nav.activity}</button>}
          {view === "day" && <>
            <button className="btn-ghost" onClick={() => navigate("car")}><Icon name="car"/>{s.nav.charging}</button>
            <button className="btn-ghost" onClick={() => navigate("opportunities")}><Icon name="insights"/>{s.nav.opportunities}</button>
          </>}
        </div>
      )}
      {view === "dashboard" && !error && <VacationBanner away={away} />}

      {(view === "day" || view === "dashboard") && (
        <BatteryControlSheet
          open={controlOpen}
          onClose={() => setControlOpen(false)}
          state={control}
          // Live writes need more than dry_run off (operational, go-live): use the one flag that
          // says the battery is really steered; older servers without it fall back to dry_run.
          watchOnly={status?.live_writing != null ? !status.live_writing : (status?.dry_run ?? true)}
          canOperate={canOperate}
          reservePct={batteryPlan?.reserve_soc_pct}
          onChanged={() => setControlRevision((n) => n + 1)}
        />
      )}
      {view === "dashboard" && <div ref={todayRef} tabIndex={-1} className={!error && home ? "energy-layout" : undefined}>
      <Suspense fallback={null}>
          {!error && guide && <HomeGuide report={tileFreshness.report.stale?null:report} page={guide} change={setGuide}
            car={carSummary?.enabled ? carSummary : undefined} siteZone={carSummary?.time_zone}
            grid={flows?.grid} battery={batteryFlow} solar={flows?.solar} soc={status?.soc_pct}
            dryRun={!(status?.live_writing ?? (status?.dry_run === false))} manual={controlMode.kind !== "auto"}
            settings={canManage ? vehicle => navigate("manage", "settings", vehicle ? "ev" : "overview") : undefined}
            openCar={()=>{setGuide(null);navigate("car")}}/>}
      </Suspense>
      {!error && (
        <MyDay skipSuggestion={personal.custom || !!error || band!=="ok"} appearance={canManage?()=>navigate("manage","settings","house"):undefined} firstWeek={firstWeek} guide={()=>setGuide(firstWeek===7?"week":firstWeek&&firstWeek>=3?"today":"start")} zone={carSummary?.time_zone} usageNote={<UsageNote state={personal}/>} move={personal.custom ? null : todaysMove.move} openDay={() => navigate("day")}
          battery={batteryFlow} grid={flows?.grid} solar={flows?.solar} goal={goal}
          plan={dayPlanStale ? null : batteryPlan}
          story={dayStoryStale ? null : story}
          manual={controlMode.kind !== "auto"}
          dryRun={!(status?.live_writing ?? (status?.dry_run === false))}
          bill={savedToday?.status==="measured" ? {grid:gridCostToday,baseline:savedToday.baseline,wear:savedToday.wear} : undefined}
          measured={!tileFreshness.finance.stale && savedToday?.status === "measured" ? savedToday.eur : null}
          expected={dayPlanStale || priceFallbackActive ? null : money?.expectedToday ?? null}
          advice={<PersonalAdvice state={personal}><TodaysMove {...todaysMove} /></PersonalAdvice>}
          savings={<MoneyCard summary={money} onOpen={() => {
            navigate("insights");
            setInsightsPeriod("month");
          }} />}
          canPreview={!!status}
          compare={preview => <>
            {previewReason(preview)}
            {status && flows && <FlowComparison live={flows} meter={status} preview={preview} />}
          </>}
          moment={home && <MomentCard />}
          trip={home && !error && carSummary?.enabled ? { data:carSummary, open:()=>navigate("car"), prioritize:band==="ok" && actLine.calm } : undefined}
          main={dayParts}
          facts={
            <div className="energy-facts">
              {status && (
                <div className="plan-links">
                  <button type="button" data-testid="open-battery-plan" onClick={() => jumpTo(planRef.current)}>
                    <Icon name="battery-level" />
                    <span>{s.nav.battery}<small>{status?.soc_pct != null ? batteryPercent(status.soc_pct) + " · " : ""}{controlModeLabel(controlMode)}</small></span>
                    <Icon name="next" />
                  </button>
                  {!carSummary?.journey?.recommended && <button type="button" data-testid="open-car-plan" onClick={() => navigate("car")}>
                    <Icon name="car" />
                    <span>{s.nav.charging}<small>{nextTrip
                      ? new Date(nextTrip.ready_by).toLocaleString(locale(), {
                          weekday: "short", hour: "2-digit", minute: "2-digit", timeZone: carSummary?.time_zone,
                        }) + " · ≥" + nextTrip.min_pct + "%"
                      : s.nav.schedule}</small></span>
                    <Icon name="next" />
                  </button>}
                </div>
              )}
            </div>
          }
          house={home ? (preview, chartHere) => (
            <HeroSkySection tone={heroTone} band={band}>
              <div className="hero-control-row">
                <BatteryRing
                  socPct={preview.frame ? preview.frame.soc : status?.soc_pct}
                  reservePct={batteryPlan?.reserve_soc_pct}
                  caption={preview.frame ? (preview.frame.kind === "measured" ? tr("Gemeten", "Recorded") : tr("Verwacht", "Forecast")) : ringCaption}
                />
                <button
                  type="button"
                  className={`control-pill${controlMode.kind !== "auto" ? " control-pill-manual" : ""}`}
                  data-testid="control-pill"
                  aria-haspopup="dialog"
                  aria-label={BAND_COPY.pillAria(controlModeLabel(controlMode))}
                  onClick={() => {preview.setPlaying(false); preview.setPicked(null); setControlOpen(true);}}
                >
                  <Icon name="battery-tower" className="control-pill-icon" />
                  <span className="control-pill-mode">{controlModeLabel(controlMode)}</span>
                  <span className="control-pill-sep" aria-hidden="true">·</span>
                  <span className="control-pill-action">{BAND_COPY.control}</span>
                </button>
              </div>
              <div className="hero-band">
              <div className="hero-band-body">
              <div className="hero-verdict-row">
                <p className="hero-verdict" data-testid="hero-verdict"
                  data-live={preview.frame ? liveHeadline : undefined}>
                  <span>{preview.frame && band === "ok" && actLine.calm
                    ? measuredTitle(preview.frame.flows.battery)
                    : liveHeadline}</span>
                </p>
              </div>
              {confidence && confidence.level !== "high" && (
                <>
                  {confidenceBadge}
                  {confidenceReasonNl && <p className="hero-confidence-reason" data-testid="hero-confidence-reason">
                    {confidenceReasonNl}
                  </p>}
                </>
              )}
              {!actLine.calm && <p className="hero-act hero-act-attention" data-testid="hero-act">
                <Icon name="alert" className="hero-act-icon" />{actLine.text}
              </p>}
              {synthesis && synthesis !== actLine.text && (band !== "ok" || !actLine.calm) &&
                <p className="hero-synthesis" data-testid="hero-synthesis">{synthesis}</p>}
              {(actLine.calm || confidence?.level === "high" || trustMarkers.length > 0) &&
                <details className="hero-why">
                  <summary>{preview.frame ? tr("Waarom nu?", "Why now?") : tr("Waarom?", "Why?")}</summary>
                  {confidence?.level === "high" && confidenceBadge}
                  {!preview.frame && status && flows && <FlowComparison live={flows} meter={status} preview={preview} />}
                  {actLine.calm && band === "ok" && synthesis && synthesis !== actLine.text &&
                    <p className="hero-synthesis" data-testid="hero-synthesis">{synthesis}</p>}
                  {trustMarkers.length > 0 && (
                    <div className="trust-markers" data-testid="trust-markers">
                      {trustMarkers.map((marker) => (
                        <span key={marker} className="trust-marker">
                          <Icon name="check" /> {trustMarkerLabel(marker)}
                        </span>
                      ))}
                    </div>
                  )}
                  {actLine.calm && <p className="hero-act hero-act-calm" data-testid="hero-act">{actLine.text}</p>}
                </details>}
              {BAND_COPY.state[band] && (
                <p className="hero-band-state" data-testid="hero-band-state">{BAND_COPY.state[band]}</p>
              )}
              </div>
              </div>
              {status && <EnergyHome
                onExplore={(channel) => {
                  if (channel === "battery") jumpTo(planRef.current);
                  else navigate(channel === "car" ? "car" : "insights");
                }}
                meter={status} freshness={freshness} preview={preview} goal={goal} chartHere={chartHere}
                progress={dayPlanStale ? null : batteryPlan?.graph?.goal_progress}
                editGoal={() => {preview.setPlaying(false); preview.setPicked(null); setControlOpen(true);}}
                simulated={!demo && (home.simulated || status.dev_mode !== "live")}/>}
              {chartHere && previewReason(preview)}
              {demoActive && (
                <div className="hero-demo-cta" data-testid="demo-cta">
                  <span>
                    <button
                      type="button"
                      className="hero-demo-link"
                      data-testid="demo-cta-link"
                      onClick={() => navigate("manage", "settings")}
                    >
                      {HOME_HERO.demoLink}
                    </button>
                  </span>
                  <button
                    type="button"
                    className="hero-demo-dismiss"
                    data-testid="demo-cta-dismiss"
                    aria-label={HOME_HERO.demoDismissAria}
                    onClick={dismissDemoCta}
                  >
                    ×
                  </button>
                </div>
              )}
            </HeroSkySection>
          ) : undefined}
        />
      )}
      <div className="energy-notices">
      {/* Keep the tariff choice visible below the daily plan and price. */}
      {view === "dashboard" && !error && canManage && exportChange?.show_on_home && (
        <SalderingCard change={exportModelBanner?.exportModelConfirmed
          ? {...exportChange, export_model: exportModelBanner.exportPriceModel}
          : exportChange}>
          {exportModelBanner && !exportModelBanner.exportModelConfirmed && (
          <ExportModelConfirmBanner
            values={exportModelBanner}
            ended={salderingEndedFrom(exportChange)}
            onSaved={(patch) =>
              setExportModelBanner((prev) => (prev ? { ...prev, ...patch } : prev))
            }
          />)}
        </SalderingCard>
      )}
      {view === "dashboard" && !error && canManage && !exportChange?.show_on_home && (
        <ExportModelConfirmBanner
          values={exportModelBanner}
          onSaved={(patch) =>
            setExportModelBanner((prev) => (prev ? { ...prev, ...patch } : prev))
          }
        />
      )}
      {view === "dashboard" && !error && (
        <GoLiveNudge show={canManage && shouldNudgeGoLive(status)} onOpen={() => navigate("manage", "golive")} />
      )}

      {/* Issue #79 / B-94: DeviceHealth — full strip when attention needed; quiet one-line
          disclosure when healthy so the first viewport keeps room for tiles + PlanStory. */}
      {view === "dashboard" && !error && (freshness || deviceHealth) && (
        <DeviceHealthStrip
          freshness={freshness}
          deviceHealth={deviceHealth}
          isDemo={status?.dev_mode !== "live" || !!home?.simulated}
          dataQuality={alertsData?.data_quality}
          alertsForSource={(key) => {
            const hit = pickDeviceHealthAlert(key, alertsData?.alerts);
            if (!hit) return null;
            return { message: hit.message, ems_doing: hit.ems_doing, action: hit.action };
          }}
        />
      )}

      </div>
      </div>}
      {/* Setup is a Manage tab: one key for both, or focus and drafts would be lost on switching. */}
      <ScreenBoundary key={view === "setup" ? "manage" : view === "opportunities" ? "insights" : view}>
      {(view === "manage" || view === "setup") && !canManage && (
        <UserAccount tab={manageTab} user={auth.user} />
      )}
      {(view === "manage" || view === "setup") && canManage && (
        <Manage
          tab={view === "setup" ? "setup" : manageTab}
          onTab={(t, section) => (t === "setup" ? navigate("setup") : navigate("manage", t, section))}
          onSettingsSaved={(v) => {
            setTheme((v["ui.theme"] as Theme) ?? "auto");
            setExportModelBanner(exportModelFromSettingsValues(v));
          }}
          guard={settingsGuard}
          settingsSection={settingsSection}
          settingsRevision={settingsRevision}
          canOperate={canOperate}
          isAdmin={isAdmin}
          identityAuth={role !== null}
          user={auth.user}
          onHome={() => navigate("dashboard")}
          strategy={strategy ? (
            <StrategyCard
              strategy={strategy}
              onChange={setStrategyMode}
              onSetGridTopup={setGridTopup}
              onTune={() => navigate("manage", "settings", "strategy")}
              canOperate={canOperate}
              battery={battery}
              currentSocPct={status?.soc_pct ?? null}
            />
          ) : undefined}
        />
      )}

      {(view === "insights" || view === "opportunities") && (
        // Kansen joined Insights (owner decision 2026-12-13): #opportunities opens Insights with
        // the full list expanded, so old links and bookmarks keep working.
        <Insights
          key={`${insightsPeriod}-${view}`}
          canOperate={canOperate}
          initialPeriod={insightsPeriod}
          openOpportunities={view === "opportunities"}
          canManage={canManage}
          onOpenSettings={canManage ? (section) => navigate("manage", "settings", section) : undefined}
          onOpenTrading={() => navigate("trading")}
        />
      )}

      {view === "chat" && <ChatPanel weekAnswer={weekAnswer} canOperate={canOperate} openDay={() => navigate("day")} />}

      {view === "trading" && (
        <>
          <button type="button" className="btn-ghost trading-back" data-testid="trading-back"
            onClick={() => navigate("opportunities")}>
            <span aria-hidden="true">←</span> {s.nav.tradingBack}
          </button>
          <TradingView canOperate={canOperate && canManage} />
        </>
      )}

      {view === "car" && (
        // Lands on the Car section of Settings (feat/ux-batch-3's "ev" group) rather than just the
        // Settings tab in general — the schedule/picker used to live there.
        <CarView onDirty={markDraft} onOpenSettings={canManage ? () => navigate("manage", "settings", "ev") : undefined}
          canOperate={canOperate} />
      )}
      </ScreenBoundary>

      {view === "dashboard" && (
        <>
          <OutcomeTiles
            report={report}
            savedToday={savedToday}
            socPct={status?.soc_pct ?? null}
            onOpenInsights={() => navigate("insights")}
            onOpenFinance={() => navigate("insights")}
            onOpenBattery={batteryHasDetail ? () => setBatteryDetail("soc") : undefined}
            freshness={tileFreshness}
            expectedToday={money?.expectedToday ?? null}
            gridCostToday={gridCostToday}
          />
          {error && dayParts}
        </>
      )}

      {view === "dashboard" && (
        <details
          className="home-more"
          data-testid="home-more"
          data-density-kind="disclosure"
          open={homeMoreOpen}
          onToggle={(event) => setHomeMoreOpen(event.currentTarget.open)}
        >
          <summary className="home-more-toggle" data-testid="home-more-toggle" aria-expanded={homeMoreOpen}>
            {HOME_MORE_NEST.toggle}
          </summary>
          <div className="home-more-body" data-testid="home-more-body">
            {/* B-102: nest Manual / Car — scannable, not a flat dump. Scores live on Inzichten and
                the season strategy in Beheer (dashboard redesign 2026-12-13). */}
            {status && (
              <HomeMoreNest kind="manual" label={HOME_MORE_NEST.manual}>
                <OverrideCard live={liveControl} onChanged={() => setControlRevision((n) => n + 1)} dataQuality={alertsData?.data_quality} canOperate={canOperate} />
              </HomeMoreNest>
            )}
            {status && (
              <HomeMoreNest kind="car" label={HOME_MORE_NEST.car}>
                <CarCard compact onSummary={setCarSummary} onOpenCar={() => navigate("car")} canOperate={canOperate} />
              </HomeMoreNest>
            )}
            {status && (
        <Advanced>
          <section className="grid" data-testid="detail-grid">
            <Metric
              label={HOME_DETAIL.houseLoad}
              value={fmtW(status.house_load_w)}
              hint={HOME_DETAIL.houseLoadHint}
              title={HOME_DETAIL.houseLoadTitle}
              icon="home"
            />
            <Metric
              label={HOME_DETAIL.grid}
              value={fmtW(status.grid_power_w)}
              hint={status.grid_power_w >= 0 ? HOME_DETAIL.fromGrid : HOME_DETAIL.toGrid}
              title={HOME_DETAIL.gridTitle}
              icon="grid"
            />
            <Metric label={HOME_DETAIL.solar} value={fmtW(status.solar_power_w)} hint={HOME_DETAIL.fromPanels} icon="solar" />
            <Metric
              label={HOME_DETAIL.battery}
              value={fmtW(status.battery_power_w)}
              hint={
                batteryHasDetail
                  ? HOME_DETAIL.seeEach
                  : status.battery_power_w >= 0
                    ? HOME_DETAIL.powering
                    : HOME_DETAIL.charging
              }
              title={
                batteryHasDetail
                  ? HOME_DETAIL.batteryTitleDetail
                  : HOME_DETAIL.batteryTitle
              }
              icon="bolt"
              onClick={batteryHasDetail ? () => setBatteryDetail("power") : undefined}
              testId="battery-power-tile"
            />
            <Metric
              label={HOME_DETAIL.homeUse}
              value={fmtW(status.non_ev_load_w)}
              hint={HOME_DETAIL.exclCar}
              title={HOME_DETAIL.homeUseTitle}
              icon="bulb"
            />
          </section>

          <EnergyDistribution />

          {/* Charge-need card is the summer overnight budget (load + night_reserve + floor).
              Hide it in winter so it does not contradict the peak+min-reserve explainer. */}
          {nightReserveUiActive(strategy?.active) && chargeNeed && (
            <ChargeTarget n={chargeNeed} />
          )}
          {nightReserveUiActive(strategy?.active)
            ? (reserveAdvice && <NightReserveAdvice advice={reserveAdvice} />)
            : <NightReserveWinterNote />}

          {decision && decision.outcome !== "unconfigured" && (
            <section className="decision" data-testid="decision">
              <div className="decision-head">
                <span className="metric-label">{HOME_DETAIL.controller}</span>
                {decision.car_charging && (
                  <span className="badge badge-car" data-testid="car-charging">
                    <Icon name="car" /> {CAR_BADGE.prefix}{" "}
                    {CAR_BADGE.suffix[decision.desired_mode ?? ""] ?? CAR_BADGE.suffixDefault}
                  </span>
                )}
              </div>
              <p className="decision-line">
                <span className="decision-outcome">
                  {OUTCOME_LABEL[decision.outcome] ?? humanize(decision.outcome)}
                </span>
                {" — "}
                {decision.reason}
                {decision.target_soc != null && (
                  <span className="decision-target" data-testid="decision-target">
                    {HOME_DETAIL.targetSoc(Math.round(decision.target_soc))}
                  </span>
                )}
              </p>
              {decision.plan_reason && (
                <p className="plan-reason">
                  {HOME_DETAIL.plan} {decision.explanation_source === "external_llm" && decision.plan_reason_explained
                    ? decision.plan_reason_explained
                    : decision.plan_reason}
                  {decision.explanation_source === "external_llm" && (
                    <span className="ai-tag" title={HOME_DETAIL.aiTag}>
                      AI
                    </span>
                  )}
                </p>
              )}
            </section>
          )}

          <AiValidationCard canOperate={canOperate} />

          {freshness && Object.keys(freshness).length > 0 && (
            <section className="freshness" data-testid="freshness">
              <span className="freshness-title" title={HOME_DETAIL.dataStatusTitle}>
                {HOME_DETAIL.dataStatus}
              </span>
              {Object.entries(freshness).map(([sig, st]) => (
                <span
                  key={sig}
                  className={`chip chip-${st}`}
                  data-signal={sig}
                  title={`${SIGNAL_NAME[sig] ?? humanize(sig)} — ${FRESHNESS_STATE[st] ?? st}`}
                >
                  {SIGNAL_NAME[sig] ?? humanize(sig)}: {FRESHNESS_STATE[st] ?? st}
                </span>
              ))}
            </section>
          )}
        </Advanced>
            )}
          </div>
        </details>
      )}

      {view === "dashboard" && batteryDetail && batteryHasDetail && (
        <Modal
          title={batteryDetail === "power" ? HOME_DETAIL.perTowerPower : HOME_DETAIL.perTower}
          onClose={() => setBatteryDetail(null)}
          testId="battery-modal"
        >
          <BatteryChips
            battery={battery}
            metric={batteryDetail}
            currentSocPct={status?.soc_pct ?? null}
          />
        </Modal>
      )}
      </main>
      </div>
    </>
  );
}
