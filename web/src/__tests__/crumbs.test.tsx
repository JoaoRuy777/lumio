import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { describe, expect, it } from "vitest";
import { Crumbs } from "../components/Crumbs";

const ponPage = <Crumbs items={[{ label: "OLTs", to: "/olts" }, { label: "OLT-X", to: "/olts/1" }, { label: "PON 0/1/2" }]} />;

function open(entries: string[]) {
  render(
    <MemoryRouter initialEntries={entries} initialIndex={entries.length - 1}>
      <Routes>
        <Route path="/pons/9" element={ponPage} />
        <Route path="/olts/1" element={<p>tela da OLT</p>} />
        <Route path="/mapa" element={<p>mapa</p>} />
      </Routes>
    </MemoryRouter>,
  );
}

describe("caminho das telas de detalhe", () => {
  it("mostra de Início até a tela atual, com links para os níveis de cima", () => {
    open(["/pons/9"]);
    const nav = screen.getByRole("navigation", { name: "Caminho" });
    expect(nav).toHaveTextContent("Início›OLTs›OLT-X›PON 0/1/2");
    expect(within(nav).getByRole("link", { name: "OLT-X" })).toHaveAttribute("href", "/olts/1");
    expect(within(nav).getByText("PON 0/1/2")).toHaveAttribute("aria-current", "page");
  });

  it("Voltar volta para a tela de onde a pessoa veio", async () => {
    open(["/mapa", "/pons/9"]);
    await userEvent.click(screen.getByRole("button", { name: /Voltar/ }));
    expect(screen.getByText("mapa")).toBeInTheDocument();
  });

  it("aberta por link direto, Voltar sobe um nível", async () => {
    open(["/pons/9"]);
    await userEvent.click(screen.getByRole("button", { name: /Voltar/ }));
    expect(screen.getByText("tela da OLT")).toBeInTheDocument();
  });
});
