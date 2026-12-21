import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router";
import { rowLinkClass, useRowLink } from "../components/rowLink";
import { Crumbs } from "../components/Crumbs";
import { api, type PonHealth } from "../api";
import { VerdictBadge } from "../components/PonVerdict";
import { Card, Loading } from "../components/ui";
import { dbm, dropCause, RX_LIMIT_DBM, RX_WARN_DBM } from "../format";

const WINDOWS = [
  { hours: 6, label: "6 h" },
  { hours: 24, label: "24 h" },
  { hours: 168, label: "7 dias" },
];

const when = (iso: string, hours: number) =>
  new Date(iso).toLocaleString("pt-BR", hours > 48 ? { day: "2-digit", month: "2-digit" } : { hour: "2-digit", minute: "2-digit" });

/** Quedas por hora (ou por dia): uma barra de um tom, a escala é a maior barra. */
function DropsChart({ h }: { h: PonHealth }) {
  const max = Math.max(1, ...h.timeline.map((b) => b.drops));
  const n = h.timeline.length;
  const marks = n ? [0, Math.floor(n / 2), n - 1] : [];
  return (
    <figure className="space-y-1">
      <div className="flex h-28 items-end gap-[2px] border-b border-slate-200" aria-hidden>
        {h.timeline.map((b) => (
          <div
            key={b.at}
            className="flex h-full flex-1 items-end"
            title={`${when(b.at, h.hours)}: ${b.drops} ${b.drops === 1 ? "queda" : "quedas"}`}
          >
            <div className={`w-full rounded-t-sm ${b.drops ? "bg-orange-500" : ""}`} style={{ height: `${(b.drops / max) * 100}%` }} />
          </div>
        ))}
      </div>
      <div className="relative h-4 text-[11px] text-slate-500">
        {marks.map((i) => (
          <span key={i} className="absolute -translate-x-1/2" style={{ left: `${((i + 0.5) / n) * 100}%` }}>
            {when(h.timeline[i].at, h.hours)}
          </span>
        ))}
      </div>
      <figcaption className="sr-only">
        {h.drops} quedas em {h.hours} horas; maior número numa {h.hours > 48 ? "dia" : "hora"}: {max}
      </figcaption>
    </figure>
  );
}

function Stat({ label, value, tone }: { label: string; value: string | number; tone?: string }) {
  return (
    <div className="rounded-lg border border-slate-200 px-3 py-2">
      <p className="text-xs text-slate-500">{label}</p>
      <p className={`text-xl font-semibold tabular-nums ${tone ?? ""}`}>{value}</p>
    </div>
  );
}

/** Saúde da PON, para o N2: veredito, quedas no tempo, por causa e quem mais cai. */
export function PonPage() {
  const rowLink = useRowLink();
  const { id } = useParams();
  const [hours, setHours] = useState(24);
  const { data: h, isPending, error } = useQuery({
    queryKey: ["pon-health", id, hours],
    queryFn: () => api<PonHealth>(`/pons/${id}/health?hours=${hours}`),
    refetchInterval: 30_000,
  });
  if (isPending) return <Loading rows={6} />;
  if (error || !h)
    return (
      <p role="alert" className="text-sm text-red-700">
        Erro ao carregar a saúde da PON.
      </p>
    );
  const maxCause = Math.max(1, ...h.causes.map((c) => c.count));

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <Crumbs items={[{ label: "OLTs", to: "/olts" }, { label: h.olt_name, to: `/olts/${h.olt_id}` }, { label: `PON ${h.pon}` }]} />
          <p className="mt-3 text-sm text-slate-500">Saúde da PON</p>
          <h1 className="flex items-center gap-3 text-2xl font-bold tracking-tight">
            PON {h.pon} <VerdictBadge verdict={h.verdict} />
          </h1>
          <p className="text-sm text-slate-500">
            {h.onus_online}/{h.onus_total} ONUs online agora
          </p>
        </div>
        <div className="flex items-center gap-3">
          <div role="radiogroup" aria-label="Janela" className="flex rounded-lg bg-slate-100 p-1">
            {WINDOWS.map((w) => (
              <button
                key={w.hours}
                type="button"
                role="radio"
                aria-checked={hours === w.hours}
                onClick={() => setHours(w.hours)}
                className={`rounded-md px-3 py-1 text-sm font-medium ${hours === w.hours ? "bg-surface shadow-sm" : "text-slate-600 hover:text-slate-900"}`}
              >
                {w.label}
              </button>
            ))}
          </div>
          <Link to={`/onus?olt_id=${h.olt_id}&pon_id=${h.pon_id}`} className="text-sm font-medium text-brand-600 hover:underline">
            ONUs da PON →
          </Link>
        </div>
      </div>

      {(h.diagnosis || h.ticket_id) && (
        <div
          className={`rounded-lg px-4 py-3 text-sm ${h.verdict === "down" ? "bg-red-50 text-red-900" : "bg-orange-50 text-orange-900"}`}
          role="note"
        >
          <p className="font-semibold">{h.verdict === "down" ? "Rompimento de fibra em andamento" : "Provável causa"}</p>
          {h.diagnosis && <p>{h.diagnosis}</p>}
          {h.ticket_id && (
            <Link to={`/alarms/${h.ticket_id}`} className="font-medium underline">
              ver o chamado
            </Link>
          )}
        </div>
      )}

      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Stat label={`Quedas em ${WINDOWS.find((w) => w.hours === hours)?.label}`} value={h.drops} tone={h.drops ? "text-orange-700" : undefined} />
        <Stat label="ONUs que caíram" value={`${h.onus_with_drops} de ${h.onus_total}`} />
        <Stat label="Rompimentos" value={h.fiber_cuts} tone={h.fiber_cuts ? "text-red-700" : undefined} />
        <Stat label="Sinal médio" value={dbm(h.rx_avg)} />
      </div>
      <p className="-mt-3 text-xs text-slate-500">
        Não contam como queda: reinício pedido na Lumio e manutenção ({h.planned} na janela) nem as quedas de um rompimento (contado à parte).
        {h.rx_weak > 0 && ` ${h.rx_weak} ONUs com sinal abaixo de ${RX_WARN_DBM} dBm${h.rx_low ? `, ${h.rx_low} abaixo de ${RX_LIMIT_DBM} dBm` : ""}.`}
      </p>

      <div className="grid gap-4 lg:grid-cols-[2fr_1fr]">
        <Card title={`Quedas por ${hours > 48 ? "dia" : "hora"}`}>
          <div className="p-4">
            {h.drops ? <DropsChart h={h} /> : <p className="py-8 text-center text-sm text-slate-500">Nenhuma queda nesta janela.</p>}
          </div>
        </Card>
        <Card title="Por causa (informada pela OLT)">
          {h.causes.length === 0 ? (
            <p className="px-4 py-8 text-center text-sm text-slate-500">Sem quedas.</p>
          ) : (
            <ul className="space-y-2 p-4 text-sm">
              {h.causes.map((c) => (
                <li key={c.cause}>
                  <div className="flex justify-between gap-2">
                    <span>{dropCause(c.cause)}</span>
                    <span className="font-semibold tabular-nums">{c.count}</span>
                  </div>
                  <div className="mt-1 h-1.5 rounded-full bg-slate-100" aria-hidden>
                    <div className="h-full rounded-full bg-orange-500" style={{ width: `${(c.count / maxCause) * 100}%` }} />
                  </div>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>

      <Card title="ONUs que mais caíram">
        {h.onus.length === 0 ? (
          <p className="px-4 py-6 text-sm text-slate-500">Nenhuma ONU caiu nesta janela.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="border-b border-slate-200 bg-slate-50 text-left text-xs text-slate-500">
                <tr>
                  <th className="px-4 py-2 font-medium">ONU</th>
                  <th className="px-4 py-2 font-medium">Cliente</th>
                  <th className="px-4 py-2 text-right font-medium">Quedas</th>
                  <th className="px-4 py-2 font-medium">Última causa</th>
                  <th className="px-4 py-2 font-medium">Última queda</th>
                  <th className="px-4 py-2 text-right font-medium">Sinal</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {h.onus.map((o) => (
                  <tr key={o.onu_id} className={rowLinkClass} {...rowLink(`/onus/${o.onu_id}`)}>
                    <td className="px-4 py-2">
                      <Link to={`/onus/${o.onu_id}`} className="font-medium hover:underline">
                        #{o.onu_index}
                      </Link>{" "}
                      <span className="font-mono text-xs text-slate-500">{o.serial}</span>
                      {o.flapping && <span className="ml-2 rounded-full bg-amber-100 px-2 py-0.5 text-xs text-amber-900">instável</span>}
                      {o.online === false && <span className="ml-2 rounded-full bg-red-100 px-2 py-0.5 text-xs text-red-800">fora agora</span>}
                    </td>
                    <td className="px-4 py-2">{o.customer_name ?? <span className="text-slate-400">—</span>}</td>
                    <td className="px-4 py-2 text-right font-semibold tabular-nums">{o.drops}</td>
                    <td className="px-4 py-2">{dropCause(o.last_cause)}</td>
                    <td className="px-4 py-2 tabular-nums text-slate-600">
                      {new Date(o.last_drop_at).toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" })}
                    </td>
                    <td className="px-4 py-2 text-right tabular-nums">{dbm(o.rx_dbm)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
