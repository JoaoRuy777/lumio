// Linha do tempo do mapa: o estado da rede num instante, a partir das quedas.
import type { CtoState, MapCustomer, MapData } from "./api";

export interface Outage {
  customer_id: string;
  start: string;
  end: string | null;
  planned: boolean;
}

export interface TimelineData {
  start: string;
  end: string;
  outages: Outage[];
  truncated: boolean;
}

/** Uma leva de quedas que começaram juntas (um rompimento, uma OLT caindo). */
export interface TimelineEvent {
  at: number;
  /** início da última queda da leva */
  last: number;
  count: number;
  label: string;
  planned: boolean;
}

/** Quedas que começam até 2 min depois da primeira entram na mesma leva. */
const BURST_MS = 2 * 60_000;

interface Span {
  start: number;
  end: number;
}

export function spansByCustomer(outages: Outage[], now: number): Map<string, Span[]> {
  const out = new Map<string, Span[]>();
  for (const o of outages) {
    const span = {
      start: Date.parse(o.start),
      end: o.end ? Date.parse(o.end) : now,
    };
    out.set(o.customer_id, [...(out.get(o.customer_id) ?? []), span]);
  }
  return out;
}

const downAt = (spans: Span[] | undefined, t: number) => !!spans?.some((s) => s.start <= t && t < s.end);

/**
 * O mapa como estava no instante t: quem tinha queda em andamento fica "sem serviço";
 * os demais voltam ao estado de agora, sem o "sem serviço" atual. As CTOs seguem os clientes.
 */
export function mapAt(data: MapData, spans: Map<string, Span[]>, t: number): MapData {
  const customers: MapCustomer[] = data.customers.map((c) => {
    const down = downAt(spans.get(c.id), t);
    if (down) return c.state === "offline" ? c : { ...c, state: "offline" };
    return c.state === "offline" ? { ...c, state: "online", ticket_id: null } : c;
  });
  const byCto = new Map<string, { total: number; off: number }>();
  for (const c of customers) {
    if (!c.cto_id) continue;
    const n = byCto.get(c.cto_id) ?? { total: 0, off: 0 };
    n.total += 1;
    if (c.state === "offline") n.off += 1;
    byCto.set(c.cto_id, n);
  }
  const ctos = (data.ctos ?? []).map((t) => {
    const n = byCto.get(t.id);
    const state: CtoState = !n ? "empty" : n.off === 0 ? "ok" : n.off === n.total ? "down" : "partial";
    return {
      ...t,
      state,
      offline: n?.off ?? 0,
      online: (n?.total ?? 0) - (n?.off ?? 0),
    };
  });
  return { ...data, customers, ctos };
}

/** Levas de quedas em ordem, com o lugar mais afetado (CTO ou OLT · PON). */
export function timelineEvents(outages: Outage[], customers: MapCustomer[]): TimelineEvent[] {
  const who = new Map(customers.map((c) => [c.id, c]));
  const sorted = [...outages].sort((a, b) => Date.parse(a.start) - Date.parse(b.start));
  const groups: Outage[][] = [];
  for (const o of sorted) {
    const last = groups[groups.length - 1];
    if (last && Date.parse(o.start) - Date.parse(last[0].start) <= BURST_MS) last.push(o);
    else groups.push([o]);
  }
  return groups.map((g) => {
    const places = new Map<string, number>();
    for (const o of g) {
      const c = who.get(o.customer_id);
      const place = c?.cto_name ? `CTO ${c.cto_name}` : c?.olt_name ? `${c.olt_name} · PON ${c.pon}` : "local desconhecido";
      places.set(place, (places.get(place) ?? 0) + 1);
    }
    const ranked = [...places.entries()].sort((a, b) => b[1] - a[1]);
    const label = ranked[0][0] + (ranked.length > 1 ? ` e mais ${ranked.length - 1}` : "");
    return {
      at: Date.parse(g[0].start),
      last: Date.parse(g[g.length - 1].start),
      count: g.length,
      label,
      planned: g.every((o) => o.planned),
    };
  });
}
