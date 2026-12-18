import { useQuery, useQueryClient } from "@tanstack/react-query";
import { lazy, Suspense, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { Crumbs } from "../components/Crumbs";
import { api, type CtoClient, type CtoDetail, type CustomerState, type Me } from "../api";
import { Button, Card, EmptyState, Loading, td, th } from "../components/ui";
import { ago, dateTime, dbm, dropCause, RX_LIMIT_DBM } from "../format";
import { STATE_COLOR, STATE_LABEL } from "../mapStates";
import { CtoBadge, Occupancy, PortCell } from "./CtosPage";

// o mapa traz o Leaflet: carrega à parte
const CtoMap = lazy(() => import("../components/CtoMap").then((m) => ({ default: m.CtoMap })));

type Filter = "all" | "offline" | "signal";

const FILTERS: { key: Filter; label: string; match: (c: CtoClient) => boolean }[] = [
  { key: "all", label: "Todos", match: () => true },
  { key: "offline", label: "Sem serviço", match: (c) => c.state === "offline" },
  { key: "signal", label: "Sinal baixo ou piorando", match: (c) => c.state === "low" || c.state === "trend" },
];

/** Sinal recebido na ONU: verde bom, amarelo perto do limite, vermelho abaixo do limite. */
function Signal({ c }: { c: CtoClient }) {
  if (c.state === "offline" || c.rx_dbm === null) return <span className="text-slate-400">—</span>;
  const tone = c.rx_dbm < RX_LIMIT_DBM ? "text-red-700" : c.rx_dbm < RX_LIMIT_DBM + 2 ? "text-amber-700" : "text-emerald-700";
  return (
    <span className="tabular-nums">
      <b className={tone}>{dbm(c.rx_dbm)}</b>
      {c.tx_dbm !== null && <span className="block text-xs text-slate-500">TX {dbm(c.tx_dbm)}</span>}
    </span>
  );
}

function Status({ c }: { c: CtoClient }) {
  return (
    <span className="inline-flex flex-col">
      <span className="inline-flex items-center gap-1.5 font-medium" style={{ color: STATE_COLOR[c.state] }}>
        <span className="size-2 rounded-full" style={{ background: STATE_COLOR[c.state] }} aria-hidden />
        {STATE_LABEL[c.state]}
      </span>
      {c.last_change_at && c.state !== "unknown" && (
        <span className="text-xs text-slate-500" title={dateTime(c.last_change_at)}>
          {c.state === "offline" ? "caiu" : "conectada"} {ago(c.last_change_at)}
        </span>
      )}
    </span>
  );
}

function Stat({ label, value, tone = "" }: { label: string; value: React.ReactNode; tone?: string }) {
  return (
    <div>
      <dt className="text-sm text-slate-500">{label}</dt>
      <dd className={`mt-1 text-lg font-semibold tabular-nums ${tone}`}>{value}</dd>
    </div>
  );
}

const count = (items: CtoClient[], ...states: CustomerState[]) => items.filter((c) => states.includes(c.state)).length;

/** Uma CTO: onde fica no mapa, o caminho de rede e cada cliente com sinal e estado atuais. */
export function CtoPage({ me }: { me: Me }) {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [filter, setFilter] = useState<Filter>("all");
  const [selected, setSelected] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const mapBox = useRef<HTMLDivElement>(null);
  const { data, isPending, error, dataUpdatedAt } = useQuery({
    queryKey: ["ctos", id],
    queryFn: () => api<CtoDetail>(`/ctos/${id}`),
    refetchInterval: 30_000,
  });

  if (isPending) return <Loading rows={6} />;
  if (error || !data) {
    return (
      <div className="space-y-4">
        <Crumbs items={[{ label: "CTOs", to: "/ctos" }, { label: "CTO não encontrada" }]} />
        <EmptyState title="CTO não encontrada." text="Ela pode ter sido removida." />
      </div>
    );
  }

  const t = data;
  const clients = t.clients;
  const shown = clients.filter(FILTERS.find((f) => f.key === filter)!.match);
  const withRx = clients.filter((c) => c.state !== "offline" && c.rx_dbm !== null);
  const avgRx = withRx.length ? withRx.reduce((s, c) => s + c.rx_dbm!, 0) / withRx.length : null;
  const unlocated = clients.filter((c) => c.lat === null || c.lon === null).length;

  async function remove() {
    if (!confirm(`Remover a CTO ${t.name}? Os clientes dela ficam sem CTO.`)) return;
    setBusy(true);
    try {
      await api(`/ctos/${t.id}`, { method: "DELETE" });
      qc.invalidateQueries({ queryKey: ["ctos"] });
      qc.invalidateQueries({ queryKey: ["map"] });
      navigate("/ctos");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-6">
      <div>
        <Crumbs items={[{ label: "CTOs", to: "/ctos" }, { label: `CTO ${t.name}` }]} />
        <div className="mt-3 flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-bold tracking-tight">CTO {t.name}</h1>
          <CtoBadge cto={t} />
          {t.ticket_id && (
            <Link to={`/alarms/${t.ticket_id}`} className="rounded-md bg-red-50 px-2 py-1 text-xs font-medium text-red-800 hover:underline">
              Rompimento na PON · ver chamado
            </Link>
          )}
        </div>
        <p className="mt-1 text-sm text-slate-600">
          {t.olt_id ? (
            <Link to={`/olts/${t.olt_id}`} className="font-medium text-brand-700 hover:underline">
              {t.olt_name}
            </Link>
          ) : (
            <span className="text-slate-500">OLT não informada</span>
          )}
          {t.pon && (
            <>
              {" › "}
              {t.pon_id ? (
                <Link to={`/pons/${t.pon_id}`} className="font-medium text-brand-700 hover:underline">
                  PON {t.pon}
                </Link>
              ) : (
                `PON ${t.pon}`
              )}
            </>
          )}
          {" › "}
          {t.name}
          {t.splitter && <span className="text-slate-500"> (splitter {t.splitter})</span>}
          {t.olt_id && t.pon && !t.pon_id && <span className="ml-2 text-xs text-amber-700">PON ainda não descoberta na OLT</span>}
        </p>
      </div>

      <dl className="grid gap-4 rounded-xl border border-slate-200 bg-surface p-4 sm:grid-cols-3 lg:grid-cols-5">
        <div>
          <dt className="text-sm text-slate-500">Ocupação</dt>
          <dd className="mt-1">
            <Occupancy used={t.used} ports={t.ports} />
          </dd>
        </div>
        <Stat label="Online" value={count(clients, "online", "trend", "low")} tone="text-emerald-700" />
        <Stat label="Sem serviço" value={count(clients, "offline")} tone={count(clients, "offline") ? "text-red-700" : ""} />
        <Stat
          label="Sinal baixo ou piorando"
          value={count(clients, "low", "trend")}
          tone={count(clients, "low", "trend") ? "text-amber-700" : ""}
        />
        <Stat label="Sinal médio" value={avgRx === null ? "—" : dbm(Math.round(avgRx * 100) / 100)} />
      </dl>

      <div className="grid gap-6 lg:grid-cols-3">
        <Card className="lg:col-span-2" title="Localização">
          <div className="h-96" ref={mapBox}>
            <Suspense fallback={<div className="h-full animate-pulse bg-slate-100" aria-hidden />}>
              <CtoMap cto={t} selected={selected} onSelect={setSelected} onNavigate={navigate} />
            </Suspense>
          </div>
          {unlocated > 0 && (
            <p className="border-t border-slate-200 px-4 py-2 text-xs text-slate-500">
              {unlocated} {unlocated === 1 ? "cliente sem" : "clientes sem"} coordenadas no cadastro (não aparecem no mapa).
            </p>
          )}
        </Card>
        <Card title="Dados da caixa">
          <dl className="space-y-3 p-4 text-sm">
            <div>
              <dt className="text-xs text-slate-500">Endereço</dt>
              <dd>{t.address ?? "—"}</dd>
            </div>
            {t.notes && (
              <div>
                <dt className="text-xs text-slate-500">Observações</dt>
                <dd>{t.notes}</dd>
              </div>
            )}
            <div>
              <dt className="text-xs text-slate-500">Coordenadas</dt>
              <dd className="font-mono text-xs">
                {t.lat.toFixed(6)}, {t.lon.toFixed(6)}
              </dd>
            </div>
            <div>
              <dt className="text-xs text-slate-500">Portas</dt>
              <dd>
                {t.ports} {t.splitter ? `(splitter ${t.splitter})` : ""} · {t.free} {t.free === 1 ? "livre" : "livres"}
              </dd>
            </div>
            <div className="flex flex-col gap-1 pt-1">
              <a
                className="text-sm font-medium text-brand-600 hover:underline"
                href={`https://www.google.com/maps/dir/?api=1&destination=${t.lat},${t.lon}`}
                target="_blank"
                rel="noreferrer"
              >
                Como chegar (Google Maps) ↗
              </a>
              <Link to={`/mapa?cto=${t.id}`} className="text-sm font-medium text-brand-600 hover:underline">
                Ver no mapa da rede
              </Link>
            </div>
            {me.role === "admin" && (
              <div className="pt-2">
                <Button variant="secondary" onClick={remove} disabled={busy}>
                  Remover CTO
                </Button>
              </div>
            )}
          </dl>
        </Card>
      </div>

      <Card
        title={`Clientes ligados (${clients.length})`}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <div role="group" aria-label="Filtrar clientes" className="flex gap-1">
              {FILTERS.map((f) => {
                const n = clients.filter(f.match).length;
                return (
                  <button
                    key={f.key}
                    aria-pressed={filter === f.key}
                    onClick={() => setFilter(f.key)}
                    className={`rounded-full px-2.5 py-1 text-xs font-medium ${
                      filter === f.key ? "bg-brand-600 text-white" : "bg-slate-100 text-slate-700 hover:bg-slate-200"
                    }`}
                  >
                    {f.label} ({n})
                  </button>
                );
              })}
            </div>
            <span className="text-xs text-slate-500">atualizado {ago(new Date(dataUpdatedAt).toISOString())}</span>
          </div>
        }
      >
        {clients.length === 0 ? (
          <EmptyState
            title="Nenhum cliente ligado nesta CTO."
            text="Ligue os clientes à CTO com as colunas cto e porta no CSV de Clientes."
          />
        ) : shown.length === 0 ? (
          <p className="p-4 text-sm text-slate-500">Nenhum cliente neste filtro.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="border-b border-slate-200 bg-slate-50">
                <tr>
                  <th className={th}>Porta</th>
                  <th className={th}>Cliente</th>
                  <th className={th}>ONU</th>
                  <th className={th}>Status</th>
                  <th className={th}>Sinal (RX)</th>
                  <th className={th}>Quedas 7 dias</th>
                  <th className={th}>Última leitura</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {shown.map((c) => (
                  <tr
                    key={c.id}
                    className={`cursor-pointer hover:bg-slate-50 ${selected === c.id ? "bg-brand-50" : ""}`}
                    onClick={() => {
                      setSelected(c.id);
                      // mostra o cliente no mapa (rola só o necessário para o mapa aparecer)
                      mapBox.current?.scrollIntoView?.({ block: "nearest", behavior: "smooth" });
                    }}
                    title={c.lat === null ? "sem coordenadas no cadastro" : "mostrar no mapa"}
                  >
                    <td className={`${td} font-mono`}>{c.port ?? <span className="text-slate-400">?</span>}</td>
                    <td className={td}>
                      <p className="font-medium">{c.name}</p>
                      <p className="text-xs text-slate-500">{[c.address, c.phone].filter(Boolean).join(" · ") || "—"}</p>
                    </td>
                    <td className={td}>
                      {c.onu_id ? (
                        <Link
                          to={`/onus/${c.onu_id}`}
                          className="font-mono text-xs text-brand-700 hover:underline"
                          onClick={(e) => e.stopPropagation()}
                        >
                          {c.serial}
                        </Link>
                      ) : (
                        <span className="font-mono text-xs text-slate-500" title="nenhuma ONU com este serial nas OLTs">
                          {c.serial}
                        </span>
                      )}
                    </td>
                    <td className={td}>
                      <Status c={c} />
                      {c.ticket_id && (
                        <Link
                          to={`/alarms/${c.ticket_id}`}
                          className="block text-xs font-medium text-brand-600 hover:underline"
                          onClick={(e) => e.stopPropagation()}
                        >
                          ver chamado
                        </Link>
                      )}
                    </td>
                    <td className={td}>
                      <Signal c={c} />
                    </td>
                    <td className={td}>
                      <span className={`tabular-nums ${c.drops_7d >= 3 ? "font-semibold text-red-700" : c.drops_7d ? "text-amber-700" : "text-slate-500"}`}>
                        {c.drops_7d}
                      </span>
                      {c.drops_7d > 0 && <span className="block text-xs text-slate-500">última: {dropCause(c.last_cause)}</span>}
                    </td>
                    <td className={`${td} text-xs text-slate-500`} title={dateTime(c.last_seen_at)}>
                      {c.last_seen_at ? ago(c.last_seen_at) : "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Card title="Portas">
        <div className="space-y-4 p-4">
          <ul className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-8">
            {t.port_map.map((p) => (
              <PortCell key={p.port} p={p} />
            ))}
          </ul>
          {t.without_port.length > 0 && (
            <div>
              <p className="mb-1 text-xs font-medium text-slate-500">Ligados nesta CTO sem porta informada</p>
              <ul className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-8">
                {t.without_port.map((p) => (
                  <PortCell key={p.customer_id} p={p} />
                ))}
              </ul>
            </div>
          )}
        </div>
      </Card>
    </div>
  );
}
