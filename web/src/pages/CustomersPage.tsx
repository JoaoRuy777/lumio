import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type ChangeEvent } from "react";
import { Link, useSearchParams } from "react-router";
import {
  api,
  ApiError,
  query,
  type Customer,
  type CustomerState,
  type ErpLookup,
  type ImportResult,
  type Me,
  type Page,
} from "../api";
import { STATE_COLOR, STATE_LABEL } from "../mapStates";
import { OnuSignal } from "../components/OnuSignal";
import { Button, Card, EmptyState, inputClass, Loading, Pager, td, th } from "../components/ui";
import { dbm } from "../format";

const LIMIT = 50;
const TEMPLATE =
  "serial;codigo;nome;telefone;endereco;bairro;cidade;plano;latitude;longitude;cto;porta\n" +
  "HWTC0877432D;C10009;Maria Souza;(14) 99999-0000;Rua das Palmeiras, 120;Centro;Marília;500 Mega;-22.2140;-49.9460;CTO-CEN-001;3\n";

function StateDot({ state }: { state: CustomerState }) {
  return (
    <span className="inline-flex items-center gap-1.5 text-xs font-medium">
      <span className="size-2 rounded-full" style={{ background: STATE_COLOR[state] }} aria-hidden />
      {STATE_LABEL[state]}
    </span>
  );
}

/** Onde o ERP diz que o cliente está, quando é diferente da posição coletada. */
function ErpDiff({ c }: { c: Customer }) {
  if (!c.erp_diff) return null;
  const where = [c.erp_diff === "olt" ? c.erp_olt : null, c.erp_slot != null && c.erp_pon != null ? `PON ${c.erp_slot}/${c.erp_pon}` : null]
    .filter(Boolean)
    .join(" · ");
  return (
    <p
      className="mt-1 inline-block rounded bg-amber-50 px-1.5 py-0.5 text-xs font-medium text-amber-800"
      title="O cadastro do ERP não bate com onde a ONU foi encontrada na rede. Atualize o ERP."
    >
      ERP diz: {where || c.erp_olt}
    </p>
  );
}

/** "Consultar no ERP": busca a conexão pelo PPPoE na hora (MAC, serial, OLT, slot e porta; nunca senhas). */
function ErpLookupButton({ customerId }: { customerId: string }) {
  const [state, setState] = useState<{ busy: boolean; result?: ErpLookup; error?: string }>({ busy: false });

  async function run() {
    setState({ busy: true });
    try {
      setState({ busy: false, result: await api<ErpLookup>(`/erp-integration/lookup/${customerId}`) });
    } catch (err) {
      setState({ busy: false, error: err instanceof ApiError ? err.message : "não foi possível consultar o ERP" });
    }
  }

  return (
    <div className="mt-1">
      <button type="button" onClick={run} disabled={state.busy} className="text-xs font-medium text-brand-600 hover:underline disabled:opacity-60">
        {state.busy ? "Consultando…" : state.result || state.error ? "Consultar de novo" : "Consultar no ERP"}
      </button>
      {state.error && (
        <p role="alert" className="text-xs text-red-700">
          {state.error}
        </p>
      )}
      {state.result && (
        <div role="status" className="mt-1 rounded bg-slate-50 px-2 py-1 text-xs text-slate-700">
          {state.result.connections.length === 0 ? (
            <p>O ERP não encontrou conexão com esse PPPoE.</p>
          ) : (
            state.result.connections.map((x, i) => (
              <dl key={String(x.id ?? i)} className="grid grid-cols-[auto_1fr] gap-x-2">
                <dt className="text-slate-500">MAC</dt>
                <dd className="font-mono">{x.mac ?? "—"}</dd>
                <dt className="text-slate-500">Serial</dt>
                <dd className="font-mono">{x.serial ?? "—"}</dd>
                <dt className="text-slate-500">OLT</dt>
                <dd>
                  {x.olt_code ?? "—"}
                  {x.slot != null && x.pon != null ? ` · PON ${x.slot}/${x.pon}` : ""}
                </dd>
                {x.ip && (
                  <>
                    <dt className="text-slate-500">IP</dt>
                    <dd className="font-mono">{x.ip}</dd>
                  </>
                )}
              </dl>
            ))
          )}
        </div>
      )}
    </div>
  );
}

function Importer({ onDone }: { onDone: () => void }) {
  const [result, setResult] = useState<ImportResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function pick(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      setResult(await api<ImportResult>("/customers/import", { method: "POST", body: { csv: await file.text() } }));
      onDone();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "não foi possível importar");
    } finally {
      setBusy(false);
    }
  }

  function template() {
    const url = URL.createObjectURL(new Blob(["﻿" + TEMPLATE], { type: "text/csv;charset=utf-8" }));
    const a = Object.assign(document.createElement("a"), { href: url, download: "modelo-clientes-lumio.csv" });
    a.click();
    URL.revokeObjectURL(url);
  }

  return (
    <Card title="Importar clientes">
      <div className="space-y-3 p-4 text-sm">
        <p className="text-slate-600">
          CSV com uma linha por cliente. Obrigatórios: <b>serial</b> da ONU e <b>nome</b> (o nome só para cliente novo). Opcionais: código, telefone, endereço, bairro,
          cidade, plano, latitude e longitude (para o mapa), e <b>cto</b> e <b>porta</b> onde o drop está ligado (cadastre as{" "}
          <Link to="/ctos" className="font-medium text-brand-600 hover:underline">
            CTOs
          </Link>{" "}
          antes). Separador ";" ou ","; de quem já existe (mesmo serial), só mudam as colunas que estão no arquivo: um CSV só com{" "}
          <b>serial;telefone</b> completa os telefones sem mexer no resto.
        </p>
        <div className="flex flex-wrap items-center gap-3">
          <label
            className={`inline-flex cursor-pointer rounded-md bg-brand-600 px-3 py-2 font-medium text-white hover:bg-brand-800 ${busy ? "opacity-60" : ""}`}
          >
            {busy ? "Importando…" : "Escolher arquivo CSV"}
            <input
              type="file"
              accept=".csv,text/csv"
              className="sr-only"
              onChange={pick}
              disabled={busy}
              aria-label="Arquivo CSV de clientes"
            />
          </label>
          <Button variant="secondary" onClick={template}>
            Baixar modelo
          </Button>
        </div>
        {error && (
          <p role="alert" className="rounded-md bg-red-50 px-3 py-2 text-red-700">
            {error}
          </p>
        )}
        {result && (
          <div role="status" className="rounded-md bg-emerald-50 px-3 py-2 text-emerald-800">
            <p>
              {result.created} {result.created === 1 ? "cliente novo" : "clientes novos"}, {result.updated} atualizados.
              {result.unmatched > 0 && ` ${result.unmatched} ainda sem ONU com o serial informado (aparecem como "sem dados da ONU").`}
            </p>
            {result.errors.length > 0 && (
              <ul className="mt-1 list-inside list-disc text-amber-800">
                {result.errors.slice(0, 5).map((e) => (
                  <li key={e.line}>
                    linha {e.line}: {e.error}
                  </li>
                ))}
                {result.errors.length > 5 && <li>e mais {result.errors.length - 5} linhas com erro</li>}
              </ul>
            )}
          </div>
        )}
      </div>
    </Card>
  );
}

export function CustomersPage({ me }: { me: Me }) {
  const qc = useQueryClient();
  const [params, setParams] = useSearchParams();
  const q = params.get("q") ?? "";
  const state = (params.get("state") as CustomerState | null) ?? null;
  const erpDiff = params.get("erp_diff") === "1";
  const offset = Number(params.get("offset") ?? 0);
  const [text, setText] = useState(q);

  const { data, isPending } = useQuery({
    queryKey: ["customers", q, state, erpDiff, offset],
    queryFn: () =>
      api<Page<Customer>>(`/customers${query({ q: q || null, state, erp_diff: erpDiff ? "true" : null, limit: LIMIT, offset })}`),
  });

  function update(changes: Record<string, string | null>) {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(changes)) {
      if (v === null || v === "") next.delete(k);
      else next.set(k, v);
    }
    if (!("offset" in changes)) next.delete("offset");
    setParams(next);
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-sm text-slate-500">Atendimento</p>
          <h1 className="text-2xl font-bold tracking-tight">Clientes</h1>
          <p className="text-sm text-slate-500">Ligados às ONUs pelo serial. Alarmes, e-mails e o mapa mostram quem foi afetado.</p>
        </div>
        <Link to="/mapa" className="text-sm font-medium text-brand-600 hover:underline">
          Ver no mapa →
        </Link>
      </div>

      {me.role === "admin" && <Importer onDone={() => qc.invalidateQueries({ queryKey: ["customers"] })} />}

      <form
        className="flex flex-wrap items-center gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          update({ q: text.trim() || null });
        }}
      >
        <input
          className={`${inputClass} max-w-sm`}
          placeholder="Nome, código, serial, PPPoE, endereço ou bairro"
          value={text}
          onChange={(e) => setText(e.target.value)}
          aria-label="Buscar cliente"
        />
        <select
          className={`${inputClass} w-auto`}
          value={state ?? ""}
          onChange={(e) => update({ state: e.target.value || null })}
          aria-label="Estado"
        >
          <option value="">Todos os estados</option>
          {(Object.keys(STATE_LABEL) as CustomerState[]).map((s) => (
            <option key={s} value={s}>
              {STATE_LABEL[s]}
            </option>
          ))}
        </select>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={erpDiff} onChange={(e) => update({ erp_diff: e.target.checked ? "1" : null })} />
          Só cadastro diferente do ERP
        </label>
        <Button type="submit" variant="secondary">
          Buscar
        </Button>
      </form>

      <Card>
        {isPending ? (
          <Loading rows={6} />
        ) : !data?.items.length ? (
          erpDiff && !q && !state ? (
            <EmptyState
              icon="search"
              title="Nenhum cadastro diferente da rede."
              text="Para comparar, a ONU precisa estar coletada e a OLT precisa ter o mesmo nome do ERP (ou o nome do ERP em OLTs → Editar)."
            />
          ) : q || state || erpDiff ? (
            <EmptyState icon="search" title="Nenhum cliente encontrado." text="Tente outro nome, código, serial, PPPoE ou bairro." />
          ) : (
            <EmptyState
              title="Nenhum cliente importado ainda."
              text="Importe a base em CSV (serial, nome, telefone, endereço, latitude e longitude) para ver quem cada alarme afeta."
            />
          )
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="border-b border-slate-200 bg-slate-50">
                  <tr>
                    <th className={th}>Cliente</th>
                    <th className={th}>Endereço</th>
                    <th className={th}>Telefone</th>
                    <th className={th}>ONU</th>
                    <th className={th}>Situação</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {data.items.map((c) => (
                    <tr key={c.id}>
                      <td className={td}>
                        <p className="font-medium">{c.name}</p>
                        <p className="text-xs text-slate-500">{[c.code, c.plan].filter(Boolean).join(" · ")}</p>
                        {c.pppoe && (
                          <p className="text-xs text-slate-500">
                            PPPoE <span className="font-mono">{c.pppoe}</span>
                          </p>
                        )}
                        {c.pppoe && <ErpLookupButton customerId={c.id} />}
                      </td>
                      <td className={td}>
                        <p>{c.address ?? "—"}</p>
                        <p className="text-xs text-slate-500">{[c.district, c.city].filter(Boolean).join(" · ")}</p>
                      </td>
                      <td className={`${td} whitespace-nowrap`}>{c.phone ?? "—"}</td>
                      <td className={td}>
                        {c.onu_id ? (
                          <Link to={`/onus/${c.onu_id}`} className="font-mono text-xs font-medium text-brand-700 hover:underline">
                            {c.serial}
                          </Link>
                        ) : (
                          <span className="font-mono text-xs text-slate-500">{c.serial}</span>
                        )}
                        {c.olt_name && (
                          <p className="text-xs text-slate-500">
                            {c.olt_name} · PON {c.pon} · ONU {c.onu_index}
                          </p>
                        )}
                        {c.cto_id && (
                          <Link to={`/ctos/${c.cto_id}`} className="block text-xs text-slate-500 hover:underline">
                            CTO {c.cto_name}
                            {c.cto_port ? ` · porta ${c.cto_port}` : ""}
                          </Link>
                        )}
                        <ErpDiff c={c} />
                      </td>
                      <td className={td}>
                        <StateDot state={c.state} />
                        {c.rx_dbm !== null && c.state !== "offline" && <p className="text-xs text-slate-500">{dbm(c.rx_dbm)}</p>}
                        {c.onu_id && <OnuSignal onuId={c.onu_id} compact />}
                        {c.ticket_id && (
                          <Link to={`/alarms/${c.ticket_id}`} className="text-xs font-medium text-brand-600 hover:underline">
                            ver chamado
                          </Link>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pager total={data.total} limit={LIMIT} offset={offset} onChange={(o) => update({ offset: String(o) })} />
          </>
        )}
      </Card>
    </div>
  );
}
