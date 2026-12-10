import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { api, type MessagePreview as Preview } from "../api";

/** Como a mensagem chega no WhatsApp do cliente (com os campos trocados por um exemplo). */
export function MessagePreview({ body, startsAt, endsAt }: { body: string; startsAt?: string; endsAt?: string }) {
  const [debounced, setDebounced] = useState(body);
  useEffect(() => {
    const t = setTimeout(() => setDebounced(body), 300);
    return () => clearTimeout(t);
  }, [body]);
  const preview = useQuery({
    queryKey: ["message-preview", debounced, startsAt, endsAt],
    queryFn: () =>
      api<Preview>("/message-templates/preview", {
        method: "POST",
        body: { body: debounced, starts_at: startsAt ?? null, ends_at: endsAt ?? null },
      }),
    enabled: debounced.trim().length > 0,
    placeholderData: (prev) => prev,
  });
  const p = preview.data;
  return (
    <div className="rounded-lg bg-[#e5ddd5] p-3" aria-label="Prévia da mensagem">
      <div className="max-w-md rounded-lg rounded-tl-none bg-[#ffffff] px-3 py-2 text-sm text-[#1f2937] shadow-xs">
        <p className="text-xs font-semibold text-[#047857]">Aviso da sua operadora de internet:</p>
        <p className="mt-0.5 whitespace-pre-wrap">{p?.text ?? "…"}</p>
      </div>
      {p && (
        <p className={`mt-1.5 text-xs ${p.errors.length ? "text-[#b91c1c]" : "text-[#4b5563]"}`}>
          {p.errors.length ? p.errors.join("; ") : `${p.length} caracteres · exemplo com a cliente Maria, bairro Centro`}
        </p>
      )}
    </div>
  );
}

/** Botões que inserem {campo} no texto. */
export function PlaceholderChips({ placeholders, onInsert }: { placeholders: Record<string, string>; onInsert: (tag: string) => void }) {
  return (
    <div className="flex flex-wrap gap-1.5" aria-label="Campos do texto">
      {Object.entries(placeholders).map(([key, help]) => (
        <button
          key={key}
          type="button"
          title={help}
          onClick={() => onInsert(`{${key}}`)}
          className="rounded-full border border-slate-300 bg-slate-50 px-2 py-0.5 font-mono text-xs text-slate-700 hover:bg-slate-100"
        >
          {`{${key}}`}
        </button>
      ))}
    </div>
  );
}
