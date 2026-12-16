/** Copy for the guided setup slices #294–#296 and LAN discovery. Dutch is the issue's exact text. */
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

export const SETUP_DISCOVERY = localized({
  nl: {
    title: "Apparaten zoeken",
    lead:
      "EMS kan je thuisnetwerk doorzoeken naar een Indevolt-batterij en HomeWizard-meters. " +
      "Daarna hoef je geen IP-adressen over te typen.",
    search: "Zoek apparaten",
    searching: "Bezig met zoeken… dit duurt ongeveer tien seconden.",
    none:
      "Geen apparaten gevonden. Staan ze aan en op hetzelfde netwerk als EMS? Bij HomeWizard moet " +
      "'Lokale API' aan staan in de app. Je kunt het IP-adres ook zelf invullen.",
    failed: "Zoeken is niet gelukt. Probeer het opnieuw of vul het IP-adres zelf in.",
    busy: "EMS is al aan het zoeken. Wacht even en probeer het opnieuw.",
    found: (n: number) => (n === 1 ? "1 apparaat gevonden" : `${n} apparaten gevonden`),
    kindBattery: "Batterij",
    kindP1: "Stroommeter (P1)",
    kindKwh: "kWh-meter",
    useBattery: "Gebruik als batterij",
    useP1: "Gebruik als P1-meter",
    useSolar: "Gebruik als zonnemeter",
    useCar: "Gebruik als laadpaalmeter",
    inUse: "In gebruik",
    needsLocalApi:
      "Gevonden, maar 'Lokale API' staat uit. Zet die aan in de HomeWizard-app (Instellingen → " +
      "Meters → deze meter) en zoek opnieuw.",
  },
  en: {
    title: "Find devices",
    lead:
      "EMS can search your home network for an Indevolt battery and HomeWizard meters, so you " +
      "don't have to type IP addresses.",
    search: "Find devices",
    searching: "Searching… this takes about ten seconds.",
    none:
      "No devices found. Are they switched on and on the same network as EMS? For HomeWizard, " +
      "'Local API' must be on in the app. You can also enter the IP address yourself.",
    failed: "Searching failed. Try again or enter the IP address yourself.",
    busy: "EMS is already searching. Wait a moment and try again.",
    found: (n: number) => (n === 1 ? "1 device found" : `${n} devices found`),
    kindBattery: "Battery",
    kindP1: "Grid meter (P1)",
    kindKwh: "kWh meter",
    useBattery: "Use as battery",
    useP1: "Use as P1 meter",
    useSolar: "Use as solar meter",
    useCar: "Use as charger meter",
    inUse: "In use",
    needsLocalApi:
      "Found, but 'Local API' is off. Turn it on in the HomeWizard app (Settings → Meters → " +
      "this meter) and search again.",
  },
});

export const SETUP_LOCATION = localized({
  nl: {
    hint: "Klik op de kaart op je huis, of vul de coördinaten zelf in.",
    lat: "Breedtegraad",
    lon: "Lengtegraad",
    kwp: "Vermogen zonnepanelen (kWp)",
    solarIp: "IP-adres zonnemeter (optioneel, privé IPv4)",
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
    solarIp: "Solar meter IP address (optional, private IPv4)",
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

export const SETUP_EV = localized({
  nl: {
    hint:
      "Heb je een aparte HomeWizard kWh-meter voor je laadpaal? Dan houdt EMS laden van de auto " +
      "apart van je huisverbruik. Dit is optioneel.",
    carIp: "IP-adres laadpaalmeter (privé IPv4)",
    save: "Opslaan",
    later: "Later doen",
    saved: "Je laadpaalmeter is opgeslagen.",
    laterNote: "Prima, dit kun je later altijd nog instellen.",
    missingIp: "Vul het IP-adres van je laadpaalmeter in.",
  },
  en: {
    hint:
      "Do you have a separate HomeWizard kWh meter for your charger? Then EMS keeps car charging " +
      "apart from your household use. This is optional.",
    carIp: "Charger meter IP address (private IPv4)",
    save: "Save",
    later: "Do this later",
    saved: "Your charger meter is saved.",
    laterNote: "Fine, you can always set this up later.",
    missingIp: "Enter the IP address of your charger meter.",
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
