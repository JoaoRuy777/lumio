import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { StatusPage, type PublicStatus } from "../pages/StatusPage";
import { AccountPage } from "../pages/AccountPage";
import { me, mockApi, renderWithQuery } from "./helpers";

const now = new Date().toISOString();
const minAgo = (m: number) => new Date(Date.now() - m * 60_000).toISOString();
const areas = [
  { id: 0, city: "Garça", district: "Centro" },
  { id: 1, city: "Marília", district: "Centro" },
  { id: 2, city: "Marília", district: "Jardim Aeroporto" },
  { id: 3, city: "Marília", district: "Vila Nova" },
];
const base: PublicStatus = {
  name: "Fibra Sul",
  updated_at: now,
  monitored_since: minAgo(60 * 24 * 3),
  areas,
  incidents: [],
  maintenance: [],
  history: [],
};

function open(status: PublicStatus | null) {
  const calls = mockApi({
    "GET /public/status/fibrasul": () => (status ? { json: status } : { status: 404, json: { detail: "página não encontrada" } }),
  });
  renderWithQuery(<StatusPage slug="fibrasul" />);
  return calls;
}

describe("página pública de status", () => {
  beforeEach(() => localStorage.clear());

  it("rede normal, sem mandar o token de quem estiver logado", async () => {
    localStorage.setItem("lumio.token", "segredo");
    const calls = open(base);
    expect(await screen.findByRole("heading", { name: "Fibra Sul" })).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("Tudo funcionando normalmente");
    // monitorada há 3 dias: não promete "7 dias sem interrupção"
    expect(screen.getByText(/Nenhuma interrupção desde/)).toBeInTheDocument();
    expect(calls[0].auth).toBeNull();
  });

  it("rompimento: várias PONs no mesmo minuto viram um só, com os bairros por cidade", async () => {
    open({
      ...base,
      incidents: [
        { kind: "pon_fiber_cut", since: minAgo(20), places: [1, 3] },
        { kind: "pon_fiber_cut", since: minAgo(19), ack_at: minAgo(10), places: [0] },
      ],
      history: [{ kind: "olt_unreachable", since: "2026-11-09T10:00:00Z", until: "2026-11-09T10:12:00Z", places: [] }],
    });
    expect(await screen.findByRole("status")).toHaveTextContent("Interrupção em 3 bairros de 2 cidades");
    expect(screen.getAllByText("Rompimento de fibra")).toHaveLength(1);
    expect(screen.getByText("Bairros afetados (3)")).toBeInTheDocument();
    expect(screen.getByText("Garça")).toBeInTheDocument();
    expect(screen.getByText((_, el) => el?.tagName === "DD" && el.textContent === "Centro, Vila Nova")).toBeInTheDocument();
    expect(screen.getByText("Equipe no reparo")).toBeInTheDocument();
    expect(screen.getByText("há 20 min")).toBeInTheDocument();
  });

  it("a pessoa procura o bairro sem acento e a página responde por ele, e lembra na próxima visita", async () => {
    open({ ...base, incidents: [{ kind: "pon_fiber_cut", since: minAgo(40), places: [2] }] });
    const busca = await screen.findByRole("combobox", { name: /internet no seu bairro/ });
    await userEvent.type(busca, "aeroporto mar");
    await userEvent.click(screen.getByRole("option", { name: /Jardim Aeroporto/ }));
    const topo = screen.getByRole("status");
    expect(topo).toHaveTextContent("Seu bairro · Jardim Aeroporto, Marília");
    expect(topo).toHaveTextContent("Rompimento de fibra no seu bairro");
    expect(topo).toHaveTextContent("há 40 min");
    expect(screen.getByText("inclui o seu")).toBeInTheDocument();
    expect(localStorage.getItem("lumio.status.fibrasul.place")).toBe("marilia|jardim aeroporto");
  });

  it("bairro guardado e sem problema: diz o que fazer e mostra os 30 dias", async () => {
    localStorage.setItem("lumio.status.fibrasul.place", "garca|centro");
    open({
      ...base,
      history: [
        { kind: "olt_unreachable", since: minAgo(60 * 30), until: minAgo(60 * 29), places: [0] },
        { kind: "pon_fiber_cut", since: minAgo(60 * 5), until: minAgo(60 * 4), places: [3] },
      ],
    });
    const topo = await screen.findByRole("status");
    expect(topo).toHaveTextContent("Nenhum problema conhecido no seu bairro");
    expect(topo).toHaveTextContent("tire o roteador");
    expect(topo).toHaveTextContent(/do tempo com internet/);
    expect(screen.getAllByLabelText(/ainda sem monitoramento/).length).toBeGreaterThan(20);
    expect(screen.getByLabelText(/1 h 00 min sem internet/)).toBeInTheDocument();
    // o histórico é só do bairro dela: o rompimento da Vila Nova não aparece
    expect(screen.getByText("Histórico do seu bairro")).toBeInTheDocument();
    expect(screen.getByText("Equipamento da rede fora do ar")).toBeInTheDocument();
    expect(screen.queryByText("Rompimento de fibra")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Trocar bairro" }));
    expect(screen.getByRole("combobox")).toBeInTheDocument();
    expect(localStorage.getItem("lumio.status.fibrasul.place")).toBeNull();
  });

  it("manutenção em andamento", async () => {
    open({
      ...base,
      maintenance: [{ starts_at: now, ends_at: new Date(Date.now() + 3600_000).toISOString(), in_progress: true, places: [2] }],
    });
    expect(await screen.findByRole("status")).toHaveTextContent("Manutenção programada em andamento");
    expect(screen.getByText("Em andamento")).toBeInTheDocument();
    expect(screen.getByText((_, el) => el?.tagName === "DD" && el.textContent === "Jardim Aeroporto")).toBeInTheDocument();
  });

  it("endereço desligado ou inexistente", async () => {
    open(null);
    expect(await screen.findByText("Página não encontrada")).toBeInTheDocument();
  });
});

describe("configuração da página pública", () => {
  it("o admin liga, troca o endereço e vê o link", async () => {
    const calls = mockApi({
      "GET /status-page": () => ({ json: { enabled: false, slug: "rnet-d9a64a" } }),
      "PUT /status-page": (body) => ({ json: body }),
    });
    renderWithQuery(<AccountPage me={me} />);
    const slug = await screen.findByRole("textbox", { name: /Endereço/ });
    await userEvent.click(screen.getByRole("checkbox", { name: "Página pública ligada" }));
    await userEvent.clear(slug);
    await userEvent.type(slug, "RNet");
    await userEvent.click(screen.getByRole("button", { name: "Salvar" }));
    await waitFor(() => expect(calls.find((c) => c.key === "PUT /status-page")?.body).toEqual({ enabled: true, slug: "rnet" }));
    expect(await screen.findByRole("link", { name: /\/status\/rnet$/ })).toHaveAttribute("href", `${window.location.origin}/status/rnet`);
  });

  it("operador não vê o cartão", () => {
    mockApi({});
    renderWithQuery(<AccountPage me={{ ...me, role: "operator", is_owner: false }} />);
    expect(screen.queryByText("Página pública de status")).not.toBeInTheDocument();
  });
});
