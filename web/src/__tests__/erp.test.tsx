import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { ErpIntegration } from "../api";
import { AccountPage } from "../pages/AccountPage";
import { me, mockApi, renderWithQuery } from "./helpers";

const off: ErpIntegration = {
  url: null, username: null, has_password: false, has_token: false, enabled: false, sync_at: null, tried_at: null,
  requested: false, sync_error: null, stats: null, customers: 0,
};
const base = {
  "GET /status-page": () => ({ json: { enabled: false, slug: "provedor-a" } }),
  "GET /acs-link": () => ({ json: { url: null } }),
};

describe("clientes do ERP", () => {
  it("o admin configura o acesso e a senha e o token não voltam para a tela", async () => {
    const on: ErpIntegration = {
      ...off, url: "https://apis.provedor.com.br/connections_maps.php", username: "lumio", has_password: true, has_token: true,
      enabled: true, requested: true,
    };
    const calls = mockApi({ ...base, "GET /erp-integration": () => ({ json: off }), "PUT /erp-integration": () => ({ json: on }) });
    renderWithQuery(<AccountPage me={me} />);
    const form = await screen.findByRole("form", { name: "Clientes do ERP" });
    await userEvent.type(within(form).getByRole("textbox", { name: /Endereço da API/ }), on.url!);
    await userEvent.type(within(form).getByRole("textbox", { name: "Usuário" }), "lumio");
    await userEvent.type(within(form).getByLabelText("Senha"), "senha-do-erp");
    await userEvent.type(within(form).getByLabelText("Token"), "token-do-erp");
    await userEvent.click(within(form).getByRole("button", { name: "Salvar acesso" }));
    await waitFor(() =>
      expect(calls.find((c) => c.key === "PUT /erp-integration")?.body).toEqual({
        url: on.url, lookup_url: "", username: "lumio", password: "senha-do-erp", token: "token-do-erp",
      }),
    );
    expect(await within(form).findByText(/Sincronizando/, { selector: "p" })).toBeInTheDocument();
    expect(within(form).getByLabelText("Senha")).toHaveValue("");
    expect(within(form).getByLabelText("Token")).toHaveValue("");
  });

  it("mostra o resultado da última sincronização e sincroniza na hora", async () => {
    const synced: ErpIntegration = {
      ...off, url: "https://apis.provedor.com.br/connections_maps.php", username: "lumio", has_password: true, has_token: true,
      enabled: true, sync_at: new Date().toISOString(), tried_at: new Date().toISOString(), customers: 79500,
      stats: { fetched: 80624, customers: 79500, created: 79500, updated: 0, moved: 0, removed: 0, cancelled: 29, no_serial: 2600,
               duplicates: 400, no_coords: 5300, unmatched: 79500 },
    };
    const calls = mockApi({
      ...base,
      "GET /erp-integration": () => ({ json: synced }),
      "POST /erp-integration/sync": () => ({ json: { ...synced, requested: true } }),
    });
    renderWithQuery(<AccountPage me={me} />);
    const form = await screen.findByRole("form", { name: "Clientes do ERP" });
    const status = within(form).getByRole("status");
    expect(status).toHaveTextContent("79.500 clientes do ERP na Lumio");
    expect(status).toHaveTextContent("80.624 conexões");
    expect(status).toHaveTextContent("29 cancelados");
    await userEvent.click(within(form).getByRole("button", { name: "Sincronizar agora" }));
    await waitFor(() => expect(calls.some((c) => c.key === "POST /erp-integration/sync")).toBe(true));
    expect(await within(form).findByRole("button", { name: "Sincronizando…" })).toBeDisabled();
  });

  it("mostra a falha da última tentativa", async () => {
    mockApi({
      ...base,
      "GET /erp-integration": () => ({
        json: { ...off, url: "https://x.com.br/c.php", username: "u", has_password: true, has_token: true, enabled: true,
                tried_at: new Date().toISOString(), sync_error: "o ERP recusou o acesso (HTTP 401): confira usuário, senha e token" },
      }),
    });
    renderWithQuery(<AccountPage me={me} />);
    const form = await screen.findByRole("form", { name: "Clientes do ERP" });
    expect(within(form).getByRole("status")).toHaveTextContent("recusou o acesso");
  });

  it("operador não vê a configuração", () => {
    mockApi({});
    renderWithQuery(<AccountPage me={{ ...me, role: "operator", is_owner: false }} />);
    expect(screen.queryByText("Clientes do ERP")).not.toBeInTheDocument();
  });

  it("administrador que não é o dono não vê os parâmetros da ferramenta", () => {
    mockApi({});
    renderWithQuery(<AccountPage me={{ ...me, is_owner: false }} />);
    expect(screen.getByRole("heading", { name: "Minha conta" })).toBeInTheDocument();
    expect(screen.queryByText("Clientes do ERP")).not.toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Clientes do ERP" })).toBeNull();
    expect(screen.queryByText(/ACS/)).toBeNull();
    expect(screen.queryByText(/Página de status|página pública/i)).toBeNull();
  });
});
