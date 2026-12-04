import type { PonVerdict } from "../api";

export const VERDICT: Record<PonVerdict, { label: string; className: string; hint: string }> = {
  down: { label: "Rompida", className: "bg-red-600 text-white", hint: "rompimento de fibra em andamento" },
  unstable: { label: "Instável", className: "bg-orange-500 text-white", hint: "várias ONUs caindo e voltando" },
  attention: { label: "Atenção", className: "bg-amber-100 text-amber-900", hint: "houve quedas na janela" },
  stable: { label: "Estável", className: "bg-emerald-100 text-emerald-800", hint: "nenhuma queda na janela" },
};

export function VerdictBadge({ verdict }: { verdict: PonVerdict }) {
  const v = VERDICT[verdict];
  return (
    <span className={`inline-flex rounded-full px-2.5 py-0.5 text-xs font-semibold ${v.className}`} title={v.hint}>
      {v.label}
    </span>
  );
}
