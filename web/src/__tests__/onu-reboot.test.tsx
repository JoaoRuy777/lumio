import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { OnuCommand } from "../api";
import { OnuReboot } from "../components/OnuReboot";
import { mockApi, renderWithQuery } from "./helpers";

const command = (over: Partial<OnuCommand> = {}): OnuCommand => ({
  id: "cmd-1",
  action: "reboot",
  status: "pending",
  reason: "cliente sem navegação",
  error: null,
  requested_by_name: "Ana",
  created_at: new Date().toISOString(),
  sent_at: null,
  finished_at: null,
  ...over,
});

describe("reiniciar ONU", () => {
  it("pede confirmação, manda o motivo e mostra o andamento", async () => {
    let commands: OnuCommand[] = [];
    const calls = mockApi({
      "GET /onus/onu-1/commands": () => ({ json: commands }),
      "POST /onus/onu-1/reboot": () => {
        commands = [command()];
        return { status: 202, json: commands[0] };
      },
    });
    renderWithQuery(<OnuReboot onuId="onu-1" online />);
    await userEvent.click(await screen.findByRole("button", { name: "Reiniciar ONU" }));
    expect(screen.getByText(/O cliente fica sem internet/)).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Motivo do reinício"), "cliente sem navegação");
    await userEvent.click(screen.getByRole("button", { name: "Confirmar reinício" }));

    expect(await screen.findByText(/Aguardando o coletor/)).toBeInTheDocument();
    expect(screen.getByText(/por Ana/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reiniciando…" })).toBeDisabled();
    expect(calls.find((c) => c.key === "POST /onus/onu-1/reboot")!.body).toEqual({ reason: "cliente sem navegação" });
  });

  it("mostra o motivo quando a OLT recusa e quando a API não deixa", async () => {
    mockApi({
      "GET /onus/onu-2/commands": () => ({
        json: [command({ status: "failed", error: "a OLT não respondeu (sem resposta SNMP)", finished_at: new Date().toISOString() })],
      }),
      "POST /onus/onu-2/reboot": () => ({ status: 409, json: { detail: "esta ONU já foi mandada reiniciar; aguarde 3 minutos" } }),
    });
    renderWithQuery(<OnuReboot onuId="onu-2" online={false} />);
    expect(await screen.findByText(/Não reiniciou: a OLT não respondeu/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Reiniciar ONU" }));
    await userEvent.click(screen.getByRole("button", { name: "Confirmar reinício" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("aguarde 3 minutos");
  });
});
