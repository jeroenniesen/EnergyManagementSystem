import { PersonalHouse, useArt, artValues } from "./PersonalArt";
import { useEffect, useRef } from "react";
import type { Channel, Flows } from "./energyFlow";
import type { IconName } from "./icons";
import { useSky } from "./SkyBackdrop";
import day from "./assets/home/day.webp";
import dusk from "./assets/home/dusk.webp";
import night from "./assets/home/night.webp";

export const channels: { key: Channel; icon: IconName; x: number; y: number; arrow: number; color: string }[] = [
  { key: "solar", icon: "solar", x: 89, y: 43, arrow: 103, color: "#e5a029" },
  { key: "grid", icon: "grid", x: 311, y: 43, arrow: 103, color: "#5596d7" },
  { key: "battery", icon: "battery-level", x: 64, y: 202, arrow: 43, color: "#12a387" },
  { key: "car", icon: "car", x: 336, y: 202, arrow: 43, color: "#ce7498" },
  { key: "home", icon: "home", x: 200, y: 219, arrow: 24, color: "#008974" },
];

function Wire({ channel, watts }: { channel: (typeof channels)[number]; watts: number | null }) {
  const pulse = useRef<SVGLineElement>(null);
  const speed = 1 + Math.min(Math.abs(watts ?? 0), 9000) * 0.00035;
  // Changing CSS duration would rescale all elapsed time, making each new
  // measurement jump. Change just the rate of the existing dash animation.
  function syncSpeed() {
    pulse.current?.getAnimations?.()[0]?.updatePlaybackRate?.(speed);
  }
  useEffect(syncSpeed, [speed]);
  const { x, y, arrow, color } = channel;
  const dx = x - 200,
    dy = y - 154;
  const width = watts ? 2.1 + Math.min(Math.abs(watts) / 1000, 6) * 0.32 : 1.2;
  const line = { x1: 0, y1: 0, x2: Math.hypot(dx, dy), y2: 0 };
  return (
    <g
      transform={`translate(200 154) rotate(${(Math.atan2(dy, dx) * 180) / Math.PI})`}
      strokeLinecap="round"
      fill="none"
    >
      <line {...line} stroke="var(--panel)" strokeWidth={width + 2.6} opacity=".78" />
      <line
        {...line}
        stroke={watts ? color : "var(--muted)"}
        opacity={watts ? 1 : 0.55}
        strokeWidth={width}
        strokeDasharray={watts ? undefined : "3 5"}
      />
      {!!watts && (
        <>
          <line
            {...line}
            ref={pulse}
            className="flow-pulse"
            onAnimationStart={syncSpeed}
            stroke="#fff"
            strokeWidth={width - 0.7}
            strokeDasharray="2 14"
            style={{
              animationDirection: watts > 0 ? "normal" : "reverse",
            }}
          />
          <g transform={`translate(${arrow} 0) rotate(${watts < 0 ? 180 : 0})`} strokeLinejoin="round">
            <path d="M-3 -4L3 0L-3 4" stroke="var(--panel)" strokeWidth="4" />
            <path d="M-3 -4L3 0L-3 4" stroke="var(--text)" strokeWidth="2.1" />
          </g>
        </>
      )}
    </g>
  );
}

export function HouseDrawing({ flows, time, includeCar=true }: { flows: Flows; time?: number; includeCar?: boolean }) {
  const { phase, cloudFraction } = useSky(time == null ? undefined : new Date(time));
  const value = useArt();
  return <>
        {artValues(value) ? <PersonalHouse value={value} phase={phase} clouds={cloudFraction??0} car={includeCar}/> : <img src={{ day, dusk, dawn: dusk, night }[phase]} alt=""
          style={cloudFraction ? { filter: `saturate(${1 - cloudFraction * .38}) brightness(${1 - cloudFraction * .12})` } : undefined} />}
        <svg viewBox="0 0 400 252" aria-hidden="true">
          {channels.filter(c=>includeCar || c.key!=="car").map((c) => (
            <Wire key={c.key} channel={c} watts={c.key === "battery" && Math.abs(flows.battery ?? Infinity) <= 50 ? 0 : flows[c.key]} />
          ))}
          <circle cx="200" cy="154" r="6" fill="#077b6b" stroke="#f8ffff" strokeWidth="2.5" />
        </svg>
  </>;
}
