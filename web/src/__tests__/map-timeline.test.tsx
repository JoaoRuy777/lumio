import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { encodeMap, type Customer, type Cto, type MapCity, type MapData } from "../api";
import { mapAt, spansByCustomer, timelineEvents, type TimelineData } from "../timeline";
import { mockApi, renderWithQuery } from "./helpers";

// o Leaflet desenha em canvas, que o jsdom não tem: o mapa vira um resumo do que receberia
vi.mock("../components/NetworkMap", () => ({
  NetworkMap: ({ data }: { data: MapData }) => (
    <div aria-label="Mapa da rede">
      {data.customers.map((c) => `${c.name}:${c.state}`).join(", ")} | {(data.ctos ?? []).map((t) => `${t.name}:${t.state}`).join(", ")}
    </div>
  ),
}));

// a entrada por cidade também usa o Leaflet: vira um botão por cidade
vi.mock("../components/CitiesMap", () => ({
  CitiesMap: ({ cities, onPick }: { cities: MapCity[]; onPick: (n: string) => void }) => (
    <div aria-label="Mapa das cidades">
      {cities.map((c) => (
        <button key={c.name} onClick={() => onPick(c.name)}>
          bolha {c.name}
        </button>
      ))}
    </div>
  ),
}));

const T0 = Date.parse("2026-12-04T12:00:00Z");
const iso = (min: number) => new Date(T0 + min * 60_000).toISOString();

const cust = (id: string, over: Partial<Customer> = {}): Customer =>
  ({
    id, name: id, state: "online", lat: -22.2, lon: -49.9, olt_id: "olt-1", olt_name: "HW - CENTRO - 01", pon: "0/1/0",
    district: "Centro", cto_id: "cto-1", cto_name: "CTO-01", ticket_id: null, ...over,
  }) as Customer;
const cto = (id: string, name: string, over: Partial<Cto> = {}): Cto =>
  ({ id, name, olt_id: "olt-1", pon: "0/1/0", state: "ok", lat: -22.2, lon: -49.9, ports: 8, used: 2, free: 6, ticket_id: null, ...over }) as Cto;

const map: MapData = {
  olts: [
    { id: "olt-1", name: "HW - CENTRO - 01", lat: -22.2, lon: -49.9, located: true, reachable: true, onus_total: 3, onus_online: 2, open_alarms: 1 },
    { id: "olt-2", name: "HW - PARATI", lat: -22.3, lon: -49.8, located: true, reachable: true, onus_total: 1, onus_online: 1, open_alarms: 0 },
  ],
  customers: [
    cust("Ana", { state: "offline", ticket_id: "t1" }),
    cust("Bia"),
    cust("Caio", { cto_id: "cto-2", cto_name: "CTO-02", pon: "0/1/1", district: "Fragata" }),
    cust("Davi", { olt_id: "olt-2", olt_name: "HW - PARATI", pon: "0/2/0", cto_id: null, cto_name: null, district: "Palmital" }),
  ],
  ctos: [cto("cto-1", "CTO-01", { state: "partial", ticket_id: "t1" }), cto("cto-2", "CTO-02", { pon: "0/1/1" })],
};

// rompimento às 12:00 (Ana e Bia, CTO-01); Bia volta às 12:30; Ana segue sem serviço. Reinício do Caio às 13:00.
const tl: TimelineData = {
  start: iso(-60),
  end: iso(120),
  truncated: false,
  outages: [
    { customer_id: "Ana", start: iso(0), end: null, planned: false },
    { customer_id: "Bia", start: iso(1), end: iso(30), planned: false },
    { customer_id: "Caio", start: iso(60), end: iso(61), planned: true },
  ],
};

describe("linha do tempo (cálculo)", () => {
  const spans = spansByCustomer(tl.outages, Date.parse(tl.end));
  const states = (t: number) => {
    const m = mapAt(map, spans, t);
    return [m.customers.map((c) => c.state).join(","), (m.ctos ?? []).map((x) => x.state).join(",")];
  };

  it("monta o mapa de cada instante, com as CTOs acompanhando", () => {
    expect(states(T0 - 30 * 60_000)).toEqual(["online,online,online,online", "ok,ok"]);
    expect(states(T0 + 10 * 60_000)).toEqual(["offline,offline,online,online", "down,ok"]);
    expect(states(T0 + 45 * 60_000)).toEqual(["offline,online,online,online", "partial,ok"]);
    expect(states(T0 + 60.5 * 60_000)).toEqual(["offline,online,offline,online", "partial,down"]);
    // fora do ar no passado não carrega o chamado de agora
    expect(mapAt(map, spans, T0 - 60_000).customers[0].ticket_id).toBeNull();
  });

  it("junta as quedas em levas e aponta o lugar", () => {
    expect(timelineEvents(tl.outages, map.customers)).toEqual([
      { at: T0, last: T0 + 60_000, count: 2, label: "CTO CTO-01", planned: false },
      { at: T0 + 60 * 60_000, last: T0 + 60 * 60_000, count: 1, label: "CTO CTO-02", planned: true },
    ]);
  });
});

describe("mapa: filtros, chamado e linha do tempo", () => {
  const shown = () => screen.getByLabelText("Mapa da rede").textContent ?? "";

  it("filtra por OLT, PON e bairro", async () => {
    mockApi({ "GET /map/cities": () => ({ json: { cities: [], customers: 0 } }), "GET /map": () => ({ json: encodeMap(map) }) });
    const { MapPage } = await import("../pages/MapPage");
    renderWithQuery(<MapPage />);
    await userEvent.selectOptions(await screen.findByLabelText("Filtrar por OLT"), "olt-1");
    expect(shown()).not.toContain("Davi");
    expect(screen.getByText("mostrando 3 de 4 clientes")).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText("Filtrar por PON"), "0/1/1");
    expect(shown()).toBe("Caio:online | CTO-02:ok");
    await userEvent.click(screen.getByRole("button", { name: "Limpar filtros" }));
    await userEvent.selectOptions(screen.getByLabelText("Filtrar por bairro"), "Palmital");
    expect(shown()).toBe("Davi:online | ");
  });

  it("abre só os clientes do chamado", async () => {
    mockApi({ "GET /map/cities": () => ({ json: { cities: [], customers: 0 } }), "GET /map": () => ({ json: encodeMap(map) }) });
    const { MapPage } = await import("../pages/MapPage");
    renderWithQuery(<MapPage />, { route: "/mapa?chamado=t1" });
    await waitFor(() => expect(shown()).toBe("Ana:offline | CTO-01:partial"));
    const chip = screen.getByRole("button", { name: "Tirar o filtro do chamado" }).parentElement!;
    expect(within(chip).getByRole("link", { name: "chamado" })).toHaveAttribute("href", "/alarms/t1");
    await userEvent.click(screen.getByRole("button", { name: "Tirar o filtro do chamado" }));
    expect(shown()).toContain("Davi");
  });

  it("volta no tempo e lista as levas de quedas", async () => {
    const calls = mockApi({ "GET /map/cities": () => ({ json: { cities: [], customers: 0 } }), "GET /map": () => ({ json: encodeMap(map) }), "GET /map/timeline": () => ({ json: tl }) });
    const { MapPage } = await import("../pages/MapPage");
    renderWithQuery(<MapPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Linha do tempo" }));
    const status = await screen.findByText(/Agora · 1 cliente sem serviço/);
    expect(status).toBeInTheDocument();

    const list = screen.getByText("Quedas na janela (2)").closest("section")!;
    await userEvent.click(within(list).getByRole("button", { name: /2 clientes caíram · CTO CTO-01/ }));
    expect(screen.getByText(/· 2 clientes sem serviço/)).toBeInTheDocument();
    expect(shown()).toContain("Bia:offline");
    expect(within(list).getByText("(reinício/manutenção)")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Instante da linha do tempo"), { target: { value: String(T0 - 30 * 60_000) } });
    expect(shown()).toBe("Ana:online, Bia:online, Caio:online, Davi:online | CTO-01:ok, CTO-02:ok");

    await userEvent.click(screen.getByRole("button", { name: "Agora" }));
    expect(shown()).toContain("Ana:offline");
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Janela" }), "168");
    await waitFor(() => expect(calls.map((c) => c.url.search)).toContain("?hours=168"));
  });
});

describe("mapa por cidade", () => {
  const shown = () => screen.getByLabelText("Mapa da rede").textContent ?? "";
  const city = (name: string, over: Partial<MapCity> = {}): MapCity => ({
    name, lat: -22.2, lon: -49.9, bounds: [[-22.3, -50], [-22.1, -49.8]], customers: 2, online: 2, offline: 0, low: 0,
    trend: 0, unknown: 0, ctos: 1, ctos_alert: 0, free_ports: 6, tickets: 0, ...over,
  });
  const cities = { cities: [city("Marília", { customers: 3, online: 2, offline: 1, tickets: 1 }), city("Garça")], customers: 5 };
  const garca: MapData = { olts: [map.olts[1]], customers: [map.customers[3]], ctos: [] };

  it("abre pelas cidades e carrega só a escolhida", async () => {
    const calls = mockApi({
      "GET /map/cities": () => ({ json: cities }),
      "GET /map": (_b, url) => ({ json: encodeMap(url.searchParams.get("city") === "Garça" ? garca : map) }),
    });
    const { MapPage } = await import("../pages/MapPage");
    renderWithQuery(<MapPage />);
    const list = (await screen.findByText("Cidades")).closest("section")!;
    expect(within(list).getByRole("button", { name: /Marília.*1 sem serviço/ })).toBeInTheDocument();
    expect(screen.getByText(/2 cidades · 5 clientes no mapa · 1 sem serviço/)).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Buscar cidade"), "garca");
    expect(within(list).queryByRole("button", { name: /Marília/ })).toBeNull();

    await userEvent.click(within(list).getByRole("button", { name: /Garça/ }));
    expect(await screen.findByRole("heading", { name: "Mapa da rede · Garça" })).toBeInTheDocument();
    await waitFor(() => expect(shown()).toBe("Davi:online | "));
    expect(calls.filter((c) => c.key === "GET /map").map((c) => c.url.search)).toEqual(["?city=Gar%C3%A7a"]);

    await userEvent.selectOptions(screen.getByLabelText("Cidade"), "Marília");
    await waitFor(() => expect(shown()).toContain("Ana:offline"));
    await userEvent.click(screen.getByRole("button", { name: "← Todas as cidades" }));
    expect(await screen.findByRole("button", { name: "bolha Garça" })).toBeInTheDocument();
  });

  it("vindo de um chamado, descobre a cidade dele", async () => {
    const calls = mockApi({
      "GET /map/cities": () => ({ json: cities }),
      "GET /map/locate": () => ({ json: { city: "Marília" } }),
      "GET /map": () => ({ json: encodeMap(map) }),
    });
    const { MapPage } = await import("../pages/MapPage");
    renderWithQuery(<MapPage />, { route: "/mapa?chamado=t1" });
    await waitFor(() => expect(shown()).toBe("Ana:offline | CTO-01:partial"));
    expect(screen.getByRole("heading", { name: "Mapa da rede · Marília" })).toBeInTheDocument();
    expect(calls.find((c) => c.key === "GET /map/locate")!.url.search).toBe("?ticket=t1");
  });
});
