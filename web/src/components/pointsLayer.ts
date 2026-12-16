import L from "leaflet";

/**
 * Clientes, CTOs, grupos e linhas do mapa desenhados num canvas só, em vez de um
 * marcador HTML por item: com 35 mil clientes e 12 mil CTOs numa cidade, o navegador
 * travava com dezenas de milhares de elementos. Desenha só o que está na tela (com
 * uma folga para arrastar), agrupa de longe e acha o item do clique pela posição.
 */

export interface MapPoint<T = unknown> {
  kind: "customer" | "cto";
  lat: number;
  lon: number;
  /** posição no mundo com zoom 0 (pixels da projeção do Leaflet) */
  wx: number;
  wy: number;
  color: string;
  /** customer: raio do círculo; cto: meio lado do losango */
  size: number;
  /** ordem de desenho: maior fica por cima */
  order: number;
  /** entra nos grupos quando o mapa agrupa */
  groupable: boolean;
  /** só aparece a partir deste zoom */
  minZoom?: number;
  ref: T;
}

export interface MapLine {
  a: [number, number]; // mundo, zoom 0
  b: [number, number];
  color: string;
  width: number;
}

export interface Placed<T = unknown> {
  x: number;
  y: number;
  /** tamanho na tela (a CTO encolhe de longe) */
  s: number;
  p: MapPoint<T>;
}

export interface Group {
  x: number;
  y: number;
  n: number;
  bounds: [[number, number], [number, number]];
}

export interface View {
  zoom: number;
  /** canto de cima à esquerda do canvas, em pixels do mundo nesse zoom */
  ox: number;
  oy: number;
  width: number;
  height: number;
}

export const GROUP_PX = 80;

/** CTO de longe fica menor: numa cidade inteira são milhares de losangos */
export const ctoScale = (zoom: number) => (zoom >= 15 ? 1 : zoom >= 13 ? 0.75 : 0.5);

export function worldXY(lat: number, lon: number): [number, number] {
  const p = L.CRS.EPSG3857.latLngToPoint(L.latLng(lat, lon), 0);
  return [p.x, p.y];
}

/** Quem fica na tela, já em coordenadas do canvas; os agrupáveis de cada célula viram um grupo. */
export function layout<T>(points: MapPoint<T>[], v: View, group: boolean): { placed: Placed<T>[]; groups: Group[] } {
  const scale = 2 ** v.zoom;
  const placed: Placed<T>[] = [];
  const cells = new Map<number, Placed<T>[]>();
  const cols = Math.ceil(v.width / GROUP_PX) + 2;
  // células presas ao mundo (não à tela), para os grupos não pularem ao arrastar
  const cx0 = Math.floor(v.ox / GROUP_PX);
  const cy0 = Math.floor(v.oy / GROUP_PX);
  const k = ctoScale(v.zoom);
  for (const p of points) {
    if (p.minZoom !== undefined && v.zoom < p.minZoom) continue;
    const gx = p.wx * scale;
    const gy = p.wy * scale;
    const x = gx - v.ox;
    const y = gy - v.oy;
    if (x < -12 || y < -12 || x > v.width + 12 || y > v.height + 12) continue;
    const it = { x, y, s: p.kind === "cto" ? p.size * k : p.size, p };
    if (group && p.groupable) {
      const key = (Math.floor(gy / GROUP_PX) - cy0) * cols + (Math.floor(gx / GROUP_PX) - cx0);
      const cell = cells.get(key);
      if (cell) cell.push(it);
      else cells.set(key, [it]);
    } else placed.push(it);
  }
  const groups: Group[] = [];
  for (const members of cells.values()) {
    if (members.length < 2) {
      placed.push(members[0]);
      continue;
    }
    let sx = 0;
    let sy = 0;
    let s = Infinity;
    let w = Infinity;
    let n = -Infinity;
    let e = -Infinity;
    for (const m of members) {
      sx += m.x;
      sy += m.y;
      s = Math.min(s, m.p.lat);
      n = Math.max(n, m.p.lat);
      w = Math.min(w, m.p.lon);
      e = Math.max(e, m.p.lon);
    }
    groups.push({ x: sx / members.length, y: sy / members.length, n: members.length, bounds: [[s, w], [n, e]] });
  }
  placed.sort((a, b) => a.p.order - b.p.order);
  return { placed, groups };
}

export const groupRadius = (n: number) => (n < 10 ? 14 : n < 100 ? 17 : n < 1000 ? 20 : 23);

/** O que está debaixo do ponteiro: o de cima primeiro (como foi desenhado), depois os grupos. */
export function hitTest<T>(
  placed: Placed<T>[],
  groups: Group[],
  x: number,
  y: number,
): { point: MapPoint<T> } | { group: Group } | null {
  for (let k = placed.length - 1; k >= 0; k--) {
    const it = placed[k];
    const r = it.s + 4;
    const dx = it.x - x;
    const dy = it.y - y;
    if (dx * dx + dy * dy <= r * r) return { point: it.p };
  }
  for (const g of groups) {
    const r = groupRadius(g.n);
    const dx = g.x - x;
    const dy = g.y - y;
    if (dx * dx + dy * dy <= r * r) return { group: g };
  }
  return null;
}

const fmt = (n: number) => (n >= 10_000 ? `${Math.round(n / 1000)} mil` : n.toLocaleString("pt-BR"));

export class PointsLayer<T = unknown> extends L.Layer {
  private canvas: HTMLCanvasElement | null = null;
  private points: MapPoint<T>[] = [];
  private lines: MapLine[] = [];
  private group: (zoom: number) => boolean = () => false;
  private placed: Placed<T>[] = [];
  private groups: Group[] = [];
  private pad = { x: 0, y: 0 };

  setData(points: MapPoint<T>[], lines: MapLine[], group: (zoom: number) => boolean) {
    this.points = points;
    this.lines = lines;
    this.group = group;
    this.redraw();
  }

  onAdd(map: L.Map) {
    const canvas = L.DomUtil.create("canvas", "leaflet-zoom-hide lumio-points") as HTMLCanvasElement;
    canvas.style.pointerEvents = "none";
    this.canvas = canvas;
    map.getPanes().overlayPane.appendChild(canvas);
    map.on("moveend resize", this.redraw, this); // o zoom também termina em moveend
    this.redraw();
    return this;
  }

  onRemove(map: L.Map) {
    map.off("moveend resize", this.redraw, this);
    this.canvas?.remove();
    this.canvas = null;
    return this;
  }

  /** item no ponto do mapa (coordenadas do contêiner) */
  hit(cp: L.Point) {
    return hitTest(this.placed, this.groups, cp.x + this.pad.x, cp.y + this.pad.y);
  }

  /** itens desenhados agora (o painel usa para os marcadores que pulsam) */
  visible(): Placed<T>[] {
    return this.placed;
  }

  redraw() {
    const map = this._map;
    const canvas = this.canvas;
    if (!map || !canvas) return;
    const size = map.getSize();
    // folga de um terço da tela em cada lado: arrastar não mostra borda vazia
    const pad = { x: Math.round(size.x / 3), y: Math.round(size.y / 3) };
    this.pad = pad;
    const w = size.x + 2 * pad.x;
    const h = size.y + 2 * pad.y;
    L.DomUtil.setPosition(canvas, map.containerPointToLayerPoint([-pad.x, -pad.y]));
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
    canvas.style.width = `${w}px`;
    canvas.style.height = `${h}px`;
    const zoom = map.getZoom();
    const min = map.getPixelBounds().min!;
    const view: View = { zoom, ox: min.x - pad.x, oy: min.y - pad.y, width: w, height: h };
    const { placed, groups } = layout(this.points, view, this.group(zoom));
    this.placed = placed;
    this.groups = groups;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);

    // linhas da fibra afetada (tracejadas, por baixo de tudo)
    const scale = 2 ** zoom;
    ctx.setLineDash([4, 4]);
    ctx.globalAlpha = 0.45;
    for (const l of this.lines) {
      const ax = l.a[0] * scale - view.ox;
      const ay = l.a[1] * scale - view.oy;
      const bx = l.b[0] * scale - view.ox;
      const by = l.b[1] * scale - view.oy;
      if ((ax < 0 && bx < 0) || (ay < 0 && by < 0) || (ax > w && bx > w) || (ay > h && by > h)) continue;
      ctx.strokeStyle = l.color;
      ctx.lineWidth = l.width;
      ctx.beginPath();
      ctx.moveTo(ax, ay);
      ctx.lineTo(bx, by);
      ctx.stroke();
    }
    ctx.setLineDash([]);

    // grupos de clientes com serviço
    for (const g of groups) {
      const r = groupRadius(g.n);
      ctx.globalAlpha = 0.25;
      ctx.fillStyle = "#16a34a";
      ctx.beginPath();
      ctx.arc(g.x, g.y, r + 4, 0, Math.PI * 2);
      ctx.fill();
      ctx.globalAlpha = 0.88;
      ctx.beginPath();
      ctx.arc(g.x, g.y, r, 0, Math.PI * 2);
      ctx.fill();
      ctx.globalAlpha = 1;
      ctx.fillStyle = "#fff";
      ctx.font = "600 12px system-ui, sans-serif";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(fmt(g.n), g.x, g.y + 0.5);
    }

    // clientes e CTOs, na ordem (os com problema por cima)
    ctx.globalAlpha = 1;
    ctx.strokeStyle = "#fff";
    for (const { x, y, s, p } of placed) {
      ctx.fillStyle = p.color;
      ctx.beginPath();
      if (p.kind === "cto") {
        ctx.moveTo(x, y - s);
        ctx.lineTo(x + s, y);
        ctx.lineTo(x, y + s);
        ctx.lineTo(x - s, y);
        ctx.closePath();
        ctx.lineWidth = s > 4 ? 2 : 1.25;
      } else {
        ctx.arc(x, y, s, 0, Math.PI * 2);
        ctx.lineWidth = 1.5;
      }
      ctx.fill();
      ctx.stroke();
    }
  }
}
