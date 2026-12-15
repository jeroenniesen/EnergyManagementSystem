/** Restart plumbing shared by the setup steps that save restart-tagged settings (#291–#295). */
import type { MutableRefObject } from "react";

import type { BatteryWizardPhase } from "./setupFlow";

export type WizardRestartHandle = {
  requestedRef: MutableRefObject<boolean>;
  setPhase: (phase: BatteryWizardPhase) => void;
  setPollTimedOut: (timedOut: boolean) => void;
  setBusyMsg: (msg: string | null) => void;
  setSaveError: (msg: string | null) => void;
};

export function WizardRestartStatus({
  phase,
  restartingMessage,
  restartingTestId,
  manualTestId,
}: {
  phase: BatteryWizardPhase;
  restartingMessage: string;
  restartingTestId: string;
  manualTestId: string;
}) {
  return (
    <>
      {phase === "restarting" && (
        <p className="setup-wizard-msg" data-testid={restartingTestId}>
          {restartingMessage}
        </p>
      )}
      {phase === "manual_restart" && (
        <p className="setup-wizard-msg" data-testid={manualTestId}>
          Herstart EMS handmatig met{" "}
          <code>make restart</code> of <code>scripts/restart.sh</code>, en herlaad daarna deze
          pagina.
        </p>
      )}
    </>
  );
}

export function WizardFormRestartExtras({
  pollTimedOut,
  busyMsg,
  reloadTestId,
}: {
  pollTimedOut: boolean;
  busyMsg: string | null;
  reloadTestId: string;
}) {
  return (
    <>
      {busyMsg && <p className="setup-wizard-hint" role="status">{busyMsg}</p>}
      {pollTimedOut && (
        <button
          type="button"
          className="btn secondary"
          data-testid={reloadTestId}
          onClick={() => window.location.reload()}
        >
          Pagina herladen
        </button>
      )}
    </>
  );
}
