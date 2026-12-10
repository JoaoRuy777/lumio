import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState, type FormEvent } from "react";
import {
  api,
  ApiError,
  type CliScript,
  type CliScripts,
  type Me,
  type ScriptAction,
  type ScriptVendor,
} from "../api";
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

type Draft = Omit<
  CliScript,
  "id" | "key" | "builtin" | "olts" | "updated_at" | "models"
> & { id: string | null; models: string };

const VENDOR_FILTERS: { value: ScriptVendor | "all"; label: string }[] = [
  { value: "all", label: "Todos" },
  { value: "huawei", label: "Huawei" },
  { value: "fiberhome", label: "Fiberhome" },
];

function errorText(e: unknown, fallback: string) {
  return e instanceof ApiError ? e.message : fallback;
}

function draftFrom(s: CliScript, copy: boolean, hasDefault: boolean): Draft {
  return {
    id: copy ? null : s.id,
    name: copy ? `${s.name} (cópia)`.slice(0, 80) : s.name,
    vendor: s.vendor,
    action: s.action,
    models: s.models ?? "",
    session_start: s.session_start,
    commands: s.commands,
    recover: s.recover,
    error_patterns: s.error_patterns,
    ignore_patterns: s.ignore_patterns,
    is_default: copy ? !hasDefault : s.is_default,
  };
}

export function ScriptsPage({ me }: { me: Me }) {
  const admin = me.role === "admin";
  const qc = useQueryClient();
  const data = useQuery({
    queryKey: ["cli-scripts"],
    queryFn: () => api<CliScripts>("/cli-scripts"),
  });
  const [vendor, setVendor] = useState<ScriptVendor | "all">("all");
  const [editing, setEditing] = useState<Draft | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const remove = useMutation({
    mutationFn: (s: CliScript) =>
      api(`/cli-scripts/${s.id}`, { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["cli-scripts"] }),
  });

  if (!data.data) return <Loading />;
  const d = data.data;
  const show = (s: CliScript) => vendor === "all" || s.vendor === vendor;
  const hasDefault = (v: ScriptVendor, a: ScriptAction) =>
    d.items.some((s) => s.vendor === v && s.action === a && s.is_default);
  const startFrom = (s: CliScript, copy: boolean) => {
    setEditing(draftFrom(s, copy, hasDefault(s.vendor, s.action)));
    window.scrollTo?.({ top: 0, behavior: "smooth" });
  };

  return (
    <div className="space-y-5">
      <div>
        <p className="text-sm text-slate-500">Operação</p>
        <h1 className="text-2xl font-bold tracking-tight">Scripts de OLT</h1>
        <p className="mt-1 max-w-3xl text-sm text-slate-600">
          Os comandos que a Lumio manda à OLT, por SSH/Telnet, para{" "}
          <b>provisionar</b> a ONU na OLT de destino e <b>desprovisionar</b> da
          OLT de origem nas migrações. Comece por um modelo da Lumio, ajuste ao
          padrão da sua rede (VLAN, service-port, perfis) e marque como{" "}
          <b>padrão</b> do fabricante. Cada OLT também pode escolher o seu
          script (OLTs &gt; editar).
        </p>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        {VENDOR_FILTERS.map((f) => (
          <button
            key={f.value}
            type="button"
            onClick={() => setVendor(f.value)}
            aria-pressed={vendor === f.value}
            className={`rounded-full border px-3 py-1 text-sm ${
              vendor === f.value
                ? "border-brand-600 bg-brand-50 font-medium text-brand-800"
                : "border-slate-300 text-slate-600"
            }`}
          >
            {f.label}
          </button>
        ))}
        {admin && !editing && (
          <Button
            className="ml-auto"
            onClick={() =>
              setEditing({
                id: null,
                name: "",
                vendor: vendor === "all" ? "huawei" : vendor,
                action: "provision",
                models: "",
                session_start: "",
                commands: "",
                recover: "",
                error_patterns: "",
                ignore_patterns: "",
                is_default: false,
              })
            }
          >
            Novo script
          </Button>
        )}
      </div>

      {editing && (
        <ScriptEditor
          key={editing.id ?? "new"}
          draft={editing}
          scripts={d}
          onDone={() => setEditing(null)}
        />
      )}

      <Card title="Scripts Personalizados">
        <div className="p-4">
          {d.items.filter(show).length === 0 ? (
            <EmptyState
              title={`Nenhum script personalizado${vendor !== "all" ? ` para ${d.vendors[vendor]}` : ""}`}
              text="Enquanto isso, a Lumio usa os modelos abaixo. Use um deles como base para criar o seu."
            />
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr>
                    <th className={th}>Nome</th>
                    <th className={th}>Fabricante</th>
                    <th className={th}>Para</th>
                    <th className={th}>OLTs</th>
                    <th className={th}>Alterado</th>
                    <th className={th} />
                  </tr>
                </thead>
                <tbody>
                  {d.items.filter(show).map((s) => (
                    <tr key={s.id} className="border-t border-slate-100">
                      <td className={td}>
                        <span className="font-medium">{s.name}</span>
                        {s.is_default && (
                          <span className="ml-2 rounded-full bg-emerald-100 px-2 py-0.5 text-xs text-emerald-800">
                            padrão
                          </span>
                        )}
                        {s.models && (
                          <span className="block text-xs text-slate-500">
                            {s.models}
                          </span>
                        )}
                      </td>
                      <td className={td}>{d.vendors[s.vendor]}</td>
                      <td className={td}>{d.actions[s.action]}</td>
                      <td className={td}>
                        {s.olts.length
                          ? s.olts.join(", ")
                          : s.is_default
                            ? "todas sem script personalizado"
                            : "—"}
                      </td>
                      <td className={td}>
                        {s.updated_at ? dateTime(s.updated_at) : ""}
                      </td>
                      <td className={`${td} text-right whitespace-nowrap`}>
                        {admin && (
                          <>
                            <Button
                              variant="secondary"
                              onClick={() => startFrom(s, false)}
                            >
                              Editar
                            </Button>{" "}
                            <Button
                              variant="secondary"
                              disabled={remove.isPending}
                              onClick={() => {
                                if (
                                  window.confirm(
                                    `Apagar o script "${s.name}"? As OLTs que o usam voltam ao automático.`,
                                  )
                                )
                                  remove.mutate(s);
                              }}
                            >
                              Apagar
                            </Button>
                          </>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </Card>

      <Card title="Modelos da Lumio">
        <div className="p-4">
          <p className="mb-3 text-sm text-slate-600">
            Usados quando não há script personalizado para o fabricante. Seguem
            os manuais dos fabricantes: <b>teste numa ONU de laboratório</b>{" "}
            antes de usar em produção, porque o firmware pode mudar a sintaxe.
          </p>
          <ul className="divide-y divide-slate-100">
            {d.builtins.filter(show).map((s) => (
              <li key={s.key} className="py-2.5">
                <div className="flex flex-wrap items-center gap-2">
                  <div className="min-w-0 flex-1">
                    <p className="font-medium">{s.name}</p>
                    <p className="text-xs text-slate-500">
                      {d.actions[s.action]} · {s.models}
                    </p>
                  </div>
                  <Button
                    variant="secondary"
                    onClick={() => setOpen(open === s.key ? null : s.key)}
                  >
                    {open === s.key ? "Esconder" : "Ver comandos"}
                  </Button>
                  {admin && (
                    <Button onClick={() => startFrom(s, true)}>
                      Editar
                    </Button>
                  )}
                </div>
                {open === s.key && (
                  <pre className="mt-2 overflow-x-auto rounded-lg bg-[#0f172a] dark:bg-[#09090b] dark:ring-1 dark:ring-white/10 p-3 font-mono text-xs whitespace-pre text-[#e2e8f0]">
                    {[
                      s.session_start &&
                        `# início da conexão\n${s.session_start}`,
                      `# para cada ONU\n${s.commands}`,
                    ]
                      .filter(Boolean)
                      .join("\n\n")}
                  </pre>
                )}
              </li>
            ))}
          </ul>
        </div>
      </Card>
    </div>
  );
}

// ------------------------------------------------------------------ editor

function ScriptEditor({
  draft,
  scripts,
  onDone,
}: {
  draft: Draft;
  scripts: CliScripts;
  onDone: () => void;
}) {
  const qc = useQueryClient();
  const [form, setForm] = useState<Draft>(draft);
  const [error, setError] = useState<string | null>(null);
  const commandsRef = useRef<HTMLTextAreaElement>(null);
  const set = <K extends keyof Draft>(key: K, value: Draft[K]) =>
    setForm((f) => ({ ...f, [key]: value }));

  const save = useMutation({
    mutationFn: () => {
      const { id, ...body } = form;
      return id
        ? api<CliScript>(`/cli-scripts/${id}`, { method: "PUT", body })
        : api<CliScript>("/cli-scripts", { method: "POST", body });
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["cli-scripts"] });
      qc.invalidateQueries({ queryKey: ["olts"] });
      onDone();
    },
    onError: (e) => setError(errorText(e, "não foi possível salvar")),
  });

  function insert(tag: string) {
    const el = commandsRef.current;
    const at = el?.selectionStart ?? form.commands.length;
    const end = el?.selectionEnd ?? at;
    set(
      "commands",
      form.commands.slice(0, at) + tag + form.commands.slice(end),
    );
    requestAnimationFrame(() => {
      el?.focus();
      el?.setSelectionRange(at + tag.length, at + tag.length);
    });
  }

  const mono = `${inputClass} font-mono text-xs leading-5`;
  return (
    <Card title={form.id ? `Editar: ${draft.name}` : "Novo script"}>
      <form
        className="grid gap-5 p-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,26rem)]"
        aria-label="Script de OLT"
        onSubmit={(e: FormEvent) => {
          e.preventDefault();
          setError(null);
          save.mutate();
        }}
      >
        <div className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Nome">
              <input
                className={inputClass}
                value={form.name}
                onChange={(e) => set("name", e.target.value)}
                required
                maxLength={80}
              />
            </Field>
            <Field label="Modelos (anotação)" hint="ex.: MA5800-X7, MA5608T">
              <input
                className={inputClass}
                value={form.models}
                onChange={(e) => set("models", e.target.value)}
                maxLength={120}
              />
            </Field>
            <Field label="Fabricante">
              <select
                className={inputClass}
                value={form.vendor}
                onChange={(e) => set("vendor", e.target.value as ScriptVendor)}
              >
                {Object.entries(scripts.vendors).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Para">
              <select
                className={inputClass}
                value={form.action}
                onChange={(e) => set("action", e.target.value as ScriptAction)}
              >
                {Object.entries(scripts.actions).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
            </Field>
          </div>
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={form.is_default}
              onChange={(e) => set("is_default", e.target.checked)}
            />
            Padrão para {scripts.vendors[form.vendor]} (
            {scripts.actions[form.action].toLowerCase()}): vale para as OLTs que
            não escolheram um script
          </label>

          <Field
            label="Início da conexão"
            hint="uma vez por conexão, antes das ONUs (ex.: enable e config). {senha} = a senha da CLI"
          >
            <textarea
              className={mono}
              rows={2}
              value={form.session_start}
              onChange={(e) => set("session_start", e.target.value)}
            />
          </Field>
          <div>
            <Field
              label="Comandos para cada ONU"
              hint="um comando por linha; linhas com # são comentários e não vão para a OLT"
            >
              <textarea
                ref={commandsRef}
                className={mono}
                rows={8}
                value={form.commands}
                onChange={(e) => set("commands", e.target.value)}
                required
                spellCheck={false}
              />
            </Field>
            <div
              className="mt-1.5 flex flex-wrap gap-1.5"
              aria-label="Campos do script"
            >
              {scripts.fields.map((f) => (
                <button
                  key={f.name}
                  type="button"
                  title={`${f.help} (ex.: ${f.example})`}
                  onClick={() => insert(`{${f.name}}`)}
                  className="rounded-full border border-slate-300 bg-slate-50 px-2 py-0.5 font-mono text-xs text-slate-700 hover:bg-slate-100"
                >
                  {`{${f.name}}`}
                </button>
              ))}
            </div>
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field
              label="Depois de um erro"
              hint="para voltar ao modo de configuração antes da próxima ONU"
            >
              <textarea
                className={mono}
                rows={2}
                value={form.recover}
                onChange={(e) => set("recover", e.target.value)}
              />
            </Field>
            <Field
              label="Textos que indicam erro"
              hint="um por linha; se aparecer na resposta, a ONU falha"
            >
              <textarea
                className={mono}
                rows={3}
                value={form.error_patterns}
                onChange={(e) => set("error_patterns", e.target.value)}
              />
            </Field>
          </div>
          {form.action === "remove" && (
            <Field
              label="Não é erro ao desprovisionar"
              hint='ex.: "does not exist": a ONU já tinha saído da OLT'
            >
              <textarea
                className={mono}
                rows={2}
                value={form.ignore_patterns}
                onChange={(e) => set("ignore_patterns", e.target.value)}
              />
            </Field>
          )}
          {error && (
            <p
              role="alert"
              className="rounded-md bg-red-50 px-3 py-2 text-sm text-red-700"
            >
              {error}
            </p>
          )}
          <div className="flex justify-end gap-2">
            <Button variant="secondary" onClick={onDone}>
              Cancelar
            </Button>
            <Button type="submit" disabled={save.isPending}>
              {save.isPending ? "Salvando…" : "Salvar script"}
            </Button>
          </div>
        </div>
        <ScriptPreview form={form} />
      </form>
    </Card>
  );
}

function ScriptPreview({ form }: { form: Draft }) {
  const [body, setBody] = useState(form);
  useEffect(() => {
    const t = setTimeout(() => setBody(form), 400);
    return () => clearTimeout(t);
  }, [form]);
  const preview = useQuery({
    queryKey: [
      "cli-script-preview",
      body.vendor,
      body.action,
      body.session_start,
      body.commands,
      body.recover,
    ],
    queryFn: () =>
      api<{ session_start: string[]; commands: string[]; recover: string[] }>(
        "/cli-scripts/preview",
        {
          method: "POST",
          body: {
            vendor: body.vendor,
            action: body.action,
            session_start: body.session_start,
            commands: body.commands,
            recover: body.recover,
          },
        },
      ),
    enabled: body.commands.trim().length > 0,
    retry: false,
    placeholderData: (prev) => prev,
  });
  const p = preview.data;
  return (
    <div aria-label="Prévia dos comandos">
      <p className="mb-1.5 text-sm font-medium text-slate-700">
        Como vai para a OLT
      </p>
      <pre className="min-h-40 overflow-x-auto rounded-lg bg-[#0f172a] dark:bg-[#09090b] dark:ring-1 dark:ring-white/10 p-3 font-mono text-xs leading-5 whitespace-pre text-[#e2e8f0]">
        {preview.isError
          ? ""
          : p
            ? [
                ...p.session_start,
                ...(p.session_start.length ? ["…"] : []),
                ...p.commands,
              ]
                .map((l) => `> ${l}`)
                .join("\n")
            : "…"}
      </pre>
      {preview.isError ? (
        <p role="alert" className="mt-1.5 text-xs text-red-700">
          {errorText(preview.error, "script inválido")}
        </p>
      ) : (
        <p className="mt-1.5 text-xs text-slate-500">
          Exemplo: ONU{" "}
          {form.vendor === "fiberhome"
            ? "FHTT1A2B3C4D na PON 1/3"
            : "HWTC1A2B3C4D na PON 0/1/3"}
          , ID 7, VLAN 300, cliente Maria Souza.
        </p>
      )}
    </div>
  );
}
