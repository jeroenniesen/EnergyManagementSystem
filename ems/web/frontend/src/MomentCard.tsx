// Daily moment (dashboard redesign 2026-12-14): at most one small, true thing a day worth telling
// someone about, from /api/moment (ems/moments.py). Drawn in the band's sky style, dismissible for
// the day, and shareable where the browser can share. Fetched once on mount and every 15 minutes,
// never on the dashboard poll; an older server without the route simply shows nothing.
import { useEffect, useState } from "react";

import { apiFetch } from "./auth";
import { localized } from "./i18n";
import { useSkyPhase } from "./SkyBackdrop";

const SLOT_MS = 15 * 60 * 1000;

export type Moment =
  | { kind: "negative_price"; price_eur_per_kwh: number }
  | { kind: "slept_on_sun"; battery_kwh: number };

const COPY = localized({
  nl: {
    negative_price: {
      title: "Je krijgt nu geld om stroom te gebruiken",
      body: (p: string) => `De stroomprijs is nu ${p} per kWh. Was, laad of verwarm nu als het kan.`,
    },
    slept_on_sun: {
      title: "Je sliep op zon van gisteren",
      body: (k: string) => `Vannacht kwam ${k} kWh uit de batterij, gevuld door de zon. Het net hielp bijna niet.`,
    },
    share: "Delen",
    dismiss: "Verbergen",
    label: "Moment van vandaag",
  },
  en: {
    negative_price: {
      title: "You get paid to use power right now",
      body: (p: string) => `Power costs ${p} per kWh right now. Wash, charge or heat now if you can.`,
    },
    slept_on_sun: {
      title: "You slept on yesterday's sun",
      body: (k: string) => `Last night ${k} kWh came from the battery, filled by the sun. The grid barely helped.`,
    },
    share: "Share",
    dismiss: "Hide",
    label: "Today's moment",
  },
});

function fmt(value: number, digits: number): string {
  return new Intl.NumberFormat(document.documentElement.lang || "nl-NL", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  }).format(value);
}

export function momentText(m: Moment): { title: string; body: string } {
  if (m.kind === "negative_price") {
    // Small negative prices need a third decimal, or they read as "€ -0,00".
    const digits = Math.abs(m.price_eur_per_kwh) < 0.01 ? 3 : 2;
    const p = `€ ${fmt(m.price_eur_per_kwh, digits)}`;
    return { title: COPY.negative_price.title, body: COPY.negative_price.body(p) };
  }
  return { title: COPY.slept_on_sun.title, body: COPY.slept_on_sun.body(fmt(m.battery_kwh, 1)) };
}

function dismissKey(m: Moment): string {
  const d = new Date(); // the LOCAL day: hiding at 00:30 must last until the next local midnight
  const day = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  return `ems.moment.dismissed.${day}.${m.kind}`;
}

export function MomentCard() {
  const [moment, setMoment] = useState<Moment | null>(null);
  const [hiddenKey, setHiddenKey] = useState<string | null>(null);
  const phase = useSkyPhase();

  useEffect(() => {
    let alive = true;
    const load = () =>
      apiFetch("/api/moment")
        .then((r) => (r.ok ? r.json() : null))
        .then((body) => {
          if (alive) setMoment((body?.moment as Moment | null) ?? null);
        })
        .catch(() => {
          /* no moment */
        });
    // Prices change every quarter hour: ask again just after each slot boundary, so a
    // negative-price card never outlives its slot.
    let timer = 0;
    const schedule = () => {
      const wait = SLOT_MS - (Date.now() % SLOT_MS) + 5_000;
      timer = window.setTimeout(() => {
        void load();
        schedule();
      }, wait);
    };
    void load();
    schedule();
    return () => {
      alive = false;
      window.clearTimeout(timer);
    };
  }, []);

  if (!moment || hiddenKey === dismissKey(moment)) return null;
  let dismissed = false;
  try {
    dismissed = window.localStorage.getItem(dismissKey(moment)) === "1";
  } catch {
    /* storage unavailable: show it */
  }
  if (dismissed) return null;

  const { title, body } = momentText(moment);
  const canShare = typeof navigator !== "undefined" && typeof navigator.share === "function";
  return (
    <section
      className={`moment-card hero-sky sky-band-${phase}`}
      data-testid="moment-card"
      data-kind={moment.kind}
      aria-label={COPY.label}
    >
      <h2 className="moment-title">{title}</h2>
      <p className="moment-body">{body}</p>
      <div className="moment-actions">
        {canShare && (
          <button
            type="button"
            className="moment-btn"
            onClick={() => {
              void navigator.share({ title, text: `${title}. ${body}` }).catch(() => undefined);
            }}
          >
            {COPY.share}
          </button>
        )}
        <button
          type="button"
          className="moment-btn moment-btn-quiet"
          data-testid="moment-dismiss"
          onClick={() => {
            try {
              window.localStorage.setItem(dismissKey(moment), "1");
            } catch {
              /* ignore */
            }
            setHiddenKey(dismissKey(moment));
          }}
        >
          {COPY.dismiss}
        </button>
      </div>
    </section>
  );
}
