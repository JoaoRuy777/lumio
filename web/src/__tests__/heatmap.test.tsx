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

describe("mapa de calor por bairro", () => {
  const city = { name: "Marília", lat: -22.2, lon: -49.9, bounds: [[-22.3, -50], [-22.1, -49.8]], customers: 3, online: 3, offline: 0, low: 0, trend: 0, unknown: 0, ctos: 0, ctos_alert: 0, free_ports: 0, tickets: 0 };
  const cityMap: MapData = {
    ...map,
    customers: [
      { id: "c1", name: "Ana", state: "online", lat: -22.2, lon: -49.9, district: "Palmital", olt_id: "olt-1" } as Customer,
      { id: "c2", name: "Bia", state: "online", lat: -22.21, lon: -49.9, district: "Jardim Cristo Rei", olt_id: "olt-1" } as Customer,
      { id: "c3", name: "Caio", state: "online", lat: -22.22, lon: -49.9, district: "Vila Maria", olt_id: "olt-1" } as Customer,
    ],
    districtGroups: { Palmital: ["CENTRO 2"], "Jardim Cristo Rei": ["CENTRO 2", "MACUL"] },
  };

  it("lista os bairros pela relação de cada OLT e pede o calor só do bairro escolhido", async () => {
    const calls = mockApi({
      "GET /map/cities": () => ({ json: { cities: [city, { ...city, name: "Garça" }], customers: 6 } }),
      "GET /map": () => ({ json: encodeMap(cityMap) }),
      "GET /map/heat": (_b, url) => ({ json: heat(url.searchParams.get("layer") as HeatData["layer"]) }),
    });
    const { MapPage } = await import("../pages/MapPage");
    renderWithQuery(<MapPage />, { route: "/?cidade=Mar%C3%ADlia" });
    const select = await screen.findByRole("combobox", { name: "Filtrar por bairro" });
    const groups = within(select).getAllByRole("group");
    expect(groups.map((g) => g.getAttribute("label"))).toEqual(["CENTRO 2", "MACUL"]);
    expect(within(groups[0]).getAllByRole("option").map((o) => o.textContent)).toEqual(["Jardim Cristo Rei", "Palmital"]);
    expect(within(select).queryByRole("option", { name: "Vila Maria" })).toBeNull();     // fora da relação: escondido

    await userEvent.click(screen.getByRole("button", { name: "Mapa de calor" }));
    await screen.findByText("23 quedas nos últimos 7 dias");
    await userEvent.selectOptions(select, within(groups[0]).getByRole("option", { name: "Palmital" }));
    await vi.waitFor(() =>
      expect(calls.filter((c) => c.key === "GET /map/heat").map((c) => c.url.search).at(-1)).toBe(
        "?layer=outages&days=7&city=Mar%C3%ADlia&district=Palmital",
      ),
    );
  });
});

describe("lista de bairros", () => {
  it("com relação, só os bairros dela; com a OLT escolhida, sem os grupos; sem relação, todos", async () => {
    const { districtOptions } = await import("../pages/MapPage");
    const all = ["Jardim Cristo Rei", "Palmital", "Vila Maria"];
    const groups = { Palmital: ["CENTRO 2"], "Jardim Cristo Rei": ["CENTRO 2", "MACUL"] };
    expect(districtOptions(all, groups)).toEqual([
      { group: "CENTRO 2", items: ["Jardim Cristo Rei", "Palmital"] },
      { group: "MACUL", items: ["Jardim Cristo Rei"] },
    ]);
    expect(districtOptions(all, groups, true)).toEqual([{ group: null, items: ["Jardim Cristo Rei", "Palmital"] }]);
    expect(districtOptions(all, {})).toEqual([{ group: null, items: all }]);
  });
});

describe("enquadramento do filtro", () => {
  it("ignora os pontos soltos nas pontas", async () => {
    const { trimmedCorners } = await import("../pages/MapPage");
    const pts: [number, number][] = Array.from({ length: 98 }, (_, i) => [-22.2 - i * 0.0001, -49.9]);
    pts.push([35.6, 139.7], [-30, -60]);         // endereço no Japão, outro no Uruguai
    const [[s, w], [n, e]] = trimmedCorners(pts);
    expect(s).toBeGreaterThan(-22.3);
    expect(n).toBeLessThan(-22.1);
    expect([w, e]).toEqual([-49.9, -49.9]);
  });
});
