import L from "leaflet";
import "leaflet/dist/leaflet.css";
import { useEffect, useRef } from "react";
import type { MapCity } from "../api";
import { ATTRIBUTION, TILES } from "./mapTiles";

const esc = (s: string) =>
  s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);
const fmt = (n: number) => n.toLocaleString("pt-BR");

/** Tamanho da bolha pela raiz do número de clientes: a maior cidade não esconde as pequenas. */
function bubble(c: MapCity, max: number): L.DivIcon {
  const size = Math.round(26 + 38 * Math.sqrt(c.customers / Math.max(max, 1)));
  const tone = c.offline > 0 ? "bad" : c.low + c.trend + c.ctos_alert > 0 ? "warn" : "ok";
  return L.divIcon({
    className: "",
    iconSize: [size, size],
    html: `<div class="lumio-city lumio-city-${tone}"><span>${c.offline > 0 ? fmt(c.offline) : ""}</span><b>${esc(c.name)}</b></div>`,
  });
}

/** Entrada do mapa da rede: uma bolha por cidade; clicar abre a cidade. */
export function CitiesMap({
  cities,
  onPick,
  className = "h-[520px]",
}: {
  cities: MapCity[];
  onPick: (name: string) => void;
  className?: string;
}) {
  const el = useRef<HTMLDivElement>(null);
  const map = useRef<L.Map | null>(null);
  const layer = useRef<L.LayerGroup | null>(null);
  const fitted = useRef(false);
  const onPickRef = useRef(onPick);
  onPickRef.current = onPick;

  useEffect(() => {
    if (!el.current || map.current) return;
    const m = L.map(el.current, { zoomControl: true }).setView([-22.2139, -49.9458], 9);
    L.tileLayer(TILES, { attribution: ATTRIBUTION, maxZoom: 19 }).addTo(m);
    layer.current = L.layerGroup().addTo(m);
    map.current = m;
    const ro = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(() => m.invalidateSize());
    ro?.observe(el.current);
    return () => {
      ro?.disconnect();
      m.remove();
      map.current = null;
    };
  }, []);

  useEffect(() => {
    const m = map.current;
    const g = layer.current;
    if (!m || !g) return;
    g.clearLayers();
    const max = Math.max(...cities.map((c) => c.customers), 1);
    // as maiores por baixo: a bolha pequena ao lado continua clicável
    for (const c of [...cities].sort((a, b) => b.customers - a.customers)) {
      const parts = [`${fmt(c.customers)} clientes`, c.offline ? `${fmt(c.offline)} sem serviço` : "", `${fmt(c.ctos)} CTOs`];
      L.marker([c.lat, c.lon], { icon: bubble(c, max), title: `${c.name}: ${parts.filter(Boolean).join(", ")}`, riseOnHover: true })
        .on("click", () => onPickRef.current(c.name))
        .addTo(g);
    }
    if (!fitted.current && cities.length) {
      m.fitBounds(L.latLngBounds(cities.map((c) => [c.lat, c.lon] as [number, number])), { padding: [50, 50], maxZoom: 12 });
      fitted.current = true;
    }
  }, [cities]);

  return <div ref={el} className={`z-0 w-full overflow-hidden rounded-xl border border-slate-200 ${className}`} role="region" aria-label="Mapa das cidades" />;
}
