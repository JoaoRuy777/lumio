import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type ChangeEvent } from "react";
import { Link, useSearchParams } from "react-router";
import { api, ApiError, query, type Cto, type CtoDetail, type CtoImportResult, type CtoPort, type Me } from "../api";
import { Button, Card, EmptyState, inputClass, Loading, td, th } from "../components/ui";
import { CTO_COLOR, CTO_LABEL, STATE_COLOR, STATE_LABEL } from "../mapStates";

const TEMPLATE =
  "nome;olt;pon;splitter;portas;latitude;longitude;endereco;observacoes\n" +
  "CTO-CEN-001;olt-centro;0/1/0;1:8;8;-22.2140;-49.9460;Rua Paraná, 1200;poste 34\n";

function download(name: string, text: string) {
  const url = URL.createObjectURL(new Blob(["﻿" + text], { type: "text/csv;charset=utf-8" }));
  const a = Object.assign(document.createElement("a"), { href: url, download: name });
  a.click();
  URL.revokeObjectURL(url);
}

function CtoBadge({ cto }: { cto: Cto }) {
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
        <b>{used}</b>/{ports} · <span className={pct >= 100 ? "text-red-700" : "text-emerald-700"}>{Math.max(ports - used, 0)} livres</span>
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

function PortCell({ p }: { p: CtoPort }) {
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

function CtoPanel({ id, me, onClose, onDeleted }: { id: string; me: Me; onClose: () => void; onDeleted: () => void }) {
  const { data, isPending, error } = useQuery({
    queryKey: ["ctos", id],
    queryFn: () => api<CtoDetail>(`/ctos/${id}`),
    refetchInterval: 30_000,
  });
  const [busy, setBusy] = useState(false);

  async function remove() {
    if (!data || !confirm(`Remover a CTO ${data.name}? Os clientes dela ficam sem CTO.`)) return;
    setBusy(true);
    try {
      await api(`/ctos/${id}`, { method: "DELETE" });
      onDeleted();
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card
      title={data ? `CTO ${data.name}` : "CTO"}
      actions={
        <button className="rounded-md p-1 text-slate-500 hover:bg-slate-100" onClick={onClose} aria-label="Fechar">
          ✕
        </button>
      }
    >
      {isPending ? (
        <Loading rows={3} />
      ) : error || !data ? (
        <p className="p-4 text-sm text-red-700">CTO não encontrada.</p>
      ) : (
        <div className="space-y-4 p-4 text-sm">
          <div className="flex flex-wrap items-start gap-6">
            <div>
              <p className="text-xs text-slate-500">Caminho</p>
              <p className="font-medium">
                {data.olt_id ? (
                  <Link to={`/olts/${data.olt_id}`} className="text-brand-700 hover:underline">
                    {data.olt_name}
                  </Link>
                ) : (
                  <span className="text-slate-500">OLT não informada</span>
                )}
                {data.pon && ` › PON ${data.pon}`} › {data.name}
                {data.splitter && <span className="text-slate-500"> (splitter {data.splitter})</span>}
              </p>
              {data.olt_id && data.pon && !data.pon_id && <p className="text-xs text-amber-700">PON ainda não descoberta na OLT</p>}
            </div>
            <div>
              <p className="text-xs text-slate-500">Estado</p>
              <CtoBadge cto={data} />
              {data.ticket_id && (
                <Link to={`/alarms/${data.ticket_id}`} className="ml-2 text-xs font-medium text-brand-600 hover:underline">
                  ver chamado
                </Link>
              )}
            </div>
            <div>
              <p className="text-xs text-slate-500">Ocupação</p>
              <Occupancy used={data.used} ports={data.ports} />
            </div>
            {(data.address || data.notes) && (
              <div>
                <p className="text-xs text-slate-500">Local</p>
                <p>{[data.address, data.notes].filter(Boolean).join(" · ")}</p>
              </div>
            )}
            <a
              className="ml-auto text-xs font-medium text-brand-600 hover:underline"
              href={`https://www.openstreetmap.org/?mlat=${data.lat}&mlon=${data.lon}#map=19/${data.lat}/${data.lon}`}
              target="_blank"
              rel="noreferrer"
            >
              abrir localização ↗
            </a>
          </div>
          <ul className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-8">
            {data.port_map.map((p) => (
              <PortCell key={p.port} p={p} />
            ))}
          </ul>
          {data.without_port.length > 0 && (
            <div>
              <p className="mb-1 text-xs font-medium text-slate-500">Ligados nesta CTO sem porta informada</p>
              <ul className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-8">
                {data.without_port.map((p) => (
                  <PortCell key={p.customer_id} p={p} />
                ))}
              </ul>
            </div>
          )}
          {me.role === "admin" && (
            <div className="flex justify-end">
              <Button variant="secondary" onClick={remove} disabled={busy}>
                Remover CTO
              </Button>
            </div>
          )}
        </div>
      )}
    </Card>
  );
}

export function CtosPage({ me }: { me: Me }) {
  const qc = useQueryClient();
  const [params, setParams] = useSearchParams();
  const q = params.get("q") ?? "";
  const selected = params.get("cto");
  const [text, setText] = useState(q);
  const { data, isPending } = useQuery({
    queryKey: ["ctos", "list", q],
    queryFn: () => api<Cto[]>(`/ctos${query({ q: q || null })}`),
    refetchInterval: 30_000,
  });

  function update(changes: Record<string, string | null>) {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(changes)) {
      if (v === null || v === "") next.delete(k);
      else next.set(k, v);
    }
    setParams(next);
  }

  const items = data ?? [];
  const total = items.reduce((a, t) => ({ ports: a.ports + t.ports, used: a.used + t.used }), { ports: 0, used: 0 });
  const full = items.filter((t) => t.free === 0).length;
  const down = items.filter((t) => t.state === "down").length;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-sm text-slate-500">Rede</p>
          <h1 className="text-2xl font-bold tracking-tight">CTOs</h1>
          <p className="text-sm text-slate-500">
            Caixas de terminação: de qual OLT e PON saem, portas livres e quem está ligado em cada porta.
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
            <dd className="mt-1 text-lg font-semibold tabular-nums">{items.length}</dd>
          </div>
          <div>
            <dt className="text-sm text-slate-500">Portas livres</dt>
            <dd className="mt-1 text-lg font-semibold text-emerald-700 tabular-nums">
              {total.ports - total.used} <span className="text-sm font-normal text-slate-500">de {total.ports}</span>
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

      {selected && (
        <CtoPanel
          id={selected}
          me={me}
          onClose={() => update({ cto: null })}
          onDeleted={() => {
            update({ cto: null });
            qc.invalidateQueries({ queryKey: ["ctos"] });
            qc.invalidateQueries({ queryKey: ["map"] });
          }}
        />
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
                    className={`cursor-pointer hover:bg-slate-50 ${selected === t.id ? "bg-brand-50" : ""}`}
                    onClick={() => update({ cto: t.id })}
                  >
                    <td className={td}>
                      <button className="font-medium text-brand-700 hover:underline" onClick={() => update({ cto: t.id })}>
                        {t.name}
                      </button>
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
          </div>
        )}
      </Card>
    </div>
  );
}
