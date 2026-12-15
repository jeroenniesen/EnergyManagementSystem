// B-74 / #84 slice 2: render the structured /api/battery-plan `reason` object as factual
// detail rows (chosen window, rejected alternative, benefit, risk, safety, gates).
// Same object as diagnostics.decision_reason and the export-package manifest — no parallel copy.
import type { DecisionReason } from "./decisionWhy";
import { eur } from "./format";
import { tr } from "./i18n";
import { CHARGE_BLOCKED_BY_CAP } from "./labels";

function clockRange(start: string | null | undefined, end: string | null | undefined): string | null {
  if (!start && !end) return null;
  const fmt = (iso: string) => {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  };
  if (start && end) return `${fmt(start)}–${fmt(end)}`;
  return fmt(start || end || "");
}

function gateChips(gates: DecisionReason["gates"]): string[] {
  const chips: string[] = [];
  if (gates.validator_code) chips.push(`validator: ${gates.validator_code}`);
  if (gates.failsafe) chips.push("failsafe");
  if (gates.dwell) chips.push("dwell");
  if (gates.cap_reached) chips.push("cap reached");
  if (gates.unconfirmed) chips.push("unconfirmed");
  return chips;
}

function safetyLabel(
  safety: DecisionReason["safety_constraint"],
  gates: DecisionReason["gates"],
): string {
  if (safety.action === "paused") {
    if (safety.message) {
      return `${safety.message}${safety.code ? ` (${safety.code})` : ""}`;
    }
    return safety.code || "Paused safely";
  }
  // Dwell / cap / unconfirmed do not set action=paused — say so instead of "no safety hold".
  const holds: string[] = [];
  if (gates.dwell) holds.push("dwell");
  if (gates.cap_reached) holds.push("daily cap");
  if (gates.unconfirmed) holds.push("unconfirmed write");
  if (holds.length > 0) {
    return `Proceed — held by ${holds.join(", ")}`;
  }
  return "Proceed — no safety hold";
}

/** Structured reason detail — facts only from the DecisionReason object. */
export function DecisionReasonDetails({
  reason,
  capBlockedAlert = false,
}: {
  reason: DecisionReason | null | undefined;
  /** True when /api/alerts currently includes `charge_blocked_by_cap` (#316). */
  capBlockedAlert?: boolean;
}) {
  if (!reason) return null;
  const chosen = reason.chosen_window;
  const alt = reason.rejected_alternative;
  const benefit = reason.expected_benefit;
  const risk = reason.risk;
  const safety = reason.safety_constraint;
  const chips = gateChips(reason.gates);
  const windowClock = chosen ? clockRange(chosen.start, chosen.end) : null;
  const priceHint =
    chosen?.eur_per_kwh_min != null && Number.isFinite(chosen.eur_per_kwh_min)
      ? `${eur(chosen.eur_per_kwh_min)}/kWh`
      : null;

  return (
    <dl className="decision-reason-details" data-testid="decision-reason-details">
      {reason.summary && (
        <div className="decision-reason-row" data-testid="decision-reason-summary">
          <dt>{tr("Samenvatting", "Summary")}</dt>
          <dd>{reason.summary}</dd>
        </div>
      )}
      {chosen && (
        <div className="decision-reason-row" data-testid="decision-reason-chosen">
          <dt>{tr("Gekozen moment", "Chosen window")}</dt>
          <dd>
            {chosen.label || chosen.intent || "—"}
            {windowClock ? ` · ${windowClock}` : ""}
            {priceHint ? ` · ${tr("vanaf", "from")} ${priceHint}` : ""}
          </dd>
        </div>
      )}
      {alt && (
        <div className="decision-reason-row" data-testid="decision-reason-rejected">
          <dt>{tr("Niet gekozen", "Rejected alternative")}</dt>
          <dd>{alt.reason}</dd>
        </div>
      )}
      {benefit && (
        <div className="decision-reason-row" data-testid="decision-reason-benefit">
          <dt>{tr("Verwacht voordeel", "Expected benefit")}</dt>
          <dd>
            {typeof benefit.eur === "number" && Number.isFinite(benefit.eur)
              ? `≈ ${eur(benefit.eur)}${benefit.summary ? ` — ${benefit.summary}` : ""}`
              : benefit.summary}
          </dd>
        </div>
      )}
      {risk && (
        <div className="decision-reason-row" data-testid="decision-reason-risk">
          <dt>{tr("Risico", "Risk")}</dt>
          <dd>{risk.summary}</dd>
        </div>
      )}
      <div className="decision-reason-row" data-testid="decision-reason-safety">
        <dt>{tr("Veiligheid", "Safety")}</dt>
        <dd>{safetyLabel(safety, reason.gates)}</dd>
      </div>
      {chips.length > 0 && (
        <div className="decision-reason-row" data-testid="decision-reason-gates">
          <dt>{tr("Voorwaarden", "Gates")}</dt>
          <dd className="decision-reason-gates">
            {chips.map((c) => (
              <span key={c} className="decision-reason-chip">
                {c}
              </span>
            ))}
            {capBlockedAlert && reason.gates.cap_reached && (
              <span className="decision-reason-chip" data-testid="cap-blocked-alert">
                {CHARGE_BLOCKED_BY_CAP.chipNote}
              </span>
            )}
          </dd>
        </div>
      )}
    </dl>
  );
}
