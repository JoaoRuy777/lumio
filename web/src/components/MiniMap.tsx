import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router";
import { api, fetchMap, type CustomerState, type MapCities } from "../api";
import { CitiesMap } from "./CitiesMap";
import { NetworkMap } from "./NetworkMap";
import { STATE_COLOR } from "../mapStates";

const ALL: Set<CustomerState> = new Set(["online", "trend", "low", "offline", "unknown"]);

/**
 * O resumo da rede para a visão geral e o modo TV. Com várias cidades, uma bolha por
 * cidade (/map/cities, poucos kB); a rede inteira com 77 mil clientes pesava 14 MB a
 * cada 30 s. Com uma cidade só (ou sem a cidade no cadastro), o mapa da rede, como antes.
 */
export function useNetworkSummary() {
  const cities = useQuery({ queryKey: ["map", "cities"], queryFn: () => api<MapCities>("/map/cities"), refetchInterval: 30_000 });
  const multi = (cities.data?.cities.length ?? 0) > 1;
  const full = useQuery({ queryKey: ["map"], queryFn: () => fetchMap(), refetchInterval: 30_000, enabled: cities.isSuccess && !multi });
  const down = multi
    ? cities.data!.cities.reduce((n, c) => n + c.offline, 0)
    : full.data
      ? full.data.customers.filter((c) => c.state === "offline").length
      : null; // null: carregando
  const empty = multi ? false : full.data ? full.data.customers.length === 0 : cities.data?.customers === 0;
  return { cities: multi ? cities.data!.cities : null, map: multi ? null : full.data, down, empty, error: cities.error ?? full.error };
}

const LEGEND = {
  cities: [
    ["#16a34a", "Normal"],
    ["#ea580c", "Atenção"],
    ["#dc2626", "Sem serviço"],
  ],
  points: [
    [STATE_COLOR.online, "Online"],
    [STATE_COLOR.offline, "Sem serviço"],
    [STATE_COLOR.low, "Sinal baixo"],
  ],
} as const;

/** Mapa compacto da visão geral e do modo TV (carregado à parte: traz o Leaflet). */
export function MiniMap({ interactive = true, className = "h-full min-h-72" }: { interactive?: boolean; className?: string }) {
  const navigate = useNavigate();
  const { cities, map, empty, error } = useNetworkSummary();
  if (error) return <p className="p-4 text-sm text-slate-500">Mapa indisponível agora.</p>;
  if (empty) {
    return (
      <div className="flex h-full min-h-72 flex-col items-center justify-center gap-2 p-6 text-center text-sm text-slate-500">
        <p>Importe a base de clientes para ver a rede no mapa.</p>
        <a href="/clientes" className="font-medium text-brand-600 hover:underline" onClick={(e) => (e.preventDefault(), navigate("/clientes"))}>
          Importar clientes
        </a>
      </div>
    );
  }
  if (!cities && !map) return <div className={`${className} animate-pulse bg-slate-100`} aria-hidden />;
  return (
    // isolate: as camadas do Leaflet (z 400 a 1000) e a legenda ficam presas aqui dentro,
    // abaixo do assistente, do menu e dos avisos
    <div className="relative isolate h-full">
      {cities ? (
        <CitiesMap
          cities={cities}
          onPick={(name) => navigate(`/mapa?cidade=${encodeURIComponent(name)}`)}
          className={className}
          interactive={interactive}
          bare
        />
      ) : (
        <NetworkMap data={map!} visible={ALL} onNavigate={navigate} className={className} interactive={interactive} bare />
      )}
      <div className="pointer-events-none absolute top-3 right-3 z-[1000] flex gap-3 rounded-md border border-slate-200 bg-surface/95 px-2.5 py-1.5 text-xs text-slate-600 shadow-sm">
        {LEGEND[cities ? "cities" : "points"].map(([color, label]) => (
          <span key={label} className="inline-flex items-center gap-1.5">
            <span className="size-2 rounded-full" style={{ background: color }} aria-hidden />
            {label}
          </span>
        ))}
      </div>
    </div>
  );
}
