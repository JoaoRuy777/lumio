import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type FormEvent } from "react";
import { api, ApiError, type ErpIntegration } from "../api";
import { ago } from "../format";
import { useToast } from "../toast";
import { Button, Card, Field, inputClass, Loading } from "./ui";

type Form = { url: string; lookup_url: string; username: string; password: string; token: string };

const n = (v: number) => v.toLocaleString("pt-BR");

/**
 * Cartão do admin: clientes vindos da API de conexões do ERP (ex.: connections_maps.php).
 * O notificador lê a lista a cada hora; senha e token nunca voltam do servidor.
 */
export function ErpSettings() {
  const qc = useQueryClient();
  const toast = useToast();
  const { data, isError } = useQuery({
    queryKey: ["erp-integration"],
    queryFn: () => api<ErpIntegration>("/erp-integration"),
    refetchInterval: (q) => (q.state.data?.requested ? 5_000 : 30_000),
  });
  const [form, setForm] = useState<Form | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (data && form === null) setForm({ url: data.url ?? "", lookup_url: data.lookup_url ?? "", username: data.username ?? "", password: "", token: "" });
  }, [data, form]);

  const done = (saved: ErpIntegration) => {
    qc.setQueryData(["erp-integration"], saved);
    qc.invalidateQueries({ queryKey: ["customers"] });
    setError(null);
  };
  const save = useMutation({
    mutationFn: (body: Partial<Form>) => api<ErpIntegration>("/erp-integration", { method: "PUT", body }),
    onSuccess: (saved) => {
      done(saved);
      setForm({ url: saved.url ?? "", lookup_url: saved.lookup_url ?? "", username: saved.username ?? "", password: "", token: "" });
      toast(saved.enabled ? "Acesso ao ERP salvo: a sincronização começa em até 30 segundos" : "Sincronização com o ERP desligada", "ok");
    },
    onError: (e) => setError(e instanceof ApiError ? e.message : "não foi possível salvar"),
  });
  const sync = useMutation({
    mutationFn: () => api<ErpIntegration>("/erp-integration/sync", { method: "POST" }),
    onSuccess: (saved) => {
      done(saved);
      toast("Sincronização pedida: começa em até 30 segundos", "ok");
    },
    onError: (e) => setError(e instanceof ApiError ? e.message : "não foi possível pedir a sincronização"),
  });

  function submit(e: FormEvent) {
    e.preventDefault();
    if (!form) return;
    save.mutate({
      url: form.url,
      lookup_url: form.lookup_url,
      username: form.username,
      ...(form.password ? { password: form.password } : {}),
      ...(form.token ? { token: form.token } : {}),
    });
  }

  const set = (k: keyof Form) => (e: React.ChangeEvent<HTMLInputElement>) => form && setForm({ ...form, [k]: e.target.value });
  const s = data?.stats;

  return (
    <Card title="Clientes do ERP">
      {isError && !data ? (
        <p role="alert" className="m-4 rounded-md bg-red-50 px-3 py-2 text-sm text-red-700">
          Não foi possível carregar a integração com o ERP.
        </p>
      ) : !data || !form ? (
        <Loading rows={3} />
      ) : (
        <form onSubmit={submit} className="max-w-xl space-y-4 p-4" aria-label="Clientes do ERP">
          <p className="text-sm text-slate-600">
            A Lumio lê, a cada hora, a lista de conexões do ERP e mantém a base de clientes em dia: cliente novo entra, quem mudou é
            atualizado e contrato cancelado sai. A ligação com a ONU é pelo <b>serial</b>. CTO e porta vêm do ERP quando a CTO está
            cadastrada na Lumio; o que o ERP não informa fica como estava. Telefone e plano completados por CSV (Clientes → Importar)
            ficam como estão. A Lumio <b>só lê</b>: nada é alterado no ERP.
          </p>
          {data.enabled && (
            <div
              role="status"
              className={`space-y-1 rounded-md px-3 py-2 text-sm ${
                data.sync_error ? "bg-red-50 text-red-800" : data.sync_at ? "bg-emerald-50 text-emerald-900" : "bg-amber-50 text-amber-900"
              }`}
            >
              {data.sync_error ? (
                <p>Falhou {data.tried_at ? ago(data.tried_at) : ""}: {data.sync_error}</p>
              ) : data.requested || !data.sync_at ? (
                <p>Sincronizando… (a primeira leitura leva alguns segundos)</p>
              ) : (
                <p>
                  Funcionando: última sincronização {ago(data.sync_at)} · <b>{n(data.customers)}</b> clientes do ERP na Lumio
                </p>
              )}
              {s && (
                <p className="text-xs opacity-90">
                  Última leitura: {n(s.fetched)} conexões → {n(s.customers)} clientes ({n(s.created)} novos, {n(s.updated)} conferidos
                  {s.moved ? `, ${n(s.moved)} com ONU trocada` : ""}
                  {s.removed ? `, ${n(s.removed)} removidos` : ""}). Fora: {n(s.cancelled)} cancelados, {n(s.no_serial)} sem serial,{" "}
                  {n(s.duplicates)} serial repetido. {n(s.no_coords)} sem coordenadas (não aparecem no mapa);{" "}
                  {n(s.unmatched)} ainda sem ONU coletada na Lumio.
                  {s.cto_linked !== undefined &&
                    ` ${n(s.cto_linked)} ligados à CTO${s.cto_missing ? ` (${n(s.cto_missing)} com CTO que não está cadastrada na Lumio)` : ""}.`}
                  {s.port_linked != null &&
                    ` ${n(s.port_linked)} com porta da CTO${s.ports_freed ? `; ${n(s.ports_freed)} perderam a porta para outro cliente do ERP` : ""}.`}
                  {s.with_pppoe != null && ` ${n(s.with_pppoe)} com PPPoE.`}
                </p>
              )}
            </div>
          )}
          <Field label="Endereço da API de conexões" hint="vazio desliga a sincronização">
            <input
              className={inputClass}
              value={form.url}
              onChange={set("url")}
              placeholder="https://apis.seuprovedor.com.br/connections_maps.php"
              inputMode="url"
              maxLength={300}
            />
          </Field>
          <Field
            label="Endereço da consulta de uma conexão (opcional)"
            hint='liga o botão "Consultar no ERP" na tela de Clientes: busca a conexão pelo PPPoE, na hora, com o mesmo usuário, senha e token. As senhas que o ERP devolve não são guardadas nem mostradas.'
          >
            <input
              className={inputClass}
              value={form.lookup_url}
              onChange={set("lookup_url")}
              placeholder="https://apis.seuprovedor.com.br/conexoes.php"
              inputMode="url"
              maxLength={300}
            />
          </Field>
          <div className="grid gap-4 sm:grid-cols-3">
            <Field label="Usuário">
              <input className={inputClass} value={form.username} onChange={set("username")} autoComplete="off" maxLength={200} />
            </Field>
            <Field label="Senha" hint={data.has_password ? "vazio mantém a atual" : undefined}>
              <input
                className={inputClass}
                type="password"
                value={form.password}
                onChange={set("password")}
                autoComplete="new-password"
                placeholder={data.has_password ? "••••••••" : ""}
                maxLength={500}
              />
            </Field>
            <Field label="Token" hint={data.has_token ? "vazio mantém o atual" : undefined}>
              <input
                className={inputClass}
                type="password"
                value={form.token}
                onChange={set("token")}
                autoComplete="off"
                placeholder={data.has_token ? "••••••••" : ""}
                maxLength={2000}
              />
            </Field>
          </div>
          {error && (
            <p role="alert" className="rounded-md bg-red-50 px-3 py-2 text-sm text-red-700">
              {error}
            </p>
          )}
          <div className="flex flex-wrap items-center gap-3">
            <Button type="submit" disabled={save.isPending}>
              {save.isPending ? "Salvando…" : "Salvar acesso"}
            </Button>
            {data.enabled && (
              <Button type="button" variant="secondary" onClick={() => sync.mutate()} disabled={sync.isPending || data.requested}>
                {data.requested ? "Sincronizando…" : "Sincronizar agora"}
              </Button>
            )}
          </div>
        </form>
      )}
    </Card>
  );
}
