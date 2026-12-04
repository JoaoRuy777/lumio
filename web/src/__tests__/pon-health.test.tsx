import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Route, Routes } from "react-router";
import { describe, expect, it } from "vitest";
import type { PonHealth } from "../api";
import { dropCause } from "../format";
import { PonPage } from "../pages/PonPage";
import { mockApi, renderWithQuery } from "./helpers";

const health = (hours = 24): PonHealth => ({
  pon_id: "pon-1",
  pon: "0/1/2",
  olt_id: "olt-1",
  olt_name: "HW - CENTRO - 01",
  hours,
  verdict: "unstable",
  diagnosis: "Várias ONUs perdendo sinal de forma intermitente: suspeita de ONU interferindo na PON (rogue).",
  ticket_id: "t9",
  onus_total: 64,
  onus_online: 63,
  drops: 12,
  onus_with_drops: 4,
  fiber_cuts: 1,
  planned: 2,
  causes: [
    { cause: "losi", count: 9 },
    { cause: "dying_gasp", count: 3 },
  ],
  timeline: Array.from({ length: 24 }, (_, i) => ({ at: new Date(Date.UTC(2026, 11, 4, i)).toISOString(), drops: i === 20 ? 12 : 0 })),
  onus: [
    {
      onu_id: "onu-5", onu_index: 5, serial: "HWTC12345678", customer_name: "Maria Souza", online: false, rx_dbm: null,
      drops: 4, last_cause: "losi", last_drop_at: "2026-12-04T20:10:00Z", flapping: true,
    },
  ],
  rx_avg: -21.4,
  rx_weak: 3,
  rx_low: 1,
});

describe("saúde da PON", () => {
  it("mostra veredito, diagnóstico, causas e quem mais cai; troca a janela", async () => {
    const calls = mockApi({ "GET /pons/pon-1/health": (_b, url) => ({ json: health(Number(url.searchParams.get("hours"))) }) });
    renderWithQuery(
      <Routes>
        <Route path="/pons/:id" element={<PonPage />} />
      </Routes>,
      { route: "/pons/pon-1" },
    );
    expect(await screen.findByRole("heading", { name: /PON 0\/1\/2/ })).toHaveTextContent("Instável");
    expect(screen.getByRole("note")).toHaveTextContent("suspeita de ONU interferindo");
    expect(within(screen.getByRole("note")).getByRole("link", { name: "ver o chamado" })).toHaveAttribute("href", "/alarms/t9");
    expect(screen.getAllByText("ONU sem sinal (LOSi)")).toHaveLength(2);   // nas causas e na última queda da ONU
    expect(screen.getByText("Falta de energia (dying gasp)")).toBeInTheDocument();
    const row = screen.getByRole("link", { name: "#5" }).closest("tr")!;
    expect(row).toHaveTextContent("Maria Souza");
    expect(row).toHaveTextContent("instável");
    expect(row).toHaveTextContent("fora agora");
    expect(screen.getByText(/2 na janela/)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("radio", { name: "7 dias" }));
    expect(await screen.findByText("Quedas por dia")).toBeInTheDocument();
    expect(calls.map((c) => c.url.search)).toEqual(["?hours=24", "?hours=168"]);
  });

  it("traduz as causas da OLT", () => {
    expect(dropCause("los")).toBe("Perda de sinal (LOS)");
    expect(dropCause(null)).toBe("Sem causa informada");
    expect(dropCause("codigo_99")).toBe("Código 99 da OLT");
  });
});
