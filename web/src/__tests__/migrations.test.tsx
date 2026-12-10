import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Route, Routes } from "react-router";
import { describe, expect, it } from "vitest";
import type { CliScript, CliScripts, MigrationDetail, MigrationItem } from "../api";
import { MigrationPage } from "../pages/MigrationPage";
import { MigrationsPage } from "../pages/MigrationsPage";
import { makeOlt, me, mockApi, renderWithQuery } from "./helpers";

const pon = (id: string, name: string, onus = 8) => ({ id, name, onus_total: onus, onus_online: onus, rx_avg: null, rx_min: null, active_alarms: 0 });
const plan = {
  source_olt: "Centro 01",
  target_olt: "Rural 01",
  pairs: [{ source_pon_id: "s0", source_pon: "0/1/0", target_pon_id: "t0", target_pon: "0/1/0", onus: 2, customers: 1, target_used: 3, vlan: null }],
  items: [
    { serial: "HWTC0001", customer_id: "c1", customer_name: "Maria Souza", source_pon_id: "s0", source_pon: "0/1/0", source_onu_index: 0, target_pon_id: "t0", target_pon: "0/1/0", target_onu_index: 3, online: true },
    { serial: "HWTC0002", customer_id: null, customer_name: null, source_pon_id: "s0", source_pon: "0/1/0", source_onu_index: 5, target_pon_id: "t0", target_pon: "0/1/0", target_onu_index: 5, online: false },
  ],
  errors: [],
  warnings: ["1 ONUs sem cliente cadastrado (não recebem aviso)"],
  customers: 1,
  with_phone: 1,
};

const item = (over: Partial<MigrationItem>): MigrationItem => ({
  id: "i1", serial: "HWTC0001", customer_id: "c1", customer_name: "Maria Souza", source_pon: "0/1/0", source_onu_index: 0,
  target_pon: "0/1/0", target_onu_index: 3, state: "waiting", status: "pending", last_error: null, removal: null, removal_error: null, output: null, found_at: null,
  wrong_position: false, rx_dbm: null, onu_id: null, arrived_at: null, ...over,
});

const detail = (over: Partial<MigrationDetail> = {}): MigrationDetail => ({
  id: "m1", name: "Centro 01 → Rural 01", source_olt_id: "o1", source_olt: "Centro 01", target_olt_id: "o2", target_olt: "Rural 01",
  status: "running", starts_at: "2026-12-11T05:00:00Z", ends_at: "2026-12-11T08:00:00Z", created_by: "Ana", created_at: "2026-12-10T10:00:00Z",
  started_at: "2026-12-11T05:00:00Z", finished_at: null, execute_on_olt: false, notify_customers: true, total: 2, arrived: 1, failed: 0,
  line_profile_id: 10, srv_profile_id: 10, vlan: 300, user_vlan: null, gemport: 1, keep_onu_index: true, description: "{cliente}", onu_type: null,
  remove_from_source: false, notes: null, whatsapp_account_id: null, notify_before_h: 24, msg_before: null, msg_after: null,
  pairs: plan.pairs,
  items: [
    item({ state: "online", onu_id: "onu-9", rx_dbm: -19.4, found_at: "0/1/0 · ONU 3", arrived_at: "2026-12-11T05:10:00Z" }),
    item({ id: "i2", serial: "HWTC0002", customer_id: null, customer_name: null, source_onu_index: 5, target_onu_index: 5 }),
  ],
  windows: [{ id: "w1", pon: "0/1/0", starts_at: "2026-12-11T05:00:00Z", ends_at: "2026-12-11T08:00:00Z", cancelled_at: null, messages: { sent: 1 } }],
  ...over,
});

const script = (over: Partial<CliScript>): CliScript => ({
  id: null, key: null, builtin: false, name: "", vendor: "huawei", action: "provision", models: null, session_start: "",
  commands: "", recover: "", error_patterns: "", ignore_patterns: "", is_default: false, olts: [], updated_at: null, ...over,
});
const scripts: CliScripts = {
  vendors: { huawei: "Huawei", fiberhome: "Fiberhome" },
  actions: { provision: "Provisionar", remove: "Desprovisionar" },
  fields: [{ name: "serial", help: "serial da ONU", example: "HWTC1A2B3C4D" }, { name: "vlan", help: "VLAN", example: "300" }],
  session_fields: [{ name: "senha", help: "senha", example: "••••" }],
  builtins: [
    script({ key: "huawei-provision", builtin: true, name: "Huawei MA5600T/MA5800 — provisionar", commands: "ont add {serial}" }),
    script({ key: "fiberhome-an5516-remove", builtin: true, name: "Fiberhome AN5516 — desprovisionar", vendor: "fiberhome", action: "remove", models: "AN5516-06", session_start: "EN\n{senha}", commands: "cd gpononu\nset whitelist phy_addr address {serial} action delete" }),
  ],
  items: [
    script({ id: "c1", name: "Huawei padrão", is_default: true, commands: "# vlan {gemport}\nont add {pon} {onu} sn-auth {serial} ont-lineprofile-id {perfil_linha}" }),
  ],
};

describe("migrações", () => {
  it("monta o plano (OLT de/para, PON de/para) e cria a migração", async () => {
    const calls = mockApi({
      "GET /migrations": () => ({ json: [] }),
      "GET /olts": () => ({
        json: {
          items: [
            makeOlt({ id: "o1", name: "Centro 01", vendor: "fiberhome", model: "AN5516-06" }),
            makeOlt({ id: "o2", name: "Rural 01", vendor: "huawei", model: "MA5800-X7" }),
          ],
          usage: { used: 2, limit: 5 },
        },
      }),
      "GET /cli-scripts": () => ({ json: scripts }),
      "GET /olts/o1/pons": () => ({ json: [pon("s0", "1/1"), pon("s1", "1/2")] }),
      "GET /olts/o2/pons": () => ({ json: [pon("t0", "0/1/0", 3), pon("t1", "0/1/1", 0)] }),
      "GET /whatsapp/accounts": () => ({ json: [] }),
      "POST /migrations/preview": () => ({ json: plan }),
      "POST /migrations": () => ({ status: 201, json: detail({ status: "planned" }) }),
    });
    renderWithQuery(<MigrationsPage me={me} />, { route: "/migracoes" });
    await userEvent.click(await screen.findByRole("button", { name: "Nova migração" }));
    const form = screen.getByRole("form", { name: "Nova migração" });
    await waitFor(() => expect(within(form).getAllByRole("option", { name: "Centro 01 · Fiberhome AN5516-06" }).length).toBeGreaterThan(0));
    await userEvent.selectOptions(within(form).getByLabelText("OLT de origem (de)"), "o1");
    await userEvent.selectOptions(within(form).getByLabelText("OLT de destino (para)"), "o2");
    await waitFor(() => expect(within(form).getByRole("option", { name: "PON 0/1/0 (3 ONUs)" })).toBeInTheDocument());
    await userEvent.selectOptions(within(form).getByLabelText("PON de origem 1"), "s0");
    await userEvent.selectOptions(within(form).getByLabelText("PON de destino 1"), "t0");
    await userEvent.type(within(form).getByLabelText("VLAN 1"), "300");
    await userEvent.type(within(form).getByLabelText("Perfil de linha"), "10");
    // Fiberhome -> Huawei: aviso de fabricantes diferentes e os scripts de cada lado
    expect(within(form).getByText(/Migração entre fabricantes/)).toBeInTheDocument();
    expect(within(form).queryByLabelText("Tipo da ONU")).toBeNull();          // destino Huawei não pede
    expect(within(form).getByText("ont-lineprofile-id · o script usa")).toBeInTheDocument();
    await userEvent.click(within(form).getByLabelText(/A Lumio executa na OLT de destino/));
    await userEvent.click(within(form).getByLabelText(/Desprovisionar da OLT de origem/));
    const used = within(form).getByLabelText("Scripts da migração");
    expect(used).toHaveTextContent("Provisionar na Rural 01: Huawei padrão");
    expect(used).toHaveTextContent("Desprovisionar na Centro 01: Fiberhome AN5516 — desprovisionar (modelo da Lumio)");
    await userEvent.click(within(form).getByRole("button", { name: "Ver plano" }));

    const view = await screen.findByRole("region", { name: "Plano da migração" });
    expect(within(view).getByText("Plano: 2 ONUs de Centro 01 para Rural 01")).toBeInTheDocument();
    expect(within(view).getByText("1 ONUs sem cliente cadastrado (não recebem aviso)")).toBeInTheDocument();
    expect(within(view).getByText("(outro número)")).toBeInTheDocument();
    expect(within(form).getByLabelText("Nome da migração")).toHaveValue("Centro 01 → Rural 01");
    await userEvent.click(within(form).getByRole("button", { name: "Criar migração" }));

    await waitFor(() => expect(calls.some((c) => c.key === "POST /migrations")).toBe(true));
    expect(calls.find((c) => c.key === "POST /migrations")!.body).toMatchObject({
      source_olt_id: "o1", target_olt_id: "o2", name: "Centro 01 → Rural 01", keep_onu_index: true,
      pairs: [{ source_pon_id: "s0", target_pon_id: "t0", vlan: 300 }], line_profile_id: 10, gemport: 1, notify_customers: false,
      execute_on_olt: true, remove_from_source: true,
    });
  }, 30_000);

  it("acompanha as ONUs chegando e conclui", async () => {
    const calls = mockApi({
      "GET /migrations/m1": () => ({ json: detail() }),
      "POST /migrations/m1/finish": () => ({ json: detail({ status: "done", arrived: 2 }) }),
    });
    window.confirm = () => true;
    renderWithQuery(
      <Routes>
        <Route path="/migracoes/:id" element={<MigrationPage me={me} />} />
      </Routes>,
      { route: "/migracoes/m1" },
    );
    expect((await screen.findAllByText("1 de 2 ONUs no destino (50%)")).length).toBe(2);   // geral e da PON
    expect(screen.getByText("No ar no destino")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "-19,4 dBm" })).toHaveAttribute("href", "/onus/onu-9");
    expect(screen.getByText(/1 enviada/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Aguardando \(1\)/ }));
    expect(screen.queryByText("Maria Souza")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Concluir migração" }));
    await waitFor(() => expect(calls.some((c) => c.key === "POST /migrations/m1/finish")).toBe(true));
    expect(await screen.findByText("Concluída")).toBeInTheDocument();
  });

  it("mostra a execução na OLT e manda de novo as que falharam", async () => {
    const failed = detail({
      execute_on_olt: true,
      remove_from_source: true,
      items: [
        item({ status: "provisioned", state: "online", removal: "done", output: "> ont add 0 3 sn-auth HWTC0001\n  success: 1" }),
        item({ id: "i2", serial: "HWTC0002", status: "failed", last_error: "ont add: Failure: SN already exists" }),
      ],
    });
    const calls = mockApi({
      "GET /migrations/m1": () => ({ json: failed }),
      "POST /migrations/m1/retry": () => ({ json: detail({ execute_on_olt: true }) }),
    });
    renderWithQuery(
      <Routes>
        <Route path="/migracoes/:id" element={<MigrationPage me={me} />} />
      </Routes>,
      { route: "/migracoes/m1" },
    );
    expect(await screen.findByText("Provisionada")).toBeInTheDocument();
    expect(screen.getByText("desprovisionada da origem")).toBeInTheDocument();
    expect(screen.getByText("ont add: Failure: SN already exists")).toBeInTheDocument();
    expect(screen.getByText("Lumio na OLT (e desprovisiona da origem)")).toBeInTheDocument();
    await userEvent.click(screen.getByText("ver resposta da OLT"));
    expect(screen.getByText(/success: 1/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Tentar de novo as que falharam" }));
    await waitFor(() => expect(calls.some((c) => c.key === "POST /migrations/m1/retry")).toBe(true));
  });
});
