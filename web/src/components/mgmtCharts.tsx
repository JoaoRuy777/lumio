import { useState } from "react";

/** Gráficos da Gestão: poucos e simples (uma série, uma cor; o texto carrega os números). */

const nf = (v: number) => v.toLocaleString("pt-BR");

/** Colunas por dia, uma série (cor da marca). Passar o mouse mostra o dia e os números. */
export function DailyColumns({
  points,
  label,
  unit,
}: {
  points: { day: string; value: number; detail?: string }[];
  label: string;
  unit: [string, string]; // singular, plural
}) {
  const [hover, setHover] = useState<number | null>(null);
  const days = points;
  const values = points.map((d) => d.value);
  const max = Math.max(1, ...values);
  const fmtDay = (iso: string) => new Date(`${iso}T12:00:00`).toLocaleDateString("pt-BR", { day: "2-digit", month: "2-digit" });
  const weekday = (iso: string) => new Date(`${iso}T12:00:00`).toLocaleDateString("pt-BR", { weekday: "short" });
  const count = days.length;
  const marks = [...new Set(count > 1 ? [0, Math.floor((count - 1) / 2), count - 1] : [0])];
  const h = hover !== null ? days[hover] : null;
  return (
    <figure className="space-y-2">
      <div className="relative">
        {/* grade discreta: metade e topo */}
        <div className="pointer-events-none absolute inset-x-0 top-0 border-t border-dashed border-slate-200" aria-hidden />
        <div className="pointer-events-none absolute inset-x-0 top-1/2 border-t border-dashed border-slate-200" aria-hidden />
        <span className="absolute -top-2 right-0 bg-surface pl-1 text-[11px] text-slate-500 tabular-nums" aria-hidden>
          {nf(max)}
        </span>
        <div className="flex h-36 items-end gap-0.5 border-b border-slate-300" onMouseLeave={() => setHover(null)} aria-hidden>
          {values.map((v, i) => (
            <div
              key={days[i].day}
              className="relative flex h-full flex-1 cursor-default items-end"
              onMouseEnter={() => setHover(i)}
            >
              <span
                className={`block w-full rounded-t-[4px] transition-opacity ${hover !== null && hover !== i ? "opacity-50" : ""}`}
                style={{ height: v ? `${Math.max(2, (v / max) * 100)}%` : "2px", background: v ? "var(--color-brand-500)" : "var(--color-slate-200)" }}
              />
            </div>
          ))}
        </div>
        {h && (
          <div
            role="tooltip"
            className="pointer-events-none absolute -top-1 z-10 -translate-x-1/2 -translate-y-full rounded-md border border-slate-200 bg-surface px-2.5 py-1.5 text-xs shadow-md"
            style={{ left: `${((hover! + 0.5) / count) * 100}%` }}
          >
            <p className="font-medium text-slate-900">
              {weekday(h.day)} {fmtDay(h.day)}
            </p>
            <p className="text-slate-600 tabular-nums">
              {nf(values[hover!])} {values[hover!] === 1 ? unit[0] : unit[1]}
            </p>
            {h.detail && <p className="text-slate-500 tabular-nums">{h.detail}</p>}
          </div>
        )}
      </div>
      <div className="flex justify-between text-[11px] text-slate-500 tabular-nums" aria-hidden>
        {marks.map((i) => (
          <span key={i}>{fmtDay(days[i].day)}</span>
        ))}
      </div>
      <table className="sr-only">
        <caption>{label}</caption>
        <thead>
          <tr>
            <th>Dia</th>
            <th>{unit[1]}</th>
          </tr>
        </thead>
        <tbody>
          {days.map((d, i) => (
            <tr key={d.day}>
              <td>{fmtDay(d.day)}</td>
              <td>{values[i]}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </figure>
  );
}

/** Barra de proporção numa linha de tabela (de min a max), sem texto: o número fica ao lado. */
export function Meter({ value, min = 0, max = 100, tone = "brand" }: { value: number | null; min?: number; max?: number; tone?: "brand" | "warn" | "bad" }) {
  const w = value === null ? 0 : Math.max(2, Math.min(100, ((value - min) / (max - min)) * 100));
  const color = { brand: "var(--color-brand-500)", warn: "#d97706", bad: "#dc2626" }[tone];
  return (
    <span className="block h-2 w-full min-w-16 overflow-hidden rounded-full bg-slate-100" aria-hidden>
      <span className="block h-full rounded-full" style={{ width: `${w}%`, background: color }} />
    </span>
  );
}

/** Um todo dividido em até 6 partes, com a legenda embaixo (nome, quantidade e %). */
export function SegmentedBar({ parts, label }: { parts: { key: string; label: string; value: number; color: string }[]; label: string }) {
  const total = parts.reduce((a, p) => a + p.value, 0) || 1;
  const shown = parts.filter((p) => p.value > 0);
  return (
    <figure className="space-y-3" aria-label={label}>
      <div className="flex h-7 gap-0.5 overflow-hidden rounded-md" aria-hidden>
        {shown.map((p) => (
          <span
            key={p.key}
            className="flex items-center justify-center text-[11px] font-medium text-white first:rounded-l-md last:rounded-r-md"
            style={{ flexGrow: p.value, flexBasis: 0, minWidth: 4, background: p.color }}
            title={`${p.label}: ${nf(p.value)}`}
          />
        ))}
      </div>
      <ul className="grid grid-cols-2 gap-x-4 gap-y-1.5 text-sm sm:grid-cols-3">
        {parts.map((p) => (
          <li key={p.key} className="flex items-center gap-2">
            <span className="size-2.5 shrink-0 rounded-sm" style={{ background: p.color }} aria-hidden />
            <span className="text-slate-600">{p.label}</span>
            <span className="ml-auto font-medium tabular-nums">
              {nf(p.value)} <span className="font-normal text-slate-500">({Math.round((100 * p.value) / total)} %)</span>
            </span>
          </li>
        ))}
      </ul>
    </figure>
  );
}
