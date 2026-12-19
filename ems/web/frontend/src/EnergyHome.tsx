import { useEffect, useMemo, useRef, useState } from "react";
import { GoalProgress, type Progress } from "./GoalProgress";
import { GoalCaption, GoalMarks } from "./ChargeGoal";
import type { ChargeGoal, EnergyStoryData } from "./EnergyStory";
import { currentFlows, flowFrames, type Channel, type Frame, type Meter } from "./energyFlow";
import { Icon } from "./icons";
import { locale } from "./i18n";
import { channels, HouseDrawing } from "./HouseDrawing";

const tr = (nl: string, en: string) => (locale().startsWith("nl") ? nl : en);
const clock = (t: number) =>
  new Date(t).toLocaleString(locale(), {
    weekday: "short",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
const number = (v: number, digits: number) =>
  v.toLocaleString(locale(), { minimumFractionDigits: digits, maximumFractionDigits: digits });
export function power(w: number | null) {
  if (w == null) return "—";
  return Math.abs(w) < 1000 ? number(Math.abs(w), 0) + " W" : number(Math.abs(w) / 1000, 1) + " kW";
}
export function label(key: Channel, w: number | null) {
  switch (key) {
    case "solar":
      return tr("Zon", "Solar");
    case "grid":
      return !w ? tr("Net", "Grid") : w > 0 ? tr("Naar net", "Export") : tr("Van net", "Import");
    case "car":
      return tr("Auto", "Car");
    case "home":
      return tr("Woning", "Home");
    case "battery":
      return w == null || Math.abs(w) <= 50 ? tr("Batterij", "Battery") : w > 0 ? tr("Laden", "Charging") : tr("Ontladen", "Discharge");
  }
}
function description(key: Channel, w: number | null, combined: boolean) {
  if (w == null) return tr("Geen aparte waarde beschikbaar.", "No separate reading available.");
  switch (key) {
    case "solar":
      return tr("Opwek van de zonnepanelen.", "Power from the solar panels.");
    case "grid":
      return !w
        ? tr("Geen netverkeer.", "No grid exchange.")
        : w > 0
          ? tr("Teruglevering aan het net.", "Power sent to the grid.")
          : tr("Afname van het net.", "Power drawn from the grid.");
    case "car":
      return w
        ? tr("Laadvermogen van de auto.", "Car charging power.")
        : tr("Er is geen laadsessie gemeten.", "No charging detected.");
    case "home":
      return combined
        ? tr(
            "Totaalverbruik zonder aparte meting van de auto.",
            "Total demand without a separate car reading.",
          )
        : tr("Verbruik van de woning zonder de auto.", "Home consumption excluding car charging.");
    case "battery":
      return Math.abs(w) <= 50
        ? tr("De batterij is in rust.", "The battery is idle.")
        : w > 0
          ? tr("De batterij slaat energie op.", "The battery is storing energy.")
          : tr("De batterij levert energie.", "The battery is supplying power.");
  }
}

function FlowChart({ frames, index, pick, goal }: { goal?: ChargeGoal | null; frames: Frame[]; index: number; pick: (i: number) => void }) {
  const max = Math.max(1, ...frames.map((f) => Math.abs(f.flows.solar ?? 0)));
  const x = (i: number) => (i * 400) / (frames.length - 1);
  const title = tr("Kies een tijdstip", "Select a time");
  const width = 400 / (frames.length - 1);
  const timeX = (t: number) => {
    const i = frames.findIndex(f => f.time >= t);
    if (i <= 0) return i === 0 ? 0 : 400;
    return x(i - 1 + (t - frames[i - 1].time) / (frames[i].time - frames[i - 1].time));
  };
  const solar = tr("Zon", "Solar"),
    battery = tr("Batterij", "Battery");
  return (
    <div className="flow-chart">
      <svg viewBox="0 0 400 56" preserveAspectRatio="none" aria-hidden="true">
        {frames.map((f, i) => {
          const h = (46 * Math.abs(f.flows.solar ?? 0)) / max;
          const prev = frames[i - 1];
          return (
            <g key={f.time}>
              <rect
                x={x(i) - width / 2}
                width={width}
                y={54 - h}
                height={h}
                fill="var(--summer)"
                opacity=".32"
              />
              {prev?.soc != null && f.soc != null && f.time - prev.time <= 1800000 &&
                !(goal?.points.length && f.kind === "forecast" && f.time <= Date.parse(goal.deadline)) && (
                <line
                  x1={x(i - 1)}
                  x2={x(i)}
                  y1={53 - prev.soc * 0.49}
                  y2={53 - f.soc * 0.49}
                  stroke="var(--accent-text)"
                  strokeWidth="2"
                  strokeDasharray={f.kind === "forecast" ? "3 3" : undefined}
                  strokeDashoffset={x(i - 1)}
                />
              )}
            </g>
          );
        })}
        {goal && <GoalMarks goal={goal} start={frames[0].time} end={frames[frames.length-1].time}
          x={timeX} y={p => 53 - p * 0.49} bottom={53} />}
        <line x1={x(index)} x2={x(index)} y1="0" y2="56" stroke="currentColor" strokeWidth="1.5" />
      </svg>
      <input
        type="range"
        min="0"
        max={frames.length - 1}
        value={index}
        aria-label={title}
        aria-valuetext={frameTitle(frames[index])}
        onChange={(e) => pick(e.currentTarget.valueAsNumber)}
      />
      <div>
        <span>{clock(frames[0].time)}</span>
        <span className="flow-legend">
          <span>{solar}</span>
          <span>{battery}</span>
        </span>
        <span>{clock(frames[frames.length - 1].time)}</span>
      </div>
    </div>
  );
}
function frameTitle(frame: Frame) {
  return (
    (frame.kind === "measured" ? tr("Gemeten", "Recorded") : tr("Verwacht", "Forecast")) +
    " · " +
    new Date(frame.time).toLocaleString(locale(), {
      weekday: "short",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    })
  );
}

// The diagram, chart and timeline share one cursor. Only the diagram's readings
// change during a preview. Battery control continues to use the live status.
export function useEnergyPreview(story: EnergyStoryData | null, goal?: ChargeGoal | null) {
  const frames = useMemo(() => {
    const curve = new Map(goal?.points.map(p => [Date.parse(p.ts), p.soc_pct]));
    return flowFrames(story).map(f => f.kind === "forecast" && curve.has(f.time)
      ? { ...f, soc: curve.get(f.time)! } : f);
  }, [story, goal]);
  const [picked, setPicked] = useState<Frame | null>(null);
  const [playing, setPlaying] = useState(false);
  const scene = useRef<HTMLDivElement>(null);
  const index = frames.findIndex((f) => f.time === picked?.time && f.kind === picked.kind && f.action === picked.action);
  const frame = frames[index];
  const start = frames.findIndex((f) => f.kind === "forecast");
  const enough = frames.length > 1;
  useEffect(() => {
    if (!playing) return;
    if (!enough || index < 0 || index === frames.length - 1) {
      setPlaying(false);
      return;
    }
    const timer = setTimeout(() => setPicked(frames[index + 1]), 650);
    return () => clearTimeout(timer);
  }, [playing, frames, index, enough]);
  useEffect(() => {
    // A refresh may have rotated the selected measurement out of the window.
    if (index < 0 && picked != null) setPicked(null);
  }, [picked, index]);
  function reveal(target: Frame | null) {
    setPlaying(false);
    setPicked(target);
    // Keep the plan in view on wide screens. On a phone the house can be above the fold.
    requestAnimationFrame(() => {
      const el = scene.current;
      if (!el) return;
      const rect = el.getBoundingClientRect();
      // A visible illustration is enough. Never recenter because a footer extends below the fold.
      const house = el.querySelector(".flow-scene")?.getBoundingClientRect() ?? rect;
      if (house.bottom < 64 || house.top >= window.innerHeight) {
        const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        el.scrollIntoView({ block: "center", behavior: reduced ? "instant" : "smooth" });
      }
    });
  }
  return { frames, frame, index, start, enough, playing, setPlaying, setPicked, scene, reveal, livePrice: story?.current_price_eur_per_kwh };
}

export type EnergyPreview = ReturnType<typeof useEnergyPreview>;

export function DayCurve({ preview, goal }: {preview: EnergyPreview; goal?: ChargeGoal | null}) {
  const { frames, index, start, enough, setPlaying, setPicked } = preview;
  if (!enough) return null;
  return (
    <FlowChart
      goal={goal}
      frames={frames}
      index={index < 0 ? (start < 0 ? frames.length - 1 : start) : index}
      pick={(i) => {
        setPlaying(false);
        setPicked(frames[i]);
      }}
    />
  );
}

export function FlowComparison({ live, meter, preview }: {
  live: ReturnType<typeof currentFlows>; meter: Meter; preview: EnergyPreview;
}) {
  const other = preview.frame ?? preview.frames.find(f => f.kind === "forecast" && f.time > Date.now());
  if (!other) return null;
  const level = (n?: number | null) => n == null ? "—" : Math.floor(n) + "%";
  const price = (n?: number | null) => n == null ? "—" : "€ " + number(n, 2);
  const grid = (n: number | null) => n == null || n === 0 ? power(n) : label("grid", n) + " " + power(n);
  return <table className="flow-compare" data-testid="flow-compare">
    <thead><tr>
      <th scope="col">{preview.frame ? tr("Vergelijk met nu", "Compare with now") : tr("Straks", "Next")}</th>
      <th scope="col">{tr("Nu", "Now")}</th>
      <th scope="col">{clock(other.time)}</th>
    </tr></thead>
    <tbody>
      <tr><th scope="row">{tr("Batterij", "Battery")}</th><td>{level(live.battery == null ? null : meter.soc_pct)}</td><td>{level(other.soc)}</td></tr>
      <tr><th scope="row">{tr("Net", "Grid")}</th><td>{grid(live.grid)}</td><td>{grid(other.flows.grid)}</td></tr>
      <tr><th scope="row">{tr("Prijs/kWh", "Price/kWh")}</th><td>{price(preview.livePrice)}</td><td>{price(other.price)}</td></tr>
    </tbody>
  </table>;
}

export function EnergyHome({
  meter,
  freshness,
  preview,
  goal, progress, editGoal, chartHere,
  simulated,
  onExplore,
}: {
  onExplore: (channel: Channel) => void;
  meter: Meter;
  freshness: Record<string, string> | null;
  preview: EnergyPreview;
  goal?: ChargeGoal | null;
  progress?: Progress | null;
  editGoal?: () => void;
  chartHere: boolean;
  simulated: boolean;
}) {
  const { frames, frame, index, enough, playing, setPlaying, setPicked, scene } = preview;
  const [detail, setDetail] = useState<Channel>();
  const [motion, setMotion] = useState(true);
  const live = currentFlows(meter, freshness);
  const flows = frame?.flows ?? live;
  const now = simulated ? tr("Simulatie", "Simulation") : tr("Nu", "Now");
  const title = frame ? frameTitle(frame) : now;
  const soc = frame ? frame.soc : flows.battery == null ? null : meter.soc_pct;
  const price = frame ? frame.price : preview.livePrice;
  const disabled = Object.values(flows).some((v) => v == null);
  return (
    <div ref={scene} id="energy-home" className="power-map" data-motion={motion} data-testid="energy-home">
      <div className="flow-preview" data-mode={frame?.kind ?? "live"} aria-live={playing || !frame ? "off" : "polite"}>
        <strong>{title}</strong>
        <span>{[
          frame && soc != null ? tr("Batterij ", "Battery ") + number(soc, 0) + "%" : null,
          price != null ? "€ " + number(price, 2) + "/kWh" : null,
        ].filter(Boolean).join(" · ")}</span>
      </div>
      <div className="flow-scene">
        <HouseDrawing flows={flows} time={frame?.time} />
        {channels.map(({ key, icon, color }) => (
          <button
            type="button"
            key={key}
            className={"flow-pin flow-" + key}
            aria-pressed={detail === key}
            data-testid={"flow-" + key}
            onClick={() => {
              setPlaying(false);
              setDetail(detail === key ? undefined : key);
            }}
          >
            <span>
              <i style={{ color }}>
                <Icon name={icon} />
              </i>
              {label(key, flows[key])}
            </span>
            <b>{power(flows[key])}</b>
          </button>
        ))}
      </div>

      <div className="flow-tools">
        {!detail && disabled && (
          <small>
            {flows.home != null && flows.car == null
              ? tr("Woning en auto samen", "Home and car combined")
              : tr(
                  "Niet alle metingen zijn actueel of beschikbaar.",
                  "Some readings are outdated or unavailable.",
                )}
          </small>
        )}
        <div className="flow-actions glass-bar">
          <button
            className="flow-motion"
            type="button"
            aria-pressed={motion}
            aria-label={tr("Stroomanimatie", "Flow animation")}
            onClick={() => setMotion(!motion)}
          >
            <svg
              width="20"
              height="20"
              viewBox="0 0 20 20"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.8"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
            >
              <path d={motion ? "M2 10H6L9 3L12 17L15 10H18" : "M2 10H18"} />
            </svg>
          </button>
          {enough && (
            <button
              type="button"
              onClick={() => {
                if (!playing && (index < 0 || index === frames.length - 1)) setPicked(frames[0]);
                setPlaying(!playing);
              }}
            >
              {playing ? tr("Pauze", "Pause") : tr("Speel dag", "Play day")}
            </button>
          )}
          {frame && (
            <button
              type="button"
              onClick={() => {
                setPlaying(false);
                setPicked(null);
              }}
            >
              <span className="flow-back-prefix">{tr("Terug naar ", "Back to ")}</span>{tr("nu", "now")}
            </button>
          )}
        </div>
      </div>
      {chartHere && <DayCurve preview={preview} goal={goal} />}
      {chartHere && frame && <FlowComparison live={live} meter={meter} preview={preview} />}
      {detail && (
        <div className="flow-detail" role="status">
          {label(detail, flows[detail])} · {power(flows[detail])}
          <br />
          {description(detail, flows[detail], flows.car == null)}
          <button type="button" className="flow-explore" onClick={() => onExplore(detail)}>
            {detail === "car" ? tr("Laadplan auto", "Car charging plan")
              : detail === "battery" ? tr("Batterijplan", "Battery plan") : tr("Inzichten", "Insights")}
            <Icon name="next" />
          </button>
        </div>
      )}
      {progress && editGoal ? <GoalProgress p={progress} edit={editGoal}/> : goal && <GoalCaption goal={goal} />}
    </div>
  );
}
