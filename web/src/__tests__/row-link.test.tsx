import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { AppRoutes } from "../App";
import { makeOlt, me, mockApi, renderWithQuery } from "./helpers";

const overview = {
  olts: { total: 1, ok: 1, error: 0, late: 0, pending: 0, disabled: 0 },
  onus: { total: 64, online: 62, offline: 2, unknown: 0 },
  rx_low: 0,
  rx_trend: 0,
  customers: 0,
  alarms: { critical: 0, major: 0, minor: 0, warning: 0, total: 0 },
  recent_alarms: [],
};

function setup(route: string) {
  const olt = makeOlt();
  const calls = mockApi({
    "GET /auth/me": () => ({ json: me }),
    "GET /overview": () => ({ json: overview }),
    "GET /olts": () => ({ json: { items: [olt], usage: { used: 1, limit: 2 } } }),
    "GET /olts/olt-1-id": () => ({ json: olt }),
    "GET /olts/olt-1-id/pons": () => ({ json: [] }),
    "GET /olts/olt-1-id/chassis": () => ({ json: [] }),
    "GET /alarms": () => ({ json: { items: [], total: 0 } }),
    "GET /events": () => ({ status: 503 }),
  });
  renderWithQuery(<AppRoutes onLogout={() => {}} />, { route });
  return calls;
}

const oltPageOpened = () => screen.findByRole("heading", { name: "olt-centro" }, { timeout: 4000 });

describe("linha inteira abre a tela do item", () => {
  it("lista de OLTs: clicar no meio da linha (endereço) abre a OLT", async () => {
    setup("/olts");
    const row = (await screen.findByRole("link", { name: "olt-centro" }, { timeout: 4000 })).closest("tr")!;
    await userEvent.click(within(row).getByText("10.0.0.2:161"));
    expect(await oltPageOpened()).toBeInTheDocument();
  });

  it("lista de OLTs: botão Editar da linha não sai da lista", async () => {
    setup("/olts");
    const row = (await screen.findByRole("link", { name: "olt-centro" }, { timeout: 4000 })).closest("tr")!;
    await userEvent.click(within(row).getByRole("button", { name: "Editar" }));
    expect(screen.queryByRole("heading", { name: "olt-centro" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "olt-centro" })).toBeInTheDocument();
  });

  it("Visão geral: clicar na barra de saúde da OLT abre a OLT", async () => {
    setup("/");
    const item = (await screen.findByRole("link", { name: "olt-centro" }, { timeout: 4000 })).closest("li")!;
    await userEvent.click(within(item).getByText("Coletando"));
    expect(await oltPageOpened()).toBeInTheDocument();
  });

  it("Ctrl+clique na linha abre em outra aba", async () => {
    const open = vi.spyOn(window, "open").mockReturnValue(null);
    setup("/olts");
    const row = (await screen.findByRole("link", { name: "olt-centro" }, { timeout: 4000 })).closest("tr")!;
    const user = userEvent.setup();
    await user.keyboard("{Control>}");
    await user.click(within(row).getByText("10.0.0.2:161"));
    await user.keyboard("{/Control}");
    expect(open).toHaveBeenCalledWith("/olts/olt-1-id", "_blank", "noopener");
    expect(screen.queryByRole("heading", { name: "olt-centro" })).not.toBeInTheDocument();
  });
});
