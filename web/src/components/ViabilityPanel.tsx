import { useQuery } from "@tanstack/react-query";
import { useEffect, useState, type FormEvent } from "react";
import { api, ApiError, query, type CtoNear, type GeoResult, type Viability } from "../api";
import { CTO_COLOR, CTO_LABEL } from "../mapStates";
import type { PickPoint } from "./NetworkMap";
import { Button, Card, inputClass } from "./ui";

const RADII = [150, 300, 500];

const meters = (m: number) => (m < 1000 ? `${m} m` : `${(m / 1000).toLocaleString("pt-BR", { maximumFractionDigits: 1 })} km`);

/**
 * Viabilidade: dá para ligar um cliente novo neste ponto? O ponto vem de um clique no
 * mapa ou da busca de endereço; a resposta é a CTO mais próxima com porta livre dentro
 * do alcance do drop.
 */
export function ViabilityPanel({
  pick,
  radius,
  onPick,
  onRadius,
  onHighlight,
  onFocus,
}: {
  pick: PickPoint | null;
  radius: number;
  /** ponto escolhido pela busca de endereço (o mapa vai até ele) */
  onPick: (p: PickPoint) => void;
  /** troca o alcance sem mexer no mapa */
  onRadius: (radius_m: number) => void;
  onHighlight: (ids: Set<string>) => void;
  onFocus: (lat: number, lon: number) => void;
}) {
  const [text, setText] = useState("");
  const [found, setFound] = useState<GeoResult[] | null>(null);
  const [chosen, setChosen] = useState<GeoResult | null>(null);
  const [showOthers, setShowOthers] = useState(false);
  const [searching, setSearching] = useState(false);
  const [searchError, setSearchError] = useState<string | null>(null);

  // clicou no mapa: o ponto não é mais o do endereço buscado
  useEffect(() => {
    if (chosen && (!pick || pick.lat !== chosen.lat || pick.lon !== chosen.lon)) setChosen(null);
  }, [pick, chosen]);

  function choose(r: GeoResult) {
    setChosen(r);
    setShowOthers(false);
    onPick({ lat: r.lat, lon: r.lon, radius_m: radius });
  }

  const { data, isFetching, error } = useQuery({
    queryKey: ["viability", pick?.lat, pick?.lon, radius],
    queryFn: () => api<Viability>(`/viability${query({ lat: pick!.lat, lon: pick!.lon, radius_m: radius })}`),
    enabled: !!pick,
  });

  useEffect(() => {
    onHighlight(new Set((data?.nearby ?? []).filter((c) => c.in_range).map((c) => c.id)));
  }, [data, onHighlight]);

  async function search(e: FormEvent) {
    e.preventDefault();
    if (text.trim().length < 3) return;
    setSearching(true);
    setSearchError(null);
    setFound(null);
    try {
      const results = await api<GeoResult[]>(`/geocode${query({ q: text.trim() })}`);
      setFound(results);
      if (results.length) choose(results[0]); // o melhor resultado já vai para o mapa; os outros ficam à mão
    } catch (err) {
      setSearchError(err instanceof ApiError ? err.message : "não foi possível buscar o endereço");
    } finally {
      setSearching(false);
    }
  }

  const item = (c: CtoNear) => (
    <li key={c.id}>
      <button className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-sm hover:bg-slate-50" onClick={() => onFocus(c.lat, c.lon)}>
        <span className="size-2 shrink-0 rotate-45 rounded-[1px]" style={{ background: CTO_COLOR[c.state] }} title={CTO_LABEL[c.state]} aria-hidden />
        <span className={`flex-1 truncate ${c.in_range ? "font-medium" : "text-slate-500"}`}>{c.name}</span>
        <span className="text-xs text-slate-500 tabular-nums">{meters(c.distance_m)}</span>
        <span className={`w-16 text-right text-xs tabular-nums ${c.free ? "text-emerald-700" : "text-red-700"}`}>
          {c.free ? `${c.free} ${c.free === 1 ? "livre" : "livres"}` : "cheia"}
        </span>
      </button>
    </li>
  );

  return (
    <Card title="Viabilidade">
      <div className="space-y-3 p-3 text-sm">
        <p className="text-slate-600">Clique no mapa onde fica o cliente novo, ou procure o endereço ou o CEP.</p>
        <form onSubmit={search} className="flex gap-2">
          <input
            className={inputClass}
            placeholder="Rua, número (ou CEP)"
            value={text}
            onChange={(e) => setText(e.target.value)}
            aria-label="Endereço para a viabilidade"
          />
          <Button type="submit" variant="secondary" disabled={searching || text.trim().length < 3}>
            {searching ? "Buscando…" : "Buscar"}
          </Button>
        </form>
        {searchError && (
          <p role="alert" className="text-xs text-red-700">
            {searchError}
          </p>
        )}
        {found && found.length === 0 && (
          <p className="text-xs text-slate-500">Endereço não encontrado. Confira o nome da rua ou clique no mapa no lugar do cliente.</p>
        )}
        {pick && (
          <div className="rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-xs">
            <p className="text-slate-500">{chosen ? "Endereço" : "Ponto escolhido no mapa"}</p>
            {chosen ? (
              <>
                <p className="font-medium text-slate-800">{chosen.label}</p>
                {!chosen.precise && (
                  <p className="mt-1 text-amber-800">O mapa não tem esse número: o ponto está na rua. Clique no mapa para acertar o lugar.</p>
                )}
              </>
            ) : (
              <p className="font-mono text-slate-700">
                {pick.lat.toFixed(5)}, {pick.lon.toFixed(5)}
              </p>
            )}
            {chosen && found && found.length > 1 && (
              <button className="mt-1 font-medium text-brand-700 hover:underline" onClick={() => setShowOthers((v) => !v)} aria-expanded={showOthers}>
                {showOthers ? "Esconder outros resultados" : `Não é esse? Ver outros ${found.length - 1}`}
              </button>
            )}
          </div>
        )}
        {showOthers && found && (
          <ul className="divide-y divide-slate-100 rounded-md border border-slate-200" aria-label="Outros endereços encontrados">
            {found
              .filter((r) => r !== chosen)
              .map((r) => (
                <li key={`${r.lat},${r.lon}`}>
                  <button className="w-full px-3 py-1.5 text-left text-xs hover:bg-slate-50" onClick={() => choose(r)}>
                    {r.label}
                    {!r.precise && <span className="text-slate-400"> (sem o número)</span>}
                  </button>
                </li>
              ))}
          </ul>
        )}

        <label className="flex items-center gap-2 text-xs text-slate-600">
          Alcance do drop
          <select className={`${inputClass} w-auto py-1 text-xs`} value={radius} onChange={(e) => onRadius(Number(e.target.value))}>
            {RADII.map((r) => (
              <option key={r} value={r}>
                {r} m
              </option>
            ))}
          </select>
        </label>

        {pick && (
          <div aria-live="polite">
            {isFetching && !data ? (
              <p className="text-slate-500">Consultando…</p>
            ) : error ? (
              <p className="text-red-700">{error instanceof ApiError ? error.message : "não foi possível consultar"}</p>
            ) : data ? (
              data.viable && data.best ? (
                <div className="rounded-md bg-emerald-50 px-3 py-2 text-emerald-800">
                  <p className="font-semibold">Viável</p>
                  <p>
                    CTO <b>{data.best.name}</b> a {meters(data.best.distance_m)}, {data.best.free}{" "}
                    {data.best.free === 1 ? "porta livre" : "portas livres"}
                    {data.best.olt_name && ` (${data.best.olt_name} · PON ${data.best.pon})`}.
                  </p>
                  {data.best.state === "down" && <p className="mt-1 text-xs text-amber-800">Atenção: essa CTO está sem serviço agora.</p>}
                </div>
              ) : (
                <div className="rounded-md bg-red-50 px-3 py-2 text-red-700">
                  <p className="font-semibold">Sem viabilidade</p>
                  <p>
                    {data.nearby.some((c) => c.in_range)
                      ? `As CTOs até ${meters(radius)} estão cheias.`
                      : `Nenhuma CTO até ${meters(radius)}.`}
                    {data.nearby.find((c) => c.free > 0) &&
                      ` A mais próxima com porta livre fica a ${meters(data.nearby.find((c) => c.free > 0)!.distance_m)}.`}
                  </p>
                </div>
              )
            ) : null}
            {data && data.nearby.length > 0 && (
              <>
                <p className="mt-3 mb-1 text-xs font-medium text-slate-500">CTOs mais próximas</p>
                <ul className="-mx-3 divide-y divide-slate-100">{data.nearby.map(item)}</ul>
              </>
            )}
          </div>
        )}
      </div>
    </Card>
  );
}
