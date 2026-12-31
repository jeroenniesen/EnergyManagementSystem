import type { CarPlanResp } from "./CarCard";
import { locale, tr } from "./i18n";

export type Readiness = "waiting" | "enough" | "plug" | "check" | "short" | "incomplete" | "planned";

export function estimatedLevel(soc: CarPlanResp["soc"]): boolean {
  if (!soc || soc.source === "manual") return true;
  return soc.estimated ?? !(soc.source || soc.source_label);
}

export function readiness(data: CarPlanResp, fresh: boolean): Readiness | null {
  if (!data.enabled || data.paused_for_away || data.skip_today?.active) return null;
  if (data.soc?.stale || data.needs_anchor || data.soc?.soc_pct == null) return "waiting";
  const plan = data.journey?.recommended;
  if (!plan) return null;
  if (plan.status === "met") return "enough";
  // A charger reporting no power can still be connected. Only act on a good cable signal.
  const charger = data.charger;
  if (charger && data.soc.soc_pct < plan.target_pct) {
    if (!fresh || charger.warning) return "check";
    if (charger.state === "unplugged") return "plug";
    if (!["charging", "connected"].includes(charger.state)) return "check";
  }
  if (plan.status === "shortfall") return "short";
  return plan.status === "planned" ? "planned" : "incomplete";
}

export function departureTitle(state: Readiness, data: CarPlanResp) {
  const plan = data.journey?.recommended;
  switch (state) {
    case "waiting": {
      const reading = data.tibber_vehicle;
      if (!reading) return tr("Geen actuele accustand", "No recent battery reading");
      return ["waiting","older","offline","limited","current"].includes(reading.status)
        ? tr("Wachten op Tibber", "Waiting for Tibber")
        : tr("Controleer je Tibber-koppeling", "Check your Tibber connection");
    }
    case "enough":
      if (estimatedLevel(data.soc))
        return (data.soc?.age_hours ?? 24) >= 24
          ? tr("Controleer de geschatte accustand", "Check the estimated battery level")
          : tr("Volgens de schatting heb je genoeg", "Estimated to have enough charge");
      return tr("Je vertrekdoel is gehaald", "Departure target reached");
    case "plug": return tr("Sluit je auto aan", "Plug in your car");
    case "check": return tr("Controleer de laadkabel", "Check the charging cable");
    case "short": return data.parallel?.declared ?
      tr("Ongeveer ", "About ") + Math.floor(plan!.end_pct) +
      tr("% bij vertrek · Controleer je vertrek in Tibber","% at departure · Check departure in Tibber") :
      tr("Ongeveer ", "About ") + Math.floor(plan!.end_pct) + tr("% bij vertrek", "% at departure");
    case "incomplete": return tr("Je plan is nog niet compleet", "Your plan is incomplete");
    case "planned":
      if (data.focus==="limited") return tr("Je laadpaal begrenst nu het vermogen","Your charger is limiting power");
      if (data.focus==="solar" && plan && plan.solar_kwh>=1)
        return tr("Laat de auto aangesloten · ","Leave your car plugged in · ")+
          plan.solar_kwh.toLocaleString(locale(),{maximumFractionDigits:1})+
          tr(" kWh zon mogelijk in het proefplan"," kWh of solar possible in the trial");
      return Math.floor(plan!.target_pct) +
      (data.charger ? tr("% lijkt haalbaar voor vertrek", "% looks achievable by departure")
        : tr("% lijkt haalbaar als je aansluit", "% looks achievable if plugged in"));
  }
}

export function DepartureLink({data, open, state}: {data: CarPlanResp; open: () => void; state: Readiness | null}) {
  const trip = data.journey?.recommended;
  if (!state || (!trip && !(state === "waiting" && data.tibber_vehicle))) return null;
  return <button type="button" className="day-departure" onClick={open} data-state={state}>
    <span><small>{tr("Auto", "Car")}{state!=="check" && state!=="plug" && data.parallel?.declared && tr(" · Tibber regelt het laden"," · Tibber controls charging")}{trip && state!=="waiting" && " · " + new Date(trip.ready_by).toLocaleString(locale(), {
      timeZone: data.time_zone, weekday:"short",hour:"2-digit",minute:"2-digit",hourCycle:"h23"
    }) + tr(" · doel "," · target ") + trip.target_pct + "%"}</small><strong>{departureTitle(state, data)}</strong></span>
    <span aria-hidden="true">›</span>
  </button>;
}
