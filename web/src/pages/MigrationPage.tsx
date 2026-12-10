import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router";
import {
  api,
  ApiError,
  type CustomerMessageStatus,
  type Me,
  type MigrationDetail,
  type MigrationItem,
  type MigrationItemState,
} from "../api";
import { Button, Card, Loading, td, th } from "../components/ui";
import { ago, dateTime } from "../format";
import { messageStatus } from "./MessagesPage";
import { MigrationBadge, Progress } from "./MigrationsPage";

const STATE: Record<MigrationItemState, [string, string]> = {
  waiting: ["Aguardando", "text-slate-600"],
  online: ["No ar no destino", "text-emerald-700"],
  offline_target: ["No destino, offline", "text-amber-700"],
  failed: ["Falhou", "text-red-700"],
};

export function MigrationPage({ me }: { me: Me }) {
  const { id } = useParams();
  const qc = useQueryClient();
  const admin = me.role === "admin";
  const [filter, setFilter] = useState<MigrationItemState | "">("");
  const [error, setError] = useState<string | null>(null);
  const m = useQuery({
    queryKey: ["migration", id],
    queryFn: () => api<MigrationDetail>(`/migrations/${id}`),
    // em andamento: acompanha as ONUs chegando
    refetchInterval: (q) => (q.state.data?.status === "running" ? 10_000 : 60_000),
  });
  const action = useMutation({
    mutationFn: (what: "start" | "finish" | "cancel" | "retry") => api<MigrationDetail>(`/migrations/${id}/${what}`, { method: "POST" }),
    onSuccess: (d) => {
      setError(null);
      qc.setQueryData(["migration", id], d);
      qc.invalidateQueries({ queryKey: ["migrations"] });
      qc.invalidateQueries({ queryKey: ["maintenance"] });
    },
    onError: (e) => setError(e instanceof ApiError ? e.message : "não foi possível"),
  });

  if (m.isLoading) return <Loading rows={6} />;
  if (!m.data) return <p className="text-sm text-red-700">Migração não encontrada.</p>;
  const d = m.data;
  const open = d.status === "planned" || d.status === "running";
  const counts = d.items.reduce<Record<string, number>>((acc, i) => ({ ...acc, [i.state]: (acc[i.state] ?? 0) + 1 }), {});
  const items = filter ? d.items.filter((i) => i.state === filter) : d.items;
  const messages = d.windows.reduce<Partial<Record<CustomerMessageStatus, number>>>((acc, w) => {
    for (const [k, v] of Object.entries(w.messages)) acc[k as CustomerMessageStatus] = (acc[k as CustomerMessageStatus] ?? 0) + (v ?? 0);
    return acc;
  }, {});
  const missing = d.total - d.arrived;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end gap-3">
        <div className="flex-1">
          <p className="text-sm text-slate-500">
            <Link to="/migracoes" className="hover:underline">
              Migrações
            </Link>
          </p>
          <h1 className="flex flex-wrap items-center gap-3 text-2xl font-bold tracking-tight">
            {d.name} <MigrationBadge status={d.status} />
          </h1>
          <p className="mt-1 text-sm text-slate-600">
            <b>{d.source_olt}</b> → <b>{d.target_olt}</b> · janela {dateTime(d.starts_at)} até {dateTime(d.ends_at)}
            {d.created_by && ` · por ${d.created_by}`}
          </p>
        </div>
        {admin && open && (
          <div className="flex flex-wrap gap-2">
            {d.execute_on_olt && d.status === "running" && d.items.some((i) => i.status === "failed" || i.removal === "failed") && (
              <Button variant="secondary" disabled={action.isPending} onClick={() => action.mutate("retry")}>
                Tentar de novo as que falharam
              </Button>
            )}
            {d.status === "planned" && (
              <Button variant="secondary" disabled={action.isPending} onClick={() => action.mutate("start")}>
                Começar agora
              </Button>
            )}
            <Button
              disabled={action.isPending}
              onClick={() =>
                (missing === 0 ||
                  window.confirm(`${missing} ONUs ainda não estão no ar no destino. Concluir mesmo assim? O aviso "ao finalizar" sai para todos.`)) &&
                action.mutate("finish")
              }
            >
              Concluir migração
            </Button>
            <Button
              variant="danger"
              disabled={action.isPending}
              onClick={() => window.confirm("Cancelar a migração? Os avisos que ainda não saíram são cancelados.") && action.mutate("cancel")}
            >
              Cancelar
            </Button>
          </div>
        )}
      </div>
      {error && (
        <p role="alert" className="rounded-md bg-red-50 px-3 py-2 text-sm text-red-700">
          {error}
        </p>
      )}

      <div className="grid gap-4 lg:grid-cols-3">
        <Card title="Andamento" className="lg:col-span-2">
          <div className="space-y-3 p-4">
            <Progress done={d.arrived} total={d.total} />
            <div className="flex flex-wrap gap-2" role="group" aria-label="Filtrar ONUs">
              {(["", "waiting", "online", "offline_target", "failed"] as const).map((k) =>
                k && !counts[k] ? null : (
                  <button
                    key={k || "all"}
                    type="button"
                    aria-pressed={filter === k}
                    onClick={() => setFilter(k)}
                    className={`rounded-full px-3 py-1 text-xs font-medium ${filter === k ? "bg-brand-600 text-white" : "border border-slate-300 text-slate-700 hover:bg-slate-100"}`}
                  >
                    {k ? `${STATE[k][0]} (${counts[k]})` : `Todas (${d.total})`}
                  </button>
                ),
              )}
            </div>
            {d.status === "running" && (
              <p className="text-xs text-slate-500">Atualiza sozinho a cada 10 segundos, conforme o coletor lê a OLT de destino.</p>
            )}
          </div>
        </Card>
        <Card title="Parâmetros">
          <dl className="grid grid-cols-2 gap-x-3 gap-y-1 p-4 text-sm">
            {(
              [
                ["Perfil de linha", d.line_profile_id],
                ["Perfil de serviço", d.srv_profile_id],
                ["VLAN de serviço", d.vlan],
                ["VLAN do cliente", d.user_vlan ?? d.vlan],
                ["GEM port", d.gemport],
                ["Número da ONU", d.keep_onu_index ? "mantém quando livre" : "próximo livre"],
                ["Descrição", d.description],
                ["Aviso WhatsApp", d.notify_customers ? `sim, ${d.notify_before_h} h antes` : "não"],
                ["Execução", d.execute_on_olt ? (d.remove_from_source ? "Lumio na OLT (e desprovisiona da origem)" : "Lumio na OLT") : "equipe na OLT"],
              ] as const
            ).map(([k, v]) => (
              <div key={k} className="contents">
                <dt className="text-slate-500">{k}</dt>
                <dd className="font-medium">{v ?? "—"}</dd>
              </div>
            ))}
          </dl>
          {d.notify_customers && Object.keys(messages).length > 0 && (
            <p className="border-t border-slate-100 px-4 py-2 text-xs text-slate-600">
              Mensagens:{" "}
              {Object.entries(messages)
                .map(([k, v]) => `${v} ${messageStatus[k as CustomerMessageStatus][0].toLowerCase()}`)
                .join(" · ")}
            </p>
          )}
          {d.notes && <p className="border-t border-slate-100 px-4 py-2 text-sm whitespace-pre-wrap text-slate-600">{d.notes}</p>}
        </Card>
      </div>

      <Card title="PONs">
        <ul className="grid gap-2 p-4 sm:grid-cols-2 xl:grid-cols-4">
          {d.pairs.map((p) => {
            const mine = d.items.filter((i) => i.source_pon === p.source_pon);
            return (
              <li key={p.source_pon_id} className="rounded-md bg-slate-50 px-3 py-2 text-sm">
                <b>PON {p.source_pon}</b> → <b>PON {p.target_pon}</b>
                {p.vlan && <span className="text-slate-500"> · VLAN {p.vlan}</span>}
                <Progress done={mine.filter((i) => i.state === "online").length} total={mine.length} />
              </li>
            );
          })}
        </ul>
      </Card>

      <Card title="ONUs">
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="border-b border-slate-200 bg-slate-50">
              <tr>
                <th className={th}>Cliente</th>
                <th className={th}>Origem</th>
                <th className={th}>Destino planejado</th>
                <th className={th}>Situação</th>
                {d.execute_on_olt && <th className={th}>Na OLT</th>}
                <th className={th}>Sinal no destino</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {items.map((i) => {
                const [label, color] = STATE[i.state];
                return (
                  <tr key={i.id}>
                    <td className={td}>
                      {i.customer_name ?? <span className="text-slate-400">sem cadastro</span>}
                      <span className="block font-mono text-xs text-slate-500">{i.serial}</span>
                    </td>
                    <td className={td}>
                      PON {i.source_pon} · ONU {i.source_onu_index}
                    </td>
                    <td className={td}>
                      PON {i.target_pon} · ONU {i.target_onu_index}
                    </td>
                    <td className={td}>
                      <span className={`font-medium ${color}`}>{label}</span>
                      {i.wrong_position && (
                        <span className="block text-xs text-amber-700">subiu em outra posição: {i.found_at}</span>
                      )}
                      {i.arrived_at && <span className="block text-xs text-slate-500">{ago(i.arrived_at)}</span>}
                    </td>
                    {d.execute_on_olt && (
                      <td className={td}>
                        <Execution item={i} />
                      </td>
                    )}
                    <td className={`${td} tabular-nums`}>
                      {i.onu_id ? (
                        <Link to={`/onus/${i.onu_id}`} className="text-brand-700 hover:underline">
                          {i.rx_dbm != null ? `${i.rx_dbm.toFixed(1).replace(".", ",")} dBm` : "ver ONU"}
                        </Link>
                      ) : (
                        "—"
                      )}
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

const EXEC: Record<MigrationItem["status"], [string, string]> = {
  pending: ["Na fila", "text-slate-600"],
  sent: ["Enviando…", "text-sky-700"],
  provisioned: ["Provisionada", "text-emerald-700"],
  failed: ["Falhou", "text-red-700"],
  skipped: ["Não enviada", "text-slate-500"],
};
const REMOVAL: Record<NonNullable<MigrationItem["removal"]>, [string, string]> = {
  sent: ["desprovisionando da origem…", "text-sky-700"],
  done: ["desprovisionada da origem", "text-emerald-700"],
  failed: ["falhou ao desprovisionar da origem", "text-red-700"],
};

function Execution({ item }: { item: MigrationItem }) {
  const [label, color] = EXEC[item.status];
  return (
    <div className="max-w-xs text-xs">
      <span className={`text-sm font-medium ${color}`}>{label}</span>
      {item.last_error && <span className="block text-red-700">{item.last_error}</span>}
      {item.removal && <span className={`block ${REMOVAL[item.removal][1]}`}>{REMOVAL[item.removal][0]}</span>}
      {item.removal_error && <span className="block text-red-700">{item.removal_error}</span>}
      {item.output && (
        <details className="mt-1">
          <summary className="cursor-pointer text-brand-700">ver resposta da OLT</summary>
          <pre className="mt-1 max-h-48 overflow-auto rounded bg-[#0f172a] p-2 font-mono text-[11px] whitespace-pre-wrap text-[#e2e8f0] dark:bg-[#09090b] dark:ring-1 dark:ring-white/10">
            {item.output}
          </pre>
        </details>
      )}
    </div>
  );
}
