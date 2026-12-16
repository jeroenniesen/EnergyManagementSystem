/** Guided setup steps added in #294 (location + forecast), #295 (optional EV) and LAN discovery. */
import { useEffect, useRef, useState } from "react";

import { apiFetch } from "./auth";
import { SetupMap } from "./SetupMap";
import { loadTibberHome } from "./tibberHome";
import { SETUP_DISCOVERY, SETUP_EV, SETUP_LOCATION } from "./setupCopy";
import {
  parseLatLon,
  privateIpv4Hint,
  type BatteryWizardPhase,
  type DiscoveredDevice,
} from "./setupFlow";
import {
  WizardFormRestartExtras,
  WizardRestartStatus,
  type WizardRestartHandle,
} from "./setupRestart";

type RequestRestart = (handle: WizardRestartHandle) => Promise<void>;

const LOCATION_RESTART_MESSAGE =
  "EMS start opnieuw om je zonnemeter te koppelen. Dit duurt even, laat dit scherm open.";
const EV_RESTART_MESSAGE =
  "EMS start opnieuw om je laadpaalmeter te koppelen. Dit duurt even, laat dit scherm open.";

async function readSettingsValues(): Promise<Record<string, unknown>> {
  const r = await apiFetch("/api/settings");
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  const b = await r.json();
  return (b.values ?? {}) as Record<string, unknown>;
}

async function postSetup(
  payload: Record<string, unknown>,
): Promise<{ ok: true; restartRequired: boolean } | { ok: false; message: string }> {
  const r = await apiFetch("/api/setup/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const body = await r.json().catch(() => ({}));
  if (!r.ok) {
    const errs = (body.errors ?? {}) as Record<string, string>;
    const first = Object.values(errs)[0];
    return { ok: false, message: String(first ?? body.detail ?? `HTTP ${r.status}`) };
  }
  return { ok: true, restartRequired: Boolean(body.restart_required) };
}

/** A step-local restart handle (phase + flags) for steps that may save restart-tagged keys. */
function useRestartHandle() {
  const [phase, setPhase] = useState<BatteryWizardPhase>("form");
  const [pollTimedOut, setPollTimedOut] = useState(false);
  const [busyMsg, setBusyMsg] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const requestedRef = useRef(false);
  const handle: WizardRestartHandle = {
    requestedRef, setPhase, setPollTimedOut, setBusyMsg, setSaveError,
  };
  return { phase, setPhase, pollTimedOut, busyMsg, saveError, setSaveError, handle };
}

// ---- LAN discovery -----------------------------------------------------------------------------

export type DiscoveryRole = "battery" | "p1" | "solar" | "car";

export function SetupDiscoveryPanel({
  onUse,
  inUse,
}: {
  onUse: (device: DiscoveredDevice, role: DiscoveryRole) => void;
  inUse: Record<string, string>;
}) {
  const [state, setState] = useState<"idle" | "searching" | "done" | "error" | "busy">("idle");
  const [devices, setDevices] = useState<DiscoveredDevice[]>([]);

  async function search() {
    setState("searching");
    try {
      const r = await apiFetch("/api/setup/discover", { method: "POST" });
      if (r.status === 409) {
        setState("busy");
        return;
      }
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const b = await r.json();
      setDevices(Array.isArray(b.devices) ? (b.devices as DiscoveredDevice[]) : []);
      setState("done");
    } catch {
      setState("error");
    }
  }

  function kindLabel(kind: DiscoveredDevice["kind"]): string {
    if (kind === "battery") return SETUP_DISCOVERY.kindBattery;
    if (kind === "p1") return SETUP_DISCOVERY.kindP1;
    return SETUP_DISCOVERY.kindKwh;
  }

  function roles(kind: DiscoveredDevice["kind"]): { role: DiscoveryRole; label: string }[] {
    if (kind === "battery") return [{ role: "battery", label: SETUP_DISCOVERY.useBattery }];
    if (kind === "p1") return [{ role: "p1", label: SETUP_DISCOVERY.useP1 }];
    return [
      { role: "solar", label: SETUP_DISCOVERY.useSolar },
      { role: "car", label: SETUP_DISCOVERY.useCar },
    ];
  }

  return (
    <section className="setup-discovery" data-testid="setup-discovery">
      <h3>{SETUP_DISCOVERY.title}</h3>
      <p className="setup-wizard-hint">{SETUP_DISCOVERY.lead}</p>
      <div className="setup-row-actions">
        <button
          type="button"
          className="btn secondary"
          data-testid="setup-discover"
          onClick={() => void search()}
          disabled={state === "searching"}
        >
          {SETUP_DISCOVERY.search}
        </button>
      </div>
      {state === "searching" && (
        <p className="setup-wizard-msg" role="status" data-testid="setup-discover-searching">
          {SETUP_DISCOVERY.searching}
        </p>
      )}
      {state === "error" && <p className="setup-wizard-error" role="alert">{SETUP_DISCOVERY.failed}</p>}
      {state === "busy" && <p className="setup-wizard-hint" role="status">{SETUP_DISCOVERY.busy}</p>}
      {state === "done" && devices.length === 0 && (
        <p className="setup-wizard-hint" role="status" data-testid="setup-discover-none">
          {SETUP_DISCOVERY.none}
        </p>
      )}
      {state === "done" && devices.length > 0 && (
        <>
          <p className="setup-wizard-success" role="status" data-testid="setup-discover-count">
            {SETUP_DISCOVERY.found(devices.length)}
          </p>
          <ul className="setup-discovery-list">
            {devices.map((d) => (
              <li
                key={`${d.kind}-${d.ip}`}
                className="setup-discovery-device"
                data-testid={`setup-found-${d.ip}`}
              >
                <span className="setup-discovery-device-main">
                  <span>
                    {kindLabel(d.kind)} · {d.brand} {d.model}
                  </span>
                  <span className="setup-discovery-device-meta">
                    {d.ip}
                    {d.detail ? ` · ${d.detail}` : ""}
                  </span>
                </span>
                <span className="setup-discovery-actions">
                  {d.needs_local_api ? (
                    <span className="setup-wizard-hint" data-testid={`setup-needs-local-api-${d.ip}`}>
                      {SETUP_DISCOVERY.needsLocalApi}
                    </span>
                  ) : Object.values(inUse).includes(d.ip) ? (
                    <span className="setup-checklist-status setup-status-ok">{SETUP_DISCOVERY.inUse}</span>
                  ) : (
                    roles(d.kind).map(({ role, label }) => (
                      <button
                        key={role}
                        type="button"
                        className="btn secondary"
                        data-testid={`setup-use-${role}-${d.ip}`}
                        onClick={() => onUse(d, role)}
                      >
                        {label}
                      </button>
                    ))
                  )}
                </span>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}

// ---- #294 location + solar forecast ------------------------------------------------------------

export function forecastNote(kwh: number | null | undefined): string {
  return typeof kwh === "number" && Number.isFinite(kwh)
    ? SETUP_LOCATION.tomorrow(kwh)
    : SETUP_LOCATION.pending;
}

export function LocationStep({
  locationSet,
  forecastKwh,
  prefillSolarIp,
  requestRestart,
  restartAvailable,
  onSaved,
}: {
  // Only prefill coordinates the user saved before; the schema default (centre of NL) is no pin.
  locationSet: boolean;
  forecastKwh: number | null | undefined;
  prefillSolarIp: string;
  requestRestart: RequestRestart;
  restartAvailable: boolean | null;
  onSaved: () => void;
}) {
  const [lat, setLat] = useState("");
  const [lon, setLon] = useState("");
  const [kwp, setKwp] = useState("");
  const [solarIp, setSolarIp] = useState(prefillSolarIp);
  const [savedSolarIp, setSavedSolarIp] = useState("");
  const [hint, setHint] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [fromTibber, setFromTibber] = useState(false);
  const touchedRef = useRef(false); // the user typed or picked: never overwrite with Tibber's
  const rs = useRestartHandle();

  useEffect(() => {
    // No location yet: offer the coordinates of the Tibber address (the user still saves).
    if (locationSet) return;
    let cancelled = false;
    void loadTibberHome().then((home) => {
      if (cancelled || touchedRef.current) return;
      if (!home || home.latitude == null || home.longitude == null) return;
      setLat(String(home.latitude));
      setLon(String(home.longitude));
      setFromTibber(true);
    });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    readSettingsValues()
      .then((v) => {
        if (locationSet && typeof v["site.lat"] === "number") {
          setLat((prev) => prev || String(v["site.lat"]));
        }
        if (locationSet && typeof v["site.lon"] === "number") {
          setLon((prev) => prev || String(v["site.lon"]));
        }
        if (typeof v["site.kwp"] === "number") setKwp((prev) => prev || String(v["site.kwp"]));
        const ip = String(v["meters.solar_ip"] ?? "");
        setSavedSolarIp(ip);
        setSolarIp((prev) => prev.trim() || ip);
      })
      .catch(() => {
        /* the form still works with typed values */
      });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (prefillSolarIp) setSolarIp(prefillSolarIp);
  }, [prefillSolarIp]);

  const parsed = parseLatLon(lat, lon);
  const pinLat = "error" in parsed ? null : parsed.lat;
  const pinLon = "error" in parsed ? null : parsed.lon;

  async function save() {
    if (saving) return;
    setHint(null);
    setMessage(null);
    rs.setSaveError(null);
    if ("error" in parsed) {
      setHint(parsed.error === "lat" ? SETUP_LOCATION.invalidLat : SETUP_LOCATION.invalidLon);
      return;
    }
    const payload: Record<string, unknown> = { "site.lat": parsed.lat, "site.lon": parsed.lon };
    const kwpNum = Number(kwp.replace(",", "."));
    if (kwp.trim() && Number.isFinite(kwpNum)) payload["site.kwp"] = kwpNum;
    const ip = solarIp.trim();
    if (ip && ip !== savedSolarIp.trim()) {
      const ipHint = privateIpv4Hint(ip);
      if (ipHint) {
        setHint(ipHint);
        return;
      }
      payload["meters.solar_ip"] = ip;
    }
    setSaving(true);
    try {
      const res = await postSetup(payload);
      if (!res.ok) {
        rs.setSaveError(res.message);
        return;
      }
      setMessage(SETUP_LOCATION.saved);
      onSaved();
      if (res.restartRequired) {
        if (restartAvailable === false) rs.setPhase("manual_restart");
        else {
          rs.setPhase("restarting");
          await requestRestart(rs.handle);
        }
      }
    } catch {
      rs.setSaveError("Opslaan is niet gelukt. Probeer het opnieuw.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="setup-location-wizard" data-testid="setup-location-wizard">
      <p className="setup-forecast-note" data-testid="setup-forecast-note" role="status">
        {forecastNote(forecastKwh)}
      </p>
      <WizardRestartStatus
        phase={rs.phase}
        restartingMessage={LOCATION_RESTART_MESSAGE}
        restartingTestId="setup-location-restarting"
        manualTestId="setup-location-restart-manual-hint"
      />
      {(rs.phase === "form" || rs.pollTimedOut) && (
        <>
          <p className="setup-wizard-hint">{SETUP_LOCATION.hint}</p>
          {fromTibber && (
            <p className="setup-wizard-hint" role="status" data-testid="setup-location-from-tibber">
              {SETUP_LOCATION.fromTibber}
            </p>
          )}
          <SetupMap
            lat={pinLat}
            lon={pinLon}
            onPick={(la, lo) => {
              touchedRef.current = true;
              setFromTibber(false);
              setLat(String(la));
              setLon(String(lo));
            }}
          />
          <div className="setup-coords">
            <div>
              <label className="setup-field-label" htmlFor="setup-lat">{SETUP_LOCATION.lat}</label>
              <input
                id="setup-lat"
                className="setup-field-input"
                data-testid="setup-lat"
                inputMode="decimal"
                value={lat}
                onChange={(e) => {
                  touchedRef.current = true;
                  setFromTibber(false);
                  setLat(e.target.value);
                }}
              />
            </div>
            <div>
              <label className="setup-field-label" htmlFor="setup-lon">{SETUP_LOCATION.lon}</label>
              <input
                id="setup-lon"
                className="setup-field-input"
                data-testid="setup-lon"
                inputMode="decimal"
                value={lon}
                onChange={(e) => {
                  touchedRef.current = true;
                  setFromTibber(false);
                  setLon(e.target.value);
                }}
              />
            </div>
            <div>
              <label className="setup-field-label" htmlFor="setup-kwp">{SETUP_LOCATION.kwp}</label>
              <input
                id="setup-kwp"
                className="setup-field-input"
                data-testid="setup-kwp"
                inputMode="decimal"
                value={kwp}
                onChange={(e) => setKwp(e.target.value)}
              />
            </div>
          </div>
          <label className="setup-field-label" htmlFor="setup-solar-ip">{SETUP_LOCATION.solarIp}</label>
          <input
            id="setup-solar-ip"
            className="setup-field-input"
            data-testid="setup-solar-ip"
            autoComplete="off"
            value={solarIp}
            onChange={(e) => setSolarIp(e.target.value)}
            placeholder="192.168.1.20"
          />
          {hint && <p className="setup-wizard-hint" role="alert">{hint}</p>}
          {rs.saveError && <p className="setup-wizard-error" role="alert">{rs.saveError}</p>}
          {message && <p className="setup-wizard-success" role="status">{message}</p>}
          <WizardFormRestartExtras
            pollTimedOut={rs.pollTimedOut}
            busyMsg={rs.busyMsg}
            reloadTestId="setup-location-manual-reload"
          />
          <button
            type="button"
            className="btn primary setup-battery-save"
            data-testid="setup-location-save"
            onClick={() => void save()}
            disabled={saving}
          >
            {SETUP_LOCATION.save}
          </button>
        </>
      )}
    </div>
  );
}

// ---- #295 optional EV --------------------------------------------------------------------------

export function EvStep({
  prefillCarIp,
  requestRestart,
  restartAvailable,
  onSaved,
  onLater,
}: {
  prefillCarIp: string;
  requestRestart: RequestRestart;
  restartAvailable: boolean | null;
  onSaved: () => void;
  onLater: () => void;
}) {
  const [carIp, setCarIp] = useState(prefillCarIp);
  const [hint, setHint] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const rs = useRestartHandle();

  useEffect(() => {
    readSettingsValues()
      .then((v) => {
        const ip = String(v["meters.car_ip"] ?? "");
        setCarIp((prev) => prev.trim() || ip);
      })
      .catch(() => {
        /* typed value still works */
      });
  }, []);

  useEffect(() => {
    if (prefillCarIp) setCarIp(prefillCarIp);
  }, [prefillCarIp]);

  async function save() {
    if (saving) return;
    setMessage(null);
    rs.setSaveError(null);
    const ipHint = carIp.trim() ? privateIpv4Hint(carIp) : SETUP_EV.missingIp;
    setHint(ipHint);
    if (ipHint) return;
    setSaving(true);
    try {
      const res = await postSetup({ "meters.car_ip": carIp.trim() });
      if (!res.ok) {
        rs.setSaveError(res.message);
        return;
      }
      setMessage(SETUP_EV.saved);
      onSaved();
      if (res.restartRequired) {
        if (restartAvailable === false) rs.setPhase("manual_restart");
        else {
          rs.setPhase("restarting");
          await requestRestart(rs.handle);
        }
      }
    } catch {
      rs.setSaveError("Opslaan is niet gelukt. Probeer het opnieuw.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="setup-ev-wizard" data-testid="setup-ev-wizard">
      <WizardRestartStatus
        phase={rs.phase}
        restartingMessage={EV_RESTART_MESSAGE}
        restartingTestId="setup-ev-restarting"
        manualTestId="setup-ev-restart-manual-hint"
      />
      {(rs.phase === "form" || rs.pollTimedOut) && (
        <>
          <p className="setup-wizard-hint">{SETUP_EV.hint}</p>
          <label className="setup-field-label" htmlFor="setup-car-ip">{SETUP_EV.carIp}</label>
          <input
            id="setup-car-ip"
            className="setup-field-input"
            data-testid="setup-car-ip"
            autoComplete="off"
            value={carIp}
            onChange={(e) => setCarIp(e.target.value)}
            placeholder="192.168.1.30"
          />
          {hint && <p className="setup-wizard-hint" role="alert">{hint}</p>}
          {rs.saveError && <p className="setup-wizard-error" role="alert">{rs.saveError}</p>}
          {message && <p className="setup-wizard-success" role="status">{message}</p>}
          <WizardFormRestartExtras
            pollTimedOut={rs.pollTimedOut}
            busyMsg={rs.busyMsg}
            reloadTestId="setup-ev-manual-reload"
          />
          <div className="setup-row-actions">
            <button
              type="button"
              className="btn primary"
              data-testid="setup-ev-save"
              onClick={() => void save()}
              disabled={saving}
            >
              {SETUP_EV.save}
            </button>
            <button
              type="button"
              className="btn secondary"
              data-testid="setup-ev-later"
              onClick={onLater}
            >
              {SETUP_EV.later}
            </button>
          </div>
        </>
      )}
    </div>
  );
}
