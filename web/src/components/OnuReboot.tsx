import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { api, ApiError, type OnuCommand } from "../api";
import { ago, dateTime } from "../format";
import { useToast } from "../toast";
import { Button, inputClass } from "./ui";

const ACTIVE = new Set<OnuCommand["status"]>(["pending", "sent"]);

/** Situação do último reinício, em linguagem de NOC. */
function describe(c: OnuCommand, online: boolean | null): { text: string; tone: "info" | "ok" | "error" } {
  if (c.status === "pending") return { text: "Aguardando o coletor pegar o comando…", tone: "info" };
  if (c.status === "sent") return { text: "Comando enviado à OLT…", tone: "info" };
  if (c.status === "failed") return { text: `Não reiniciou: ${c.error ?? "erro desconhecido"}`, tone: "error" };
  const recent = c.finished_at && Date.now() - new Date(c.finished_at).getTime() < 5 * 60_000;
  if (recent && online === false) return { text: "A OLT aceitou o comando: a ONU está reiniciando (1 a 2 min)…", tone: "info" };
  return { text: "Reiniciada pela OLT.", tone: "ok" };
}

/**
 * Botão "Reiniciar ONU" com confirmação e o andamento do comando. A Lumio só registra o
 * pedido; o coletor, na rede do provedor, manda o reset à OLT.
 */
export function OnuReboot({ onuId, online }: { onuId: string; online: boolean | null }) {
  const qc = useQueryClient();
  const toast = useToast();
  const [confirming, setConfirming] = useState(false);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const { data } = useQuery({
    queryKey: ["onu", onuId, "commands"],
    queryFn: () => api<OnuCommand[]>(`/onus/${onuId}/commands`),
    // enquanto o comando anda, acompanha de perto; depois, devagar
    refetchInterval: (q) => {
      const last = q.state.data?.[0];
      if (!last) return 60_000;
      const fresh = last.finished_at && Date.now() - new Date(last.finished_at).getTime() < 5 * 60_000;
      return ACTIVE.has(last.status) || fresh ? 3_000 : 60_000;
    },
  });
  const last = data?.[0];
  const running = !!last && ACTIVE.has(last.status);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api<OnuCommand>(`/onus/${onuId}/reboot`, { method: "POST", body: { reason: reason.trim() || null } });
      setConfirming(false);
      setReason("");
      toast("Reinício pedido: o coletor vai mandar à OLT.", "ok");
      await qc.invalidateQueries({ queryKey: ["onu", onuId, "commands"] });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "não foi possível pedir o reinício");
    } finally {
      setBusy(false);
    }
  }

  const status = last ? describe(last, online) : null;
  const toneClass = { info: "bg-sky-50 text-sky-800", ok: "bg-emerald-50 text-emerald-800", error: "bg-red-50 text-red-700" };

  return (
    <div className="space-y-2">
      {!confirming ? (
        <Button variant="secondary" onClick={() => setConfirming(true)} disabled={running}>
          {running ? "Reiniciando…" : "Reiniciar ONU"}
        </Button>
      ) : (
        <form onSubmit={submit} className="space-y-2 rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm" aria-label="Confirmar reinício">
          <p className="text-amber-900">
            <b>Reiniciar esta ONU?</b> O cliente fica sem internet por 1 a 2 minutos. A queda não abre chamado nem manda aviso.
          </p>
          <input
            className={inputClass}
            placeholder="Motivo (opcional), ex.: cliente sem navegação"
            value={reason}
            maxLength={200}
            onChange={(e) => setReason(e.target.value)}
            aria-label="Motivo do reinício"
          />
          {error && (
            <p role="alert" className="text-red-700">
              {error}
            </p>
          )}
          <div className="flex gap-2">
            <Button type="submit" disabled={busy}>
              {busy ? "Pedindo…" : "Confirmar reinício"}
            </Button>
            <Button variant="secondary" onClick={() => setConfirming(false)}>
              Cancelar
            </Button>
          </div>
        </form>
      )}
      {last && status && (
        <p role="status" className={`rounded-md px-3 py-2 text-xs ${toneClass[status.tone]}`} title={dateTime(last.created_at)}>
          {status.text}{" "}
          <span className="opacity-75">
            · pedido {last.requested_by_name ? `por ${last.requested_by_name} ` : ""}
            {ago(last.created_at)}
            {last.reason && ` · ${last.reason}`}
          </span>
        </p>
      )}
    </div>
  );
}
