import { useEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";

import { SETUP_LOCATION } from "./setupCopy";
import { lonLatToWorld, worldToLonLat } from "./setupFlow";

// OSM tiles are the one online resource CLAUDE.md allows, on /setup only. The CSP allows
// https://*.tile.openstreetmap.org, so tiles come from a subdomain host.
const TILE_URL = (z: number, x: number, y: number) =>
  `https://a.tile.openstreetmap.org/${z}/${x}/${y}.png`;
const HEIGHT = 240;
const MIN_Z = 3;
const MAX_Z = 18;

type Props = {
  lat: number | null;
  lon: number | null;
  onPick: (lat: number, lon: number) => void;
};

/**
 * Tiny dependency-free slippy map for the location step (#294): drag to pan, +/- to zoom, click to
 * drop the pin. Coordinates can always be typed instead (the inputs next to it are the accessible
 * path), so the map itself is a pointer convenience.
 */
export function SetupMap({ lat, lon, onPick }: Props) {
  const ref = useRef<HTMLDivElement | null>(null);
  const [width, setWidth] = useState(320);
  const [zoom, setZoom] = useState(lat !== null ? 15 : 7);
  // Map centre in lon/lat; follows the pin when it changes from outside (typed coordinates).
  const [center, setCenter] = useState<{ lon: number; lat: number }>({
    lon: lon ?? 5.29,
    lat: lat ?? 52.13,
  });
  const drag = useRef<{ x: number; y: number; moved: boolean; cx: number; cy: number } | null>(null);

  useEffect(() => {
    if (lat !== null && lon !== null) setCenter({ lat, lon });
  }, [lat, lon]);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const measure = () => setWidth(Math.max(200, Math.round(el.getBoundingClientRect().width)));
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const c = lonLatToWorld(center.lon, center.lat, zoom);
  const left = c.x - width / 2;
  const top = c.y - HEIGHT / 2;
  const n = 2 ** zoom;
  const tiles: { key: string; src: string; x: number; y: number }[] = [];
  for (let tx = Math.floor(left / 256); tx <= Math.floor((left + width) / 256); tx++) {
    for (let ty = Math.floor(top / 256); ty <= Math.floor((top + HEIGHT) / 256); ty++) {
      if (ty < 0 || ty >= n) continue;
      const wrapped = ((tx % n) + n) % n;
      tiles.push({
        key: `${zoom}/${tx}/${ty}`,
        src: TILE_URL(zoom, wrapped, ty),
        x: tx * 256 - left,
        y: ty * 256 - top,
      });
    }
  }
  const pin = lat !== null && lon !== null ? lonLatToWorld(lon, lat, zoom) : null;

  function onPointerDown(e: ReactPointerEvent<HTMLDivElement>) {
    if ((e.target as HTMLElement).closest("button")) return;
    drag.current = { x: e.clientX, y: e.clientY, moved: false, cx: c.x, cy: c.y };
    e.currentTarget.setPointerCapture?.(e.pointerId);
  }

  function onPointerMove(e: ReactPointerEvent<HTMLDivElement>) {
    const d = drag.current;
    if (!d) return;
    const dx = e.clientX - d.x;
    const dy = e.clientY - d.y;
    if (Math.abs(dx) + Math.abs(dy) > 4) d.moved = true;
    if (d.moved) setCenter(worldToLonLat(d.cx - dx, d.cy - dy, zoom));
  }

  function onPointerUp(e: ReactPointerEvent<HTMLDivElement>) {
    const d = drag.current;
    drag.current = null;
    if (!d || d.moved || !ref.current) return;
    const rect = ref.current.getBoundingClientRect();
    const p = worldToLonLat(left + (e.clientX - rect.left), top + (e.clientY - rect.top), zoom);
    onPick(Math.round(p.lat * 1e5) / 1e5, Math.round(p.lon * 1e5) / 1e5);
  }

  return (
    <div
      ref={ref}
      className="setup-map"
      data-testid="setup-map"
      role="application"
      aria-label={SETUP_LOCATION.mapLabel}
      style={{ height: HEIGHT }}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
    >
      {tiles.map((t) => (
        <img
          key={t.key}
          className="setup-map-tile"
          src={t.src}
          alt=""
          draggable={false}
          // Offline / blocked tiles: show the plain map background instead of a broken-image icon.
          onError={(e) => {
            e.currentTarget.style.visibility = "hidden";
          }}
          style={{ left: t.x, top: t.y }}
        />
      ))}
      {pin && (
        <span
          className="setup-map-pin"
          data-testid="setup-map-pin"
          aria-hidden="true"
          style={{ left: pin.x - left, top: pin.y - top }}
        />
      )}
      <div className="setup-map-zoom">
        <button
          type="button"
          aria-label={SETUP_LOCATION.zoomIn}
          onClick={() => setZoom((z) => Math.min(MAX_Z, z + 1))}
        >
          +
        </button>
        <button
          type="button"
          aria-label={SETUP_LOCATION.zoomOut}
          onClick={() => setZoom((z) => Math.max(MIN_Z, z - 1))}
        >
          −
        </button>
      </div>
      <span className="setup-map-attribution">{SETUP_LOCATION.attribution}</span>
    </div>
  );
}
