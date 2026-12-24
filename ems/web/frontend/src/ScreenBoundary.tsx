import { Component, Suspense, type ReactNode } from "react";

import { tr } from "./i18n";

/** Loads a screen on demand. If its file cannot be fetched (EMS unreachable, or replaced by an
 *  upgrade while this page was open), show a way out instead of a blank app. */
export class ScreenBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    if (this.state.failed) {
      return (
        <section className="alerts" role="alert" data-testid="screen-failed">
          <div className="alert-item">
            <span className="alert-message">
              {tr("Dit scherm kon niet worden geladen.", "This screen could not be loaded.")}
            </span>
            <button type="button" className="btn-ghost" onClick={() => location.reload()}>
              {tr("Opnieuw laden", "Reload")}
            </button>
          </div>
        </section>
      );
    }
    return <Suspense fallback={<progress aria-label={tr("Laden…", "Loading…")} />}>{this.props.children}</Suspense>;
  }
}
