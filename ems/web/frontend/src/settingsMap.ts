import { tr } from "./i18n";

// IDs shared with bookmarks. A task may have several entry points, but only one editor.
export const topics = ["home", "storage", "vehicle", "contract", "alerts", "away", "personal", "admin"] as const;
export type Topic = typeof topics[number];
export const directory: Record<Topic, string[]> = {
  home: ["grid", "charger", "meters", "site", "devices", "add-device", "house", "consumers", "@setup"],
  storage: ["strategy", "battery", "planner", "house"],
  vehicle: ["ev", "@car", "charger", "grid"],
  contract: ["prices"],
  alerts: ["notify"],
  away: [],
  personal: ["ui", "house", "@profile"],
  admin: ["overview", "diagnostics", "access", "remote", "control", "connection", "@golive",
          "@system", "@audit", "delivery", "ai", "reporting"],
};
export function topicFor(section: string): Topic {
  return topics.find(t => section === t || directory[t].includes(section)) ?? "admin";
}
export const topicIcons = ["meters", "battery", "ev", "prices", "notify", "away", "ui", "access"];
export function topicTitle(t: Topic) {
  return {
    home: tr("Mijn huis","My home"), storage: tr("Thuisaccu","Home battery"),
    vehicle: tr("Auto en laden","Car and charging"), contract: tr("Energiecontract","Energy contract"),
    alerts: tr("Meldingen","Notifications"), away: tr("Vakantie","Away"),
    personal: tr("Persoonlijk","Personal"), admin: tr("Beheer","Management"),
  }[t];
}

export function fieldOwner(f: {key:string; group:string}) {
  const key = f.key;
  if (["control.grid_fuse","control.grid_limit_w","ev.circuit_a"].includes(key)) return "grid";
  if (["ev.charger_kw","house.charger_load_balancing"].includes(key)) return "charger";
  if (/^notify\.(apns_|ntfy_|allow_lan_url)/.test(key)) return "delivery";
  if (key === "connection.use_live_prices" || key === "reporting.gas_price_eur_per_m3") return "prices";
  if (key === "control.car_charging_threshold_w" || key === "control.car_session_end_cycles") return "ev";
  return f.group;
}
export const aliases: Record<string,string> = {
  grid:"16a 16 a laadgroep groepenkast netlimiet hoofdzekering circuit fuse",
  charger:"laadpaal peblar wallbox laadvermogen load balancing joulo",
  house:"peblar koppelen toevoegen meter device homewizard indeling afbeelding illustratie kleur appearance",
  "add-device":"apparaat toevoegen koppelen add link device p1 accu meter stekker laadpaal shelly homewizard indevolt peblar",
  devices:"alle apparaten meter accu stekker shelly homewizard matter smart plug all devices overview overzicht",
  ev:"tesla accustand soc slim laden smart charging tibber",
  prices:"tibber stroomcontract stroomprijs prijsbron leverancier leverancierstarief",
  strategy:"elke nacht vol nachtladen full every night", battery:"indevolt nachtreserve",
  meters:"p1 homewizard", notify:"push iphone", delivery:"apns ntfy",
  "@car":"automodel rit weekplanning vertrektijd schedule departure", "@setup":"koppelen setup installatie",
  "@profile":"language wachtwoord taal account", "@audit":"historie history activiteit",
};
export const serviceLinks = ["@setup","@profile","@system","@audit","@golive","@car"] as const;
