import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { api, ApiError, type OnuSignal as Signal } from "../api";
import { dbm, RX_LIMIT_DBM } from "../format";
import { Button } from "./ui";

const POLL_MS = 700;
const GIVE_UP_MS = 45_000; // o coletor varre a fila a cada 15 s se o aviso se perder

const CAUSE: Record<string, string> = {
  dying_gasp: "falta de energia no cliente",
  los: "perda de sinal óptico",
  losi: "perda de sinal óptico",
  lofi: "perda de sinal óptico",
  reset: "reinício",
};

/** "Consultar sinal agora": lê só esta ONU na OLT, na hora, sem esperar a coleta de hora em hora. */
export function OnuSignal({ onuId, compact = false }: { onuId: string; compact?: boolean }) {
  const qc = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [signal, setSignal] = useState<Signal | null>(null);
  const [error, setError] = useState<string | null>(null);
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false; // saiu da tela: para de perguntar
    };
  }, []);

  async function run() {
    setBusy(true);
    setError(null);
    setSignal(null);
    try {
      let s = await api<Signal>(`/onus/${onuId}/signal`, { method: "POST" });
      const limit = Date.now() + GIVE_UP_MS;
      while (alive.current && (s.status === "pending" || s.status === "sent")) {
        if (Date.now() > limit) throw new Error("o coletor não respondeu; tente de novo");
        await new Promise((r) => setTimeout(r, POLL_MS));
        if (!alive.current) return;
        s = await api<Signal>(`/onus/${onuId}/signal/${s.id}`);
      }
      if (!alive.current) return;
      if (s.status === "failed" || !s.result) setError(s.error ?? "a OLT não devolveu a leitura");
      else {
        setSignal(s);
        void qc.invalidateQueries({ queryKey: ["onu", onuId], exact: true }); // "RX agora" da página
      }
    } catch (err) {
      if (alive.current) setError(err instanceof ApiError || err instanceof Error ? err.message : "não foi possível consultar o sinal");
    } finally {
      if (alive.current) setBusy(false);
    }
  }

  const r = signal?.result;
  const low = r?.rx_dbm != null && r.rx_dbm < RX_LIMIT_DBM;
  const tone = !r?.online || low ? "bg-red-50 text-red-700" : "bg-emerald-50 text-emerald-800";
  const label = busy ? "Consultando…" : signal || error ? "Consultar de novo" : "Consultar sinal agora";

  return (
    <div className={compact ? "mt-1 space-y-1" : "space-y-2"}>
      {compact ? (
        <button type="button" onClick={run} disabled={busy} className="text-xs font-medium text-brand-600 hover:underline disabled:opacity-60">
          {label}
        </button>
      ) : (
        <Button onClick={run} disabled={busy}>
          {label}
        </Button>
      )}
      {error && (
        <p role="alert" className="rounded-md bg-red-50 px-3 py-2 text-xs text-red-700">
          {error}
        </p>
      )}
      {signal && r && (
        <p role="status" className={`rounded-md px-3 py-2 text-xs ${tone}`}>
          {r.online ? (
            <>
              <b>RX {dbm(r.rx_dbm)}</b> · TX {dbm(r.tx_dbm)}
              {low && ` · abaixo do limite (${RX_LIMIT_DBM} dBm)`}
            </>
          ) : (
            <b>ONU offline agora{r.cause && CAUSE[r.cause] ? `: ${CAUSE[r.cause]}` : ""}</b>
          )}
          {signal.finished_at && <span className="opacity-75"> · lido às {new Date(signal.finished_at).toLocaleTimeString("pt-BR")}</span>}
        </p>
      )}
    </div>
  );
}
