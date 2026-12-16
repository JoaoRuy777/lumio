import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";
import { Route, Routes } from "react-router";
import type { Cto, CtoClient, CtoNear } from "../api";
import { CtoPage } from "../pages/CtoPage";
import { CtosPage } from "../pages/CtosPage";
import { ViabilityPanel } from "../components/ViabilityPanel";
import type { PickPoint } from "../components/NetworkMap";
import { me, mockApi, renderWithQuery } from "./helpers";

// Leaflet precisa de canvas (não há no jsdom): o mapa vira uma marcação simples
vi.mock("../components/CtoMap", () => ({
  CtoMap: ({ cto }: { cto: { name: string; clients: unknown[] } }) => (
    <div role="region" aria-label={`Mapa da CTO ${cto.name}`}>
      {cto.clients.length} clientes
    </div>
  ),
}));

const cto = (over: Partial<Cto> = {}): Cto => ({
  id: "cto-1",
  name: "CTO-CEN-001",
  olt_id: "olt-1",
  olt_name: "olt-centro",
  pon: "0/1/0",
  pon_id: "pon-1",
  splitter: "1:8",
  ports: 8,
  used: 6,
  free: 2,
  online: 6,
  offline: 0,
  state: "ok",
  lat: -22.21,
  lon: -49.94,
  address: "Rua Paraná, 1200",
  notes: null,
  ticket_id: null,
  ...over,
});

describe("CTOs", () => {
  it("lista com ocupação e cada CTO abre a própria página", async () => {
    const items = [cto(), cto({ id: "cto-2", name: "CTO-SUL-004", used: 8, free: 0, state: "down", offline: 8, ticket_id: "a1" })];
    const calls = mockApi({
      "GET /ctos": () => ({ json: { items, total: 240, totals: { ctos: 240, ports: 1920, used: 1500, full: 30, down: 1 } } }),
    });
    renderWithQuery(<CtosPage me={me} />, { route: "/ctos" });
    expect(await screen.findByText("CTO-SUL-004")).toBeInTheDocument();
    // em páginas, com os totais de todas
    expect(calls[0].url.search).toBe("?limit=100&offset=0");
    expect(screen.getByText("240")).toBeInTheDocument();
    expect(screen.getByText("420")).toBeInTheDocument(); // portas livres: 1920 - 1500
    expect(screen.getByText("1–100 de 240")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Próxima" }));
    await waitFor(() => expect(calls.at(-1)!.url.search).toBe("?limit=100&offset=100"));
    expect(screen.getByText("Sem serviço")).toBeInTheDocument();
    expect(screen.getByText("2 livres")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "CTO-CEN-001" })).toHaveAttribute("href", "/ctos/cto-1");
  });

  it("página da CTO: caminho, mapa e clientes com sinal e estado", async () => {
    const client = (over: Partial<CtoClient>): CtoClient => ({
      id: "c1", name: "Maria Souza", code: null, phone: "14 99999-0000", address: "Rua A, 10", plan: null,
      lat: -22.2101, lon: -49.9402, port: 1, serial: "HWTC1", onu_id: "onu-1", onu_index: 1, state: "online",
      rx_dbm: -19.5, tx_dbm: 2.1, last_seen_at: new Date().toISOString(), last_change_at: new Date().toISOString(),
      drops_7d: 0, last_cause: null, ticket_id: null, ...over,
    });
    mockApi({
      "GET /ctos/cto-1": () => ({
        json: {
          ...cto({ offline: 1, state: "partial" }),
          port_map: [
            { port: 1, customer_id: "c1", customer_name: "Maria Souza", serial: "HWTC1", onu_id: "onu-1", state: "online" },
            { port: 2, customer_id: "c2", customer_name: "João Lima", serial: "HWTC2", onu_id: "onu-2", state: "offline" },
            { port: 3, customer_id: null, customer_name: null, serial: null, onu_id: null, state: null },
          ],
          without_port: [],
          clients: [
            client({}),
            client({ id: "c2", name: "João Lima", port: 2, serial: "HWTC2", onu_id: "onu-2", state: "offline", rx_dbm: null,
                     drops_7d: 3, last_cause: "dying_gasp", ticket_id: "t9" }),
            client({ id: "c3", name: "Ana Reis", port: null, serial: "HWTC3", onu_id: "onu-3", state: "low", rx_dbm: -28.4, lat: null, lon: null }),
          ],
        },
      }),
    });
    renderWithQuery(
      <Routes>
        <Route path="/ctos/:id" element={<CtoPage me={me} />} />
      </Routes>,
      { route: "/ctos/cto-1" },
    );
    expect(await screen.findByRole("heading", { name: "CTO CTO-CEN-001" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "olt-centro" })).toHaveAttribute("href", "/olts/olt-1");
    expect(screen.getByRole("link", { name: "PON 0/1/0" })).toHaveAttribute("href", "/pons/pon-1");
    expect(screen.getByText(/1 cliente sem coordenadas/)).toBeInTheDocument();
    expect(await screen.findByRole("region", { name: "Mapa da CTO CTO-CEN-001" })).toBeInTheDocument();

    const table = screen.getByRole("table");
    const maria = within(table).getByText("Maria Souza").closest("tr")!;
    expect(maria).toHaveTextContent("Online");
    expect(maria).toHaveTextContent("-19,5 dBm");
    expect(within(maria).getByRole("link", { name: "HWTC1" })).toHaveAttribute("href", "/onus/onu-1");
    const joao = within(table).getByText("João Lima").closest("tr")!;
    expect(joao).toHaveTextContent("Sem serviço");
    expect(joao).toHaveTextContent("última: Falta de energia (dying gasp)");
    expect(within(joao).getByRole("link", { name: "ver chamado" })).toHaveAttribute("href", "/alarms/t9");

    await userEvent.click(screen.getByRole("button", { name: "Sem serviço (1)" }));
    expect(within(screen.getByRole("table")).queryByText("Maria Souza")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Sinal baixo ou piorando (1)" }));
    expect(within(screen.getByRole("table")).getByText("Ana Reis")).toBeInTheDocument();
  });

  it("viabilidade: mostra a CTO com porta livre e as próximas", async () => {
    const near = (over: Partial<CtoNear>): CtoNear => ({ ...cto(), distance_m: 80, in_range: true, ...over });
    const calls = mockApi({
      "GET /viability": (_b, url) => ({
        json:
          url.searchParams.get("radius_m") === "150"
            ? { lat: -22.21, lon: -49.94, radius_m: 150, viable: false, best: null, nearby: [near({ distance_m: 210, in_range: false })] }
            : {
                lat: -22.21,
                lon: -49.94,
                radius_m: 300,
                viable: true,
                best: near({}),
                nearby: [near({}), near({ id: "cto-2", name: "CTO-CEN-002", free: 0, distance_m: 140 })],
              },
      }),
    });
    const highlight = vi.fn();
    // o mapa guarda o ponto; aqui, um estado simples faz esse papel
    function Harness() {
      const [pick, setPick] = useState<PickPoint>({ lat: -22.21, lon: -49.94, radius_m: 300 });
      return (
        <ViabilityPanel
          pick={pick}
          radius={pick.radius_m}
          onPick={setPick}
          onRadius={(r) => setPick((p) => ({ ...p, radius_m: r }))}
          onHighlight={highlight}
          onFocus={vi.fn()}
        />
      );
    }
    renderWithQuery(<Harness />);
    expect(await screen.findByText("Viável")).toBeInTheDocument();
    expect(screen.getByText(/a 80 m, 2 portas livres/)).toBeInTheDocument();
    expect(screen.getByText("cheia")).toBeInTheDocument();
    expect(highlight).toHaveBeenLastCalledWith(new Set(["cto-1", "cto-2"]));
    expect(calls.find((c) => c.key === "GET /viability")!.url.searchParams.get("lat")).toBe("-22.21");

    await userEvent.selectOptions(screen.getByLabelText("Alcance do drop"), "150");
    expect(await screen.findByText("Sem viabilidade")).toBeInTheDocument();
    expect(screen.getByText(/Nenhuma CTO até 150 m\. A mais próxima com porta livre fica a 210 m/)).toBeInTheDocument();
  });

  it("viabilidade: busca o endereço, já marca o melhor e deixa trocar pelos outros", async () => {
    mockApi({
      "GET /geocode": () => ({
        json: [
          { label: "Rua Paraná · Fragata · Marília/SP", lat: -22.2, lon: -49.9, precise: false },
          { label: "Rua Paraná · Banzato · Marília/SP", lat: -22.3, lon: -49.8, precise: false },
        ],
      }),
      "GET /viability": () => ({ json: { lat: -22.2, lon: -49.9, radius_m: 300, viable: false, best: null, nearby: [] } }),
    });
    const onPick = vi.fn();
    function Harness() {
      const [pick, setPick] = useState<PickPoint | null>(null);
      return (
        <ViabilityPanel
          pick={pick}
          radius={300}
          onPick={(p) => {
            onPick(p);
            setPick(p);
          }}
          onRadius={vi.fn()}
          onHighlight={vi.fn()}
          onFocus={vi.fn()}
        />
      );
    }
    renderWithQuery(<Harness />);
    await userEvent.type(screen.getByLabelText("Endereço para a viabilidade"), "R. Paraná 1200");
    await userEvent.click(screen.getByRole("button", { name: "Buscar" }));
    await vi.waitFor(() => expect(onPick).toHaveBeenCalledWith({ lat: -22.2, lon: -49.9, radius_m: 300 }));
    expect(screen.getByText("Rua Paraná · Fragata · Marília/SP")).toBeInTheDocument();
    expect(screen.getByText(/O mapa não tem esse número/)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Não é esse? Ver outros 1" }));
    await userEvent.click(within(screen.getByRole("list", { name: "Outros endereços encontrados" })).getByRole("button"));
    expect(onPick).toHaveBeenLastCalledWith({ lat: -22.3, lon: -49.8, radius_m: 300 });
    expect(screen.getByText("Rua Paraná · Banzato · Marília/SP")).toBeInTheDocument();
  });

  it("viabilidade: endereço não encontrado e busca fora do ar", async () => {
    let down = false;
    mockApi({
      "GET /geocode": () => (down ? { status: 503, json: { detail: "busca de endereço fora do ar; clique no mapa" } } : { json: [] }),
    });
    renderWithQuery(<ViabilityPanel pick={null} radius={300} onPick={vi.fn()} onRadius={vi.fn()} onHighlight={vi.fn()} onFocus={vi.fn()} />);
    await userEvent.type(screen.getByLabelText("Endereço para a viabilidade"), "rua que não existe");
    await userEvent.click(screen.getByRole("button", { name: "Buscar" }));
    expect(await screen.findByText(/Endereço não encontrado/)).toBeInTheDocument();
    down = true;
    await userEvent.click(screen.getByRole("button", { name: "Buscar" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("busca de endereço fora do ar");
  });
});
