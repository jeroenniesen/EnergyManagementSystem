/** Suggestions from the household's Tibber account (GET /api/tibber/home). Read-only. */
import { apiFetch } from "./auth";

export interface TibberHome {
  time_zone: string | null;
  main_fuse_a: number | null;
  fuse_suggestions: string[];
  latitude: number | null;
  longitude: number | null;
  grid_company: string | null;
  estimated_annual_kwh: number | null;
  subscription_status: string | null;
  subscription_valid_to: string | null;
  price_split_today: { total: number; energy: number; tax: number; slots: number } | null;
}

/** The Tibber home, or null when there is no token, no home, or Tibber can't be reached. */
export async function loadTibberHome(): Promise<TibberHome | null> {
  try {
    const r = await apiFetch("/api/tibber/home");
    if (!r.ok) return null;
    const body = await r.json();
    return body?.available && body.home ? (body.home as TibberHome) : null;
  } catch {
    return null;
  }
}

/** "1x25" → "1×25 A" for display. */
export function fuseLabel(token: string): string {
  return `${token.replace("x", "×")} A`;
}
