import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type FormEvent } from "react";
import { api, ApiError } from "../api";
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
    </Card>
  );
}
