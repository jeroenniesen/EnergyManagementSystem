import { tr } from "./i18n";

// Presentation only. The server still owns visibility, ranges, live/restart and validation.
export function installationSections<T extends { key: string }>(group: string, fields: T[]) {
  const remaining = new Set(fields);
  const blocks: { title: string; fields: T[] }[] = [];
  function take(title: string, ...keys: string[]) {
    const selected = keys.flatMap(key => fields.filter(field => field.key === key && remaining.delete(field)));
    if (selected.length) blocks.push({ title, fields: selected });
  }
  switch (group) {
    case "battery":
      take(tr("Capaciteit en reserve", "Capacity and reserve"), "battery.usable_kwh", "battery.min_reserve_soc");
      take(tr("Energie voor de nacht", "Overnight energy"), "battery.night_reserve_kwh", "battery.overnight_load_kwh");
      take(tr("Aanschaf en installatie", "Purchase and installation"), "battery.purchase_eur", "battery.install_date");
      break;
    case "meters":
      take(tr("Netaansluiting", "Home grid connection"), "house.charger_load_balancing");
      break;
    case "site":
      take(tr("Zonnepanelen", "Solar panels"), "site.kwp", "solar.forecast_provider");
      take("Solcast", "solar.solcast_api_key", "solar.solcast_resource_id");
      break;
    case "strategy":
      take(tr("Netladen", "Grid charging"), "planner.max_daily_grid_charge_kwh", "planner.max_buy_eur_per_kwh");
      break;
    case "prices":
      take(tr("Stroomtarief", "Electricity tariff"), "prices.export_price_model", "prices.tibber_token");
      break;
    case "ev":
      take(tr("Accustand auto", "Car battery"), "ev.soc_source", "ev.tibber_smart_charging");
      take(tr("Laadadvies", "Charging advice"), "ev.advice_enabled", "ev.charger_kw", "ev.charge_efficiency");
      break;
    case "notify":
      take(tr("Tips en waarschuwingen", "Tips and alerts"), "notify.appliance_tip", "notify.ev_expensive",
        "notify.appliance_tip_hour", "notify.device_unreachable_minutes");
      take("ntfy", "notify.ntfy_url", "notify.ntfy_topic");
      take("Apple Push Notifications", "notify.apns_key_id", "notify.apns_team_id");
      break;
  }
  if (remaining.size) blocks.push({ title: "", fields: [...remaining] });
  return blocks;
}

const dutchFields: Record<string, [string, string?]> = {
  "house.charger_load_balancing": ["Dynamische load balancing op de laadpaal", "Zet dit alleen aan als je laadpaal het laden al aanpast aan je stroomverbruik thuis. EMS gebruikt dit voor simulaties en verandert niets aan je laadpaal."],
  "control.dry_run": ["Alleen meekijken", "EMS registreert beslissingen zonder de batterij aan te sturen. Uitschakelen vereist een beheerder en een geslaagde controle voor ingebruikname. Na een herstart kan het laden tijdelijk stoppen."],
  "control.operational": ["Batterijbediening toestaan", "De bediening werkt alleen als Alleen meekijken uitstaat en de veiligheidscontroles slagen. Inschakelen vereist een beheerder en een herstart."],
  "control.grid_fuse": ["Hoofdzekering", "Kies de aansluiting in de meterkast."],
  "control.grid_limit_w": ["Eigen netlimiet", "Totale limiet in watt. Bij 0 staat deze controle uit."],
  "ev.circuit_a": ["Laadgroep per fase", "Neem het aantal ampère per fase van de aparte groepsautomaat. De laadlimiet van je laadpaal kan afwijken. Laat op 0 bij twijfel."],
  "ev.tibber_smart_charging": ["Ik gebruik Slim laden via Tibber", "Vergelijk je werkelijke laadbeurten met het proefplan van EMS. Dit wijzigt niets bij Tibber. Zet dit uit zodra Tibber het laden niet meer regelt."],
  "ev.soc_source": ["Bron van de accustand", "Kies één bron en sla op. Voor Tibber kun je daarna hier je auto koppelen."],
  "ev.advice_enabled": ["Laadadvies", "EMS berekent wanneer je voordelig kunt laden. Je bepaalt zelf wanneer de auto laadt."],
  "ev.charge_kwh": ["Meestal bijladen", "Hoeveel stroom je auto gemiddeld per laadbeurt krijgt."],
  "ev.day_hint": ["Vandaag laadt de auto (winteradvies)", "EMS noemt het laden dan bij de winterplanning. Dit verandert niets aan je accu of laadpaal."],
  "ev.charger_kw": ["Laadvermogen", "Het vermogen van de laadpaal. Het laadvermogen van je auto kan lager zijn."],
  "ev.charge_efficiency": ["Laadrendement"],
  "prices.export_price_model": ["Teruglevermodel", "Kies hoe EMS teruggeleverde stroom waardeert. Controleer de vergoeding op je contract."],
  "prices.tibber_token": ["Tibber-token", "Persoonlijk toegangstoken voor de prijzen van Tibber. Laat leeg om je opgeslagen token te behouden."],
  "grid_fees.import_fee_eur_per_kwh": ["Afnamekosten"],
  "grid_fees.export_fee_eur_per_kwh": ["Terugleverkosten"],
  "prices.fixed_feed_in_eur_per_kwh": ["Vaste terugleververgoeding"],
  "strategy.nightly_full": ["Elke nacht vol", "EMS kiest tussen 23.00 en 07.00 uur het goedkoopste laadblok om 100% te bereiken, ook als dat geen geld bespaart. Je prijs- en laadlimieten blijven gelden. Een eenmalig laaddoel gaat voor."],
  "battery.usable_kwh": ["Bruikbare capaciteit", "Tel de bruikbare energie van alle batterijen bij elkaar op. Een SolidFlex 2000 levert standaard ongeveer 5,4 kWh."],
  "battery.min_reserve_soc": ["Minimumreserve", "Deze lading blijft in de batterij om diepe ontlading te voorkomen. Indevolt vereist minstens 5%."],
  "battery.night_reserve_kwh": ["Nachtreserve", "Extra energie boven op je verwachte nachtverbruik. In de winter gebruikt EMS het piekverbruik en de minimumreserve en is dit veld vergrendeld."],
  "battery.overnight_load_kwh": ["Verwacht nachtverbruik", "Het verbruik van je woning tussen zonsondergang en zonsopkomst."],
  "battery.max_charge_w": ["Maximaal laadvermogen", "Standaard 2,4 kW per batterij. Bij meerdere batterijen telt EMS hun vermogen op."],
  "battery.max_discharge_w": ["Maximaal ontlaadvermogen", "Standaard 2,4 kW per batterij. Bij meerdere batterijen telt EMS hun vermogen op."],
  "site.kwp": ["Piekvermogen", "Het totale piekvermogen van je zonnepanelen."],
  "site.tilt": ["Hellingshoek", "Bij 0° liggen je panelen plat, bij 90° staan ze rechtop."],
  "site.azimuth": ["Oriëntatie", "Vul 0° in voor zuid, −90° voor oost en 90° voor west."],
  "solar.forecast_provider": ["Bron van de voorspelling", "Forecast.Solar werkt zonder sleutel. Voor de P10-, P50- en P90-voorspellingen van Solcast Hobbyist heb je een API-sleutel en dak-ID nodig. Als Solcast niet beschikbaar is, valt EMS terug op Forecast.Solar."],
  "solar.solcast_api_key": ["Solcast API-sleutel", "Je vindt deze onder Account in de Solcast Toolkit. Laat het veld leeg om de lokaal opgeslagen sleutel te bewaren. Je kunt voor de eerste start ook SOLCAST_API_KEY instellen."],
  "solar.solcast_resource_id": ["Dak-ID van Solcast", "Gebruik rooftop_resource_id uit de locatiegegevens in de Solcast Toolkit. Je kunt voor de eerste start ook SOLCAST_RESOURCE_ID instellen."],
  "solar.solcast_daily_call_budget": ["Daglimiet voor Solcast", "Het gratis Hobbyist-account staat tien aanvragen per dag toe. Bij het bereiken van de limiet gebruikt EMS Forecast.Solar."],
  "notify.appliance_tip": ["Ochtendtip voor de was", "Ontvang een tip voor de goedkoopste twee uur voor de wasmachine of vaatwasser. EMS weegt je zonnestroom, stille uren en laadplan mee en stuurt de tip alleen bij voldoende besparing."],
  "notify.ev_expensive": ["Waarschuwing bij duur laden", "Ontvang maximaal één melding per dag als je auto duur laadt en je later goedkoper kunt laden. EMS stopt de laadpaal niet."],
  "notify.appliance_tip_hour": ["Tijdstip ochtendtip", "Het hele uur waarop je de tip krijgt, in lokale tijd."],
  "notify.device_unreachable_minutes": ["Wachttijd bij verbindingsverlies", "Je krijgt een melding als een apparaat zo lang geen gegevens doorgeeft. EMS wacht tien minuten op een stabiele verbinding voordat je een herstelmelding krijgt."],
  "notify.ev_expensive_min_eur": ["Minimale besparing voor laden", "Je ontvangt de waarschuwing alleen als je met later laden minstens dit bedrag bespaart."],
  "notify.appliance_tip_min_saving_eur": ["Minimale besparing voor de ochtendtip", "De minimale besparing ten opzichte van een gemiddeld moment vandaag voor beide apparaten samen."],
  "notify.ntfy_url": ["ntfy-server", "Vul https://ntfy.sh of het adres van je eigen server in. Laat dit leeg om ntfy uit te schakelen. Abonneer je in de ntfy-app op het onderstaande onderwerp voor meldingen die je aandacht vragen. Schakel voor een privé-adres ook de lokale ntfy-server in."],
  "notify.ntfy_topic": ["ntfy-onderwerp", "Kies een lange, willekeurige naam zonder /, ? of #. Iedereen die de naam kent kan de meldingen op ntfy.sh lezen. Gebruik exact dezelfde naam in de ntfy-app."],
  "notify.allow_lan_url": ["Lokale ntfy-server toestaan", "Schakel dit alleen in voor je eigen ntfy-server op het thuisnetwerk. Standaard zijn privé-adressen geblokkeerd. Link-local- en cloudmetadata-adressen blijven geblokkeerd."],
  "notify.apns_key_id": ["APNs-sleutel-ID", "De tien tekens van je sleutel-ID uit het Apple Developer-portaal. Samen met het team-ID en het .p8-bestand schakelt dit iOS-pushmeldingen in. Laat leeg om ze uit te schakelen."],
  "notify.apns_team_id": ["Apple-team-ID", "De tien tekens van je team-ID uit je Apple Developer-lidmaatschap."],
  "notify.apns_key_path": ["APNs-sleutelbestand", "Het pad naar het .p8-bestand op de EMS-server. Standaard gebruikt EMS ems/data/secrets/apns_key.p8 naast de database. Gebruik chmod 600 en bewaar het bestand buiten Git. EMS toont of exporteert het bestand nooit."],
  "notify.apns_max_per_day": ["Daglimiet voor iOS-meldingen", "Vul 0 in voor onbeperkte meldingen. Storingsmeldingen van de externe bewaking tellen niet mee."],
};

export function installationText(field: { key: string; label: string; help: string }) {
  const copy = dutchFields[field.key];
  if (!copy) return field;
  return { label: tr(copy[0], field.label), help: tr(copy[1] ?? field.help, field.help) };
}
