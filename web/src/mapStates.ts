import type { CtoState, CustomerState } from "./api";

/** Cores e nomes dos estados do cliente (mapa, legenda e tabelas). */
export const STATE_COLOR: Record<CustomerState, string> = {
  online: "#16a34a",
  trend: "#eab308",
  low: "#ea580c",
  offline: "#dc2626",
  unknown: "#94a3b8",
};

export const STATE_LABEL: Record<CustomerState, string> = {
  online: "Online",
  trend: "Sinal piorando",
  low: "Sinal baixo",
  offline: "Sem serviço",
  unknown: "Sem dados da ONU",
};

/** Estado da CTO pelo serviço dos clientes ligados nela. */
export const CTO_COLOR: Record<CtoState, string> = {
  ok: "#16a34a",
  partial: "#ea580c",
  down: "#dc2626",
  empty: "#64748b",
};

export const CTO_LABEL: Record<CtoState, string> = {
  ok: "Com serviço",
  partial: "Parte sem serviço",
  down: "Sem serviço",
  empty: "Sem clientes",
};
