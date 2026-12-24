/** Manage → System: download a copy of all data, or go back to an earlier one. Admin only. */
import { useCallback, useEffect, useRef, useState } from "react";

import { apiFetch } from "./auth";
import { tr } from "./i18n";

type Backup = { name: string; bytes: number; made_at: string };
type Overview = { backups: Backup[]; free_bytes: number; prepared?: boolean };
type Phase = "idle" | "confirm" | "preparing" | "restarting" | "manual" | "waiting" | "timeout";

const megabytes = (bytes: number) => `${Math.max(1, Math.round(bytes / 1024 ** 2))} MB`;

function failure(reason: unknown): string {
  switch (reason) {
    case "not_ems":
      return tr("Dit bestand is geen back-up van EMS.", "This file is not an EMS backup.");
    case "newer_version":
      return tr(
        "Deze back-up komt uit een nieuwere versie. Werk EMS eerst bij.",
        "This backup comes from a newer version. Update EMS first.",
      );
    case "damaged":
      return tr(
        "Deze back-up is beschadigd. Kies een andere.",
        "This backup is damaged. Choose another one.",
      );
    case "disk_full":
      return tr(
        "Er is te weinig schijfruimte. Maak ruimte vrij en probeer het opnieuw.",
        "There is not enough disk space. Free some space and try again.",
      );
    default:
      return tr("Dat lukte niet. Probeer het opnieuw.", "That did not work. Try again.");
  }
}

export function Backups({ pollMs = 2000 }: { pollMs?: number }) {
  const [data, setData] = useState<Overview | null>(null);
  const [name, setName] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [phase, setPhase] = useState<Phase>("idle");
  const [downloading, setDownloading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const alive = useRef(true);

  const load = useCallback(async () => {
    try {
      const r = await apiFetch("/api/backups");
      if (!r.ok) return;
      const body: Overview = await r.json();
      if (!alive.current) return;
      setData(body);
      setName((current) => current || body.backups[0]?.name || "");
      if (body.prepared) setPhase((current) => (current === "idle" ? "waiting" : current));
    } catch {
      /* the card stays hidden; the rest of the page has its own message when EMS is unreachable */
    }
  }, []);

  useEffect(() => {
    alive.current = true;
    void load();
    return () => {
      alive.current = false;
    };
  }, [load]);

  async function download() {
    setDownloading(true);
    setError(null);
    try {
      const r = await apiFetch("/api/backups/download");
      if (!r.ok) {
        setError(failure((await r.json().catch(() => ({}))).reason));
        return;
      }
      const url = URL.createObjectURL(await r.blob());
      const link = document.createElement("a");
      link.href = url;
      link.download = `ems-${new Date().toISOString().slice(0, 10)}.sqlite`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 60_000);
    } catch {
      setError(failure(null));
    } finally {
      setDownloading(false);
    }
  }

  async function restart() {
    setError(null);
    const r = await apiFetch("/api/system/restart", { method: "POST" });
    const body = await r.json().catch(() => ({}));
    if (r.status !== 202) {
      setPhase(body.reason === "not_supervised" ? "manual" : "waiting");
      return;
    }
    setPhase("restarting");
    const until = Date.now() + 180_000;
    while (alive.current && Date.now() < until) {
      await new Promise((resolve) => setTimeout(resolve, pollMs));
      try {
        const live = await fetch("/health/live", { cache: "no-store" });
        if (live.ok && (await live.json()).boot_id !== body.boot_id) {
          location.reload();
          return;
        }
      } catch {
        /* restarting */
      }
    }
    if (alive.current) setPhase("timeout");
  }

  async function restore() {
    setPhase("preparing");
    setError(null);
    try {
      const r = file
        ? await apiFetch("/api/backups/restore/upload", {
            method: "POST", body: file, headers: { "Content-Type": "application/octet-stream" },
          })
        : await apiFetch("/api/backups/restore", {
            method: "POST", body: JSON.stringify({ name }), headers: { "Content-Type": "application/json" },
          });
      if (!r.ok) {
        setError(failure((await r.json().catch(() => ({}))).reason));
        setPhase("idle");
        return;
      }
      await restart();
    } catch {
      setError(failure(null));
      setPhase("idle");
    }
  }

  async function cancel() {
    setError(null);
    try {
      const r = await apiFetch("/api/backups/restore", { method: "DELETE" });
      if (r.ok) setPhase("idle");
      else setError(failure(null));
    } catch {
      setError(failure(null));
    }
  }

  const cancelButton = (
    <button type="button" className="btn-ghost" onClick={() => void cancel()} data-testid="backup-cancel">
      {tr("Niet terugzetten", "Do not restore")}
    </button>
  );

  if (!data) return null;
  const chosen = file?.name ?? name;
  return (
    <div className="export" data-testid="backups">
      <span className="metric-label">{tr("Back-up", "Backup")}</span>
      <p className="settings-group-hint">
        {tr(
          "EMS maakt elke dag een back-up op zijn eigen schijf. Download af en toe een kopie en bewaar die ergens anders. In het bestand staan je hele geschiedenis en je instellingen.",
          "EMS makes a backup on its own disk every day. Download a copy now and then and keep it somewhere else. The file holds your whole history and your settings.",
        )}{" "}
        {tr("Vrije schijfruimte:", "Free disk space:")} {megabytes(data.free_bytes)}.
      </p>
      <div className="export-links">
        <button type="button" className="btn-primary" disabled={downloading} onClick={() => void download()}
                data-testid="backup-download">
          {downloading ? tr("Back-up maken…", "Making backup…") : tr("Back-up downloaden", "Download backup")}
        </button>
      </div>

      <div className="backup-restore">
        <label>
          {tr("Back-up terugzetten", "Restore a backup")}
          <select value={name} disabled={!!file || data.backups.length === 0 || phase !== "idle"}
                  onChange={(e) => setName(e.target.value)} data-testid="backup-choice">
            {data.backups.length === 0 && <option value="">{tr("Nog geen back-up", "No backup yet")}</option>}
            {data.backups.map((b) => (
              <option key={b.name} value={b.name}>
                {new Date(b.made_at).toLocaleString(tr("nl-NL", "en-GB"), { dateStyle: "long", timeStyle: "short" })}
                {" · "}{megabytes(b.bytes)}
              </option>
            ))}
          </select>
        </label>
        <label>
          {tr("Of kies een gedownload bestand", "Or choose a downloaded file")}
          <input type="file" accept=".sqlite" disabled={phase !== "idle"} data-testid="backup-file"
                 onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
        </label>
        {phase === "idle" && (
          <button type="button" className="btn-ghost" disabled={!chosen} onClick={() => setPhase("confirm")}
                  data-testid="backup-restore">
            {tr("Terugzetten…", "Restore…")}
          </button>
        )}
      </div>

      {phase === "confirm" && (
        <div role="group" aria-label={tr("Terugzetten bevestigen", "Confirm restore")} data-testid="backup-confirm">
          <p>
            {tr(
              `EMS zet ${chosen} terug en start opnieuw. Metingen en instellingen van na die back-up verdwijnen uit EMS. Gebruikers en gekoppelde telefoons blijven zoals ze nu zijn.`,
              `EMS restores ${chosen} and restarts. Measurements and settings from after that backup disappear from EMS. Users and paired phones stay as they are now.`,
            )}
          </p>
          <p>
            {tr(
              "Daarna kijkt EMS alleen mee. Controleer je instellingen en zet de aansturing zelf weer aan.",
              "After that EMS only watches. Check your settings and switch control back on yourself.",
            )}
          </p>
          <div className="export-links">
            <button type="button" className="btn-primary" onClick={() => void restore()} data-testid="backup-confirm-yes">
              {tr("Terugzetten en herstarten", "Restore and restart")}
            </button>
            <button type="button" className="btn-ghost" onClick={() => setPhase("idle")}>
              {tr("Annuleren", "Cancel")}
            </button>
          </div>
        </div>
      )}
      {phase === "preparing" && <p role="status">{tr("Back-up controleren…", "Checking the backup…")}</p>}
      {phase === "restarting" && <p role="status">{tr("EMS start opnieuw…", "EMS is restarting…")}</p>}
      {phase === "waiting" && (
        <div role="status">
          <p>
            {tr(
              "Er staat een back-up klaar. EMS zet hem terug bij de eerstvolgende herstart binnen een uur. Lukt herstarten niet, dan stuurt EMS de batterij nu aan: zet de batterij op automatisch of probeer het over een paar minuten opnieuw.",
              "A backup is ready. EMS restores it at the next restart within an hour. If restarting does not work, EMS is controlling the battery now: set the battery to automatic or try again in a few minutes.",
            )}
          </p>
          <div className="export-links">
            <button type="button" className="btn-primary" onClick={() => void restart().catch(() => setError(failure(null)))}>
              {tr("Nu herstarten", "Restart now")}
            </button>
            {cancelButton}
          </div>
        </div>
      )}
      {phase === "manual" && (
        <div role="status">
          <p>
            {tr("De back-up staat klaar. Herstart EMS binnen een uur met", "The backup is ready. Restart EMS within an hour with")}{" "}
            <code>./scripts/restart.sh</code>.
          </p>
          {cancelButton}
        </div>
      )}
      {phase === "timeout" && (
        <p role="alert">
          {tr(
            "EMS antwoordt nog niet. Herlaad deze pagina over een minuut.",
            "EMS does not answer yet. Reload this page in a minute.",
          )}
        </p>
      )}
      {error && <p role="alert">{error}</p>}
    </div>
  );
}
