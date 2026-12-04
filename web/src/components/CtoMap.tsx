import L from "leaflet";
import "leaflet/dist/leaflet.css";
import { useEffect, useRef } from "react";
import type { CtoClient, CtoDetail } from "../api";
import { dbm } from "../format";
import { CTO_COLOR, STATE_COLOR, STATE_LABEL } from "../mapStates";

const TILES = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
const ATTRIBUTION = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>';

const esc = (s: string | null | undefined) =>
  (s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);

function clientPopup(c: CtoClient): string {
  return `
    <div class="lumio-popup">
      <p class="lumio-popup-title">${esc(c.name)}</p>
      <p class="lumio-popup-state" style="color:${STATE_COLOR[c.state]}">● ${STATE_LABEL[c.state]}${
        c.rx_dbm !== null && c.state !== "offline" ? ` · ${esc(dbm(c.rx_dbm))}` : ""
      }</p>
      ${c.address ? `<p>${esc(c.address)}</p>` : ""}
      <p class="lumio-popup-muted">${c.port ? `porta ${c.port} · ` : ""}${esc(c.serial)}</p>
      <p class="lumio-popup-links">${c.onu_id ? `<a href="/onus/${c.onu_id}" data-link>Ver ONU</a>` : ""}</p>
    </div>`;
}

/**
 * Mapa de uma CTO: a caixa (losango) e os clientes ligados nela, cada um com uma linha
 * (o drop) colorida pelo estado da ONU. Clicar num cliente avisa a página (onSelect).
 */
export function CtoMap({
  cto,
  selected,
  onSelect,
  onNavigate,
}: {
  cto: CtoDetail;
  selected?: string | null;
  onSelect?: (clientId: string) => void;
  onNavigate?: (path: string) => void;
}) {
  const el = useRef<HTMLDivElement>(null);
  const map = useRef<L.Map | null>(null);
  const layer = useRef<L.LayerGroup | null>(null);
  const markers = useRef(new Map<string, L.CircleMarker>());
  const fitted = useRef<string | null>(null);
  const onSelectRef = useRef(onSelect);
  onSelectRef.current = onSelect;

  useEffect(() => {
    if (!el.current || map.current) return;
    const m = L.map(el.current, { preferCanvas: true }).setView([cto.lat, cto.lon], 17);
    L.tileLayer(TILES, { attribution: ATTRIBUTION, maxZoom: 19 }).addTo(m);
    layer.current = L.layerGroup().addTo(m);
    map.current = m;
    const node = el.current;
    const onClick = (e: MouseEvent) => {
      const a = (e.target as HTMLElement).closest("a[data-link]") as HTMLAnchorElement | null;
      if (a && onNavigate) {
        e.preventDefault();
        onNavigate(a.getAttribute("href")!);
      }
    };
    node.addEventListener("click", onClick);
    const ro = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(() => m.invalidateSize());
    ro?.observe(node);
    return () => {
      ro?.disconnect();
      node.removeEventListener("click", onClick);
      m.remove();
      map.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const m = map.current;
    const g = layer.current;
    if (!m || !g) return;
    g.clearLayers();
    markers.current.clear();
    const located = cto.clients.filter((c) => c.lat !== null && c.lon !== null);
    for (const c of located) {
      L.polyline(
        [
          [cto.lat, cto.lon],
          [c.lat!, c.lon!],
        ],
        { color: STATE_COLOR[c.state], weight: 2, opacity: 0.6, dashArray: c.state === "offline" ? "4 4" : undefined, interactive: false },
      ).addTo(g);
    }
    for (const c of located) {
      const mk = L.circleMarker([c.lat!, c.lon!], {
        radius: 7,
        color: "#ffffff",
        weight: 2,
        fillColor: STATE_COLOR[c.state],
        fillOpacity: 0.95,
      })
        .bindPopup(clientPopup(c))
        .bindTooltip(c.port ? `${c.port} · ${c.name}` : c.name, { direction: "top", offset: [0, -6] })
        .on("click", () => onSelectRef.current?.(c.id))
        .addTo(g);
      markers.current.set(c.id, mk);
    }
    L.marker([cto.lat, cto.lon], {
      icon: L.divIcon({
        className: "",
        iconSize: [0, 0],
        html: `<div class="lumio-cto lumio-cto-hl"><span style="background:${CTO_COLOR[cto.state]}"></span><b>${esc(cto.name)}</b></div>`,
      }),
      zIndexOffset: 1000,
      title: `CTO ${cto.name}`,
    }).addTo(g);
    if (fitted.current !== cto.id) {
      const pts: [number, number][] = [[cto.lat, cto.lon], ...located.map((c) => [c.lat!, c.lon!] as [number, number])];
      if (pts.length > 1) m.fitBounds(L.latLngBounds(pts), { padding: [40, 40], maxZoom: 18 });
      else m.setView([cto.lat, cto.lon], 17);
      fitted.current = cto.id;
    }
  }, [cto]);

  // cliente escolhido na lista: destaca e abre o cartão (só mexe nos marcadores que mudaram)
  const styled = useRef<string | null>(null);
  useEffect(() => {
    const prev = styled.current ? markers.current.get(styled.current) : undefined;
    if (prev && styled.current !== selected) prev.setStyle({ radius: 7, weight: 2 });
    const mk = selected ? markers.current.get(selected) : undefined;
    styled.current = mk ? selected! : null;
    if (mk && map.current) {
      mk.setStyle({ radius: 10, weight: 3 });
      map.current.panTo(mk.getLatLng());
      mk.openPopup();
    }
  }, [selected, cto]);

  return <div ref={el} className="z-0 h-full min-h-80 w-full" role="region" aria-label={`Mapa da CTO ${cto.name}`} />;
}
