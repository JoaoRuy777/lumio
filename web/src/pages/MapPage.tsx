import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import {
  api,
  fetchCityMap,
  fetchMap,
  type CustomerState,
  type DistrictRelation,
  type HeatLayerName,
  type MapCities,
  type MapCity,
  type MapCustomer,
  type MapData,
} from "../api";
import { Button, Card, Loading, inputClass } from "../components/ui";
import { NetworkMap, type FocusTarget, type PickPoint } from "../components/NetworkMap";
import { CitiesMap } from "../components/CitiesMap";
import { ViabilityPanel } from "../components/ViabilityPanel";
import { HeatPanel, useHeat } from "../components/HeatPanel";
import { HEAT_GRADIENTS } from "../components/heatLayer";
import { CTO_COLOR, CTO_LABEL, STATE_COLOR, STATE_LABEL } from "../mapStates";
import { TimelineBar, TimelineEvents } from "../components/TimelineBar";
import { mapAt, spansByCustomer, timelineEvents, type TimelineData } from "../timeline";

type Mode = "live" | "heat" | "viab" | "time";

const selectClass = "rounded-lg border border-slate-300 bg-surface px-2 py-1.5 text-sm";

/** Filtra o mapa por OLT, PON, bairro ou chamado (CTOs e OLTs acompanham os clientes). */
function filterMap(data: MapData, f: { olt: string; pon: string; district: string; ticket: string | null }): MapData {
  if (!f.olt && !f.pon && !f.district && !f.ticket) return data;
  const customers = data.customers.filter(
    (c) =>
      (!f.olt || c.olt_id === f.olt) &&
      (!f.pon || c.pon === f.pon) &&
      (!f.district || c.district === f.district) &&
      (!f.ticket || c.ticket_id === f.ticket),
  );
  const ctoIds = new Set(customers.map((c) => c.cto_id));
  const ctos = (data.ctos ?? []).filter((t) =>
    f.district || f.ticket ? ctoIds.has(t.id) : (!f.olt || t.olt_id === f.olt) && (!f.pon || t.pon === f.pon),
  );
  const oltIds = new Set([...customers.map((c) => c.olt_id), ...ctos.map((t) => t.olt_id)]);
  const olts = data.olts.filter((o) => (f.olt ? o.id === f.olt : !f.ticket || oltIds.has(o.id)));
  return { ...data, customers, ctos, olts };
}

const STATES: CustomerState[] = ["offline", "low", "trend", "online", "unknown"];

/** Cantos do que sobrou no filtro, sem os 2% de cada ponta: um cliente com a coordenada do outro
 * lado da cidade não faz o bairro abrir a cidade inteira. */
export function trimmedCorners(points: [number, number][]): [number, number][] {
  if (points.length < 20) return points;
  const pick = (xs: number[], p: number) => xs[Math.min(xs.length - 1, Math.max(0, Math.round(p * (xs.length - 1))))];
  const lats = points.map((p) => p[0]).sort((a, b) => a - b);
  const lons = points.map((p) => p[1]).sort((a, b) => a - b);
  return [
    [pick(lats, 0.02), pick(lons, 0.02)],
    [pick(lats, 0.98), pick(lons, 0.98)],
  ];
}

/** Bairros da lista. Cidade com relação de bairros do provedor: só os bairros dela, agrupados pelo grupo
 * (em geral a OLT); flat = sem os grupos (com uma OLT escolhida). Cidade sem relação: todos os bairros. */
export function districtOptions(
  districts: string[],
  groups: Record<string, string[]> | undefined,
  flat = false,
): { group: string | null; items: string[] }[] {
  const byGroup = new Map<string, string[]>();
  for (const d of districts) for (const g of groups?.[d] ?? []) byGroup.set(g, [...(byGroup.get(g) ?? []), d]);
  if (!groups || !Object.keys(groups).length) return [{ group: null, items: districts }];
  if (flat) return [{ group: null, items: districts.filter((d) => groups[d]?.length) }];
  return [...byGroup.entries()].map(([group, items]) => ({ group, items }));
}

/** Mapa de uma cidade (ou da rede toda, no provedor sem cidades): filtros, modos e listas. */
function NetworkView({ city, cities, onCity }: { city: MapCity | null; cities: MapCity[]; onCity: (name: string | null) => void }) {
  const navigate = useNavigate();
  const [visible, setVisible] = useState<Set<CustomerState>>(new Set(STATES));
  const [focus, setFocus] = useState<FocusTarget | null>(null);
  const [showCtos, setShowCtos] = useState(true);
  const [mode, setMode] = useState<Mode>("live");
  const viab = mode === "viab";
  const heatOn = mode === "heat";
  const timeOn = mode === "time";
  // filtros (o chamado vem pelo link "Ver no mapa" do chamado)
  const [params, setParams] = useSearchParams();
  const ticket = params.get("chamado");
  const [olt, setOlt] = useState("");
  const [pon, setPon] = useState("");
  const [district, setDistrict] = useState("");
  const [editRelation, setEditRelation] = useState(false);
  const me = useQuery({ queryKey: ["me"], queryFn: () => api<{ role: string }>("/auth/me") });
  const isAdmin = me.data?.role === "admin";
  // viabilidade: ponto escolhido (clique ou endereço) e CTOs em destaque
  const [pick, setPick] = useState<PickPoint | null>(null);
  const [radius, setRadius] = useState(300);
  const [highlight, setHighlight] = useState<Set<string>>(() => new Set());
  const {
    data: raw,
    isPending,
    error,
  } = useQuery({
    queryKey: city ? ["map", "city", city.name] : ["map"],
    queryFn: () => (city ? fetchCityMap(city.name) : fetchMap()),
    refetchInterval: 20_000,
  });
  const filtered = useMemo(() => (raw ? filterMap(raw, { olt, pon, district, ticket }) : undefined), [raw, olt, pon, district, ticket]);
  // linha do tempo: janela, instante escolhido e o mapa naquele instante
  const [hours, setHours] = useState(24);
  const [t, setT] = useState(() => Date.now());
  const timeline = useQuery({
    queryKey: ["map", "timeline", hours],
    queryFn: () => api<TimelineData>(`/map/timeline?hours=${hours}`),
    enabled: timeOn,
    staleTime: 60_000,
  });
  const tlEnd = timeline.data ? Date.parse(timeline.data.end) : 0;
  useEffect(() => {
    if (tlEnd) setT(tlEnd);
  }, [tlEnd]);
  const spans = useMemo(() => spansByCustomer(timeline.data?.outages ?? [], tlEnd), [timeline.data, tlEnd]);
  const data = useMemo(
    () => (filtered && timeOn && timeline.data && t < tlEnd ? mapAt(filtered, spans, t) : filtered),
    [filtered, timeOn, timeline.data, t, tlEnd, spans],
  );
  const events = useMemo(() => {
    if (!timeline.data || !filtered) return [];
    const ids = new Set(filtered.customers.map((c) => c.id));
    return timelineEvents(
      timeline.data.outages.filter((o) => ids.has(o.customer_id)),
      filtered.customers,
    );
  }, [timeline.data, filtered]);
  const onT = useCallback((x: number) => setT(x), []);
  // ao filtrar, enquadra o que sobrou
  const filterKey = [olt, pon, district, ticket ?? ""].join("|");
  const fit = useMemo(() => {
    // a cidade inteira, sem os endereços soltos longe dela
    if (filterKey === "|||" && city) return { key: `cidade:${city.name}`, points: city.bounds };
    if (filterKey === "|||" || !filtered) return null;
    const points = [
      ...filtered.customers.filter((c) => c.lat !== null && c.lon !== null).map((c) => [c.lat!, c.lon!] as [number, number]),
      ...(filtered.ctos ?? []).map((x) => [x.lat, x.lon] as [number, number]),
    ];
    return { key: filterKey, points: trimmedCorners(points) };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filterKey, !!filtered]);
  // mapa de calor: camada e período das quedas
  const [heatLayer, setHeatLayer] = useState<HeatLayerName>("outages");
  const [days, setDays] = useState(7);
  // só o pedaço filtrado: o bairro escolhido, não a cidade inteira
  const heat = useHeat(heatOn, heatLayer, days, { city: city?.name, olt, pon, district });
  const overlay = useMemo(
    () =>
      heatOn && heat.data
        ? {
            points: heat.data.points,
            gradient: HEAT_GRADIENTS[heat.data.layer],
          }
        : null,
    [heatOn, heat.data],
  );

  const counts = useMemo(() => {
    const c = Object.fromEntries(STATES.map((s) => [s, 0])) as Record<CustomerState, number>;
    for (const x of data?.customers ?? []) c[x.state] += 1;
    return c;
  }, [data]);
  // sem serviço, agrupados pelo chamado (um rompimento = um grupo)
  const down = useMemo(() => {
    const groups = new Map<string, MapCustomer[]>();
    for (const c of data?.customers ?? []) {
      if (c.state !== "offline") continue;
      const key = c.ticket_id ?? `${c.olt_name} ${c.pon}`;
      groups.set(key, [...(groups.get(key) ?? []), c]);
    }
    return [...groups.entries()].sort((a, b) => b[1].length - a[1].length);
  }, [data]);
  const risky = (data?.customers ?? []).filter((c) => c.state === "trend" || c.state === "low");

  const toggle = (s: CustomerState) =>
    setVisible((v) => {
      const n = new Set(v);
      if (n.has(s)) n.delete(s);
      else n.add(s);
      return n;
    });
  // vindo da página da CTO ("Ver no mapa da rede"): destaca e aproxima a caixa
  const ctoParam = params.get("cto");
  useEffect(() => {
    const c = ctoParam ? raw?.ctos?.find((x) => x.id === ctoParam) : undefined;
    if (!c) return;
    setHighlight(new Set([c.id]));
    setFocus({ lat: c.lat, lon: c.lon, key: Date.now() });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ctoParam, !!raw]);
  const go = (c: MapCustomer) => c.lat !== null && c.lon !== null && setFocus({ lat: c.lat, lon: c.lon, key: Date.now() });
  const ctos = data?.ctos ?? [];
  const ctoCounts = { ok: 0, partial: 0, down: 0, empty: 0 };
  for (const t of ctos) ctoCounts[t.state] += 1;
  const freePorts = ctos.reduce((n, t) => n + t.free, 0);

  const pons = useMemo(
    () =>
      [
        ...new Set(
          (raw?.customers ?? [])
            .filter((c) => !olt || c.olt_id === olt)
            .map((c) => c.pon)
            .filter(Boolean) as string[],
        ),
      ].sort(),
    [raw, olt],
  );
  const districts = useMemo(
    () =>
      [
        ...new Set(
          (raw?.customers ?? [])
            .filter((c) => !olt || c.olt_id === olt)
            .map((c) => c.district)
            .filter(Boolean) as string[],
        ),
      ].sort((a, b) => a.localeCompare(b, "pt-BR")),
    [raw, olt],
  );
  const switchMode = (m: Mode) => {
    setMode((cur) => (cur === m ? "live" : m));
    setPick(null);
    setHighlight(new Set());
  };

  if (isPending) return <Loading rows={6} />;
  if (error || !data || !raw)
    return (
      <p role="alert" className="text-sm text-red-700">
        Erro ao carregar o mapa.
      </p>
    );

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-sm text-slate-500">
            {city ? (
              <button type="button" className="font-medium text-brand-600 hover:underline" onClick={() => onCity(null)}>
                ← Todas as cidades
              </button>
            ) : (
              "Monitoramento"
            )}
          </p>
          <h1 className="text-2xl font-bold tracking-tight">{city ? `Mapa da rede · ${city.name}` : "Mapa da rede"}</h1>
          <p className="text-sm text-slate-500">
            {data.customers.length} clientes no mapa · {data.olts.length} OLTs
            {ctos.length > 0 && ` · ${ctos.length} CTOs (${freePorts} portas livres)`} · atualiza sozinho
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-4">
          <button
            type="button"
            aria-pressed={timeOn}
            onClick={() => switchMode("time")}
            className={`rounded-lg border px-3 py-1.5 text-sm font-semibold ${
              timeOn ? "border-brand-600 bg-brand-600 text-white" : "border-slate-300 bg-surface text-slate-700 hover:bg-slate-50"
            }`}
          >
            {timeOn ? "Sair da linha do tempo" : "Linha do tempo"}
          </button>
          <button
            type="button"
            aria-pressed={heatOn}
            onClick={() => switchMode("heat")}
            className={`rounded-lg border px-3 py-1.5 text-sm font-semibold ${
              heatOn
                ? "border-orange-600 bg-orange-600 text-white"
                : "border-orange-500/40 bg-orange-50 text-orange-700 hover:bg-orange-100"
            }`}
          >
            {heatOn ? "Sair do mapa de calor" : "Mapa de calor"}
          </button>
          <button
            type="button"
            aria-pressed={viab}
            onClick={() => switchMode("viab")}
            className={`rounded-lg border px-3 py-1.5 text-sm font-semibold ${
              viab ? "border-brand-600 bg-brand-600 text-white" : "border-brand-500/40 bg-brand-50 text-brand-700 hover:bg-brand-100"
            }`}
          >
            {viab ? "Sair da viabilidade" : "Consultar viabilidade"}
          </button>
          <Link to="/ctos" className="text-sm font-medium text-brand-600 hover:underline">
            CTOs →
          </Link>
          <Link to="/clientes" className="text-sm font-medium text-brand-600 hover:underline">
            Clientes e importação →
          </Link>
        </div>
      </div>

      {raw.customers.length === 0 && (raw.ctos ?? []).length === 0 ? (
        <Card>
          <p className="px-4 py-10 text-center text-sm text-slate-500">
            {city ? `Nenhum cliente com localização em ${city.name} agora. ` : "Nenhum cliente com localização. "}
            Importe a base de clientes (CSV com latitude e longitude) em{" "}
            <Link to="/clientes" className="font-medium text-brand-600 hover:underline">
              Clientes
            </Link>
            .
          </p>
        </Card>
      ) : (
        <div className="grid gap-4 lg:grid-cols-[1fr_320px]">
          <div className="min-w-0 space-y-3">
            <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Filtros do mapa">
              {city && (
                <select
                  className={`${selectClass} font-medium`}
                  aria-label="Cidade"
                  value={city.name}
                  onChange={(e) => onCity(e.target.value || null)}
                >
                  <option value="">Todas as cidades</option>
                  {cities.map((c) => (
                    <option key={c.name} value={c.name}>
                      {c.name}
                    </option>
                  ))}
                </select>
              )}
              <select
                className={selectClass}
                aria-label="Filtrar por OLT"
                value={olt}
                onChange={(e) => {
                  setOlt(e.target.value);
                  setPon("");
                  setDistrict("");
                }}
              >
                <option value="">Todas as OLTs</option>
                {raw.olts.map((o) => (
                  <option key={o.id} value={o.id}>
                    {o.name}
                  </option>
                ))}
              </select>
              <select
                className={selectClass}
                aria-label="Filtrar por PON"
                value={pon}
                onChange={(e) => setPon(e.target.value)}
                disabled={!olt}
              >
                <option value="">{olt ? "Todas as PONs" : "PON (escolha a OLT)"}</option>
                {pons.map((p) => (
                  <option key={p} value={p}>
                    PON {p}
                  </option>
                ))}
              </select>
              <select
                className={selectClass}
                aria-label="Filtrar por bairro"
                value={district}
                onChange={(e) => setDistrict(e.target.value)}
              >
                <option value="">Todos os bairros</option>
                {districtOptions(districts, raw.districtGroups, !!olt).map(({ group, items }) =>
                  group === null ? (
                    items.map((d) => (
                      <option key={d} value={d}>
                        {d}
                      </option>
                    ))
                  ) : (
                    <optgroup key={group} label={group}>
                      {items.map((d) => (
                        <option key={`${group}|${d}`} value={d}>
                          {d}
                        </option>
                      ))}
                    </optgroup>
                  ),
                )}
              </select>
              {city && isAdmin && (
                <button
                  type="button"
                  className="text-sm font-medium text-brand-600 hover:underline"
                  onClick={() => setEditRelation((v) => !v)}
                  aria-expanded={editRelation}
                >
                  Bairros por OLT
                </button>
              )}
              {ticket && (
                <span className="inline-flex items-center gap-2 rounded-full bg-red-50 px-3 py-1 text-sm text-red-800">
                  Clientes do{" "}
                  <Link to={`/alarms/${ticket}`} className="font-medium underline">
                    chamado
                  </Link>
                  <button
                    type="button"
                    aria-label="Tirar o filtro do chamado"
                    className="font-bold"
                    onClick={() => {
                      params.delete("chamado");
                      setParams(params);
                    }}
                  >
                    ×
                  </button>
                </span>
              )}
              {(olt || pon || district) && (
                <button
                  type="button"
                  className="text-sm font-medium text-brand-600 hover:underline"
                  onClick={() => {
                    setOlt("");
                    setPon("");
                    setDistrict("");
                  }}
                >
                  Limpar filtros
                </button>
              )}
              {filtered !== raw && (
                <span className="text-xs text-slate-500">
                  mostrando {data.customers.length} de {raw.customers.length} clientes
                </span>
              )}
            </div>
            {editRelation && city && <DistrictRelationEditor city={city.name} onClose={() => setEditRelation(false)} />}
            {ticket && data.customers.length === 0 && (
              <p className="rounded-md bg-slate-50 px-3 py-2 text-sm text-slate-600">
                Nenhum cliente sem serviço neste chamado agora (ele pode já ter sido resolvido).
              </p>
            )}
            {timeOn && (
              <TimelineBar
                data={timeline.data}
                events={events}
                t={t}
                onT={onT}
                hours={hours}
                onHours={setHours}
                down={data.customers.filter((c) => c.state === "offline").length}
              />
            )}
            <NetworkMap
              fit={fit}
              data={data}
              visible={visible}
              focus={focus}
              onNavigate={navigate}
              className="h-[calc(100vh-260px)] min-h-[440px]"
              showCtos={showCtos || viab}
              highlight={highlight}
              pick={viab ? pick : null}
              onPick={
                viab
                  ? (lat, lon) =>
                      setPick({ lat, lon, radius_m: radius })
                  : undefined
              }
              heat={overlay}
            />
          </div>

          <div className="space-y-4">
            {timeOn && <TimelineEvents events={events} hours={hours} onPick={(x) => setT(Math.min(x, tlEnd))} />}
            {heatOn && (
              <HeatPanel
                layer={heatLayer}
                days={days}
                onLayer={setHeatLayer}
                onDays={setDays}
                data={heat.data}
                loading={heat.isPending}
                onFocus={(lat, lon) => setFocus({ lat, lon, key: Date.now() })}
              />
            )}
            {viab && (
              <ViabilityPanel
                pick={pick}
                radius={radius}
                onPick={(p) => {
                  setPick(p);
                  setFocus({ lat: p.lat, lon: p.lon, key: Date.now() });
                }}
                onRadius={(r) => {
                  setRadius(r);
                  setPick((p) => p && { ...p, radius_m: r });
                }}
                onHighlight={setHighlight}
                onFocus={(lat, lon) => setFocus({ lat, lon, key: Date.now() })}
              />
            )}
            <Card title="Legenda">
              <ul className="space-y-1 p-3 text-sm">
                {STATES.map((s) => (
                  <li key={s}>
                    <label className="flex cursor-pointer items-center gap-2 rounded px-1 py-0.5 hover:bg-slate-50">
                      <input type="checkbox" checked={visible.has(s)} onChange={() => toggle(s)} />
                      <span className="size-3 rounded-full ring-2 ring-white" style={{ background: STATE_COLOR[s] }} aria-hidden />
                      <span className="flex-1">{STATE_LABEL[s]}</span>
                      <span className="tabular-nums text-slate-500">{counts[s]}</span>
                    </label>
                  </li>
                ))}
                <li className="flex items-center gap-2 px-1 pt-1 text-slate-500">
                  <span className="ml-5 size-3 rounded-sm bg-brand-600" aria-hidden /> OLT
                </li>
                {ctos.length > 0 && (
                  <li className="border-t border-slate-100 pt-1">
                    <label className="flex cursor-pointer items-center gap-2 rounded px-1 py-0.5 hover:bg-slate-50">
                      <input type="checkbox" checked={showCtos} onChange={() => setShowCtos((v) => !v)} />
                      <span className="size-2.5 rotate-45 rounded-[2px] bg-slate-500" aria-hidden />
                      <span className="flex-1">CTOs</span>
                      <span className="tabular-nums text-slate-500">{ctos.length}</span>
                    </label>
                    <ul className="ml-6 space-y-0.5 text-xs text-slate-500">
                      {(Object.keys(CTO_LABEL) as (keyof typeof CTO_LABEL)[])
                        .filter((s) => ctoCounts[s] > 0)
                        .map((s) => (
                          <li key={s} className="flex items-center gap-2">
                            <span className="size-2 rotate-45 rounded-[1px]" style={{ background: CTO_COLOR[s] }} aria-hidden />
                            <span className="flex-1">{CTO_LABEL[s]}</span>
                            <span className="tabular-nums">{ctoCounts[s]}</span>
                          </li>
                        ))}
                    </ul>
                    {ctos.length > 300 && (
                      <p className="ml-6 mt-1 text-xs text-slate-500">De longe, só as com problema; as outras aparecem ao aproximar.</p>
                    )}
                  </li>
                )}
              </ul>
            </Card>

            <Card title={`Sem serviço (${counts.offline})`}>
              {down.length === 0 ? (
                <p className="px-4 py-4 text-sm text-slate-500">Todos os clientes com serviço.</p>
              ) : (
                <div className="max-h-80 divide-y divide-slate-100 overflow-y-auto">
                  {down.map(([key, list]) => (
                    <div key={key} className="px-3 py-2">
                      <p className="flex items-center justify-between gap-2 text-xs font-medium text-slate-500">
                        <span>
                          {list[0].olt_name} · PON {list[0].pon} · {list.length} {list.length === 1 ? "cliente" : "clientes"}
                        </span>
                        {list[0].ticket_id && (
                          <Link to={`/alarms/${list[0].ticket_id}`} className="text-brand-600 hover:underline">
                            chamado
                          </Link>
                        )}
                      </p>
                      <ul className="mt-1 space-y-0.5 text-sm">
                        {list.map((c) => (
                          <li key={c.id}>
                            <button className="w-full text-left hover:underline" onClick={() => go(c)}>
                              {c.name}
                              {c.phone && <span className="text-xs text-slate-500"> · {c.phone}</span>}
                            </button>
                          </li>
                        ))}
                      </ul>
                    </div>
                  ))}
                </div>
              )}
            </Card>

            {risky.length > 0 && (
              <Card title={`Sinal em atenção (${risky.length})`}>
                <ul className="max-h-48 divide-y divide-slate-100 overflow-y-auto text-sm">
                  {risky.map((c) => (
                    <li key={c.id} className="px-3 py-1.5">
                      <button className="flex w-full items-center gap-2 text-left hover:underline" onClick={() => go(c)}>
                        <span className="size-2 shrink-0 rounded-full" style={{ background: STATE_COLOR[c.state] }} aria-hidden />
                        <span className="flex-1 truncate">{c.name}</span>
                        <span className="text-xs text-slate-500">{STATE_LABEL[c.state]}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              </Card>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

const fmt = (n: number) => n.toLocaleString("pt-BR");
const plain = (s: string) => s.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();

/** Relação de bairros da cidade, colada da planilha: o grupo (a OLT) e o primeiro bairro na mesma linha,
 * os outros bairros do grupo nas linhas de baixo, recuados. */
function DistrictRelationEditor({ city, onClose }: { city: string; onClose: () => void }) {
  const qc = useQueryClient();
  const list = useQuery({ queryKey: ["map", "districts"], queryFn: () => api<DistrictRelation[]>("/map/districts") });
  const current = list.data?.find((r) => plain(r.city) === plain(city));
  const [text, setText] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: (body: { city: string; text: string }) =>
      api<DistrictRelation>("/map/districts", { method: "PUT", body }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["map"] });
      onClose();
    },
  });
  const value = text ?? current?.text ?? "";
  return (
    <Card title={`Bairros por OLT · ${city}`}>
      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate({ city, text: value });
        }}
      >
        <p className="text-sm text-slate-600">
          Cole a relação da planilha: o nome da OLT e o primeiro bairro na mesma linha, os outros bairros dela nas
          linhas de baixo, recuados. A lista de bairros do mapa passa a ter só esses bairros, agrupados por OLT (os
          clientes de outros bairros continuam no mapa); grafias diferentes no cadastro ("Jd.", sem acento, nome
          cortado) caem no bairro certo. Sem relação, os bairros saem do
          cadastro, conferidos pela localização dos clientes.
        </p>
        {list.isPending ? (
          <Loading rows={2} />
        ) : (
          <textarea
            className={`${inputClass} h-56 font-mono text-xs`}
            aria-label="Relação de bairros por OLT"
            value={value}
            onChange={(e) => setText(e.target.value)}
            placeholder={"CENTRO 2\tPALMITAL\n\tJARDIM CRISTO REI\nROSALIA\tROSALIA"}
          />
        )}
        {current && (
          <p className="text-xs text-slate-500">
            Gravada: {current.groups} {current.groups === 1 ? "grupo" : "grupos"}, {current.districts} bairros. Apague o texto
            e salve para tirar a relação.
          </p>
        )}
        {save.error && (
          <p role="alert" className="text-sm text-red-700">
            {save.error instanceof Error ? save.error.message : "Não foi possível salvar."}
          </p>
        )}
        <div className="flex gap-2">
          <Button type="submit" disabled={save.isPending}>
            {save.isPending ? "Salvando…" : "Salvar relação"}
          </Button>
          <Button type="button" variant="secondary" onClick={onClose}>
            Cancelar
          </Button>
        </div>
      </form>
    </Card>
  );
}

/** Entrada do mapa: as cidades da rede, com o que está fora do ar em cada uma. */
function CitiesOverview({ data, onCity }: { data: MapCities; onCity: (name: string) => void }) {
  const [q, setQ] = useState("");
  const cities = data.cities;
  const offline = cities.reduce((n, c) => n + c.offline, 0);
  const shown = cities.filter((c) => !q || plain(c.name).includes(plain(q)));
  return (
    <div className="space-y-6">
      <div>
        <p className="text-sm text-slate-500">Monitoramento</p>
        <h1 className="text-2xl font-bold tracking-tight">Mapa da rede</h1>
        <p className="text-sm text-slate-500">
          {cities.length} cidades · {fmt(data.customers)} clientes no mapa
          {offline > 0 && ` · ${fmt(offline)} sem serviço`} · escolha uma cidade para abrir a rede dela
        </p>
      </div>
      <div className="grid gap-4 lg:grid-cols-[1fr_320px]">
        <CitiesMap cities={cities} onPick={onCity} className="h-[calc(100vh-220px)] min-h-[440px]" />
        <Card title="Cidades">
          <div className="p-3 pb-1">
            <input
              type="search"
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder="Buscar cidade"
              aria-label="Buscar cidade"
              className="w-full rounded-lg border border-slate-300 bg-surface px-2 py-1.5 text-sm"
            />
          </div>
          <ul className="max-h-[calc(100vh-320px)] divide-y divide-slate-100 overflow-y-auto">
            {shown.map((c) => (
              <li key={c.name}>
                <button type="button" onClick={() => onCity(c.name)} className="w-full px-3 py-2 text-left hover:bg-slate-50">
                  <span className="flex items-center justify-between gap-2">
                    <span className="font-medium">{c.name}</span>
                    {c.offline > 0 && (
                      <span className="rounded-full bg-red-50 px-2 py-0.5 text-xs font-semibold text-red-700">
                        {fmt(c.offline)} sem serviço
                      </span>
                    )}
                  </span>
                  <span className="block text-xs text-slate-500">
                    {fmt(c.customers)} clientes · {fmt(c.ctos)} CTOs
                    {c.low + c.trend > 0 && ` · ${fmt(c.low + c.trend)} com sinal em atenção`}
                    {c.tickets > 0 && ` · ${c.tickets} ${c.tickets === 1 ? "chamado" : "chamados"}`}
                  </span>
                </button>
              </li>
            ))}
            {shown.length === 0 && <li className="px-3 py-4 text-sm text-slate-500">Nenhuma cidade com esse nome.</li>}
          </ul>
        </Card>
      </div>
    </div>
  );
}

/**
 * Mapa da rede. Com várias cidades, abre pela lista delas e carrega só a escolhida
 * (?cidade=); vindo de um chamado ou de uma CTO, descobre a cidade sozinho.
 */
export function MapPage() {
  const [params, setParams] = useSearchParams();
  const name = params.get("cidade");
  const ticket = params.get("chamado");
  const cto = params.get("cto");
  const cities = useQuery({
    queryKey: ["map", "cities"],
    queryFn: () => api<MapCities>("/map/cities"),
    refetchInterval: 30_000,
  });
  const list = cities.data?.cities ?? [];
  const multi = list.length > 1;
  const locate = useQuery({
    queryKey: ["map", "locate", ticket, cto],
    queryFn: () => {
      const q = new URLSearchParams();
      if (ticket) q.set("ticket", ticket);
      if (cto) q.set("cto", cto);
      return api<{ city: string | null }>(`/map/locate?${q}`);
    },
    enabled: multi && !name && !!(ticket || cto),
  });
  const found = locate.data?.city;
  useEffect(() => {
    if (!found || name) return;
    params.set("cidade", found);
    setParams(params, { replace: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [found, name]);
  const onCity = (c: string | null) => {
    const next = new URLSearchParams();
    if (c) next.set("cidade", c);
    setParams(next);
  };

  if (cities.isPending || (multi && !name && (ticket || cto) && locate.isPending)) return <Loading rows={6} />;
  if (cities.error)
    return (
      <p role="alert" className="text-sm text-red-700">
        Erro ao carregar o mapa.
      </p>
    );
  if (!multi) return <NetworkView city={null} cities={[]} onCity={onCity} />;
  const city = name ? list.find((c) => plain(c.name) === plain(name)) : undefined;
  if (!city) return <CitiesOverview data={cities.data} onCity={onCity} />;
  return <NetworkView key={city.name} city={city} cities={list} onCity={onCity} />;
}
