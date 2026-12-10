import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { CliScript, CliScripts } from "../api";
import { ScriptsPage } from "../pages/ScriptsPage";
import { me, mockApi, renderWithQuery } from "./helpers";

const script = (over: Partial<CliScript>): CliScript => ({
  id: null,
  key: null,
  builtin: false,
  name: "",
  vendor: "huawei",
  action: "provision",
  models: null,
  session_start: "",
  commands: "",
  recover: "",
  error_patterns: "",
  ignore_patterns: "",
  is_default: false,
  olts: [],
  updated_at: null,
  ...over,
});

const data: CliScripts = {
  vendors: { huawei: "Huawei", fiberhome: "Fiberhome" },
  actions: { provision: "Provisionar", remove: "Desprovisionar" },
  fields: [
    { name: "serial", help: "serial da ONU", example: "HWTC1A2B3C4D" },
    { name: "vlan", help: "VLAN de serviço", example: "300" },
  ],
  session_fields: [{ name: "senha", help: "a senha da CLI", example: "••••" }],
  builtins: [
    script({ key: "huawei-provision", builtin: true, name: "Huawei MA5600T/MA5800 — provisionar", models: "MA5800", session_start: "enable\nconfig", commands: "ont add {serial}", error_patterns: "Failure" }),
    script({ key: "fiberhome-an5516-remove", builtin: true, name: "Fiberhome AN5516 — desprovisionar", vendor: "fiberhome", action: "remove", models: "AN5516-06", session_start: "EN\n{senha}", commands: "cd gpononu\nset whitelist phy_addr address {serial} action delete", error_patterns: "ERR", ignore_patterns: "not exist" }),
  ],
  items: [script({ id: "c1", name: "Huawei VLAN 300", is_default: true, olts: ["olt-centro"], commands: "ont add {serial}", updated_at: "2026-12-10T12:00:00Z" })],
};

describe("scripts de OLT", () => {
  it("lista por fabricante e cria um script a partir do modelo da Lumio", async () => {
    const calls = mockApi({
      "GET /cli-scripts": () => ({ json: data }),
      "POST /cli-scripts/preview": (body) => {
        const b = body as { commands: string; session_start: string };
        return { json: { session_start: b.session_start.split("\n").map((l) => l.replace("{senha}", "••••")), commands: b.commands.split("\n").map((l) => l.replace("{serial}", "FHTT1A2B3C4D").replace("{vlan}", "300")), recover: [] } };
      },
      "POST /cli-scripts": () => ({ status: 201, json: script({ id: "c2", name: "x" }) }),
    });
    renderWithQuery(<ScriptsPage me={me} />, { route: "/scripts-olt" });
    expect(await screen.findByText("Huawei VLAN 300")).toBeInTheDocument();
    expect(within(screen.getByText("Huawei VLAN 300").closest("tr")!).getByText("padrão")).toBeInTheDocument();
    expect(screen.getByText("olt-centro")).toBeInTheDocument();

    // filtro Fiberhome: só os modelos da Fiberhome
    await userEvent.click(screen.getByRole("button", { name: "Fiberhome" }));
    expect(screen.queryByText("Huawei VLAN 300")).toBeNull();
    expect(screen.getByText("Nenhum script personalizado para Fiberhome")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Ver comandos" }));
    expect(screen.getByText(/set whitelist phy_addr/)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Usar como base para editar" }));
    const form = screen.getByRole("form", { name: "Script de OLT" });
    expect(within(form).getByLabelText("Nome")).toHaveValue("Fiberhome AN5516 — desprovisionar (cópia)");
    expect(within(form).getByLabelText("Fabricante")).toHaveValue("fiberhome");
    expect(within(form).getByLabelText(/Não é erro ao desprovisionar/)).toHaveValue("not exist");
    expect(within(form).getByLabelText(/Padrão para Fiberhome/)).toBeChecked();      // ainda não tem padrão

    const commands = within(form).getByLabelText(/Comandos para cada ONU/);
    await userEvent.type(commands, "{End} vlan ");
    await userEvent.click(within(form).getByRole("button", { name: "{vlan}" }));
    expect(commands).toHaveValue("cd gpononu\nset whitelist phy_addr address {serial} action delete vlan {vlan}");
    const preview = screen.getByLabelText("Prévia dos comandos");
    await waitFor(() => expect(preview).toHaveTextContent("address FHTT1A2B3C4D action delete vlan 300"), { timeout: 4000 });
    expect(preview).toHaveTextContent("> EN > ••••");

    await userEvent.click(within(form).getByRole("button", { name: "Salvar script" }));
    await waitFor(() => expect(calls.some((c) => c.key === "POST /cli-scripts")).toBe(true));
    expect(calls.find((c) => c.key === "POST /cli-scripts")!.body).toMatchObject({
      name: "Fiberhome AN5516 — desprovisionar (cópia)",
      vendor: "fiberhome",
      action: "remove",
      session_start: "EN\n{senha}",
      ignore_patterns: "not exist",
      is_default: true,
    });
    await waitFor(() => expect(screen.queryByRole("form", { name: "Script de OLT" })).toBeNull());
  }, 30_000);
});
