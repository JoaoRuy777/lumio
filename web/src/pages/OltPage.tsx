import { useQuery } from "@tanstack/react-query";
import { Link, useParams } from "react-router";
import { Crumbs } from "../components/Crumbs";
import { rowLinkClass, useRowLink } from "../components/rowLink";
import { api, query, type Alarm, type ChassisPon, type Olt, type Page, type Pon } from "../api";
import { AlarmTable } from "../components/AlarmTable";
import { OltChassis } from "../components/OltChassis";
import { Card, Loading, StatusBadge, td, th } from "../components/ui";
import { ago, dbm, RX_LIMIT_DBM } from "../format";

export function OltPage() {
  const rowLink = useRowLink();
  const { id } = useParams();
  const olt = useQuery({ queryKey: ["olts", id], queryFn: () => api<Olt>(`/olts/${id}`), refetchInterval: 30_000 });
  const pons = useQuery({ queryKey: ["pons", id], queryFn: () => api<Pon[]>(`/olts/${id}/pons`), refetchInterval: 30_000 });
  const chassis = useQuery({
    queryKey: ["chassis", id],
    queryFn: () => api<ChassisPon[]>(`/olts/${id}/chassis`),
    refetchInterval: 30_000,
  });
  const alarms = useQuery({
    queryKey: ["alarms", "olt", id],
    queryFn: () => api<Page<Alarm>>(`/alarms${query({ olt_id: id, queue: "main" })}`),
    refetchInterval: 30_000,
  });

  if (olt.isPending) return <Loading rows={5} />;
  if (olt.error)
    return (
      <p role="alert" className="text-sm text-red-700">
        OLT não encontrada.
      </p>
    );
  const o = olt.data;
  const vendor = o.vendor ? `${o.vendor[0].toUpperCase()}${o.vendor.slice(1)} ${o.model ?? ""}` : "fabricante não identificado";

  return (
    <div className="space-y-6">
      <div>
        <Crumbs items={[{ label: "OLTs", to: "/olts" }, { label: o.name }]} />
        <div className="mt-3 flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-bold tracking-tight">{o.name}</h1>
          <StatusBadge status={o.collection_status} />
        </div>
        <p className="text-sm text-slate-600">
          {vendor} ·{" "}
          <span className="font-mono text-xs">
            {o.host}:{o.snmp_port}
          </span>{" "}
          · última coleta {ago(o.last_poll_at)}
        </p>
        {o.last_error && o.collection_status !== "ok" && <p className="mt-1 text-sm text-red-700">{o.last_error}</p>}
      </div>

      <Card title="Chassi" actions={<span className="text-xs text-slate-500">passe o mouse numa ONU para ver o cliente e o sinal</span>}>
        {chassis.data ? <OltChassis pons={chassis.data} oltId={o.id} /> : <Loading rows={4} />}
      </Card>

      <Card title="Alarmes abertos">{alarms.data && <AlarmTable alarms={alarms.data.items} />}</Card>

      <Card title={`Sinal por PON (${pons.data?.length ?? "…"})`}>
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="border-b border-slate-200 bg-slate-50">
              <tr>
                <th className={th}>PON</th>
                <th className={`${th} text-right`}>ONUs online</th>
                <th className={`${th} text-right`}>RX médio</th>
                <th className={`${th} text-right`}>Pior RX</th>
                <th className={`${th} text-right`}>Alarmes</th>
                <th className={th} aria-label="Ações" />
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {pons.data?.map((p) => {
                const down = p.onus_total > 0 && p.onus_online === 0;
                return (
                  <tr key={p.id} className={rowLinkClass} {...rowLink(`/pons/${p.id}`)}>
                    <td className={`${td} font-medium`}>
                      <Link to={`/pons/${p.id}`} className="hover:underline">
                        {p.name}
                      </Link>
                    </td>
                    <td className={`${td} text-right tabular-nums ${down ? "font-medium text-red-700" : ""}`}>
                      {p.onus_online} / {p.onus_total}
                    </td>
                    <td className={`${td} text-right tabular-nums`}>{dbm(p.rx_avg)}</td>
                    <td
                      className={`${td} text-right tabular-nums ${p.rx_min !== null && p.rx_min < RX_LIMIT_DBM ? "font-medium text-red-700" : ""}`}
                    >
                      {dbm(p.rx_min)}
                    </td>
                    <td className={`${td} text-right tabular-nums ${p.active_alarms ? "font-medium text-red-700" : "text-slate-400"}`}>
                      {p.active_alarms}
                    </td>
                    <td className={`${td} space-x-3 text-right whitespace-nowrap`}>
                      <Link to={`/pons/${p.id}`} className="text-sm text-brand-600 hover:underline">
                        saúde
                      </Link>
                      <Link to={`/onus${query({ olt_id: o.id, pon_id: p.id })}`} className="text-sm text-brand-600 hover:underline">
                        ver ONUs
                      </Link>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  );
}
