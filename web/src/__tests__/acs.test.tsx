import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { AccountPage } from "../pages/AccountPage";
import { me, mockApi, renderWithQuery } from "./helpers";

describe("integração com o ACS TR-069", () => {
  it("o admin informa o endereço do ACS e ganha o link de teste", async () => {
    const calls = mockApi({
      "GET /status-page": () => ({ json: { enabled: false, slug: "provedor-a" } }),
      "GET /acs-link": () => ({ json: { url: null } }),
      "PUT /acs-link": () => ({ json: { url: "https://acs.provedora.com.br" } }),
    });
    renderWithQuery(<AccountPage me={me} />);
    const form = await screen.findByRole("form", { name: "ACS TR-069" });
    await userEvent.type(within(form).getByRole("textbox", { name: /Endereço do painel do ACS/ }), "acs.provedora.com.br");
    await userEvent.click(within(form).getByRole("button", { name: "Salvar" }));
    await waitFor(() => expect(calls.find((c) => c.key === "PUT /acs-link")?.body).toEqual({ url: "acs.provedora.com.br" }));
    expect(await within(form).findByRole("link", { name: /abrir o ACS/ })).toHaveAttribute("href", "https://acs.provedora.com.br");
    expect(within(form).getByRole("textbox", { name: /Endereço do painel do ACS/ })).toHaveValue("https://acs.provedora.com.br");
  });

  it("operador não vê a configuração", () => {
    mockApi({});
    renderWithQuery(<AccountPage me={{ ...me, role: "operator", is_owner: false }} />);
    expect(screen.queryByText("ACS TR-069")).not.toBeInTheDocument();
  });
});
