/** Contas da página pública de status (/status/<endereço>), separadas da tela para testar sem React. */

export interface Area {
  id: number;
  city: string | null;
  district: string;
}
export type IncidentKind = "pon_fiber_cut" | "olt_unreachable";
export interface Incident {
  kind: IncidentKind;
  since: string;
  until?: string | null;
  ack_at?: string | null;
  places: number[];
}
export interface Maintenance {
  starts_at: string;
  ends_at: string;
  in_progress: boolean;
  places: number[];
}
export interface PublicStatus {
  name: string;
  updated_at: string;
  monitored_since: string | null;
  areas: Area[];
  incidents: Incident[];
  maintenance: Maintenance[];
  history: Incident[];
}

/** Um acontecimento na rua: as ocorrências do NOC que são o mesmo problema visto de várias PONs. */
export interface Event {
  kind: IncidentKind;
  since: string;
  until: string | null;
  ack_at: string | null;
  places: number[];
}

const MIN = 60_000;
const DAY = 24 * 60 * MIN;
/** Ocorrências do mesmo tipo que começam até 3 min uma da outra são o mesmo rompimento/queda. */
const SAME_EVENT_MS = 3 * MIN;

/** Para comparar o que a pessoa digita com o nome do lugar: sem acento, minúsculas, espaço simples. */
export const fold = (s: string) =>
  s.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase().replace(/\s+/g, " ").trim();

const collator = new Intl.Collator("pt-BR", { sensitivity: "base" });
export const byName = (a: string, b: string) => collator.compare(a, b);

export function mergeEvents(list: Incident[]): Event[] {
  const sorted = [...list].sort((a, b) => Date.parse(a.since) - Date.parse(b.since));
  const out: (Event & { first: number })[] = [];
  for (const i of sorted) {
    const t = Date.parse(i.since);
    let g: (typeof out)[number] | undefined;
    for (let k = out.length - 1; k >= 0 && !g; k--) if (out[k].kind === i.kind && t - out[k].first <= SAME_EVENT_MS) g = out[k];
    if (!g) {
      out.push({ kind: i.kind, since: i.since, until: i.until ?? null, ack_at: i.ack_at ?? null, places: [...i.places], first: t });
      continue;
    }
    g.places = [...new Set([...g.places, ...i.places])];
    // aberto se qualquer parte ainda está aberta; senão termina com a última
    g.until = g.until === null || !i.until ? null : Date.parse(i.until) > Date.parse(g.until) ? i.until : g.until;
    if (i.ack_at && (!g.ack_at || Date.parse(i.ack_at) < Date.parse(g.ack_at))) g.ack_at = i.ack_at;
  }
  return out.map(({ first: _, ...e }) => e);
}

/** Lugares que batem com o que foi digitado: primeiro os que começam com o texto. */
export function searchAreas(areas: Area[], query: string, limit = 8): Area[] {
  const q = fold(query);
  if (!q) return [];
  const words = q.split(" ");
  const scored: { a: Area; score: number }[] = [];
  for (const a of areas) {
    const d = fold(a.district);
    const all = `${d} ${fold(a.city ?? "")}`;
    if (!words.every((w) => all.includes(w))) continue;
    const score = d.startsWith(q) ? 0 : d.split(" ").some((w) => w.startsWith(words[0])) ? 1 : 2;
    scored.push({ a, score });
  }
  scored.sort((x, y) => x.score - y.score || byName(x.a.district, y.a.district) || byName(x.a.city ?? "", y.a.city ?? ""));
  return scored.slice(0, limit).map((s) => s.a);
}

/** Lugares agrupados por cidade, em ordem alfabética. */
export function byCity(ids: number[], areas: Map<number, Area>): { city: string | null; districts: string[] }[] {
  const groups = new Map<string, { city: string | null; districts: string[] }>();
  for (const id of ids) {
    const a = areas.get(id);
    if (!a) continue;
    const key = a.city ?? "";
    if (!groups.has(key)) groups.set(key, { city: a.city, districts: [] });
    groups.get(key)!.districts.push(a.district);
  }
  return [...groups.values()]
    .map((g) => ({ ...g, districts: g.districts.sort(byName) }))
    .sort((a, b) => (a.city === null ? 1 : b.city === null ? -1 : byName(a.city, b.city)));
}

/** "Centro, Marília" (ou só o bairro, se a cidade não veio do ERP). */
export const placeName = (a: Area) => (a.city ? `${a.district}, ${a.city}` : a.district);

/** Como guardar o lugar escolhido no aparelho: o id muda de uma resposta para outra, o nome não. */
export const placeKey = (a: Area) => `${fold(a.city ?? "")}|${fold(a.district)}`;
export const findPlace = (areas: Area[], key: string | null) => (key ? areas.find((a) => placeKey(a) === key) : undefined);

/** Minutos fora do ar entre from e to, juntando os períodos que se sobrepõem. */
export function downMinutes(events: Event[], from: number, to: number, now: number): number {
  const spans = events
    .map((e) => [Math.max(Date.parse(e.since), from), Math.min(e.until ? Date.parse(e.until) : now, to)] as const)
    .filter(([a, b]) => b > a)
    .sort((x, y) => x[0] - y[0]);
  let total = 0;
  let end = -Infinity;
  for (const [a, b] of spans) {
    if (b <= end) continue;
    total += b - Math.max(a, end);
    end = b;
  }
  return total / MIN;
}

export interface Day {
  start: number;
  /** null: a Lumio ainda não monitorava a rede nesse dia */
  minutes: number | null;
}

/** Os últimos n dias (hoje por último), em hora local, com os minutos fora do ar de cada um. */
export function days(events: Event[], monitoredSince: string | null, now: number, n = 30): Day[] {
  const today = new Date(now);
  today.setHours(0, 0, 0, 0);
  const since = monitoredSince ? Date.parse(monitoredSince) : now;
  const out: Day[] = [];
  for (let i = n - 1; i >= 0; i--) {
    const d = new Date(today);
    d.setDate(d.getDate() - i);
    const start = d.getTime();
    const next = new Date(d);
    next.setDate(next.getDate() + 1);
    const end = Math.min(next.getTime(), now);
    out.push({ start, minutes: end <= since ? null : downMinutes(events, Math.max(start, since), end, now) });
  }
  return out;
}

/** Fração do tempo monitorado nos últimos n dias em que o lugar teve internet. null sem dado suficiente. */
export function availability(events: Event[], monitoredSince: string | null, now: number, n = 30): number | null {
  if (!monitoredSince) return null;
  const from = Math.max(Date.parse(monitoredSince), now - n * DAY);
  if (now - from < 60 * MIN) return null;
  return 1 - downMinutes(events, from, now, now) / ((now - from) / MIN);
}
