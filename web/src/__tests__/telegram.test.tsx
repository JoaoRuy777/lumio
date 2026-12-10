import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { Channel, Me } from "../api";
import { TelegramAccount } from "../components/TelegramAccount";
import { NotificationsPage } from "../pages/NotificationsPage";
import { me, mockApi, renderWithQuery } from "./helpers";

const bot = (over: Partial<Channel> = {}): Channel => ({
  id: "tg-1",
  name: "Grupo do NOC",
  type: "telegram",
  target: "",
  min_severity: "major",
  notify_clear: true,
  enabled: true,
  created_at: new Date().toISOString(),
  last_delivery: null,
  telegram_bot: "lumio_noc_bot",
  telegram_chat_title: null,
  telegram_connect_code: "gCODIGO123",
  ...over,
});

describe("Telegram em Notificações", () => {
  it("cria o canal com o token do bot e mostra o link para pôr o bot no grupo", async () => {
    const calls = mockApi({
      "GET /notification-channels": () => ({ json: [bot()] }),
      "POST /notification-channels": () => ({ status: 201, json: { channel: bot(), secret: null } }),
    });
    renderWithQuery(<NotificationsPage me={me} />);
    await userEvent.click(await screen.findByRole("button", { name: "Novo canal" }));
    await userEvent.selectOptions(screen.getByLabelText("Tipo"), "telegram");
    expect(screen.getByRole("link", { name: "@BotFather" })).toHaveAttribute("href", "https://t.me/BotFather");
    await userEvent.type(screen.getByLabelText("Nome do canal"), "Grupo do NOC");
    await userEvent.type(screen.getByLabelText("Token do bot"), " 123456789:AAH-token ");
    await userEvent.click(screen.getByRole("button", { name: "Salvar canal" }));

    expect(calls.find((c) => c.key === "POST /notification-channels")!.body).toEqual({
      name: "Grupo do NOC", type: "telegram", bot_token: "123456789:AAH-token", min_severity: "major", notify_clear: true,
    });
    expect(await screen.findByText(/Falta um passo/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Adicionar ao grupo" })).toHaveAttribute(
      "href", "https://t.me/lumio_noc_bot?startgroup=gCODIGO123");
    expect(screen.getByText("/start@lumio_noc_bot gCODIGO123")).toBeInTheDocument();
    const row = screen.getByText("Grupo do NOC").closest("tr")!;
    expect(within(row).getByText("ainda sem grupo")).toBeInTheDocument();
  });

  it("canal ligado mostra o grupo e deixa trocar", async () => {
    const calls = mockApi({
      "GET /notification-channels": () => ({
        json: [bot({ target: "-100123", telegram_chat_title: "NOC Provedor", telegram_connect_code: null })],
      }),
      "PATCH /notification-channels/tg-1": () => ({ json: bot() }),
    });
    window.confirm = () => true;
    renderWithQuery(<NotificationsPage me={me} />);
    const row = (await screen.findByText("Grupo do NOC")).closest("tr")!;
    expect(within(row).getByText(/@lumio_noc_bot/)).toHaveTextContent('@lumio_noc_bot · grupo "NOC Provedor"');
    expect(within(row).getByText("(Telegram)")).toBeInTheDocument();
    await userEvent.click(within(row).getByRole("button", { name: "Trocar grupo" }));
    expect(calls.find((c) => c.key === "PATCH /notification-channels/tg-1")!.body).toEqual({ reset_chat: true });
  });

  it("operador não vê os botões de configurar o grupo", async () => {
    mockApi({ "GET /notification-channels": () => ({ json: [bot({ telegram_connect_code: null })] }) });
    renderWithQuery(<NotificationsPage me={{ ...me, role: "operator" }} />);
    await screen.findByText("Grupo do NOC");
    expect(screen.queryByRole("button", { name: "Ligar grupo" })).toBeNull();
  });
});

describe("Telegram em Minha conta", () => {
  const withBot: Me = { ...me, telegram_bot: "lumio_noc_bot", telegram_name: null };

  it("gera o link do bot com o código da pessoa", async () => {
    mockApi({
      "GET /auth/me": () => ({ json: withBot }),
      "POST /auth/telegram-link": () => ({
        json: { code: "uABC123", expires_at: new Date().toISOString(), bot: "lumio_noc_bot",
                url: "https://t.me/lumio_noc_bot?start=uABC123" },
      }),
    });
    renderWithQuery(<TelegramAccount me={withBot} />);
    await userEvent.click(screen.getByRole("button", { name: "Vincular Telegram" }));
    expect(await screen.findByRole("link", { name: "Abrir @lumio_noc_bot no Telegram" })).toHaveAttribute(
      "href", "https://t.me/lumio_noc_bot?start=uABC123");
    expect(screen.getByText("/start uABC123")).toBeInTheDocument();
  });

  it("vinculado: mostra quem é e deixa desvincular", async () => {
    const linked = { ...withBot, telegram_name: "Ana (@ana_noc)" };
    const calls = mockApi({
      "GET /auth/me": () => ({ json: linked }),
      "DELETE /auth/telegram-link": () => ({ status: 204 }),
    });
    renderWithQuery(<TelegramAccount me={linked} />);
    expect(screen.getByRole("status")).toHaveTextContent("Vinculado como Ana (@ana_noc).");
    await userEvent.click(screen.getByRole("button", { name: "Desvincular" }));
    expect(calls.some((c) => c.key === "DELETE /auth/telegram-link")).toBe(true);
  });

  it("sem bot no provedor: o admin é mandado para Notificações", () => {
    mockApi({ "GET /auth/me": () => ({ json: me }) });
    renderWithQuery(<TelegramAccount me={me} />);
    expect(screen.getByRole("link", { name: "Notificações" })).toHaveAttribute("href", "/notifications");
    expect(screen.queryByRole("button", { name: "Vincular Telegram" })).toBeNull();
  });
});
