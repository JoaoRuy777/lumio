import type { MouseEvent } from "react";
import { useNavigate } from "react-router";

/** Classe das linhas clicáveis: mão no cursor e fundo ao passar o mouse. */
export const rowLinkClass = "cursor-pointer hover:bg-slate-50";

/**
 * Linha inteira abre a tela do item (OLT, PON, ONU, chamado...), não só o nome.
 * O pessoal clicava no meio da linha e nada acontecia.
 *
 * Botões, links e campos dentro da linha continuam fazendo só o que fazem;
 * quem está selecionando texto para copiar (serial, IP) não é levado embora;
 * Ctrl/⌘+clique abre em outra aba, como num link.
 */
export function useRowLink() {
  const navigate = useNavigate();
  return (to: string | null | undefined) =>
    to
      ? {
          onClick: (e: MouseEvent<HTMLElement>) => {
            if (e.defaultPrevented) return;
            const target = e.target as HTMLElement;
            if (target.closest("a, button, input, select, textarea, label, summary, [role='button']")) return;
            if (window.getSelection?.()?.toString()) return;
            if (e.ctrlKey || e.metaKey) {
              window.open(to, "_blank", "noopener");
              return;
            }
            navigate(to);
          },
        }
      : {};
}
