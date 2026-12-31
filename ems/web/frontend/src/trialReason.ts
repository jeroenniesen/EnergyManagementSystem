import { tr } from "./i18n";

export function reason(key: string) {
  switch(key) {
    case "limit": return tr("Het proefplan zou de netgrens overschrijden.", "The trial would exceed the grid limit.");
    case "energy": return tr("De geladen hoeveelheden verschillen.", "Different amounts of energy delivered.");
    case "goal": return tr("Het vertrekdoel is niet bevestigd.", "Departure goal unconfirmed.");
    case "battery": return tr("De thuisbatterij leverde stroom tijdens het laden.", "Home battery discharged while charging.");
    case "price": return tr("Tarieven ontbreken.", "Missing prices.");
    case "changed": return tr("De aansluiting of het doel veranderde.", "Connection or goal changed.");
    default: return tr("De metingen zijn onvolledig of wijken af.", "Incomplete or inconsistent readings.");
  }
}
