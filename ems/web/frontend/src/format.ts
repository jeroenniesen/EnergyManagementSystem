// Shared numeric-formatting helpers used across the money-facing panels (FinanceSection,
// WeekDigest, WhatIf, Insights) so the sign/symbol convention lives in exactly one place.
// Dutch follows Dutch notation (€ 0,23 — symbol, space, decimal comma); English keeps €0.23. The
// iOS app formats the same way (Foundation currency style for nl-NL), so both read alike.
import { currentLang } from "./i18n";

function amount(abs: number, digits: number): string {
  return currentLang() === "en"
    ? abs.toFixed(digits)
    : abs.toLocaleString("nl-NL", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

function signed(v: number, digits: number): string {
  const sep = currentLang() === "en" ? "" : " ";
  // Round first so a tiny negative never prints as "−€ 0,00".
  const rounded = Number(v.toFixed(digits));
  return `${rounded < 0 ? "−" : ""}€${sep}${amount(Math.abs(rounded), digits)}`;
}

/** A euro amount with a real minus sign for negatives (never a bare hyphen):
 * `eur(-1.2)` → "−€ 1,20" in Dutch, "−€1.20" in English. */
export function eur(v: number): string {
  return signed(v, 2);
}

/** Whole euros, for yearly estimates: `eurWhole(231.4)` → "€ 231". */
export function eurWhole(v: number): string {
  return signed(v, 0);
}

/** A price per kWh: `eurPerKwh(0.384)` → "€ 0,38 per kWh" / "€0.38 per kWh". */
export function eurPerKwh(v: number): string {
  return `${signed(v, 2)} per kWh`;
}

/** A euro amount with a fixed number of decimals, e.g. a fee of €0.137 per kWh. */
export function eurDigits(v: number, digits: number): string {
  return signed(v, digits);
}


// Keep the last tenth below a target distinct from actually reaching it.
export function batteryPercent(value?: number | null): string {
  if (value == null || !Number.isFinite(value) || value < 0 || value > 100) return "—";
  return (Math.floor(value * 10) / 10).toLocaleString(currentLang() === "en" ? "en-GB" : "nl-NL") + "%";
}
