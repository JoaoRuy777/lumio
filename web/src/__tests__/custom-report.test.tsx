import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { CustomCatalog } from "../api";
import { cellText, CustomReportPage } from "../pages/CustomReportPage";
import { mockApi, renderWithQuery } from "./helpers";

const catalog: CustomCatalog = {
  datasets: [
    {
      key: "onus",
      label: "ONUs e clientes",
      description: "Uma linha por ONU",
      uses_period: false,
      filters: ["olts", "status", "signal", "customer", "city", "q"],
      default_sort: "olt",
      columns: [
        { key: "olt", label: "OLT", kind: "text", default: true, period: false, group: "Rede" },
        { key: "onu", label: "ONU", kind: "int", default: true, period: false, group: "Rede" },
        { key: "rx", label: "Sinal RX (dBm)", kind: "dbm", default: true, period: false, group: "Sinal" },
        { key: "customer", label: "Cliente", kind: "text", default: false, period: false, group: "Cliente" },
        { key: "outages", label: "Quedas no período", kind: "int", default: false, period: true, group: "Alarmes" },
      ],
    },
    {
      key: "alarms",
      label: "Alarmes",
      description: "Alarmes do período",
      uses_period: true,
      filters: ["olts", "kinds", "severities", "state", "city", "q"],
      default_sort: "started",
      columns: [
        { key: "started", label: "Início", kind: "datetime", default: true, period: false, group: "Alarme" },
        { key: "kind", label: "Alarme", kind: "text", default: true, period: false, group: "Alarme" },
      ],
    },
  ],
  kinds: [{ key: "onu_rx_low", label: "Sinal baixo" }],
  severities: [{ key: "critical", label: "Crítico" }],
  olts: [
    { id: "olt-1", name: "Centro" },
    { id: "olt-2", name: "Norte" },
  ],
  rx_low_dbm: -25,
  rx_warn_dbm: -23,
};

function routes(saved: unknown[] = []) {
  return mockApi({
    "GET /reports/custom/catalog": () => ({ json: catalog }),
    "GET /reports/custom/saved": () => ({ json: saved }),
    "POST /reports/custom/run": (body) => {
      const b = body as { columns: string[]; format: string };
      if (b.format !== "json") return { json: {} };
      return {
        json: {
          dataset: "onus",
          label: "ONUs e clientes",
          columns: b.columns.map((k) => catalog.datasets[0].columns.find((c) => c.key === k) ?? { key: k, label: k, kind: "text" }),
          rows: [["Centro", 3, -26.1, "Ana", 0].slice(0, b.columns.length)],
          total: 1,
          truncated: false,
        },
      };
    },
    "POST /reports/custom/saved": (body) => ({
      status: 201,
      json: { id: "r1", name: (body as { name: string }).name, definition: (body as { definition: unknown }).definition, created_by: "Ana", updated_at: "" },
    }),
  });
}

afterEach(() => vi.unstubAllGlobals());

describe("relatório personalizado", () => {
  it("monta com as colunas padrão, filtra OLT e sinal, e baixa em Excel", async () => {
    const calls = routes();
    const createObjectURL = vi.fn(() => "blob:x");
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL, revokeObjectURL: vi.fn() }));
    renderWithQuery(<CustomReportPage />);

    const table = await screen.findByRole("table", { name: "Prévia do relatório" });
    expect(within(table).getByText("-26,1 dBm")).toBeInTheDocument();
    const first = calls.find((c) => c.key === "POST /reports/custom/run")!.body as Record<string, unknown>;
    expect(first).toMatchObject({ dataset: "onus", columns: ["olt", "onu", "rx"], olt_ids: [], format: "json" });
    expect(String(first.from)).toMatch(/Z$/);

    await userEvent.click(screen.getByRole("checkbox", { name: "Norte" }));
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Faixa do sinal" }), "low");
    await userEvent.click(screen.getByRole("checkbox", { name: "Cliente" }));
    await waitFor(() => {
      const last = calls.filter((c) => c.key === "POST /reports/custom/run").at(-1)!.body as Record<string, unknown>;
      expect(last).toMatchObject({ olt_ids: ["olt-2"], signal: "low", columns: ["olt", "onu", "rx", "customer"] });
    });

    // muda a ordem: Cliente sobe uma posição
    await userEvent.click(screen.getByRole("button", { name: "Subir Cliente" }));
    await waitFor(() => {
      const last = calls.filter((c) => c.key === "POST /reports/custom/run").at(-1)!.body as { columns: string[] };
      expect(last.columns).toEqual(["olt", "onu", "customer", "rx"]);
    });

    await userEvent.click(screen.getByRole("button", { name: "Baixar Excel" }));
    await waitFor(() => expect(createObjectURL).toHaveBeenCalled());
    const dl = calls.find((c) => (c.body as { format?: string })?.format === "xlsx")!;
    expect(dl.key).toBe("POST /reports/custom/run");
  });

  it("troca para alarmes, mostra os filtros de alarme e salva como modelo", async () => {
    const calls = routes();
    renderWithQuery(<CustomReportPage />);
    await userEvent.click(await screen.findByRole("radio", { name: /Alarmes/ }));
    expect(screen.getByRole("checkbox", { name: "Sinal baixo" })).toBeInTheDocument();
    expect(screen.queryByRole("combobox", { name: "Faixa do sinal" })).not.toBeInTheDocument();

    await userEvent.type(screen.getByPlaceholderText(/Sinal baixo por OLT/), "Alarmes críticos");
    await userEvent.click(screen.getByRole("button", { name: "Salvar modelo" }));
    expect(await screen.findByText('Modelo "Alarmes críticos" salvo.')).toBeInTheDocument();
    const body = calls.find((c) => c.key === "POST /reports/custom/saved")!.body as { name: string; definition: Record<string, unknown> };
    expect(body.name).toBe("Alarmes críticos");
    expect(body.definition).toMatchObject({ dataset: "alarms", columns: ["started", "kind"], period_days: 7 });
  });

  it("abre um modelo salvo", async () => {
    const calls = routes([
      {
        id: "r9",
        name: "Sinal baixo do Norte",
        definition: { dataset: "onus", columns: ["customer", "rx"], olt_ids: ["olt-2"], signal: "low", period_days: 30 },
        created_by: "Bia",
        updated_at: "",
      },
    ]);
    renderWithQuery(<CustomReportPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Abrir o modelo Sinal baixo do Norte" }));
    await waitFor(() => {
      const last = calls.filter((c) => c.key === "POST /reports/custom/run").at(-1)!.body as Record<string, unknown>;
      expect(last).toMatchObject({ columns: ["customer", "rx"], olt_ids: ["olt-2"], signal: "low" });
    });
    expect(screen.getByRole("button", { name: "30 dias" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "Salvar alterações" })).toBeInTheDocument();
  });

  it("formata as células da prévia", () => {
    expect(cellText(null, "text")).toBe("—");
    expect(cellText(true, "bool")).toBe("Sim");
    expect(cellText(91.666, "pct")).toBe("91,666 %");
    expect(cellText(1234, "int")).toBe("1.234");
  });
});
