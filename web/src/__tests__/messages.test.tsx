import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { WhatsAppAccount } from "../api";
import { MessagesPage } from "../pages/MessagesPage";
import { me, mockApi, renderWithQuery } from "./helpers";

const account = (over: Partial<WhatsAppAccount> = {}): WhatsAppAccount => ({
  id: "acc-1",
  name: "Atendimento",
  display_phone: "(14) 3333-4444",
  phone_number_id: "1234567890",
  template_name: "aviso_rede",
  template_lang: "pt_BR",
  test_phone: "5514988887777",
  is_default: true,
  enabled: true,
  created_at: "2026-12-01T10:00:00Z",
  sent_30d: 7,
  failed_30d: 1,
  last_error: "o número não tem WhatsApp",
  ...over,
});

const templates = {
  placeholders: { nome: "primeiro nome", data: "dia" },
  items: (["preventiva", "corretiva"] as const).flatMap((kind) =>
    (["before", "after"] as const).map((moment) => ({
      kind,
      kind_label: kind === "preventiva" ? "Manutenção preventiva" : "Manutenção corretiva",
      moment,
      moment_label: moment === "before" ? "Aviso antes" : "Ao finalizar",
      body: `Olá, {nome}! ${kind} ${moment}.`,
      is_default: true,
      default_body: `Olá, {nome}! ${kind} ${moment}.`,
      updated_at: null,
    })),
  ),
};

function routes(extra = {}) {
  return mockApi({
    "GET /whatsapp/accounts": () => ({ json: [account()] }),
    "GET /whatsapp/meta-template": () => ({ json: { body: "Aviso da sua operadora de internet: {{1}}", example: "Olá" } }),
    "GET /message-templates": () => ({ json: templates }),
    "POST /message-templates/preview": (b) => ({
      json: { text: (b as { body: string }).body.replace("{nome}", "Maria"), length: 20, errors: [] },
    }),
    "GET /customer-messages": () => ({ json: { items: [], total: 0, counts: {} } }),
    ...extra,
  });
}

describe("mensagens aos clientes", () => {
  it("lista a conta em modo teste, cadastra outra e manda teste", async () => {
    const calls = routes({
      "POST /whatsapp/accounts": () => ({ status: 201, json: account({ id: "acc-2", name: "Cobrança" }) }),
      "POST /whatsapp/accounts/acc-1/test": () => ({ status: 202, json: { id: "m1", phone: "5514988887777" } }),
    });
    renderWithQuery(<MessagesPage me={me} />);
    expect(await screen.findByText("Modo teste → 5514988887777")).toBeInTheDocument();
    expect(screen.getByText("Último erro: o número não tem WhatsApp")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Enviar teste" }));
    expect(await screen.findByText(/Mensagem de teste na fila para 5514988887777/)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Cadastrar conta de WhatsApp" }));
    const form = screen.getByRole("form", { name: "Conta de WhatsApp" });
    await userEvent.type(within(form).getByLabelText("Nome da conta"), "Cobrança");
    await userEvent.type(within(form).getByLabelText("ID do número de telefone"), "99999999");
    await userEvent.type(within(form).getByLabelText("Token de acesso"), "EAAG-um-token-bem-comprido-123");
    await userEvent.click(within(form).getByRole("button", { name: "Salvar" }));
    await waitFor(() => expect(calls.some((c) => c.key === "POST /whatsapp/accounts")).toBe(true));
    expect(calls.find((c) => c.key === "POST /whatsapp/accounts")!.body).toMatchObject({
      name: "Cobrança",
      phone_number_id: "99999999",
      token: "EAAG-um-token-bem-comprido-123",
      template_name: "aviso_rede",
    });
    expect(await screen.findByText("Conta Cobrança cadastrada.")).toBeInTheDocument();
  }, 20_000);

  it("edita o texto de um tipo com prévia e volta ao padrão", async () => {
    const calls = routes({
      "PUT /message-templates/corretiva/after": () => ({ json: {} }),
    });
    renderWithQuery(<MessagesPage me={me} />);
    await userEvent.click(await screen.findByRole("tab", { name: "Manutenção corretiva" }));
    const box = screen.getByLabelText("Texto: Manutenção corretiva, Ao finalizar");
    await userEvent.clear(box);
    await userEvent.type(box, "Voltou, ");
    await userEvent.click(within(screen.getByRole("region", { name: "Manutenção corretiva · Ao finalizar" })).getByRole("button", { name: "{nome}" }));
    expect(box).toHaveValue("Voltou, {nome}");
    expect(await screen.findByText("Voltou, Maria")).toBeInTheDocument();
    await userEvent.click(within(screen.getByRole("region", { name: "Manutenção corretiva · Ao finalizar" })).getByRole("button", { name: "Salvar texto" }));
    await waitFor(() => expect(calls.some((c) => c.key === "PUT /message-templates/corretiva/after")).toBe(true));
    expect(calls.find((c) => c.key === "PUT /message-templates/corretiva/after")!.body).toEqual({ body: "Voltou, {nome}" });
  }, 20_000);

  it("operador só vê", async () => {
    routes();
    renderWithQuery(<MessagesPage me={{ ...me, role: "operator" }} />);
    expect(await screen.findByText("Atendimento")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Cadastrar conta de WhatsApp" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Enviar teste" })).toBeNull();
    expect(await screen.findByLabelText("Texto: Manutenção preventiva, Aviso antes")).toBeDisabled();
    vi.unstubAllGlobals();
  });
});
