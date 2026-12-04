import L from "leaflet";
import simpleheat from "simpleheat";

export interface HeatDatum {
  lat: number;
  lon: number;
  weight: number; // 0 a 1
}

/** Cores da mancha, do frio ao quente, por camada. */
export const HEAT_GRADIENTS = {
  outages: { 0.25: "#fde68a", 0.5: "#f59e0b", 0.75: "#ea580c", 1: "#b91c1c" },
  signal: { 0.25: "#bfdbfe", 0.5: "#a78bfa", 0.75: "#db2777", 1: "#9f1239" },
  occupancy: { 0.25: "#bbf7d0", 0.55: "#facc15", 0.8: "#f97316", 1: "#dc2626" },
} as const;

/**
 * Camada de calor (canvas por cima do mapa). Redesenha ao mover e ao dar zoom; o raio
 * cresce com o zoom para a mancha cobrir a mesma área na rua.
 */
export class HeatLayer extends L.Layer {
  private canvas: HTMLCanvasElement | null = null;
  private heat: ReturnType<typeof simpleheat> | null = null;

  constructor(
    private data: HeatDatum[],
    private gradient: Record<number, string>,
  ) {
    super();
  }

  setData(data: HeatDatum[], gradient: Record<number, string>) {
    this.data = data;
    this.gradient = gradient;
    this.heat?.gradient(gradient);
    this.redraw();
  }

  onAdd(map: L.Map) {
    const canvas = L.DomUtil.create("canvas", "leaflet-zoom-hide lumio-heat") as HTMLCanvasElement;
    canvas.style.pointerEvents = "none";
    this.canvas = canvas;
    this.heat = simpleheat(canvas).gradient(this.gradient);
    map.getPanes().overlayPane.appendChild(canvas);
    map.on("moveend zoomend resize", this.redraw, this);
    this.redraw();
    return this;
  }

  onRemove(map: L.Map) {
    map.off("moveend zoomend resize", this.redraw, this);
    this.canvas?.remove();
    this.canvas = null;
    this.heat = null;
    return this;
  }

  redraw() {
    const map = this._map;
    if (!map || !this.canvas || !this.heat) return;
    const size = map.getSize();
    const topLeft = map.containerPointToLayerPoint([0, 0]);
    L.DomUtil.setPosition(this.canvas, topLeft);
    this.canvas.width = size.x;
    this.canvas.height = size.y;
    this.heat.resize();
    // raio ~ 60 m na rua, nunca menor que 12 px nem maior que 60 px
    const metersPerPx = (40_075_016 * Math.cos((map.getCenter().lat * Math.PI) / 180)) / 2 ** (map.getZoom() + 8);
    const radius = Math.max(12, Math.min(60, 60 / metersPerPx));
    this.heat.radius(radius, radius * 0.9);
    const pad = radius * 2;
    const points: [number, number, number][] = [];
    for (const d of this.data) {
      const p = map.latLngToContainerPoint([d.lat, d.lon]);
      if (p.x < -pad || p.y < -pad || p.x > size.x + pad || p.y > size.y + pad) continue;
      points.push([p.x, p.y, Math.max(0.05, d.weight)]);
    }
    this.heat.data(points).max(1).draw(0.15);
  }
}
