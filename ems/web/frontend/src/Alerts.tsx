import { useState } from "react";

import { alertCopy, type AlertCopy, type AlertItem } from "./alertCopy";
import { tr } from "./i18n";

const RANK: Record<string, number> = { critical: 3, warning: 2, info: 1 };
const LINK = { prices: "manage/settings/prices", forecast: "manage/settings/site" };

/** Every notice in the app: one line, and one sentence with one button after a tap. */
export function Alerts({ alerts, settings, operate, retry, control }: {
  alerts: AlertItem[];
  /** This person may open the settings. */
  settings: boolean;
  /** This person may control the battery by hand. */
  operate: boolean;
  /** Ask the server again. Resolves when the new list is on screen. */
  retry: () => Promise<void>;
  control: () => void;
}) {
  const sorted = [...alerts].sort((a, b) => (RANK[b.severity] ?? 0) - (RANK[a.severity] ?? 0));
  // The badge at the top already says that EMS only watches. It is no news next to a problem.
  const shown = sorted.length > 1 ? sorted.filter((a) => a.key !== "dry_run_active") : sorted;
  const watching = alerts.some((a) => a.key === "dry_run_active" || a.key === "no_live_prices");
  if (!shown.length) return null;
  const rows = shown.map((a) => <Line key={a.key} {...{ alert: a, watching, settings, operate, retry, control }} />);
  return (
    <section className="alerts" data-testid="alerts">
      {shown.length === 1 ? rows : (
        <details className={`alert-line alert-${shown[0].severity}`}>
          <summary>{shown.length} {tr("meldingen", "notices")}</summary>
          <div className="alert-group">{rows}</div>
        </details>
      )}
    </section>
  );
}

function Line({ alert, watching, settings, operate, retry, control }: {
  alert: AlertItem; watching: boolean; settings: boolean; operate: boolean; retry: () => Promise<void>; control: () => void;
}) {
  const [busy, wait] = useState(false);
  const copy = alertCopy(alert, watching);
  const allowed = copy.button === "retry" || (copy.button === "control" ? operate : settings);
  const shared = {
    className: `alert-line alert-${alert.severity}`,
    "data-severity": alert.severity,
    "data-testid": `alert-${alert.key}`,
  };
  if (!copy.text) return <p {...shared}>{copy.title}</p>;
  const labels: Record<NonNullable<AlertCopy["button"]>, string> = {
    retry: busy ? tr("Even kijken…", "Checking…") : tr("Opnieuw proberen", "Try again"),
    prices: tr("Naar stroomprijzen", "Go to electricity prices"),
    forecast: tr("Naar zonverwachting", "Go to solar forecast"),
    control: tr("Bediening openen", "Open controls"),
  };
  const press = () => {
    if (copy.button === "control") control();
    else if (copy.button === "retry") {
      wait(true);
      void retry().finally(() => wait(false));
    } else if (copy.button) window.location.hash = LINK[copy.button];
  };
  return (
    <details {...shared}>
      <summary>{copy.title}</summary>
      <p data-testid="alert-text">{copy.text}</p>
      {copy.button && allowed && <button type="button" className="btn-ghost" disabled={busy} onClick={press}>{labels[copy.button]}</button>}
    </details>
  );
}
