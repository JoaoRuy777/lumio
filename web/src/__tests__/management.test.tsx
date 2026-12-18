import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { MgmtSummary } from "../api";
import { Route, Routes } from "react-router";
import { managementPeriod, ManagementIssuePage, ManagementPage } from "../pages/ManagementPage";
import { mockApi, renderWithQuery } from "./helpers";

const city = (over: Partial<MgmtSummary["network"]["by_city"][number]>) => ({
  city: "Marília", other: false, customers: 35427, with_onu: 35099, online: 33000, offline: 102, inactive: 2202,
  monitored: 32897, availability_pct: 99.977, affected: 306, affected_pct: 0.9, outages: 377, down_min: 10569.1,
  recurrent: 13, rx_low: 513, rx_warn: 589, ...over,
});

const summary: MgmtSummary = {
  period: { from: "2026-12-01T03:00:00Z", to: "2026-12-17T20:00:00Z", effective_from: "2026-12-17T14:28:00Z", effective_to: "2026-12-17T20:00:00Z" },
  monitoring_since: "2026-12-17T14:28:00Z",
  network: {
    total: city({ city: "Total", customers: 77687, online: 72547, availability_pct: 99.983, affected: 605, affected_pct: 0.8, outages: 718 }),
    by_city: [city({}), city({ city: "Garça", customers: 4090, online: 3893, availability_pct: 97.5, affected: 28 })],
    daily: [
      { day: "2026-12-16", affected: 0, outages: 0, fiber_cuts: 0 },
      { day: "2026-12-17", affected: 605, outages: 718, fiber_cuts: 2 },
    ],
    fiber_cuts: { count: 3, open: 1, mttr_min: 42 },
    worst_ctos: [{ id: "cto-1", name: "RI946", city: "Araçatuba", customers: 16, affected: 16, outages: 16, down_min: 320 }],
  },
  prevention: {
    rx_low: 1052, rx_warn: 1481, rx_low_dbm: -27, rx_warn_dbm: -25, trend: 12, trend_days: 7, recurrent: 19, recurrent_min: 3,
    onus_flapping_open: 35, pons_unstable_open: 4,
    unstable_pons: [{ id: "pon-1", olt: "OLT-MARILIA-CENTRO", pon: "0/1/3", alerts: 5, open: true }],
    by_city: [{ city: "Marília", online: 33000, rx_low: 513, rx_warn: 589, recurrent: 13 }],
  },
  capacity: {
    customers: 77687,
    growth: { start: null, end: null, created: 0, removed: 0, syncs: 0, since: null, daily: [] },
    ctos: {
      total: 27629, ports: 360509, used: 71423, free: 289086, occupancy_pct: 19.8,
      buckets: { over: 2, full: 140, high: 730, ok: 14423, empty: 12334 }, high_pct: 80,
      by_city: [{ city: "Marília", other: false, ctos: 6488, ports: 79627, used: 34609, free: 45018, full: 100, occupancy_pct: 43.5 }],
    },
    pons: { total: 2100, limit: 128, near_limit: 112, buckets: { near: 1, mid: 900, low: 1000, empty: 199 },
            fullest: [{ id: "pon-9", olt: "OLT-GARCA", pon: "0/2/1", onus: 120 }] },
  },
  data: {
    customers: 77687, complete: 57880, complete_pct: 74.5, erp_contracts: 80643, erp_sync_at: "2026-12-17T17:50:39Z",
    erp_issues_ready: false,
    kinds: [
      { kind: "no_serial", label: "Sem serial da ONU", description: "Contrato sem serial.", fix_in: "erp", count: 2550, source: "erp" },
      { kind: "no_cto", label: "Sem CTO vinculada", description: "Sem CTO no ERP.", fix_in: "erp", count: 6264, source: "lumio" },
      { kind: "onu_duplicated", label: "ONU em mais de uma OLT", description: "Serial em duas OLTs.", fix_in: "olt", count: 4277, source: "lumio" },
      { kind: "port_conflict", label: "Porta da CTO repetida", description: "Mesma porta.", fix_in: "erp", count: 0, source: "erp" },
    ],
  },
};

describe("período da gestão", () => {
  const now = new Date(2026, 11, 17, 15, 0); // 17/12/2026 15h (fuso do navegador)
  it("este mês vai do dia 1 até agora; mês passado é o mês inteiro", () => {
    expect(managementPeriod("month", "", "", now)).toEqual({ from: new Date(2026, 11, 1).toISOString(), to: now.toISOString() });
    expect(managementPeriod("prev", "", "", now)).toEqual({
      from: new Date(2026, 10, 1).toISOString(),
      to: new Date(2026, 11, 1).toISOString(),
    });
  });
  it("datas escolhidas incluem o último dia; período invertido não vale", () => {
    expect(managementPeriod("custom", "2026-12-01", "2026-12-01", now)).toEqual({
      from: new Date(2026, 11, 1).toISOString(),
      to: new Date(2026, 11, 2).toISOString(),
    });
    expect(managementPeriod("custom", "2026-12-05", "2026-12-01", now)).toBeNull();
  });
});

describe("tela de gestão", () => {
  it("mostra os números da diretoria, as cidades e avisa que o monitoramento começou no meio do período", async () => {
    const calls = mockApi({ "GET /management/summary": () => ({ json: summary }) });
    renderWithQuery(<ManagementPage />);

    expect(await screen.findByRole("region", { name: "Clientes na base" })).toHaveTextContent("77.687");
    expect(screen.getByRole("region", { name: "Disponibilidade" })).toHaveTextContent("99,98 %");
    expect(screen.getByRole("region", { name: "Rompimentos de fibra" })).toHaveTextContent("1 ainda aberto");
    expect(screen.getByText(/O monitoramento começou em/)).toBeInTheDocument();

    expect(screen.getByRole("row", { name: /Garça/ })).toHaveTextContent("97,50 %");
    expect(screen.getByRole("link", { name: "RI946" })).toHaveAttribute("href", "/ctos/cto-1");

    // este mês: from = dia 1
    const url = calls.find((c) => c.key === "GET /management/summary")!.url;
    expect(new Date(url.searchParams.get("from")!).getDate()).toBe(1);
  });

  it("troca o período e pede de novo", async () => {
    const calls = mockApi({ "GET /management/summary": () => ({ json: summary }) });
    renderWithQuery(<ManagementPage />);
    await screen.findByRole("region", { name: "Clientes na base" });
    await userEvent.click(screen.getByRole("button", { name: "7 dias" }));
    await waitFor(() => expect(calls.filter((c) => c.key === "GET /management/summary")).toHaveLength(2));
  });

  it("cadastro: cada pendência abre a tela dela, com a lista, a busca e o caminho de volta", async () => {
    const calls = mockApi({
      "GET /management/summary": () => ({ json: summary }),
      "GET /management/data-issues": (_b, url) => ({
        json: {
          label: "Sem CTO vinculada",
          description: "O contrato não tem CTO (splitter) no ERP.",
          fix_in: "erp",
          total: url.searchParams.get("q") ? 0 : 1,
          items: url.searchParams.get("q")
            ? []
            : [{ kind: "no_cto", code: "208896", name: "DEBORA", serial: "HWTC619D6FB7", city: "Araçatuba", district: "Centro",
                 cto: null, cto_port: null, detail: null }],
        },
      }),
    });
    renderWithQuery(
      <Routes>
        <Route path="/gestao" element={<ManagementPage />} />
        <Route path="/gestao/cadastro/:kind" element={<ManagementIssuePage />} />
      </Routes>,
      { route: "/gestao" },
    );
    const list = await screen.findByRole("list", { name: "Pendências do cadastro" });
    // a maior pendência primeiro; cada uma é um link para a tela dela
    const cards = within(list).getAllByRole("link");
    expect(cards[0]).toHaveTextContent("Sem CTO vinculada");
    expect(cards[0]).toHaveAttribute("href", "/gestao/cadastro/no_cto");
    expect(within(list).getByRole("link", { name: /Sem serial da ONU/ })).toHaveTextContent("após a próxima sincronização");
    expect(within(list).getByRole("link", { name: /ONU em mais de uma OLT/ })).toHaveTextContent("Corrigir na OLT");
    expect(within(list).queryByRole("link", { name: /Porta da CTO repetida/ })).not.toBeInTheDocument(); // zero: não abre

    await userEvent.click(cards[0]);
    expect(await screen.findByRole("heading", { level: 1, name: "Sem CTO vinculada" })).toBeInTheDocument();
    expect(screen.queryByRole("list", { name: "Pendências do cadastro" })).not.toBeInTheDocument();
    expect(await screen.findByRole("cell", { name: "DEBORA" })).toBeInTheDocument();
    expect(calls.find((c) => c.key === "GET /management/data-issues")!.url.searchParams.get("kind")).toBe("no_cto");
    const caminho = screen.getByRole("navigation", { name: "Caminho" });
    expect(within(caminho).getByRole("link", { name: "Gestão" })).toHaveAttribute("href", "/gestao");

    await userEvent.type(screen.getByRole("searchbox", { name: "Buscar na lista" }), "zzz");
    expect(await screen.findByText("Nada encontrado com essa busca.")).toBeInTheDocument();
  });
});
