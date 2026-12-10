import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { AtRiskOnu } from "../api";
import { SignalTrendPage } from "../pages/SignalTrendPage";
import { mockApi, renderWithQuery } from "./helpers";

const risk = (over: Partial<AtRiskOnu>): AtRiskOnu => ({
  onu_id: "n1",
  serial: "HWTC00000001",
  onu_index: 1,
  rx_dbm: -24,
  olt_id: "o1",
  olt_name: "olt-centro",
  pon: "0/1/0",
  slope_db_day: -2,
  points: 30,
  days_to_limit: 1.5,
  customer_id: null,
  customer_name: null,
  ...over,
});

describe("sinal piorando", () => {
  it("lista todas, filtra por OLT e ordena", async () => {
    mockApi({
      "GET /onus-at-risk": () => ({
        json: [
          risk({
            onu_id: "n1",
            serial: "HWTC00000001",
            days_to_limit: 0.3,
            slope_db_day: -9.5,
            customer_name: "Maria Souza",
          }),
          risk({
            onu_id: "n2",
            serial: "HWTC00000002",
            days_to_limit: 4,
            slope_db_day: -1,
            olt_id: "o2",
            olt_name: "olt-rural",
          }),
          risk({
            onu_id: "n3",
            serial: "FHTT00000003",
            days_to_limit: 2,
            slope_db_day: -14,
            rx_dbm: -26.5,
          }),
        ],
      }),
    });
    renderWithQuery(<SignalTrendPage />, { route: "/sinal-piorando" });
    expect(await screen.findByText("Maria Souza")).toBeInTheDocument();
    const summary = screen.getByLabelText("Resumo");
    expect(summary).toHaveTextContent("3 ONUs com sinal piorando");
    expect(summary).toHaveTextContent("1 chegam ao limite em menos de 24 h");
    const serials = () =>
      screen
        .getAllByRole("link", { name: /^(HWTC|FHTT)/ })
        .map((a) => a.textContent);
    expect(serials()).toEqual(["HWTC00000001", "FHTT00000003", "HWTC00000002"]); // mais urgentes primeiro
    expect(screen.getByText("~7 h")).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText("Ordenar"), "slope");
    expect(serials()).toEqual(["FHTT00000003", "HWTC00000001", "HWTC00000002"]);
    await userEvent.selectOptions(screen.getByLabelText("OLT"), "o2");
    expect(serials()).toEqual(["HWTC00000002"]);
    expect(
      within(screen.getByRole("table")).getByText("sem cliente cadastrado"),
    ).toBeInTheDocument();
  });
});
