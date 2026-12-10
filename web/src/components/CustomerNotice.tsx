import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { api, type MessageKind, type MessageTemplates, type WhatsAppAccount } from "../api";
import { MessagePreview } from "./MessagePreview";
import { Field, inputClass } from "./ui";

export interface NoticeValue {
  notify: boolean;
  accountId: string;
  beforeH: number;
  /** texto só desta manutenção; null = o texto do tipo (tela Mensagens aos clientes) */
  msgBefore: string | null;
  msgAfter: string | null;
}

export const emptyNotice: NoticeValue = { notify: false, accountId: "", beforeH: 24, msgBefore: null, msgAfter: null };

/** Campos da API (notify_customers, whatsapp_account_id...) a partir do aviso. */
export function noticeBody(v: NoticeValue, templates: MessageTemplates | undefined, kind: MessageKind) {
  const tpl = (moment: "before" | "after") => templates?.items.find((t) => t.kind === kind && t.moment === moment)?.body;
  const own = (value: string | null, moment: "before" | "after") => (v.notify && value !== null && value !== tpl(moment) ? value : null);
  return {
    notify_customers: v.notify,
    whatsapp_account_id: v.notify && v.accountId ? v.accountId : null,
    notify_before_h: v.beforeH,
    msg_before: own(v.msgBefore, "before"),
    msg_after: own(v.msgAfter, "after"),
  };
}

export function useTemplates(enabled: boolean) {
  return useQuery({ queryKey: ["message-templates"], queryFn: () => api<MessageTemplates>("/message-templates"), enabled });
}

/** "Aviso aos clientes por WhatsApp": conta, horas antes e os dois textos (prontos do tipo, editáveis). */
export function CustomerNotice({
  kind,
  value,
  onChange,
  audience,
  start,
  end,
  className = "",
}: {
  kind: MessageKind;
  value: NoticeValue;
  onChange: (v: NoticeValue) => void;
  audience: ReactNode;
  start?: string;
  end?: string;
  className?: string;
}) {
  const accounts = useQuery({ queryKey: ["whatsapp-accounts"], queryFn: () => api<WhatsAppAccount[]>("/whatsapp/accounts") });
  const templates = useTemplates(value.notify);
  const active = accounts.data?.filter((a) => a.enabled) ?? [];
  const templateOf = (moment: "before" | "after") => templates.data?.items.find((t) => t.kind === kind && t.moment === moment)?.body ?? "";
  const set = (patch: Partial<NoticeValue>) => onChange({ ...value, ...patch });
  const iso = (local?: string) => (local ? new Date(local).toISOString() : undefined);

  return (
    <fieldset className={`space-y-3 rounded-lg border border-slate-200 p-3 ${className}`}>
      <legend className="px-1 text-sm font-medium text-slate-700">Aviso aos clientes por WhatsApp</legend>
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={value.notify} onChange={(e) => set({ notify: e.target.checked })} />
        Avisar os clientes afetados (antes e ao finalizar)
      </label>
      {value.notify && accounts.data && active.length === 0 && (
        <p className="rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-800">
          Nenhuma conta de WhatsApp ativa. Cadastre em{" "}
          <a href="/mensagens" className="font-medium underline">
            Mensagens aos clientes
          </a>
          .
        </p>
      )}
      {value.notify && active.length > 0 && (
        <>
          <div className="grid gap-3 md:grid-cols-3">
            <Field label="Enviar pela conta">
              <select className={inputClass} value={value.accountId} onChange={(e) => set({ accountId: e.target.value })}>
                <option value="">Conta padrão</option>
                {active.map((a) => (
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
                value={value.beforeH}
                onChange={(e) => set({ beforeH: Math.max(0, Math.min(168, Number(e.target.value) || 0)) })}
              />
            </Field>
            <div className="text-sm text-slate-600 md:pt-6" aria-live="polite">
              {audience}
            </div>
          </div>
          <div className="grid gap-4 lg:grid-cols-2">
            {(
              [
                ["before", "Aviso antes", value.msgBefore, "msgBefore"],
                ["after", "Ao finalizar", value.msgAfter, "msgAfter"],
              ] as const
            ).map(([moment, label, own, key]) => {
              const body = own ?? templateOf(moment);
              return (
                <div key={moment} className="space-y-2">
                  <Field label={`Texto: ${label}`} hint="Texto pronto do tipo escolhido; ajuste se quiser (vale só para esta janela)">
                    <textarea className={`${inputClass} min-h-28`} maxLength={900} value={body} onChange={(e) => set({ [key]: e.target.value })} />
                  </Field>
                  {body && <MessagePreview body={body} startsAt={iso(start)} endsAt={iso(end)} />}
                  {own !== null && own !== templateOf(moment) && (
                    <button type="button" className="text-xs font-medium text-brand-700 hover:underline" onClick={() => set({ [key]: null })}>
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
  );
}
