import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { OnuSignal as Signal } from "../api";
import { OnuSignal } from "../components/OnuSignal";
import { mockApi, renderWithQuery } from "./helpers";

const signal = (over: Partial<Signal> = {}): Signal => ({
  id: "s1",
  status: "pending",
  error: null,
  result: null,
  created_at: new Date().toISOString(),
  finished_at: null,
  ...over,
});
const done = (result: Partial<NonNullable<Signal["result"]>>) =>
  signal({
    status: "done",
    finished_at: new Date().toISOString(),
    result: { serial: "HWTC1", online: true, rx_dbm: -21.4, tx_dbm: 2.1, cause: null, ...result },
  });

async function click(result: Signal) {
  mockApi({
    "POST /onus/onu-1/signal": () => ({ status: 202, json: signal() }),
    "GET /onus/onu-1/signal/s1": () => ({ json: result }),
  });
  renderWithQuery(<OnuSignal onuId="onu-1" />);
  await userEvent.click(screen.getByRole("button", { name: "Consultar sinal agora" }));
}

describe("consultar sinal ao vivo", () => {
  it("espera a leitura da OLT e mostra o sinal", async () => {
    await click(done({}));
    expect(screen.getByRole("button", { name: "Consultando…" })).toBeDisabled();
    const status = await screen.findByRole("status", {}, { timeout: 4000 });
    expect(status).toHaveTextContent(/RX -?.?21,4/);
    expect(status).toHaveTextContent("lido às");
    expect(screen.getByRole("button", { name: "Consultar de novo" })).toBeEnabled();
  });

  it("sinal abaixo do limite é avisado", async () => {
    await click(done({ rx_dbm: -28 }));
    expect(await screen.findByRole("status", {}, { timeout: 4000 })).toHaveTextContent("abaixo do limite");
  });

  it("ONU offline mostra o motivo que a OLT deu", async () => {
    await click(done({ online: false, rx_dbm: null, tx_dbm: null, cause: "dying_gasp" }));
    expect(await screen.findByRole("status", {}, { timeout: 4000 })).toHaveTextContent("ONU offline agora: falta de energia no cliente");
  });

  it("mostra o erro quando a OLT não responde", async () => {
    await click(signal({ status: "failed", error: "a OLT não respondeu (sem resposta SNMP)" }));
    expect(await screen.findByRole("alert", {}, { timeout: 4000 })).toHaveTextContent("a OLT não respondeu");
  });
});
