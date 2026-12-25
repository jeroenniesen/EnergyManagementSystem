// A time-of-day landscape behind the top of the app — an illustrated scene (a house with solar
// panels, wind turbines, a distant city, and the sun or moon) that changes with the hour. Driven by
// /api/sky (real sunrise/sunset for the home's location); falls back to clock-based phases when that
// is unavailable. Purely decorative (aria-hidden). Re-evaluates the phase each minute.
import { useEffect, useState } from "react";

import { apiFetch } from "./auth";
import dayImg from "./assets/sky/day.webp";
import duskImg from "./assets/sky/dusk.webp";
import nightImg from "./assets/sky/night.webp";
import { pollVisible } from "./pollVisible";

type Sky = { cloud_cover?: number | null; now: string; sunrise: string | null; sunset: string | null };
export type Phase = "night" | "dawn" | "day" | "dusk";

// Three illustrated scenes drive four phases — dawn shares the warm dusk scene.
const SCENE: Record<Phase, string> = { night: nightImg, dawn: duskImg, day: dayImg, dusk: duskImg };

const TWILIGHT_MS = 45 * 60 * 1000;

export function phaseAt(now: Date, sunrise: Date | null, sunset: Date | null): Phase {
  if (!sunrise || !sunset || Number.isNaN(sunrise.getTime()) || Number.isNaN(sunset.getTime())) {
    const h = now.getHours() + now.getMinutes() / 60; // clock fallback
    if (h < 6 || h >= 21) return "night";
    if (h < 7.5) return "dawn";
    if (h < 18) return "day";
    if (h < 21) return "dusk";
    return "night";
  }
  const t = now.getTime();
  const sr = sunrise.getTime();
  const ss = sunset.getTime();
  if (t < sr - TWILIGHT_MS || t > ss + TWILIGHT_MS) return "night";
  if (t < sr + TWILIGHT_MS) return "dawn";
  if (t > ss - TWILIGHT_MS) return "dusk";
  return "day";
}

// One /api/sky fetch per page load, shared by the backdrop and the Hemelband (the hero), so the
// band and the scene behind it always agree on the phase.
let skyRequest: Promise<Sky | null> | null = null;
let skyDay = "";
let fetchedAt = 0;
function localDay(d: Date): string {
  return `${d.getFullYear()}-${d.getMonth() + 1}-${d.getDate()}`;
}
function loadSky(): Promise<Sky | null> {
  // Sun times are for one day: a page left open past midnight asks again (wall tablets).
  const today = localDay(new Date());
  if (skyDay !== today || Date.now() - fetchedAt >= 15 * 60_000) {
    skyRequest = null;
    skyDay = today;
  }
  if (!skyRequest) {
    fetchedAt = Date.now();
    skyRequest = apiFetch("/api/sky")
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error("sky"))))
      .catch(() => {
        skyRequest = null; // try again next mount; meanwhile fall back to clock phases
        return null;
      }) as Promise<Sky | null>;
  }
  return skyRequest;
}

/** The sky phase right now: sunrise/sunset at home from /api/sky, clock fallback. Re-evaluated
 *  every minute. */
export function useSkyPhase(selected?: Date): Phase {
  return useSky(selected).phase;
}

export function useSky(selected?: Date) {
  const [sky, setSky] = useState<Sky | null>(null);
  const [, setTick] = useState(0);

  useEffect(() => {
    let alive = true;
    const refresh = () =>
      loadSky().then((v) => {
        if (alive && v) setSky(v);
      });
    void refresh();
    const stop = pollVisible(() => {
      if (!alive) return;
      setTick((n) => n + 1);
      void refresh(); // refresh current cloud cover every 15 minutes
    }, 60_000, { now: false });
    return () => {
      alive = false;
      stop();
    };
  }, []);

  const sunrise = sky?.sunrise ? new Date(sky.sunrise) : null;
  const sunset = sky?.sunset ? new Date(sky.sunset) : null;
  const instant = selected ?? new Date();
  const sameDay = !selected || (sunrise && localDay(sunrise) === localDay(instant));
  const phase = phaseAt(instant, sameDay ? sunrise : null, sameDay ? sunset : null);
  const clouds = !selected && phase === "day" ? sky?.cloud_cover : null;
  return { phase, cloudFraction: clouds == null ? 0 : Math.min(1, Math.max(0, clouds / 100)) };
}

export function SkyBackdrop({ compact = false }: { compact?: boolean }) {
  const phase = useSkyPhase();

  return (
    <div
      className={`sky sky-${phase}${compact ? " sky-compact" : ""}`}
      data-testid="sky"
      data-phase={phase}
      aria-hidden="true"
      style={{ backgroundImage: `url(${SCENE[phase]})` }}
    />
  );
}
