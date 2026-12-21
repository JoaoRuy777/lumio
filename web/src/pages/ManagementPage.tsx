import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { Link, useParams } from "react-router";
import { Crumbs } from "../components/Crumbs";
import { api, ApiError, downloadFile, query, type DataIssue, type IssueKind, type MgmtNetworkRow, type MgmtSummary } from "../api";
import { Button, Card, EmptyState, inputClass, Loading, Pager, td, th } from "../components/ui";
import { DailyColumns, Meter, SegmentedBar } from "../components/mgmtCharts";

/*
 * Gestão: a tela da diretoria. Quatro perguntas, nesta ordem:
 * a rede está boa? (Rede) · tem espaço para crescer? (Base e capacidade) ·
 * o que vai dar problema? (Prevenção) · o cadastro está certo? (Cadastro).
 */

type Preset = "month" | "prev" | "7" | "30" | "custom";

const nf = (v: number | null | undefined) => (v === null || v === undefined ? "—" : v.toLocaleString("pt-BR"));
const pctf = (v: number | null | undefined, digits = 1) =>
  v === null || v === undefined ? "—" : `${v.toLocaleString("pt-BR", { minimumFractionDigits: digits, maximumFractionDigits: digits })} %`;
const hours = (min: number) =>
  min < 60 ? `${Math.round(min)} min` : `${(min / 60).toLocaleString("pt-BR", { maximumFractionDigits: min < 600 ? 1 : 0 })} h`;
const dateBR = (iso: string) => new Date(iso).toLocaleDateString("pt-BR");
const dateTimeBR = (iso: string) => new Date(iso).toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" });

/** Meta de disponibilidade (as mesmas faixas dos Relatórios). */
const availTone = (v: number | null): "brand" | "warn" | "bad" => (v === null || v >= 99.5 ? "brand" : v >= 98 ? "warn" : "bad");

function isoDay(d: Date) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

/** Período escolhido -> {from, to} com fuso. Mês = do dia 1 à meia-noite (do navegador). */
export function managementPeriod(preset: Preset, start: string, end: string, now = new Date()): { from: string; to: string } | null {
  if (preset === "month") return { from: new Date(now.getFullYear(), now.getMonth(), 1).toISOString(), to: now.toISOString() };
  if (preset === "prev")
    return {
      from: new Date(now.getFullYear(), now.getMonth() - 1, 1).toISOString(),
      to: new Date(now.getFullYear(), now.getMonth(), 1).toISOString(),
    };
  if (preset !== "custom") return { from: new Date(now.getTime() - Number(preset) * 86_400_000).toISOString(), to: now.toISOString() };
  if (!start || !end) return null;
  const from = new Date(`${start}T00:00:00`);
  const to = new Date(`${end}T00:00:00`);
  to.setDate(to.getDate() + 1);
  return from < to ? { from: from.toISOString(), to: to.toISOString() } : null;
}

const SECTIONS = [
  ["rede", "Rede"],
  ["capacidade", "Base e capacidade"],
  ["prevencao", "Prevenção"],
  ["cadastro", "Cadastro"],
] as const;

export function ManagementPage() {
  const today = new Date();
  const [preset, setPreset] = useState<Preset>("month");
  const [start, setStart] = useState(isoDay(new Date(today.getFullYear(), today.getMonth(), 1)));
  const [end, setEnd] = useState(isoDay(today));
  const [anchor, setAnchor] = useState(() => new Date());
  const [error, setError] = useState<string | null>(null);
  const [downloading, setDownloading] = useState<"pdf" | "xlsx" | null>(null);
  const params = managementPeriod(preset, start, end, anchor);

  const summary = useQuery({
    queryKey: ["management", params],
    queryFn: () => api<MgmtSummary>(`/management/summary${query(params ?? {})}`),
    enabled: params !== null,
    placeholderData: keepPreviousData,
    staleTime: 60_000,
  });
  const s = summary.data;

  async function download(format: "pdf" | "xlsx") {
    if (!params) return;
    setError(null);
    setDownloading(format);
    try {
      await downloadFile(`/management/summary${query({ ...params, format })}`);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "não foi possível baixar");
    } finally {
      setDownloading(null);
    }
  }

  const presets: [Preset, string][] = [
    ["month", "Este mês"],
    ["prev", "Mês passado"],
    ["7", "7 dias"],
    ["30", "30 dias"],
    ["custom", "Escolher datas"],
  ];
  const lateStart = s?.monitoring_since && new Date(s.monitoring_since) > new Date(s.period.from);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <p className="text-sm text-slate-500">Gestão</p>
          <h1 className="text-2xl font-bold tracking-tight">Indicadores da operação</h1>
        </div>
        <span className="flex flex-wrap gap-2">
          <Button variant="secondary" onClick={() => download("xlsx")} disabled={!params || downloading !== null}>
            {downloading === "xlsx" ? "Gerando Excel..." : "Baixar Excel"}
          </Button>
          <Button onClick={() => download("pdf")} disabled={!params || downloading !== null}>
            {downloading === "pdf" ? "Gerando PDF..." : "Baixar relatório (PDF)"}
          </Button>
        </span>
      </div>

      <div className="flex flex-wrap items-end gap-4">
        <div role="group" aria-label="Período" className="inline-flex flex-wrap rounded-lg border border-slate-200 bg-surface p-0.5">
          {presets.map(([key, label]) => (
            <button
              key={key}
              aria-pressed={preset === key}
              className={`rounded-md px-3 py-1.5 text-sm font-medium ${preset === key ? "bg-brand-600 text-white" : "text-slate-600"}`}
              onClick={() => {
                setPreset(key);
                setAnchor(new Date());
              }}
            >
              {label}
            </button>
          ))}
        </div>
        {preset === "custom" && (
          <>
            <label className="text-sm">
              <span className="mb-1 block text-slate-600">De</span>
              <input type="date" className={inputClass} value={start} max={end} onChange={(e) => setStart(e.target.value)} />
            </label>
            <label className="text-sm">
              <span className="mb-1 block text-slate-600">Até</span>
              <input type="date" className={inputClass} value={end} min={start} onChange={(e) => setEnd(e.target.value)} />
            </label>
          </>
        )}
        <nav aria-label="Seções" className="ml-auto hidden gap-3 text-sm lg:flex">
          {SECTIONS.map(([id, label]) => (
            <a key={id} href={`#${id}`} className="text-slate-500 hover:text-brand-600">
              {label}
            </a>
          ))}
        </nav>
      </div>

      {error && (
        <p role="alert" className="rounded-md bg-red-50 px-3 py-2 text-sm text-red-700">
          {error}
        </p>
      )}
      {params === null && <p className="text-sm text-amber-800">Escolha um período válido.</p>}
      {summary.isError && (
        <p role="alert" className="rounded-md bg-red-50 px-3 py-2 text-sm text-red-700">
          Não foi possível carregar os indicadores.
        </p>
      )}
      {lateStart && (
        <p className="rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-600">
          O monitoramento começou em {dateTimeBR(s.monitoring_since!)}: antes disso não há dados de quedas e sinal. Os números
          deste período contam a partir daí.
        </p>
      )}

      {!s ? (
        <Loading rows={6} />
      ) : (
        <div className={`space-y-8 transition-opacity ${summary.isFetching ? "opacity-60" : ""}`}>
          <Headline s={s} />
          <NetworkSection s={s} />
          <CapacitySection s={s} />
          <PreventionSection s={s} />
          <DataSection s={s} />
          <p className="text-xs text-slate-500">
            Como contamos: queda é a ONU do cliente offline, sem contar reinício pedido na Lumio, manutenção programada nem ONU
            que já estava offline quando o monitoramento começou (essas aparecem em Cadastro). Disponibilidade = 1 − tempo sem
            serviço ÷ (clientes monitorados × período). Cidades com menos de 20 clientes entram em "Outras cidades".
          </p>
        </div>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ peças

function Tile({ label, value, detail, tone = "neutral", to }: { label: string; value: ReactNode; detail?: ReactNode; tone?: "neutral" | "good" | "warn" | "bad"; to?: string }) {
  const body = (
    <>
      <h3 className="text-sm text-slate-500">{label}</h3>
      <p
        className={`mt-1 text-3xl font-semibold tracking-tight tabular-nums ${{ neutral: "text-slate-900", good: "text-slate-900", warn: "text-amber-700", bad: "text-red-700" }[tone]}`}
      >
        {value}
      </p>
      {detail && <p className="mt-1 text-sm text-slate-500">{detail}</p>}
    </>
  );
  const cls = "block rounded-xl border border-slate-200 bg-surface p-4";
  if (to?.startsWith("#"))
    return (
      <a href={to} className={`${cls} hover:border-brand-500`}>
        {body}
      </a>
    );
  return to ? (
    <Link to={to} className={`${cls} hover:border-brand-500`}>
      {body}
    </Link>
  ) : (
    <section className={cls} aria-label={label}>
      {body}
    </section>
  );
}

function SectionTitle({ id, title, question }: { id: string; title: string; question: string }) {
  return (
    <div id={id} className="scroll-mt-20 border-b border-slate-200 pb-2">
      <h2 className="text-lg font-semibold tracking-tight">{title}</h2>
      <p className="text-sm text-slate-500">{question}</p>
    </div>
  );
}

function Empty({ children }: { children: ReactNode }) {
  return <p className="px-4 py-6 text-sm text-slate-500">{children}</p>;
}

// ------------------------------------------------------------------ resumo

function Headline({ s }: { s: MgmtSummary }) {
  const t = s.network.total;
  const fc = s.network.fiber_cuts;
  return (
    <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
      <Tile label="Clientes na base" value={nf(s.capacity.customers)} detail={t ? `${nf(t.online)} online agora` : undefined} />
      <Tile
        label="Disponibilidade"
        value={pctf(t?.availability_pct ?? null, 2)}
        tone={t?.availability_pct == null ? "neutral" : availTone(t.availability_pct) === "brand" ? "good" : availTone(t.availability_pct) === "warn" ? "warn" : "bad"}
        detail="dos clientes monitorados (meta 99,5 %)"
      />
      <Tile
        label="Clientes afetados"
        value={nf(t?.affected)}
        detail={t?.affected_pct != null ? `${pctf(t.affected_pct)} da base · ${nf(t.outages)} quedas` : undefined}
      />
      <Tile
        label="Rompimentos de fibra"
        value={nf(fc.count)}
        tone={fc.open ? "bad" : "neutral"}
        detail={fc.open ? `${fc.open} ainda aberto${fc.open > 1 ? "s" : ""}` : fc.mttr_min != null ? `resolvidos em ${hours(fc.mttr_min)} (média)` : "no período"}
      />
      <Tile
        label="Cadastro completo"
        value={pctf(s.data.complete_pct)}
        tone={(s.data.complete_pct ?? 100) < 90 ? "warn" : "neutral"}
        detail={`${nf(s.data.customers - s.data.complete)} clientes com pendência`}
        to="#cadastro"
      />
    </div>
  );
}

// ------------------------------------------------------------------ rede

function NetworkSection({ s }: { s: MgmtSummary }) {
  const n = s.network;
  const cities = n.by_city;
  const avails = cities.map((c) => c.availability_pct).filter((v): v is number => v !== null);
  const scaleMin = Math.max(0, Math.min(99, Math.floor(Math.min(100, ...avails)) - 1));
  return (
    <section className="space-y-4" aria-labelledby="rede">
      <SectionTitle id="rede" title="Rede" question="Os clientes estão sendo bem atendidos?" />
      <div className="grid gap-4 lg:grid-cols-3">
        <Card title="Clientes afetados por dia" className="lg:col-span-2">
          <div className="p-4 pt-6">
            {n.daily.length > 1 ? (
              <DailyColumns
                label="Clientes afetados por dia"
                unit={["cliente afetado", "clientes afetados"]}
                points={n.daily.map((d) => ({
                  day: d.day,
                  value: d.affected,
                  detail: `${nf(d.outages)} quedas${d.fiber_cuts ? ` · ${d.fiber_cuts} rompimento${d.fiber_cuts > 1 ? "s" : ""}` : ""}`,
                }))}
              />
            ) : (
              <p className="text-sm text-slate-500">
                {n.daily.length === 1
                  ? `${nf(n.daily[0].affected)} clientes afetados no dia. O gráfico aparece com dois dias ou mais.`
                  : "Sem dados no período."}
              </p>
            )}
          </div>
        </Card>
        <Card title="CTOs com mais clientes afetados">
          {n.worst_ctos.length ? (
            <ol className="divide-y divide-slate-100 text-sm">
              {n.worst_ctos.slice(0, 6).map((c) => (
                <li key={c.id} className="flex items-center justify-between gap-3 px-4 py-2.5">
                  <span className="min-w-0">
                    <Link to={`/ctos/${c.id}`} className="font-medium text-brand-600 hover:underline">
                      {c.name}
                    </Link>
                    <span className="block truncate text-xs text-slate-500">{c.city ?? "sem cidade"}</span>
                  </span>
                  <span className="shrink-0 text-right tabular-nums">
                    {nf(c.affected)} de {nf(c.customers)}
                    <span className="block text-xs text-slate-500">{hours(c.down_min)} sem serviço</span>
                  </span>
                </li>
              ))}
            </ol>
          ) : (
            <Empty>Nenhuma queda em cliente ligado a CTO no período.</Empty>
          )}
        </Card>
      </div>

      <Card title="Por cidade">
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="border-b border-slate-200 bg-slate-50">
              <tr>
                <th className={th}>Cidade</th>
                <th className={`${th} text-right`}>Clientes</th>
                <th className={`${th} text-right`}>Online agora</th>
                <th className={`${th} w-1/4`}>Disponibilidade</th>
                <th className={`${th} text-right`}>Afetados</th>
                <th className={`${th} text-right`}>Sem serviço</th>
                <th className={`${th} text-right`} title={`clientes com ${s.prevention.recurrent_min} quedas ou mais`}>
                  Quedas repetidas
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 tabular-nums">
              {cities.map((c) => (
                <CityRow key={c.city} c={c} min={scaleMin} />
              ))}
            </tbody>
            {n.total && (
              <tfoot className="border-t border-slate-300 font-semibold">
                <CityRow c={{ ...n.total, city: "Total" }} min={scaleMin} />
              </tfoot>
            )}
          </table>
        </div>
      </Card>
    </section>
  );
}

function CityRow({ c, min }: { c: MgmtNetworkRow; min: number }) {
  const tone = availTone(c.availability_pct);
  return (
    <tr className={c.other ? "text-slate-500" : undefined}>
      <td className={`${td} font-medium`}>{c.city}</td>
      <td className={`${td} text-right`}>{nf(c.customers)}</td>
      <td className={`${td} text-right`}>
        {nf(c.online)}
        {c.offline > 0 && <span className="block text-xs font-normal text-slate-500">{nf(c.offline)} offline</span>}
      </td>
      <td className={td}>
        <span className="flex items-center gap-3">
          <Meter value={c.availability_pct} min={min} max={100} tone={tone} />
          <span className={`w-20 shrink-0 text-right ${tone === "bad" ? "text-red-700" : tone === "warn" ? "text-amber-700" : ""}`}>
            {pctf(c.availability_pct, 2)}
          </span>
        </span>
      </td>
      <td className={`${td} text-right`}>
        {nf(c.affected)}
        {c.affected_pct != null && <span className="block text-xs font-normal text-slate-500">{pctf(c.affected_pct)}</span>}
      </td>
      <td className={`${td} text-right`}>{hours(c.down_min)}</td>
      <td className={`${td} text-right`}>{nf(c.recurrent)}</td>
    </tr>
  );
}

// ------------------------------------------------------------------ base e capacidade

// ocupação: escala de uma cor (mais cheio = mais escuro); acima da capacidade é erro (vermelho)
const OCC = { empty: "#cbd5e1", ok: "#5eead4", high: "#14b8a6", full: "#0f766e", over: "#dc2626" };

function CapacitySection({ s }: { s: MgmtSummary }) {
  const c = s.capacity;
  const ct = c.ctos;
  const g = c.growth;
  const delta = g.start != null && g.end != null ? g.end - g.start : null;
  return (
    <section className="space-y-4" aria-labelledby="capacidade">
      <SectionTitle id="capacidade" title="Base e capacidade" question="Temos espaço para crescer, e onde?" />
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Tile
          label="Evolução da base"
          value={delta === null ? "—" : `${delta >= 0 ? "+" : "−"}${nf(Math.abs(delta))}`}
          detail={
            g.end != null
              ? `${nf(g.created)} entradas e ${nf(g.removed)} saídas (ERP)`
              : g.since
                ? `registrada desde ${dateBR(g.since)}`
                : "começa a contar na próxima sincronização do ERP"
          }
        />
        <Tile label="Portas livres nas CTOs" value={nf(ct.free)} detail={`de ${nf(ct.ports)} portas em ${nf(ct.total)} CTOs`} />
        <Tile
          label="CTOs lotadas"
          value={nf(ct.buckets.full + ct.buckets.over)}
          tone={ct.buckets.over ? "warn" : "neutral"}
          detail={ct.buckets.over ? `${nf(ct.buckets.over)} com mais clientes que portas` : `${nf(ct.buckets.high)} acima de ${ct.high_pct} %`}
          to="/ctos"
        />
        <Tile
          label="PONs perto do limite"
          value={nf(c.pons.buckets.near)}
          tone={c.pons.buckets.near ? "warn" : "neutral"}
          detail={`${c.pons.near_limit} ONUs ou mais (limite ${c.pons.limit})`}
        />
      </div>

      <div className="grid gap-4 lg:grid-cols-3">
        <Card title="Ocupação das CTOs" className="lg:col-span-2">
          <div className="space-y-5 p-4">
            <SegmentedBar
              label="CTOs por ocupação"
              parts={[
                { key: "empty", label: "Sem clientes", value: ct.buckets.empty, color: OCC.empty },
                { key: "ok", label: `Até ${ct.high_pct} %`, value: ct.buckets.ok, color: OCC.ok },
                { key: "high", label: `${ct.high_pct} a 99 %`, value: ct.buckets.high, color: OCC.high },
                { key: "full", label: "Lotadas", value: ct.buckets.full, color: OCC.full },
                { key: "over", label: "Acima da capacidade", value: ct.buckets.over, color: OCC.over },
              ]}
            />
          </div>
          <div className="max-h-96 overflow-auto border-t border-slate-200">
            <table className="w-full text-sm">
              <thead className="sticky top-0 border-b border-slate-200 bg-slate-50">
                <tr>
                  <th className={th}>Cidade</th>
                  <th className={`${th} text-right`}>CTOs</th>
                  <th className={`${th} w-1/3`}>Ocupação</th>
                  <th className={`${th} text-right`}>Portas livres</th>
                  <th className={`${th} text-right`}>Lotadas</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 tabular-nums">
                {ct.by_city.map((x) => (
                  <tr key={x.city} className={x.other ? "text-slate-500" : undefined}>
                    <td className={`${td} font-medium`}>{x.city}</td>
                    <td className={`${td} text-right`}>{nf(x.ctos)}</td>
                    <td className={td}>
                      <span className="flex items-center gap-3">
                        <Meter value={x.occupancy_pct} />
                        <span className="w-14 shrink-0 text-right">{pctf(x.occupancy_pct, 0)}</span>
                      </span>
                    </td>
                    <td className={`${td} text-right`}>{nf(x.free)}</td>
                    <td className={`${td} text-right`}>{nf(x.full)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
        <Card title="PONs mais cheias">
          {c.pons.fullest.length ? (
            <ol className="divide-y divide-slate-100 text-sm">
              {c.pons.fullest.map((p) => (
                <li key={p.id} className="grid grid-cols-[1fr_5rem_3rem] items-center gap-3 px-4 py-2.5">
                  <Link to={`/pons/${p.id}`} className="truncate text-brand-600 hover:underline">
                    {p.olt} · {p.pon}
                  </Link>
                  <Meter value={p.onus} max={c.pons.limit} tone={p.onus >= c.pons.limit ? "bad" : "warn"} />
                  <span className="text-right tabular-nums">{p.onus}</span>
                </li>
              ))}
            </ol>
          ) : (
            <Empty>
              Nenhuma PON com {c.pons.near_limit} ONUs ou mais. {nf(c.pons.buckets.mid)} PONs entre 64 e {c.pons.near_limit - 1} ONUs.
            </Empty>
          )}
        </Card>
      </div>
    </section>
  );
}

// ------------------------------------------------------------------ prevenção

function PreventionSection({ s }: { s: MgmtSummary }) {
  const p = s.prevention;
  const rows = p.by_city.filter((c) => c.online > 0);
  return (
    <section className="space-y-4" aria-labelledby="prevencao">
      <SectionTitle id="prevencao" title="Prevenção" question="O que vai virar reclamação se ninguém agir?" />
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Tile
          label="Sinal baixo"
          value={nf(p.rx_low)}
          tone={p.rx_low ? "warn" : "neutral"}
          detail={`abaixo de ${p.rx_low_dbm} dBm · mais ${nf(p.rx_warn)} perto do limite`}
          to="/clientes"
        />
        <Tile label="Sinal piorando" value={nf(p.trend)} detail={`vão passar do limite em até ${p.trend_days} dias`} to="/sinal-piorando" />
        <Tile
          label="Quedas repetidas"
          value={nf(p.recurrent)}
          tone={p.recurrent ? "warn" : "neutral"}
          detail={`clientes com ${p.recurrent_min} quedas ou mais no período`}
        />
        <Tile
          label="Instabilidade agora"
          value={nf(p.onus_flapping_open + p.pons_unstable_open)}
          detail={`${nf(p.onus_flapping_open)} ONUs e ${nf(p.pons_unstable_open)} PONs instáveis`}
          to="/alarms"
        />
      </div>
      <div className="grid gap-4 lg:grid-cols-3">
        <Card title="Sinal por cidade" className="lg:col-span-2">
          <div className="max-h-96 overflow-auto">
            <table className="w-full text-sm">
              <thead className="sticky top-0 border-b border-slate-200 bg-slate-50">
                <tr>
                  <th className={th}>Cidade</th>
                  <th className={`${th} text-right`}>Online</th>
                  <th className={`${th} text-right`}>Sinal baixo</th>
                  <th className={`${th} text-right`}>Perto do limite</th>
                  <th className={`${th} w-1/4`}>% com sinal ruim</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 tabular-nums">
                {rows.map((c) => {
                  const bad = (100 * (c.rx_low + c.rx_warn)) / c.online;
                  return (
                    <tr key={c.city}>
                      <td className={`${td} font-medium`}>{c.city}</td>
                      <td className={`${td} text-right`}>{nf(c.online)}</td>
                      <td className={`${td} text-right`}>{nf(c.rx_low)}</td>
                      <td className={`${td} text-right`}>{nf(c.rx_warn)}</td>
                      <td className={td}>
                        <span className="flex items-center gap-3">
                          <Meter value={bad} max={Math.max(10, ...rows.map((r) => (100 * (r.rx_low + r.rx_warn)) / r.online))} tone="warn" />
                          <span className="w-14 shrink-0 text-right">{pctf(bad)}</span>
                        </span>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </Card>
        <Card title="PONs instáveis no período">
          {p.unstable_pons.length ? (
            <ol className="divide-y divide-slate-100 text-sm">
              {p.unstable_pons.map((x) => (
                <li key={x.id} className="flex items-center justify-between gap-3 px-4 py-2.5">
                  <Link to={`/pons/${x.id}`} className="truncate text-brand-600 hover:underline">
                    {x.olt} · {x.pon}
                  </Link>
                  <span className="shrink-0 tabular-nums">
                    {x.alerts} {x.alerts === 1 ? "alerta" : "alertas"}
                    {x.open && <span className="ml-2 rounded-full bg-amber-50 px-2 py-0.5 text-xs text-amber-800">aberto</span>}
                  </span>
                </li>
              ))}
            </ol>
          ) : (
            <Empty>Nenhuma PON instável no período.</Empty>
          )}
        </Card>
      </div>
    </section>
  );
}

// ------------------------------------------------------------------ cadastro

const FIX_IN = { erp: "Corrigir no ERP", olt: "Corrigir na OLT", lumio: "Corrigir na Lumio" };

function DataSection({ s }: { s: MgmtSummary }) {
  const d = s.data;
  const kinds = [...d.kinds].sort((a, b) => b.count - a.count);
  const outside = d.erp_contracts != null ? d.erp_contracts - d.customers : null;
  return (
    <section className="space-y-4" aria-labelledby="cadastro">
      <SectionTitle id="cadastro" title="Cadastro" question="A base do ERP está certa? O que a equipe precisa corrigir?" />
      <Card>
        <div className="grid gap-6 p-4 md:grid-cols-[1fr_2fr] md:items-center">
          <div>
            <p className="text-sm text-slate-500">Clientes com cadastro completo</p>
            <p className="text-4xl font-semibold tracking-tight tabular-nums">{pctf(d.complete_pct)}</p>
            <p className="text-sm text-slate-500">
              {nf(d.complete)} de {nf(d.customers)} clientes na Lumio
            </p>
          </div>
          <div className="space-y-2 text-sm">
            <Meter value={d.complete_pct} tone={(d.complete_pct ?? 100) < 90 ? "warn" : "brand"} />
            {outside != null && (
              <p className="text-slate-600">
                O ERP tem <b className="tabular-nums">{nf(d.erp_contracts)}</b> contratos ativos;{" "}
                <b className="tabular-nums">{nf(outside)}</b> ficaram fora da Lumio (sem serial ou serial repetido).
                {d.erp_sync_at && <span className="text-slate-500"> Última sincronização: {dateTimeBR(d.erp_sync_at)}.</span>}
              </p>
            )}
            <p className="text-slate-500">Um cliente pode ter mais de uma pendência. Clique numa pendência para abrir a lista dela.</p>
          </div>
        </div>
      </Card>

      <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3" aria-label="Pendências do cadastro">
        {kinds.map((k) => {
          const pending = k.source === "erp" && !d.erp_issues_ready;
          const body = (
            <>
              <span className="flex items-baseline justify-between gap-2">
                <span className="font-medium">{k.label}</span>
                <span className="text-2xl font-semibold tabular-nums">{nf(k.count)}</span>
              </span>
              <span className="text-sm text-slate-500">{k.description}</span>
              <span className="mt-auto pt-1 text-xs font-medium text-slate-600">
                {FIX_IN[k.fix_in]}
                {pending && <span className="font-normal text-amber-700"> · lista disponível após a próxima sincronização do ERP</span>}
              </span>
            </>
          );
          const cls = "flex h-full w-full flex-col gap-1 rounded-xl border border-slate-200 bg-surface p-4 text-left";
          return (
            <li key={k.kind}>
              {k.count === 0 ? (
                <div className={`${cls} opacity-60`}>{body}</div>
              ) : (
                <Link to={`/gestao/cadastro/${k.kind}`} className={`${cls} transition-colors hover:border-brand-500`}>
                  {body}
                </Link>
              )}
            </li>
          );
        })}
      </ul>

      <div className="flex flex-wrap justify-end gap-2">
        <DownloadButton path={`/management/data-issues${query({ kind: "all", format: "xlsx" })}`} label="Baixar todas as pendências (Excel)" />
        <DownloadButton path={`/management/data-issues${query({ kind: "all", format: "csv" })}`} label="Baixar todas as pendências (CSV)" />
      </div>
    </section>
  );
}

function DownloadButton({ path, label }: { path: string; label: string }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  return (
    <span className="inline-flex items-center gap-2">
      {err && <span className="text-sm text-red-700">{err}</span>}
      <Button
        variant="secondary"
        disabled={busy}
        onClick={async () => {
          setBusy(true);
          setErr(null);
          try {
            await downloadFile(path);
          } catch (e) {
            setErr(e instanceof ApiError ? e.message : "não foi possível baixar");
          } finally {
            setBusy(false);
          }
        }}
      >
        {busy ? "Gerando..." : label}
      </Button>
    </span>
  );
}

const PAGE = 50;

interface IssuePage {
  items: DataIssue[];
  total: number;
  label: string;
  description: string;
  fix_in: keyof typeof FIX_IN;
}
const fetchIssues = (kind: IssueKind, q: string, offset: number) =>
  api<IssuePage>(`/management/data-issues${query({ kind, q, limit: PAGE, offset })}`);

/** /gestao/cadastro/<tipo>: tela própria de uma pendência do cadastro, com a lista dos clientes. */
export function ManagementIssuePage() {
  const kind = useParams().kind as IssueKind;
  // mesma chave da primeira página da lista: uma consulta só
  const head = useQuery({ queryKey: ["management", "issues", kind, "", 0], queryFn: () => fetchIssues(kind, "", 0), retry: false });
  if (head.error)
    return (
      <div className="space-y-4">
        <Crumbs items={[{ label: "Gestão", to: "/gestao" }, { label: "Pendência não encontrada" }]} />
        <EmptyState title="Pendência não encontrada." text="Volte para a Gestão e escolha uma pendência do cadastro." />
      </div>
    );
  const h = head.data;
  return (
    <div className="space-y-6">
      <div>
        <Crumbs items={[{ label: "Gestão", to: "/gestao" }, { label: "Cadastro", to: "/gestao" }, { label: h?.label ?? "Pendência" }]} />
        <p className="mt-3 text-sm text-slate-500">Pendência do cadastro</p>
        <h1 className="text-2xl font-bold tracking-tight">{h?.label ?? "Carregando…"}</h1>
        {h && (
          <p className="mt-1 max-w-3xl text-sm text-slate-600">
            {h.description} <span className="font-medium text-slate-700">{FIX_IN[h.fix_in]}.</span>
          </p>
        )}
      </div>
      <IssueList kind={kind} />
    </div>
  );
}

function IssueList({ kind }: { kind: IssueKind }) {
  const [q, setQ] = useState("");
  const [offset, setOffset] = useState(0);
  const list = useQuery({
    queryKey: ["management", "issues", kind, q, offset],
    queryFn: () => fetchIssues(kind, q, offset),
    placeholderData: keepPreviousData,
  });
  return (
    <Card
      title={list.data ? `${nf(list.data.total)} ${list.data.total === 1 ? "cliente" : "clientes"}` : "Clientes"}
      actions={
        <span className="flex flex-wrap gap-2">
          <DownloadButton path={`/management/data-issues${query({ kind, q, format: "xlsx" })}`} label="Baixar Excel" />
          <DownloadButton path={`/management/data-issues${query({ kind, q, format: "csv" })}`} label="Baixar CSV" />
        </span>
      }
    >
      <div className="border-b border-slate-200 p-3">
        <input
          type="search"
          className={`${inputClass} max-w-sm`}
          placeholder="Buscar por nome, contrato, serial ou CTO"
          aria-label="Buscar na lista"
          value={q}
          onChange={(e) => {
            setQ(e.target.value);
            setOffset(0);
          }}
        />
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="border-b border-slate-200 bg-slate-50">
            <tr>
              <th className={th}>Contrato</th>
              <th className={th}>Cliente</th>
              <th className={th}>Serial</th>
              <th className={th}>Cidade</th>
              <th className={th}>CTO</th>
              <th className={th}>Detalhe</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {list.data?.items.map((r, i) => (
              <tr key={`${r.code}-${r.serial}-${i}`}>
                <td className={`${td} tabular-nums`}>{r.code ?? "—"}</td>
                <td className={td}>{r.name ?? "—"}</td>
                <td className={`${td} font-mono text-xs`}>{r.serial ?? "—"}</td>
                <td className={td}>
                  {r.city ?? "—"}
                  {r.district && <span className="block text-xs text-slate-500">{r.district}</span>}
                </td>
                <td className={td}>{r.cto ? `${r.cto}${r.cto_port ? ` · porta ${r.cto_port}` : ""}` : "—"}</td>
                <td className={`${td} text-slate-600`}>{r.detail ?? ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {list.isLoading && <Loading rows={4} className="p-4" />}
        {list.data?.total === 0 && <Empty>{q ? "Nada encontrado com essa busca." : "Nenhum cliente nesta lista."}</Empty>}
      </div>
      {list.data && <Pager total={list.data.total} limit={PAGE} offset={offset} onChange={setOffset} />}
    </Card>
  );
}
