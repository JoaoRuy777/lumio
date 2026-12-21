import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { api, type HeatData, type HeatLayerName, type HeatScope } from "../api";
import { HEAT_GRADIENTS } from "./heatLayer";
import { Card } from "./ui";

export const HEAT_LAYERS: { id: HeatLayerName; label: string; hint: string }[] = [
  { id: "outages", label: "Quedas", hint: "onde os clientes mais ficaram sem serviço (sem contar reinício e manutenção)" },
  { id: "signal", label: "Sinal fraco", hint: "clientes online com sinal abaixo de -22 dBm: candidatos a manutenção preventiva" },
  { id: "occupancy", label: "Ocupação das CTOs", hint: "onde as caixas estão cheias: falta porta para vender" },
];
const PERIODS = [7, 30, 90];

/** Mapa de calor só do pedaço filtrado (cidade, OLT, PON, bairro), não da rede toda. */
export function useHeat(on: boolean, layer: HeatLayerName, days: number, scope: HeatScope = {}) {
  const q = new URLSearchParams({ layer, days: String(days) });
  for (const [k, v] of Object.entries(scope)) if (v) q.set(k, v);
  return useQuery({
    queryKey: ["map", "heat", layer, days, scope.city ?? "", scope.olt ?? "", scope.pon ?? "", scope.district ?? ""],
    queryFn: () => api<HeatData>(`/map/heat?${q}`),
    enabled: on,
    refetchInterval: 60_000,
  });
}

function totalText(h: HeatData): string {
  if (h.layer === "outages") return `${h.total} ${h.total === 1 ? "queda" : "quedas"} nos últimos ${h.days} dias`;
  if (h.layer === "signal") return `${h.total} ${h.total === 1 ? "cliente" : "clientes"} com sinal fraco`;
  return `${h.total} ${h.total === 1 ? "CTO cheia" : "CTOs cheias"}`;
}

function valueText(h: HeatData, v: number): string {
  if (h.layer === "outages") return `${v}`;
  if (h.layer === "signal") return `${v.toFixed(1).replace(".", ",")} dBm`;
  return `${v}%`;
}

/** Controles do mapa de calor e os pontos críticos da camada. */
export function HeatPanel({
  layer,
  days,
  onLayer,
  onDays,
  data,
  loading,
  onFocus,
}: {
  layer: HeatLayerName;
  days: number;
  onLayer: (l: HeatLayerName) => void;
  onDays: (d: number) => void;
  data: HeatData | undefined;
  loading: boolean;
  onFocus: (lat: number, lon: number) => void;
}) {
  const info = HEAT_LAYERS.find((l) => l.id === layer)!;
  const stops = Object.entries(HEAT_GRADIENTS[layer]).sort((a, b) => Number(a[0]) - Number(b[0])).map(([at, color]) => `${color} ${Number(at) * 100}%`);
  return (
    <Card title="Mapa de calor">
      <div className="space-y-3 p-3 text-sm">
        <div role="radiogroup" aria-label="Camada do mapa de calor" className="grid grid-cols-3 gap-1 rounded-lg bg-slate-100 p-1">
          {HEAT_LAYERS.map((l) => (
            <button
              key={l.id}
              type="button"
              role="radio"
              aria-checked={layer === l.id}
              onClick={() => onLayer(l.id)}
              className={`rounded-md px-1 py-1 text-xs font-medium ${layer === l.id ? "bg-surface text-slate-900 shadow-sm" : "text-slate-600 hover:text-slate-900"}`}
            >
              {l.label}
            </button>
          ))}
        </div>
        <p className="text-xs text-slate-500">{info.hint}</p>
        {layer === "outages" && (
          <label className="flex items-center gap-2 text-xs text-slate-600">
            Período
            <select className="rounded border border-slate-300 px-1.5 py-0.5" value={days} onChange={(e) => onDays(Number(e.target.value))}>
              {PERIODS.map((d) => (
                <option key={d} value={d}>
                  últimos {d} dias
                </option>
              ))}
            </select>
          </label>
        )}
        <div>
          <div className="h-2 rounded-full" style={{ background: `linear-gradient(to right, ${stops.join(", ")})` }} aria-hidden />
          <div className="mt-0.5 flex justify-between text-[11px] text-slate-500">
            <span>menos</span>
            <span>mais</span>
          </div>
        </div>
        {loading || !data ? (
          <p className="text-xs text-slate-500">Carregando…</p>
        ) : (
          <>
            <p className="font-medium" role="status">
              {totalText(data)}
            </p>
            {data.hotspots.length === 0 ? (
              <p className="text-xs text-slate-500">Nada de crítico nesta camada.</p>
            ) : (
              <div>
                <p className="mb-1 text-xs font-medium uppercase tracking-wide text-slate-500">Pontos críticos</p>
                <ol className="divide-y divide-slate-100">
                  {data.hotspots.map((h, i) => (
                    <li key={`${h.label}-${i}`} className="flex items-start gap-2 py-1.5">
                      <span className="w-4 pt-0.5 text-right text-xs tabular-nums text-slate-400">{i + 1}</span>
                      <div className="min-w-0 flex-1">
                        <button type="button" className="block max-w-full truncate text-left font-medium hover:underline" onClick={() => onFocus(h.lat, h.lon)}>
                          {h.label}
                        </button>
                        <p className="text-xs text-slate-500">{h.detail}</p>
                      </div>
                      <div className="text-right">
                        <span className="text-xs font-semibold tabular-nums">{valueText(data, h.value)}</span>
                        {h.cto_id && (
                          <Link to={`/ctos/${h.cto_id}`} className="block text-[11px] text-brand-600 hover:underline">
                            ver CTO
                          </Link>
                        )}
                      </div>
                    </li>
                  ))}
                </ol>
              </div>
            )}
          </>
        )}
      </div>
    </Card>
  );
}
