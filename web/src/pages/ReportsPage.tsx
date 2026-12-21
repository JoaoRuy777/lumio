import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import {
  api,
  ApiError,
  downloadFile,
  query,
  type AlarmKind,
  type AlarmsReport,
  type AttendanceReport,
  type AvailabilityReport,
} from "../api";
import { Link } from "react-router";
import { Button, buttonClass, Card, inputClass, StatTile, td, th } from "../components/ui";
import { humanMinutes, kindLabel } from "../format";
import { AlarmsPerHour, HBars } from "../components/charts";

// mesma cor da severidade de cada tipo de alarme
const KIND_COLOR: Record<AlarmKind, string> = {
  pon_fiber_cut: "#dc2626",
  pon_unstable: "#ea580c",
  onu_flapping: "#94a3b8",
  pppoe_swapped: "#eab308",
  olt_unreachable: "#dc2626",
  olt_cpu_high: "#ea580c",
  onu_offline: "#eab308",
  onu_rx_low: "#94a3b8",
};

const availColor = (v: number | null) => (v == null ? "#94a3b8" : v >= 99.5 ? "#14b8a6" : v >= 98 ? "#eab308" : "#dc2626");

/** Escala das barras de disponibilidade: de um pouco abaixo da pior até 100 %. */
function availMin(values: (number | null)[]) {
  const worst = Math.min(100, ...values.filter((v): v is number => v != null));
  return Math.max(0, Math.min(95, Math.floor(worst) - 2));
}

type Preset = "1" | "7" | "30" | "custom";
type DownloadFormat = "xlsx" | "csv" | "pdf";

/** Os três botões de download de cada relatório. */
function Downloads({ onDownload, disabled }: { onDownload: (f: DownloadFormat) => void; disabled: boolean }) {
  return (
    <span className="flex flex-wrap gap-2">
      <Button variant="secondary" onClick={() => onDownload("xlsx")} disabled={disabled}>
        Baixar Excel
      </Button>
      <Button variant="secondary" onClick={() => onDownload("csv")} disabled={disabled}>
        Baixar CSV
      </Button>
      <Button variant="secondary" onClick={() => onDownload("pdf")} disabled={disabled}>
        Baixar PDF
      </Button>
    </span>
  );
}

const pct = (v: number | null | undefined) =>
  v === null || v === undefined ? "—" : `${v.toLocaleString("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 3 })} %`;
const minutes = (v: number | null | undefined) =>
  v === null || v === undefined ? "—" : `${v.toLocaleString("pt-BR", { maximumFractionDigits: 1 })} min`;

function isoDay(d: Date) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

/** Período escolhido -> {from, to} com fuso (a API exige). */
export function periodParams(preset: Preset, start: string, end: string, now = new Date()): { from: string; to: string } | null {
  if (preset !== "custom") {
    return { from: new Date(now.getTime() - Number(preset) * 86_400_000).toISOString(), to: now.toISOString() };
  }
  if (!start || !end) return null;
  const from = new Date(`${start}T00:00:00`); // meia-noite no fuso do navegador
  const to = new Date(`${end}T00:00:00`);
  to.setDate(to.getDate() + 1); // "até" inclui o dia inteiro
  return from < to ? { from: from.toISOString(), to: to.toISOString() } : null;
}

export function ReportsPage() {
  const today = new Date();
  const [preset, setPreset] = useState<Preset>("7");
  const [start, setStart] = useState(isoDay(new Date(today.getTime() - 7 * 86_400_000)));
  const [end, setEnd] = useState(isoDay(today));
  const [error, setError] = useState<string | null>(null);
  // presets "andam" com o relógio; fixa o instante ao trocar de período
  const [anchor, setAnchor] = useState(() => new Date());
  const params = periodParams(preset, start, end, anchor);

  const availability = useQuery({
    queryKey: ["reports", "availability", params],
    queryFn: () => api<AvailabilityReport>(`/reports/availability${query(params ?? {})}`),
    enabled: params !== null,
  });
  const alarms = useQuery({
    queryKey: ["reports", "alarms", params],
    queryFn: () => api<AlarmsReport>(`/reports/alarms${query(params ?? {})}`),
    enabled: params !== null,
  });

  const attendance = useQuery({
    queryKey: ["reports", "attendance", params],
    queryFn: () => api<AttendanceReport>(`/reports/attendance${query(params ?? {})}`),
    enabled: params !== null,
  });

  async function download(report: "availability" | "alarms" | "attendance", format: DownloadFormat) {
    if (!params) return;
    setError(null);
    try {
      await downloadFile(`/reports/${report}${query({ ...params, format })}`);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "não foi possível baixar");
    }
  }

  const presets: [Preset, string][] = [
    ["1", "24 horas"],
    ["7", "7 dias"],
    ["30", "30 dias"],
    ["custom", "Escolher datas"],
  ];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <p className="text-sm text-slate-500">Atendimento</p>
          <h1 className="text-2xl font-bold tracking-tight">Relatórios</h1>
        </div>
        <Link to="/reports/custom" className={buttonClass("primary")}>
          Montar relatório personalizado
        </Link>
      </div>

      <div className="flex flex-wrap items-end gap-4">
        <div role="group" aria-label="Período" className="inline-flex rounded-lg border border-slate-200 bg-surface p-0.5">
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
      </div>

      {error && (
        <p role="alert" className="rounded-md bg-red-50 px-3 py-2 text-sm text-red-700">
          {error}
        </p>
      )}
      {params === null && <p className="text-sm text-amber-800">Escolha um período válido.</p>}

      <div className="grid gap-4 sm:grid-cols-3">
        <StatTile
          label="Disponibilidade da rede"
          value={pct(availability.data?.overall_availability_pct)}
          detail="média das ONUs, ponderada pelo tempo"
        />
        <StatTile
          label="Alarmes no período"
          value={alarms.data?.total ?? "—"}
          detail={alarms.data ? `${alarms.data.open} ainda abertos` : undefined}
        />
        <StatTile label="Tempo médio até normalizar" value={minutes(alarms.data?.mttr_min)} detail="MTTR dos alarmes encerrados" />
      </div>

      <Card
        title="Disponibilidade por OLT"
        actions={<Downloads onDownload={(f) => download("availability", f)} disabled={!params} />}
      >
        {!!availability.data?.olts.length && (
          <HBars
            label="Disponibilidade por OLT"
            min={availMin(availability.data.olts.map((o) => o.availability_pct))}
            max={100}
            format={(v) => pct(v)}
            items={availability.data.olts.map((o) => ({
              key: o.olt,
              label: o.olt,
              value: o.availability_pct ?? 0,
              color: availColor(o.availability_pct),
              hint: `${o.onu_outages} quedas · ${o.fiber_cuts} rompimentos`,
            }))}
          />
        )}
        <div className="overflow-x-auto border-t border-slate-200">
          <table className="w-full text-sm">
            <thead className="border-b border-slate-200 bg-slate-50">
              <tr>
                <th className={th}>OLT</th>
                <th className={`${th} text-right`}>ONUs</th>
                <th className={`${th} text-right`}>Disponibilidade</th>
                <th className={`${th} text-right`}>ONUs fora</th>
                <th className={`${th} text-right`}>Quedas</th>
                <th className={`${th} text-right`}>Rompimentos</th>
                <th className={`${th} text-right`}>OLT inacessível</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 tabular-nums">
              {availability.data?.olts.map((o) => (
                <tr key={o.olt}>
                  <td className={`${td} font-medium`}>{o.olt}</td>
                  <td className={`${td} text-right`}>{o.onus}</td>
                  <td className={`${td} text-right`}>{pct(o.availability_pct)}</td>
                  <td className={`${td} text-right`}>{minutes(o.onu_downtime_min)}</td>
                  <td className={`${td} text-right`}>{o.onu_outages}</td>
                  <td className={`${td} text-right`}>{o.fiber_cuts}</td>
                  <td className={`${td} text-right`}>{minutes(o.olt_unreachable_min)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {availability.data?.olts.length === 0 && <p className="px-4 py-6 text-sm text-slate-500">Nenhuma OLT cadastrada.</p>}
        </div>
        {!!availability.data?.worst_onus.length && (
          <div className="border-t border-slate-200 px-4 py-3">
            <h3 className="mb-2 text-sm font-medium">ONUs com mais tempo fora do ar</h3>
            <ol className="space-y-1 text-sm">
              {availability.data.worst_onus.map((w) => (
                <li key={`${w.olt}-${w.pon}-${w.onu}`} className="flex flex-wrap justify-between gap-2 tabular-nums">
                  <span>
                    {w.olt} · PON {w.pon} · ONU {w.onu} <span className="font-mono text-xs text-slate-500">{w.serial}</span>
                  </span>
                  <span className="text-slate-600">
                    {minutes(w.downtime_min)} fora em {w.outages} {w.outages === 1 ? "queda" : "quedas"} · {pct(w.availability_pct)}
                  </span>
                </li>
              ))}
            </ol>
          </div>
        )}
      </Card>

      <Card
        title="Alarmes no período"
        actions={<Downloads onDownload={(f) => download("alarms", f)} disabled={!params} />}
      >
        {alarms.data && Object.keys(alarms.data.by_kind).length > 0 ? (
          <div className="grid gap-2 lg:grid-cols-2">
            <HBars
              label="Alarmes por tipo"
              format={(v) => String(v)}
              items={(Object.entries(alarms.data.by_kind) as [AlarmKind, number][])
                .sort((a, b) => b[1] - a[1])
                .map(([kind, n]) => ({ key: kind, label: kindLabel[kind], value: n, color: KIND_COLOR[kind] }))}
            />
            {alarms.data.timeline && (
              <div className="p-4 lg:border-l lg:border-slate-200">
                <p className="mb-2 text-sm font-medium">{alarms.data.timeline.bucket === "hour" ? "Por hora" : "Por dia"}</p>
                <AlarmsPerHour hours={alarms.data.timeline.points} bucket={alarms.data.timeline.bucket} live={false} suffix="no período" />
              </div>
            )}
          </div>
        ) : (
          <p className="px-4 py-6 text-sm text-slate-500">Nenhum alarme no período.</p>
        )}
        <p className="border-t border-slate-200 px-4 py-2 text-xs text-slate-500">
          ONUs de um rompimento de fibra contam dentro dele. O Excel traz números e datas prontos para somar e filtrar; o CSV também abre no Excel (separador ";" e vírgula decimal).
        </p>
      </Card>

      <AttendanceSection report={attendance.data} onDownload={(f) => download("attendance", f)} disabled={!params} />
    </div>
  );
}

function AttendanceSection({
  report,
  onDownload,
  disabled,
}: {
  report?: AttendanceReport;
  onDownload: (f: DownloadFormat) => void;
  disabled: boolean;
}) {
  const s = report?.summary;
  const maxTaken = Math.max(1, ...(report?.operators.map((o) => o.taken) ?? [1]));
  return (
    <section className="space-y-4" aria-labelledby="atendimento-titulo">
      <div className="flex flex-wrap items-end justify-between gap-3 pt-2">
        <div>
          <h2 id="atendimento-titulo" className="text-lg font-semibold tracking-tight">
            Atendimento da equipe
          </h2>
          <p className="text-sm text-slate-500">Chamados abertos no período: quem atendeu, em quanto tempo e por quê.</p>
        </div>
        <Downloads onDownload={onDownload} disabled={disabled} />
      </div>

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatTile
          label="Chamados"
          value={s?.tickets ?? "—"}
          detail={s ? `${s.closed} encerrados · ${s.in_progress} em andamento · ${s.unattended} sem atendimento` : undefined}
        />
        <StatTile label="TME" value={humanMinutes(s?.tme_min)} detail="tempo médio até alguém assumir" />
        <StatTile
          label="TMA"
          value={humanMinutes(s?.tma_min)}
          detail={
            s?.tma_max_min != null ? `tempo médio de atendimento · maior: ${humanMinutes(s.tma_max_min)}` : "tempo médio de atendimento"
          }
        />
        <StatTile
          label={`Assumidos em até ${s?.sla_assume_min ?? 15} min`}
          value={s?.assumed_within_sla_pct != null ? `${s.assumed_within_sla_pct.toLocaleString("pt-BR")} %` : "—"}
          detail="meta de resposta do NOC"
        />
      </div>

      <Card title="Por operador">
        {!!report?.operators.some((o) => o.tma_min != null) && (
          <HBars
            label="TMA por operador"
            format={(v) => humanMinutes(v)}
            items={report.operators
              .filter((o) => o.tma_min != null)
              .map((o) => ({
                key: o.name,
                label: o.name,
                value: o.tma_min!,
                color: o.tma_min! > (report.summary.tma_min ?? 0) * 1.5 ? "#ea580c" : "#14b8a6",
                hint: `${o.closed} encerrados`,
              }))}
          />
        )}
        <div className="overflow-x-auto border-t border-slate-200">
          <table className="w-full text-sm">
            <thead className="border-b border-slate-200 bg-slate-50">
              <tr>
                <th className={th}>Operador</th>
                <th className={th}>Chamados assumidos</th>
                <th className={`${th} text-right`}>Encerrados</th>
                <th className={`${th} text-right`}>Em andamento</th>
                <th className={`${th} text-right`}>TME</th>
                <th className={`${th} text-right`}>TMA</th>
                <th className={`${th} text-right`}>Tempo em atendimento</th>
                <th className={`${th} text-right`}>Anotações</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 tabular-nums">
              {report?.operators.map((o) => (
                <tr key={o.name}>
                  <td className={`${td} font-medium`}>{o.name}</td>
                  <td className={td}>
                    <span className="flex items-center gap-2">
                      <span className="w-6 text-right">{o.taken}</span>
                      <span className="h-1.5 w-24 overflow-hidden rounded-full bg-slate-100" aria-hidden>
                        <span className="block h-full rounded-full bg-brand-500" style={{ width: `${(100 * o.taken) / maxTaken}%` }} />
                      </span>
                    </span>
                  </td>
                  <td className={`${td} text-right`}>{o.closed}</td>
                  <td className={`${td} text-right`}>{o.open}</td>
                  <td className={`${td} text-right`}>{humanMinutes(o.tme_min)}</td>
                  <td className={`${td} text-right`}>{humanMinutes(o.tma_min)}</td>
                  <td className={`${td} text-right`}>{humanMinutes(o.time_in_attendance_min)}</td>
                  <td className={`${td} text-right`}>{o.notes}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {report && report.operators.length === 0 && (
            <p className="px-4 py-6 text-sm text-slate-500">Nenhum chamado atendido no período.</p>
          )}
        </div>
      </Card>

      <Card title="Causas dos chamados encerrados">
        {report && report.causes.length > 0 ? (
          <ul className="divide-y divide-slate-100 text-sm">
            {report.causes.map((c) => (
              <li key={c.cause} className="flex flex-wrap items-center justify-between gap-3 px-4 py-2 tabular-nums">
                <span className="min-w-0 flex-1">{c.label}</span>
                <span className="h-1.5 w-32 overflow-hidden rounded-full bg-slate-100" aria-hidden>
                  <span className="block h-full rounded-full bg-brand-500" style={{ width: `${c.pct}%` }} />
                </span>
                <span className="w-28 text-right text-slate-600">
                  {c.count} · {c.pct.toLocaleString("pt-BR")} %
                </span>
                <span className="w-24 text-right text-slate-600" title="TMA desta causa">
                  {humanMinutes(c.tma_min)}
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="px-4 py-6 text-sm text-slate-500">Nenhum chamado encerrado no período.</p>
        )}
        <p className="border-t border-slate-200 px-4 py-2 text-xs text-slate-500">
          TME: da abertura até alguém assumir. TMA: de assumido até o operador encerrar. Tempo em atendimento: soma dos trechos em que o
          chamado ficou com cada um (transferências dividem o tempo).
        </p>
      </Card>
    </section>
  );
}
