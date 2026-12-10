import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { api, ApiError, type Me, type TelegramLink } from "../api";
import { Button, buttonClass, Card } from "./ui";

/** Minha conta → Telegram: vincula o Telegram da pessoa para assumir alarmes pelo botão das mensagens. */
export function TelegramAccount({ me }: { me: Me }) {
  const qc = useQueryClient();
  const [link, setLink] = useState<TelegramLink | null>(null);
  // esperando a pessoa mandar o código ao bot: confere a cada 3 s
  const { data } = useQuery({
    queryKey: ["me"],
    queryFn: () => api<Me>("/auth/me"),
    initialData: me,
    refetchInterval: link ? 3_000 : false,
  });
  const current = data ?? me;
  const linked = current.telegram_name;

  const start = useMutation({
    mutationFn: () => api<TelegramLink>("/auth/telegram-link", { method: "POST" }),
    onSuccess: setLink,
  });
  const unlink = useMutation({
    mutationFn: () => api<void>("/auth/telegram-link", { method: "DELETE" }),
    onSuccess: () => {
      setLink(null);
      qc.invalidateQueries({ queryKey: ["me"] });
    },
  });

  return (
    <Card title="Telegram">
      <div className="space-y-3 p-4 text-sm">
        <p className="text-slate-600">
          Com o Telegram vinculado, você assume um alarme direto pelo botão <b>Assumir</b> da mensagem no grupo do NOC.
        </p>
        {linked ? (
          <div className="flex flex-wrap items-center gap-3">
            <p role="status" className="text-emerald-700">
              Vinculado como <b>{linked}</b>.
            </p>
            <Button variant="secondary" onClick={() => unlink.mutate()} disabled={unlink.isPending}>
              Desvincular
            </Button>
          </div>
        ) : !current.telegram_bot ? (
          <p className="text-slate-500">
            O provedor ainda não tem um bot do Telegram.{" "}
            {me.role === "admin" ? (
              <>
                Crie um canal do Telegram em{" "}
                <Link className="font-medium text-brand-700 hover:underline" to="/notifications">
                  Notificações
                </Link>
                .
              </>
            ) : (
              "Peça ao administrador para criar um canal do Telegram em Notificações."
            )}
          </p>
        ) : link ? (
          <div className="space-y-2 rounded-md bg-sky-50 px-3 py-3 text-sky-800">
            <p>Abra o bot e toque em <b>Começar</b> (Start). Esta tela atualiza sozinha.</p>
            <a className={buttonClass("primary")} href={link.url} target="_blank" rel="noreferrer">
              Abrir @{link.bot} no Telegram
            </a>
            <p className="text-xs">
              Ou mande ao @{link.bot}: <code className="select-all">/start {link.code}</code> · o código vale 15 minutos.
            </p>
          </div>
        ) : (
          <Button onClick={() => start.mutate()} disabled={start.isPending}>
            Vincular Telegram
          </Button>
        )}
        {(start.error || unlink.error) && (
          <p role="alert" className="rounded-md bg-red-50 px-3 py-2 text-red-700">
            {(start.error ?? unlink.error) instanceof ApiError
              ? (start.error ?? unlink.error)!.message
              : "não foi possível falar com a Lumio"}
          </p>
        )}
      </div>
    </Card>
  );
}
