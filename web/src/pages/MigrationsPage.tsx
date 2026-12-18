import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";
import { rowLinkClass, useRowLink } from "../components/rowLink";
import {
  api,
  ApiError,
  scriptFields,
  scriptFor,
  type CliScripts,
  type Me,
  type MigrationDetail,
  type MigrationPlan,
  type MigrationStatus,
  type MigrationSummary,
  type OltList,
  type Pon,
} from "../api";
import {
  CustomerNotice,
  emptyNotice,
  noticeBody,
  useTemplates,
  type NoticeValue,
} from "../components/CustomerNotice";
import {
  Button,
  Card,
  EmptyState,
  Field,
  inputClass,
  Loading,
  td,
  th,
} from "../components/ui";
import { dateTime } from "../format";

export const MIGRATION_STATUS: Record<MigrationStatus, [string, string]> = {
  planned: ["Planejada", "bg-brand-50 text-brand-700 ring-brand-600/20"],
  running: ["Em andamento", "bg-sky-50 text-sky-800 ring-sky-600/20"],
  done: ["Concluída", "bg-emerald-50 text-emerald-700 ring-emerald-600/20"],
  cancelled: ["Cancelada", "bg-slate-100 text-slate-500 ring-slate-500/20"],
};

export function MigrationBadge({ status }: { status: MigrationStatus }) {
  const [label, cls] = MIGRATION_STATUS[status];
  return (
    <span
      className={`inline-flex rounded-full px-2 py-0.5 text-xs font-medium whitespace-nowrap ring-1 ring-inset ${cls}`}
    >
      {label}
    </span>
  );
}

export function Progress({ done, total }: { done: number; total: number }) {
  const pct = total ? Math.round((done / total) * 100) : 0;
  return (
    <div className="min-w-32">
      <div
        className="h-2 overflow-hidden rounded-full bg-slate-200"
        role="progressbar"
        aria-valuenow={pct}
        aria-valuemin={0}
        aria-valuemax={100}
      >
        <div
          className="h-full rounded-full bg-emerald-500 transition-all"
          style={{ width: `${pct}%` }}
        />
      </div>
      <span className="text-xs text-slate-600 tabular-nums">
        {done} de {total} ONUs no destino ({pct}%)
      </span>
    </div>
  );
}

export function MigrationsPage({ me }: { me: Me }) {
  const rowLink = useRowLink();
  const admin = me.role === "admin";
  const [creating, setCreating] = useState(false);
  const list = useQuery({
    queryKey: ["migrations"],
    queryFn: () => api<MigrationSummary[]>("/migrations"),
    refetchInterval: 30_000,
  });
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end gap-3">
        <div className="flex-1">
          <p className="text-sm text-slate-500">Rede</p>
          <h1 className="text-2xl font-bold tracking-tight">
            Migrações de OLT/PON
          </h1>
          <p className="mt-1 max-w-3xl text-sm text-slate-600">
            Leve os clientes de uma OLT para outra (ex.: Centro 01 → Rural 01):
            ligue cada PON de origem a uma PON de destino, confira as posições
            novas e acompanhe ao vivo as ONUs subindo no destino. As quedas da
            troca ficam em manutenção e os clientes podem ser avisados por
            WhatsApp.
          </p>
        </div>
        {admin && !creating && (
          <Button onClick={() => setCreating(true)}>Nova migração</Button>
        )}
      </div>
      {creating && <NewMigration onCancel={() => setCreating(false)} />}
      <Card title="Migrações">
        {list.isLoading ? (
          <Loading />
        ) : !list.data?.length ? (
          <EmptyState
            title="Nenhuma migração ainda"
            text="Planeje a primeira em Nova migração."
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="border-b border-slate-200 bg-slate-50">
                <tr>
                  <th className={th}>Situação</th>
                  <th className={th}>Migração</th>
                  <th className={th}>Período</th>
                  <th className={th}>Andamento</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {list.data.map((m) => (
                  <tr key={m.id} className={rowLinkClass} {...rowLink(`/migracoes/${m.id}`)}>
                    <td className={td}>
                      <MigrationBadge status={m.status} />
                    </td>
                    <td className={td}>
                      <Link
                        to={`/migracoes/${m.id}`}
                        className="font-medium text-brand-700 hover:underline"
                      >
                        {m.name}
                      </Link>
                      <span className="block text-xs text-slate-500">
                        {m.source_olt} → {m.target_olt}
                        {m.notify_customers && " · aviso por WhatsApp"}
                      </span>
                    </td>
                    <td className={`${td} whitespace-nowrap text-slate-600`}>
                      {dateTime(m.starts_at)}
                      <span className="block">até {dateTime(m.ends_at)}</span>
                    </td>
                    <td className={td}>
                      <Progress done={m.arrived} total={m.total} />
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

// ------------------------------------------------------------------ nova migração

interface PairRow {
  source: string;
  target: string;
  vlan: string;
}

function localInput(d: Date) {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function tomorrowAt(hour: number) {
  const d = new Date();
  d.setDate(d.getDate() + 1);
  d.setHours(hour, 0, 0, 0);
  return d;
}

const VENDOR_LABEL: Record<string, string> = {
  huawei: "Huawei",
  fiberhome: "Fiberhome",
};
const num = (v: string) => (v.trim() === "" ? null : Number(v));

function NewMigration({ onCancel }: { onCancel: () => void }) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const olts = useQuery({
    queryKey: ["olts"],
    queryFn: () => api<OltList>("/olts"),
  });
  const [name, setName] = useState("");
  const [source, setSource] = useState("");
  const [target, setTarget] = useState("");
  const [pairs, setPairs] = useState<PairRow[]>([
    { source: "", target: "", vlan: "" },
  ]);
  const [keepIndex, setKeepIndex] = useState(true);
  const [start, setStart] = useState(() => localInput(tomorrowAt(2)));
  const [end, setEnd] = useState(() => localInput(tomorrowAt(5)));
  const [prov, setProv] = useState({
    line: "",
    srv: "",
    vlan: "",
    userVlan: "",
    gemport: "1",
    description: "{cliente}",
    onuType: "",
  });
  const scripts = useQuery({
    queryKey: ["cli-scripts"],
    queryFn: () => api<CliScripts>("/cli-scripts"),
  });
  const [notes, setNotes] = useState("");
  // marcada sozinha quando a OLT de destino tem acesso SSH/Telnet, até o usuário mexer
  const [executeChoice, setExecute] = useState<boolean | null>(null);
  const [removeSource, setRemoveSource] = useState(false);
  const [notice, setNotice] = useState<NoticeValue>(emptyNotice);
  const templates = useTemplates(notice.notify);
  const [plan, setPlan] = useState<MigrationPlan | null>(null);
  const [error, setError] = useState<string | null>(null);

  const ponsOf = (oltId: string) => ({
    queryKey: ["pons", oltId],
    queryFn: () => api<Pon[]>(`/olts/${oltId}/pons`),
    enabled: !!oltId,
  });
  const srcPons = useQuery(ponsOf(source));
  const dstPons = useQuery(ponsOf(target));
  const oltOf = (id: string) => olts.data?.items.find((o) => o.id === id);
  const oltName = (id: string) => oltOf(id)?.name ?? "";
  const execute = executeChoice ?? Boolean(oltOf(target)?.has_cli);
  const srcOlt = oltOf(source);
  const dstOlt = oltOf(target);
  const provScript =
    scripts.data && dstOlt
      ? scriptFor(scripts.data, dstOlt, "provision")
      : null;
  const remScript =
    scripts.data && srcOlt ? scriptFor(scripts.data, srcOlt, "remove") : null;
  const used = new Set(provScript ? scriptFields(provScript.commands) : []);
  const fhTarget = dstOlt?.vendor === "fiberhome";
  /** Rótulo de um campo do provisionamento: obrigatório se o script usa, apagado se não usa. */
  const provHint = (field: string, base: string) =>
    !provScript
      ? base
      : used.has(field)
        ? `${base} · o script usa`
        : "o script de destino não usa";
  const noCli = [target, ...(removeSource ? [source] : [])]
    .filter((id) => id && !oltOf(id)?.has_cli)
    .map(oltName);

  const planBody = () => ({
    source_olt_id: source,
    target_olt_id: target,
    keep_onu_index: keepIndex,
    pairs: pairs
      .filter((p) => p.source && p.target)
      .map((p) => ({
        source_pon_id: p.source,
        target_pon_id: p.target,
        vlan: num(p.vlan),
      })),
  });
  const changed = () => setPlan(null);

  const preview = useMutation({
    mutationFn: () =>
      api<MigrationPlan>("/migrations/preview", {
        method: "POST",
        body: planBody(),
      }),
    onSuccess: (p) => {
      setError(null);
      setPlan(p);
      if (!name) setName(`${p.source_olt} → ${p.target_olt}`);
    },
    onError: (e) =>
      setError(
        e instanceof ApiError ? e.message : "não foi possível montar o plano",
      ),
  });
  const create = useMutation({
    mutationFn: () =>
      api<MigrationDetail>("/migrations", {
        method: "POST",
        body: {
          ...planBody(),
          name,
          starts_at: new Date(start).toISOString(),
          ends_at: new Date(end).toISOString(),
          line_profile_id: num(prov.line),
          srv_profile_id: num(prov.srv),
          vlan: num(prov.vlan),
          user_vlan: num(prov.userVlan),
          gemport: num(prov.gemport) ?? 1,
          description: prov.description,
          onu_type: prov.onuType.trim() || null,
          execute_on_olt: execute,
          remove_from_source: execute && removeSource,
          notes: notes || null,
          ...noticeBody(notice, templates.data, "migracao"),
        },
      }),
    onSuccess: (m) => {
      qc.invalidateQueries({ queryKey: ["migrations"] });
      qc.invalidateQueries({ queryKey: ["maintenance"] });
      navigate(`/migracoes/${m.id}`);
    },
    onError: (e) =>
      setError(
        e instanceof ApiError ? e.message : "não foi possível criar a migração",
      ),
  });

  /** Liga cada PON de origem à PON de mesmo nome no destino. */
  function sameNames() {
    const dst = new Map((dstPons.data ?? []).map((p) => [p.name, p.id]));
    const rows = (srcPons.data ?? [])
      .filter((p) => p.onus_total > 0 && dst.has(p.name))
      .map((p) => ({ source: p.id, target: dst.get(p.name)!, vlan: "" }));
    if (rows.length) setPairs(rows);
    changed();
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    if (!plan) preview.mutate();
    else create.mutate();
  }

  const setPair = (i: number, patch: Partial<PairRow>) => {
    setPairs(pairs.map((p, k) => (k === i ? { ...p, ...patch } : p)));
    changed();
  };
  const ready = source && target && pairs.some((p) => p.source && p.target);
  const olt = (
    label: string,
    value: string,
    set: (v: string) => void,
    other: string,
  ) => (
    <Field label={label}>
      <select
        className={inputClass}
        required
        value={value}
        onChange={(e) => {
          set(e.target.value);
          setPairs([{ source: "", target: "", vlan: "" }]);
          changed();
        }}
      >
        <option value="">Escolha a OLT…</option>
        {olts.data?.items
          .filter((o) => o.id !== other)
          .map((o) => (
            <option key={o.id} value={o.id}>
              {o.name}
              {o.vendor
                ? ` · ${VENDOR_LABEL[o.vendor] ?? o.vendor}${o.model ? ` ${o.model}` : ""}`
                : ""}
            </option>
          ))}
      </select>
    </Field>
  );

  return (
    <Card title="Nova migração">
      <form
        onSubmit={submit}
        className="space-y-5 p-4"
        aria-label="Nova migração"
      >
        <div className="grid gap-4 md:grid-cols-2">
          {olt("OLT de origem (de)", source, setSource, target)}
          {olt("OLT de destino (para)", target, setTarget, source)}
        </div>
        {srcOlt?.vendor &&
          dstOlt?.vendor &&
          srcOlt.vendor !== dstOlt.vendor && (
            <p className="-mt-2 rounded-md bg-sky-50 px-3 py-2 text-sm text-sky-900">
              Migração entre fabricantes:{" "}
              <b>{VENDOR_LABEL[srcOlt.vendor] ?? srcOlt.vendor}</b> →{" "}
              <b>{VENDOR_LABEL[dstOlt.vendor] ?? dstOlt.vendor}</b>. A Lumio usa
              o script de cada fabricante (provisiona no destino e desprovisiona
              da origem) e recalcula o ID da ONU (
              {fhTarget
                ? "na Fiberhome começa em 1"
                : "na Huawei vai de 0 a 127"}
              ). O serial da ONU continua o mesmo; confira se o modelo da ONU é
              aceito pela OLT de destino.
            </p>
          )}

        <fieldset className="space-y-2 rounded-lg border border-slate-200 p-3">
          <legend className="px-1 text-sm font-medium text-slate-700">
            PONs: de qual vai para qual
          </legend>
          {pairs.map((p, i) => (
            <div
              key={i}
              className="grid items-end gap-2 sm:grid-cols-[1fr_auto_1fr_8rem_auto]"
            >
              <Field label={`PON de origem ${i + 1}`}>
                <select
                  className={inputClass}
                  value={p.source}
                  disabled={!source}
                  onChange={(e) => setPair(i, { source: e.target.value })}
                >
                  <option value="">
                    {oltName(source) || "Origem"}: escolha a PON…
                  </option>
                  {srcPons.data?.map((x) => (
                    <option
                      key={x.id}
                      value={x.id}
                      disabled={pairs.some(
                        (q, k) => k !== i && q.source === x.id,
                      )}
                    >
                      PON {x.name} ({x.onus_total} ONUs)
                    </option>
                  ))}
                </select>
              </Field>
              <span className="pb-2 text-center text-slate-400" aria-hidden>
                →
              </span>
              <Field label={`PON de destino ${i + 1}`}>
                <select
                  className={inputClass}
                  value={p.target}
                  disabled={!target}
                  onChange={(e) => setPair(i, { target: e.target.value })}
                >
                  <option value="">
                    {oltName(target) || "Destino"}: escolha a PON…
                  </option>
                  {dstPons.data?.map((x) => (
                    <option key={x.id} value={x.id}>
                      PON {x.name} ({x.onus_total} ONUs)
                    </option>
                  ))}
                </select>
              </Field>
              <Field label={`VLAN ${i + 1}`}>
                <input
                  className={inputClass}
                  inputMode="numeric"
                  placeholder="a geral"
                  value={p.vlan}
                  onChange={(e) => setPair(i, { vlan: e.target.value })}
                />
              </Field>
              <Button
                variant="secondary"
                aria-label={`Remover PON ${i + 1}`}
                disabled={pairs.length === 1}
                onClick={() => {
                  setPairs(pairs.filter((_, k) => k !== i));
                  changed();
                }}
              >
                ✕
              </Button>
            </div>
          ))}
          <div className="flex flex-wrap gap-2 pt-1">
            <Button
              variant="secondary"
              onClick={() =>
                setPairs([...pairs, { source: "", target: "", vlan: "" }])
              }
            >
              Adicionar PON
            </Button>
            <Button
              variant="secondary"
              disabled={!srcPons.data || !dstPons.data}
              onClick={sameNames}
            >
              Todas as PONs (mesmo nome no destino)
            </Button>
            <label className="ml-auto flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={keepIndex}
                onChange={(e) => {
                  setKeepIndex(e.target.checked);
                  changed();
                }}
              />
              Manter o número da ONU (ONT ID) quando estiver livre
            </label>
          </div>
        </fieldset>

        <fieldset className="grid gap-3 rounded-lg border border-slate-200 p-3 md:grid-cols-3 xl:grid-cols-6">
          <legend className="px-1 text-sm font-medium text-slate-700">
            Provisionamento na OLT de destino
            {dstOlt?.vendor
              ? ` (${VENDOR_LABEL[dstOlt.vendor] ?? dstOlt.vendor})`
              : ""}
          </legend>
          <Field
            label="Perfil de linha"
            hint={provHint("perfil_linha", "ont-lineprofile-id")}
          >
            <input
              className={inputClass}
              inputMode="numeric"
              value={prov.line}
              onChange={(e) => setProv({ ...prov, line: e.target.value })}
            />
          </Field>
          <Field
            label="Perfil de serviço"
            hint={provHint("perfil_servico", "ont-srvprofile-id")}
          >
            <input
              className={inputClass}
              inputMode="numeric"
              value={prov.srv}
              onChange={(e) => setProv({ ...prov, srv: e.target.value })}
            />
          </Field>
          <Field
            label="VLAN de serviço"
            hint={provHint("vlan", "service-port vlan")}
          >
            <input
              className={inputClass}
              inputMode="numeric"
              value={prov.vlan}
              onChange={(e) => setProv({ ...prov, vlan: e.target.value })}
            />
          </Field>
          <Field
            label="VLAN do cliente"
            hint={provHint("vlan_cliente", "user-vlan (vazio: a mesma)")}
          >
            <input
              className={inputClass}
              inputMode="numeric"
              value={prov.userVlan}
              onChange={(e) => setProv({ ...prov, userVlan: e.target.value })}
            />
          </Field>
          <Field label="GEM port" hint={provHint("gemport", "gemport")}>
            <input
              className={inputClass}
              inputMode="numeric"
              value={prov.gemport}
              onChange={(e) => setProv({ ...prov, gemport: e.target.value })}
            />
          </Field>
          <Field label="Descrição da ONU" hint="{cliente} e {serial}">
            <input
              className={inputClass}
              maxLength={64}
              value={prov.description}
              onChange={(e) =>
                setProv({ ...prov, description: e.target.value })
              }
            />
          </Field>
          {(fhTarget || used.has("tipo_onu")) && (
            <Field
              label="Tipo da ONU"
              hint={provHint("tipo_onu", "Fiberhome: ex. HG6145D, 5506-04-F1")}
            >
              <input
                className={inputClass}
                maxLength={40}
                value={prov.onuType}
                onChange={(e) => setProv({ ...prov, onuType: e.target.value })}
                placeholder="HG6145D"
              />
            </Field>
          )}
        </fieldset>

        <fieldset className="space-y-2 rounded-lg border border-slate-200 p-3">
          <legend className="px-1 text-sm font-medium text-slate-700">
            Execução na OLT
          </legend>
          <label className="flex items-start gap-2 text-sm">
            <input
              type="checkbox"
              className="mt-0.5"
              checked={execute}
              onChange={(e) => setExecute(e.target.checked)}
            />
            <span>
              <b>A Lumio executa na OLT de destino</b> (os comandos do script de
              provisionamento, por SSH/Telnet, a partir do início da janela).
              <span className="block text-xs text-slate-500">
                Desligado: a Lumio só planeja e acompanha; a equipe provisiona
                na OLT como hoje.
              </span>
              {!execute && target && (
                <span className="mt-1 block rounded-md bg-amber-50 px-2 py-1 text-xs text-amber-800">
                  Com esta opção desligada, a Lumio não manda nenhum comando à
                  OLT: a migração fica esperando a equipe provisionar as ONUs no
                  destino.
                </span>
              )}
            </span>
          </label>
          {execute && (
            <label className="ml-6 flex items-start gap-2 text-sm">
              <input
                type="checkbox"
                className="mt-0.5"
                checked={removeSource}
                onChange={(e) => setRemoveSource(e.target.checked)}
              />
              <span>
                Desprovisionar da OLT de origem depois que a ONU subir no
                destino
              </span>
            </label>
          )}
          {execute && (provScript || remScript) && (
            <p
              className="ml-6 text-xs text-slate-600"
              aria-label="Scripts da migração"
            >
              {provScript && (
                <>
                  Provisionar na {dstOlt?.name}: <b>{provScript.name}</b>
                  {provScript.builtin ? " (modelo da Lumio)" : ""}
                </>
              )}
              {removeSource && remScript && (
                <>
                  {" · "}Desprovisionar na {srcOlt?.name}:{" "}
                  <b>{remScript.name}</b>
                  {remScript.builtin ? " (modelo da Lumio)" : ""}
                </>
              )}
              {" · "}
              <Link to="/scripts-olt" className="underline">
                ver ou editar os scripts
              </Link>
            </p>
          )}
          {execute && noCli.length > 0 && (
            <p className="rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-800">
              Cadastre o acesso SSH/Telnet da OLT {noCli.join(" e da ")} em{" "}
              <Link to="/olts" className="font-medium underline">
                OLTs
              </Link>{" "}
              (editar). Os campos que o script usa (perfis, VLAN, tipo da ONU)
              são obrigatórios para executar.
            </p>
          )}
        </fieldset>

        <div className="grid gap-4 md:grid-cols-3">
          <Field label="Nome da migração">
            <input
              className={inputClass}
              required
              minLength={3}
              maxLength={120}
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Centro 01 → Rural 01"
            />
          </Field>
          <Field label="Início da janela">
            <input
              type="datetime-local"
              className={inputClass}
              required
              value={start}
              onChange={(e) => setStart(e.target.value)}
            />
          </Field>
          <Field label="Fim da janela">
            <input
              type="datetime-local"
              className={inputClass}
              required
              value={end}
              onChange={(e) => setEnd(e.target.value)}
            />
          </Field>
          <div className="md:col-span-3">
            <Field
              label="Observações"
              hint="Equipe, rota da fibra, o que mais for útil"
            >
              <textarea
                className={`${inputClass} min-h-16`}
                maxLength={2000}
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
              />
            </Field>
          </div>
        </div>

        <CustomerNotice
          kind="migracao"
          value={notice}
          onChange={setNotice}
          start={start}
          end={end}
          audience={
            plan ? (
              <>
                <b>{plan.customers}</b> clientes no plano ·{" "}
                <b>{plan.with_phone}</b> recebem
              </>
            ) : (
              "Monte o plano para ver quantos clientes recebem."
            )
          }
        />

        {plan && <PlanView plan={plan} />}
        {error && (
          <p
            role="alert"
            className="rounded-md bg-red-50 px-3 py-2 text-sm text-red-700"
          >
            {error}
          </p>
        )}
        <div className="flex flex-wrap justify-end gap-2">
          <Button variant="secondary" onClick={onCancel}>
            Cancelar
          </Button>
          <Button
            variant="secondary"
            disabled={!ready || preview.isPending}
            onClick={() => preview.mutate()}
          >
            {plan ? "Atualizar plano" : "Ver plano"}
          </Button>
          <Button
            type="submit"
            disabled={
              !plan ||
              plan.errors.length > 0 ||
              plan.items.length === 0 ||
              create.isPending
            }
          >
            Criar migração
          </Button>
        </div>
      </form>
    </Card>
  );
}

function PlanView({ plan }: { plan: MigrationPlan }) {
  const [all, setAll] = useState(false);
  const items = all ? plan.items : plan.items.slice(0, 20);
  return (
    <section
      aria-label="Plano da migração"
      className="space-y-3 rounded-lg border border-slate-200 p-3"
    >
      <h3 className="font-semibold">
        Plano: {plan.items.length} ONUs de {plan.source_olt} para{" "}
        {plan.target_olt}
      </h3>
      <ul className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
        {plan.pairs.map((p) => (
          <li
            key={p.source_pon_id}
            className="rounded-md bg-slate-50 px-3 py-2 text-sm"
          >
            <b>PON {p.source_pon}</b> → <b>PON {p.target_pon}</b>
            <span className="block text-xs text-slate-600">
              {p.onus} ONUs · {p.customers} clientes · destino já tem{" "}
              {p.target_used}
              {p.vlan ? ` · VLAN ${p.vlan}` : ""}
            </span>
          </li>
        ))}
      </ul>
      {plan.errors.map((e) => (
        <p
          key={e}
          role="alert"
          className="rounded-md bg-red-50 px-3 py-2 text-sm text-red-700"
        >
          {e}
        </p>
      ))}
      {plan.warnings.map((w) => (
        <p
          key={w}
          className="rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-800"
        >
          {w}
        </p>
      ))}
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="border-b border-slate-200 bg-slate-50">
            <tr>
              <th className={th}>Serial</th>
              <th className={th}>Cliente</th>
              <th className={th}>Hoje</th>
              <th className={th}>Vai para</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {items.map((i) => (
              <tr key={i.serial}>
                <td className={`${td} font-mono text-xs`}>{i.serial}</td>
                <td className={td}>
                  {i.customer_name ?? (
                    <span className="text-slate-400">sem cadastro</span>
                  )}
                </td>
                <td className={td}>
                  PON {i.source_pon} · ONU {i.source_onu_index}
                  {i.online === false && (
                    <span className="ml-1 text-xs text-red-700">(offline)</span>
                  )}
                </td>
                <td className={`${td} font-medium`}>
                  PON {i.target_pon} · ONU {i.target_onu_index}
                  {i.target_onu_index !== i.source_onu_index && (
                    <span className="ml-1 text-xs text-amber-700">
                      (outro número)
                    </span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {plan.items.length > 20 && (
        <button
          type="button"
          className="text-sm font-medium text-brand-700 hover:underline"
          onClick={() => setAll(!all)}
        >
          {all ? "Mostrar menos" : `Mostrar as ${plan.items.length} ONUs`}
        </button>
      )}
    </section>
  );
}
