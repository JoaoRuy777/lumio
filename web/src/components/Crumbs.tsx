import { Fragment } from "react";
import { Link, useLocation, useNavigate } from "react-router";

export interface Crumb {
  label: string;
  to?: string;
}

/**
 * Topo das telas de detalhe: "← Voltar" e o caminho até aqui (Início › OLTs › OLT-X).
 *
 * Voltar volta para a tela de onde a pessoa veio (pode ser o mapa, um alarme, a gestão);
 * quem abriu o link direto, sem tela anterior no painel, sobe um nível no caminho.
 */
export function Crumbs({ items }: { items: Crumb[] }) {
  const navigate = useNavigate();
  const location = useLocation();
  const all: Crumb[] = [{ label: "Início", to: "/" }, ...items];
  const parent = [...all].reverse().find((c, i) => i > 0 && c.to)?.to ?? "/";
  // "default" = primeira tela aberta nesta aba: não há para onde voltar dentro do painel
  const back = () => (location.key !== "default" ? navigate(-1) : navigate(parent));

  return (
    <nav aria-label="Caminho" className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
      <button
        type="button"
        onClick={back}
        className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-surface px-2 py-0.5 font-medium text-slate-700 hover:border-slate-300 hover:bg-slate-50"
      >
        <span aria-hidden>←</span> Voltar
      </button>
      <ol className="flex min-w-0 flex-wrap items-center gap-x-1.5 text-slate-500">
        {all.map((c, i) => {
          const last = i === all.length - 1;
          return (
            <Fragment key={`${i}-${c.label}`}>
              {i > 0 && (
                <li aria-hidden className="text-slate-400">
                  ›
                </li>
              )}
              <li className={last ? "truncate font-medium text-slate-800" : ""} aria-current={last ? "page" : undefined}>
                {c.to && !last ? (
                  <Link to={c.to} className="hover:text-slate-800 hover:underline">
                    {c.label}
                  </Link>
                ) : (
                  c.label
                )}
              </li>
            </Fragment>
          );
        })}
      </ol>
    </nav>
  );
}
