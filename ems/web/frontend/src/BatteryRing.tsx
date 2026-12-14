// The battery ring in the status band (dashboard redesign phase 2): how full the battery is, a
// dashed tick at the reserve, and under the number what the plan promises ("genoeg tot 07:00").
// One colour, the battery's teal; the reserve tick is the only dashed mark (one chart language).
import { ringFraction } from "./hemelband";
import { tr } from "./i18n";

const R = 38;
const C = 2 * Math.PI * R;

export function BatteryRing({
  socPct,
  reservePct,
  caption,
}: {
  socPct: number | null | undefined;
  reservePct: number | null | undefined;
  caption: string | null;
}) {
  const f = ringFraction(socPct);
  const pct = socPct == null || !Number.isFinite(socPct) ? null : Math.round(socPct);
  const reserveAngle = reservePct == null ? null : ringFraction(reservePct) * 360 - 90;
  const label = pct == null
    ? tr("Batterij: onbekend", "Battery: unknown")
    : `${tr("Batterij", "Battery")} ${pct}%${caption ? `, ${caption}` : ""}`;
  return (
    <div className="battery-ring" data-testid="battery-ring" role="img" aria-label={label}>
      <svg viewBox="0 0 100 100" aria-hidden="true">
        <circle cx="50" cy="50" r={R} className="battery-ring-track" />
        <circle
          cx="50" cy="50" r={R} className="battery-ring-fill"
          strokeDasharray={`${f * C} ${C}`}
          transform="rotate(-90 50 50)"
        />
        {reserveAngle != null && (
          <line
            className="battery-ring-reserve"
            x1="50" y1={50 - R - 8} x2="50" y2={50 - R + 8}
            transform={`rotate(${reserveAngle + 90} 50 50)`}
          />
        )}
      </svg>
      <div className="battery-ring-text" aria-hidden="true">
        <span className="battery-ring-pct" data-testid="battery-ring-pct">{pct == null ? "–" : `${pct}%`}</span>
      </div>
      {caption && <span className="battery-ring-caption" data-testid="battery-ring-caption">{caption}</span>}
    </div>
  );
}
