import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type FormEvent } from "react";
import { api, ApiError, type AcsIntegration } from "../api";
import { ago } from "../format";
import { useToast } from "../toast";
import { Button, Card, Field, inputClass, Loading } from "./ui";

interface AcsLink {
  url: string | null;
}

/** Cartão do admin: endereço do ACS TR-069, usado no botão "Abrir no ACS" da página da ONU. */
export function AcsSettings() {
  const qc = useQueryClient();
  const toast = useToast();
  const { data } = useQuery({ queryKey: ["acs-link"], queryFn: () => api<AcsLink>("/acs-link") });
  const [url, setUrl] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (data) setUrl(data.url ?? "");
  }, [data]);

  const save = useMutation({
    mutationFn: (value: string) => api<AcsLink>("/acs-link", { method: "PUT", body: { url: value } }),
    onSuccess: (saved) => {
      qc.setQueryData(["acs-link"], saved);
      qc.invalidateQueries({ queryKey: ["me"] });
      setUrl(saved.url ?? "");
      setError(null);
      toast(saved.url ? "Endereço do ACS salvo" : "Integração com o ACS desligada", "ok");
    },
    onError: (e) => setError(e instanceof ApiError ? e.message : "não foi possível salvar"),
  });

  function submit(e: FormEvent) {
    e.preventDefault();
    if (url !== null) save.mutate(url);
  }

  return (
    <Card title="ACS TR-069">
      {url === null ? (
        <Loading rows={2} />
      ) : (
        <form onSubmit={submit} className="max-w-xl space-y-4 p-4" aria-label="ACS TR-069">
          <p className="text-sm text-slate-600">
            Com o endereço preenchido, a página de cada ONU ganha o botão <b>Abrir no ACS</b>, que leva direto ao equipamento no ACS
            (Wi-Fi, PPPoE, reiniciar). O login é o do próprio ACS: cada técnico entra com o usuário dele lá.
          </p>
          <Field label="Endereço do painel do ACS" hint="deixe vazio para esconder o botão">
            <input
              className={inputClass}
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder="https://acs.seuprovedor.com.br"
              inputMode="url"
              maxLength={200}
            />
          </Field>
          {error && (
            <p role="alert" className="rounded-md bg-red-50 px-3 py-2 text-sm text-red-700">
              {error}
            </p>
          )}
          <div className="flex flex-wrap items-center gap-3">
            <Button type="submit" disabled={save.isPending}>
              {save.isPending ? "Salvando…" : "Salvar"}
            </Button>
            {data?.url && (
              <a href={data.url} target="_blank" rel="noreferrer" className="text-sm font-medium text-brand-600 hover:underline">
                Testar: abrir o ACS
              </a>
            )}
          </div>
        </form>
      )}
      <AcsApiAccess />
    </Card>
  );
}

/**
 * Usuário da API do ACS para o coletor ler as CPEs (PPPoE em uso, WAN, telefone, aparelhos
 * conectados) e abrir o chamado de PPPoE trocado. A senha nunca volta do servidor.
 */
function AcsApiAccess() {
  const qc = useQueryClient();
  const toast = useToast();
  const { data } = useQuery({ queryKey: ["acs-integration"], queryFn: () => api<AcsIntegration>("/acs-integration"), refetchInterval: 30_000 });
  const [form, setForm] = useState<{ api_url: string; username: string; password: string } | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (data && form === null) setForm({ api_url: data.api_url ?? "", username: data.username ?? "", password: "" });
  }, [data, form]);

  const save = useMutation({
    mutationFn: (body: { api_url: string; username: string; password?: string }) =>
      api<AcsIntegration>("/acs-integration", { method: "PUT", body }),
    onSuccess: (saved) => {
      qc.setQueryData(["acs-integration"], saved);
      setForm({ api_url: saved.api_url ?? "", username: saved.username ?? "", password: "" });
      setError(null);
      toast(saved.enabled ? "Acesso à API do ACS salvo: o coletor começa a ler em até 1 minuto" : "Leitura do ACS desligada", "ok");
    },
    onError: (e) => setError(e instanceof ApiError ? e.message : "não foi possível salvar"),
  });

  if (!data || !form) return null;
  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) => setForm({ ...form, [k]: e.target.value });

  function submit(e: FormEvent) {
    e.preventDefault();
    if (form) save.mutate({ api_url: form.api_url, username: form.username, ...(form.password ? { password: form.password } : {}) });
  }

  return (
    <form onSubmit={submit} className="max-w-xl space-y-4 border-t border-slate-200 p-4" aria-label="API do ACS">
      <div>
        <h3 className="font-semibold">Leitura das ONUs pelo coletor</h3>
        <p className="text-sm text-slate-600">
          Com um usuário da API do ACS, o coletor (que fica na sua rede) lê a cada minuto o PPPoE em uso, a WAN, o telefone e os aparelhos
          conectados de cada ONU. Isso aparece na página da ONU, a busca passa a achar cliente por <b>login PPPoE</b> e <b>MAC</b>, e a
          Lumio abre chamado quando o ACS acusa <b>PPPoE trocado</b>. Crie no ACS um usuário só para isso.
        </p>
      </div>
      {data.enabled && (
        <p
          role="status"
          className={`rounded-md px-3 py-2 text-sm ${data.sync_error ? "bg-red-50 text-red-800" : data.sync_at ? "bg-emerald-50 text-emerald-900" : "bg-amber-50 text-amber-900"}`}
        >
          {data.sync_error
            ? `Falhou: ${data.sync_error}`
            : data.sync_at
              ? `Funcionando: última leitura ${ago(data.sync_at)} · ${data.acs_cpes ?? data.cpes} ONUs no ACS, ${data.matched} ligadas às ONUs da Lumio`
              : "Aguardando o coletor fazer a primeira leitura (até 1 minuto; o coletor precisa estar ligado)."}
        </p>
      )}
      <Field label="Endereço da API do ACS" hint={`vazio = o mesmo do painel${data.panel_url ? ` (${data.panel_url})` : ""}; use o endereço que o coletor alcança`}>
        <input className={inputClass} value={form.api_url} onChange={set("api_url")} placeholder="http://10.0.0.5:8090" inputMode="url" maxLength={200} />
      </Field>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Usuário da API" hint="vazio desliga a leitura">
          <input className={inputClass} value={form.username} onChange={set("username")} autoComplete="off" maxLength={200} />
        </Field>
        <Field label="Senha" hint={data.has_password ? "deixe vazio para manter a atual" : undefined}>
          <input
            className={inputClass}
            type="password"
            value={form.password}
            onChange={set("password")}
            autoComplete="new-password"
            placeholder={data.has_password ? "••••••••" : ""}
            maxLength={200}
          />
        </Field>
      </div>
      {error && (
        <p role="alert" className="rounded-md bg-red-50 px-3 py-2 text-sm text-red-700">
          {error}
        </p>
      )}
      <Button type="submit" disabled={save.isPending}>
        {save.isPending ? "Salvando…" : "Salvar acesso à API"}
      </Button>
    </form>
  );
}
