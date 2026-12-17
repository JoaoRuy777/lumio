import { useQuery } from "@tanstack/react-query";
import { useState, type FormEvent, type ReactNode } from "react";
import {
  api,
  ApiError,
  scriptFor,
  type CliScripts,
  type ConnectionTest,
  type ErpOltName,
  type Olt,
  type OltInput,
  type OltSaved,
} from "../api";
import { Button, Field, inputClass } from "./ui";

interface Props {
  olt?: Olt; // presente = edição
  onSaved: (saved: OltSaved) => void;
  onCancel: () => void;
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <fieldset className="space-y-3">
      <legend className="mb-2 text-xs font-semibold tracking-wide text-slate-500 uppercase">
        {title}
      </legend>
      {children}
    </fieldset>
  );
}

export function OltForm({ olt, onSaved, onCancel }: Props) {
  const editing = olt !== undefined;
  const [form, setForm] = useState({
    name: olt?.name ?? "",
    host: olt?.host ?? "",
    snmp_port: String(olt?.snmp_port ?? 161),
    community: "",
    community_write: "",
    status_interval_s: String(olt?.status_interval_s ?? 60),
    optical_interval_s: String(olt?.optical_interval_s ?? 300),
    enabled: olt?.enabled ?? true,
    lat: olt?.lat != null ? String(olt.lat) : "",
    lon: olt?.lon != null ? String(olt.lon) : "",
    cli_protocol: (olt?.cli_protocol ?? "ssh") as "ssh" | "telnet",
    cli_port: olt?.cli_port != null ? String(olt.cli_port) : "",
    cli_user: olt?.cli_user ?? "",
    cli_password: "",
    provision_script_id: olt?.provision_script_id ?? "",
    remove_script_id: olt?.remove_script_id ?? "",
    erp_name: olt?.erp_name ?? "",
  });
  const [test, setTest] = useState<ConnectionTest | null>(null);
  const [testing, setTesting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [removeWrite, setRemoveWrite] = useState(false);
  const scripts = useQuery({
    queryKey: ["cli-scripts"],
    queryFn: () => api<CliScripts>("/cli-scripts"),
  });
  // nomes de OLT que o ERP usa nos clientes (vazio sem a integração com o ERP)
  const erpNames = useQuery({
    queryKey: ["erp-olt-names"],
    queryFn: () => api<ErpOltName[]>("/erp-integration/olt-names"),
    retry: false,
  });

  const set =
    (key: keyof typeof form) => (e: { target: { value: string } }) => {
      setForm((f) => ({ ...f, [key]: e.target.value }));
      if (key === "host" || key === "snmp_port" || key === "community")
        setTest(null);
    };

  // Na edição, community em branco = usa a que já está salva
  const useSavedCommunity = editing && form.community === "";
  const accessChanged =
    editing &&
    (form.host !== olt.host ||
      Number(form.snmp_port) !== olt.snmp_port ||
      form.community !== "");
  const canTest =
    form.host !== "" &&
    form.snmp_port !== "" &&
    (form.community !== "" || useSavedCommunity);

  async function testConnection() {
    setTesting(true);
    setTest(null);
    try {
      const result =
        useSavedCommunity && !accessChanged
          ? await api<ConnectionTest>(`/olts/${olt.id}/test-connection`, {
              method: "POST",
            })
          : await api<ConnectionTest>("/olts/test-connection", {
              method: "POST",
              body: {
                host: form.host,
                snmp_port: Number(form.snmp_port),
                community: form.community,
              },
            });
      setTest(result);
    } catch (err) {
      setTest({
        ok: false,
        error: err instanceof ApiError ? err.message : "falha ao testar",
      });
    } finally {
      setTesting(false);
    }
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    setSaving(true);
    setError(null);
    const body: OltInput = {
      name: form.name,
      host: form.host,
      snmp_port: Number(form.snmp_port),
      status_interval_s: Number(form.status_interval_s),
      optical_interval_s: Number(form.optical_interval_s),
      enabled: form.enabled,
      ...(form.community ? { community: form.community } : {}),
      ...(form.community_write
        ? { community_write: form.community_write }
        : removeWrite
          ? { community_write: "" }
          : {}),
      cli_protocol: form.cli_protocol,
      ...(form.cli_port.trim() ? { cli_port: Number(form.cli_port) } : {}),
      ...(form.cli_user.trim() || olt?.cli_user
        ? { cli_user: form.cli_user.trim() }
        : {}),
      ...(form.cli_password ? { cli_password: form.cli_password } : {}),
      // na edição "" volta ao automático; no cadastro, só manda se escolheu
      ...(editing || form.provision_script_id
        ? { provision_script_id: form.provision_script_id }
        : {}),
      ...(editing || form.remove_script_id
        ? { remove_script_id: form.remove_script_id }
        : {}),
      ...(form.erp_name.trim() || olt?.erp_name
        ? { erp_name: form.erp_name.trim() }
        : {}),
      ...(form.lat.trim() && form.lon.trim()
        ? {
            lat: Number(form.lat.replace(",", ".")),
            lon: Number(form.lon.replace(",", ".")),
          }
        : {}),
    };
    try {
      const saved = editing
        ? await api<OltSaved>(`/olts/${olt.id}`, { method: "PATCH", body })
        : await api<OltSaved>("/olts", { method: "POST", body });
      onSaved(saved);
    } catch (err) {
      setError(
        err instanceof ApiError ? err.message : "não foi possível salvar",
      );
    } finally {
      setSaving(false);
    }
  }

  return (
    <form
      onSubmit={submit}
      className="space-y-6"
      aria-label={editing ? "Editar OLT" : "Nova OLT"}
    >
      <Section title="Identificação">
        <Field
          label="Nome"
          hint="como a OLT aparece no painel, ex.: olt-centro"
        >
          <input
            className={inputClass}
            value={form.name}
            onChange={set("name")}
            required
            maxLength={80}
          />
        </Field>
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={form.enabled}
            onChange={(e) =>
              setForm((f) => ({ ...f, enabled: e.target.checked }))
            }
          />
          Coleta ativada
        </label>
        <Field
          label="Nome no ERP (opcional)"
          hint="o ponto de acesso desta OLT no ERP, se for diferente do nome acima; serve para conferir o cadastro dos clientes com a rede"
        >
          <input
            className={inputClass}
            value={form.erp_name}
            onChange={set("erp_name")}
            maxLength={200}
            list="erp-olt-names"
            placeholder="ex.: OLT - HW - MARILIA - CENTRO - 01"
          />
        </Field>
        <datalist id="erp-olt-names">
          {(erpNames.data ?? []).map((n) => (
            <option key={n.name} value={n.name}>
              {n.customers} clientes
            </option>
          ))}
        </datalist>
      </Section>

      <Section title="Acesso SNMP">
        <div className="grid grid-cols-3 gap-3">
          <div className="col-span-2">
            <Field label="Endereço (IP ou nome)">
              <input
                className={inputClass}
                value={form.host}
                onChange={set("host")}
                required
                placeholder="10.0.0.2"
              />
            </Field>
          </div>
          <Field label="Porta">
            <input
              className={inputClass}
              type="number"
              min={1}
              max={65535}
              value={form.snmp_port}
              onChange={set("snmp_port")}
              required
            />
          </Field>
        </div>
        <div className="grid grid-cols-3 gap-3">
          <Field label="Versão">
            <input className={inputClass} value="v2c" disabled />
          </Field>
          <div className="col-span-2">
            <Field
              label="Community"
              hint={
                editing
                  ? "deixe em branco para manter a atual"
                  : "fica cifrada no banco e nunca é exibida de volta"
              }
            >
              <input
                className={inputClass}
                type="password"
                value={form.community}
                onChange={set("community")}
                required={!editing}
                autoComplete="off"
                placeholder={editing ? "••••••" : ""}
              />
            </Field>
          </div>
        </div>
        <Field
          label="Community de escrita (opcional)"
          hint={
            olt?.has_community_write && !removeWrite
              ? "configurada; deixe em branco para manter. Usada só para reiniciar ONUs pelo painel"
              : "só para reiniciar ONUs pelo painel; sem ela, o reinício usa a community acima"
          }
        >
          <input
            className={inputClass}
            type="password"
            value={form.community_write}
            onChange={(e) => {
              setForm((f) => ({ ...f, community_write: e.target.value }));
              setRemoveWrite(false);
            }}
            autoComplete="off"
            placeholder={
              olt?.has_community_write && !removeWrite ? "••••••" : ""
            }
          />
        </Field>
        {olt?.has_community_write && !removeWrite && !form.community_write && (
          <button
            type="button"
            className="-mt-2 text-xs text-slate-500 underline"
            onClick={() => setRemoveWrite(true)}
          >
            remover a community de escrita
          </button>
        )}
        <div className="flex items-start gap-3">
          <Button
            variant="secondary"
            onClick={testConnection}
            disabled={!canTest || testing}
          >
            {testing ? "Testando…" : "Testar conexão"}
          </Button>
          {test && <TestResult test={test} />}
        </div>
      </Section>

      <Section title="Acesso SSH/Telnet (opcional)">
        <p className="-mt-1 text-xs text-slate-500">
          Para a Lumio executar as migrações nesta OLT (ont add, service-port).
          Use um usuário só para a Lumio, com permissão de configuração. O
          endereço é o mesmo do SNMP.
        </p>
        <div className="grid grid-cols-3 gap-3">
          <Field label="Protocolo">
            <select
              className={inputClass}
              value={form.cli_protocol}
              onChange={(e) =>
                setForm((f) => ({
                  ...f,
                  cli_protocol: e.target.value as "ssh" | "telnet",
                }))
              }
            >
              <option value="ssh">SSH</option>
              <option value="telnet">Telnet</option>
            </select>
          </Field>
          <Field
            label="Porta CLI"
            hint={`vazio: ${form.cli_protocol === "ssh" ? 22 : 23}`}
          >
            <input
              className={inputClass}
              type="number"
              min={1}
              max={65535}
              value={form.cli_port}
              onChange={set("cli_port")}
            />
          </Field>
          <Field
            label="Usuário CLI"
            hint={olt?.cli_user ? "apague para tirar o acesso" : undefined}
          >
            <input
              className={inputClass}
              value={form.cli_user}
              onChange={set("cli_user")}
              autoComplete="off"
              maxLength={64}
            />
          </Field>
        </div>
        <Field
          label="Senha CLI"
          hint={
            olt?.has_cli
              ? "configurada; deixe em branco para manter"
              : "fica cifrada e não aparece de novo"
          }
        >
          <input
            className={inputClass}
            type="password"
            value={form.cli_password}
            onChange={set("cli_password")}
            autoComplete="new-password"
            maxLength={128}
            placeholder={olt?.has_cli ? "••••••" : ""}
          />
        </Field>
        {scripts.data && (
          <div className="grid grid-cols-2 gap-3">
            {(["provision", "remove"] as const).map((action) => {
              const key =
                action === "provision"
                  ? "provision_script_id"
                  : "remove_script_id";
              const auto = olt?.vendor
                ? scriptFor(scripts.data, { ...olt, [key]: null }, action)
                : null;
              const options = scripts.data.items.filter(
                (s) =>
                  s.action === action &&
                  (!olt?.vendor || s.vendor === olt.vendor),
              );
              return (
                <Field
                  key={action}
                  label={
                    action === "provision"
                      ? "Script para provisionar"
                      : "Script para desprovisionar"
                  }
                  hint="automático: o padrão do provedor para o fabricante, ou o modelo da Lumio"
                >
                  <select
                    className={inputClass}
                    value={form[key]}
                    onChange={(e) =>
                      setForm((f) => ({ ...f, [key]: e.target.value }))
                    }
                  >
                    <option value="">
                      Automático{auto ? ` (${auto.name})` : ""}
                    </option>
                    {options.map((s) => (
                      <option key={s.id} value={s.id!}>
                        {s.name}
                        {olt?.vendor
                          ? ""
                          : ` · ${scripts.data!.vendors[s.vendor]}`}
                      </option>
                    ))}
                  </select>
                </Field>
              );
            })}
          </div>
        )}
      </Section>

      <Section title="Intervalos de coleta">
        <div className="grid grid-cols-2 gap-3">
          <Field label="Estado das ONUs (s)" hint="mínimo 30 s">
            <input
              className={inputClass}
              type="number"
              min={30}
              max={3600}
              value={form.status_interval_s}
              onChange={set("status_interval_s")}
              required
            />
          </Field>
          <Field label="Potência óptica (s)" hint="mínimo 60 s">
            <input
              className={inputClass}
              type="number"
              min={60}
              max={86400}
              value={form.optical_interval_s}
              onChange={set("optical_interval_s")}
              required
            />
          </Field>
        </div>
      </Section>

      <Section title="Localização no mapa (opcional)">
        <div className="grid grid-cols-2 gap-3">
          <Field
            label="Latitude"
            hint="ex.: -22.2139 (clique com o botão direito no Google Maps para copiar)"
          >
            <input
              className={inputClass}
              inputMode="decimal"
              value={form.lat}
              onChange={set("lat")}
              placeholder="-22.2139"
            />
          </Field>
          <Field
            label="Longitude"
            hint="sem coordenada, o mapa usa o centro dos clientes da OLT"
          >
            <input
              className={inputClass}
              inputMode="decimal"
              value={form.lon}
              onChange={set("lon")}
              placeholder="-49.9458"
            />
          </Field>
        </div>
      </Section>

      {error && (
        <p
          role="alert"
          className="rounded-md bg-red-50 px-3 py-2 text-sm text-red-700"
        >
          {error}
        </p>
      )}
      <div className="flex justify-end gap-2 border-t border-slate-200 pt-4">
        <Button variant="secondary" onClick={onCancel}>
          Cancelar
        </Button>
        <Button type="submit" disabled={saving}>
          {saving ? "Salvando e descobrindo ONUs…" : "Salvar"}
        </Button>
      </div>
    </form>
  );
}

function TestResult({ test }: { test: ConnectionTest }) {
  if (!test.ok) {
    return (
      <p
        role="status"
        className="rounded-md bg-red-50 px-3 py-2 text-sm text-red-700"
      >
        {test.error}
      </p>
    );
  }
  const vendor = test.vendor
    ? test.vendor[0].toUpperCase() + test.vendor.slice(1)
    : "";
  return (
    <p
      role="status"
      className="rounded-md bg-emerald-50 px-3 py-2 text-sm text-emerald-800"
    >
      <strong>
        {vendor} {test.model}
      </strong>{" "}
      ({test.sys_name}) · {test.pon_ports?.length ?? 0} portas PON · {test.onus}{" "}
      ONUs
    </p>
  );
}
