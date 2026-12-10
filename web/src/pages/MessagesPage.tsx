import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState, type FormEvent } from "react";
import {
  api,
  ApiError,
  type CustomerMessage,
  type CustomerMessagePage,
  type CustomerMessageStatus,
  type Me,
  type MessageKind,
  type MessageTemplate,
  type MessageTemplates,
  type WhatsAppAccount,
} from "../api";
import { MessagePreview, PlaceholderChips } from "../components/MessagePreview";
import { Button, Card, EmptyState, Field, inputClass, Loading, td, th } from "../components/ui";
import { dateTime } from "../format";

export const messageStatus: Record<CustomerMessageStatus, [string, string]> = {
  pending: ["Na fila", "text-slate-600"],
  sending: ["Enviando", "text-slate-600"],
  sent: ["Enviada", "text-emerald-700"],
  failed: ["Falhou", "text-red-700"],
  skipped: ["Não enviada", "text-amber-700"],
  cancelled: ["Cancelada", "text-slate-500"],
};

const MOMENT_LABEL: Record<CustomerMessage["moment"], string> = { before: "Aviso antes", after: "Ao finalizar", test: "Teste" };

function errorText(e: unknown, fallback: string) {
  return e instanceof ApiError ? e.message : fallback;
}

export function MessagesPage({ me }: { me: Me }) {
  const admin = me.role === "admin";
  return (
    <div className="space-y-5">
      <div>
        <p className="text-sm text-slate-500">Gestão</p>
        <h1 className="text-2xl font-bold tracking-tight">Mensagens aos clientes</h1>
        <p className="mt-1 max-w-3xl text-sm text-slate-600">
          Avisos por WhatsApp aos clientes afetados por manutenções e migrações: um <b>antes</b> (horas antes do início) e um{" "}
          <b>ao finalizar</b>. O envio é pela API oficial da Meta (WhatsApp Business), pelo número cadastrado abaixo.
        </p>
      </div>
      <Accounts admin={admin} />
      <Templates admin={admin} />
      <History />
    </div>
  );
}

// ------------------------------------------------------------------ contas

const EMPTY_ACCOUNT = {
  name: "",
  display_phone: "",
  phone_number_id: "",
  token: "",
  template_name: "aviso_rede",
  template_lang: "pt_BR",
  test_phone: "",
  is_default: true,
  enabled: true,
};

function Accounts({ admin }: { admin: boolean }) {
  const qc = useQueryClient();
  const list = useQuery({ queryKey: ["whatsapp-accounts"], queryFn: () => api<WhatsAppAccount[]>("/whatsapp/accounts") });
  const help = useQuery({
    queryKey: ["whatsapp-meta-template"],
    queryFn: () => api<{ body: string; example: string }>("/whatsapp/meta-template"),
  });
  const [editing, setEditing] = useState<WhatsAppAccount | "new" | null>(null);
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);
  const refresh = () => qc.invalidateQueries({ queryKey: ["whatsapp-accounts"] });

  const remove = useMutation({
    mutationFn: (a: WhatsAppAccount) => api(`/whatsapp/accounts/${a.id}`, { method: "DELETE" }),
    onSuccess: refresh,
    onError: (e) => setNotice({ ok: false, text: errorText(e, "não foi possível remover") }),
  });
  const test = useMutation({
    mutationFn: (a: WhatsAppAccount) => {
      const phone = a.test_phone ? null : window.prompt("Celular para o teste (com DDD):");
      return api<{ phone: string }>(`/whatsapp/accounts/${a.id}/test`, { method: "POST", body: { phone } });
    },
    onSuccess: (r) => {
      setNotice({ ok: true, text: `Mensagem de teste na fila para ${r.phone}. Confira o histórico abaixo em alguns segundos.` });
      qc.invalidateQueries({ queryKey: ["customer-messages"] });
    },
    onError: (e) => setNotice({ ok: false, text: errorText(e, "não foi possível mandar o teste") }),
  });

  return (
    <Card
      title="Contas de WhatsApp"
      actions={
        admin && !editing && (
          <Button onClick={() => setEditing("new")} aria-label="Cadastrar conta de WhatsApp">
            Cadastrar conta
          </Button>
        )
      }
    >
      {editing && (
        <AccountForm
          account={editing === "new" ? null : editing}
          onDone={(text) => {
            setEditing(null);
            if (text) setNotice({ ok: true, text });
            refresh();
          }}
        />
      )}
      {notice && (
        <p role={notice.ok ? "status" : "alert"} className={`mx-4 mt-3 rounded-md px-3 py-2 text-sm ${notice.ok ? "bg-emerald-50 text-emerald-800" : "bg-red-50 text-red-700"}`}>
          {notice.text}
        </p>
      )}
      {list.isLoading ? (
        <Loading />
      ) : !list.data?.length ? (
        !editing && (
          <EmptyState
            title="Nenhuma conta cadastrada"
            text="Cadastre o número de WhatsApp Business da empresa (API oficial da Meta) para avisar os clientes das manutenções."
          />
        )
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="border-b border-slate-200 bg-slate-50">
              <tr>
                <th className={th}>Conta</th>
                <th className={th}>Modelo na Meta</th>
                <th className={th}>Situação</th>
                <th className={th}>Últimos 30 dias</th>
                {admin && <th className={th} aria-label="Ações" />}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {list.data.map((a) => (
                <tr key={a.id}>
                  <td className={td}>
                    <span className="font-medium">{a.name}</span>
                    {a.is_default && (
                      <span className="ml-2 rounded-full bg-brand-50 px-2 py-0.5 text-xs font-medium text-brand-700">Padrão</span>
                    )}
                    <span className="block text-xs text-slate-500">
                      {a.display_phone ?? "—"} · ID do número {a.phone_number_id}
                    </span>
                  </td>
                  <td className={`${td} font-mono text-xs`}>
                    {a.template_name} ({a.template_lang})
                  </td>
                  <td className={td}>
                    {!a.enabled ? (
                      <span className="text-slate-500">Desligada</span>
                    ) : a.test_phone ? (
                      <span className="text-amber-700" title="Todas as mensagens vão para o número de teste">
                        Modo teste → {a.test_phone}
                      </span>
                    ) : (
                      <span className="text-emerald-700">Enviando aos clientes</span>
                    )}
                    {a.last_error && <span className="block max-w-xs text-xs text-red-700">Último erro: {a.last_error}</span>}
                  </td>
                  <td className={`${td} tabular-nums`}>
                    {a.sent_30d} enviadas
                    {a.failed_30d > 0 && <span className="block text-xs text-red-700">{a.failed_30d} falharam</span>}
                  </td>
                  {admin && (
                    <td className={`${td} space-x-2 text-right whitespace-nowrap`}>
                      <Button variant="secondary" disabled={test.isPending || !a.enabled} onClick={() => test.mutate(a)}>
                        Enviar teste
                      </Button>
                      <Button variant="secondary" onClick={() => setEditing(a)}>
                        Editar
                      </Button>
                      <Button
                        variant="danger"
                        disabled={remove.isPending}
                        onClick={() => window.confirm(`Remover a conta ${a.name}? Mensagens na fila dela são canceladas.`) && remove.mutate(a)}
                      >
                        Remover
                      </Button>
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {help.data && (
        <details className="border-t border-slate-100 px-4 py-3 text-sm text-slate-600">
          <summary className="cursor-pointer font-medium text-slate-700">Como configurar na Meta</summary>
          <ol className="mt-2 list-decimal space-y-1 pl-5">
            <li>
              No Gerenciador do WhatsApp (business.facebook.com), adicione o número da empresa e copie o <b>ID do número de telefone</b>.
            </li>
            <li>
              Crie um <b>usuário do sistema</b> com permissão <i>whatsapp_business_messaging</i> e gere um <b>token permanente</b>.
            </li>
            <li>
              Crie um modelo de mensagem da categoria <b>Utilidade</b>, idioma Português (BR), com o nome{" "}
              <code className="rounded bg-slate-100 px-1">aviso_rede</code> e este corpo:
              <pre className="mt-1 rounded bg-slate-100 px-2 py-1 font-mono text-xs whitespace-pre-wrap">{help.data.body}</pre>
              Exemplo para o campo {"{{1}}"}: <span className="italic">{help.data.example}</span>
            </li>
            <li>Com o modelo aprovado, cadastre a conta aqui em modo teste, mande um teste e depois tire o número de teste.</li>
          </ol>
        </details>
      )}
    </Card>
  );
}

function AccountForm({ account, onDone }: { account: WhatsAppAccount | null; onDone: (notice?: string) => void }) {
  const [form, setForm] = useState(() =>
    account
      ? { ...EMPTY_ACCOUNT, ...account, display_phone: account.display_phone ?? "", test_phone: account.test_phone ?? "", token: "" }
      : EMPTY_ACCOUNT,
  );
  const [error, setError] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: () => {
      const body = { ...form, token: form.token || undefined };
      return account
        ? api<WhatsAppAccount>(`/whatsapp/accounts/${account.id}`, { method: "PATCH", body })
        : api<WhatsAppAccount>("/whatsapp/accounts", { method: "POST", body });
    },
    onSuccess: (a) => onDone(account ? `Conta ${a.name} atualizada.` : `Conta ${a.name} cadastrada.`),
    onError: (e) => setError(errorText(e, "não foi possível salvar")),
  });
  const set = (k: keyof typeof form) => (e: { target: { value: string } }) => setForm({ ...form, [k]: e.target.value });

  function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    save.mutate();
  }

  return (
    <form onSubmit={submit} className="space-y-4 border-b border-slate-200 bg-slate-50/60 p-4" aria-label="Conta de WhatsApp">
      <div className="grid gap-3 md:grid-cols-3">
        <Field label="Nome da conta">
          <input className={inputClass} required maxLength={80} value={form.name} onChange={set("name")} placeholder="Atendimento" />
        </Field>
        <Field label="Número (para exibir)" hint="Só para identificar aqui">
          <input className={inputClass} maxLength={30} value={form.display_phone} onChange={set("display_phone")} placeholder="(14) 3333-4444" />
        </Field>
        <Field label="ID do número de telefone" hint="Do Gerenciador do WhatsApp na Meta">
          <input
            className={inputClass}
            required
            inputMode="numeric"
            pattern="[0-9]{5,30}"
            value={form.phone_number_id}
            onChange={set("phone_number_id")}
            placeholder="109876543210987"
          />
        </Field>
        <div className="md:col-span-3">
          <Field label="Token de acesso" hint={account ? "Deixe vazio para manter o atual. Fica cifrado e não aparece de novo." : "Token permanente do usuário do sistema. Fica cifrado e não aparece de novo."}>
            <input
              className={inputClass}
              type="password"
              autoComplete="off"
              required={!account}
              minLength={20}
              value={form.token}
              onChange={set("token")}
              placeholder={account ? "••••••••" : "EAAG…"}
            />
          </Field>
        </div>
        <Field label="Nome do modelo aprovado">
          <input className={inputClass} required pattern="[a-z0-9_]{1,200}" value={form.template_name} onChange={set("template_name")} />
        </Field>
        <Field label="Idioma do modelo">
          <input className={inputClass} required value={form.template_lang} onChange={set("template_lang")} />
        </Field>
        <Field label="Número de teste" hint="Preenchido: todas as mensagens vão só para ele (para conferir antes de ligar)">
          <input className={inputClass} maxLength={30} value={form.test_phone} onChange={set("test_phone")} placeholder="(14) 99999-0000" />
        </Field>
      </div>
      <div className="flex flex-wrap items-center gap-4 text-sm">
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={form.is_default} onChange={(e) => setForm({ ...form, is_default: e.target.checked })} />
          Conta padrão dos avisos
        </label>
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={form.enabled} onChange={(e) => setForm({ ...form, enabled: e.target.checked })} />
          Ligada
        </label>
        <span className="flex-1" />
        <Button variant="secondary" onClick={() => onDone()}>
          Cancelar
        </Button>
        <Button type="submit" disabled={save.isPending}>
          Salvar
        </Button>
      </div>
      {error && (
        <p role="alert" className="rounded-md bg-red-50 px-3 py-2 text-sm text-red-700">
          {error}
        </p>
      )}
    </form>
  );
}

// ------------------------------------------------------------------ textos

function Templates({ admin }: { admin: boolean }) {
  const data = useQuery({ queryKey: ["message-templates"], queryFn: () => api<MessageTemplates>("/message-templates") });
  const [kind, setKind] = useState<MessageKind>("preventiva");
  if (!data.data) return <Card title="Textos das mensagens"><Loading /></Card>;
  const kinds = [...new Map(data.data.items.map((t) => [t.kind, t.kind_label])).entries()];
  const items = data.data.items.filter((t) => t.kind === kind);
  return (
    <Card title="Textos das mensagens">
      <p className="px-4 pt-3 text-sm text-slate-600">
        Um texto pronto para cada tipo de manutenção. Ao agendar, dá para ajustar o texto só daquela manutenção. Os campos entre chaves
        são trocados pelos dados de cada cliente.
      </p>
      <div role="tablist" aria-label="Tipo de manutenção" className="flex flex-wrap gap-1.5 px-4 pt-3">
        {kinds.map(([k, label]) => (
          <button
            key={k}
            role="tab"
            aria-selected={k === kind}
            onClick={() => setKind(k)}
            className={`rounded-full px-3 py-1.5 text-sm font-medium ${k === kind ? "bg-brand-600 text-white" : "border border-slate-300 text-slate-700 hover:bg-slate-100"}`}
          >
            {label}
          </button>
        ))}
      </div>
      <div className="grid gap-4 p-4 lg:grid-cols-2">
        {items.map((t) => (
          <TemplateEditor key={`${t.kind}-${t.moment}-${t.updated_at}`} t={t} placeholders={data.data.placeholders} admin={admin} />
        ))}
      </div>
    </Card>
  );
}

function TemplateEditor({ t, placeholders, admin }: { t: MessageTemplate; placeholders: Record<string, string>; admin: boolean }) {
  const qc = useQueryClient();
  const [body, setBody] = useState(t.body);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const ref = useRef<HTMLTextAreaElement>(null);
  const done = (text: string) => () => {
    setMsg({ ok: true, text });
    qc.invalidateQueries({ queryKey: ["message-templates"] });
  };
  const fail = (e: unknown) => setMsg({ ok: false, text: errorText(e, "não foi possível salvar") });
  const save = useMutation({
    mutationFn: () => api(`/message-templates/${t.kind}/${t.moment}`, { method: "PUT", body: { body } }),
    onSuccess: done("Texto salvo."),
    onError: fail,
  });
  const reset = useMutation({
    mutationFn: () => api(`/message-templates/${t.kind}/${t.moment}`, { method: "DELETE" }),
    onSuccess: done("Texto padrão restaurado."),
    onError: fail,
  });

  function insert(tag: string) {
    const el = ref.current;
    const at = el?.selectionStart ?? body.length;
    setBody(body.slice(0, at) + tag + body.slice(el?.selectionEnd ?? at));
    requestAnimationFrame(() => {
      el?.focus();
      el?.setSelectionRange(at + tag.length, at + tag.length);
    });
  }

  return (
    <section className="space-y-2 rounded-lg border border-slate-200 p-3" aria-label={`${t.kind_label} · ${t.moment_label}`}>
      <div className="flex items-center gap-2">
        <h3 className="font-semibold">{t.moment_label}</h3>
        <span className={`rounded-full px-2 py-0.5 text-xs ${t.is_default ? "bg-slate-100 text-slate-600" : "bg-brand-50 text-brand-700"}`}>
          {t.is_default ? "Texto padrão" : `Editado ${dateTime(t.updated_at)}`}
        </span>
      </div>
      <textarea
        ref={ref}
        className={`${inputClass} min-h-32`}
        aria-label={`Texto: ${t.kind_label}, ${t.moment_label}`}
        value={body}
        maxLength={900}
        disabled={!admin}
        onChange={(e) => setBody(e.target.value)}
      />
      {admin && <PlaceholderChips placeholders={placeholders} onInsert={insert} />}
      <MessagePreview body={body} />
      {admin && (
        <div className="flex flex-wrap items-center gap-2">
          <Button disabled={save.isPending || body.trim() === t.body || body.trim().length < 10} onClick={() => save.mutate()}>
            Salvar texto
          </Button>
          {!t.is_default && (
            <Button variant="secondary" disabled={reset.isPending} onClick={() => reset.mutate()}>
              Voltar ao padrão
            </Button>
          )}
          {msg && (
            <span role={msg.ok ? "status" : "alert"} className={`text-sm ${msg.ok ? "text-emerald-700" : "text-red-700"}`}>
              {msg.text}
            </span>
          )}
        </div>
      )}
    </section>
  );
}

// ------------------------------------------------------------------ histórico

export function MessageTable({ items }: { items: CustomerMessage[] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead className="border-b border-slate-200 bg-slate-50">
          <tr>
            <th className={th}>Quando</th>
            <th className={th}>Cliente</th>
            <th className={th}>Tipo</th>
            <th className={th}>Situação</th>
            <th className={th}>Mensagem</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {items.map((m) => {
            const [label, color] = messageStatus[m.status];
            return (
              <tr key={m.id} className="align-top">
                <td className={`${td} whitespace-nowrap text-slate-600`}>{dateTime(m.sent_at ?? m.created_at)}</td>
                <td className={td}>
                  {m.customer_name ?? "—"}
                  <span className="block text-xs text-slate-500">{m.phone ?? "sem celular"}</span>
                </td>
                <td className={`${td} whitespace-nowrap`}>{MOMENT_LABEL[m.moment]}</td>
                <td className={td}>
                  <span className={`font-medium ${color}`}>{label}</span>
                  {m.last_error && m.status !== "sent" && <span className="block max-w-xs text-xs text-slate-500">{m.last_error}</span>}
                </td>
                <td className={`${td} max-w-md text-slate-600`}>
                  <span className="line-clamp-2" title={m.body}>
                    {m.body}
                  </span>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function History() {
  const [status, setStatus] = useState<CustomerMessageStatus | "">("");
  const page = useQuery({
    queryKey: ["customer-messages", status],
    queryFn: () => api<CustomerMessagePage>(`/customer-messages?limit=100${status ? `&status=${status}` : ""}`),
    refetchInterval: 15_000,
  });
  const counts = page.data?.counts ?? {};
  return (
    <Card
      title="Últimas mensagens"
      actions={
        <select className={`${inputClass} w-48`} aria-label="Filtrar por situação" value={status} onChange={(e) => setStatus(e.target.value as CustomerMessageStatus | "")}>
          <option value="">Todas</option>
          {Object.entries(messageStatus).map(([k, [label]]) => (
            <option key={k} value={k}>
              {label} ({counts[k as CustomerMessageStatus] ?? 0})
            </option>
          ))}
        </select>
      }
    >
      {page.isLoading ? (
        <Loading />
      ) : !page.data?.items.length ? (
        <EmptyState title="Nenhuma mensagem ainda" text="Os avisos das manutenções com aviso ao cliente aparecem aqui." />
      ) : (
        <MessageTable items={page.data.items} />
      )}
    </Card>
  );
}
