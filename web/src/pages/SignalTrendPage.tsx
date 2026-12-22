import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { rowLinkClass, useRowLink } from "../components/rowLink";
import { api, type AtRiskOnu } from "../api";
import {
  Card,
  EmptyState,
  inputClass,
  Loading,
  td,
  th,
} from "../components/ui";
import { dbm, RX_LIMIT_DBM } from "../format";

type Sort = "urgency" | "slope" | "rx";

/** "limite em ~5 h" / "~3 dias" */
export function timeToLimit(days: number): string {
  return days < 1
    ? `${Math.max(1, Math.round(days * 24))} h`
    : `${Math.round(days)} ${Math.round(days) === 1 ? "dia" : "dias"}`;
}

/** Todas as ONUs com sinal piorando (devem passar do limite recomendado em até 7 dias). */
export function SignalTrendPage() {
  const rowLink = useRowLink();
  const risk = useQuery({
    queryKey: ["at-risk"],
    queryFn: () => api<AtRiskOnu[]>("/onus-at-risk"),
    refetchInterval: 60_000,
  });
  const [olt, setOlt] = useState("");
  const [q, setQ] = useState("");
  const [sort, setSort] = useState<Sort>("urgency");

  if (!risk.data) return <Loading />;
  const all = risk.data;
  const olts = [
    ...new Map(all.map((r) => [r.olt_id, r.olt_name])).entries(),
  ].sort((a, b) => a[1].localeCompare(b[1]));
  const term = q.trim().toLowerCase();
  const rows = all
    .filter((r) => !olt || r.olt_id === olt)
    .filter(
      (r) =>
        !term ||
        [r.serial, r.customer_name, r.pon, r.olt_name].some((v) =>
          v?.toLowerCase().includes(term),
        ),
    )
    .sort((a, b) =>
      sort === "slope"
        ? a.slope_db_day - b.slope_db_day
        : sort === "rx"
          ? a.rx_dbm - b.rx_dbm
          : a.days_to_limit - b.days_to_limit,
    );
  const today = all.filter((r) => r.days_to_limit < 1).length;

  return (
    <div className="space-y-5">
      <div>
        <p className="text-sm text-slate-500">
          <Link to="/" className="hover:underline">
            Visão geral
          </Link>
        </p>
        <h1 className="text-2xl font-bold tracking-tight">Sinal piorando</h1>
        <p className="mt-1 max-w-3xl text-sm text-slate-600">
          ONUs que ainda funcionam, mas cujo sinal está caindo rápido o bastante
          para passar do limite recomendado ({RX_LIMIT_DBM} dBm) em até 7 dias,
          pela tendência das últimas 24 h. Agir agora (limpar conector, trocar
          cordão, revisar emenda) evita o cliente cair.
        </p>
      </div>

      <div className="flex flex-wrap gap-3 text-sm" aria-label="Resumo">
        <span className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-amber-900">
          <b className="text-lg tabular-nums">{all.length}</b> ONUs com sinal
          piorando
        </span>
        <span className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-red-800">
          <b className="text-lg tabular-nums">{today}</b> chegam ao limite em
          menos de 24 h
        </span>
      </div>

      <Card
        title="Todas as ONUs"
        actions={
          <div className="flex flex-wrap gap-2">
            <input
              className={`${inputClass} w-56`}
              placeholder="Buscar serial, cliente, PON…"
              aria-label="Buscar"
              value={q}
              onChange={(e) => setQ(e.target.value)}
            />
            <select
              className={`${inputClass} w-44`}
              aria-label="OLT"
              value={olt}
              onChange={(e) => setOlt(e.target.value)}
            >
              <option value="">Todas as OLTs</option>
              {olts.map(([id, name]) => (
                <option key={id} value={id}>
                  {name}
                </option>
              ))}
            </select>
            <select
              className={`${inputClass} w-48`}
              aria-label="Ordenar"
              value={sort}
              onChange={(e) => setSort(e.target.value as Sort)}
            >
              <option value="urgency">Mais urgentes primeiro</option>
              <option value="slope">Queda mais rápida</option>
              <option value="rx">Sinal mais fraco</option>
            </select>
          </div>
        }
      >
        {rows.length === 0 ? (
          <EmptyState
            icon={all.length ? "search" : "ok"}
            title={
              all.length
                ? "Nenhuma ONU com esse filtro"
                : "Nenhuma ONU com sinal piorando"
            }
            text={
              all.length
                ? undefined
                : "O sinal de todas as ONUs está estável. A lista se atualiza a cada minuto."
            }
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr>
                  <th className={th}>Limite em</th>
                  <th className={th}>ONU</th>
                  <th className={th}>Cliente</th>
                  <th className={th}>Onde</th>
                  <th className={`${th} text-right`}>Sinal agora</th>
                  <th className={`${th} text-right`}>Queda</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.onu_id} className={`border-t border-slate-100 ${rowLinkClass}`} {...rowLink(`/onus/${r.onu_id}`)}>
                    <td className={td}>
                      <b
                        className={
                          r.days_to_limit < 1
                            ? "text-red-700"
                            : "text-amber-700"
                        }
                      >
                        ~{timeToLimit(r.days_to_limit)}
                      </b>
                    </td>
                    <td className={td}>
                      <Link
                        to={`/onus/${r.onu_id}`}
                        className="font-mono text-xs hover:underline"
                      >
                        {r.serial}
                      </Link>
                    </td>
                    <td className={td}>
                      {r.customer_name ?? (
                        <span className="text-slate-400">
                          sem cliente cadastrado
                        </span>
                      )}
                    </td>
                    <td className={td}>
                      {r.olt_name} · PON {r.pon} · ONU {r.onu_index}
                    </td>
                    <td className={`${td} text-right tabular-nums`}>
                      {dbm(r.rx_dbm)}
                    </td>
                    <td className={`${td} text-right tabular-nums`}>
                      {r.slope_db_day.toLocaleString("pt-BR")} dB/dia
                    </td>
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
