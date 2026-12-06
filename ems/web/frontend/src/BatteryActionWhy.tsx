// B-33 / #85: disclosure that shows a 1–2 sentence "waarom" for the current battery action
// after one tap. Hidden by default.
// Slice 1: laden / vasthouden / zelfconsumptie / volle-snelheid.
// Slice 2: reserve, gepauzeerde staten, vermogensgrens-varianten.
// B-74 / #84 slice 2: same disclosure also renders the structured reason fields so web,
// logs and diagnostics tell one story from the /api/battery-plan reason object.
import { DecisionReasonDetails } from "./DecisionReasonDetails";
import {
  batteryActionLabel,
  formatBatteryActionWhy,
  type DecisionReason,
} from "./decisionWhy";
import { tr } from "./i18n";

export function BatteryActionWhy({
  currentAction,
  reason,
  dryRun,
  overrideActive = false,
  capBlockedAlert = false,
}: {
  currentAction: string | null | undefined;
  reason: DecisionReason | null | undefined;
  dryRun: boolean;
  overrideActive?: boolean;
  capBlockedAlert?: boolean;
}) {
  if (!reason) return null;

  const floorHold =
    (currentAction === "hold" || currentAction === "discharge")
    && /vloer/i.test(reason.summary ?? "");
  const waarom =
    currentAction != null
      ? formatBatteryActionWhy(reason, currentAction, { dryRun, overrideActive })
      : formatBatteryActionWhy(reason, "paused", { dryRun, overrideActive });
  const actionLabel = floorHold
    ? tr("Op de vloer — huis op net", "At the floor — house on grid")
    : batteryActionLabel(currentAction, reason);

  return (
    <section
      className="battery-action-why"
      data-testid="battery-action-why"
      data-action={currentAction ?? "unknown"}
      data-dry-run={dryRun ? "true" : "false"}
      aria-label={`${tr("Nu", "Now")}: ${actionLabel}`}
    >
      <div className="battery-action-why-row">
        <span className="battery-action-why-label" data-testid="battery-action-label">
          {tr("Nu", "Now")}: {actionLabel}
        </span>
        <details className="battery-action-why-details" data-testid="battery-action-why-details">
          <summary
            className="battery-action-why-toggle"
            data-testid="battery-action-why-toggle"
            aria-label={tr(`Waarom ${actionLabel}?`, `Why ${actionLabel}?`)}
          >
            {tr("Waarom?", "Why?")}
          </summary>
          {waarom && (
            <p className="battery-action-why-text" data-testid="battery-action-why-text">
              {waarom}
            </p>
          )}
          <DecisionReasonDetails reason={reason} capBlockedAlert={capBlockedAlert} />
        </details>
      </div>
    </section>
  );
}
