import { useEffect, useState } from "react";

import { apiFetch } from "./auth";
import { tr } from "./i18n";
import {
  kindLabel,
  type HaProbeDevice,
  type HaProbeResult,
  type HaWizardStep,
  probeErrorMessage,
  tokenCreateUrl,
  trimHaUrl,
  validateHaUrlClient,
} from "./haWizardHelpers";

type SettingsValues = Record<string, string | number | boolean>;

type Props = {
  values: SettingsValues;
  canOperate?: boolean;
  onSaved?: () => void;
};

/**
 * Settings → Appliances: step-by-step Home Assistant link (#263).
 * Owns its own POSTs (consumers.ha.* are hidden from the generic schema list).
 */
export function HaWizard({ values, canOperate = true, onSaved }: Props) {
  const connected = Boolean(values["consumers.ha.token.__set"]);
  const storedUrl = String(values["consumers.ha.url"] || "");
  const enabled = Boolean(values["consumers.ha.enabled"]);

  const [step, setStep] = useState<HaWizardStep>(connected ? "status" : "url");
  const [url, setUrl] = useState(storedUrl);
  const [token, setToken] = useState("");
  const [showToken, setShowToken] = useState(false);
  const [urlHint, setUrlHint] = useState<string | null>(null);
  const [httpWarn, setHttpWarn] = useState(false);
  const [busy, setBusy] = useState(false);
  const [leaving, askLeave] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [probe, setProbe] = useState<HaProbeResult | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [manualId, setManualId] = useState("");
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  useEffect(() => {
    if (connected) setStep("status");
  }, [connected]);

  useEffect(() => {
    // Prefill selection from stored device ids when entering pick.
    if (step !== "pick") return;
    try {
      const raw = String(values["consumers.ha.device_ids"] || "[]");
      const ids = JSON.parse(raw) as unknown;
      if (Array.isArray(ids)) {
        setSelected(new Set(ids.map(String).filter(Boolean)));
      }
    } catch {
      /* ignore */
    }
  }, [step, values]);

  function beginConnect() {
    setError(null);
    setStatusMsg(null);
    setToken("");
    setProbe(null);
    setStep("url");
  }

  function onUrlNext() {
    const check = validateHaUrlClient(url);
    if (!check.ok) {
      setUrlHint(check.error ?? null);
      setHttpWarn(false);
      return;
    }
    setUrl(check.normalized);
    setUrlHint(null);
    setHttpWarn(Boolean(check.httpLanWarning));
    setStep("create_token");
  }

  async function runTest() {
    setBusy(true);
    setError(null);
    try {
      const body: Record<string, string | boolean> = {
        url: trimHaUrl(url) || storedUrl,
      };
      if (token.trim()) body.token = token.trim();
      else body.use_stored_token = true;
      const r = await apiFetch("/api/consumers/ha/test-connection", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const data = (await r.json().catch(() => ({}))) as HaProbeResult & { detail?: string };
      if (r.status === 429) {
        setError(tr("Te veel controles achter elkaar. Wacht een minuut en probeer opnieuw.", "Too many connection tests. Wait a minute and try again."));
        return;
      }
      setProbe(data);
      if (!data.ok) {
        setError(probeErrorMessage(data));
        return;
      }
      if (data.url) setUrl(data.url);
      const devices = data.devices ?? [];
      setSelected((prev) => {
        const next = new Set(prev);
        for (const d of devices) next.add(d.id);
        return next;
      });
      setStep("pick");
    } catch {
      setError(tr("Geen verbinding met EMS. Probeer opnieuw.", "Couldn’t reach EMS to test the connection. Try again."));
    } finally {
      setBusy(false);
    }
  }

  function toggleDevice(id: string) {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  function addManual() {
    const id = manualId.trim();
    if (!id || !id.includes(".")) return;
    setSelected((prev) => new Set(prev).add(id));
    setManualId("");
  }

  async function saveConnection() {
    setBusy(true);
    setError(null);
    try {
      const payload: Record<string, string | boolean> = {
        "consumers.ha.url": trimHaUrl(url) || storedUrl,
        "consumers.ha.enabled": true,
        "consumers.ha.device_ids": JSON.stringify([...selected]),
      };
      if (token.trim()) payload["consumers.ha.token"] = token.trim();
      const r = await apiFetch("/api/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!r.ok) {
        setError(tr("Opslaan is niet gelukt. Controleer de velden en probeer opnieuw.", "Couldn’t save the Home Assistant link. Check the fields and try again."));
        return;
      }
      setStep("done");
      setStatusMsg(tr("Opgeslagen. Start EMS opnieuw om Home Assistant te gebruiken.", "Saved. Restart EMS to start using Home Assistant."));
      onSaved?.();
    } catch {
      setError(tr("Opslaan is niet gelukt.", "Couldn’t save the Home Assistant link."));
    } finally {
      setBusy(false);
    }
  }

  async function disconnect() {
    askLeave(false);
    if (!canOperate) return;
    setBusy(true);
    setError(null);
    try {
      const r = await apiFetch("/api/consumers/ha/disconnect", { method: "POST" });
      if (!r.ok) {
        setError(tr("Ontkoppelen is niet gelukt.", "Couldn’t disconnect Home Assistant."));
        return;
      }
      setToken("");
      setProbe(null);
      setSelected(new Set());
      setStep("url");
      setStatusMsg(tr("Ontkoppeld. Start EMS opnieuw om dit af te ronden.", "Disconnected. Restart EMS to finish."));
      onSaved?.();
    } catch {
      setError(tr("Ontkoppelen is niet gelukt.", "Couldn’t disconnect Home Assistant."));
    } finally {
      setBusy(false);
    }
  }

  const devices: HaProbeDevice[] = probe?.devices ?? [];

  return (
    <section className="ha-wizard" data-testid="ha-wizard">
      <h3 className="ha-wizard-title">Home Assistant</h3>
      <p className="ha-wizard-lead">
        {tr("Koppel je wasmachine en droger via Home Assistant. EMS leest alleen de status en start niets.", "Link washers and dryers from Home Assistant. EMS only reads status and never starts a cycle.")}
      </p>

      {statusMsg && (
        <p className="ha-wizard-status" data-testid="ha-wizard-status" role="status">
          {statusMsg}
        </p>
      )}
      {error && (
        <p className="ha-wizard-error" data-testid="ha-wizard-error" role="alert">
          {error}
        </p>
      )}

      {step === "status" && connected && (
        <div className="ha-wizard-panel" data-testid="ha-wizard-connected">
          <p>
            <strong>{enabled ? tr("Verbonden", "Connected") : tr("Token bewaard (uit)", "Token saved (disabled)")}</strong>
            {storedUrl ? <> · {storedUrl}</> : null}
          </p>
          {leaving && <p role="alert">{tr("EMS krijgt dan geen metingen meer van je stekkers via Home Assistant.", "EMS then gets no more readings from your plugs through Home Assistant.")}</p>}
          <div className="ha-wizard-actions">
            <button
              type="button"
              className="btn-ghost"
              disabled={!canOperate || busy}
              onClick={() => void runTest()}
              data-testid="ha-wizard-choose"
            >
              {busy ? tr("Even geduld…", "One moment…") : tr("Apparaten kiezen", "Choose appliances")}
            </button>
            <button
              type="button"
              className="btn-ghost"
              disabled={!canOperate || busy}
              onClick={beginConnect}
              data-testid="ha-wizard-replace"
            >
              {tr("Token vervangen", "Replace token")}
            </button>
            <button
              type="button"
              className="btn-ghost"
              disabled={!canOperate || busy}
              onClick={() => (leaving ? void disconnect() : askLeave(true))}
              data-testid="ha-wizard-disconnect"
            >
              {leaving ? tr("Ja, ontkoppelen", "Yes, disconnect") : tr("Ontkoppelen", "Disconnect")}
            </button>
            {leaving && <button type="button" className="btn-ghost" onClick={() => askLeave(false)}>{tr("Annuleren", "Cancel")}</button>}
          </div>
        </div>
      )}

      {step === "url" && (
        <div className="ha-wizard-panel" data-testid="ha-wizard-step-url">
          <label className="ha-wizard-label" htmlFor="ha-url">
            {tr("Adres van Home Assistant", "Home Assistant address")}
          </label>
          <input
            id="ha-url"
            className="ha-wizard-input"
            value={url}
            disabled={!canOperate || busy}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="http://homeassistant.local:8123"
            autoComplete="off"
            data-testid="ha-wizard-url"
          />
          <p className="ha-wizard-hint">
            {tr("Bijvoorbeeld http://homeassistant.local:8123 of je Nabu Casa-adres.", "For example http://homeassistant.local:8123 or your Nabu Casa address.")}
          </p>
          {urlHint && <p className="ha-wizard-error">{urlHint}</p>}
          <div className="ha-wizard-actions">
            <button
              type="button"
              className="btn-primary"
              disabled={!canOperate || busy}
              onClick={onUrlNext}
              data-testid="ha-wizard-url-next"
            >
              {tr("Verder", "Next")}
            </button>
          </div>
        </div>
      )}

      {step === "create_token" && (
        <div className="ha-wizard-panel" data-testid="ha-wizard-step-create">
          {httpWarn && (
            <p className="ha-wizard-warn" data-testid="ha-wizard-http-warn">
              {tr("Dit adres is buiten je thuisnetwerk en niet beveiligd. Gebruik https://, anders is je token onderweg te lezen.", "This address is outside your home network and not secured. Use https://, or your token can be read on the way.")}
            </p>
          )}
          <ol className="ha-wizard-steps">
            <li>
              {tr("Open", "Open")}{" "}
              <a
                href={tokenCreateUrl(url)}
                target="_blank"
                rel="noreferrer"
                data-testid="ha-wizard-token-link"
              >
                {tokenCreateUrl(url)}
              </a>
              {" "}{tr("(Profiel → Beveiliging).", "(Profile → Security).")}
            </li>
            <li>{tr("Kies bij Langlevende toegangstokens voor Token aanmaken.", "Under Long-lived access tokens, choose Create token.")}</li>
            <li>{tr("Noem de token EMS en maak hem aan.", "Name it EMS and create it.")}</li>
            <li>{tr("Kopieer de token meteen. Home Assistant toont hem maar één keer.", "Copy the token now. Home Assistant shows it only once.")}</li>
          </ol>
          <div className="ha-wizard-actions">
            <button
              type="button"
              className="btn-ghost"
              disabled={busy}
              onClick={() => setStep("url")}
            >
              {tr("Terug", "Back")}
            </button>
            <button
              type="button"
              className="btn-primary"
              disabled={!canOperate || busy}
              onClick={() => setStep("paste_token")}
              data-testid="ha-wizard-create-next"
            >
              {tr("Ik heb de token", "I have the token")}
            </button>
          </div>
        </div>
      )}

      {step === "paste_token" && (
        <div className="ha-wizard-panel" data-testid="ha-wizard-step-paste">
          {httpWarn && (
            <p className="ha-wizard-warn" data-testid="ha-wizard-http-warn">
              {tr("Dit adres is buiten je thuisnetwerk en niet beveiligd. Gebruik https://, anders is je token onderweg te lezen.", "This address is outside your home network and not secured. Use https://, or your token can be read on the way.")}
            </p>
          )}
          <label className="ha-wizard-label" htmlFor="ha-token">
            {tr("Toegangstoken", "Long-lived access token")}
          </label>
          <div className="ha-wizard-token-row">
            <input
              id="ha-token"
              className="ha-wizard-input"
              type={showToken ? "text" : "password"}
              value={token}
              disabled={!canOperate || busy}
              onChange={(e) => setToken(e.target.value)}
              autoComplete="off"
              data-testid="ha-wizard-token"
            />
            <button
              type="button"
              className="btn-ghost"
              onClick={() => setShowToken((v) => !v)}
              data-testid="ha-wizard-token-toggle"
            >
              {showToken ? tr("Verberg", "Hide") : tr("Toon", "Show")}
            </button>
          </div>
          <div className="ha-wizard-actions">
            <button
              type="button"
              className="btn-ghost"
              disabled={busy}
              onClick={() => setStep("create_token")}
            >
              {tr("Terug", "Back")}
            </button>
            <button
              type="button"
              className="btn-primary"
              disabled={!canOperate || busy || !token.trim()}
              onClick={() => {
                setToken(token.trim());
                setStep("test");
              }}
              data-testid="ha-wizard-paste-next"
            >
              {tr("Verder", "Next")}
            </button>
          </div>
        </div>
      )}

      {step === "test" && (
        <div className="ha-wizard-panel" data-testid="ha-wizard-step-test">
          {httpWarn && (
            <p className="ha-wizard-warn" data-testid="ha-wizard-http-warn">
              {tr("Dit adres is buiten je thuisnetwerk en niet beveiligd. Gebruik https://, anders is je token onderweg te lezen.", "This address is outside your home network and not secured. Use https://, or your token can be read on the way.")}
            </p>
          )}
          <p>{tr("EMS vraagt Home Assistant welke apparaten er zijn.", "EMS asks Home Assistant which appliances there are.")}</p>
          <div className="ha-wizard-actions">
            <button
              type="button"
              className="btn-ghost"
              disabled={busy}
              onClick={() => setStep("paste_token")}
            >
              {tr("Terug", "Back")}
            </button>
            <button
              type="button"
              className="btn-primary"
              disabled={!canOperate || busy}
              onClick={() => void runTest()}
              data-testid="ha-wizard-test"
            >
              {busy ? tr("Controleren…", "Testing…") : tr("Controleer verbinding", "Test connection")}
            </button>
          </div>
        </div>
      )}

      {step === "pick" && (
        <div className="ha-wizard-panel" data-testid="ha-wizard-step-pick">
          <p className="ha-wizard-hint">{tr("Kies de apparaten die je in EMS wilt zien.", "Choose the appliances you want to see in EMS.")}</p>
          {probe?.warning === "no_devices" && (
            <p className="ha-wizard-warn">{tr("Geen wasmachine of droger gevonden. Je kunt een apparaat zelf toevoegen.", "No washer or dryer found. You can add an appliance yourself.")}</p>
          )}
          <ul className="ha-wizard-devices">
            {devices.map((d) => (
              <li key={d.id}>
                <label>
                  <input
                    type="checkbox"
                    checked={selected.has(d.id)}
                    disabled={!canOperate || busy}
                    onChange={() => toggleDevice(d.id)}
                    data-testid={`ha-wizard-device-${d.id}`}
                  />
                  <span>{d.name}</span>
                  <span className="ha-wizard-kind">
                    {kindLabel(d.kind)}
                  </span>
                </label>
              </li>
            ))}
          </ul>
          <div className="ha-wizard-manual">
            <label className="ha-wizard-label" htmlFor="ha-manual">
              {tr("Apparaat zelf toevoegen met de entiteit-ID", "Add entity id manually")}
            </label>
            <div className="ha-wizard-token-row">
              <input
                id="ha-manual"
                className="ha-wizard-input"
                value={manualId}
                disabled={!canOperate || busy}
                onChange={(e) => setManualId(e.target.value)}
                placeholder="switch.washer"
                data-testid="ha-wizard-manual"
              />
              <button
                type="button"
                className="btn-ghost"
                disabled={!canOperate || busy || !manualId.trim()}
                onClick={addManual}
                data-testid="ha-wizard-manual-add"
              >
                {tr("Toevoegen", "Add")}
              </button>
            </div>
            {[...selected]
              .filter((id) => !devices.some((d) => d.id === id))
              .map((id) => (
                <label key={id} className="ha-wizard-manual-item">
                  <input
                    type="checkbox"
                    checked
                    disabled={!canOperate || busy}
                    onChange={() => toggleDevice(id)}
                  />
                  <span>{id}</span>
                </label>
              ))}
          </div>
          <div className="ha-wizard-actions">
            <button
              type="button"
              className="btn-ghost"
              disabled={busy}
              onClick={() => setStep("test")}
            >
              {tr("Terug", "Back")}
            </button>
            <button
              type="button"
              className="btn-primary"
              disabled={!canOperate || busy}
              onClick={() => void saveConnection()}
              data-testid="ha-wizard-save"
            >
              {busy ? tr("Opslaan…", "Saving…") : tr("Opslaan", "Save")}
            </button>
          </div>
        </div>
      )}

      {step === "done" && (
        <div className="ha-wizard-panel" data-testid="ha-wizard-step-done">
          <p>
            {tr("Home Assistant is opgeslagen.", "Home Assistant is saved.")}
          </p>
          <p className="ha-wizard-hint">
            {tr("Start EMS nog één keer opnieuw.", "Restart EMS once more.")}
          </p>
          <div className="ha-wizard-actions">
            <button
              type="button"
              className="btn-primary"
              onClick={() => setStep("status")}
              data-testid="ha-wizard-done"
            >
              {tr("Klaar", "Done")}
            </button>
          </div>
        </div>
      )}

      {!connected && step === "status" && (
        <div className="ha-wizard-actions">
          <button
            type="button"
            className="btn-primary"
            disabled={!canOperate}
            onClick={beginConnect}
            data-testid="ha-wizard-start"
          >
            {tr("Koppel Home Assistant", "Connect Home Assistant")}
          </button>
        </div>
      )}
    </section>
  );
}
