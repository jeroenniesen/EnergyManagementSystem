/** Guided setup step for the location and the solar forecast (#294). */
import { useEffect, useRef, useState } from "react";

import { apiFetch } from "./auth";
import { SetupMap } from "./SetupMap";
import { loadTibberHome } from "./tibberHome";
import { SETUP_LOCATION } from "./setupCopy";
import {
  parseLatLon,
  type BatteryWizardPhase,
} from "./setupFlow";
import {
  WizardFormRestartExtras,
  WizardRestartStatus,
  type WizardRestartHandle,
} from "./setupRestart";

type RequestRestart = (handle: WizardRestartHandle) => Promise<void>;

const LOCATION_RESTART_MESSAGE =
  "EMS start opnieuw om je locatie te gebruiken. Dit duurt even, laat dit scherm open.";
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

// ---- #294 location + solar forecast ------------------------------------------------------------

export function forecastNote(kwh: number | null | undefined): string {
  return typeof kwh === "number" && Number.isFinite(kwh)
    ? SETUP_LOCATION.tomorrow(kwh)
    : SETUP_LOCATION.pending;
}

export function LocationStep({
  locationSet,
  forecastKwh,
  requestRestart,
  restartAvailable,
  onSaved,
}: {
  // Only prefill coordinates the user saved before; the schema default (centre of NL) is no pin.
  locationSet: boolean;
  forecastKwh: number | null | undefined;
  requestRestart: RequestRestart;
  restartAvailable: boolean | null;
  onSaved: () => void;
}) {
  const [lat, setLat] = useState("");
  const [lon, setLon] = useState("");
  const [kwp, setKwp] = useState("");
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
      })
      .catch(() => {
        /* the form still works with typed values */
      });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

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
            className="btn-primary setup-battery-save"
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
