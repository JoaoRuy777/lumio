import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";
import type { Cto, CtoNear } from "../api";
import { CtosPage } from "../pages/CtosPage";
import { ViabilityPanel } from "../components/ViabilityPanel";
import type { PickPoint } from "../components/NetworkMap";
import { me, mockApi, renderWithQuery } from "./helpers";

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
  it("lista com ocupação e abre o mapa de portas", async () => {
    mockApi({
      "GET /ctos": () => ({ json: [cto(), cto({ id: "cto-2", name: "CTO-SUL-004", used: 8, free: 0, state: "down", offline: 8, ticket_id: "a1" })] }),
      "GET /ctos/cto-1": () => ({
        json: {
          ...cto(),
          port_map: [
            { port: 1, customer_id: "c1", customer_name: "Maria Souza", serial: "HWTC1", onu_id: "onu-1", state: "online" },
            { port: 2, customer_id: null, customer_name: null, serial: null, onu_id: null, state: null },
          ],
          without_port: [],
        },
      }),
    });
    renderWithQuery(<CtosPage me={me} />, { route: "/ctos" });
    expect(await screen.findByText("CTO-SUL-004")).toBeInTheDocument();
    expect(screen.getByText("Sem serviço")).toBeInTheDocument();
    expect(screen.getByText("2 livres")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "CTO-CEN-001" }));
    const port = (await screen.findByText("Maria Souza")).closest("li")!;
    expect(within(port).getByRole("link", { name: "HWTC1" })).toHaveAttribute("href", "/onus/onu-1");
    expect(screen.getByText("livre")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "olt-centro" })).toHaveAttribute("href", "/olts/olt-1");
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
      return <ViabilityPanel pick={pick} onPick={setPick} onHighlight={highlight} onFocus={vi.fn()} />;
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

  it("viabilidade: busca o endereço e escolhe o ponto", async () => {
    mockApi({
      "GET /geocode": () => ({ json: [{ label: "Rua Paraná, 1200, Marília", lat: -22.2, lon: -49.9 }] }),
    });
    const onPick = vi.fn();
    renderWithQuery(<ViabilityPanel pick={null} onPick={onPick} onHighlight={vi.fn()} onFocus={vi.fn()} />);
    await userEvent.type(screen.getByLabelText("Endereço para a viabilidade"), "rua paraná 1200");
    await userEvent.click(screen.getByRole("button", { name: "Buscar" }));
    await vi.waitFor(() => expect(onPick).toHaveBeenCalledWith({ lat: -22.2, lon: -49.9, radius_m: 300 }));
  });
});
