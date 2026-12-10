import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Fragment, useState, type FormEvent } from "react";
import {
  api,
  ApiError,
  type CustomerMessagePage,
  type MaintenanceAudience,
  type MaintenanceState,
  type MaintenanceWindow,
  type MessageKind,
  type MessageTemplates,
  type OltList,
  type Pon,
  type WhatsAppAccount,
} from "../api";
import { scope } from "../components/MaintenanceBanner";
import { MessagePreview } from "../components/MessagePreview";
import { Button, Card, Field, inputClass, td, th } from "../components/ui";
import { dateTime } from "../format";
import { MessageTable, messageStatus } from "./MessagesPage";

const KINDS: [MessageKind, string][] = [
  ["preventiva", "Preventiva"],
  ["corretiva", "Corretiva"],
  ["emergencial", "Emergencial"],
  ["troca_equipamento", "Troca de equipamento"],
  ["migracao", "Migração de OLT/PON"],
];
const kindLabel = Object.fromEntries(KINDS) as Record<MessageKind, string>;

const DURATIONS = [
  { label: "30 min", min: 30 },
  { label: "1 h", min: 60 },
  { label: "2 h", min: 120 },
  { label: "4 h", min: 240 },
];

const STATE: Record<MaintenanceState, [string, string]> = {
  active: ["Em andamento", "bg-sky-50 text-sky-800 ring-sky-600/20"],
  scheduled: ["Agendada", "bg-brand-50 text-brand-700 ring-brand-600/20"],
  finished: ["Encerrada", "bg-slate-100 text-slate-600 ring-slate-500/20"],
  cancelled: ["Cancelada", "bg-slate-100 text-slate-500 ring-slate-500/20"],
};

/** "2026-11-08T02:00" (campo datetime-local, hora local) a partir de um Date. */
function localInput(d: Date) {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function nextQuarter() {
  const d = new Date();
  d.setSeconds(0, 0);
  d.setMinutes(Math.ceil((d.getMinutes() + 1) / 15) * 15);
  return d;
}

export function MaintenancePage() {
  const qc = useQueryClient();
  const olts = useQuery({ queryKey: ["olts"], queryFn: () => api<OltList>("/olts") });
  const list = useQuery({
    queryKey: ["maintenance", "all"],
    queryFn: () => api<MaintenanceWindow[]>("/maintenance"),
    refetchInterval: 30_000,
  });

  const [oltId, setOltId] = useState("");
  const [ponId, setPonId] = useState("");
  const [reason, setReason] = useState("");
  const [start, setStart] = useState(() => localInput(nextQuarter()));
  const [end, setEnd] = useState(() => localInput(new Date(nextQuarter().getTime() + 2 * 3_600_000)));
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const [kind, setKind] = useState<MessageKind>("preventiva");
  const [notify, setNotify] = useState(false);
  const [accountId, setAccountId] = useState("");
  const [beforeH, setBeforeH] = useState(24);
  // texto só desta manutenção; null = o texto do tipo (tela Mensagens aos clientes)
  const [msgBefore, setMsgBefore] = useState<string | null>(null);
  const [msgAfter, setMsgAfter] = useState<string | null>(null);

  const accounts = useQuery({ queryKey: ["whatsapp-accounts"], queryFn: () => api<WhatsAppAccount[]>("/whatsapp/accounts") });
  const templates = useQuery({
    queryKey: ["message-templates"],
    queryFn: () => api<MessageTemplates>("/message-templates"),
    enabled: notify,
  });
  const templateOf = (moment: "before" | "after") =>
    templates.data?.items.find((t) => t.kind === kind && t.moment === moment)?.body ?? "";
  const audience = useQuery({
    queryKey: ["maintenance-audience", oltId, ponId],
    queryFn: () => api<MaintenanceAudience>(`/maintenance/audience?olt_id=${oltId}${ponId ? `&pon_id=${ponId}` : ""}`),
    enabled: !!oltId && notify,
  });
  const activeAccounts = accounts.data?.filter((a) => a.enabled) ?? [];

  const pons = useQuery({
    queryKey: ["pons", oltId],
    queryFn: () => api<Pon[]>(`/olts/${oltId}/pons`),
    enabled: !!oltId,
  });

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["maintenance"] });
    qc.invalidateQueries({ queryKey: ["overview"] });
  };
  const create = useMutation({
    mutationFn: () =>
      api<MaintenanceWindow>("/maintenance", {
        method: "POST",
        body: {
          olt_id: oltId,
          pon_id: ponId || null,
          reason,
          starts_at: new Date(start).toISOString(),
          ends_at: new Date(end).toISOString(),
          kind,
          notify_customers: notify,
          whatsapp_account_id: notify && accountId ? accountId : null,
          notify_before_h: beforeH,
          msg_before: notify && msgBefore !== null && msgBefore !== templateOf("before") ? msgBefore : null,
          msg_after: notify && msgAfter !== null && msgAfter !== templateOf("after") ? msgAfter : null,
        },
      }),
    onSuccess: (w) => {
      setError(null);
      setSaved(
        `Manutenção ${w.state === "active" ? "iniciada" : "agendada"}: ${scope(w)}.` +
          (w.notify_customers ? " Os clientes serão avisados por WhatsApp." : ""),
      );
      setReason("");
      setMsgBefore(null);
      setMsgAfter(null);
      refresh();
    },
    onError: (e) => {
      setSaved(null);
      setError(e instanceof ApiError ? e.message : "não foi possível agendar");
    },
  });
  const end_ = useMutation({
    mutationFn: (id: string) => api<MaintenanceWindow>(`/maintenance/${id}/end`, { method: "POST" }),
    onSuccess: refresh,
    onError: (e) => setError(e instanceof ApiError ? e.message : "não foi possível encerrar"),
  });

  function submit(e: FormEvent) {
    e.preventDefault();
    create.mutate();
  }

  const setDuration = (min: number) => setEnd(localInput(new Date(new Date(start).getTime() + min * 60_000)));
  const items = list.data ?? [];
  const open = items.filter((w) => w.state === "active" || w.state === "scheduled");
  const past = items.filter((w) => w.state === "finished" || w.state === "cancelled");

  return (
    <div className="space-y-5">
      <div>
        <p className="text-sm text-slate-500">Rede</p>
        <h1 className="text-2xl font-bold tracking-tight">Manutenções programadas</h1>
        <p className="mt-1 max-w-3xl text-sm text-slate-600">
          Durante a janela, os alarmes da OLT (ou da PON escolhida) continuam aparecendo no painel, marcados como manutenção, mas{" "}
          <b>não disparam e-mail nem webhook</b>. Fora dela, tudo volta ao normal sozinho.
        </p>
      </div>

      <Card title="Agendar manutenção">
        <form onSubmit={submit} className="grid gap-4 p-4 md:grid-cols-2 xl:grid-cols-4" aria-label="Agendar manutenção">
          <Field label="OLT">
            <select
              className={inputClass}
              required
              value={oltId}
              onChange={(e) => {
                setOltId(e.target.value);
                setPonId("");
              }}
            >
              <option value="">Escolha a OLT…</option>
              {olts.data?.items.map((o) => (
                <option key={o.id} value={o.id}>
                  {o.name}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Abrangência" hint="Uma PON só, ou a OLT inteira">
            <select className={inputClass} value={ponId} onChange={(e) => setPonId(e.target.value)} disabled={!oltId}>
              <option value="">OLT inteira</option>
              {pons.data?.map((p) => (
                <option key={p.id} value={p.id}>
                  PON {p.name}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Tipo">
            <select
              className={inputClass}
              value={kind}
              onChange={(e) => {
                setKind(e.target.value as MessageKind);
                setMsgBefore(null);
                setMsgAfter(null);
              }}
            >
              {KINDS.map(([k, label]) => (
                <option key={k} value={k}>
                  {label}
                </option>
              ))}
            </select>
          </Field>
          <div>
            <Field label="Motivo" hint="Aparece no painel e no chamado dos alarmes da janela">
              <input
                className={inputClass}
                required
                minLength={3}
                maxLength={300}
                value={reason}
                onChange={(e) => setReason(e.target.value)}
                placeholder="Ex.: troca do splitter da Rua 7; atualização de firmware"
              />
            </Field>
          </div>
          <Field label="Início">
            <input type="datetime-local" className={inputClass} required value={start} onChange={(e) => setStart(e.target.value)} />
          </Field>
          <Field label="Fim">
            <input type="datetime-local" className={inputClass} required value={end} onChange={(e) => setEnd(e.target.value)} />
          </Field>
          <div className="flex flex-wrap items-end gap-2 md:col-span-2">
            <span className="w-full text-sm text-slate-600 xl:w-auto xl:pb-2">Duração:</span>
            {DURATIONS.map((d) => (
              <button
                key={d.min}
                type="button"
                className="rounded-full border border-slate-300 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100"
                onClick={() => setDuration(d.min)}
              >
                {d.label}
              </button>
            ))}
            <span className="flex-1" />
            <Button
              variant="secondary"
              onClick={() => {
                const now = new Date();
                setStart(localInput(now));
                setEnd(localInput(new Date(now.getTime() + 2 * 3_600_000)));
              }}
            >
              Começar agora
            </Button>
            <Button type="submit" disabled={create.isPending}>
              Agendar
            </Button>
          </div>
          <fieldset className="space-y-3 rounded-lg border border-slate-200 p-3 md:col-span-2 xl:col-span-4">
            <legend className="px-1 text-sm font-medium text-slate-700">Aviso aos clientes por WhatsApp</legend>
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={notify} onChange={(e) => setNotify(e.target.checked)} />
              Avisar os clientes afetados (antes e ao finalizar)
            </label>
            {notify && activeAccounts.length === 0 && (
              <p className="rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-800">
                Nenhuma conta de WhatsApp ativa. Cadastre em{" "}
                <a href="/mensagens" className="font-medium underline">
                  Mensagens aos clientes
                </a>
                .
              </p>
            )}
            {notify && activeAccounts.length > 0 && (
              <>
                <div className="grid gap-3 md:grid-cols-3">
                  <Field label="Enviar pela conta">
                    <select className={inputClass} value={accountId} onChange={(e) => setAccountId(e.target.value)}>
                      <option value="">Conta padrão</option>
                      {activeAccounts.map((a) => (
                        <option key={a.id} value={a.id}>
                          {a.name}
                          {a.test_phone ? " (modo teste)" : ""}
                        </option>
                      ))}
                    </select>
                  </Field>
                  <Field label="Aviso antes (horas)" hint="0 = avisa só no início">
                    <input
                      type="number"
                      min={0}
                      max={168}
                      className={inputClass}
                      value={beforeH}
                      onChange={(e) => setBeforeH(Math.max(0, Math.min(168, Number(e.target.value) || 0)))}
                    />
                  </Field>
                  <div className="text-sm text-slate-600 md:pt-6" aria-live="polite">
                    {!oltId ? (
                      "Escolha a OLT para ver quantos clientes são afetados."
                    ) : audience.data ? (
                      <>
                        <b>{audience.data.customers}</b> clientes afetados · <b>{audience.data.with_phone}</b> recebem
                        {audience.data.without_phone > 0 && ` · ${audience.data.without_phone} sem celular`}
                        {audience.data.opted_out > 0 && ` · ${audience.data.opted_out} pediram para não receber`}
                      </>
                    ) : (
                      "Contando clientes…"
                    )}
                  </div>
                </div>
                <div className="grid gap-4 lg:grid-cols-2">
                  {(
                    [
                      ["before", "Aviso antes", msgBefore, setMsgBefore],
                      ["after", "Ao finalizar", msgAfter, setMsgAfter],
                    ] as const
                  ).map(([moment, label, value, setValue]) => {
                    const body = value ?? templateOf(moment);
                    return (
                      <div key={moment} className="space-y-2">
                        <Field label={`Texto: ${label}`} hint="Texto pronto do tipo escolhido; ajuste se quiser (vale só para esta manutenção)">
                          <textarea
                            className={`${inputClass} min-h-28`}
                            maxLength={900}
                            value={body}
                            onChange={(e) => setValue(e.target.value)}
                          />
                        </Field>
                        {body && (
                          <MessagePreview
                            body={body}
                            startsAt={start ? new Date(start).toISOString() : undefined}
                            endsAt={end ? new Date(end).toISOString() : undefined}
                          />
                        )}
                        {value !== null && value !== templateOf(moment) && (
                          <button type="button" className="text-xs font-medium text-brand-700 hover:underline" onClick={() => setValue(null)}>
                            Voltar ao texto do tipo
                          </button>
                        )}
                      </div>
                    );
                  })}
                </div>
              </>
            )}
          </fieldset>
          {(error || saved) && (
            <p
              role={error ? "alert" : "status"}
              className={`rounded-md px-3 py-2 text-sm md:col-span-2 xl:col-span-4 ${error ? "bg-red-50 text-red-700" : "bg-emerald-50 text-emerald-800"}`}
            >
              {error ?? saved}
            </p>
          )}
        </form>
      </Card>

      <WindowTable
        title="Em andamento e agendadas"
        items={open}
        empty="Nenhuma manutenção em andamento ou agendada."
        onEnd={(id) => end_.mutate(id)}
        busy={end_.isPending}
      />
      <WindowTable title="Últimos 30 dias" items={past} empty="Nenhuma manutenção encerrada nos últimos 30 dias." />
    </div>
  );
}

function WindowTable({
  title,
  items,
  empty,
  onEnd,
  busy,
}: {
  title: string;
  items: MaintenanceWindow[];
  empty: string;
  onEnd?: (id: string) => void;
  busy?: boolean;
}) {
  const [openId, setOpenId] = useState<string | null>(null);
  return (
    <Card title={title}>
      {items.length === 0 ? (
        <p className="px-4 py-8 text-center text-sm text-slate-500">{empty}</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="border-b border-slate-200 bg-slate-50">
              <tr>
                <th className={th}>Situação</th>
                <th className={th}>Onde</th>
                <th className={th}>Motivo</th>
                <th className={th}>Período</th>
                <th className={th}>Alarmes sem aviso</th>
                <th className={th}>WhatsApp</th>
                {onEnd && <th className={th} aria-label="Ações" />}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {items.map((w) => {
                const [label, cls] = STATE[w.state];
                return (
                  <Fragment key={w.id}>
                  <tr>
                    <td className={td}>
                      <span
                        className={`inline-flex rounded-full px-2 py-0.5 text-xs font-medium whitespace-nowrap ring-1 ring-inset ${cls}`}
                      >
                        {label}
                      </span>
                    </td>
                    <td className={`${td} font-medium`}>{scope(w)}</td>
                    <td className={td}>
                      <span className="mr-1 text-xs font-medium text-slate-500 uppercase">{kindLabel[w.kind]}</span>
                      <span className="block">{w.reason}</span>
                      {w.created_by && <span className="block text-xs text-slate-500">por {w.created_by}</span>}
                    </td>
                    <td className={`${td} whitespace-nowrap text-slate-600`}>
                      {dateTime(w.starts_at)}
                      <span className="block">até {dateTime(w.ends_at)}</span>
                    </td>
                    <td className={`${td} tabular-nums`}>{w.alarms_silenced}</td>
                    <td className={td}>
                      <MessagesCell w={w} open={openId === w.id} onToggle={() => setOpenId(openId === w.id ? null : w.id)} />
                    </td>
                    {onEnd && (
                      <td className={`${td} text-right`}>
                        <Button variant="secondary" disabled={busy} onClick={() => onEnd(w.id)}>
                          {w.state === "active" ? "Encerrar agora" : "Cancelar"}
                        </Button>
                      </td>
                    )}
                  </tr>
                  {openId === w.id && (
                    <tr>
                      <td colSpan={onEnd ? 7 : 6} className="bg-slate-50/60 p-0">
                        <WindowMessages id={w.id} />
                      </td>
                    </tr>
                  )}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

function MessagesCell({ w, open, onToggle }: { w: MaintenanceWindow; open: boolean; onToggle: () => void }) {
  if (!w.notify_customers) return <span className="text-slate-400">—</span>;
  const total = Object.values(w.messages).reduce((a, b) => a + (b ?? 0), 0);
  if (total === 0)
    return (
      <span className="text-xs text-slate-500">
        {w.state === "scheduled" ? `Aviso ${w.notify_before_h} h antes` : "Montando a fila…"}
      </span>
    );
  return (
    <button type="button" onClick={onToggle} aria-expanded={open} className="text-left text-xs hover:underline">
      {(Object.entries(w.messages) as [keyof typeof messageStatus, number][]).map(([st, n]) => (
        <span key={st} className={`block ${messageStatus[st][1]}`}>
          {n} {messageStatus[st][0].toLowerCase()}
        </span>
      ))}
      <span className="font-medium text-brand-700">{open ? "Esconder" : "Ver mensagens"}</span>
    </button>
  );
}

function WindowMessages({ id }: { id: string }) {
  const page = useQuery({
    queryKey: ["customer-messages", "window", id],
    queryFn: () => api<CustomerMessagePage>(`/customer-messages?source_id=${id}&limit=500`),
    refetchInterval: 15_000,
  });
  if (!page.data) return <p className="px-4 py-3 text-sm text-slate-500">Carregando…</p>;
  return <MessageTable items={page.data.items} />;
}
