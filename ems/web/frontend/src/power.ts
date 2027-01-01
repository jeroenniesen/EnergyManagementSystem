import { locale } from "./i18n";

/** Watts below 1000, kilowatts from there, as on the dashboard. A missing reading is a dash. */
export function watts(w: number | null | undefined): string {
  if (w == null) return "—";
  const large = Math.abs(w) >= 1000;
  const number = (large ? w / 1000 : w).toLocaleString(locale(), { maximumFractionDigits: large ? 2 : 0 });
  return number + "\u00a0" + (large ? "kW" : "W");
}
