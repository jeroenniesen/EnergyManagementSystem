// "Your week" panel (BACKLOG B-58 / roadmap P2 "Trust at a glance"): what you saved, what the
// system did, one suggested tweak — the advisor voice, on a schedule. Sits at the TOP of Insights,
// above the score grid, so a household member answers "did we do well this week?" in 10 seconds
// (the roadmap bar) before any score/number justifies it. Its own /api/digest fetch, independent
// of Insights' own day/week/month/year period picker — this is always a WEEK, with its own small
// ‹ › stepper (mirrors Insights' period-nav). Collapsible to one line (the headline itself, like
// the Advanced disclosure toggle) so it never dominates a repeat visit.
import { useCallback, useEffect, useState } from "react";

import { digestSolarSettingsBody } from "./applyLive";
import { apiFetch } from "./auth";
import { eur } from "./format";
import { WEEK_DIGEST_APPLY, digestEurNl, WEEK_DIGEST, WEEK_DIGEST_NEGATIVE_DAY } from "./labels";

type BestDay = { date: string; saved_eur: number } | null;

type NegativeDriver = { key: string; eur: number; text: string };

type NegativeDay = { date: string; saved_eur: number; drivers: NegativeDriver[] };

type Digest = {
  week_label: string;
  saved_eur: number | null;
  best_day: BestDay;
  self_sufficiency_pct: number | null;
  solar_kwh: number;
  co2_avoided_note: string | null;
  actions: { mode_switches: number; negative_soaks: number; overrides: number };
  tweak: string | null;
  headline: string;
  days_measured: number;
  days_total: number;
  negative_days?: NegativeDay[];
  /** Present only when the solar-confidence nudge is actionable (#337). */
  tweak_apply?: { key: string; value: number; current: number } | null;
};

// The trailing YYYY-MM-DD in a "Week of YYYY-MM-DD" label — mirrors ems/digest.py's own parsing,
// so the stepper can compute the adjacent week without a second round-trip just to learn the date.
function mondayOf(label: string): string | null {
  const m = label.match(/(\d{4}-\d{2}-\d{2})\s*$/);
  return m ? m[1] : null;
}

function shiftWeek(monday: string, dir: number): string {
  const dt = new Date(`${monday}T00:00:00`);
  dt.setDate(dt.getDate() + 7 * dir);
  return `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}-${String(
    dt.getDate(),
  ).padStart(2, "0")}`;
}

export function WeekDigest({ canOperate = true }: { canOperate?: boolean } = {}) {
  const [anchor, setAnchor] = useState<string>(""); // "" = let the server pick the default week
  const [digest, setDigest] = useState<Digest | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);
  const [fetchGen, setFetchGen] = useState(0);
  const [open, setOpen] = useState(true);
  const [openLossDay, setOpenLossDay] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const [applyState, setApplyState] = useState<"idle" | "saving" | "saved" | "error">("idle");

  const retry = useCallback(() => setFetchGen((g) => g + 1), []);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    setError(false);
    const url = anchor ? `/api/digest?week=${anchor}` : "/api/digest";
    apiFetch(url)
      .then((r) => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        return r.json();
      })
      .then((v: Digest) => {
        if (alive) {
          setDigest(v);
          setError(false);
        }
      })
      .catch(() => {
        if (alive) {
          setDigest(null);
          setError(true);
        }
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [anchor, fetchGen, reload]);

  if (loading && !digest) {
    return (
      <section className="week-digest" data-testid="week-digest" aria-label={WEEK_DIGEST.sectionTitle}>
        <div className="week-digest-head">
          <span className="metric-label" data-testid="week-digest-section-title">
            {WEEK_DIGEST.sectionTitle}
          </span>
        </div>
        <span className="skel-line skel-line-lg" data-testid="week-digest-loading" aria-hidden="true" />
      </section>
    );
  }

  if (error && !digest) {
    return (
      <section className="week-digest" data-testid="week-digest" aria-label={WEEK_DIGEST.sectionTitle}>
        <div className="week-digest-head">
          <span className="metric-label" data-testid="week-digest-section-title">
            {WEEK_DIGEST.sectionTitle}
          </span>
        </div>
        <div className="error" role="alert" data-testid="week-digest-error">
          <p>{WEEK_DIGEST.loadError}</p>
          <button type="button" className="btn secondary" data-testid="week-digest-retry" onClick={retry}>
            {WEEK_DIGEST.retry}
          </button>
        </div>
      </section>
    );
  }

  if (!digest) return null;

  const monday = mondayOf(digest.week_label);
  const step = (dir: number) => {
    if (monday) setAnchor(shiftWeek(monday, dir));
  };
  const partial = digest.days_measured < digest.days_total;
  const actionsTotal = digest.actions.mode_switches + digest.actions.overrides;
  const negativeDays = digest.negative_days ?? [];

  const settingHint = (key: string): string | null =>
    (WEEK_DIGEST_NEGATIVE_DAY.settingHint as Record<string, string>)[key] ?? null;

  return (
    <section className="week-digest" data-testid="week-digest" aria-label={WEEK_DIGEST.sectionTitle}>
      <div className="week-digest-head">
        <button
          type="button"
          className={`week-digest-toggle${open ? " open" : ""}`}
          data-testid="week-digest-toggle"
          aria-expanded={open}
          onClick={() => setOpen((o) => !o)}
        >
          <span className="week-digest-chevron" aria-hidden="true">
            ›
          </span>
          <span data-testid="week-digest-headline">{digest.headline}</span>
        </button>
        <div className="week-nav" role="group" aria-label={WEEK_DIGEST.chooseWeek}>
          <button
            type="button"
            className="day-nav"
            aria-label={WEEK_DIGEST.prevWeek}
            data-testid="week-digest-prev"
            disabled={!monday}
            onClick={() => step(-1)}
          >
            ‹
          </button>
          <span className="day-label" data-testid="week-digest-label">
            {digest.week_label}
          </span>
          <button
            type="button"
            className="day-nav"
            aria-label={WEEK_DIGEST.nextWeek}
            data-testid="week-digest-next"
            disabled={!monday}
            onClick={() => step(1)}
          >
            ›
          </button>
        </div>
      </div>

      {open && (
        <div className="week-digest-body" data-testid="week-digest-body">
          <div className="week-digest-hero">
            <span
              className={`week-digest-hero-val${
                digest.saved_eur != null && digest.saved_eur >= 0 ? " week-digest-hero-good" : ""
              }`}
              data-testid="week-digest-saved"
            >
              {digest.saved_eur == null ? "—" : eur(digest.saved_eur)}
            </span>
            <span className="week-digest-hero-label">{WEEK_DIGEST.savedThisWeek}</span>
          </div>

          <div className="week-digest-facts">
            <div className="week-digest-fact" data-testid="week-digest-fact-self-sufficiency">
              <div className="week-digest-fact-val">
                {digest.self_sufficiency_pct == null
                  ? "—"
                  : `${Math.round(digest.self_sufficiency_pct)}%`}
              </div>
              <div className="week-digest-fact-name">{WEEK_DIGEST.selfSufficient}</div>
            </div>
            <div className="week-digest-fact" data-testid="week-digest-fact-solar">
              <div className="week-digest-fact-val">{digest.solar_kwh % 1 === 0 ? digest.solar_kwh.toFixed(0) : digest.solar_kwh.toFixed(1)} kWh</div>
              <div className="week-digest-fact-name">{WEEK_DIGEST.fromSun}</div>
            </div>
            <div
              className="week-digest-fact"
              data-testid="week-digest-fact-actions"
              title={WEEK_DIGEST.actionsTitle(digest.actions.mode_switches, digest.actions.negative_soaks, digest.actions.overrides)}
            >
              <div className="week-digest-fact-val">{actionsTotal}</div>
              <div className="week-digest-fact-name">{WEEK_DIGEST.adjustments}</div>
            </div>
          </div>

          {digest.best_day && (
            <p className="week-digest-best-day" data-testid="week-digest-best-day">
              {WEEK_DIGEST.bestDay(digest.best_day.date, eur(digest.best_day.saved_eur))}
            </p>
          )}

          {digest.tweak && (
            <p className="advisor-hint week-digest-tweak" data-testid="week-digest-tweak">
              {digest.tweak}
            </p>
          )}

          {digest.tweak_apply && digestSolarSettingsBody(digest.tweak_apply) && (
            <div className="week-digest-apply" data-testid="week-digest-apply">
              <button
                type="button"
                className="btn-primary"
                data-testid="week-digest-apply-solar"
                disabled={!canOperate || applyState === "saving"}
                onClick={() => {
                  if (!canOperate || applyState === "saving") return;
                  const payload = digestSolarSettingsBody(digest.tweak_apply);
                  if (!payload) return;
                  setApplyState("saving");
                  apiFetch("/api/settings", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify(payload),
                  })
                    .then((r) => {
                      if (!r.ok) throw new Error(`HTTP ${r.status}`);
                      setApplyState("saved");
                      setReload((n) => n + 1);
                    })
                    .catch(() => setApplyState("error"));
                }}
              >
                {WEEK_DIGEST_APPLY.button(Math.round(digest.tweak_apply.value))}
              </button>
              {!canOperate && (
                <p className="advisor-hint" data-testid="week-digest-apply-readonly">
                  {WEEK_DIGEST_APPLY.readonly}
                </p>
              )}
              {canOperate && applyState === "saved" && (
                <p className="advisor-hint" role="status" data-testid="week-digest-apply-saved">
                  {WEEK_DIGEST_APPLY.saved}
                </p>
              )}
              {applyState === "error" && (
                <p className="fin-caveat" role="alert" data-testid="week-digest-apply-error">
                  {WEEK_DIGEST_APPLY.failed}
                </p>
              )}
            </div>
          )}

          {negativeDays.length > 0 && (
            <div className="week-digest-loss-days" data-testid="week-digest-loss-days">
              <p className="week-digest-loss-title">{WEEK_DIGEST_NEGATIVE_DAY.sectionTitle}</p>
              <ul className="week-digest-loss-list">
                {negativeDays.map((day) => {
                  const expanded = openLossDay === day.date;
                  return (
                    <li key={day.date} className="week-digest-loss-item">
                      <button
                        type="button"
                        className="week-digest-loss-toggle"
                        data-testid={`week-digest-loss-${day.date}`}
                        aria-expanded={expanded}
                        onClick={() =>
                          setOpenLossDay((cur) => (cur === day.date ? null : day.date))
                        }
                      >
                        <span className="week-digest-chevron" aria-hidden="true">›</span>
                        <span>
                          {day.date}: {digestEurNl(day.saved_eur)}
                        </span>
                      </button>
                      {expanded && (
                        <div
                          className="week-digest-loss-body"
                          data-testid={`week-digest-loss-body-${day.date}`}
                        >
                          {day.drivers.length === 0 ? (
                            <p>{WEEK_DIGEST_NEGATIVE_DAY.unknownCause}</p>
                          ) : (
                            <ol>
                              {day.drivers.map((driver) => (
                                <li key={driver.key}>
                                  <strong>{digestEurNl(-Math.abs(driver.eur))}</strong>{" "}
                                  {driver.text}
                                  {settingHint(driver.key) && (
                                    <span className="week-digest-loss-hint">
                                      {" "}
                                      {settingHint(driver.key)}
                                    </span>
                                  )}
                                </li>
                              ))}
                            </ol>
                          )}
                        </div>
                      )}
                    </li>
                  );
                })}
              </ul>
            </div>
          )}

          {partial && (
            <p className="week-digest-coverage" data-testid="week-digest-coverage">
              {WEEK_DIGEST.measured(digest.days_measured, digest.days_total)}
            </p>
          )}
        </div>
      )}
    </section>
  );
}
