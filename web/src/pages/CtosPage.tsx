import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type ChangeEvent } from "react";
import { Link, Navigate, useNavigate, useSearchParams } from "react-router";
import { api, ApiError, query, type Cto, type CtoImportResult, type CtoPage, type CtoPort, type Me } from "../api";
import { Button, Card, EmptyState, inputClass, Loading, Pager, td, th } from "../components/ui";
import { CTO_COLOR, CTO_LABEL, STATE_COLOR, STATE_LABEL } from "../mapStates";

const LIMIT = 100;

const TEMPLATE =
  "nome;olt;pon;splitter;portas;latitude;longitude;endereco;observacoes\n" +
  "CTO-CEN-001;olt-centro;0/1/0;1:8;8;-22.2140;-49.9460;Rua Paraná, 1200;poste 34\n";

function download(name: string, text: string) {
  const url = URL.createObjectURL(new Blob(["﻿" + text], { type: "text/csv;charset=utf-8" }));
  const a = Object.assign(document.createElement("a"), { href: url, download: name });
  a.click();
  URL.revokeObjectURL(url);
}

export function CtoBadge({ cto }: { cto: Cto }) {
  return (
    <span className="inline-flex items-center gap-1.5 text-xs font-medium">
      <span className="size-2 rotate-45 rounded-[1px]" style={{ background: CTO_COLOR[cto.state] }} aria-hidden />
      {CTO_LABEL[cto.state]}
      {cto.offline > 0 && cto.state !== "down" && <span className="text-slate-500">({cto.offline} sem serviço)</span>}
    </span>
  );
}

/** Barra de ocupação: verde com folga, laranja quase cheia, vermelha cheia. */
export function Occupancy({ used, ports }: { used: number; ports: number }) {
  const pct = ports ? Math.min(100, (100 * used) / ports) : 0;
  const color = pct >= 100 ? "bg-red-500" : pct >= 75 ? "bg-amber-500" : "bg-emerald-500";
  return (
    <div className="min-w-28">
      <p className="text-xs tabular-nums">
        <b>{used}</b>/{ports} · <span className={pct >= 100 ? "text-red-700" : "text-emerald-700"}>{Math.max(ports - used, 0)} {ports - used === 1 ? "livre" : "livres"}</span>
      </p>
      <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-slate-200" aria-hidden>
        <div className={`h-full rounded-full ${color}`} style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
}

function Importer({ onDone }: { onDone: () => void }) {
  const [result, setResult] = useState<CtoImportResult | null>(null);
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
      setResult(await api<CtoImportResult>("/ctos/import", { method: "POST", body: { csv: await file.text() } }));
      onDone();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "não foi possível importar");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title="Importar CTOs">
      <div className="space-y-3 p-4 text-sm">
        <p className="text-slate-600">
          CSV com uma linha por CTO. Obrigatórios: <b>nome</b>, <b>latitude</b> e <b>longitude</b>. Opcionais: OLT e PON de onde ela sai
          (nomes como no cadastro), splitter, número de portas (sem ele, vem do splitter: 1:8 = 8), endereço e observações. Quem já existe
          (mesmo nome) é atualizado. Depois, ligue os clientes às CTOs com as colunas <b>cto</b> e <b>porta</b> no CSV de{" "}
          <Link to="/clientes" className="font-medium text-brand-600 hover:underline">
            Clientes
          </Link>
          .
        </p>
        <div className="flex flex-wrap items-center gap-3">
          <label
            className={`inline-flex cursor-pointer rounded-md bg-brand-600 px-3 py-2 font-medium text-white hover:bg-brand-800 ${busy ? "opacity-60" : ""}`}
          >
            {busy ? "Importando…" : "Escolher arquivo CSV"}
            <input type="file" accept=".csv,text/csv" className="sr-only" onChange={pick} disabled={busy} aria-label="Arquivo CSV de CTOs" />
          </label>
          <Button variant="secondary" onClick={() => download("modelo-ctos-lumio.csv", TEMPLATE)}>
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
              {result.created} {result.created === 1 ? "CTO nova" : "CTOs novas"}, {result.updated} atualizadas.
              {result.unmatched_olts > 0 && ` ${result.unmatched_olts} com OLT que não está cadastrada (ficaram sem OLT).`}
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

export function PortCell({ p }: { p: CtoPort }) {
  const color = p.state ? STATE_COLOR[p.state] : undefined;
  return (
    <li
      className={`rounded-lg border px-2.5 py-2 text-xs ${p.customer_id ? "border-slate-200 bg-surface" : "border-dashed border-slate-300 text-slate-400"}`}
    >
      <p className="flex items-center justify-between font-mono text-[11px] text-slate-500">
        porta {p.port || "?"}
        {color && <span className="size-2 rounded-full" style={{ background: color }} title={STATE_LABEL[p.state!]} aria-hidden />}
      </p>
      {p.customer_id ? (
        <>
          <p className="mt-0.5 truncate font-medium text-slate-800" title={p.customer_name ?? ""}>
            {p.customer_name}
          </p>
          {p.onu_id ? (
            <Link to={`/onus/${p.onu_id}`} className="font-mono text-[11px] text-brand-700 hover:underline">
              {p.serial}
            </Link>
          ) : (
            <span className="font-mono text-[11px] text-slate-500">{p.serial}</span>
          )}
        </>
      ) : (
        <p className="mt-0.5 font-medium">livre</p>
      )}
    </li>
  );
}

export function CtosPage({ me }: { me: Me }) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const q = params.get("q") ?? "";
  const legacy = params.get("cto"); // links antigos (/ctos?cto=...) abrem a página da CTO
  const [text, setText] = useState(q);
  const offset = Number(params.get("offset") ?? 0);
  // em páginas: a Way tem 27 mil CTOs, e a lista inteira (9 MB, uma linha por CTO) travava a tela
  const { data, isPending } = useQuery({
    queryKey: ["ctos", "list", q, offset],
    queryFn: () => api<CtoPage>(`/ctos${query({ q: q || null, limit: LIMIT, offset })}`),
    refetchInterval: 30_000,
    placeholderData: (prev) => prev,
  });

  function update(changes: Record<string, string | null>) {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(changes)) {
      if (v === null || v === "") next.delete(k);
      else next.set(k, v);
    }
    if (!("offset" in changes)) next.delete("offset"); // nova busca: volta à primeira página
    setParams(next);
  }

  const items = data?.items ?? [];
  if (legacy) return <Navigate to={`/ctos/${legacy}`} replace />;
  const totals = data?.totals ?? { ctos: 0, ports: 0, used: 0, full: 0, down: 0 };
  const { full, down } = totals;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-sm text-slate-500">Rede</p>
          <h1 className="text-2xl font-bold tracking-tight">CTOs</h1>
          <p className="text-sm text-slate-500">
            Caixas de terminação: de qual OLT e PON saem e as portas livres. Clique numa CTO para ver onde ela fica e o sinal de cada cliente.
          </p>
        </div>
        <Link to="/mapa" className="text-sm font-medium text-brand-600 hover:underline">
          Viabilidade no mapa →
        </Link>
      </div>

      {items.length > 0 && (
        <dl className="grid gap-4 rounded-xl border border-slate-200 bg-surface p-4 sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <dt className="text-sm text-slate-500">CTOs</dt>
            <dd className="mt-1 text-lg font-semibold tabular-nums">{totals.ctos.toLocaleString("pt-BR")}</dd>
          </div>
          <div>
            <dt className="text-sm text-slate-500">Portas livres</dt>
            <dd className="mt-1 text-lg font-semibold text-emerald-700 tabular-nums">
              {Math.max(totals.ports - totals.used, 0).toLocaleString("pt-BR")}{" "}
              <span className="text-sm font-normal text-slate-500">de {totals.ports.toLocaleString("pt-BR")}</span>
            </dd>
          </div>
          <div>
            <dt className="text-sm text-slate-500">CTOs cheias</dt>
            <dd className={`mt-1 text-lg font-semibold tabular-nums ${full ? "text-amber-700" : ""}`}>{full}</dd>
          </div>
          <div>
            <dt className="text-sm text-slate-500">Sem serviço agora</dt>
            <dd className={`mt-1 text-lg font-semibold tabular-nums ${down ? "text-red-700" : ""}`}>{down}</dd>
          </div>
        </dl>
      )}

      {me.role === "admin" && (
        <Importer
          onDone={() => {
            qc.invalidateQueries({ queryKey: ["ctos"] });
            qc.invalidateQueries({ queryKey: ["map"] });
          }}
        />
      )}

      <form
        className="flex flex-wrap items-center gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          update({ q: text.trim() || null });
        }}
      >
        <input
          className={`${inputClass} max-w-sm`}
          placeholder="Nome ou endereço da CTO"
          value={text}
          onChange={(e) => setText(e.target.value)}
          aria-label="Buscar CTO"
        />
        <Button type="submit" variant="secondary">
          Buscar
        </Button>
      </form>

      <Card>
        {isPending ? (
          <Loading rows={6} />
        ) : items.length === 0 ? (
          q ? (
            <EmptyState icon="search" title="Nenhuma CTO encontrada." text="Tente outro nome ou endereço." />
          ) : (
            <EmptyState
              title="Nenhuma CTO cadastrada ainda."
              text="Importe as CTOs em CSV (nome, OLT, PON, splitter, latitude e longitude) para ver o caminho de cada cliente e as portas livres."
            />
          )
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="border-b border-slate-200 bg-slate-50">
                <tr>
                  <th className={th}>CTO</th>
                  <th className={th}>OLT · PON</th>
                  <th className={th}>Splitter</th>
                  <th className={th}>Ocupação</th>
                  <th className={th}>Estado</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {items.map((t) => (
                  <tr
                    key={t.id}
                    className="cursor-pointer hover:bg-slate-50"
                    onClick={() => navigate(`/ctos/${t.id}`)}
                  >
                    <td className={td}>
                      <Link to={`/ctos/${t.id}`} className="font-medium text-brand-700 hover:underline" onClick={(e) => e.stopPropagation()}>
                        {t.name}
                      </Link>
                      {t.address && <p className="text-xs text-slate-500">{t.address}</p>}
                    </td>
                    <td className={td}>
                      {t.olt_name ? `${t.olt_name}${t.pon ? ` · PON ${t.pon}` : ""}` : <span className="text-slate-400">—</span>}
                    </td>
                    <td className={td}>{t.splitter ?? "—"}</td>
                    <td className={td}>
                      <Occupancy used={t.used} ports={t.ports} />
                    </td>
                    <td className={td}>
                      <CtoBadge cto={t} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <Pager total={data?.total ?? 0} limit={LIMIT} offset={offset} onChange={(o) => update({ offset: String(o) })} />
          </div>
        )}
      </Card>
    </div>
  );
}
