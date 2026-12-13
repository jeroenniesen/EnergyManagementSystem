import type { ReactNode } from "react";
import type { SavedToday } from "./EnergyStory";
import type { Report } from "./reportTypes";
import { Icon, type IconName } from "./icons";
import { eur } from "./format";
import { HOME_TILE } from "./labels";
import { frameSavedToday } from "./savingsFraming";

function TileIcon({ name, testId }: { name: IconName; testId: string }) {
  return (
    <span className="outcome-tile-icon-wrap" data-testid={testId} aria-hidden="true">
      <Icon name={name} className="outcome-tile-icon" />
    </span>
  );
}

function OutcomeTile({
  testId,
  label,
  value,
  title,
  onOpen,
  freshness,
  tone,
  icon,
}: {
  testId: string;
  label: string;
  value: string;
  title: string;
  onOpen?: () => void;
  freshness: TileFreshness;
  /** B-100: quiet honesty for measuring / no-benefit savings — never alarm. */
  tone?: "calm" | "positive" | null;
  icon?: ReactNode;
}) {
  const toneClass =
    tone === "calm" ? " is-calm" : tone === "positive" ? " is-positive" : "";
  const content = (
    <>
      <span className="outcome-tile-label">
        {icon}
        {label}
      </span>
      <span
        className={`outcome-tile-value${tone === "calm" ? " is-calm-copy" : ""}`}
        data-density-kind="number"
      >
        {value}
      </span>
      {/* B-94: show freshness only when this tile's signal is stale — never identical
          "Updated …" under all four tiles when healthy. */}
      {freshness.stale && freshness.updatedAt != null && (
        <span className="outcome-tile-freshness is-stale" data-testid={`${testId}-freshness`}>
          {HOME_TILE.staleUpdated}{" "}
          {new Date(freshness.updatedAt).toLocaleTimeString([], {
            hour: "2-digit",
            minute: "2-digit",
          })}
        </span>
      )}
    </>
  );

  // Name from visible label+value (WCAG 2.5.3); `title` stays for the hover tooltip.
  return onOpen ? (
    <button
      type="button"
      className={`outcome-tile outcome-tile-action${toneClass}`}
      data-testid={testId}
      data-tone={tone ?? undefined}
      data-density-kind="tile"
      title={title}
      onClick={onOpen}
    >
      {content}
    </button>
  ) : (
    <div
      className={`outcome-tile${toneClass}`}
      data-testid={testId}
      data-tone={tone ?? undefined}
      data-density-kind="tile"
      title={title}
      role="group"
    >
      {content}
    </div>
  );
}

export type TileFreshness = { updatedAt: number | null; stale: boolean };

export function OutcomeTiles({
  report,
  savedToday,
  socPct,
  onOpenInsights,
  onOpenFinance,
  onOpenBattery,
  freshness,
  expectedToday = null,
  gridCostToday = null,
}: {
  report: Report | null;
  savedToday: SavedToday | null;
  socPct: number | null;
  onOpenInsights: () => void;
  onOpenFinance: () => void;
  onOpenBattery?: () => void;
  freshness: { report: TileFreshness; status: TileFreshness; finance: TileFreshness };
  /** Plan estimate for today (shown, labelled, while savings are still measuring). */
  expectedToday?: number | null;
  /** Measured NET grid cost today (import cost − export credit) from /api/finance. */
  gridCostToday?: number | null;
}) {
  // "Own solar used": only the measured share of solar kept on-site. No fallback to the
  // self-consumption score — without sun that score carries self-sufficiency instead.
  const solarPct = report?.flows?.solar_self_consumption_pct ?? null;
  const gridImport = report?.flows?.grid_import_kwh;
  const gridKwh = gridImport == null ? null : `${gridImport.toFixed(1)} kWh`;
  // Money-first: net power cost in € when finance has it (negative = earned back), else kWh bought.
  const grid =
    gridCostToday != null
      ? {
          label: HOME_TILE.gridImport.costLabel,
          value: gridCostToday < 0 ? HOME_TILE.gridImport.earnedBack(eur(-gridCostToday)) : eur(gridCostToday),
          title: HOME_TILE.gridImport.costTitle(gridKwh),
          freshness: freshness.finance,
        }
      : {
          label: HOME_TILE.gridImport.label,
          value: gridKwh ?? "—",
          title: gridKwh == null ? HOME_TILE.gridImport.unavailable : HOME_TILE.gridImport.title(gridKwh),
          freshness: freshness.report,
        };
  const savings = frameSavedToday(savedToday, expectedToday);
  const savingsTone =
    savings.tone === "measuring" || savings.tone === "none"
      ? "calm"
      : savings.tone === "positive"
        ? "positive"
        : null;
  // B-102: subtle semantic icons on every tile (recognition without pill chrome).
  // Savings keeps the framing icon when present; otherwise no glyph for unavailable.
  const savingsIcon =
    savings.icon != null ? (
      <TileIcon name={savings.icon} testId="outcome-savings-icon" />
    ) : null;

  return (
    <section className="outcome-tiles" data-testid="outcome-tiles" aria-label={HOME_TILE.sectionAria}>
      <OutcomeTile
        testId="outcome-solar-score"
        label={HOME_TILE.solarScore.label}
        value={solarPct == null ? "—" : `${Math.round(solarPct)}%`}
        title={solarPct == null ? HOME_TILE.solarScore.unavailable : HOME_TILE.solarScore.title}
        onOpen={solarPct == null ? undefined : onOpenInsights}
        freshness={freshness.report}
        icon={<TileIcon name="solar" testId="outcome-solar-score-icon" />}
      />
      <OutcomeTile
        testId="outcome-soc"
        label={HOME_TILE.soc.label}
        value={socPct == null ? "—" : `${Math.round(socPct)}%`}
        title={socPct == null ? HOME_TILE.soc.unavailable : HOME_TILE.soc.title}
        onOpen={socPct == null ? undefined : onOpenBattery}
        freshness={freshness.status}
        icon={<TileIcon name="battery-level" testId="outcome-soc-icon" />}
      />
      <OutcomeTile
        testId="outcome-savings"
        label={HOME_TILE.savings.label}
        value={savings.value}
        title={savings.title}
        onOpen={savings.openFinance ? onOpenFinance : undefined}
        freshness={freshness.finance}
        tone={savingsTone}
        icon={savingsIcon}
      />
      <OutcomeTile
        testId="outcome-grid-import"
        label={grid.label}
        value={grid.value}
        title={grid.title}
        onOpen={gridKwh == null && gridCostToday == null ? undefined : onOpenInsights}
        freshness={grid.freshness}
        icon={<TileIcon name="grid" testId="outcome-grid-import-icon" />}
      />
    </section>
  );
}
