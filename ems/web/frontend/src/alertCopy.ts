import { tr } from "./i18n";
import { CHARGE_BLOCKED_BY_CAP } from "./labels";

export type AlertItem = {
  key: string;
  severity: string;
  message: string;
  safe?: string;
  action?: string;
  ems_doing?: string;
};
export type AlertCopy = {
  title: string;
  /** One sentence, shown after a tap. */
  text: string;
  button?: "retry" | "prices" | "forecast" | "control";
};

/** One short line per alert. The server text stays the fallback, so a new alert is never lost. */
export function alertCopy(a: AlertItem, watching = false): AlertCopy {
  const gone = (title: string, text: string): AlertCopy => ({ title, text, button: "retry" });
  // Without these readings EMS hands the battery back to itself. Only call that done once it is.
  const handed = watching ? ""
    : a.message.includes("confirmed in its own self-use")
      ? tr("Je accu regelt het nu zelf. ", "Your battery now runs itself. ")
      : tr("EMS laat je accu het zelf regelen, maar dat is nog niet bevestigd. ", "EMS is handing control back to your battery, not confirmed yet. ");
  switch (a.key) {
    case "grid_missing": case "grid_stale":
      return gone(tr("Slimme meter reageert niet", "Smart meter does not respond"),
        handed + tr("Zit de meter nog goed vast?", "Is the meter still plugged in?"));
    case "soc_missing": case "soc_stale":
      return gone(tr("Accu reageert niet", "Battery does not respond"),
        handed + tr("Staat hij aan?", "Is it switched on?"));
    case "battery_missing": case "battery_stale":
      return gone(tr("Accu geeft geen vermogen door", "Battery does not report its power"),
        tr("Staat hij aan en heeft hij netwerk?", "Is it switched on and connected?"));
    case "solar_missing": case "solar_stale":
      return gone(tr("Zonnemeter reageert niet", "Solar meter does not respond"),
        tr("Staat hij aan en heeft hij wifi?", "Is it switched on and connected to Wi-Fi?"));
    case "ev_missing": case "ev_stale":
      return gone(tr("Autometer reageert niet", "Car meter does not respond"),
        tr("Staat hij aan en heeft hij wifi?", "Is it switched on and connected to Wi-Fi?"));
    case "prices_missing": case "prices_stale":
      return { title: tr("Stroomprijzen zijn niet actueel", "Electricity prices are not up to date"),
        text: tr("EMS rekent door met de laatste prijzen.", "EMS keeps using the last prices."), button: "prices" };
    case "no_live_prices":
      return { title: tr("Geen stroomprijzen van Tibber", "No electricity prices from Tibber"),
        text: tr("EMS stuurt je accu daarom niet aan.", "EMS therefore does not control your battery."), button: "prices" };
    case "tibber_prices_unavailable":
      return { title: tr("Geen stroomprijzen van Tibber", "No electricity prices from Tibber"),
        text: a.severity === "critical"
          ? tr("EMS stuurt je accu niet op prijs tot ze terug zijn.", "EMS does not control your battery by price until they are back.")
          : tr("EMS kijkt alleen mee en verandert niets aan je accu.", "EMS only watches and changes nothing on your battery."),
        button: "prices" };
    case "price_horizon_incomplete":
      return { title: tr("Nog niet alle stroomprijzen zijn binnen", "Not all electricity prices are in yet"),
        text: tr("EMS plant weer op prijs zodra ze er zijn.", "EMS plans by price again once they are in.") };
    case "forecast_missing": case "forecast_stale":
      return { title: tr("Zonverwachting is niet actueel", "Solar forecast is not up to date"),
        text: tr("EMS gebruikt de laatste verwachting.", "EMS uses the last forecast."), button: "forecast" };
    case "live_mock_forecast_provider":
      return { title: tr("Zonverwachting is een voorbeeld", "Solar forecast is an example"),
        text: tr("Kies een echte bron voor betere plannen.", "Choose a real source for better plans."), button: "forecast" };
    case "battery_write_failed_unrecovered":
      return gone(tr("Accu volgt EMS niet", "Battery does not follow EMS"),
        tr("Controleer of hij aan staat en werkt in de Indevolt-app.", "Check that it is on and works in the Indevolt app."));
    case "battery_write_failed_recovered":
      return { title: tr("Een opdracht aan je accu lukte niet", "A command to your battery failed"),
        text: tr("De accu regelt nu zelf. EMS probeert het later opnieuw.", "The battery now runs itself. EMS tries again later.") };
    case "battery_command_unconfirmed":
      return { title: tr("Accu heeft nog niet gereageerd", "Battery has not responded yet"),
        text: tr("EMS probeert het vanzelf opnieuw.", "EMS tries again by itself.") };
    case "battery_cluster_mismatch": {
      const tower = [...new Set(a.message.match(/\b\d{1,3}(?:\.\d{1,3}){3}\b/g))].join(", ");
      return { title: tr(`Accutoren ${tower} doet niet mee`, `Battery tower ${tower} does not join in`),
        text: tr("Blijft dit zo? Zet die toren uit en weer aan.", "Still there later? Switch that tower off and on again.") };
    }
    case "charge_blocked_by_cap":
      return { title: CHARGE_BLOCKED_BY_CAP.banner,
        text: tr("EMS laadt weer zodra dat mag. Je hoeft niets te doen.", "EMS charges again when allowed. Nothing for you to do.") };
    case "rollup_missing":
      return { title: tr("Een dagtotaal ontbreekt nog", "A daily total is still missing"),
        text: tr("EMS vult het vanzelf aan.", "EMS fills it in by itself.") };
    case "control_overrun":
      return { title: tr("EMS reageerde even te traag", "EMS was briefly too slow"),
        text: tr("EMS herstelt dit vanzelf.", "EMS recovers by itself.") };
    case "manual_override_active": {
      const until = /\b\d{2}:\d{2}\b/.exec(a.message)?.[0];
      return { title: tr("Je bedient de accu nu zelf", "You are controlling the battery yourself"),
        text: a.message.includes(" held ")
          ? tr("Een veiligheidscontrole houdt je keuze nu tegen.", "A safety check is holding back your choice.")
          : until ? tr(`Dit stopt vanzelf om ${until}.`, `This ends by itself at ${until}.`)
          : tr("Dit stopt vanzelf.", "This ends by itself."),
        button: "control" };
    }
    case "dry_run_active":
      return { title: tr("Alleen advies. EMS stuurt de batterij niet aan.", "Advice only. EMS is not controlling the battery."), text: "" };
  }
  return { title: a.message, text: a.severity === "info" ? "" : a.action ?? "" };
}
