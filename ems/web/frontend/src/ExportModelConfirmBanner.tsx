import { useState } from "react";

import { tr } from "./i18n";
import { apiFetch } from "./auth";
import { EXPORT_MODEL_BANNER, exportModelMismatchWarning, salderingEnded } from "./labels";

export type ExportModelBannerValues = {
  exportPriceModel: string;
  exportModelConfirmed: boolean;
};

type Props = {
  values: ExportModelBannerValues | null;
  onSaved: (patch: Partial<ExportModelBannerValues>) => void;
  /** Server's word that saldering has ended (dashboard export_change / settings schema). */
  ended?: boolean;
  /** Fallback when the server says nothing (older server); injected in tests. */
  today?: Date;
};

type Model = "net_metering" | "spot_minus_tax" | "fixed";

export function ExportModelConfirmBanner({ values, onSaved, ended: serverEnded, today }: Props) {
  const [later, defer] = useState(false);
  const [pending, setPending] = useState<Model | null>(null);
  const [error, setError] = useState<string | null>(null);

  if (!values || values.exportModelConfirmed) {
    return null;
  }

  const ended = serverEnded ?? salderingEnded(today ?? new Date());
  const mismatch = ended ? null : exportModelMismatchWarning(values.exportPriceModel);
  const busy = pending !== null;
  if (later) {
    const assumption = values.exportPriceModel === "fixed" ? EXPORT_MODEL_BANNER.fixed
      : values.exportPriceModel === "net_metering" && !ended ? EXPORT_MODEL_BANNER.saldering
      : EXPORT_MODEL_BANNER.from2027;
    return <div role="status">
      <p>{tr("EMS rekent voorlopig met deze instelling", "EMS is using this assumption")} · {assumption}</p>
      <button type="button" className="btn-secondary" onClick={()=>defer(false)}>
        {tr("Vergoeding kiezen", "Choose export tariff")}
      </button>
    </div>;
  }

  async function choose(model: Model) {
    setPending(model);
    setError(null);
    try {
      const r = await apiFetch("/api/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          "prices.export_price_model": model,
          "prices.export_model_confirmed": true,
        }),
      });
      const b = await r.json().catch(() => ({}));
      if (!r.ok) {
        setError(b.detail === "saldering_ended" ? EXPORT_MODEL_BANNER.endedError
          : typeof b.detail === "string" ? b.detail : "Opslaan mislukt");
        return;
      }
      onSaved({
        exportPriceModel: String(b.values?.["prices.export_price_model"] ?? model),
        exportModelConfirmed: b.values?.["prices.export_model_confirmed"] === true,
      });
    } catch {
      setError("Opslaan mislukt");
    } finally {
      setPending(null);
    }
  }

  return (
    <section
      className="settings-access-bar export-model-banner"
      data-testid="export-model-banner"
      aria-labelledby="export-model-banner-title"
      aria-busy={busy}
    >
      <h2 className="settings-group-title" id="export-model-banner-title">
        {ended ? EXPORT_MODEL_BANNER.titleAfter : EXPORT_MODEL_BANNER.title}
      </h2>
      <p className="settings-group-hint">
        {ended ? EXPORT_MODEL_BANNER.bodyAfter : EXPORT_MODEL_BANNER.body}
      </p>
      {mismatch && (
        <p className="export-model-mismatch" data-testid="export-model-mismatch">
          {mismatch}
        </p>
      )}
      <div className="export-model-actions">
        {!ended && (
          <button
            type="button"
            className="btn-primary"
            data-testid="export-model-saldering"
            disabled={busy}
            aria-busy={pending === "net_metering"}
            onClick={() => choose("net_metering")}
          >
            {pending === "net_metering" ? EXPORT_MODEL_BANNER.saving : EXPORT_MODEL_BANNER.saldering}
          </button>
        )}
        <button
          type="button"
          className={ended ? "btn-primary" : "btn-secondary"}
          data-testid="export-model-from2027"
          disabled={busy}
          aria-busy={pending === "spot_minus_tax"}
          onClick={() => choose("spot_minus_tax")}
        >
          {pending === "spot_minus_tax" ? EXPORT_MODEL_BANNER.saving : EXPORT_MODEL_BANNER.from2027}
        </button>
        <button
          type="button"
          className="btn-secondary"
          data-testid="export-model-fixed"
          disabled={busy}
          aria-busy={pending === "fixed"}
          onClick={() => choose("fixed")}
        >
          {pending === "fixed" ? EXPORT_MODEL_BANNER.saving : EXPORT_MODEL_BANNER.fixed}
        </button>
        <button type="button" disabled={busy} className="btn-secondary" onClick={()=>defer(true)}>
          {tr("Weet ik nog niet", "I’m not sure yet")}
        </button>
      </div>
      {error && (
        <p className="field-error" data-testid="export-model-error" role="alert">
          {error}
        </p>
      )}
    </section>
  );
}

export function exportModelFromSettingsValues(
  values: Record<string, unknown> | null | undefined,
): ExportModelBannerValues | null {
  if (!values || !Object.prototype.hasOwnProperty.call(values, "prices.export_model_confirmed")) {
    return null;
  }
  return {
    exportPriceModel: String(values["prices.export_price_model"] ?? "spot_minus_tax"),
    exportModelConfirmed: values["prices.export_model_confirmed"] === true,
  };
}
