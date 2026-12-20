import type { ChargeGoal, NightlyForecast } from "./EnergyStory";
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

export function NightlyCaption({ night }: { night: NightlyForecast }) {
  const times = night.windows?.map(w => goalTime(w.start) + "–" + goalTime(w.end)).join(", ");
  return <p className="goal-caption" data-testid="nightly-caption">
    <strong>{night.mode === "safe" ? tr("Extra reserve", "Extra reserve") : night.mode === "cheap" ? tr("Goedkope stroom", "Cheap power") : tr("Elke nacht vol", "Full every night")} · {night.target_pct ?? 100}% {tr("om", "by")} {goalTime(night.deadline)}</strong>
    {night.watch_only && <span>{tr("Alleen advies", "Advice only")}</span>}
    {times && <span>{tr("Gepland netladen", "Planned grid charging")} · {times}</span>}
    {night.state === "pending" && <span>{tr("EMS wacht op de nachtprijzen om het goedkoopste laadmoment te kiezen.", "EMS is waiting for overnight prices to pick the cheapest time to charge.")}</span>}
    {night.state === "unavailable" && <span>{tr("EMS kan nu geen netlading plannen.", "EMS cannot plan grid charging right now.")}</span>}
    {night.state === "limited" && <span>{tr("Verwacht", "Expected")} {night.projected_pct}% · {tr("Te weinig tijd of een laadlimiet verhindert verder laden.", "Time or charging limits prevent further charging.")}</span>}
    {night.state === "planned" && !times && <span>{night.mode ? tr("Doel al bereikt", "Target already met") : tr("Naar verwachting al vol", "Expected to be full without grid charging")}</span>}
  </p>;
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
