// Cliente da API da Lumio. O token fica no localStorage do navegador.

export type CollectionStatus = "ok" | "error" | "pending" | "late" | "disabled";

export interface PlanUsage {
  used: number;
  limit: number;
}

export interface Me {
  user_id: string;
  email: string;
  name: string;
  role: "admin" | "operator";
  /** Dono do provedor: só ele vê e altera página de status, ACS e ERP. */
  is_owner?: boolean;
  tenant_id: string;
  tenant_name: string;
  olts: PlanUsage;
  /** Painel do ACS TR-069 do provedor; null = botão "Abrir no ACS" escondido. */
  acs_url?: string | null;
  /** Telegram vinculado (quem é no Telegram); null = não vinculado. */
  telegram_name?: string | null;
  /** Bot do Telegram do provedor; null = o provedor não tem canal do Telegram. */
  telegram_bot?: string | null;
}

export interface TelegramLink {
  code: string;
  expires_at: string;
  bot: string;
  url: string;
}

/** Link que abre o Telegram para adicionar o bot a um grupo, já com o código que liga o grupo ao canal. */
export function telegramGroupLink(bot: string, code: string): string {
  return `https://t.me/${bot}?startgroup=${code}`;
}

/** Link que abre a ONU no ACS TR-069 (o ACS acha o equipamento pelo serial, em qualquer formato). */
export function acsLink(acsUrl: string, serial: string): string {
  return `${acsUrl.replace(/\/+$/, "")}/abrir?serial=${encodeURIComponent(serial)}`;
}

export interface Olt {
  id: string;
  lat: number | null;
  lon: number | null;
  name: string;
  host: string | null;
  snmp_port: number;
  vendor: string | null;
  model: string | null;
  sys_name: string | null;
  status_interval_s: number;
  optical_interval_s: number;
  enabled: boolean;
  has_community: boolean;
  has_community_write?: boolean;
  /** Acesso à linha de comando (migração executada pela Lumio). */
  cli_protocol?: "ssh" | "telnet";
  cli_port?: number | null;
  cli_user?: string | null;
  has_cli?: boolean;
  provision_script_id?: string | null;
  remove_script_id?: string | null;
  /** Nome da OLT no ERP, quando diferente do nome na Lumio. */
  erp_name?: string | null;
  collection_status: CollectionStatus;
  last_poll_at: string | null;
  last_error: string | null;
  discovered_at: string | null;
  pon_ports: number;
  onus_total: number;
  onus_online: number;
  active_alarms: number;
}

export interface OltList {
  items: Olt[];
  usage: PlanUsage;
}

export interface ConnectionTest {
  ok: boolean;
  vendor?: string | null;
  model?: string | null;
  sys_name?: string | null;
  pon_ports?: string[];
  onus?: number | null;
  error?: string | null;
}

export interface Discovery {
  ok: boolean;
  pon_ports: number;
  onus: number;
  error: string | null;
}

export interface OltSaved {
  olt: Olt;
  discovery: Discovery;
}

export interface OltInput {
  name: string;
  host: string;
  snmp_port: number;
  community?: string;
  status_interval_s: number;
  optical_interval_s: number;
  enabled: boolean;
  community_write?: string;
  cli_protocol?: "ssh" | "telnet";
  cli_port?: number;
  cli_user?: string;
  cli_password?: string;
  /** "" = automático (padrão do provedor ou modelo da Lumio) */
  provision_script_id?: string;
  remove_script_id?: string;
  lat?: number | null;
  lon?: number | null;
  /** "" = apaga (o ERP usa o mesmo nome da OLT) */
  erp_name?: string;
}

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

const TOKEN_KEY = "lumio.token";
export const LOGOUT_EVENT = "lumio:logout";

export const session = {
  get(): string | null {
    try {
      return localStorage.getItem(TOKEN_KEY);
    } catch {
      return null;
    }
  },
  set(token: string) {
    try {
      localStorage.setItem(TOKEN_KEY, token);
    } catch {
      /* navegador sem storage: a sessão dura até recarregar */
    }
  },
  clear() {
    try {
      localStorage.removeItem(TOKEN_KEY);
    } catch {
      /* idem */
    }
  },
};

// Mensagens de validação do FastAPI (422) viram uma frase legível
function errorMessage(detail: unknown, status: number): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((d: { loc?: unknown[]; msg?: string }) => {
        const field = Array.isArray(d.loc) ? d.loc[d.loc.length - 1] : "";
        return field ? `${field}: ${d.msg}` : d.msg;
      })
      .join("; ");
  }
  return `erro ${status}`;
}

export async function api<T>(path: string, options: { method?: string; body?: unknown } = {}): Promise<T> {
  const token = session.get();
  const res = await fetch(`/api${path}`, {
    method: options.method ?? "GET",
    headers: {
      ...(options.body !== undefined ? { "Content-Type": "application/json" } : {}),
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
  });
  if (res.status === 401 && token) {
    session.clear();
    window.dispatchEvent(new Event(LOGOUT_EVENT));
  }
  if (!res.ok) {
    let detail: unknown;
    try {
      detail = (await res.json()).detail;
    } catch {
      detail = undefined;
    }
    throw new ApiError(res.status, errorMessage(detail, res.status));
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

// ------------------------------------------------------------------ painel (sprint 4)

export type Severity = "critical" | "major" | "minor" | "warning";
export type AlarmStatus = "active" | "acknowledged" | "cleared";
export type AlarmKind =
  | "pon_fiber_cut"
  | "pon_unstable"
  | "onu_flapping"
  | "pppoe_swapped"
  | "onu_offline"
  | "onu_rx_low"
  | "olt_unreachable"
  | "olt_cpu_high";

export interface Alarm {
  id: string;
  kind: AlarmKind;
  severity: Severity;
  status: AlarmStatus;
  source: "trap" | "poll";
  olt_id: string;
  olt_name: string;
  pon_id: string | null;
  pon: string | null;
  onu_id: string | null;
  onu_index: number | null;
  onu_serial: string | null;
  parent_id: string | null;
  children: number;
  occurrences: number;
  details: Record<string, unknown>;
  first_seen_at: string;
  last_seen_at: string;
  created_at: string;
  cleared_at: string | null;
  latency_ms: number | null;
  acknowledged_at: string | null;
  acknowledged_by: string | null;
  // atendimento (chamado)
  assigned_to_id: string | null;
  assigned_to: string | null;
  assigned_at: string | null;
  first_assigned_at: string | null;
  work_closed_at: string | null;
  work_closed_by: string | null;
  resolution_cause: Cause | null;
  resolution_notes: string | null;
  customer_name: string | null;
  affected_customers: number;
  maintenance_id?: string | null;
  maintenance_reason?: string | null;
  /** queda causada por um reinício pedido na Lumio (sem aviso) */
  command_id?: string | null;
  escalated_at?: string | null;
}

export interface Page<T> {
  items: T[];
  total: number;
}

export interface CollectionHealth {
  stopped: boolean;
  last_reading_at: string | null;
  olts: number;
}

export interface Overview {
  olts: Record<"total" | "ok" | "error" | "late" | "pending" | "disabled", number>;
  onus: Record<"total" | "online" | "offline" | "unknown", number>;
  rx_low: number;
  rx_trend: number;
  customers: number;
  customers_offline?: number;
  maintenance_active?: number;
  alarms: Record<Severity | "total", number>;
  recent_alarms: Alarm[];
}

/** Uma hora das últimas 24 h (mini-gráficos da visão geral). */
export interface HourPoint {
  t: string;
  critical: number;
  major: number;
  other: number;
  open: number;
  onus_offline: number;
}

export interface Pon {
  id: string;
  name: string;
  onus_total: number;
  onus_online: number;
  rx_avg: number | null;
  rx_min: number | null;
  active_alarms: number;
}

export interface Onu {
  id: string;
  olt_id: string;
  olt_name: string;
  pon_id: string;
  pon: string;
  onu_index: number;
  serial: string | null;
  online: boolean | null;
  rx_dbm: number | null;
  tx_dbm: number | null;
  last_change_at: string | null;
  last_seen_at: string | null;
  active_alarms: AlarmKind[];
  match?: string | null; // na busca: por que apareceu (PPPoE, MAC de um aparelho)
}

/** O que o ACS TR-069 sabe da ONU (lido pelo coletor). */
export interface CpeHost {
  mac: string;
  ip: string | null;
  name: string | null;
  active: boolean | null;
  interface: string | null;
}

export interface CpeVoipLine {
  line: number;
  enabled: boolean | null;
  status: string | null;
  registered: boolean;
  username: string | null;
  number: string | null;
  server: string | null;
}

export interface OnuCpe {
  serial: string;
  acs_id: string;
  model: string | null;
  sw_version: string | null;
  online: boolean;
  last_inform: string | null;
  uptime_s: number | null;
  pppoe: string | null;
  pppoe_expected: string | null;
  pppoe_swapped: boolean;
  client: string | null;
  wan_status: string | null;
  wan_ip: string | null;
  ssid: string | null;
  voip: CpeVoipLine[];
  hosts: CpeHost[];
  acs_alerts: { rule: string; title: string; opened: number | null }[];
  tree_read_at: string | null;
  updated_at: string;
}

export interface AcsIntegration {
  panel_url: string | null;
  api_url: string | null;
  username: string | null;
  has_password: boolean;
  enabled: boolean;
  sync_at: string | null;
  sync_error: string | null;
  acs_cpes: number | null;
  cpes: number;
  matched: number;
}

export interface ErpStats {
  fetched: number;
  customers: number;
  created: number;
  updated: number;
  moved: number;
  removed: number;
  cancelled: number;
  no_serial: number;
  duplicates: number;
  no_coords: number;
  unmatched: number;
  cto_linked?: number;
  cto_missing?: number;
  port_linked?: number | null;
  ports_freed?: number;
  with_pppoe?: number | null;
}

export interface ErpIntegration {
  url: string | null;
  username: string | null;
  has_password: boolean;
  has_token: boolean;
  enabled: boolean;
  sync_at: string | null;
  tried_at: string | null;
  requested: boolean;
  sync_error: string | null;
  stats: ErpStats | null;
  customers: number;
  /** Consulta de uma conexão pelo PPPoE ("Consultar no ERP"); null: desligada. */
  lookup_url?: string | null;
}

/** Nome de OLT (ponto de acesso) que o ERP usa nos clientes. */
export interface ErpOltName {
  name: string;
  customers: number;
  olt_id: string | null;
}

/** Conexão do cliente no ERP, consultada na hora (sem senhas). */
export interface ErpConnection {
  id: number | string | null;
  pppoe: string | null;
  mac: string | null;
  serial: string | null;
  olt_code: string | null;
  slot: number | null;
  pon: number | null;
  ip: string | null;
}

export interface ErpLookup {
  pppoe: string;
  connections: ErpConnection[];
  checked_at: string;
}

export interface Readings {
  items: { ts: string; rx_dbm: number | null; tx_dbm: number | null }[];
  bucket_s: number;
}

/** Monta "?a=1&b=2" ignorando vazios; arrays viram parâmetros repetidos. */
export function query(params: Record<string, string | number | boolean | string[] | null | undefined>): string {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === "") continue;
    for (const item of Array.isArray(v) ? v : [v]) sp.append(k, String(item));
  }
  const s = sp.toString();
  return s ? `?${s}` : "";
}

// ------------------------------------------------------------------ notificações e relatórios (sprint 5)

export type ChannelType = "email" | "webhook" | "telegram";

export interface Delivery {
  id: string;
  event: "opened" | "cleared" | "test";
  status: "pending" | "sending" | "sent" | "failed" | "suppressed";
  attempts: number;
  last_error: string | null;
  created_at: string;
  sent_at: string | null;
  alarm_kind: AlarmKind | null;
  alarm_severity: Severity | null;
}

export interface Channel {
  id: string;
  name: string;
  type: ChannelType;
  target: string;
  min_severity: Severity;
  notify_clear: boolean;
  enabled: boolean;
  created_at: string;
  last_delivery: Delivery | null;
  /** Telegram: @usuario do bot (sem @). */
  telegram_bot?: string | null;
  /** Telegram: nome do grupo ligado; null = ainda sem grupo. */
  telegram_chat_title?: string | null;
  /** Telegram: código do link "adicionar ao grupo" (só para admin, enquanto não há grupo). */
  telegram_connect_code?: string | null;
}

export interface ChannelCreated {
  channel: Channel;
  secret: string | null;
}

export interface AvailabilityReport {
  period: { from: string; to: string };
  overall_availability_pct: number | null;
  olts: {
    olt: string;
    onus: number;
    availability_pct: number | null;
    onu_downtime_min: number;
    onu_outages: number;
    fiber_cuts: number;
    olt_management_pct: number;
    olt_unreachable_min: number;
  }[];
  worst_onus: { olt: string; pon: string; onu: number; serial: string | null; availability_pct: number; downtime_min: number; outages: number }[];
}

export interface AlarmsReport {
  period: { from: string; to: string };
  total: number;
  open: number;
  mttr_min: number | null;
  by_kind: Partial<Record<AlarmKind, number>>;
  by_severity: Partial<Record<Severity, number>>;
  timeline?: { bucket: "hour" | "day"; points: { t: string; critical: number; major: number; other: number }[] };
}

/** Baixa um arquivo da API (com o token) e entrega ao navegador. */
export async function downloadFile(path: string, options: { method?: string; body?: unknown } = {}): Promise<void> {
  const token = session.get();
  const res = await fetch(`/api${path}`, {
    method: options.method ?? "GET",
    headers: {
      ...(options.body !== undefined ? { "Content-Type": "application/json" } : {}),
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
  });
  if (!res.ok) {
    let detail: unknown;
    try {
      detail = (await res.json()).detail;
    } catch {
      detail = undefined;
    }
    throw new ApiError(res.status, detail ? errorMessage(detail, res.status) : `não foi possível baixar (erro ${res.status})`);
  }
  const name = /filename="([^"]+)"/.exec(res.headers.get("Content-Disposition") ?? "")?.[1] ?? "lumio-relatorio";
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export type Role = Me["role"];

export interface AppUser {
  id: string;
  name: string;
  email: string;
  role: Role;
  /** Dono do provedor: não pode ser removido pelo painel. */
  is_owner?: boolean;
  created_at: string;
}

export interface UserInput {
  name: string;
  email: string;
  password: string;
  role: Role;
}

// ------------------------------------------------------------------ atendimento

export type Cause =
  | "fiber_third_party"
  | "fiber_natural"
  | "power"
  | "equipment"
  | "customer"
  | "maintenance"
  | "configuration"
  | "no_fault"
  | "other";

export interface TimelineItem {
  at: string;
  kind: "opened" | "assigned" | "transferred" | "note" | "closed" | "reopened" | "notified" | "escalated" | "cleared";
  actor: string | null;
  target: string | null;
  body: string | null;
}

export interface AttendanceOperator {
  name: string;
  taken: number;
  closed: number;
  open: number;
  tme_min: number | null;
  tma_min: number | null;
  time_in_attendance_min: number;
  notes: number;
}

export interface AttendanceReport {
  summary: {
    tickets: number;
    assumed: number;
    unattended: number;
    closed: number;
    in_progress: number;
    tme_min: number | null;
    tma_min: number | null;
    tma_max_min: number | null;
    sla_assume_min: number;
    assumed_within_sla_pct: number | null;
  };
  operators: AttendanceOperator[];
  causes: { cause: Cause; label: string; count: number; pct: number; tma_min: number | null }[];
}

// ------------------------------------------------------------------ clientes e mapa

export type CustomerState = "online" | "offline" | "low" | "trend" | "unknown";

export interface Customer {
  id: string;
  code: string | null;
  name: string;
  phone: string | null;
  address: string | null;
  district: string | null;
  city: string | null;
  plan: string | null;
  lat: number | null;
  lon: number | null;
  serial: string;
  onu_id: string | null;
  olt_id: string | null;
  olt_name: string | null;
  pon: string | null;
  onu_index: number | null;
  rx_dbm: number | null;
  state: CustomerState;
  ticket_id: string | null;
  cto_id?: string | null;
  cto_name?: string | null;
  cto_port?: number | null;
  pppoe?: string | null;
  /** Onde o ERP diz que o cliente está ligado. */
  erp_olt?: string | null;
  erp_slot?: number | null;
  erp_pon?: number | null;
  /** Cadastro do ERP diferente da posição coletada: outra OLT ou outra PON. */
  erp_diff?: "olt" | "pon" | null;
}

export interface ImportResult {
  created: number;
  updated: number;
  unmatched: number;
  errors: { line: number; error: string }[];
}

export interface MapOlt {
  id: string;
  name: string;
  lat: number | null;
  lon: number | null;
  located: boolean;
  reachable: boolean | null;
  onus_total: number;
  onus_online: number;
  open_alarms: number;
}

/** Cliente no mapa: só o que desenha o ponto e filtra; a ficha completa vem de /customers/{id}. */
export type MapCustomer = Pick<
  Customer,
  "id" | "name" | "phone" | "lat" | "lon" | "state" | "olt_id" | "olt_name" | "pon" | "district" | "ticket_id" | "cto_id" | "cto_name"
>;

/** CTO no mapa: sem observações (estão na página da CTO). */
export type MapCto = Omit<Cto, "notes" | "pon_id"> & Partial<Pick<Cto, "notes" | "pon_id">>;

export interface MapData {
  olts: MapOlt[];
  customers: MapCustomer[];
  ctos?: MapCto[];
  /** bairro -> grupos da relação de bairros do provedor (em geral a OLT que atende) */
  districtGroups?: Record<string, string[]>;
}

const MAP_PLAIN = ["id", "name", "phone", "lat", "lon"] as const;
const MAP_CODED = ["state", "olt_id", "olt_name", "pon", "district", "ticket_id", "cto_id", "cto_name"] as const;
const CTO_PLAIN = ["id", "name", "lat", "lon", "ports", "used", "free", "online", "offline", "address"] as const;
const CTO_CODED = ["state", "olt_id", "olt_name", "pon", "splitter", "ticket_id"] as const;
type Coded = { v: unknown[]; i: number[] };
type Columns = Record<string, unknown[] | Coded>;

/** Como o /map chega: clientes e CTOs em colunas; as de poucos valores, como {v: valores, i: índices}. */
export interface MapWire {
  olts: MapOlt[];
  ctos: Columns;
  customers: Columns;
  district_groups?: Record<string, string[]>;
}

function decodeColumns<T>(cols: Columns, plain: readonly string[], coded: readonly string[]): T[] {
  const n = (cols.id as unknown[] | undefined)?.length ?? 0;
  const out: T[] = new Array(n);
  for (let k = 0; k < n; k++) {
    const o: Record<string, unknown> = {};
    for (const f of plain) o[f] = (cols[f] as unknown[])[k];
    for (const f of coded) {
      const c = cols[f] as Coded;
      o[f] = c.v[c.i[k]];
    }
    out[k] = o as T;
  }
  return out;
}

function encodeColumns(items: object[], plain: readonly string[], coded: readonly string[]): Columns {
  const rows = items as Record<string, unknown>[];
  const cols: Columns = {};
  for (const f of plain) cols[f] = rows.map((r) => r[f] ?? null);
  for (const f of coded) {
    const index = new Map<unknown, number>();
    const i = rows.map((r) => {
      const v = r[f] ?? null;
      if (!index.has(v)) index.set(v, index.size);
      return index.get(v)!;
    });
    cols[f] = { v: [...index.keys()], i };
  }
  return cols;
}

/** Remonta um objeto por cliente e por CTO a partir das colunas do /map. */
export function decodeMap(wire: MapWire): MapData {
  return {
    olts: wire.olts,
    customers: decodeColumns<MapCustomer>(wire.customers, MAP_PLAIN, MAP_CODED),
    ctos: decodeColumns<MapCto>(wire.ctos, CTO_PLAIN, CTO_CODED),
    ...(wire.district_groups ? { districtGroups: wire.district_groups } : {}),
  };
}

/** O contrário de decodeMap (testes e simulações). */
export function encodeMap(data: MapData): MapWire {
  return {
    olts: data.olts,
    customers: encodeColumns(data.customers, MAP_PLAIN, MAP_CODED),
    ctos: encodeColumns(data.ctos ?? [], CTO_PLAIN, CTO_CODED),
    ...(data.districtGroups ? { district_groups: data.districtGroups } : {}),
  };
}

export const fetchMap = async (): Promise<MapData> => decodeMap(await api<MapWire>("/map"));

/** Só uma cidade (nome como em /map/cities). */
export const fetchCityMap = async (city: string): Promise<MapData> =>
  decodeMap(await api<MapWire>(`/map?city=${encodeURIComponent(city)}`));

/** Cidade da rede na entrada do mapa: tamanho e problemas de cada uma. */
export interface MapCity {
  name: string;
  lat: number;
  lon: number;
  /** [[sul, oeste], [norte, leste]], sem os endereços soltos longe da cidade */
  bounds: [[number, number], [number, number]];
  customers: number;
  online: number;
  offline: number;
  low: number;
  trend: number;
  unknown: number;
  ctos: number;
  ctos_alert: number;
  free_ports: number;
  tickets: number;
}

/** Sem cidades (provedor pequeno ou sem a cidade no cadastro): lista vazia, e o painel abre o mapa inteiro. */
export interface MapCities {
  cities: MapCity[];
  customers: number;
}

// ------------------------------------------------------------------ CTOs e viabilidade

export type CtoState = "ok" | "partial" | "down" | "empty";

/** Uma página da lista de CTOs; os totais são de todas as CTOs da busca. */
export interface CtoPage {
  items: Cto[];
  total: number;
  totals: { ctos: number; ports: number; used: number; full: number; down: number };
}

export interface Cto {
  id: string;
  name: string;
  olt_id: string | null;
  olt_name: string | null;
  pon: string | null;
  pon_id: string | null;
  splitter: string | null;
  ports: number;
  used: number;
  free: number;
  online: number;
  offline: number;
  state: CtoState;
  lat: number;
  lon: number;
  address: string | null;
  notes: string | null;
  ticket_id: string | null;
}

export interface CtoPort {
  port: number;
  customer_id: string | null;
  customer_name: string | null;
  serial: string | null;
  onu_id: string | null;
  state: CustomerState | null;
}

export interface CtoClient {
  id: string;
  name: string;
  code: string | null;
  phone: string | null;
  address: string | null;
  plan: string | null;
  lat: number | null;
  lon: number | null;
  port: number | null;
  serial: string;
  onu_id: string | null;
  onu_index: number | null;
  state: CustomerState;
  rx_dbm: number | null;
  tx_dbm: number | null;
  last_seen_at: string | null;
  last_change_at: string | null;
  drops_7d: number;
  last_cause: string | null;
  ticket_id: string | null;
}

export interface CtoDetail extends Cto {
  port_map: CtoPort[];
  without_port: CtoPort[];
  clients: CtoClient[];
}

export interface CtoNear extends Cto {
  distance_m: number;
  in_range: boolean;
}

export interface Viability {
  lat: number;
  lon: number;
  radius_m: number;
  viable: boolean;
  best: CtoNear | null;
  nearby: CtoNear[];
}

export interface GeoResult {
  label: string;
  lat: number;
  lon: number;
  /** achou o número da casa (senão o ponto é a rua) */
  precise?: boolean;
}

export interface CtoImportResult {
  created: number;
  updated: number;
  unmatched_olts: number;
  errors: { line: number; error: string }[];
}

export interface OnuCommand {
  id: string;
  action: "reboot";
  status: "pending" | "sent" | "done" | "failed";
  reason: string | null;
  error: string | null;
  requested_by_name: string | null;
  created_at: string;
  sent_at: string | null;
  finished_at: string | null;
}

/** Consulta de sinal ao vivo (o coletor lê a ONU na OLT na hora). */
export interface OnuSignal {
  id: string;
  status: "pending" | "sent" | "done" | "failed";
  error: string | null;
  result: { serial: string; online: boolean; rx_dbm: number | null; tx_dbm: number | null; cause: string | null } | null;
  created_at: string;
  finished_at: string | null;
}

export interface AtRiskOnu {
  onu_id: string;
  serial: string | null;
  onu_index: number;
  rx_dbm: number;
  olt_id: string;
  olt_name: string;
  pon: string;
  slope_db_day: number;
  points: number;
  days_to_limit: number;
  customer_id?: string | null;
  customer_name?: string | null;
}

// ------------------------------------------------------------------ manutenção programada

export type MaintenanceState = "active" | "scheduled" | "finished" | "cancelled";

export interface MaintenanceWindow {
  id: string;
  olt_id: string;
  olt_name: string;
  pon_id: string | null;
  pon: string | null;
  reason: string;
  starts_at: string;
  ends_at: string;
  created_by: string | null;
  created_at: string;
  cancelled_at: string | null;
  state: MaintenanceState;
  alarms_silenced: number;
  kind: MessageKind;
  notify_customers: boolean;
  whatsapp_account_id: string | null;
  notify_before_h: number;
  msg_before: string | null;
  msg_after: string | null;
  before_queued_at: string | null;
  after_queued_at: string | null;
  /** Mensagens aos clientes por situação (sent, failed, skipped...). */
  messages: Partial<Record<CustomerMessageStatus, number>>;
}

export interface MaintenanceAudience {
  customers: number;
  with_phone: number;
  opted_out: number;
  without_phone: number;
}

// ------------------------------------------------------------------ WhatsApp aos clientes

export type MessageKind = "preventiva" | "corretiva" | "emergencial" | "troca_equipamento" | "migracao";
export type MessageMoment = "before" | "after";
export type CustomerMessageStatus = "pending" | "sending" | "sent" | "failed" | "skipped" | "cancelled";

export interface WhatsAppAccount {
  id: string;
  name: string;
  display_phone: string | null;
  phone_number_id: string;
  template_name: string;
  template_lang: string;
  /** Modo teste: tudo vai para este celular. */
  test_phone: string | null;
  is_default: boolean;
  enabled: boolean;
  created_at: string;
  sent_30d: number;
  failed_30d: number;
  last_error: string | null;
}

export interface MessageTemplate {
  kind: MessageKind;
  kind_label: string;
  moment: MessageMoment;
  moment_label: string;
  body: string;
  is_default: boolean;
  default_body: string;
  updated_at: string | null;
}

export interface MessageTemplates {
  placeholders: Record<string, string>;
  items: MessageTemplate[];
}

export interface MessagePreview {
  text: string;
  length: number;
  errors: string[];
}

export interface CustomerMessage {
  id: string;
  customer_id: string | null;
  customer_name: string | null;
  phone: string | null;
  body: string;
  source_type: string;
  source_id: string | null;
  moment: "before" | "after" | "test";
  status: CustomerMessageStatus;
  attempts: number;
  last_error: string | null;
  created_at: string;
  sent_at: string | null;
  account_name: string | null;
}

export interface CustomerMessagePage {
  items: CustomerMessage[];
  total: number;
  counts: Partial<Record<CustomerMessageStatus, number>>;
}

// ------------------------------------------------------------------ escalonamento

export interface EscalationRule {
  id: string;
  name: string;
  min_severity: Severity;
  after_minutes: number;
  channel_id: string;
  channel_name: string;
  channel_type: ChannelType;
  enabled: boolean;
  created_at: string;
  escalations_30d: number;
}

// ------------------------------------------------------------------ auditoria

export type AuditCategory = "auth" | "user" | "olt" | "channel" | "escalation" | "maintenance" | "customer" | "cto" | "onu" | "status_page" | "acs" | "whatsapp" | "message_template" | "migration" | "cli_script" | "custom_report";

export interface AuditEntry {
  id: string;
  at: string;
  actor_id: string | null;
  actor_name: string | null;
  action: string;
  action_label: string;
  target_type: string | null;
  target_id: string | null;
  target_label: string | null;
  details: Record<string, unknown>;
  ip: string | null;
}

export interface AuditPage {
  items: AuditEntry[];
  total: number;
}

// ------------------------------------------------------------------ assistente de IA

export interface AssistantStatus {
  configured: boolean;
  provider: string;
  daily_limit: number;
  remaining_today: number;
}

export interface AssistantReply {
  reply: string;
  mapping: Record<string, string>;
  tools: string[];
  model: string;
  remaining_today: number;
}

// ------------------------------------------------------------------ chassi da OLT

export interface ChassisOnu {
  id: string;
  onu_index: number;
  serial: string | null;
  state: CustomerState;
  rx_dbm: number | null;
  customer: string | null;
}

export interface ChassisPon {
  id: string;
  name: string;
  onus: ChassisOnu[];
  fiber_cut: boolean;
  in_maintenance: boolean;
}

// ---------------------------------------------------------------- mapa de calor
export type HeatLayerName = "outages" | "signal" | "occupancy";

export interface Hotspot {
  label: string;
  lat: number;
  lon: number;
  /** quedas, dBm médio ou % de ocupação (conforme a camada) */
  value: number;
  detail: string;
  cto_id: string | null;
}

/** Pedaço do mapa para o mapa de calor (os mesmos filtros do mapa da rede). */
export interface HeatScope {
  city?: string | null;
  olt?: string;
  pon?: string;
  district?: string;
}

/** Relação de bairros de uma cidade, como foi colada (grupo e primeiro bairro na linha, os outros recuados). */
export interface DistrictRelation {
  city: string;
  text: string;
  groups: number;
  districts: number;
}

export interface HeatData {
  layer: HeatLayerName;
  days: number;
  points: { lat: number; lon: number; weight: number }[];
  hotspots: Hotspot[];
  /** quedas no período / clientes com sinal fraco / CTOs cheias */
  total: number;
}

// ---------------------------------------------------------------- saúde da PON
/** down: rompida · unstable: PON instável · attention: ONUs caindo · stable */
export type PonVerdict = "down" | "unstable" | "attention" | "stable";

export interface PonHealth {
  pon_id: string;
  pon: string;
  olt_id: string;
  olt_name: string;
  hours: number;
  verdict: PonVerdict;
  diagnosis: string | null;
  ticket_id: string | null;
  onus_total: number;
  onus_online: number;
  drops: number;
  onus_with_drops: number;
  fiber_cuts: number;
  planned: number;
  causes: { cause: string; count: number }[];
  timeline: { at: string; drops: number }[];
  onus: {
    onu_id: string;
    onu_index: number;
    serial: string | null;
    customer_name: string | null;
    online: boolean | null;
    rx_dbm: number | null;
    drops: number;
    last_cause: string | null;
    last_drop_at: string;
    flapping: boolean;
  }[];
  rx_avg: number | null;
  rx_weak: number;
  rx_low: number;
}

export interface PonHealthItem {
  pon_id: string;
  pon: string;
  olt_id: string;
  olt_name: string;
  verdict: PonVerdict;
  drops: number;
  onus_with_drops: number;
  top_cause: string | null;
  /** ONUs sem sinal agora (PON rompida). */
  onus_offline?: number;
}

// ------------------------------------------------------------------ migração de OLT/PON

export type MigrationStatus = "planned" | "running" | "done" | "cancelled";
export type MigrationItemState = "waiting" | "online" | "offline_target" | "failed";

export interface MigrationPair {
  source_pon_id: string;
  source_pon: string;
  target_pon_id: string;
  target_pon: string;
  onus: number;
  customers: number;
  /** ONUs que já estão na PON de destino. */
  target_used: number;
  vlan: number | null;
}

export interface MigrationPlanItem {
  serial: string;
  customer_id: string | null;
  customer_name: string | null;
  source_pon_id: string;
  source_pon: string;
  source_onu_index: number;
  target_pon_id: string;
  target_pon: string;
  target_onu_index: number;
  online: boolean | null;
}

export interface MigrationPlan {
  source_olt: string;
  target_olt: string;
  pairs: MigrationPair[];
  items: MigrationPlanItem[];
  errors: string[];
  warnings: string[];
  customers: number;
  with_phone: number;
}

export interface MigrationSummary {
  id: string;
  name: string;
  source_olt_id: string;
  source_olt: string;
  target_olt_id: string;
  target_olt: string;
  status: MigrationStatus;
  starts_at: string;
  ends_at: string;
  created_by: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  execute_on_olt: boolean;
  notify_customers: boolean;
  total: number;
  /** ONUs online na OLT de destino. */
  arrived: number;
  failed: number;
}

export interface MigrationItem {
  id: string;
  serial: string;
  customer_id: string | null;
  customer_name: string | null;
  source_pon: string;
  source_onu_index: number;
  target_pon: string;
  target_onu_index: number;
  state: MigrationItemState;
  status: "pending" | "sent" | "provisioned" | "failed" | "skipped";
  last_error: string | null;
  removal: "sent" | "done" | "failed" | null;
  removal_error: string | null;
  /** O que a OLT respondeu aos comandos. */
  output: string | null;
  found_at: string | null;
  wrong_position: boolean;
  rx_dbm: number | null;
  onu_id: string | null;
  arrived_at: string | null;
}

export interface MigrationDetail extends MigrationSummary {
  line_profile_id: number | null;
  srv_profile_id: number | null;
  vlan: number | null;
  user_vlan: number | null;
  gemport: number;
  keep_onu_index: boolean;
  description: string;
  onu_type: string | null;
  remove_from_source: boolean;
  notes: string | null;
  whatsapp_account_id: string | null;
  notify_before_h: number;
  msg_before: string | null;
  msg_after: string | null;
  pairs: MigrationPair[];
  items: MigrationItem[];
  windows: { id: string; pon: string | null; starts_at: string; ends_at: string; cancelled_at: string | null; messages: Partial<Record<CustomerMessageStatus, number>> }[];
}

// ------------------------------------------------------------------ scripts de OLT

export type ScriptVendor = "huawei" | "fiberhome";
export type ScriptAction = "provision" | "remove";

export interface CliScript {
  id: string | null;
  key: string | null;
  builtin: boolean;
  name: string;
  vendor: ScriptVendor;
  action: ScriptAction;
  models: string | null;
  session_start: string;
  commands: string;
  recover: string;
  error_patterns: string;
  ignore_patterns: string;
  is_default: boolean;
  olts: string[];
  updated_at: string | null;
}

export interface ScriptField {
  name: string;
  help: string;
  example: string;
}

export interface CliScripts {
  vendors: Record<ScriptVendor, string>;
  actions: Record<ScriptAction, string>;
  fields: ScriptField[];
  session_fields: ScriptField[];
  builtins: CliScript[];
  items: CliScript[];
}

/** O script que a OLT vai usar (mesma regra da API): o escolhido, o padrão do provedor, ou o modelo da Lumio. */
export function scriptFor(scripts: CliScripts, olt: Pick<Olt, "vendor" | "model" | "provision_script_id" | "remove_script_id">, action: ScriptAction): CliScript | null {
  const vendor = (olt.vendor ?? "huawei") as ScriptVendor;
  const chosen = action === "provision" ? olt.provision_script_id : olt.remove_script_id;
  const mine = scripts.items.filter((s) => s.vendor === vendor && s.action === action);
  const own = chosen ? mine.find((s) => s.id === chosen) : mine.find((s) => s.is_default);
  if (own) return own;
  const key =
    vendor === "fiberhome" ? `fiberhome-${(olt.model ?? "").toUpperCase().startsWith("AN6") ? "an6000" : "an5516"}-${action}` : `${vendor}-${action}`;
  return scripts.builtins.find((s) => s.key === key) ?? null;
}

/** Campos {x} usados nos comandos (sem as linhas de comentário). */
export function scriptFields(commands: string): string[] {
  const text = commands
    .split(/\r?\n/)
    .filter((l) => !l.trim().startsWith("#"))
    .join("\n");
  return [...new Set([...text.matchAll(/\{([a-z_]+)\}/g)].map((m) => m[1]))];
}

// ------------------------------------------------------------------ gestão

export interface MgmtNetworkRow {
  city: string;
  other: boolean;
  customers: number;
  with_onu: number;
  online: number;
  offline: number;
  inactive: number;
  monitored: number;
  availability_pct: number | null;
  affected: number;
  affected_pct: number | null;
  outages: number;
  down_min: number;
  recurrent: number;
  rx_low: number;
  rx_warn: number;
}

export type IssueKind =
  | "no_serial"
  | "duplicate_serial"
  | "onu_not_found"
  | "inactive"
  | "onu_duplicated"
  | "no_cto"
  | "cto_unknown"
  | "no_port"
  | "port_conflict"
  | "position_diff"
  | "no_coords";

export interface MgmtSummary {
  period: { from: string; to: string; effective_from: string; effective_to: string };
  monitoring_since: string | null;
  network: {
    total: MgmtNetworkRow | null;
    by_city: MgmtNetworkRow[];
    daily: { day: string; affected: number; outages: number; fiber_cuts: number }[];
    fiber_cuts: { count: number; open: number; mttr_min: number | null };
    worst_ctos: { id: string; name: string; city: string | null; customers: number; affected: number; outages: number; down_min: number }[];
  };
  prevention: {
    rx_low: number;
    rx_warn: number;
    rx_low_dbm: number;
    rx_warn_dbm: number;
    trend: number;
    trend_days: number;
    recurrent: number;
    recurrent_min: number;
    onus_flapping_open: number;
    pons_unstable_open: number;
    unstable_pons: { id: string; olt: string; pon: string; alerts: number; open: boolean }[];
    by_city: { city: string; online: number; rx_low: number; rx_warn: number; recurrent: number }[];
  };
  capacity: {
    customers: number;
    growth: {
      start: number | null;
      end: number | null;
      created: number;
      removed: number;
      syncs: number;
      since: string | null;
      daily: { day: string; customers: number }[];
    };
    ctos: {
      total: number;
      ports: number;
      used: number;
      free: number;
      occupancy_pct: number | null;
      buckets: { over: number; full: number; high: number; ok: number; empty: number };
      high_pct: number;
      by_city: { city: string; other: boolean; ctos: number; ports: number; used: number; free: number; full: number; occupancy_pct: number | null }[];
    };
    pons: {
      total: number;
      limit: number;
      near_limit: number;
      buckets: { near: number; mid: number; low: number; empty: number };
      fullest: { id: string; olt: string; pon: string; onus: number }[];
    };
  };
  data: {
    customers: number;
    complete: number;
    complete_pct: number | null;
    erp_contracts: number | null;
    erp_sync_at: string | null;
    erp_issues_ready: boolean;
    kinds: { kind: IssueKind; label: string; description: string; fix_in: "erp" | "olt" | "lumio"; count: number; source: "erp" | "lumio" }[];
  };
}

export interface DataIssue {
  kind: IssueKind;
  code: string | null;
  name: string | null;
  serial: string | null;
  city: string | null;
  district: string | null;
  cto: string | null;
  cto_port: number | null;
  detail: string | null;
}

// ------------------------------------------------------------------ relatório personalizado

export type CustomDataset = "onus" | "alarms" | "pons" | "olts";
export type CustomColumnKind = "text" | "int" | "dec1" | "dec2" | "dec3" | "dbm" | "pct" | "datetime" | "bool";
export type CustomFilter = "olts" | "status" | "signal" | "customer" | "city" | "q" | "kinds" | "severities" | "state";

export interface CustomColumn {
  key: string;
  label: string;
  kind: CustomColumnKind;
  default: boolean;
  /** Depende do período escolhido (quedas, tempo fora...). */
  period: boolean;
  group: string;
}

export interface CustomCatalog {
  datasets: {
    key: CustomDataset;
    label: string;
    description: string;
    uses_period: boolean;
    filters: CustomFilter[];
    default_sort: string;
    columns: CustomColumn[];
  }[];
  kinds: { key: AlarmKind; label: string }[];
  severities: { key: Severity; label: string }[];
  olts: { id: string; name: string }[];
  rx_low_dbm: number;
  rx_warn_dbm: number;
}

export interface CustomReportDef {
  dataset: CustomDataset;
  columns: string[];
  olt_ids: string[];
  status?: "online" | "offline" | null;
  signal?: "low" | "warn" | "ok" | null;
  customer?: "with" | "without" | null;
  city?: string | null;
  q?: string | null;
  kinds?: AlarmKind[];
  severities?: Severity[];
  state?: "open" | "cleared" | null;
  sort?: string | null;
  desc?: boolean;
  period_days?: number | null;
}

export interface CustomReportResult {
  dataset: CustomDataset;
  label: string;
  columns: { key: string; label: string; kind: CustomColumnKind }[];
  rows: (string | number | boolean | null)[][];
  total: number;
  truncated: boolean;
}

export interface SavedCustomReport {
  id: string;
  name: string;
  definition: CustomReportDef;
  created_by: string | null;
  updated_at: string;
}
