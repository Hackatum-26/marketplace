// Map of a requirement's site and the offers matched to it, with the route
// to each. Road routes come from GET /v1/route (OpenRouteService on the
// server); without a key, or when ORS can't route a pair, the server answers
// with a straight line and the map draws it dashed.
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import { useEffect, useRef, useState } from "react";

import { api } from "./api";
import { distance } from "./format";
import { t } from "./i18n";
import type { GeoPoint, Match } from "./types";

interface RouteResponse {
  source: "road" | "straight";
  path: [number, number][];
  distance_m: number;
  duration_s?: number | null;
}

// Offers don't move and sites rarely do: keep routes for the session so
// switching requirements or reloading after a reservation doesn't refetch.
const routeCache = new Map<string, Promise<RouteResponse>>();

function route(from: GeoPoint, to: GeoPoint): Promise<RouteResponse> {
  const key = [from.lat, from.lon, to.lat, to.lon].map((n) => n.toFixed(5)).join(",");
  let found = routeCache.get(key);
  if (!found) {
    const q = new URLSearchParams({
      from_lat: String(from.lat),
      from_lon: String(from.lon),
      to_lat: String(to.lat),
      to_lon: String(to.lon),
    });
    found = api<RouteResponse>(`/v1/route?${q}`);
    found.catch(() => routeCache.delete(key)); // retry a failure next time
    routeCache.set(key, found);
  }
  return found;
}

function cssVar(name: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || "#2f6b3f";
}

function pin(label: string, kind: "site" | "offer", active: boolean): L.DivIcon {
  return L.divIcon({
    className: "",
    html: `<span class="map-pin map-pin-${kind}${active ? " active" : ""}">${label}</span>`,
    iconSize: [26, 26],
    iconAnchor: [13, 13],
  });
}

export function MatchMap({
  site,
  matches,
  activeId,
  onPick,
}: {
  site: GeoPoint;
  matches: Match[];
  /** The match whose card is hovered or focused: its route is drawn on top. */
  activeId: string | null;
  onPick: (matchId: string) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const map = useRef<L.Map | null>(null);
  const layer = useRef<L.LayerGroup | null>(null);
  const [routes, setRoutes] = useState<Record<string, RouteResponse>>({});

  // One Leaflet map per mounted component.
  useEffect(() => {
    if (!box.current) return;
    const m = L.map(box.current, { scrollWheelZoom: false, attributionControl: true });
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
    }).addTo(m);
    layer.current = L.layerGroup().addTo(m);
    map.current = m;
    return () => {
      m.remove();
      map.current = null;
      layer.current = null;
    };
  }, []);

  // Routes for the offers on show.
  useEffect(() => {
    let live = true;
    for (const m of matches) {
      const at = m.offer?.pickup_location;
      if (!at) continue;
      route(site, at)
        .then((r) => live && setRoutes((prev) => (prev[m.id] === r ? prev : { ...prev, [m.id]: r })))
        .catch(() => undefined); // no line beats a broken page
    }
    return () => {
      live = false;
    };
  }, [site.lat, site.lon, matches]);

  // Frame the site and every offer whenever the set changes.
  const framing = matches.map((m) => m.id).join("|") + `@${site.lat},${site.lon}`;
  useEffect(() => {
    const m = map.current;
    if (!m) return;
    const points: L.LatLngTuple[] = [[site.lat, site.lon]];
    for (const match of matches) {
      const at = match.offer?.pickup_location;
      if (at) points.push([at.lat, at.lon]);
    }
    if (points.length === 1) m.setView(points[0], 13);
    else m.fitBounds(L.latLngBounds(points), { padding: [28, 28], maxZoom: 14 });
  }, [framing]);

  // Pins and lines.
  useEffect(() => {
    const group = layer.current;
    if (!group) return;
    group.clearLayers();
    const accent = cssVar("--accent");
    const muted = cssVar("--muted");

    matches.forEach((m, i) => {
      const at = m.offer?.pickup_location;
      if (!at) return;
      const active = m.id === activeId;
      const r = routes[m.id];
      const path: L.LatLngTuple[] = r ? r.path : [[site.lat, site.lon], [at.lat, at.lon]];
      const line = L.polyline(path, {
        color: active ? accent : muted,
        weight: active ? 5 : 3,
        opacity: active ? 0.95 : 0.8,
        dashArray: !r || r.source === "straight" ? "6 8" : undefined,
      }).addTo(group);
      if (active) line.bringToFront();
      L.marker([at.lat, at.lon], { icon: pin(String(i + 1), "offer", active), zIndexOffset: active ? 500 : 0 })
        .on("click", () => onPick(m.id))
        .bindTooltip(
          `#${i + 1} · ${distance(r?.distance_m ?? m.distance_m)}${
            r?.duration_s ? ` · ${t("map.drive_min", { min: Math.round(r.duration_s / 60) })}` : ""
          }`,
        )
        .addTo(group);
    });
    L.marker([site.lat, site.lon], { icon: pin("⌂", "site", false), zIndexOffset: 1000 })
      .bindTooltip(t("map.site"))
      .addTo(group);
  }, [matches, routes, activeId, site.lat, site.lon, onPick]);

  const shown = matches.filter((m) => routes[m.id]);
  const anyStraight = matches.some((m) => !routes[m.id] || routes[m.id].source === "straight");
  const anyRoad = shown.some((m) => routes[m.id].source === "road");

  return (
    <figure className="match-map">
      <div ref={box} className="match-map-canvas" role="img" aria-label={t("map.label")} />
      <figcaption className="hint">
        {anyRoad && <span>{t("map.legend_road")}</span>}
        {anyStraight && <span>{t(anyRoad ? "map.legend_straight_some" : "map.legend_straight")}</span>}
      </figcaption>
    </figure>
  );
}
