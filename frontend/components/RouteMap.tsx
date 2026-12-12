"use client";

import { useEffect, useMemo, useState } from "react";
import {
  CircleMarker,
  MapContainer,
  Polyline,
  TileLayer,
  Tooltip,
  useMap,
} from "react-leaflet";
import type { LatLngBoundsExpression } from "leaflet";
import "leaflet/dist/leaflet.css";
import type { ImportedWaypoint } from "@/lib/types";

// Optional aeronautical overlay (airspaces, navaids, airfields) — OpenAIP needs
// an API key. Set NEXT_PUBLIC_OPENAIP_KEY to enable the toggle; otherwise the
// OSM base shows alone, so the map always works. (Confirm the current tile URL
// against OpenAIP's docs — their tile host has changed historically.)
const OPENAIP_KEY = process.env.NEXT_PUBLIC_OPENAIP_KEY;

function FitBounds({ bounds }: { bounds: LatLngBoundsExpression | null }) {
  const map = useMap();
  useEffect(() => {
    if (bounds) map.fitBounds(bounds, { padding: [30, 30], maxZoom: 11 });
  }, [bounds, map]);
  return null;
}

export default function RouteMap({
  waypoints,
}: Readonly<{
  waypoints: ImportedWaypoint[];
}>) {
  const [showAip, setShowAip] = useState<boolean>(Boolean(OPENAIP_KEY));

  const line = useMemo(
    () => waypoints.map((w) => [w.lat, w.lon] as [number, number]),
    [waypoints],
  );
  const bounds = line.length ? (line as LatLngBoundsExpression) : null;
  const center = line[0] ?? ([46.5, 7.5] as [number, number]);

  return (
    <div className="relative h-full w-full">
      {OPENAIP_KEY && (
        <button
          type="button"
          onClick={() => setShowAip((v) => !v)}
          className={`absolute right-2 top-2 z-[1000] rounded-md border px-2 py-1 text-[11px] font-semibold shadow transition ${
            showAip
              ? "border-[var(--accent)] bg-[var(--accent)] text-white"
              : "border-[var(--line)] bg-white/90 text-[var(--ink)] hover:border-[var(--accent)]/60"
          }`}
          title="Toggle OpenAIP aeronautical overlay"
        >
          OpenAIP
        </button>
      )}

      <MapContainer
        center={center}
        zoom={8}
        scrollWheelZoom
        style={{ height: "100%", width: "100%" }}
        className="rounded-xl"
      >
        <TileLayer
          attribution="&copy; OpenStreetMap"
          url="https://tile.openstreetmap.org/{z}/{x}/{y}.png"
          maxZoom={18}
        />
        {OPENAIP_KEY && showAip && (
          <TileLayer
            attribution="&copy; OpenAIP"
            url={`https://api.tiles.openaip.net/api/data/openaip/{z}/{x}/{y}.png?apiKey=${OPENAIP_KEY}`}
            maxZoom={14}
            opacity={0.9}
          />
        )}

        <Polyline positions={line} pathOptions={{ color: "#e0552b", weight: 3 }} />

        {waypoints.map((w, i) => (
          <CircleMarker
            key={`${w.name}-${i}`}
            center={[w.lat, w.lon]}
            radius={w.is_airport ? 6 : 4}
            pathOptions={{
              color: w.is_airport ? "#0b6e4f" : "#e0552b",
              fillColor: w.is_airport ? "#0b6e4f" : "#ffffff",
              fillOpacity: 1,
              weight: 2,
            }}
          >
            <Tooltip direction="top" offset={[0, -4]}>
              <span style={{ fontWeight: 600 }}>{w.name}</span>
              {w.is_airport ? " · aerodrome" : ""}
            </Tooltip>
          </CircleMarker>
        ))}

        <FitBounds bounds={bounds} />
      </MapContainer>
    </div>
  );
}
