import type { ChargeGoal } from "./EnergyStory";
import { locale, tr } from "./i18n";

export function goalTime(iso: string) {
  return new Date(iso).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" });
}

export function goalStatus(goal: ChargeGoal) {
  switch (goal.state) {
    case "met": return tr("Doel bereikt", "Target reached");
    case "limited": case "shortfall":
      return tr("Met dit plan haal je het doel waarschijnlijk niet.", "This plan may fall short.");
    case "paused": return tr("Planning gepauzeerd", "Plan paused");
    case "watch_only": return tr("Alleen advies. EMS stuurt de batterij niet aan.", "Advice only. EMS is not controlling the battery.");
    case "planned":
      if (goal.ready_at) return tr("Verwacht rond ", "Expected around ") + goalTime(goal.ready_at);
  }
  return tr("Eindtijd nog onbekend", "No estimate yet");
}

export function GoalCaption({ goal }: { goal: ChargeGoal }) {
  return <p className="goal-caption" data-testid="goal-caption">
    <strong>{tr("Laaddoel", "Charge target")} {goal.target_soc_pct}% · {goalTime(goal.deadline)}</strong>
    {goal.state === "planned" && goal.charge_start && <span>{tr("Laden vanaf ", "Charging from ")}{goalTime(goal.charge_start)}</span>}
    <span>{goalStatus(goal)}</span>
  </p>;
}

// Shared marks for the house scrubber and the full plan. The clock deadline is
// independent of the modelled crossing. Never pin an off-screen goal to an edge.
export function GoalMarks({ goal, x, y, start, end, bottom }: {
  goal: ChargeGoal; x: (ms: number) => number; y: (pct: number) => number;
  start: number; end: number; bottom: number;
}) {
  const deadline = Date.parse(goal.deadline);
  const pts = goal.points.filter(p => Date.parse(p.ts) >= start && Date.parse(p.ts) <= end);
  const first = pts[0] && Date.parse(pts[0].ts);
  const ready = goal.ready_at ? Date.parse(goal.ready_at) : NaN;
  const ty = y(goal.target_soc_pct);
  return <g aria-hidden="true" data-testid="charge-goal-marks" fill="none" stroke="var(--accent-text)" strokeWidth="1.5">
    {first != null && <>
      <line x1={x(first)} x2={x(Math.min(deadline, end))} y1={ty} y2={ty} strokeDasharray="3 4" />
      <polyline strokeWidth="2" strokeDasharray="5 2" points={pts.map(p => x(Date.parse(p.ts)) + "," + y(p.soc_pct)).join(" ")} />
    </>}
    {pts.filter(p => p.ts === goal.charge_start).map(p =>
      <circle key={p.ts} cx={x(Date.parse(p.ts))} cy={y(p.soc_pct)} r="3" fill="var(--panel)" />)}
    {deadline >= start && deadline <= end && <g stroke="currentColor">
      <line x1={x(deadline)} x2={x(deadline)} y1={ty} y2={bottom} strokeDasharray="3 3" />
      <circle cx={x(deadline)} cy={ty} r={3.5} fill="var(--panel)" />
    </g>}
    {ready >= start && ready <= end && <circle cx={x(ready)} cy={ty} r="2.5" fill="var(--accent-text)" />}
  </g>;
}
