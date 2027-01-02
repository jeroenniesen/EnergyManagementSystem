// Treat input as a wall clock on the installation, even on a travelling phone.
// Try offsets on both sides of a clock change, then require exactly one round-trip.
export function siteClock(stamp: number, zone: string) {
  const values = new Intl.DateTimeFormat("sv-SE", {
    timeZone: zone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  });
  return values.format(stamp * 1000).replace(" ", "T");
}

export function siteInstant(input: string, zone: string) {
  const nominal = Date.parse(input + "Z") / 1000;
  if (!Number.isFinite(nominal)) return null;
  const matches = new Set<number>();
  for (const probe of [nominal - 86400, nominal, nominal + 86400]) {
    const candidate = nominal + probe - Date.parse(siteClock(probe, zone) + "Z") / 1000;
    if (siteClock(candidate, zone) === input) matches.add(candidate);
  }
  return matches.size === 1 ? [...matches][0] : null;
}
