import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import {
  api,
  ApiError,
  downloadFile,
  type AlarmKind,
  type CustomCatalog,
  type CustomColumn,
  type CustomColumnKind,
  type CustomReportDef,
  type CustomReportResult,
  type SavedCustomReport,
  type Severity,
} from "../api";
import { Crumbs } from "../components/Crumbs";
import { Button, Card, inputClass, Loading, td, th } from "../components/ui";
import { dateTime, dbm } from "../format";
import { periodParams } from "./ReportsPage";

type Preset = "1" | "7" | "30" | "custom";

const PRESETS: [Preset, string][] = [
  ["1", "24 horas"],
  ["7", "7 dias"],
  ["30", "30 dias"],
  ["custom", "Escolher datas"],
];

const nf = new Intl.NumberFormat("pt-BR", { maximumFractionDigits: 3 });

/** Valor da prévia no formato da tela (a planilha leva o número puro). */
export function cellText(v: string | number | boolean | null, kind: CustomColumnKind): string {
  if (v === null || v === "") return "—";
  if (kind === "bool" || typeof v === "boolean") return v ? "Sim" : "Não";
  if (kind === "datetime") return dateTime(String(v));
  if (kind === "dbm") return dbm(Number(v));
  if (kind === "pct") return `${nf.format(Number(v))} %`;
  if (typeof v === "number") return nf.format(v);
  return String(v);
}

function isoDay(d: Date) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function defaults(catalog: CustomCatalog, dataset: CustomReportDef["dataset"]): CustomReportDef {
  const ds = catalog.datasets.find((d) => d.key === dataset)!;
  return { dataset, columns: ds.columns.filter((c) => c.default).map((c) => c.key), olt_ids: [], sort: ds.default_sort, desc: false };
}

/** Monta um relatório escolhendo o que listar, as colunas, as OLTs e os filtros; baixa em Excel ou CSV e salva como modelo. */
export function CustomReportPage() {
  const catalog = useQuery({ queryKey: ["custom-report", "catalog"], queryFn: () => api<CustomCatalog>("/reports/custom/catalog") });
  if (!catalog.data) return <Loading rows={6} />;
  return <Builder catalog={catalog.data} />;
}

function Builder({ catalog }: { catalog: CustomCatalog }) {
  const qc = useQueryClient();
  const today = new Date();
  const [def, setDef] = useState<CustomReportDef>(() => defaults(catalog, "onus"));
  const [preset, setPreset] = useState<Preset>("7");
  const [start, setStart] = useState(isoDay(new Date(today.getTime() - 7 * 86_400_000)));
  const [end, setEnd] = useState(isoDay(today));
  const [anchor, setAnchor] = useState(() => new Date());
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<"xlsx" | "csv" | null>(null);
  const [savedId, setSavedId] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [notice, setNotice] = useState<string | null>(null);

  const ds = catalog.datasets.find((d) => d.key === def.dataset)!;
  const byKey = useMemo(() => new Map(ds.columns.map((c) => [c.key, c])), [ds]);
  const usesPeriod = ds.uses_period || def.columns.some((k) => byKey.get(k)?.period);
  const period = periodParams(preset, start, end, anchor);
  const has = (f: string) => ds.filters.includes(f as never);

  // texto digitado (cidade, busca) só vai para a prévia depois de uma pausa
  const [typed, setTyped] = useState({ city: "", q: "" });
  useEffect(() => {
    const city = typed.city.trim() || null;
    const q = typed.q.trim() || null;
    const t = setTimeout(() => setDef((d) => ((d.city ?? null) === city && (d.q ?? null) === q ? d : { ...d, city, q })), 400);
    return () => clearTimeout(t);
  }, [typed]);

  const runBody = period ? { ...def, period_days: preset === "custom" ? null : Number(preset), ...period } : null;
  const preview = useQuery({
    queryKey: ["custom-report", "run", runBody],
    queryFn: () => api<CustomReportResult>("/reports/custom/run", { method: "POST", body: { ...runBody, format: "json" } }),
    enabled: runBody !== null && def.columns.length > 0,
    placeholderData: keepPreviousData,
  });

  const saved = useQuery({ queryKey: ["custom-report", "saved"], queryFn: () => api<SavedCustomReport[]>("/reports/custom/saved") });

  const set = (patch: Partial<CustomReportDef>) => {
    setNotice(null);
    setDef((d) => ({ ...d, ...patch }));
  };

  function chooseDataset(key: CustomReportDef["dataset"]) {
    setTyped({ city: "", q: "" });
    setSavedId(null);
    setNotice(null);
    setDef({ ...defaults(catalog, key), olt_ids: def.olt_ids });
  }

  function toggleColumn(key: string) {
    set({ columns: def.columns.includes(key) ? def.columns.filter((k) => k !== key) : [...def.columns, key] });
  }

  function move(key: string, delta: number) {
    const cols = [...def.columns];
    const i = cols.indexOf(key);
    const j = i + delta;
    if (j < 0 || j >= cols.length) return;
    [cols[i], cols[j]] = [cols[j], cols[i]];
    set({ columns: cols });
  }

  function open(r: SavedCustomReport) {
    const d = { ...defaults(catalog, r.definition.dataset), ...r.definition };
    setDef(d);
    setTyped({ city: d.city ?? "", q: d.q ?? "" });
    if (d.period_days && ["1", "7", "30"].includes(String(d.period_days))) {
      setPreset(String(d.period_days) as Preset);
      setAnchor(new Date());
    }
    setSavedId(r.id);
    setName(r.name);
    setNotice(null);
    setError(null);
  }

  async function download(format: "xlsx" | "csv") {
    if (!runBody) return;
    setError(null);
    setBusy(format);
    try {
      await downloadFile("/reports/custom/run", { method: "POST", body: { ...runBody, format, title: name.trim() || null } });
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "não foi possível baixar");
    } finally {
      setBusy(null);
    }
  }

  const save = useMutation({
    mutationFn: (asNew: boolean) => {
      const body = { name: name.trim(), definition: { ...def, period_days: preset === "custom" ? null : Number(preset) } };
      return savedId && !asNew
        ? api<SavedCustomReport>(`/reports/custom/saved/${savedId}`, { method: "PUT", body })
        : api<SavedCustomReport>("/reports/custom/saved", { method: "POST", body });
    },
    onSuccess: (r) => {
      setSavedId(r.id);
      setError(null);
      setNotice(`Modelo "${r.name}" salvo.`);
      qc.invalidateQueries({ queryKey: ["custom-report", "saved"] });
    },
    onError: (e) => setError(e instanceof ApiError ? e.message : "não foi possível salvar"),
  });

  const remove = useMutation({
    mutationFn: (id: string) => api<void>(`/reports/custom/saved/${id}`, { method: "DELETE" }),
    onSuccess: (_, id) => {
      if (id === savedId) setSavedId(null);
      qc.invalidateQueries({ queryKey: ["custom-report", "saved"] });
    },
    onError: (e) => setError(e instanceof ApiError ? e.message : "não foi possível apagar"),
  });

  const groups = [...new Set(ds.columns.map((c) => c.group))];
  const result = preview.data;
  const right = (kind: CustomColumnKind) => kind !== "text" && kind !== "datetime" && kind !== "bool";
  const allOlts = def.olt_ids.length === 0;

  return (
    <div className="space-y-6">
      <div>
        <Crumbs items={[{ label: "Relatórios", to: "/reports" }, { label: "Relatório personalizado" }]} />
        <h1 className="text-2xl font-bold tracking-tight">Relatório personalizado</h1>
        <p className="text-sm text-slate-500">Escolha o que listar, as colunas, as OLTs e os filtros. Veja a prévia e baixe em Excel.</p>
      </div>

      {!!saved.data?.length && (
        <Card title="Modelos salvos">
          <ul className="divide-y divide-slate-100 text-sm">
            {saved.data.map((r) => (
              <li key={r.id} className="flex flex-wrap items-center justify-between gap-2 px-4 py-2">
                <span className="min-w-0">
                  <span className={`font-medium ${r.id === savedId ? "text-brand-700" : ""}`}>{r.name}</span>
                  <span className="ml-2 text-xs text-slate-500">
                    {catalog.datasets.find((d) => d.key === r.definition.dataset)?.label}
                    {r.created_by && ` · por ${r.created_by}`}
                  </span>
                </span>
                <span className="flex gap-2">
                  <Button variant="secondary" onClick={() => open(r)} aria-label={`Abrir o modelo ${r.name}`}>
                    Abrir
                  </Button>
                  <Button
                    variant="danger"
                    aria-label={`Apagar o modelo ${r.name}`}
                    onClick={() => window.confirm(`Apagar o modelo "${r.name}"?`) && remove.mutate(r.id)}
                  >
                    Apagar
                  </Button>
                </span>
              </li>
            ))}
          </ul>
        </Card>
      )}

      <div className="grid gap-6 lg:grid-cols-[minmax(0,22rem)_minmax(0,1fr)]">
        <div className="space-y-6">
          <Card title="1. O que listar">
            <div role="radiogroup" aria-label="O que listar" className="space-y-1 p-3">
              {catalog.datasets.map((d) => (
                <label
                  key={d.key}
                  className={`flex cursor-pointer gap-3 rounded-md p-2 text-sm ${d.key === def.dataset ? "bg-brand-500/10" : "hover:bg-slate-50"}`}
                >
                  <input type="radio" name="dataset" className="mt-1" checked={d.key === def.dataset} onChange={() => chooseDataset(d.key)} />
                  <span>
                    <span className="block font-medium">{d.label}</span>
                    <span className="block text-xs text-slate-500">{d.description}</span>
                  </span>
                </label>
              ))}
            </div>
          </Card>

          <Card title="2. Período">
            <div className="space-y-3 p-4">
              <div role="group" aria-label="Período" className="inline-flex flex-wrap rounded-lg border border-slate-200 bg-surface p-0.5">
                {PRESETS.map(([key, label]) => (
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
                <div className="flex gap-3">
                  <label className="text-sm">
                    <span className="mb-1 block text-slate-600">De</span>
                    <input type="date" className={inputClass} value={start} max={end} onChange={(e) => setStart(e.target.value)} />
                  </label>
                  <label className="text-sm">
                    <span className="mb-1 block text-slate-600">Até</span>
                    <input type="date" className={inputClass} value={end} min={start} onChange={(e) => setEnd(e.target.value)} />
                  </label>
                </div>
              )}
              <p className="text-xs text-slate-500">
                {usesPeriod
                  ? "Vale para a lista e para as colunas do período (quedas, tempo fora, rompimentos)."
                  : "Nenhuma coluna escolhida depende do período: a lista mostra a situação de agora."}
              </p>
            </div>
          </Card>

          <Card
            title="3. OLTs"
            actions={
              !allOlts && (
                <button className="text-sm font-medium text-brand-700 hover:underline" onClick={() => set({ olt_ids: [] })}>
                  Todas
                </button>
              )
            }
          >
            <div className="max-h-72 space-y-1 overflow-y-auto p-3 text-sm">
              <label className="flex items-center gap-2 rounded px-1 py-0.5 font-medium">
                <input type="checkbox" checked={allOlts} onChange={() => set({ olt_ids: [] })} />
                Todas as OLTs ({catalog.olts.length})
              </label>
              {catalog.olts.map((o) => (
                <label key={o.id} className="flex items-center gap-2 rounded px-1 py-0.5 hover:bg-slate-50">
                  <input
                    type="checkbox"
                    checked={def.olt_ids.includes(o.id)}
                    onChange={() =>
                      set({ olt_ids: def.olt_ids.includes(o.id) ? def.olt_ids.filter((x) => x !== o.id) : [...def.olt_ids, o.id] })
                    }
                  />
                  {o.name}
                </label>
              ))}
            </div>
          </Card>

          {ds.filters.some((f) => f !== "olts") && (
            <Card title="4. Filtros">
              <div className="space-y-3 p-4 text-sm">
                {has("status") && (
                  <Select
                    label="Situação da ONU"
                    value={def.status ?? ""}
                    onChange={(v) => set({ status: (v || null) as CustomReportDef["status"] })}
                    options={[["", "Todas"], ["online", "Online"], ["offline", "Offline"]]}
                  />
                )}
                {has("signal") && (
                  <Select
                    label="Faixa do sinal"
                    value={def.signal ?? ""}
                    onChange={(v) => set({ signal: (v || null) as CustomReportDef["signal"] })}
                    options={[
                      ["", "Todas"],
                      ["low", `Sinal baixo (abaixo de ${catalog.rx_low_dbm} dBm)`],
                      ["warn", `Atenção (${catalog.rx_low_dbm} a ${catalog.rx_warn_dbm} dBm)`],
                      ["ok", `Bom (${catalog.rx_warn_dbm} dBm ou melhor)`],
                    ]}
                  />
                )}
                {has("customer") && (
                  <Select
                    label="Cliente"
                    value={def.customer ?? ""}
                    onChange={(v) => set({ customer: (v || null) as CustomReportDef["customer"] })}
                    options={[["", "Com e sem cliente"], ["with", "Só ONUs com cliente"], ["without", "Só ONUs sem cliente"]]}
                  />
                )}
                {has("state") && (
                  <Select
                    label="Situação do alarme"
                    value={def.state ?? ""}
                    onChange={(v) => set({ state: (v || null) as CustomReportDef["state"] })}
                    options={[["", "Todos"], ["open", "Ainda abertos"], ["cleared", "Encerrados"]]}
                  />
                )}
                {has("kinds") && (
                  <Checks
                    label="Tipos de alarme (nenhum = todos)"
                    items={catalog.kinds}
                    selected={def.kinds ?? []}
                    onChange={(kinds) => set({ kinds: kinds as AlarmKind[] })}
                  />
                )}
                {has("severities") && (
                  <Checks
                    label="Severidades (nenhuma = todas)"
                    items={catalog.severities}
                    selected={def.severities ?? []}
                    onChange={(severities) => set({ severities: severities as Severity[] })}
                  />
                )}
                {has("city") && (
                  <label className="block">
                    <span className="mb-1 block text-slate-600">Cidade do cliente (contém)</span>
                    <input className={inputClass} value={typed.city} onChange={(e) => setTyped((t) => ({ ...t, city: e.target.value }))} />
                  </label>
                )}
                {has("q") && (
                  <label className="block">
                    <span className="mb-1 block text-slate-600">Busca (cliente, contrato ou serial)</span>
                    <input
                      type="search"
                      className={inputClass}
                      value={typed.q}
                      onChange={(e) => setTyped((t) => ({ ...t, q: e.target.value }))}
                    />
                  </label>
                )}
              </div>
            </Card>
          )}
        </div>

        <div className="min-w-0 space-y-6">
          <Card title={`${ds.filters.length > 1 ? "5" : "4"}. Colunas`}>
            <div className="grid gap-4 p-4 text-sm md:grid-cols-[minmax(0,1fr)_minmax(0,16rem)]">
              <div className="grid gap-4 sm:grid-cols-2">
                {groups.map((g) => (
                  <fieldset key={g}>
                    <legend className="mb-1 text-xs font-medium tracking-wide text-slate-500 uppercase">{g}</legend>
                    {ds.columns
                      .filter((c) => c.group === g)
                      .map((c) => (
                        <label key={c.key} className="flex items-center gap-2 py-0.5">
                          <input type="checkbox" checked={def.columns.includes(c.key)} onChange={() => toggleColumn(c.key)} />
                          <span>
                            {c.label}
                            {c.period && <span className="ml-1 text-xs text-slate-400">(período)</span>}
                          </span>
                        </label>
                      ))}
                  </fieldset>
                ))}
              </div>
              <div>
                <p className="mb-1 text-xs font-medium tracking-wide text-slate-500 uppercase">Ordem na planilha</p>
                {def.columns.length === 0 && <p className="text-amber-800">Escolha pelo menos uma coluna.</p>}
                <ol className="space-y-1">
                  {def.columns.map((k, i) => (
                    <li key={k} className="flex items-center justify-between gap-2 rounded border border-slate-200 px-2 py-1">
                      <span className="truncate">{byKey.get(k)?.label ?? k}</span>
                      <span className="flex shrink-0 gap-1">
                        <button
                          className="rounded px-1 text-slate-500 hover:bg-slate-100 disabled:opacity-30"
                          disabled={i === 0}
                          onClick={() => move(k, -1)}
                          aria-label={`Subir ${byKey.get(k)?.label}`}
                        >
                          ↑
                        </button>
                        <button
                          className="rounded px-1 text-slate-500 hover:bg-slate-100 disabled:opacity-30"
                          disabled={i === def.columns.length - 1}
                          onClick={() => move(k, 1)}
                          aria-label={`Descer ${byKey.get(k)?.label}`}
                        >
                          ↓
                        </button>
                      </span>
                    </li>
                  ))}
                </ol>
                <div className="mt-3 space-y-2">
                  <Select
                    label="Ordenar por"
                    value={def.sort ?? ds.default_sort}
                    onChange={(v) => set({ sort: v })}
                    options={ds.columns.map((c: CustomColumn) => [c.key, c.label])}
                  />
                  <label className="flex items-center gap-2">
                    <input type="checkbox" checked={!!def.desc} onChange={(e) => set({ desc: e.target.checked })} />
                    Do maior para o menor
                  </label>
                </div>
              </div>
            </div>
          </Card>

          {error && (
            <p role="alert" className="rounded-md bg-red-50 px-3 py-2 text-sm text-red-700">
              {error}
            </p>
          )}
          {notice && (
            <p role="status" className="rounded-md bg-emerald-50 px-3 py-2 text-sm text-emerald-800">
              {notice}
            </p>
          )}
          {period === null && <p className="text-sm text-amber-800">Escolha um período válido.</p>}

          <Card
            title={result ? `Prévia · ${result.total.toLocaleString("pt-BR")} ${result.total === 1 ? "linha" : "linhas"}` : "Prévia"}
            actions={
              <span className="flex flex-wrap gap-2">
                <Button onClick={() => download("xlsx")} disabled={!runBody || !def.columns.length || busy !== null}>
                  {busy === "xlsx" ? "Gerando Excel..." : "Baixar Excel"}
                </Button>
                <Button variant="secondary" onClick={() => download("csv")} disabled={!runBody || !def.columns.length || busy !== null}>
                  {busy === "csv" ? "Gerando..." : "Baixar CSV"}
                </Button>
              </span>
            }
          >
            {preview.error && (
              <p role="alert" className="px-4 py-3 text-sm text-red-700">
                {preview.error instanceof ApiError ? preview.error.message : "não foi possível montar a prévia"}
              </p>
            )}
            {preview.isFetching && !result && <Loading />}
            {result && (
              <div className={`overflow-x-auto ${preview.isFetching ? "opacity-60" : ""}`}>
                <table className="w-full text-sm" aria-label="Prévia do relatório">
                  <thead className="border-b border-slate-200 bg-slate-50">
                    <tr>
                      {result.columns.map((c) => (
                        <th key={c.key} className={`${th} whitespace-nowrap ${right(c.kind) ? "text-right" : ""}`}>
                          {c.label}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 tabular-nums">
                    {result.rows.map((row, i) => (
                      <tr key={i}>
                        {row.map((v, j) => (
                          <td key={j} className={`${td} whitespace-nowrap ${right(result.columns[j].kind) ? "text-right" : ""}`}>
                            {cellText(v, result.columns[j].kind)}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
                {result.rows.length === 0 && <p className="px-4 py-6 text-sm text-slate-500">Nada encontrado com esses filtros.</p>}
                {result.truncated && (
                  <p className="border-t border-slate-200 px-4 py-2 text-xs text-slate-500">
                    Mostrando as primeiras {result.rows.length} linhas. O Excel e o CSV trazem todas (até 150 mil).
                  </p>
                )}
              </div>
            )}
          </Card>

          <Card title="Salvar como modelo">
            <form
              className="flex flex-wrap items-end gap-3 p-4 text-sm"
              onSubmit={(e) => {
                e.preventDefault();
                save.mutate(false);
              }}
            >
              <label className="min-w-0 flex-1">
                <span className="mb-1 block text-slate-600">Nome do modelo (também vira o nome do arquivo)</span>
                <input
                  className={inputClass}
                  value={name}
                  maxLength={80}
                  placeholder="Ex.: Sinal baixo por OLT"
                  onChange={(e) => setName(e.target.value)}
                />
              </label>
              <Button type="submit" disabled={!name.trim() || !def.columns.length || save.isPending}>
                {savedId ? "Salvar alterações" : "Salvar modelo"}
              </Button>
              {savedId && (
                <Button type="button" variant="secondary" disabled={!name.trim() || save.isPending} onClick={() => save.mutate(true)}>
                  Salvar como novo
                </Button>
              )}
            </form>
          </Card>
        </div>
      </div>
    </div>
  );
}

function Select({
  label,
  value,
  onChange,
  options,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  options: [string, string][];
}) {
  return (
    <label className="block">
      <span className="mb-1 block text-slate-600">{label}</span>
      <select className={inputClass} value={value} onChange={(e) => onChange(e.target.value)}>
        {options.map(([v, l]) => (
          <option key={v} value={v}>
            {l}
          </option>
        ))}
      </select>
    </label>
  );
}

function Checks({
  label,
  items,
  selected,
  onChange,
}: {
  label: string;
  items: { key: string; label: string }[];
  selected: string[];
  onChange: (v: string[]) => void;
}) {
  return (
    <fieldset>
      <legend className="mb-1 text-slate-600">{label}</legend>
      <div className="grid grid-cols-2 gap-x-2">
        {items.map((it) => (
          <label key={it.key} className="flex items-center gap-2 py-0.5">
            <input
              type="checkbox"
              checked={selected.includes(it.key)}
              onChange={() => onChange(selected.includes(it.key) ? selected.filter((k) => k !== it.key) : [...selected, it.key])}
            />
            {it.label}
          </label>
        ))}
      </div>
    </fieldset>
  );
}
