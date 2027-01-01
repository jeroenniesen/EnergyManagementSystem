/** Copy for the guided setup slices #294–#296. Dutch is the issue's exact text. */
import { localized } from "./i18n";

export const SETUP_DONE = localized({
  nl: {
    title: "Klaar",
    text:
      "Alles gekoppeld. EMS kijkt nu mee en stuurt je batterij nog niet. Na een paar dagen zie je " +
      "in Inzichten wat slim sturen had opgeleverd. Sturen zet je zelf aan in Instellingen.",
    toDashboard: "Naar het overzicht",
  },
  en: {
    title: "Done",
    text:
      "Everything is connected. EMS is now watching and does not control your battery yet. After " +
      "a few days, Insights shows what smart control would have earned. You switch control on " +
      "yourself in Settings.",
    toDashboard: "Go to the overview",
  },
});

export const SETUP_ADD = localized({
  nl: {
    title: "Apparaten toevoegen",
    lead: "EMS zoekt zelf naar je slimme meter, thuisaccu en andere apparaten. Je kiest wat je herkent.",
    button: "Apparaat toevoegen",
  },
  en: {
    title: "Add devices",
    lead: "EMS finds your smart meter, home battery and other devices by itself. You pick the ones you know.",
    button: "Add device",
  },
});

export const SETUP_LOCATION = localized({
  nl: {
    hint: "Klik op de kaart op je huis, of vul de coördinaten zelf in.",
    lat: "Breedtegraad",
    lon: "Lengtegraad",
    kwp: "Vermogen zonnepanelen (kWp)",
    save: "Locatie opslaan",
    saved: "Je locatie is opgeslagen.",
    invalidLat: "Vul een breedtegraad in tussen -90 en 90.",
    invalidLon: "Vul een lengtegraad in tussen -180 en 180.",
    zoomIn: "Inzoomen",
    zoomOut: "Uitzoomen",
    mapLabel: "Kaart: klik om je huis te kiezen",
    attribution: "© OpenStreetMap-bijdragers",
    tomorrow: (kwh: number) => `Verwachting morgen: ~${kwh.toLocaleString("nl-NL")} kWh`,
    pending: "Verwachting volgt binnen een uur",
    fromTibber: "We hebben de locatie van je Tibber-adres ingevuld. Controleer de pin en sla op.",
  },
  en: {
    hint: "Click your house on the map, or enter the coordinates yourself.",
    lat: "Latitude",
    lon: "Longitude",
    kwp: "Solar panel size (kWp)",
    save: "Save location",
    saved: "Your location is saved.",
    invalidLat: "Enter a latitude between -90 and 90.",
    invalidLon: "Enter a longitude between -180 and 180.",
    zoomIn: "Zoom in",
    zoomOut: "Zoom out",
    mapLabel: "Map: click to pick your house",
    attribution: "© OpenStreetMap contributors",
    tomorrow: (kwh: number) => `Expected tomorrow: ~${kwh.toLocaleString("en-GB")} kWh`,
    pending: "Forecast arrives within an hour",
    fromTibber: "We filled in the location of your Tibber address. Check the pin and save.",
  },
});

export const SETTINGS_SETUP_LINK = localized({
  nl: {
    meters: "Meteradressen",
    battery: "Batterijaansluiting",
    site: "Locatie van je woning",
    locationHint: "EMS gebruikt deze coördinaten voor Forecast.Solar, ook als reserve voor Solcast, en voor zonsopkomst en zonsondergang.",
    defaultHint: "Deze coördinaten komen overeen met de standaardwaarden van EMS. Controleer je locatie bij Inrichten.",
    button: "Inrichten",
  },
  en: {
    meters: "Meter addresses",
    battery: "Battery connection",
    site: "Home location",
    locationHint: "EMS uses these coordinates for sunrise, sunset and Forecast.Solar, including when Solcast is unavailable.",
    defaultHint: "These coordinates match the EMS defaults. Check your location in Setup.",
    button: "Open setup",
  },
});
