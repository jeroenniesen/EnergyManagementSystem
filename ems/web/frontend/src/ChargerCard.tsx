import { useEffect, useMemo, useState } from "react";
import { locale, tr } from "./i18n";
import { Icon } from "./icons";
import "./charger.css";

export type ChargerReading = {
  state: string;
  label?: string;
  age_s?: number | null;
  observed_at: string | null;
  power_w?: number;
  currents_ma?: number[] | null;
  session_wh?: number | null;
  limit_ma?: number;
  home_limit?: "detected" | "confirmed";
  capacity_w?: number;
  warning?: boolean;
  recent: { end: string; partial?: boolean; charger_wh?: number; peblar_wh?: number; homewizard_wh: number | null }[];
};

function quantity(value: number, unit: string) {
  return (value / 1000).toLocaleString(locale(), { maximumFractionDigits: 2 }) + " " + unit;
}

export function useReadingAge(reading?: ChargerReading) {
  const measured = useMemo(() => typeof reading?.age_s === "number" && reading.age_s >= 0
    ? Date.now() - reading.age_s * 1000 : Date.parse(reading?.observed_at ?? ""), [reading]);
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (!reading) return;
    setNow(Date.now());
    const timer = setInterval(() => setNow(Date.now()), 10000);
    return () => clearInterval(timer);
  }, [reading]);
  const age = (Math.max(now, Date.now()) - measured) / 1000;
  return { age, measured, fresh: age >= -5 && age < 90 };
}

export function ChargerCard({ reading, needsLevel }: { reading: ChargerReading; needsLevel: boolean }) {
  const source = reading.label ?? "Peblar Business";
  const { age, measured, fresh } = useReadingAge(reading);
  const live = fresh && ["charging", "unplugged", "connected"].includes(reading.state);
  const title = reading.state === "fault" ? tr("Controleer de laadpaal", "Check the charger")
    : !live ? tr("Geen actuele meting", "No current reading")
    : reading.state === "charging" ? tr("De auto laadt op", "The car is charging")
    : reading.state === "unplugged" ? tr("Geen auto aangesloten", "Car unplugged")
    : reading.limit_ma === 0 ? tr("Aangesloten · laden begrensd", "Connected · charging limited")
    : tr("Aangesloten · laadt niet", "Connected · not charging");
  const stamp = age >= -5 ? age < 60 ? tr("zojuist", "just now")
    : age < 3600 ? tr(Math.floor(age / 60) + " min geleden", Math.floor(age / 60) + " min ago")
    : new Date(measured).toLocaleString(locale(), { dateStyle: "short", timeStyle: "short" }) : "";
  return <section className="charger" data-testid="charger" aria-label={source}>
    <div className="charger-top">
      <div>
        <div className="charger-source"><Icon name="bolt" /> {source} {stamp && " · " + stamp}</div>
        <h2>{title}</h2>
      </div>
      {live && <dl>
        {reading.power_w != null && <div><dt>{tr("Nu", "Now")}</dt><dd>{quantity(reading.power_w,"kW")}</dd></div>}
        {reading.session_wh != null && <div><dt>{tr("Deze sessie","This session")}</dt><dd>{quantity(reading.session_wh,"kWh")}</dd></div>}
        {reading.capacity_w != null && <div><dt>{tr("Bovengrens","Upper limit")}</dt><dd>≈ {quantity(reading.capacity_w,"kW")}</dd></div>}
      </dl>}
    </div>
    {live && (reading.home_limit === "confirmed" || reading.home_limit === "detected") &&
      <p>{tr("Je laadpaal laat nu ruimte voor het stroomverbruik in huis.", "Your charger is leaving power available for your home.")}</p>}
    {live && reading.warning && <p>{tr("De laadpaal meldt een waarschuwing.", "The charger reports a warning.")}</p>}
    {needsLevel && <p>{tr("Vul hieronder de accustand van de auto in voor een actueel advies.", "Update the car battery level below for current advice.")}</p>}
    {live && !reading.warning && reading.currents_ma?.length === 3 &&
      <div>{tr("Laadstroom per fase", "Charging current per phase")} · {reading.currents_ma.map((v,i)=>"L"+(i+1)+" "+quantity(v,"A")).join(" · ")}</div>}
    <details>
      <summary>{tr("Meting en eerdere sessies", "Meter and recent sessions")}</summary>
      <p>{tr("EMS leest alleen mee. HomeWizard telt het autoverbruik in huis. De laadpaal meet geleverde energie, geen accupercentage.",
        "EMS only monitors. HomeWizard counts car usage at home. The charger measures energy delivered, not battery percentage.")}</p>
      {live && reading.home_limit === "detected" &&
        <p>{tr("Load balancing is nog niet opgegeven bij Energiemeters.", "Load balancing has not been specified under Energy meters.")}</p>}
      {live && reading.limit_ma != null && <p>{quantity(reading.limit_ma,"A")} {tr("per fase. De bovengrens is een schatting bij 230 V. De auto kan minder afnemen.",
        "per phase. The upper limit assumes 230 V. The car may draw less.")}</p>}
      {reading.recent.length > 0 && <table>
        <thead><tr><th>{tr("Laatste meting", "Last reading")}</th><th>{tr("Laadpaal", "Charger")}</th><th>HomeWizard</th></tr></thead>
        <tbody>{reading.recent.map(r => <tr key={r.end}>
          <td>{new Date(r.end).toLocaleString(locale(), { day:"numeric", month:"short", hour:"2-digit", minute:"2-digit" })}</td>
          <td>{r.charger_wh == null && r.peblar_wh == null ? "—" : quantity(r.charger_wh ?? r.peblar_wh!,"kWh")}{r.partial && <div>{tr("Onvolledig","Partial")}</div>}</td>
          <td>{r.homewizard_wh == null ? "—" : quantity(r.homewizard_wh,"kWh")}</td>
        </tr>)}</tbody>
      </table>}
    </details>
  </section>;
}
