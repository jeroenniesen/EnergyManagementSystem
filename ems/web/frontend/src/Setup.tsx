import { useCallback, useEffect, useRef, useState } from "react";

import { openAddDevice } from "./addDeviceFlow";
import { apiFetch } from "./auth";
import { SETUP_CHECKLIST } from "./labels";
import {
  persistSetupStep,
  readPersistedSetupStep,
  clearSetupPersistence,
  interpretRestartResponse,
  restartPollConfig,
  type BatteryWizardPhase,
  readSessionFlag,
  SETUP_FOCUS_KEY,
  writeSessionFlag,
} from "./setupFlow";
import { SETUP_ADD, SETUP_DONE } from "./setupCopy";
import {
  WizardFormRestartExtras,
  WizardRestartStatus,
  type WizardRestartHandle,
} from "./setupRestart";
import {
  forecastNote,
  LocationStep,
} from "./SetupSteps";

type ChecklistItem = {
  key: string;
  sentence: string;
  status: "Werkt" | "Ontbreekt" | "Optioneel" | "Nodig om te sturen";
  button_label: string;
  settings_section: string;
  optional?: boolean;
};

type Checklist = {
  headline: string;
  steps_remaining: number;
  watch_ready: boolean;
  complete?: boolean;
  first_open_step?: string | null;
  forecast_tomorrow_kwh?: number | null;
  items: ChecklistItem[];
};

type RestartAvailability = { available: boolean; reason: string };
type ReserveField = {
  key: string;
  default: number;
  min: number | null;
  max: number | null;
  step: number | null;
  unit: string;
};
export const RESERVE_EXPLANATION =
  "Zoveel houdt de batterij altijd achter voor 's nachts of bij storing.";

export function reserveFieldFromSettings(body: {
  schema: ReserveField[];
  values?: Record<string, unknown>;
}): { field: ReserveField; value: string } {
  const field = body.schema.find((candidate) => candidate.key === "battery.min_reserve_soc");
  if (!field || typeof field.default !== "number") throw new Error("reserve schema missing");
  const current = body.values?.[field.key];
  return { field, value: String(typeof current === "number" ? current : field.default) };
}

export function ReserveInput({
  field, value, onChange,
}: {
  field: ReserveField;
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <div>
      <input
        id="setup-reserve-value"
        className="setup-field-input"
        type="number"
        min={field.min ?? undefined}
        max={field.max ?? undefined}
        step={field.step ?? undefined}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
      <span>{field.unit}</span>
    </div>
  );
}

type Props = {
  onOpenSettings: (section: string) => void;
  onDone?: () => void;
};

const PRICES_RESTART_MESSAGE =
  "EMS start opnieuw om je dynamische prijzen op te halen. Dit duurt even, laat dit scherm open.";

function statusClass(status: ChecklistItem["status"]): string {
  switch (status) {
    case "Werkt":
      return "setup-status-ok";
    case "Optioneel":
      return "setup-status-opt";
    case "Nodig om te sturen":
      return "setup-status-control";
    default:
      return "setup-status-miss";
  }
}

/** Onboarding checklist (#290) + battery link step (#291). */
export function Setup({ onOpenSettings, onDone }: Props) {
  const [data, setData] = useState<Checklist | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [fetchGen, setFetchGen] = useState(0);
  const [reserveOpen, setReserveOpen] = useState(false);
  const [reserveField, setReserveField] = useState<ReserveField | null>(null);
  const [reserveValue, setReserveValue] = useState("");
  const [reserveError, setReserveError] = useState<string | null>(null);
  const [reserveMessage, setReserveMessage] = useState<string | null>(null);
  const [reserveSaving, setReserveSaving] = useState(false);
  const [pricesOpen, setPricesOpen] = useState(false);
  const [tibberToken, setTibberToken] = useState("");
  const [pricesPhase, setPricesPhase] = useState<BatteryWizardPhase>("form");
  const [pricesMessage, setPricesMessage] = useState<string | null>(null);
  const [pricesError, setPricesError] = useState<string | null>(null);
  const [pricesSaving, setPricesSaving] = useState(false);
  const [pricesPollTimedOut, setPricesPollTimedOut] = useState(false);
  const [pricesRestartBusyMsg, setPricesRestartBusyMsg] = useState<string | null>(null);
  const [restartAvailable, setRestartAvailable] = useState<RestartAvailability | null>(null);
  const restartAliveRef = useRef(true);
  const pricesRestartRequestedRef = useRef(false);
  const [locationOpen, setLocationOpen] = useState(false);
  const focusPendingRef = useRef(readSessionFlag(SETUP_FOCUS_KEY));

  const retry = useCallback(() => setFetchGen((g) => g + 1), []);

  async function loadChecklist() {
    const r = await apiFetch("/api/setup/checklist");
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    return r.json() as Promise<Checklist>;
  }

  useEffect(() => {
    let alive = true;
    setError(null);
    loadChecklist()
      .then((body) => {
        if (alive) setData(body);
      })
      .catch(() => {
        if (alive) {
          setData(null);
          setError("Kon de checklist niet laden. Probeer het later opnieuw.");
        }
      });
    return () => {
      alive = false;
    };
  }, [fetchGen]);

  useEffect(() => {
    restartAliveRef.current = true;
    return () => {
      restartAliveRef.current = false;
    };
  }, []);

  async function refreshRestartCapability() {
    try {
      const r = await apiFetch("/api/auth/me");
      if (!r.ok) return;
      const b = await r.json();
      if (b.restart_available) setRestartAvailable(b.restart_available);
    } catch {
      /* best-effort */
    }
  }

  async function loadReserveField() {
    try {
      const r = await apiFetch("/api/settings");
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const body = await r.json();
      const { field, value } = reserveFieldFromSettings(body);
      setReserveField(field);
      setReserveValue(value);
      setReserveError(null);
    } catch {
      setReserveError("Kon de batterijreserve niet laden. Probeer het opnieuw.");
    }
  }

  useEffect(() => {
    // Back after the restart that applied the Tibber token.
    if (readPersistedSetupStep() === "prices") {
      setPricesOpen(true);
      void refreshRestartCapability();
    }
  }, []);

  useEffect(() => {
    if (!pricesOpen || !data || readPersistedSetupStep() !== "prices") return;
    const prices = data.items.find((i) => i.key === "prices");
    if (prices?.status === "Werkt") {
      setPricesPhase("success");
      setPricesMessage("Je dynamische prijzen komen binnen.");
      clearSetupPersistence();
    } else {
      setPricesPhase("error");
      setPricesMessage("Er komen nog geen live prijzen binnen. Controleer je Tibber-token en probeer het opnieuw.");
    }
  }, [pricesOpen, data]);

  // #295: "Setup opnieuw doorlopen" in Settings lands here and opens the first step that is not green.
  useEffect(() => {
    if (!data || !focusPendingRef.current) return;
    focusPendingRef.current = false;
    writeSessionFlag(SETUP_FOCUS_KEY, false);
    const step = data.first_open_step;
    if (!step) return;
    openStep(step);
    requestAnimationFrame(() => {
      document
        .querySelector(`[data-testid="setup-item-${step}"]`)
        ?.scrollIntoView({ block: "start", behavior: "smooth" });
    });
  }, [data]);

  function openStep(step: string) {
    if (step === "prices") openPricesWizard();
    else if (step === "forecast") openLocationWizard();
  }

  function openLocationWizard() {
    setLocationOpen(true);
    void refreshRestartCapability();
  }

  async function reloadChecklistQuietly() {
    try {
      setData(await loadChecklist());
    } catch {
      /* keep the last good checklist */
    }
  }

  const pricesRestartHandle: WizardRestartHandle = {
    requestedRef: pricesRestartRequestedRef,
    setPhase: setPricesPhase,
    setPollTimedOut: setPricesPollTimedOut,
    setBusyMsg: setPricesRestartBusyMsg,
    setSaveError: setPricesError,
  };

  function openReserveWizard() {
    setReserveOpen(true);
    setReserveMessage(null);
    void loadReserveField();
  }

  async function saveReserve() {
    if (!reserveField || reserveSaving) return;
    setReserveSaving(true);
    setReserveError(null);
    setReserveMessage(null);
    try {
      const r = await apiFetch("/api/setup/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ "battery.min_reserve_soc": Number(reserveValue) }),
      });
      const body = await r.json().catch(() => ({}));
      if (!r.ok) {
        setReserveError(String(body.errors?.[reserveField.key] ?? body.detail ?? `HTTP ${r.status}`));
      } else {
        setReserveMessage("Je batterijreserve is opgeslagen en meteen actief.");
      }
    } catch {
      setReserveError("Opslaan is niet gelukt. Probeer het opnieuw.");
    } finally {
      setReserveSaving(false);
    }
  }

  function openPricesWizard() {
    setPricesOpen(true);
    setPricesPhase("form");
    setPricesMessage(null);
    setPricesError(null);
    setPricesRestartBusyMsg(null);
    setPricesPollTimedOut(false);
    pricesRestartRequestedRef.current = false;
    void refreshRestartCapability();
  }

  function retryPrices() {
    setPricesPhase("form");
    setPricesMessage(null);
    setPricesError(null);
    setPricesRestartBusyMsg(null);
    setPricesPollTimedOut(false);
    pricesRestartRequestedRef.current = false;
    persistSetupStep(null);
  }

  async function savePrices() {
    if (pricesSaving || pricesPhase === "restarting") return;
    setPricesSaving(true);
    setPricesError(null);
    try {
      const r = await apiFetch("/api/setup/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          "prices.tibber_token": tibberToken,
          "connection.use_live_prices": true,
        }),
      });
      const body = await r.json().catch(() => ({}));
      if (!r.ok) {
        setPricesError(String(body.errors?.["prices.tibber_token"] ?? body.detail ?? `HTTP ${r.status}`));
        return;
      }
      setTibberToken("");
      persistSetupStep("prices");
      if (body.restart_required) {
        if (restartAvailable?.available === false) {
          setPricesPhase("manual_restart");
        } else {
          setPricesPhase("restarting");
          await requestRestartOnce(pricesRestartHandle);
        }
      } else {
        setData(await loadChecklist());
      }
    } catch {
      setPricesError("Opslaan is niet gelukt. Probeer het opnieuw.");
    } finally {
      setPricesSaving(false);
    }
  }

  async function pollForRestartBoot(initialBootId: string, handle: WizardRestartHandle) {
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
        /* mid-restart */
      }
    }
    if (restartAliveRef.current) {
      handle.setPollTimedOut(true);
      handle.setPhase("form");
    }
  }

  async function requestRestartOnce(handle: WizardRestartHandle) {
    if (handle.requestedRef.current) return;
    handle.requestedRef.current = true;
    handle.setBusyMsg(null);
    handle.setPollTimedOut(false);
    try {
      const r = await apiFetch("/api/system/restart", { method: "POST" });
      const b = (await r.json().catch(() => ({}))) as Record<string, unknown>;
      const dispatch = interpretRestartResponse(r.status, b);
      if (dispatch.kind === "started") {
        handle.setPhase("restarting");
        void pollForRestartBoot(dispatch.bootId, handle);
        return;
      }
      if (dispatch.kind === "busy" || dispatch.kind === "not_supervised") {
        handle.requestedRef.current = false;
        if (dispatch.kind === "not_supervised") {
          setRestartAvailable({ available: false, reason: "not_supervised" });
          handle.setPhase("manual_restart");
        } else {
          handle.setBusyMsg("Het systeem is bezig — probeer het over enkele seconden opnieuw.");
          handle.setPhase("form");
        }
        return;
      }
      throw new Error(dispatch.message);
    } catch (e) {
      handle.requestedRef.current = false;
      handle.setSaveError(e instanceof Error ? e.message : String(e));
      handle.setPhase("form");
    }
  }

  return (
    <section className="setup-checklist" data-testid="setup-checklist">
      <h2 className="setup-checklist-title">Inrichten</h2>
      <p className="setup-checklist-lead">
        Zo zie je wat EMS nog nodig heeft voordat het veilig mee kan kijken. EMS blijft in
        kijkmodus tot je later zelf live sturen inschakelt.
      </p>
      {data === null && !error && (
        <p className="loading" data-testid="setup-checklist-loading">
          {SETUP_CHECKLIST.loading}
        </p>
      )}
      {error && (
        <div className="setup-checklist-error-row" data-testid="setup-checklist-error-row">
          <p className="error" role="alert" data-testid="setup-checklist-error">
            {error}
          </p>
          <button
            type="button"
            className="btn-ghost setup-checklist-btn"
            data-testid="setup-checklist-retry"
            onClick={retry}
          >
            {SETUP_CHECKLIST.retry}
          </button>
        </div>
      )}
      {data && (
        <>
          {data.complete ? (
            <section className="setup-done" data-testid="setup-done" role="status">
              <h3>{SETUP_DONE.title}</h3>
              <p data-testid="setup-done-text">{SETUP_DONE.text}</p>
              {onDone && (
                <div className="setup-row-actions">
                  <button
                    type="button"
                    className="btn-ghost"
                    data-testid="setup-done-dashboard"
                    onClick={onDone}
                  >
                    {SETUP_DONE.toDashboard}
                  </button>
                </div>
              )}
            </section>
          ) : (
            <p className="setup-checklist-headline" data-testid="setup-checklist-headline">
              {data.headline}
            </p>
          )}
          <section className="setup-discovery">
            <h3>{SETUP_ADD.title}</h3>
            <p className="setup-wizard-hint">{SETUP_ADD.lead}</p>
            <div className="setup-row-actions">
              <button type="button" className="btn-primary" data-testid="setup-add-device"
                onClick={() => openAddDevice("setup")}>
                {SETUP_ADD.button}
              </button>
            </div>
          </section>
          <ul className="setup-checklist-items">
            {data.items.map((item) => (
              <li key={item.key} className="setup-checklist-item" data-testid={`setup-item-${item.key}`}>
                <div className="setup-checklist-row">
                  <span className={`setup-checklist-status ${statusClass(item.status)}`}>
                    {item.status}
                  </span>
                  <p className="setup-checklist-sentence">{item.sentence}</p>
                </div>
                {item.key === "forecast" && item.status === "Werkt" && !locationOpen && (
                  <p className="setup-forecast-note" data-testid="setup-forecast-note" role="status">
                    {forecastNote(data.forecast_tomorrow_kwh)}
                  </p>
                )}
                {item.key === "forecast" && locationOpen ? (
                  <LocationStep
                    locationSet={item.status === "Werkt"}
                    forecastKwh={data.forecast_tomorrow_kwh}
                    requestRestart={requestRestartOnce}
                    restartAvailable={restartAvailable ? restartAvailable.available : null}
                    onSaved={() => void reloadChecklistQuietly()}
                  />
                ) : item.key === "prices" && pricesOpen ? (
                  <div className="setup-prices-wizard" data-testid="setup-prices-wizard">
                    <WizardRestartStatus
                      phase={pricesPhase}
                      restartingMessage={PRICES_RESTART_MESSAGE}
                      restartingTestId="setup-prices-restarting"
                      manualTestId="setup-prices-restart-manual-hint"
                    />
                    {pricesPhase === "success" && pricesMessage && (
                      <p className="setup-wizard-success" role="status">{pricesMessage}</p>
                    )}
                    {pricesPhase === "error" && pricesMessage && (
                      <>
                        <p className="setup-wizard-error" role="alert">{pricesMessage}</p>
                        <button type="button" className="btn-ghost" onClick={retryPrices}>
                          Opnieuw proberen
                        </button>
                      </>
                    )}
                    {(pricesPhase === "form" || pricesPollTimedOut) && (
                      <>
                        <label className="setup-field-label" htmlFor="setup-tibber-token">
                          Tibber-token
                        </label>
                        <p className="setup-wizard-hint">
                          Vul je toegangscode van Tibber in om je actuele stroomprijzen op te halen.
                          Laat het veld leeg om je eerder opgeslagen code te behouden.
                        </p>
                        <input
                          id="setup-tibber-token"
                          className="setup-field-input"
                          type="password"
                          autoComplete="off"
                          value={tibberToken}
                          onChange={(e) => setTibberToken(e.target.value)}
                        />
                        {pricesError && <p className="setup-wizard-error" role="alert">{pricesError}</p>}
                        <WizardFormRestartExtras
                          pollTimedOut={pricesPollTimedOut}
                          busyMsg={pricesRestartBusyMsg}
                          reloadTestId="setup-prices-manual-reload"
                        />
                        <button
                          type="button"
                          className="btn-primary"
                          onClick={() => void savePrices()}
                          disabled={pricesSaving}
                        >
                          Opslaan en testen
                        </button>
                      </>
                    )}
                  </div>
                ) : (
                  <button
                    type="button"
                    className="btn-ghost setup-checklist-btn"
                    data-testid={`setup-btn-${item.key}`}
                    onClick={() => {
                      if (item.key === "prices") openPricesWizard();
                      else if (item.key === "forecast") openLocationWizard();
                      else if (["battery", "p1", "ev"].includes(item.key)) openAddDevice("setup");
                      else onOpenSettings(item.settings_section);
                    }}
                  >
                    {item.button_label}
                  </button>
                )}
              </li>
            ))}
            <li className="setup-checklist-item" data-testid="setup-item-reserve">
              <div className="setup-checklist-row">
                <span className="setup-checklist-status setup-status-opt">Instellen</span>
                <p className="setup-checklist-sentence">Bepaal hoeveel stroom je batterij achterhoudt.</p>
              </div>
              {reserveOpen ? (
                <div className="setup-reserve-wizard" data-testid="setup-reserve-wizard">
                  <label className="setup-field-label" htmlFor="setup-reserve-value">
                    Batterijreserve
                  </label>
                  <p className="setup-wizard-hint">
                    {RESERVE_EXPLANATION}
                  </p>
                  {reserveField && (
                    <ReserveInput field={reserveField} value={reserveValue} onChange={setReserveValue} />
                  )}
                  {reserveError && <p className="setup-wizard-error" role="alert">{reserveError}</p>}
                  {reserveMessage && <p className="setup-wizard-success" role="status">{reserveMessage}</p>}
                  <button
                    type="button"
                    className="btn-primary"
                    onClick={() => void saveReserve()}
                    disabled={!reserveField || reserveSaving || reserveValue.trim() === ""}
                  >
                    Reserve opslaan
                  </button>
                </div>
              ) : (
                <button type="button" className="btn-ghost setup-checklist-btn" onClick={openReserveWizard}>
                  Reserve instellen
                </button>
              )}
            </li>
          </ul>
        </>
      )}
    </section>
  );
}
