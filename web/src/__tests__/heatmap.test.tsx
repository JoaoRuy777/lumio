import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { encodeMap, type Customer, type HeatData, type MapData } from "../api";
import type { HeatOverlay } from "../components/NetworkMap";
import { mockApi, renderWithQuery } from "./helpers";

// o Leaflet desenha em canvas, que o jsdom não tem: o mapa vira um resumo do que receberia
vi.mock("../components/NetworkMap", () => ({
  NetworkMap: ({ heat }: { heat?: HeatOverlay | null }) => (
    <div aria-label="Mapa da rede">{heat ? `calor: ${heat.points.length} pontos` : "pontos dos clientes"}</div>
  ),
}));

const map: MapData = {
  olts: [{ id: "olt-1", name: "HW - PARATI", lat: -22.2, lon: -49.9, located: true, reachable: true, onus_total: 64, onus_online: 64, open_alarms: 0 }],
  customers: [{ id: "c1", name: "Maria", state: "online", lat: -22.2, lon: -49.9 } as Customer],
  ctos: [],
};

const heat = (layer: HeatData["layer"], days = 7): HeatData =>
  layer === "outages"
    ? {
        layer, days, total: 23,
        points: [{ lat: -22.2, lon: -49.9, weight: 1 }, { lat: -22.21, lon: -49.91, weight: 0.4 }],
        hotspots: [
          { label: "CTO CTO-ZS-004", lat: -22.2, lon: -49.9, value: 15, detail: "15 quedas · 6 clientes · 3,5 h sem serviço", cto_id: "cto-4" },
          { label: "HW - PARATI · PON 0/1/3", lat: -22.21, lon: -49.91, value: 8, detail: "8 quedas · 2 clientes · 0,8 h sem serviço", cto_id: null },
        ],
      }
    : layer === "signal"
      ? { layer, days, total: 3, points: [{ lat: -22.2, lon: -49.9, weight: 0.7 }], hotspots: [{ label: "CTO CTO-ZN-010", lat: -22.2, lon: -49.9, value: -25.43, detail: "média -25,4 dBm · 3 de 8 clientes abaixo de -22 dBm", cto_id: "cto-10" }] }
      : { layer, days, total: 0, points: [], hotspots: [] };

describe("mapa de calor", () => {
  it("troca de camada e de período e lista os pontos críticos", async () => {
    const calls = mockApi({
      "GET /map/cities": () => ({ json: { cities: [], customers: 0 } }), "GET /map": () => ({ json: encodeMap(map) }),
      "GET /map/heat": (_b, url) => ({ json: heat(url.searchParams.get("layer") as HeatData["layer"], Number(url.searchParams.get("days"))) }),
    });
    const { MapPage } = await import("../pages/MapPage");
    renderWithQuery(<MapPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Mapa de calor" }));

    expect(await screen.findByText("23 quedas nos últimos 7 dias")).toBeInTheDocument();
    expect(screen.getByLabelText("Mapa da rede")).toHaveTextContent("calor: 2 pontos");
    const first = screen.getByRole("button", { name: "CTO CTO-ZS-004" }).closest("li")!;
    expect(within(first).getByText(/3,5 h sem serviço/)).toBeInTheDocument();
    expect(within(first).getByRole("link", { name: "ver CTO" })).toHaveAttribute("href", "/ctos/cto-4");

    await userEvent.selectOptions(screen.getByRole("combobox", { name: /Período/ }), "30");
    expect(await screen.findByText("23 quedas nos últimos 30 dias")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("radio", { name: "Sinal fraco" }));
    expect(await screen.findByText("3 clientes com sinal fraco")).toBeInTheDocument();
    expect(screen.getByText("-25,4 dBm")).toBeInTheDocument();
    expect(screen.queryByRole("combobox", { name: /Período/ })).toBeNull(); // período só vale para quedas

    await userEvent.click(screen.getByRole("radio", { name: "Ocupação das CTOs" }));
    expect(await screen.findByText("0 CTOs cheias")).toBeInTheDocument();
    expect(screen.getByText("Nada de crítico nesta camada.")).toBeInTheDocument();
    expect(calls.filter((c) => c.key === "GET /map/heat").map((c) => c.url.search)).toEqual([
      "?layer=outages&days=7",
      "?layer=outages&days=30",
      "?layer=signal&days=30",
      "?layer=occupancy&days=30",
    ]);

    // sair volta aos pontos dos clientes
    await userEvent.click(screen.getByRole("button", { name: "Sair do mapa de calor" }));
    expect(screen.getByLabelText("Mapa da rede")).toHaveTextContent("pontos dos clientes");
  });
});
