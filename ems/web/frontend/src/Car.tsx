// The Car view (feat/ux-batch-3): a first-class home for everything about the car, because the
// weekly schedule changes often and car config/insight used to be scattered across the dashboard
// card and the Settings "Car" section. In order, it assembles:
//   (a) the FULL car-charging card (the same CarCard the dashboard shows compact — SoC, deadline,
//       advice, plug-in windows, the 48h timeline);
//   (b) "While the car charges" (feat/car-charge-modes) — the home-BATTERY's behaviour during a
//       charging session (a completely different concern from (a)'s advisory charge-timing plan):
//       the master switch + four keyboard-accessible radio-card modes (hold / only charge / a
//       fixed discharge wattage / match the predicted house load), moved out of Settings' "Control & safety" group
//       the same way the fields in (c) were moved out of its "Car" group. The master switch still
//       saves immediately. The mode and wattage are a draft (#365): they join the sticky save bar
//       in (c) and are posted only when the user presses Save, after one sentence that says what
//       the home battery will do while the car charges;
//   (c) the weekly-minimum schedule editor + brand/model car picker, MOVED here from Settings and
//       reusing the shared components in ev.tsx. Edits save through the SAME /api/settings POST
//       path, behind this view's own sticky save bar (the user said they change the schedule
//       weekly — it must be two interactions from anywhere: nav → edit → Save);
//   (d) a compact charging-sessions history table (GET /api/car/sessions), detected on demand from
//       recorded meter history, with an honest empty state.
import { useEffect, useRef, useState } from "react";

import { locale, tr } from "./i18n";
import { apiFetch } from "./auth";
import {
  type CarBatteryDraft,
  type CarChargingMode,
  CAR_MODE_MAX_W,
  CAR_MODE_MIN_W,
  CAR_MODE_STEP_W,
  carBatteryConsequence,
  carBatteryDraftDiff,
  carBatterySettingsBody,
  clampDischargeW,
  showAboveHouseWarning,
} from "./carBatteryDraft";
import { TibberReading } from "./TibberVehicle";
import { ChargerCard } from "./ChargerCard";
import { ChargingCosts } from "./ChargingCosts";
import { CarTrial } from "./CarTrial";
import { InstallationCheck } from "./InstallationCheck";
import { Journey } from "./Journey";
import { CarCard, type CarPlanResp } from "./CarCard";
import {
  CarPicker,
  EvScheduleEditor,
  type CarModel,
  type CarsResp,
  defaultSchedule,
} from "./ev";
import { pollVisible } from "./pollVisible";

type Values = Record<string, number | boolean | string>;
// The three settings the Car view owns (moved out of the Settings "Car" section): the picker sets
// car_id + autofills battery_kwh; the editor sets the weekly schedule JSON.
const EV_KEYS = ["ev.car_id", "ev.battery_kwh", "ev.schedule"] as const;

// --- "While the car charges" battery-mode section (feat/car-charge-modes) ----------------------
// Mirrors ems/control/car_mode.py's four modes + ems/settings.py's defaults, so a partial/missing
// GET /api/settings response (or a fresh install) degrades to exactly the backend's own default
// shape: hold selected, master on, 800 W.
const CAR_MODE_ORDER: CarChargingMode[] = [
  "hold",
  "only_charge",
  "static_discharge",
  "match_home_load",
];
const CAR_MODE_DEFAULTS = { holdEnabled: true, mode: "hold" as CarChargingMode, dischargeW: 800 };

type CarModeState = { holdEnabled: boolean; mode: CarChargingMode; dischargeW: number };

function modeTitle(key: CarChargingMode) {
  switch (key) {
    case "hold": return tr("Batterij pauzeren", "Hold the battery");
    case "only_charge": return tr("Alleen laden", "Only charge");
    case "static_discharge": return tr("Vast vermogen leveren", "Help with a fixed power");
    case "match_home_load": return tr("Woning automatisch voeden", "Cover the house automatically");
  }
}

// Base (mode-independent) description; static_discharge's physics line is appended separately
// (CarModeSection) once the entered wattage is known, and match_home_load's live "~N W" is filled
// in here from the freshest reading available (see `houseLoadW`).
function carModeDesc(key: CarChargingMode, houseLoadW: number | null): string {
  switch (key) {
    case "hold":
      return tr("De batterij pauzeert. Zon en net voeden huis en auto. Dit is de standaardinstelling.", "The battery pauses; solar + grid cover the house and car. Safest, and the default.");
    case "only_charge":
      return tr("De batterij laadt alleen tijdens geplande inkoopuren en ontlaadt niet.", "Holds the battery except during planned grid buy windows. No discharge while the car charges.");
    case "static_discharge":
      return tr("De batterij levert tijdens het laden van de auto het ingestelde vermogen.", "Discharges at the fixed wattage below while the car charges.");
    case "match_home_load":
      return tr(
        `De batterij dekt het verwachte stroomverbruik van de woning${houseLoadW != null ? " (nu circa " + Math.round(houseLoadW) + " W)" : ""}. De auto laadt met stroom van de zon en het net.`,
        houseLoadW != null
        ? `The battery quietly covers the home's predicted use (~${Math.round(houseLoadW)} W ` +
          "right now) so the car charges purely on grid + solar."
        : "The battery quietly covers the home's predicted use so the car charges purely on grid " +
          "+ solar.",
      );
  }
}

type Session = { start: string; end: string; kwh: number; avg_kw: number; peak_kw: number };
type SessionsResp = { sessions: Session[]; days: number };

function SessionsTable({ sessions, zone }: { sessions: Session[] | null; zone?: string }) {
  const format = new Intl.DateTimeFormat(locale(), { weekday:"short", day:"numeric", month:"short",
    hour:"2-digit", minute:"2-digit", hourCycle:"h23", timeZone:zone });
  const interval = (s:Session) => {
    const start = Date.parse(s.start), end = Date.parse(s.end);
    if (!Number.isFinite(start)) return "—";
    return end >= start ? format.formatRange(start, end) : format.format(start);
  };
  const amount = new Intl.NumberFormat(locale(), { minimumFractionDigits:1, maximumFractionDigits:1 });
  return (
    <div className="car-sessions" data-testid="car-sessions" data-density-kind="card">
      <span className="metric-label">{tr("Recente laadsessies", "Recent charging")}</span>
      <p className="settings-group-hint">
        {tr("Gemeten door je laadmeter in de afgelopen 14 dagen.", "Charging sessions detected from your meter history over the last 14 days.")}
      </p>
      {sessions === null ? (
        <div className="loading">{tr("Laadgeschiedenis ophalen…","Reading charging history…")}</div>
      ) : sessions.length === 0 ? (
        <p className="plan-reason" data-testid="car-sessions-empty">
          {tr("Geen laadsessies gemeten in de afgelopen 14 dagen.","No charging sessions detected in the last 14 days.")}
        </p>
      ) : (
        <ul className="car-sessions-list" data-testid="car-sessions-list">
          {sessions.map((s) => (
            <li key={s.start} className="car-session-row" data-testid="car-session-row">
              <span className="car-session-when">
                {interval(s)}
              </span>
              <span className="car-session-stats">
                {amount.format(s.kwh)} kWh · {tr("gem.", "avg")} {amount.format(s.avg_kw)} kW
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

// The four-radio-card picker + master toggle. Each card is a <button role="radio"> (roving
// tabindex + arrow-key navigation, the same pattern as StrategyCard's segmented control) so the
// wattage input can sit as a plain SIBLING of the button when static_discharge is selected —
// nesting a real <input> inside a <button> would be invalid HTML. Space/Enter select the focused
// card for free (native button semantics); arrows move + select, roving-tabindex style.
function CarModeSection({
  saved,
  carMode,
  onToggleHold,
  onSelectMode,
  onCommitWatts,
  houseLoadW,
  status,
  error,
  disabled = false,
}: {
  saved: CarModeState;
  carMode: CarModeState;
  onToggleHold: (next: boolean) => void;
  onSelectMode: (next: CarChargingMode) => void;
  onCommitWatts: (next: number) => void;
  houseLoadW: number | null;
  status: "idle" | "saving" | "saved" | "error";
  error: string | null;
  // Reader read-only mode (auth slice 2 web): mode and wattage draft through the save bar,
  // which readers never see, and the master switch still posts immediately — so the controls
  // themselves are disabled. Defaults false so every other caller is unaffected.
  disabled?: boolean;
}) {
  const optionRefs = useRef<(HTMLButtonElement | null)[]>([]);
  const [wattsRaw, setWattsRaw] = useState(String(carMode.dischargeW));
  useEffect(() => {
    setWattsRaw(String(carMode.dischargeW));
  }, [carMode.dischargeW]);

  // Draft only — the parent folds this into the save bar. A blank field stays local until blur
  // clamps it; otherwise every keystroke would snap the input back to a number.
  function draftWatts(raw: string) {
    if (raw.trim() === "") return;
    const n = Number(raw);
    if (Number.isFinite(n)) onCommitWatts(n);
  }

  function commitWatts() {
    const clamped = clampDischargeW(Number(wattsRaw), carMode.dischargeW);
    setWattsRaw(String(clamped));
    onCommitWatts(clamped);
  }

  function onOptionKeyDown(e: React.KeyboardEvent<HTMLButtonElement>, idx: number) {
    const fwd = e.key === "ArrowRight" || e.key === "ArrowDown";
    const back = e.key === "ArrowLeft" || e.key === "ArrowUp";
    if (!fwd && !back) return;
    e.preventDefault();
    const next = (idx + (fwd ? 1 : -1) + CAR_MODE_ORDER.length) % CAR_MODE_ORDER.length;
    onSelectMode(CAR_MODE_ORDER[next]);
    optionRefs.current[next]?.focus();
  }

  const enteredW = Number(wattsRaw);
  // Live on the number in the field, so the warning is visible before Save and before blur.
  const showWattsWarning = showAboveHouseWarning(carMode.mode, enteredW, houseLoadW);

  return (
    <div className="car-mode" data-testid="car-battery-mode" data-density-kind="card">
      <div className="car-mode-head">
        <span className="metric-label">{tr("Thuisbatterij tijdens het laden", "While the car charges")}</span>
        <label className="switch-row" data-testid="car-mode-hold-row">
          <button
            type="button"
            role="switch"
            aria-checked={carMode.holdEnabled}
            aria-label={tr("Aparte batterijmodus tijdens het laden", "Special battery behaviour while the car charges")}
            disabled={disabled}
            className={`switch${carMode.holdEnabled ? " switch-on" : ""}`}
            data-testid="car-mode-hold-toggle"
            onClick={() => onToggleHold(!carMode.holdEnabled)}
          >
            <span className="switch-knob" />
          </button>
          <span className="switch-label">{carMode.holdEnabled ? tr("Aan", "On") : tr("Uit", "Off")}</span>
        </label>
      </div>
      <p className="settings-group-hint">
        {saved.holdEnabled && <b>{modeTitle(saved.mode)}{saved.mode==="static_discharge" && " · "+saved.dischargeW+" W"}<br/></b>}
        {carMode.holdEnabled
          ? tr("De schakelaar werkt direct. Een andere modus of een ander vermogen geldt na opslaan.", "The switch takes effect immediately. Save to apply mode or power changes.")
          : tr("Je thuisaccu volgt het gewone plan. Aanzetten activeert direct de opgeslagen modus.", "Your home battery follows its regular plan. Switching on immediately activates the saved mode.")}
      </p>

      <div className="car-mode-options" role="radiogroup" aria-label={tr("Tijdens het laden van de auto", "While the car charges")}>
        {CAR_MODE_ORDER.map((key, i) => {
          const selected = carMode.mode === key;
          return (
            <div
              key={key}
              className={`car-mode-option${selected ? " car-mode-option-selected" : ""}`}
              data-testid={`car-mode-option-${key}`}
            >
              <button
                type="button"
                role="radio"
                aria-checked={selected}
                tabIndex={selected ? 0 : -1}
                disabled={disabled}
                ref={(el) => {
                  optionRefs.current[i] = el;
                }}
                className="car-mode-option-head"
                data-testid={`car-mode-${key}`}
                onClick={() => onSelectMode(key)}
                onKeyDown={(e) => onOptionKeyDown(e, i)}
              >
                <span className="car-mode-radio-dot" aria-hidden="true" />
                <span className="car-mode-option-body">
                  <span className="car-mode-option-title">{modeTitle(key)}</span>
                  <span className="car-mode-option-desc">{carModeDesc(key, houseLoadW)}</span>
                </span>
              </button>
              {selected && key === "static_discharge" && (
                <div className="car-mode-watts" data-testid="car-mode-watts">
                  <label className="field-label" htmlFor="car-mode-watts-input">
                    {tr("Ontlaadvermogen", "Discharge power")} <span className="field-unit">(W)</span>
                  </label>
                  <div className="car-mode-watts-row">
                    <input
                      id="car-mode-watts-input"
                      type="number"
                      min={CAR_MODE_MIN_W}
                      max={CAR_MODE_MAX_W}
                      step={CAR_MODE_STEP_W}
                      value={wattsRaw}
                      disabled={disabled}
                      data-testid="car-mode-watts-input"
                      onChange={(e) => {
                        setWattsRaw(e.target.value);
                        draftWatts(e.target.value);
                      }}
                      onBlur={commitWatts}
                      onKeyDown={(e) => {
                        if (e.key === "Enter") (e.target as HTMLInputElement).blur();
                      }}
                    />
                  </div>
                  {showWattsWarning && (
                    <p className="car-mode-warning" data-testid="car-mode-watts-warning">
                      {tr("Meer dan je huis nu verbruikt. Een deel kan naar de auto gaan.", "Above current home use. Some battery power may go to the car.")}
                    </p>
                  )}
                </div>
              )}
              {selected && (
                <p className="advisor-hint" data-testid="car-mode-consequence">
                  {carBatteryConsequence({
                    mode: key,
                    dischargeW:
                      key === "static_discharge"
                        ? clampDischargeW(
                            wattsRaw.trim() === "" ? Number.NaN : enteredW,
                            carMode.dischargeW,
                          )
                        : carMode.dischargeW,
                  })}
                </p>
              )}
            </div>
          );
        })}
      </div>

      {status === "saved" && (
        <p className="settings-msg-ok car-mode-status" data-testid="car-mode-saved">
          Saved
        </p>
      )}
      {status === "error" && (
        <p className="settings-msg-err car-mode-status" data-testid="car-mode-error">
          {error ?? "Couldn't save — try again."}
        </p>
      )}
      {disabled && (
        <p className="advisor-hint" data-testid="car-mode-readonly-hint">
          Changing how the battery behaves while the car charges needs a &quot;user&quot; or
          &quot;admin&quot; account.
        </p>
      )}
    </div>
  );
}

export function CarView({
  onDirty, onOpenSettings,
  canOperate = true,
}: {
  onDirty?: (dirty:boolean)=>void;
  onOpenSettings?: () => void;
  // Reader read-only mode (auth slice 2 web): every mutating control here — the car-mode
  // toggle/radios/watts, the car picker, the capacity field, the schedule editor, and the sticky
  // save bar — is disabled/hidden for a reader. Defaults true so every other caller is unaffected.
  canOperate?: boolean;
}) {
  const [tripChange, tripChanged] = useState(0);
  const [summary, setSummary] = useState<CarPlanResp | null>(null);
  const settings = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    if (summary?.needs_schedule && settings.current) settings.current.open = true;
  }, [summary?.needs_schedule]);
  const [values, setValues] = useState<Values>({});
  const [edited, setEdited] = useState<Values>({});
  const [cars, setCars] = useState<CarModel[] | null>(null);
  const [status, setStatus] = useState<"idle" | "saving" | "saved" | "error">("idle");
  const [saveErr, setSaveErr] = useState<string | null>(null);
  const [sessions, setSessions] = useState<Session[] | null>(null);

  // Saved "while the car charges" state. The master switch still posts immediately. Mode and
  // wattage are `batteryDraft` until the sticky save bar below posts them (#365).
  const [carMode, setCarMode] = useState<CarModeState>(CAR_MODE_DEFAULTS);
  const [batteryDraft, setBatteryDraft] = useState<CarBatteryDraft>({
    mode: CAR_MODE_DEFAULTS.mode,
    dischargeW: CAR_MODE_DEFAULTS.dischargeW,
  });
  const [carModeStatus, setCarModeStatus] = useState<"idle" | "saving" | "saved" | "error">("idle");
  const [carModeErr, setCarModeErr] = useState<string | null>(null);
  // The smallest honest source for "what's the house using right now": the same coalesced reading
  // /api/status already exposes as `non_ev_load_w` (App.tsx's "Home use" tile) — no new backend
  // read needed. Used both for match_home_load's live "~N W" copy and as the static_discharge
  // physics-warning threshold. null (fetch failed/unavailable) hides both rather than guessing.
  const [houseLoadW, setHouseLoadW] = useState<number | null>(null);

  // Current ev.* values from the shared settings store — the same GET Settings uses, so a value
  // saved in either surface shows up in the other. Only the values are needed here (the editor +
  // picker are hardcoded components, not schema-driven). The car-mode keys ride the SAME fetch
  // (one GET, not two) into the saved state; mode and wattage stay a draft until Save.
  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const r = await apiFetch("/api/settings");
        if (!r.ok) return;
        const b: { values?: Values } = await r.json();
        if (!alive || !b.values) return;
        const seed: Values = {};
        for (const k of EV_KEYS) if (k in b.values) seed[k] = b.values[k];
        setValues(seed);
        setEdited(seed);

        const v = b.values;
        const holdRaw = v["control.hold_battery_when_car_charging"];
        const modeRaw = v["control.car_charging_battery_mode"];
        const wattsRaw = v["control.car_discharge_w"];
        const loaded: CarModeState = {
          holdEnabled: typeof holdRaw === "boolean" ? holdRaw : CAR_MODE_DEFAULTS.holdEnabled,
          mode: (CAR_MODE_ORDER as string[]).includes(String(modeRaw))
            ? (modeRaw as CarChargingMode)
            : CAR_MODE_DEFAULTS.mode,
          dischargeW: typeof wattsRaw === "number" ? wattsRaw : CAR_MODE_DEFAULTS.dischargeW,
        };
        setCarMode(loaded);
        setBatteryDraft({ mode: loaded.mode, dischargeW: loaded.dischargeW });
      } catch {
        /* best-effort — the editor still renders on defaults */
      }
    })();
    return () => {
      alive = false;
    };
  }, []);

  // Live non-EV house load, for the match_home_load card's "~N W" and the static_discharge
  // warning threshold — a light poll (the read is already coalesced server-side, no flood risk).
  useEffect(() => {
    let alive = true;
    function load() {
      apiFetch("/api/status")
        .then((r) => (r.ok ? r.json() : null))
        .then((b: { non_ev_load_w?: number } | null) => {
          if (alive && b && typeof b.non_ev_load_w === "number") setHouseLoadW(b.non_ev_load_w);
        })
        .catch(() => {
          /* best-effort — the cards just render without the live figure */
        });
    }
    const stop = pollVisible(load, 30000);
    return () => {
      alive = false;
      stop();
    };
  }, []);

  // Immediate-save helper for the master switch only. Mode and wattage never call this — they
  // stay in `batteryDraft` until the sticky save bar posts both keys in one request.
  function postCarMode(body: Record<string, number | boolean | string>, rollback: () => void) {
    setCarModeStatus("saving");
    setCarModeErr(null);
    apiFetch("/api/settings", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    })
      .then(async (r) => {
        if (r.status === 401) {
          // apiFetch already cleared the (now-invalid) token and triggered the central 401
          // handler, which bounces to <Login/> — nothing to show here (dead paste-token-box
          // copy removed).
          return;
        }
        if (!r.ok) {
          const b = await r.json().catch(() => ({}));
          throw new Error(
            r.status === 422
              ? Object.values(b.errors ?? {}).join("; ") || "Some values were rejected."
              : (b.detail ?? `HTTP ${r.status}`),
          );
        }
        setCarModeStatus("saved");
      })
      .catch((e) => {
        rollback();
        setCarModeErr(String(e instanceof Error ? e.message : e));
        setCarModeStatus("error");
      });
  }

  function toggleCarModeHold(next: boolean) {
    const prev = carMode.holdEnabled;
    setCarMode((c) => ({ ...c, holdEnabled: next }));
    postCarMode(
      { "control.hold_battery_when_car_charging": next },
      () => setCarMode((c) => ({ ...c, holdEnabled: prev })),
    );
  }

  function selectCarMode(next: CarChargingMode) {
    if (next === batteryDraft.mode) return;
    setBatteryDraft((d) => ({ ...d, mode: next }));
    setStatus("idle");
    setSaveErr(null);
    setCarModeStatus("idle");
  }

  function draftCarModeWatts(next: number) {
    if (next === batteryDraft.dischargeW) return;
    setBatteryDraft((d) => ({ ...d, dischargeW: next }));
    setStatus("idle");
    setSaveErr(null);
    setCarModeStatus("idle");
  }

  // Static car database for the picker (ems/cars.py) — degrades to "Custom" only on failure.
  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const r = await apiFetch("/api/cars");
        if (!r.ok) return;
        const b: CarsResp = await r.json();
        if (alive) setCars(b.cars);
      } catch {
        /* best-effort */
      }
    })();
    return () => {
      alive = false;
    };
  }, []);

  // Detected charging sessions for the history table (newest-first from the endpoint).
  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const r = await apiFetch("/api/car/sessions?days=14");
        if (!r.ok) {
          if (alive) setSessions([]);
          return;
        }
        const b: SessionsResp = await r.json();
        if (alive) setSessions(b.sessions ?? []);
      } catch {
        if (alive) setSessions([]);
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

  const changed: Values = {};
  let evChangeCount = 0;
  for (const k of EV_KEYS) {
    if (k in edited && edited[k] !== values[k]) {
      changed[k] = edited[k];
      evChangeCount += 1;
    }
  }
  const savedBattery: CarBatteryDraft = { mode: carMode.mode, dischargeW: carMode.dischargeW };
  const batteryDiff = carBatteryDraftDiff(savedBattery, batteryDraft);
  const batteryBody = carBatterySettingsBody(savedBattery, batteryDraft);
  if (batteryBody) {
    changed["control.car_charging_battery_mode"] = batteryBody["control.car_charging_battery_mode"];
    changed["control.car_discharge_w"] = batteryBody["control.car_discharge_w"];
  }
  const changeCount = evChangeCount + Number(batteryDiff.mode) + Number(batteryDiff.dischargeW);
  const dirty = changeCount > 0;
  useEffect(()=>{
    onDirty?.(dirty);
    function warn(e:BeforeUnloadEvent){e.preventDefault();e.returnValue=true;}
    if(dirty) window.addEventListener("beforeunload",warn);
    return ()=>{onDirty?.(false);window.removeEventListener("beforeunload",warn)};
  },[dirty,onDirty]);

  async function save() {
    setStatus("saving");
    setSaveErr(null);
    try {
      const r = await apiFetch("/api/settings", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(changed),
      });
      if (r.status === 401) {
        // apiFetch already cleared the (now-invalid) token and triggered the central 401
        // handler, which bounces to <Login/> — nothing to show here (dead paste-token-box
        // copy removed).
        setStatus("idle");
        return;
      }
      const b = await r.json().catch(() => ({}));
      if (r.status === 422) {
        setSaveErr(Object.values(b.errors ?? {}).join("; ") || "Some values were rejected.");
        setStatus("error");
        return;
      }
      if (!r.ok) throw new Error(b.detail ?? `HTTP ${r.status}`);
      // Reconcile: prefer the server's echoed values, else fold in what we just changed. Works
      // against both the real backend (returns the full values map) and a partial test echo.
      const merged: Values = { ...values, ...changed, ...(b.values ?? {}) };
      const seed: Values = {};
      for (const k of EV_KEYS) if (k in merged) seed[k] = merged[k];
      setValues(seed);
      setEdited(seed);
      const postedMode = changed["control.car_charging_battery_mode"];
      const postedWatts = changed["control.car_discharge_w"];
      if (
        (postedMode === "hold" ||
          postedMode === "only_charge" ||
          postedMode === "static_discharge" ||
          postedMode === "match_home_load") &&
        typeof postedWatts === "number"
      ) {
        setCarMode((c) => ({ ...c, mode: postedMode, dischargeW: postedWatts }));
        setBatteryDraft({ mode: postedMode, dischargeW: postedWatts });
      }
      setStatus("saved");
    } catch (e) {
      setSaveErr(String(e));
      setStatus("error");
    }
  }

  function reset() {
    setEdited(values);
    setBatteryDraft({ mode: carMode.mode, dischargeW: carMode.dischargeW });
    setStatus("idle");
    setSaveErr(null);
  }

  const selectedCar = (cars ?? []).find((c) => c.id === String(edited["ev.car_id"] ?? "")) ?? null;
  const scheduleValue = String(edited["ev.schedule"] ?? JSON.stringify(defaultSchedule()));
  const showSaveBar = canOperate && (dirty || status === "saved");
  const fieldsDisabled = status === "saving" || !canOperate;
  const waiting = summary?.enabled && !summary.paused_for_away && !summary.skip_today?.active &&
    (summary.needs_anchor || summary.soc?.stale || summary.soc?.soc_pct == null);
  const journey = summary?.enabled && !summary.paused_for_away && !waiting && !summary.skip_today?.active
    ? summary.journey : undefined;

  return (
    <section className="car-workspace" data-testid="car-view" data-density-surface="car">
      <InstallationCheck data={summary?.installation_check} parallel={summary?.parallel} refresh={() => tripChanged(n=>n+1)} />
      {waiting && summary.tibber_vehicle && <section className="ride-settings" aria-live="polite">
        <strong>{tr("Zonder actuele accustand kan EMS je vertrekdoel nog niet beoordelen.", "EMS needs a recent battery reading to check your departure target.")}</strong>
        <TibberReading value={summary.tibber_vehicle} zone={summary.time_zone}/>
        {onOpenSettings && <button type="button" className="strategy-more" onClick={onOpenSettings}>
          {tr("Tibber-koppeling bekijken","View Tibber connection")} ›</button>}
      </section>}
      {summary && journey &&
        <Journey key={journey.recommended.ready_by} plan={journey} data={summary}
          settings={onOpenSettings} canEdit={canOperate && summary.can_edit_departure !== false} refresh={()=>tripChanged(n=>n+1)}/>}
      {summary?.parallel && !journey &&
        <CarTrial data={summary} settings={onOpenSettings}/>}
      {summary?.charging_costs && <ChargingCosts report={summary.charging_costs} zone={summary.time_zone} declared={summary.parallel?.declared} />}
      <div className="car-planning">
      {/* (a) The full car-charging card (same component as the dashboard, non-compact). Threads
          the same onOpenSettings this view already has (used below by the config-section link) so
          the feature-off empty state can send you to Manage → Settings → Car too. */}
      {summary?.charger && <ChargerCard reading={summary.charger}
        needsLevel={!summary.tibber_vehicle && summary.enabled && !!(summary.needs_anchor || summary.soc?.stale)} />}
      <CarCard tripChange={tripChange} onSummary={setSummary} onOpenSettings={onOpenSettings} canOperate={canOperate} />

      </div>
      <details className="ride-settings" ref={settings}>
      <summary>{tr("Thuisaccu en weekschema", "Home battery and schedule")}</summary>
      <p>{!canOperate ? tr("Alleen lezen. Vraag een beheerder om wijzigingen.", "Read only. Ask an administrator to make changes.") : tr("De schakelaar werkt direct. Kies Opslaan om de modus of het schema te wijzigen.", "The switch takes effect immediately. Save to apply mode or schedule changes.")}</p>
      {/* (b) Home-battery behaviour while the car charges. Mode and wattage are a draft in the
          save bar below; the master switch still posts on its own. */}
      <CarModeSection
        saved={carMode}
        carMode={{
          holdEnabled: carMode.holdEnabled,
          mode: batteryDraft.mode,
          dischargeW: batteryDraft.dischargeW,
        }}
        onToggleHold={toggleCarModeHold}
        onSelectMode={selectCarMode}
        onCommitWatts={draftCarModeWatts}
        houseLoadW={houseLoadW}
        status={carModeStatus}
        error={carModeErr}
        // Disabled while the shared save bar is in flight so a second edit cannot race the POST.
        // Arrow-key selection only drafts, so it is not disabled on its own.
        disabled={!canOperate || status === "saving"}
      />

      {/* (c) Config: car picker + weekly schedule, moved here from Settings. */}
      <div className="car-config" data-testid="car-config" data-density-kind="card">
        <span className="metric-label">{tr("Auto en weekschema", "Your car & weekly schedule")}</span>
        <p className="settings-group-hint">
          {tr("Kies je auto en het minimale laadniveau per ochtend. Laadvermogen, rendement en laadadvies vind je in ",
            "Pick your car (capacity & AC limit) and set the minimum charge to reach each morning. Charger power, efficiency and the advice toggle live in ")}
          {onOpenSettings ? (
            <button type="button" className="link-inline" data-testid="car-config-settings-link"
              onClick={onOpenSettings}>
              {tr("Instellingen → Auto en laden", "Settings → Car and charging")}
            </button>
          ) : (
            <span>{tr("Instellingen → Auto en laden", "Settings → Car and charging")}</span>
          )}
          .
        </p>

        <div className="car-config-field" data-testid="car-config-picker">
          <label className="field-label">{tr("Auto","Car")}</label>
          <CarPicker
            carId={String(edited["ev.car_id"] ?? "")}
            cars={cars ?? []}
            disabled={fieldsDisabled}
            onPick={(car) => {
              if (car) {
                set("ev.car_id", car.id);
                set("ev.battery_kwh", car.battery_net_kwh);
              } else {
                set("ev.car_id", "");
              }
            }}
          />
          {selectedCar && (
            <p className="advisor-hint" data-testid="car-config-ac-hint">
              {selectedCar.ac_profiles?.length ? <>
                {selectedCar.ac_profiles.map((p, index) => <span key={p.phases}>
                  {index > 0 && <br />}
                  {p.phases === 1 ? tr("1 fase", "1 phase") : tr("3 fasen", "3 phases")} · {" "}
                  <strong>{p.min_kw.toLocaleString(locale())} – {p.max_kw.toLocaleString(locale())} kW</strong>
                </span>)}
                <br />{tr("Rekenwaarden vanaf 6 A per fase. De auto kan meer nodig hebben om te starten.",
                  "Estimates from 6 A per phase. The car may need more to start.")}
              </> : <>
                {tr("Maximaal via AC", "AC limit")} <strong>{selectedCar.max_ac_kw} kW</strong> · {tr("Fasen onbekend", "Phases unknown")}
              </>}
            </p>
          )}
        </div>

        <div className="car-config-field" data-testid="car-config-battery">
          <label className="field-label" htmlFor="set-ev.battery_kwh">
            Battery capacity <span className="field-unit">(kWh)</span>
          </label>
          <input
            id="set-ev.battery_kwh"
            type="number"
            min={10}
            max={150}
            step={0.5}
            value={String(edited["ev.battery_kwh"] ?? 57.5)}
            disabled={fieldsDisabled}
            onChange={(e) => {
              const n = Number(e.target.value);
              set("ev.battery_kwh", Number.isFinite(n) ? n : 57.5);
            }}
          />
          <p className="field-help">
            Usable battery capacity — autofilled from the car picker; override if you know better.
          </p>
        </div>

        <div className="car-config-field" data-testid="car-config-schedule">
          <label className="field-label">Weekly minimum charge</label>
          <EvScheduleEditor
            value={scheduleValue}
            disabled={fieldsDisabled}
            onChange={(v) => set("ev.schedule", v)}
          />
        </div>
        {!canOperate && (
          <p className="advisor-hint" data-testid="car-config-readonly-hint">
            {tr("Je hebt een gebruikers- of beheerdersaccount nodig om je auto of schema te wijzigen.", "Changing your car or weekly schedule needs a user or admin account.")}
          </p>
        )}
      </div>

      </details>
      {/* (d) Charging-sessions history. */}
      <SessionsTable sessions={sessions} zone={summary?.time_zone} />

      {/* Sticky save bar (Settings pattern): car config and the battery-mode draft share one POST. */}
      {showSaveBar && (
        <div className="settings-savebar" data-testid="car-savebar">
          <div className="settings-savebar-inner">
            <div className="settings-savebar-msg">
              {dirty && (
                <span className="settings-dirty" data-testid="car-dirty">
                  {changeCount} {changeCount===1?tr("niet-opgeslagen wijziging","unsaved change"):tr("niet-opgeslagen wijzigingen","unsaved changes")}
                </span>
              )}
              {status === "saved" && (
                <span className="settings-msg-ok" data-testid="car-saved">
                  {tr("Opgeslagen","Saved")}
                </span>
              )}
              {status === "error" && saveErr && (
                <span className="settings-msg-err" data-testid="car-save-error">{saveErr}</span>
              )}
            </div>
            <div className="settings-savebar-actions">
              <button className="btn-ghost" data-testid="car-discard" onClick={reset}
                disabled={!dirty || status==="saving"}>
                {tr("Annuleren","Cancel")}
              </button>
              <button className="btn-primary" data-testid="car-save" onClick={save}
                disabled={!dirty || status === "saving"}>
                {status === "saving" ? tr("Opslaan…","Saving…") : tr("Opslaan","Save")}
              </button>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
