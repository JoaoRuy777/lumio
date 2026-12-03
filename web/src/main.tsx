import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import "./index.css";

const queryClient = new QueryClient({
  // staleTime: ao voltar para uma tela já aberta, mostra na hora o que tem em cache em vez
  // de recarregar tudo (o tempo real e o polling de cada tela seguem atualizando)
  defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: true, staleTime: 15_000 } },
});

// Depois de um deploy, a aba aberta ainda pede os pedaços (chunks) do build antigo, que
// não existem mais, e a tela lazy (mapa, TV, ONU) não abre. Recarrega uma vez para pegar o novo.
window.addEventListener("vite:preloadError", (e) => {
  try {
    if (sessionStorage.getItem("lumio:reloaded")) return;
    sessionStorage.setItem("lumio:reloaded", "1");
    setTimeout(() => sessionStorage.removeItem("lumio:reloaded"), 10_000);
  } catch {
    /* sem sessionStorage: recarrega mesmo assim */
  }
  e.preventDefault();
  window.location.reload();
});

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <App />
    </QueryClientProvider>
  </StrictMode>,
);
