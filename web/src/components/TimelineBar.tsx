import { useEffect, useRef, useState } from "react";
import type { TimelineData, TimelineEvent } from "../timeline";
import { Card } from "./ui";

const WINDOWS = [
  { hours: 6, label: "6 horas" },
  { hours: 24, label: "24 horas" },
  { hours: 168, label: "7 dias" },
];
/** A reprodução percorre a janela inteira em ~20 s. */
const PLAY_STEPS = 200;

const when = (t: number, hours: number) =>
  new Date(t).toLocaleString("pt-BR", hours > 24 ? { dateStyle: "short", timeStyle: "short" } : { timeStyle: "medium" });

/** Controle da linha do tempo: janela, régua com as quedas marcadas, reproduzir e as levas de quedas. */
export function TimelineBar({
  data,
  events,
  t,
  onT,
  hours,
  onHours,
  down,
}: {
  data: TimelineData | undefined;
  events: TimelineEvent[];
  t: number;
  onT: (t: number) => void;
  hours: number;
  onHours: (h: number) => void;
  /** clientes sem serviço no instante t */
  down: number;
}) {
  const [playing, setPlaying] = useState(false);
  const start = data ? Date.parse(data.start) : 0;
  const end = data ? Date.parse(data.end) : 0;
  const tRef = useRef(t);
  tRef.current = t;

  useEffect(() => {
    if (!playing || !data) return;
    const step = (end - start) / PLAY_STEPS;
    const id = setInterval(() => {
      const next = tRef.current + step;
      if (next >= end) {
        onT(end);
        setPlaying(false);
      } else onT(next);
    }, 100);
    return () => clearInterval(id);
  }, [playing, data, start, end, onT]);

  const pct = (x: number) => (end > start ? ((x - start) / (end - start)) * 100 : 0);
  const play = () => {
    if (!playing && t >= end) onT(start);
    setPlaying((p) => !p);
  };

  return (
    <Card>
      <div className="space-y-2 p-3 text-sm">
        <div className="flex flex-wrap items-center gap-3">
          <button
            type="button"
            onClick={play}
            disabled={!data}
            className="rounded-lg bg-brand-600 px-3 py-1.5 text-sm font-semibold text-white hover:bg-brand-700 disabled:opacity-50"
          >
            {playing ? "Pausar" : "Reproduzir"}
          </button>
          <button
            type="button"
            onClick={() => {
              setPlaying(false);
              onT(end);
            }}
            disabled={!data || t >= end}
            className="rounded-lg border border-slate-300 px-3 py-1.5 text-sm font-medium hover:bg-slate-50 disabled:opacity-50"
          >
            Agora
          </button>
          <p className="flex-1 font-medium tabular-nums" role="status">
            {data ? (
              <>
                {t >= end ? "Agora" : when(t, hours)} · {down} {down === 1 ? "cliente sem serviço" : "clientes sem serviço"}
              </>
            ) : (
              "Carregando…"
            )}
          </p>
          <label className="flex items-center gap-2 text-xs text-slate-600">
            Janela
            <select
              className="rounded border border-slate-300 px-1.5 py-0.5"
              value={hours}
              onChange={(e) => {
                setPlaying(false);
                onHours(Number(e.target.value));
              }}
            >
              {WINDOWS.map((w) => (
                <option key={w.hours} value={w.hours}>
                  últimas {w.label}
                </option>
              ))}
            </select>
          </label>
        </div>

        <div className="relative pt-3">
          {/* as levas de quedas, marcadas na régua (mais alta = mais clientes) */}
          <div className="pointer-events-none absolute inset-x-0 top-0 h-3" aria-hidden>
            {events.map((e) => (
              <span
                key={e.at}
                className={`absolute bottom-0 w-[3px] -translate-x-1/2 rounded-t ${e.planned ? "bg-sky-400" : "bg-red-500"}`}
                style={{
                  left: `${pct(e.at)}%`,
                  height: `${Math.min(12, 4 + e.count)}px`,
                }}
              />
            ))}
          </div>
          <input
            type="range"
            className="w-full accent-brand-600"
            aria-label="Instante da linha do tempo"
            min={start}
            max={end}
            step={Math.max(1000, (end - start) / 1000)}
            value={Math.min(Math.max(t, start), end)}
            disabled={!data}
            onChange={(e) => {
              setPlaying(false);
              onT(Number(e.target.value));
            }}
          />
          {data && (
            <div className="flex justify-between text-[11px] text-slate-500">
              <span>{when(start, hours)}</span>
              <span>agora</span>
            </div>
          )}
        </div>
        {data?.truncated && <p className="text-xs text-amber-700">Muitas quedas na janela: mostrando só as primeiras 5.000.</p>}
      </div>
    </Card>
  );
}

/** As levas de quedas da janela; clicar leva o mapa ao instante logo depois da última queda da leva. */
export function TimelineEvents({ events, hours, onPick }: { events: TimelineEvent[]; hours: number; onPick: (t: number) => void }) {
  return (
    <Card title={`Quedas na janela (${events.length})`}>
      {events.length === 0 ? (
        <p className="px-4 py-4 text-sm text-slate-500">Nenhuma queda neste período.</p>
      ) : (
        <ol className="max-h-80 divide-y divide-slate-100 overflow-y-auto text-sm">
          {[...events].reverse().map((e) => (
            <li key={e.at}>
              <button
                type="button"
                className="flex w-full items-start gap-2 px-3 py-1.5 text-left hover:bg-slate-50"
                onClick={() => onPick(e.last + 30_000)}
              >
                <span className="shrink-0 whitespace-nowrap text-xs tabular-nums text-slate-500">{when(e.at, hours)}</span>
                <span className="flex-1">
                  {e.count} {e.count === 1 ? "cliente caiu" : "clientes caíram"} · {e.label}
                  {e.planned && <span className="text-xs text-sky-700"> (reinício/manutenção)</span>}
                </span>
              </button>
            </li>
          ))}
        </ol>
      )}
    </Card>
  );
}
