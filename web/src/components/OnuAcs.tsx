import { useQuery } from "@tanstack/react-query";
import { api, type OnuCpe } from "../api";
import { ago, dateTime } from "../format";
import { Card } from "./ui";

/** "3 d 4 h", "5 h 02 min", "12 min" */
export function uptime(seconds: number | null): string {
  if (seconds === null) return "—";
  const m = Math.floor(seconds / 60);
  const h = Math.floor(m / 60);
  const d = Math.floor(h / 24);
  if (d > 0) return `${d} d ${h % 24} h`;
  if (h > 0) return `${h} h ${String(m % 60).padStart(2, "0")} min`;
  return `${m} min`;
}

const WAN: Record<string, { label: string; tone: string }> = {
  connected: { label: "Conectada", tone: "bg-emerald-100 text-emerald-800" },
  connecting: { label: "Conectando", tone: "bg-amber-100 text-amber-900" },
  disconnected: { label: "Desconectada", tone: "bg-red-100 text-red-800" },
  unconfigured: { label: "Sem configuração", tone: "bg-slate-100 text-slate-700" },
};

function Item({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <dt className="text-xs text-slate-500">{label}</dt>
      <dd className="text-sm">{children}</dd>
    </div>
  );
}

/**
 * Internet, telefone e aparelhos da rede do cliente, como o ACS TR-069 vê a ONU.
 * Some quando o ACS não conhece a ONU (ou a integração não está ligada).
 */
export function OnuAcs({ onuId }: { onuId: string }) {
  const { data: c } = useQuery({
    queryKey: ["onu-cpe", onuId],
    queryFn: () => api<OnuCpe | null>(`/onus/${onuId}/cpe`),
    refetchInterval: 60_000,
  });
  if (!c?.serial) return null;
  const wan = WAN[(c.wan_status ?? "").toLowerCase()] ?? { label: c.wan_status ?? "—", tone: "bg-slate-100 text-slate-700" };
  const active = c.hosts.filter((h) => h.active !== false);
  const swapAlert = c.acs_alerts.find((a) => a.rule === "pppoe_trocado");

  return (
    <Card
      title="Internet e telefone (ACS TR-069)"
      actions={
        <span className="text-xs text-slate-500" title={`última leitura completa: ${dateTime(c.tree_read_at)}`}>
          {c.online ? "falando com o ACS" : `sem falar com o ACS desde ${dateTime(c.last_inform)}`} · lido {ago(c.tree_read_at ?? c.updated_at)}
        </span>
      }
    >
      <div className="space-y-4 p-4">
        {c.pppoe_swapped && (
          <div role="alert" className="rounded-lg bg-red-50 px-4 py-3 text-sm text-red-900">
            <p className="font-semibold">PPPoE trocado</p>
            <p>
              Esta ONU está com o login <b className="font-mono">{c.pppoe ?? "—"}</b>
              {c.pppoe_expected && (
                <>
                  , mas o cadastrado para ela é <b className="font-mono">{c.pppoe_expected}</b>
                </>
              )}
              .
            </p>
            {swapAlert && <p className="mt-1 text-red-800">{swapAlert.title.replace(/^PPPoE trocado:\s*/i, "")}</p>}
            <p className="mt-1 text-red-800">Dá para corrigir sem visita: no ACS, reaplique o cadastro desta ONU (ou troque o login PPPoE).</p>
          </div>
        )}

        <dl className="grid gap-x-6 gap-y-3 sm:grid-cols-2 lg:grid-cols-4">
          <Item label="Internet (PPPoE)">
            <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${wan.tone}`}>{wan.label}</span>
          </Item>
          <Item label="Login PPPoE">
            <span className="font-mono">{c.pppoe ?? "—"}</span>
            {c.pppoe_expected && c.pppoe_expected !== c.pppoe && !c.pppoe_swapped && (
              <span className="block text-xs text-amber-800">cadastrado: {c.pppoe_expected}</span>
            )}
          </Item>
          <Item label="IP da WAN">
            <span className="font-mono">{c.wan_ip ?? "—"}</span>
          </Item>
          <Item label="Ligada há">{c.online ? uptime(c.uptime_s) : "—"}</Item>
          <Item label="Wi-Fi">{c.ssid ?? "—"}</Item>
          <Item label="Equipamento">
            {c.model ?? "—"}
            {c.sw_version && <span className="block text-xs text-slate-500">firmware {c.sw_version}</span>}
          </Item>
          <Item label="Telefone">
            {c.voip.filter((l) => l.enabled !== false).length === 0 ? (
              <span className="text-slate-500">sem linha configurada</span>
            ) : (
              <ul>
                {c.voip
                  .filter((l) => l.enabled !== false)
                  .map((l) => (
                    <li key={l.line}>
                      <span className={l.registered ? "text-emerald-700" : "text-red-700"}>
                        Linha {l.line}: {l.status ?? (l.registered ? "registrada" : "sem registro")}
                      </span>
                      {(l.number || l.username) && <span className="text-slate-500"> · {l.number ?? l.username}</span>}
                    </li>
                  ))}
              </ul>
            )}
          </Item>
          {c.client && <Item label="Cliente no ACS">{c.client}</Item>}
        </dl>

        <div>
          <h3 className="mb-2 text-sm font-semibold">
            Aparelhos na rede do cliente{" "}
            <span className="font-normal text-slate-500">
              ({active.length} conectado{active.length === 1 ? "" : "s"}
              {c.hosts.length > active.length ? `, ${c.hosts.length - active.length} desconectado(s)` : ""})
            </span>
          </h3>
          {c.hosts.length === 0 ? (
            <p className="text-sm text-slate-500">A ONU não informou aparelhos (bridge, ou o ACS ainda não leu).</p>
          ) : (
            <div className="overflow-x-auto rounded-lg border border-slate-200">
              <table className="w-full text-sm">
                <thead className="bg-slate-50 text-left text-xs text-slate-500">
                  <tr>
                    <th className="px-3 py-2 font-medium">Nome</th>
                    <th className="px-3 py-2 font-medium">MAC</th>
                    <th className="px-3 py-2 font-medium">IP</th>
                    <th className="px-3 py-2 font-medium">Conexão</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {c.hosts.map((h) => (
                    <tr key={h.mac} className={h.active === false ? "text-slate-400" : ""}>
                      <td className="px-3 py-1.5">{h.name ?? "—"}</td>
                      <td className="px-3 py-1.5 font-mono text-xs">{h.mac}</td>
                      <td className="px-3 py-1.5 font-mono text-xs">{h.ip ?? "—"}</td>
                      <td className="px-3 py-1.5">
                        {h.interface ?? "—"}
                        {h.active === false && " · desconectado"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>
    </Card>
  );
}
