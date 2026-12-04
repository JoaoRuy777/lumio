import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Route, Routes } from "react-router";
import { describe, expect, it } from "vitest";
import type { AcsIntegration, OnuCpe } from "../api";
import { uptime } from "../components/OnuAcs";
import { AccountPage } from "../pages/AccountPage";
import { OnuPage } from "../pages/OnuPage";
import { makeOnu, me, mockApi, renderWithQuery } from "./helpers";

const cpe = (over: Partial<OnuCpe> = {}): OnuCpe => ({
  serial: "HWTC1A2B3C4D",
  acs_id: "00259E-HG8245Q2-HWTC1A2B3C4D",
  model: "HG8245Q2",
  sw_version: "V5R020C10",
  online: true,
  last_inform: new Date().toISOString(),
  uptime_s: 2 * 86400 + 3 * 3600,
  pppoe: "ana@isp",
  pppoe_expected: "bruno@isp",
  pppoe_swapped: true,
  client: "Bruno Lima",
  wan_status: "Connected",
  wan_ip: "100.64.1.2",
  ssid: "CASA-BRUNO",
  voip: [
    { line: 1, enabled: true, status: "registrada", registered: true, username: "1133334444", number: "1133334444", server: "sip.isp" },
    { line: 2, enabled: false, status: "desligada", registered: false, username: null, number: null, server: null },
  ],
  hosts: [
    { mac: "02:AA:BB:CC:DD:01", ip: "192.168.1.10", name: "notebook-sala", active: true, interface: "Wi-Fi" },
    { mac: "02:AA:BB:CC:DD:02", ip: null, name: "impressora", active: false, interface: "Wi-Fi" },
  ],
  acs_alerts: [{ rule: "pppoe_trocado", title: "PPPoE trocado: ONU com o login ana@isp, que é de Ana (ONU HWTC99999999)", opened: 1 }],
  tree_read_at: new Date().toISOString(),
  updated_at: new Date().toISOString(),
  ...over,
});

function renderOnu(data: OnuCpe | null) {
  mockApi({
    "GET /onus/onu-1": () => ({ json: makeOnu({ id: "onu-1", serial: "HWTC1A2B3C4D", online: true }) }),
    "GET /onus/onu-1/readings": () => ({ json: { items: [], bucket_s: 0 } }),
    "GET /onus/onu-1/customer": () => ({ status: 404, json: { detail: "sem cliente" } }),
    "GET /onus/onu-1/cpe": () => ({ json: data }),
    "GET /onus-at-risk": () => ({ json: [] }),
    "GET /alarms": () => ({ json: { items: [], total: 0 } }),
  });
  renderWithQuery(
    <Routes>
      <Route path="/onus/:id" element={<OnuPage />} />
    </Routes>,
    { route: "/onus/onu-1" },
  );
}

describe("dados do ACS na página da ONU", () => {
  it("mostra PPPoE trocado, internet, telefone e aparelhos conectados", async () => {
    renderOnu(cpe());
    const card = (await screen.findByRole("heading", { name: "Internet e telefone (ACS TR-069)" })).closest("section")!;
    const alert = within(card).getByRole("alert");
    expect(alert).toHaveTextContent("Esta ONU está com o login ana@isp, mas o cadastrado para ela é bruno@isp.");
    expect(alert).toHaveTextContent("que é de Ana (ONU HWTC99999999)");
    expect(card).toHaveTextContent("Conectada");
    expect(card).toHaveTextContent("100.64.1.2");
    expect(card).toHaveTextContent("2 d 3 h");
    expect(card).toHaveTextContent("Linha 1: registrada · 1133334444");
    expect(card).not.toHaveTextContent("Linha 2");                         // desligada não aparece
    expect(card).toHaveTextContent("(1 conectado, 1 desconectado(s))");
    const row = within(card).getByText("02:AA:BB:CC:DD:02").closest("tr")!;
    expect(row).toHaveTextContent("impressora");
    expect(row).toHaveTextContent("Wi-Fi · desconectado");
  });

  it("sem dados do ACS o cartão não aparece", async () => {
    renderOnu(null);
    expect(await screen.findByRole("heading", { name: /HWTC1A2B3C4D/ })).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText(/Internet e telefone/)).not.toBeInTheDocument());
  });

  it("formata o tempo ligado", () => {
    expect(uptime(null)).toBe("—");
    expect(uptime(125)).toBe("2 min");
    expect(uptime(3 * 3600 + 5 * 60)).toBe("3 h 05 min");
    expect(uptime(26 * 3600)).toBe("1 d 2 h");
  });
});

describe("acesso à API do ACS em Minha conta", () => {
  const integration = (over: Partial<AcsIntegration> = {}): AcsIntegration => ({
    panel_url: "https://acs.provedora.com.br",
    api_url: null,
    username: null,
    has_password: false,
    enabled: false,
    sync_at: null,
    sync_error: null,
    acs_cpes: null,
    cpes: 0,
    matched: 0,
    ...over,
  });

  it("o admin informa usuário e senha; a senha só vai quando digitada", async () => {
    const calls = mockApi({
      "GET /status-page": () => ({ json: { enabled: false, slug: "provedor-a" } }),
      "GET /acs-link": () => ({ json: { url: "https://acs.provedora.com.br" } }),
      "GET /acs-integration": () => ({ json: integration() }),
      "PUT /acs-integration": (body) => ({
        json: integration({ username: (body as { username: string }).username, has_password: true, enabled: true }),
      }),
    });
    renderWithQuery(<AccountPage me={me} />);
    const form = await screen.findByRole("form", { name: "API do ACS" });
    expect(within(form).getByText(/vazio = o mesmo do painel \(https:\/\/acs.provedora.com.br\)/)).toBeInTheDocument();
    await userEvent.type(within(form).getByRole("textbox", { name: /Usuário da API/ }), "lumio@isp");
    await userEvent.type(within(form).getByLabelText(/Senha/), "s3gr3do");
    await userEvent.click(within(form).getByRole("button", { name: "Salvar acesso à API" }));
    await waitFor(() =>
      expect(calls.find((c) => c.key === "PUT /acs-integration")?.body).toEqual({ api_url: "", username: "lumio@isp", password: "s3gr3do" }),
    );
    expect(await within(form).findByRole("status")).toHaveTextContent("Aguardando o coletor");
    expect(within(form).getByLabelText(/Senha/)).toHaveValue("");

    await userEvent.click(within(form).getByRole("button", { name: "Salvar acesso à API" }));
    await waitFor(() => expect(calls.filter((c) => c.key === "PUT /acs-integration")).toHaveLength(2));
    expect(calls.filter((c) => c.key === "PUT /acs-integration")[1].body).toEqual({ api_url: "", username: "lumio@isp" });
  });

  it("mostra se a leitura está funcionando ou o erro", async () => {
    mockApi({
      "GET /status-page": () => ({ json: { enabled: false, slug: "provedor-a" } }),
      "GET /acs-link": () => ({ json: { url: null } }),
      "GET /acs-integration": () => ({
        json: integration({ username: "lumio@isp", has_password: true, enabled: true, sync_error: "o ACS recusou o usuário ou a senha da API" }),
      }),
    });
    renderWithQuery(<AccountPage me={me} />);
    const form = await screen.findByRole("form", { name: "API do ACS" });
    expect(within(form).getByRole("status")).toHaveTextContent("Falhou: o ACS recusou o usuário ou a senha da API");
  });
});
