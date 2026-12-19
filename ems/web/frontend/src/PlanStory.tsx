import { Fragment, useState } from "react";

import { GoalCaption, GoalMarks, NightlyCaption } from "./ChargeGoal";
import type { ChargeGoal, EnergyStoryData, NightlyForecast, PlanProvenance } from "./EnergyStory";
import { tr } from "./i18n";
import {
  HOME_ACT,
  HOME_NIGHT_RESERVE,
  HOME_MUST_CHARGE,
  HOME_PLAN_STORY,
  INTELLIGENCE_COPY,
  COMMIT_SOLAR_P10_LABEL,
  nightReserveOverridesLearned,
  intelligenceShort,
  plannerProvenanceLabel,
} from "./labels";
import {
  ACTION_META,
  buildPlanStoryModel,
  canonicalAction,
  formatClock,
  formatWhyNotBuyLine,
  hoverIndexAtX,
  shouldShowWhyNotBuy,
  SLOT_MS,
  slotTipRows,
  type BuyPool,
  type PlanAction,
} from "./planStoryModel";
import { eur } from "./format";
import { HOME_WHY_NOT_BUY } from "./labels";

// Two ribbons can share a label ("discharge" and "self_consume" are both Zelfconsumptie in the
// Nu line). In the legend each pattern needs its own words, so the discharge one uses its phrase.
function legendLabel(action: PlanAction, present: readonly PlanAction[]): string {
  const label = ACTION_META[action].label;
  const clash = present.some((other) => other !== action && ACTION_META[other].label === label);
  return clash && action === "discharge" ? ACTION_META[action].phrase : label;
}

const W = 1000;
const H = 372;
const PAD = { l: 58, r: 62, t: 30, b: 68 };
const PLOT_W = W - PAD.l - PAD.r;
const PLOT_H = H - PAD.t - PAD.b;
const PRICE_BAND_HEIGHT = PLOT_H * 0.24;
const PRICE_BAND_TOP = PAD.t + PLOT_H - PRICE_BAND_HEIGHT;
const ACTION_Y = PAD.t + PLOT_H + 8;
const ACTION_H = 12;
// Dagbaan (redesign 2026-12-14): the plan ribbon is solid and names itself in place. A label fits
// when the window is wider than its text at the 12px desktop size; on a phone the chart text is
// larger, so there the legend names every action instead (CSS, .legend-item-inplace).
const RIBBON_LABEL_Y = ACTION_Y + ACTION_H + 13;
const RIBBON_LABEL_CHAR_W = 6.6;
const TIER_LABEL_MIN_W = 70;
function ribbonLabelFits(label: string, width: number): boolean {
  return width >= label.length * RIBBON_LABEL_CHAR_W + 10;
}

type PlanStoryProvenance =
  Partial<Omit<PlanProvenance, "intelligence">> & {
    intelligence?: Partial<PlanProvenance["intelligence"]>;
  };

export type PlanStoryProps = {
  goal?: ChargeGoal | null;
  nightly?: NightlyForecast | null;
  story: EnergyStoryData | null;
  provenance?: PlanStoryProvenance | null;
  /** B-96: Last-3h review demoted behind a plan-header disclosure (not in the hero). */
  recentReview?: string | null;
  /** F-13 (#313): price_fallback badge — show fail-safe copy on the plan surface. */
  dataQuality?: string | null;
  /** #335: configured vs learned night-reserve kWh for plan-reason + override badge. */
  nightReserveConfiguredKwh?: number | null;
  nightReserveLearnedKwh?: number | null;
  /** #315 / #323: buy pool + optional must-charge summary from battery-plan reason. */
  buyPool?: (BuyPool & { must_charge_summary?: string }) | null;
  /** #330: 'p10' when committed charge was sized on a real Solcast P10. */
  solarBasis?: string | null;
}

function SolarBasisNote({ solarBasis }: { solarBasis?: string | null }) {
  if (solarBasis !== "p10") return null;
  return (
    <p className="plan-story-solar-basis" data-testid="plan-story-solar-basis">
      {COMMIT_SOLAR_P10_LABEL}
    </p>
  );
};

function RecentReviewDisclosure({ message }: { message: string }) {
  return (
    <details className="plan-story-recent-review" data-testid="recent-review">
      <summary className="plan-story-recent-review-toggle">{HOME_PLAN_STORY.recentReview}</summary>
      <p className="story-review plan-story-recent-review-body">{message}</p>
    </details>
  );
}

function ProvenanceCaption({
  provenance,
}: {
  provenance: PlanStoryProvenance | null;
}) {
  const clauses: Array<{ key: string; text: string; title?: string }> = [];
  if (
    provenance?.forecast_source &&
    typeof provenance.solar_confidence_pct === "number" &&
    Number.isFinite(provenance.solar_confidence_pct)
  ) {
    clauses.push({
      key: "forecast",
      text: tr(
        `${provenance.forecast_source} (${provenance.solar_confidence_pct}% zeker)`,
        `${provenance.forecast_source} at ${provenance.solar_confidence_pct}% confidence`,
      ),
      title: tr("De zonvoorspelling waarop het plan van vandaag rust.",
        "The live solar forecast source feeding today's plan."),
    });
  }
  if (provenance?.planner) {
    clauses.push({
      key: "planner",
      text: plannerProvenanceLabel(provenance.planner),
      title: tr(
        "Welke planner dit plan maakte: de vaste basisplanner, geen black box.",
        "Which planner actually produced this plan — the dependable rule-based/adaptive " +
          "baseline, not a black box.",
      ),
    });
  }
  if (provenance?.intelligence?.state) {
    clauses.push({
      key: "intelligence",
      text:
        tr("scenario's: ", "scenario intelligence: ") +
        (intelligenceShort(provenance.intelligence.state) ??
          provenance.intelligence.state),
      title:
        provenance.intelligence.reason ??
        INTELLIGENCE_COPY[provenance.intelligence.state]?.detail,
    });
  }
  if (clauses.length === 0) return null;

  return (
    <p className="battery-plan-provenance" data-testid="battery-plan-provenance">
      {HOME_PLAN_STORY.plannedWith}{" "}
      {clauses.map((clause, index) => (
        <Fragment key={clause.key}>
          {index > 0 && " · "}
          <span title={clause.title}>{clause.text}</span>
        </Fragment>
      ))}
    </p>
  );
}

export function PlanStory({
  story, goal, nightly,
  provenance = null,
  recentReview = null,
  dataQuality = null,
  nightReserveConfiguredKwh = null,
  nightReserveLearnedKwh = null,
  buyPool = null,
  solarBasis = null,
}: PlanStoryProps) {
  const [hover, setHover] = useState<number | null>(null);
  const curve = new Map(goal?.points.map(p => [Date.parse(p.ts), p.soc_pct]));
  const model = buildPlanStoryModel(story && goal ? {
    ...story, target_soc_pct: goal.target_soc_pct, target_deadline: goal.deadline,
    slots: story.slots.map(s => ({ ...s, soc_pct: curve.get(Date.parse(s.start) + SLOT_MS) ?? s.soc_pct })),
  } : story, PAD.l, PLOT_W);

  if (!story || !model) {
    return (
      <section className="plan-story" data-testid="plan-story" data-density-kind="chart">
        {recentReview && <RecentReviewDisclosure message={recentReview} />}
        <SolarBasisNote solarBasis={solarBasis} />
        {nightly && !goal && <NightlyCaption night={nightly} />}
        <p>{HOME_PLAN_STORY.unavailable}</p>
        <ProvenanceCaption provenance={provenance} />
      </section>
    );
  }

  const socY = (value: number) =>
    PAD.t + (1 - Math.max(0, Math.min(100, value)) / 100) * PLOT_H;
  const solarY = (value: number) =>
    PAD.t + PLOT_H - (Math.max(0, value) / model.maxSolar) * PLOT_H * 0.38;
  const priceRange = Math.max(0.01, model.priceScaleMax - model.priceScaleMin);
  const priceY = (value: number) =>
    PRICE_BAND_TOP +
    ((model.priceScaleMax - value) / priceRange) * PRICE_BAND_HEIGHT;
  const hovered = hover == null ? null : model.slots[hover] ?? null;
  const hoveredX = hovered
    ? model.scale.x(hovered.startMs + SLOT_MS / 2)
    : null;
  const presentActions = [...new Set(model.slots.map((slot) => canonicalAction(slot.action)))];
  // Which actions and price bands the chart already names in place (desktop width).
  const ribbonLabels = model.actions.map((window) => {
    const width = model.scale.x(window.end) - model.scale.x(window.start);
    const label = legendLabel(window.action, presentActions);
    return ribbonLabelFits(label, width) ? label : null;
  });
  const namedActions = new Set(
    model.actions.filter((_, i) => ribbonLabels[i] != null).map((window) => window.action),
  );
  const namedTier = (tier: "cheap" | "expensive") =>
    model.tierBands.some((band) => band.tier === tier && band.width >= TIER_LABEL_MIN_W);
  const inplace = (named: boolean) => (named ? " legend-item-inplace" : "");

  const onMove = (event: React.MouseEvent<SVGSVGElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    const px = ((event.clientX - rect.left) / rect.width) * W;
    setHover(hoverIndexAtX(model.scale, model.slots, px));
  };

  return (
    <section
      className="plan-story"
      data-testid="plan-story"
      data-density-kind="chart"
      aria-label={model.label}
    >
      {goal ? <GoalCaption goal={goal} /> : nightly && <NightlyCaption night={nightly} />}
      {recentReview && <RecentReviewDisclosure message={recentReview} />}
      <SolarBasisNote solarBasis={solarBasis} />
      {!nightly && shouldShowWhyNotBuy(buyPool, dataQuality) && (
        <div className="why-not-buy-tile" data-testid="why-not-buy">
          <h3 className="why-not-buy-title">{HOME_WHY_NOT_BUY.title}</h3>
          <p className="why-not-buy-body">{formatWhyNotBuyLine(buyPool)}</p>
        </div>
      )}
      {!nightly && buyPool?.must_charge_summary && (
        <div className="why-not-buy-tile" data-testid="must-charge-summary">
          <h3 className="why-not-buy-title">{HOME_MUST_CHARGE.title}</h3>
          <p className="why-not-buy-body">{buyPool.must_charge_summary}</p>
        </div>
      )}
      {dataQuality === "price_fallback" && (
        <p
          className="plan-story-price-fallback"
          data-testid="plan-story-price-fallback"
        >
          {HOME_ACT.priceFallback}
        </p>
      )}
      <p className="sr-only" data-testid="plan-story-summary">{model.summary}</p>
      <div className="plan-story-chart-wrap">
        <svg
          className="plan-story-svg"
          data-testid="plan-story-plot"
          viewBox={`0 0 ${W} ${H}`}
          aria-hidden="true"
          onMouseMove={onMove}
          onMouseLeave={() => setHover(null)}
        >

          {/* Dashboard alignment: cheap / expensive hours (server labels) as full-height bands,
              named in place so no legend lookup is needed. */}
          {model.tierBands.length > 0 && (
            <g className="plan-story-tiers" data-testid="plan-story-tiers">
              {model.tierBands.map((band) => (
                <Fragment key={`${band.tier}-${band.startMs}`}>
                  <rect
                    data-testid="plan-story-tier-band"
                    data-tier={band.tier}
                    className={`plan-story-tier plan-story-tier-${band.tier}`}
                    x={band.x}
                    y={PAD.t}
                    width={band.width}
                    height={PLOT_H}
                  />
                  {band.width >= TIER_LABEL_MIN_W && (
                    <text
                      className={`plan-story-tier-label plan-story-tier-label-${band.tier}`}
                      x={band.x + band.width / 2}
                      y={PAD.t + 14}
                      textAnchor="middle"
                    >
                      {(band.tier === "cheap" ? HOME_PLAN_STORY.bandCheap : HOME_PLAN_STORY.bandExpensive)(
                        formatClock(band.startMs),
                        formatClock(band.endMs),
                      )}
                    </text>
                  )}
                </Fragment>
              ))}
            </g>
          )}

          <g className="plan-story-prices" data-testid="plan-story-prices">
            <line
              data-price-zero
              x1={PAD.l}
              x2={W - PAD.r}
              y1={priceY(0)}
              y2={priceY(0)}
            />
            {model.spans.map((span) => {
              const price = model.slots[span.index].eur_per_kwh;
              const tier = model.slots[span.index].price_tier;
              const tierClass =
                tier === "cheap" || tier === "expensive" ? ` plan-story-price-${tier}` : "";
              return typeof price === "number" && Number.isFinite(price) ? (
                <rect
                  key={span.startMs}
                  data-testid="plan-story-price"
                  data-price-negative={price < 0 ? "true" : undefined}
                  data-tier={tier ?? undefined}
                  className={`plan-story-price${
                    price < 0 ? " plan-story-price-negative" : tierClass
                  }`}
                  x={span.x + span.width * 0.23}
                  y={Math.min(priceY(price), priceY(0))}
                  width={Math.max(2, span.width * 0.54)}
                  height={Math.abs(priceY(price) - priceY(0))}
                />
              ) : null;
            })}
            <text x={W - PAD.r} y={18} textAnchor="end">
              {HOME_PLAN_STORY.priceRange(eur(model.minPrice), eur(model.maxPrice))}
            </text>
          </g>

          <g className="plan-story-solar" data-testid="plan-story-solar">
            {model.solar.map((run, index) => {
              const points = run.map((point) =>
                `${model.scale.x(point.timeMs)},${solarY(point.solarW)}`,
              );
              if (points.length === 0) return null;
              const firstX = model.scale.x(run[0].startMs);
              const lastX = model.scale.x(run[run.length - 1].startMs + SLOT_MS);
              return (
                <polygon
                  key={index}
                  points={`${firstX},${PAD.t + PLOT_H} ${points.join(" ")} ${lastX},${PAD.t + PLOT_H}`}
                />
              );
            })}
            <text x={PAD.l} y={18}>
              {HOME_PLAN_STORY.solarRange(Math.round(model.maxSolar).toLocaleString())}
            </text>
          </g>

          {/* B-102: quiet left-gutter SoC % ticks for power users — not a second chart. */}
          <g className="plan-story-soc-scale" data-testid="plan-story-soc-scale" aria-hidden="true">
            {[100, 50, 0].map((pct) => (
              <text
                key={pct}
                data-testid={`plan-story-soc-scale-${pct}`}
                x={PAD.l - 8}
                y={socY(pct) + 3}
                textAnchor="end"
              >
                {HOME_PLAN_STORY.socScale(pct)}
              </text>
            ))}
          </g>

          <g className="plan-story-soc" data-testid="plan-story-soc">
            {model.soc.map((run, index) => {
              const visible = goal?.points.length && run.kind === "forecast"
                ? run.points.filter(p => p.timeMs > Date.parse(goal.deadline)) : run.points;
              if (!visible.length) return null;
              const points = visible.map((point) =>
                `${model.scale.x(point.timeMs)},${socY(point.socPct)}`,
              ).join(" ");
              return visible.length > 1 ? (
                <polyline
                  key={`${run.kind}-${index}`}
                  data-testid={`plan-story-soc-${run.kind}-${index}`}
                  className={`plan-story-soc-line plan-story-soc-${run.kind}`}
                  points={points}
                />
              ) : (
                <circle
                  key={`${run.kind}-${index}`}
                  data-testid={`plan-story-soc-dot-${run.kind}-${index}`}
                  className={`plan-story-soc-dot plan-story-soc-${run.kind}`}
                  cx={model.scale.x(visible[0].timeMs)}
                  cy={socY(visible[0].socPct)}
                  r={3}
                />
              );
            })}
          </g>

          <g className="plan-story-references" data-testid="plan-story-references">
            <line x1={PAD.l} x2={W - PAD.r} y1={socY(story.reserve_soc_pct)} y2={socY(story.reserve_soc_pct)} />
            <text
              data-testid="plan-story-reserve-label"
              x={W - PAD.r - 5}
              y={socY(story.reserve_soc_pct) - 5}
              textAnchor="end"
            >
              {HOME_PLAN_STORY.reserveLabel(Math.round(story.reserve_soc_pct))}
            </text>
            {!goal && story.target_soc_pct != null && (
              <>
                <line
                  className="plan-story-target"
                  x1={PAD.l}
                  x2={W - PAD.r}
                  y1={socY(story.target_soc_pct)}
                  y2={socY(story.target_soc_pct)}
                />
                <text
                  data-testid="plan-story-target-label"
                  x={story.target_soc_pct >= 96 ? PAD.l + PLOT_W / 2 : W - PAD.r - 5}
                  y={socY(story.target_soc_pct) - 5}
                  textAnchor={story.target_soc_pct >= 96 ? "middle" : "end"}
                >
                  {HOME_PLAN_STORY.targetLabel(Math.round(story.target_soc_pct))}
                </text>
              </>
            )}
          </g>

          {goal && <GoalMarks goal={goal} start={model.scale.t0} end={model.scale.t1}
            x={model.scale.x} y={socY} bottom={PAD.t + PLOT_H} />}
          {model.nowX != null && (
            <g className="plan-story-now" data-testid="plan-story-now">
              <line x1={model.nowX} x2={model.nowX} y1={PAD.t} y2={PAD.t + PLOT_H} />
              <text x={model.nowX + 5} y={PAD.t + (model.tierBands.length > 0 ? 32 : 14)}>
                {typeof story.current_price_eur_per_kwh === "number"
                  ? HOME_PLAN_STORY.nowPrice(eur(story.current_price_eur_per_kwh))
                  : HOME_PLAN_STORY.now}
              </text>
            </g>
          )}

          <g
            className="plan-story-actions"
            data-testid="plan-story-actions"
          >
            {model.actions.map((window, i) => {
              const x = model.scale.x(window.start);
              const width = model.scale.x(window.end) - x;
              const label = ribbonLabels[i];
              return (
                <Fragment key={`${window.start}-${window.action}`}>
                  <rect
                    data-testid="plan-story-action-segment"
                    data-action={window.action}
                    data-start-ms={window.start}
                    data-end-ms={window.end}
                    aria-hidden="true"
                    x={x}
                    y={ACTION_Y}
                    width={width}
                    height={ACTION_H}
                    rx={3}
                    className={`plan-story-action-ribbon action-${window.action}`}
                  />
                  {label && (
                    <text
                      data-testid="plan-story-action-label"
                      className="plan-story-action-label"
                      x={x + 2}
                      y={RIBBON_LABEL_Y}
                    >
                      {label}
                    </text>
                  )}
                </Fragment>
              );
            })}
          </g>

          <g className="plan-story-axis" aria-hidden="true">
            {model.ticks.map((timeMs) => (
              <text key={timeMs} x={model.scale.x(timeMs)} y={H - 4} textAnchor="middle">
                {formatClock(timeMs)}
              </text>
            ))}
          </g>

          {hoveredX != null && (
            <line
              data-testid="plan-story-crosshair"
              x1={hoveredX}
              x2={hoveredX}
              y1={PAD.t}
              y2={PAD.t + PLOT_H}
              stroke="var(--muted)"
              strokeWidth={1}
              strokeDasharray="2 3"
            />
          )}
        </svg>

        {hovered && hoveredX != null && (
          <div
            className="chart-tip"
            style={{ left: `${(hoveredX / W) * 100}%` }}
            data-testid="plan-story-tip"
          >
            <div className="chart-tip-title">
              {formatClock(hovered.startMs)} ·{" "}
              {hovered.startMs < model.nowMs
                ? HOME_PLAN_STORY.tipRecorded
                : HOME_PLAN_STORY.tipForecast}
            </div>
            {slotTipRows(hovered).map((row) => (
              <div key={row.label} className="chart-tip-row">
                <span
                  className={`legend-dot${row.className ? ` ${row.className}` : ""}`}
                  style={row.color ? { background: row.color } : undefined}
                />
                {row.label}
                <span className="chart-tip-val">{row.value}</span>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="chart-legend" data-testid="plan-story-legend">
        <span className="legend-item"><span className="legend-line plan-story-actual-key" />{HOME_PLAN_STORY.recordedBattery}</span>
        <span className="legend-item"><span className="legend-line plan-story-forecast-key" />{HOME_PLAN_STORY.forecastBattery}</span>
        {/* Only what the chart does not already name in place; on a phone, everything. */}
        {presentActions.map((action) => (
          <span
            className={`legend-item${inplace(namedActions.has(action))}`}
            key={action}
            data-action-cue={action}
          >
            <span className={`legend-dot plan-story-legend-action action-${action}`} />
            {legendLabel(action, presentActions)}
          </span>
        ))}
        {model.tierBands.some((band) => band.tier === "cheap") && (
          <span className={`legend-item${inplace(namedTier("cheap"))}`} data-tier-cue="cheap">
            <span className="legend-dot plan-story-tier-key plan-story-tier-cheap" />
            {HOME_PLAN_STORY.legendCheap}
          </span>
        )}
        {model.tierBands.some((band) => band.tier === "expensive") && (
          <span
            className={`legend-item${inplace(namedTier("expensive"))}`}
            data-tier-cue="expensive"
          >
            <span className="legend-dot plan-story-tier-key plan-story-tier-expensive" />
            {HOME_PLAN_STORY.legendExpensive}
          </span>
        )}
      </div>

      {nightReserveConfiguredKwh != null && nightReserveLearnedKwh != null && (
        <p className="plan-reason" data-testid="plan-story-night-reserve-reason">
          {nightReserveOverridesLearned(nightReserveConfiguredKwh, nightReserveLearnedKwh) && (
            <span
              className="badge badge-live"
              data-testid="plan-story-override-learned-badge"
              role="status"
            >
              {HOME_NIGHT_RESERVE.overrideBadge}
            </span>
          )}
          {" "}
          {HOME_NIGHT_RESERVE.planReason(nightReserveConfiguredKwh, nightReserveLearnedKwh)}
        </p>
      )}

      <ProvenanceCaption provenance={provenance} />
    </section>
  );
}
