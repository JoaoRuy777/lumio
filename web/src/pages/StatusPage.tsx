import { useQuery } from "@tanstack/react-query";
import { useEffect, useId, useMemo, useState, type ReactNode } from "react";
import { LogoMark } from "../components/Logo";
import { ThemeToggle } from "../theme";
import { ago, duration, humanMinutes } from "../format";
import { useNow } from "../useNow";
import {
  availability,
  byCity,
  days,
  findPlace,
  mergeEvents,
  placeKey,
  placeName,
  searchAreas,
  type Area,
  type Event,
  type IncidentKind,
  type Maintenance,
  type PublicStatus,
} from "../statusPage";

export type { PublicStatus } from "../statusPage";

class NotFound extends Error {}

const KIND: Record<IncidentKind, { title: string; about: string }> = {
  pon_fiber_cut: {
    title: "Rompimento de fibra",
    about:
      "Um cabo de fibra óptica da rua foi danificado (por obra, acidente ou queda de galho, por exemplo). A equipe vai até o local para emendar o cabo.",
  },
  olt_unreachable: {
    title: "Equipamento da rede fora do ar",
    about: "Parou de responder um equipamento que leva a internet a esta região. A equipe está verificando o equipamento e a energia no local.",
  },
};

const DAY_MS = 86_400_000;
const hour = (iso: string | number) => new Date(iso).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
const shortDate = (t: string | number) => new Date(t).toLocaleDateString("pt-BR", { day: "2-digit", month: "2-digit" });
const midnight = (t: string | number) => new Date(t).setHours(0, 0, 0, 0);
const dayLabel = (iso: string, now: number) => {
  const diff = Math.round((midnight(now) - midnight(iso)) / DAY_MS);
  if (diff === 0) return "Hoje";
  if (diff === 1) return "Ontem";
  const s = new Date(iso).toLocaleDateString("pt-BR", { weekday: "long", day: "2-digit", month: "2-digit" });
  return s.charAt(0).toUpperCase() + s.slice(1);
};
/** "hoje, 14:00", "amanhã, 08:00", "sáb., 20/12, 08:00" */
const when = (iso: string, now: number) => {
  const diff = Math.round((midnight(iso) - midnight(now)) / DAY_MS);
  const day =
    diff === 0
      ? "hoje"
      : diff === 1
        ? "amanhã"
        : new Date(iso).toLocaleDateString("pt-BR", { weekday: "short", day: "2-digit", month: "2-digit" });
  return `${day}, ${hour(iso)}`;
};
const pct = (x: number) => `${(Math.floor(x * 1000) / 10).toLocaleString("pt-BR", { minimumFractionDigits: 1 })} %`;
const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;
const STORE = (slug: string) => `lumio.status.${slug}.place`;

async function load(slug: string): Promise<PublicStatus> {
  // fetch direto, sem o token de quem estiver logado: a página é pública
  const res = await fetch(`/api/public/status/${encodeURIComponent(slug)}`);
  if (res.status === 404) throw new NotFound();
  if (!res.ok) throw new Error(`erro ${res.status}`);
  return res.json();
}

/** O bairro escolhido fica no aparelho: na próxima visita a resposta já vem no topo. */
function useSavedPlace(slug: string) {
  const [key, setKey] = useState<string | null>(() => {
    try {
      return localStorage.getItem(STORE(slug));
    } catch {
      return null;
    }
  });
  const save = (next: string | null) => {
    setKey(next);
    try {
      if (next) localStorage.setItem(STORE(slug), next);
      else localStorage.removeItem(STORE(slug));
    } catch {
      // navegação privada: vale só enquanto a aba estiver aberta
    }
  };
  return [key, save] as const;
}

/** /status/<endereço>: o cliente final vê se há interrupção no bairro dele. */
export function StatusPage({ slug }: { slug: string }) {
  const { data, error, isLoading } = useQuery({
    queryKey: ["public-status", slug],
    queryFn: () => load(slug),
    refetchInterval: 60_000,
    retry: (n, e) => !(e instanceof NotFound) && n < 2,
  });
  const now = useNow(30_000);
  const [savedKey, setSavedKey] = useSavedPlace(slug);

  useEffect(() => {
    document.title = data ? `${data.name} · Status da rede` : "Status da rede";
  }, [data]);

  const view = useMemo(() => {
    if (!data) return null;
    const areas = new Map(data.areas.map((a) => [a.id, a]));
    const open = mergeEvents(data.incidents);
    const past = mergeEvents(data.history).reverse();
    const multiCity = new Set(data.areas.map((a) => a.city ?? "")).size > 1;
    return { areas, open, past, multiCity };
  }, [data]);

  const place = data ? findPlace(data.areas, savedKey) : undefined;

  return (
    <div className="min-h-screen bg-slate-50">
      <main className="mx-auto max-w-2xl px-4 py-8 sm:py-12">
        <header className="mb-8 flex items-start justify-between gap-4">
          <div>
            <p className="text-sm font-medium text-slate-500">Status da rede</p>
            <h1 className="text-2xl font-bold tracking-tight sm:text-3xl">
              {data?.name ?? (isLoading ? "Carregando…" : "Status da rede")}
            </h1>
          </div>
          <ThemeToggle />
        </header>

        {isLoading && (
          <div className="space-y-3" aria-hidden>
            <div className="h-24 animate-pulse rounded-2xl bg-slate-200/70" />
            <div className="h-40 animate-pulse rounded-2xl bg-slate-200/50" />
          </div>
        )}
        {error instanceof NotFound && (
          <Panel>
            <p className="font-semibold">Página não encontrada</p>
            <p className="mt-1 text-sm text-slate-600">Confira o endereço com o seu provedor de internet.</p>
          </Panel>
        )}
        {error && !(error instanceof NotFound) && !data && (
          <Panel>
            <p className="font-semibold">Não foi possível carregar agora</p>
            <p className="mt-1 text-sm text-slate-600">Tentaremos de novo em instantes.</p>
          </Panel>
        )}

        {data && view && (
          <div className="space-y-10">
            <div className="space-y-4">
              {place ? (
                <>
                  <PlaceVerdict place={place} data={data} open={view.open} past={view.past} now={now} onChange={() => setSavedKey(null)} />
                  <NetworkLine open={view.open} areas={view.areas} />
                </>
              ) : (
                <>
                  <Summary open={view.open} maintenance={data.maintenance} areas={view.areas} />
                  <PlaceFinder areas={data.areas} multiCity={view.multiCity} onPick={(a) => setSavedKey(placeKey(a))} />
                </>
              )}
            </div>

            {view.open.length > 0 && (
              <Section title="Interrupções agora" count={view.open.length}>
                {view.open.map((e, i) => (
                  <OpenEvent
                    key={e.since + e.kind}
                    event={e}
                    areas={view.areas}
                    highlight={place}
                    now={now}
                    explain={view.open.findIndex((o) => o.kind === e.kind) === i}
                  />
                ))}
              </Section>
            )}

            {data.maintenance.length > 0 && (
              <Section title="Manutenções programadas" count={data.maintenance.length}>
                {data.maintenance.map((m) => (
                  <MaintenanceCard key={m.starts_at + m.places.join()} m={m} areas={view.areas} highlight={place} now={now} />
                ))}
              </Section>
            )}

            <History past={view.past} areas={view.areas} place={place} monitoredSince={data.monitored_since} now={now} />

            <footer className="space-y-2 border-t border-slate-200 pt-6 text-xs text-slate-500">
              <p>
                Atualizado às {hour(data.updated_at)}. A página se atualiza sozinha a cada minuto.
                {error && " Sem conexão com o servidor agora: mostrando a última informação."}
              </p>
              <p>
                Aqui aparecem rompimentos de fibra e equipamentos da rede fora do ar que afetam um bairro inteiro e duram 5 minutos ou mais.
                Problemas só na sua casa não aparecem: para esses, fale com o suporte.
              </p>
              <p className="inline-flex items-center gap-1.5 pt-2">
                <LogoMark size={16} /> Monitorado por Lumio
              </p>
            </footer>
          </div>
        )}
      </main>
    </div>
  );
}

/* ---------- topo: a rede toda ou o bairro escolhido ---------- */

function Summary({ open, maintenance, areas }: { open: Event[]; maintenance: Maintenance[]; areas: Map<number, Area> }) {
  if (open.length) {
    const ids = [...new Set(open.flatMap((e) => e.places))];
    const groups = byCity(ids, areas);
    const cities = groups.filter((g) => g.city).length;
    return (
      <Panel tone="bad" big>
        <Headline tone="bad">
          {ids.length ? `Interrupção em ${plural(ids.length, "bairro", "bairros")}` : "Interrupção em parte da rede"}
          {cities > 1 ? ` de ${cities} cidades` : cities === 1 && groups[0].city ? ` de ${groups[0].city}` : ""}
        </Headline>
        <p className="mt-1 text-sm text-slate-700">Já sabemos do problema e a equipe foi avisada. Não é preciso ligar para o suporte.</p>
        {cities > 1 && (
          <p className="mt-3 flex flex-wrap gap-1.5">
            {groups.map((g) => (
              <span key={g.city ?? ""} className="rounded-full bg-red-100 px-2.5 py-0.5 text-xs font-medium text-red-800">
                {g.city ?? "Outros"} · {plural(g.districts.length, "bairro", "bairros")}
              </span>
            ))}
          </p>
        )}
      </Panel>
    );
  }
  if (maintenance.some((m) => m.in_progress))
    return (
      <Panel tone="info" big>
        <Headline tone="info">Manutenção programada em andamento</Headline>
        <p className="mt-1 text-sm text-slate-700">Fora dos bairros da manutenção, a rede funciona normalmente.</p>
      </Panel>
    );
  return (
    <Panel tone="ok" big>
      <Headline tone="ok">Tudo funcionando normalmente</Headline>
      <p className="mt-1 text-sm text-slate-700">Nenhuma interrupção conhecida na rede agora.</p>
    </Panel>
  );
}

/** Uma linha sobre a rede toda, quando o topo já é o bairro da pessoa. */
function NetworkLine({ open, areas }: { open: Event[]; areas: Map<number, Area> }) {
  const ids = new Set(open.flatMap((e) => e.places));
  const cities = new Set([...ids].map((id) => areas.get(id)?.city).filter(Boolean));
  return (
    <p className="flex items-center gap-2 px-1 text-sm text-slate-600">
      <Dot tone={open.length ? "bad" : "ok"} still />
      {open.length
        ? `Na rede toda: interrupção em ${plural(ids.size, "bairro", "bairros")}${cities.size > 1 ? ` de ${cities.size} cidades` : ""}. Detalhes abaixo.`
        : "Na rede toda: tudo funcionando normalmente."}
    </p>
  );
}

function PlaceFinder({ areas, multiCity, onPick }: { areas: Area[]; multiCity: boolean; onPick: (a: Area) => void }) {
  const [q, setQ] = useState("");
  const [active, setActive] = useState(0);
  const id = useId();
  // num provedor de várias cidades, "Centro" sem cidade não ajuda ninguém a se achar
  const searchable = useMemo(() => (multiCity ? areas.filter((a) => a.city) : areas), [areas, multiCity]);
  const results = useMemo(() => searchAreas(searchable, q), [searchable, q]);
  const showList = q.trim().length > 0;
  const pick = (a: Area) => {
    onPick(a);
    setQ("");
  };
  if (!areas.length) return null;

  return (
    <Panel>
      <label htmlFor={`${id}-q`} className="font-semibold">
        Como está a internet no seu bairro?
      </label>
      <p className="mt-0.5 text-sm text-slate-600">
        Procure pelo nome {multiCity ? "do bairro ou da cidade" : "do bairro"}. A escolha fica guardada neste aparelho para a próxima visita.
      </p>
      <div className="mt-3">
        <input
          id={`${id}-q`}
          type="search"
          role="combobox"
          aria-expanded={showList}
          aria-controls={`${id}-list`}
          aria-autocomplete="list"
          aria-activedescendant={showList && results[active] ? `${id}-o${active}` : undefined}
          autoComplete="off"
          placeholder={multiCity ? "Ex.: Centro, Marília" : "Ex.: Centro"}
          value={q}
          onChange={(e) => {
            setQ(e.target.value);
            setActive(0);
          }}
          onKeyDown={(e) => {
            if (e.key === "ArrowDown") setActive((i) => Math.min(i + 1, results.length - 1));
            else if (e.key === "ArrowUp") setActive((i) => Math.max(i - 1, 0));
            else if (e.key === "Enter" && results[active]) pick(results[active]);
            else return;
            e.preventDefault();
          }}
          className="w-full rounded-lg border border-slate-300 bg-surface px-3 py-2.5 text-base placeholder:text-slate-400 focus:border-brand-500 focus:ring-2 focus:ring-brand-500/30 focus:outline-none"
        />
        {showList && (
          <ul
            id={`${id}-list`}
            role="listbox"
            aria-label="Bairros encontrados"
            className="mt-2 max-h-72 overflow-auto rounded-lg border border-slate-200 bg-surface py-1"
          >
            {results.length === 0 && (
              <li className="px-3 py-2 text-sm text-slate-500">
                Nenhum bairro com esse nome. Tente só uma parte do nome, sem "Jardim" ou "Residencial".
              </li>
            )}
            {results.map((a, i) => (
              <li
                key={a.id}
                id={`${id}-o${i}`}
                role="option"
                aria-selected={i === active}
                onMouseEnter={() => setActive(i)}
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => pick(a)}
                className={`flex cursor-pointer items-baseline justify-between gap-3 px-3 py-2 text-sm ${i === active ? "bg-slate-100" : ""}`}
              >
                <span className="font-medium">{a.district}</span>
                {a.city && <span className="shrink-0 text-xs text-slate-500">{a.city}</span>}
              </li>
            ))}
          </ul>
        )}
      </div>
    </Panel>
  );
}

function PlaceVerdict({
  place,
  data,
  open,
  past,
  now,
  onChange,
}: {
  place: Area;
  data: PublicStatus;
  open: Event[];
  past: Event[];
  now: number;
  onChange: () => void;
}) {
  const hit = open.filter((e) => e.places.includes(place.id));
  const maint = data.maintenance.filter((m) => m.places.includes(place.id));
  const working = maint.find((m) => m.in_progress);
  const next = maint.find((m) => !m.in_progress);
  const mine = [...hit, ...past.filter((e) => e.places.includes(place.id))];
  const tone = hit.length ? "bad" : working ? "info" : "ok";

  return (
    <Panel tone={tone} big>
      <div className="flex items-start justify-between gap-3">
        <p className="text-xs font-semibold tracking-wider text-slate-500 uppercase">Seu bairro · {placeName(place)}</p>
        <button type="button" onClick={onChange} className="shrink-0 text-xs font-medium text-brand-700 underline-offset-2 hover:underline">
          Trocar bairro
        </button>
      </div>
      {hit.length > 0 ? (
        <>
          <Headline tone="bad" className="mt-2">
            {KIND[hit[0].kind].title} no seu bairro
          </Headline>
          <p className="mt-1 text-sm text-slate-700">
            Sem internet desde {hour(hit[0].since)} ({ago(hit[0].since, now)}).{" "}
            {hit[0].ack_at ? `A equipe está no reparo desde ${hour(hit[0].ack_at)}.` : "A equipe técnica já foi avisada."} Não é preciso
            ligar para o suporte: esta página muda assim que o serviço voltar.
          </p>
        </>
      ) : working ? (
        <>
          <Headline tone="info" className="mt-2">
            Manutenção programada no seu bairro
          </Headline>
          <p className="mt-1 text-sm text-slate-700">Até {when(working.ends_at, now)}. A conexão pode oscilar ou cair durante esse período.</p>
        </>
      ) : (
        <>
          <Headline tone="ok" className="mt-2">
            Nenhum problema conhecido no seu bairro
          </Headline>
          <p className="mt-1 text-sm text-slate-700">
            Se a sua internet não está funcionando, tire o roteador e o aparelho da fibra da tomada, espere 30 segundos e ligue de novo. Se
            depois de 5 minutos não voltar, fale com o suporte: o problema pode ser só na sua casa.
          </p>
        </>
      )}
      {next && !working && (
        <p className="mt-3 rounded-lg bg-sky-100 px-3 py-2 text-sm text-sky-900">
          Manutenção programada de {when(next.starts_at, now)} até {when(next.ends_at, now)}: a conexão pode cair nesse período.
        </p>
      )}
      <DayStrip events={mine} monitoredSince={data.monitored_since} now={now} />
    </Panel>
  );
}

/* ---------- 30 dias do bairro ---------- */

function DayStrip({ events, monitoredSince, now }: { events: Event[]; monitoredSince: string | null; now: number }) {
  const list = days(events, monitoredSince, now);
  const up = availability(events, monitoredSince, now);
  const firstDay = list.find((d) => d.minutes !== null);
  const partial = list[0].minutes === null;
  return (
    <div className="mt-5 border-t border-slate-900/10 pt-4">
      <div className="flex flex-wrap items-baseline justify-between gap-x-3 text-xs">
        <span className="font-medium text-slate-600">Últimos 30 dias</span>
        {up !== null && (
          <span className="text-slate-600">
            <strong className="font-semibold text-slate-800">{pct(up)}</strong> do tempo com internet
            {partial && firstDay && ` desde ${shortDate(firstDay.start)}`}
          </span>
        )}
      </div>
      <ol className="mt-2 flex h-8 items-stretch gap-[2px]" aria-label="Interrupções por dia nos últimos 30 dias">
        {list.map((d) => {
          const text =
            d.minutes === null
              ? `${shortDate(d.start)}: ainda sem monitoramento`
              : d.minutes < 1
                ? `${shortDate(d.start)}: sem interrupção`
                : `${shortDate(d.start)}: ${humanMinutes(d.minutes)} sem internet`;
          const color =
            d.minutes === null ? "bg-slate-200" : d.minutes < 1 ? "bg-emerald-500" : d.minutes < 60 ? "bg-amber-400" : "bg-red-500";
          return <li key={d.start} title={text} aria-label={text} className={`flex-1 rounded-[3px] ${color}`} />;
        })}
      </ol>
      <div className="mt-1.5 flex justify-between gap-2 text-[11px] text-slate-500">
        <span>há 30 dias</span>
        <span className="hidden items-center gap-3 sm:flex">
          <Legend color="bg-emerald-500">sem queda</Legend>
          <Legend color="bg-amber-400">menos de 1 h</Legend>
          <Legend color="bg-red-500">1 h ou mais</Legend>
          <Legend color="bg-slate-200">sem dados</Legend>
        </span>
        <span>hoje</span>
      </div>
    </div>
  );
}

function Legend({ color, children }: { color: string; children: ReactNode }) {
  return (
    <span className="inline-flex items-center gap-1">
      <span className={`size-2 rounded-[2px] ${color}`} />
      {children}
    </span>
  );
}

/* ---------- interrupções e manutenções ---------- */

function OpenEvent({
  event,
  areas,
  highlight,
  now,
  explain,
}: {
  event: Event;
  areas: Map<number, Area>;
  highlight?: Area;
  now: number;
  explain: boolean;
}) {
  const k = KIND[event.kind];
  return (
    <Panel tone="bad">
      <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
        <p className="font-semibold text-red-800">{k.title}</p>
        <p className="text-sm text-slate-600">há {duration(event.since, null, now)}</p>
      </div>
      {explain && <p className="mt-1 text-sm text-slate-700">{k.about}</p>}
      <Steps
        steps={[
          { done: true, label: "Problema detectado", at: hour(event.since) },
          event.ack_at
            ? { done: true, label: "Equipe no reparo", at: hour(event.ack_at) }
            : { done: true, label: "Equipe técnica avisada", at: hour(event.since) },
          { done: false, label: "Serviço normalizado", at: "ainda sem previsão" },
        ]}
      />
      <Places ids={event.places} areas={areas} highlight={highlight} label="Bairros afetados" />
    </Panel>
  );
}

function MaintenanceCard({ m, areas, highlight, now }: { m: Maintenance; areas: Map<number, Area>; highlight?: Area; now: number }) {
  return (
    <Panel tone="info">
      <div className="flex flex-wrap items-center gap-2">
        <p className="font-semibold text-sky-900">
          {when(m.starts_at, now)} até {when(m.ends_at, now)}
        </p>
        {m.in_progress && <span className="rounded-full bg-sky-200 px-2 py-0.5 text-xs font-medium text-sky-800">Em andamento</span>}
      </div>
      <p className="mt-1 text-sm text-slate-700">
        Serviço programado na rede, de {duration(m.starts_at, m.ends_at)}. A conexão pode oscilar ou cair durante esse período.
      </p>
      <Places ids={m.places} areas={areas} highlight={highlight} label="Bairros" />
    </Panel>
  );
}

function Steps({ steps }: { steps: { done: boolean; label: string; at: string }[] }) {
  return (
    <ol className="mt-4 grid grid-cols-3 gap-2 sm:gap-3">
      {steps.map((s) => (
        <li key={s.label} className="flex flex-col gap-1.5">
          <span aria-hidden className={`h-1.5 w-full rounded-full ${s.done ? "bg-red-500" : "bg-slate-300"}`} />
          <span className="text-xs leading-snug sm:text-sm">
            <span className={s.done ? "font-medium" : "text-slate-600"}>{s.label}</span>
            <span className="block text-xs text-slate-500">{s.at}</span>
          </span>
        </li>
      ))}
    </ol>
  );
}

const SHOWN = 8;

/** Bairros por cidade; listas longas começam fechadas e o bairro da pessoa vem marcado. */
function Places({ ids, areas, highlight, label }: { ids: number[]; areas: Map<number, Area>; highlight?: Area; label: string }) {
  const [all, setAll] = useState(false);
  const groups = byCity(ids, areas);
  if (!groups.length) return <p className="mt-3 text-sm text-slate-600">{label}: algumas regiões.</p>;
  const hasMine = highlight !== undefined && ids.includes(highlight.id);
  let left = all ? Infinity : SHOWN;
  return (
    <div className="mt-4 border-t border-slate-900/10 pt-3 text-sm">
      <p className="text-xs font-medium text-slate-500">
        {label} ({ids.length}){hasMine && <span className="ml-2 font-semibold text-red-800">inclui o seu</span>}
      </p>
      <dl className="mt-1.5 space-y-1">
        {groups.map((g) => {
          if (left <= 0) return null;
          const show = g.districts.slice(0, left);
          left -= show.length;
          return (
            <div key={g.city ?? ""} className="flex flex-col sm:flex-row sm:gap-3">
              {(g.city || groups.length > 1) && <dt className="shrink-0 font-semibold sm:w-36">{g.city ?? "Cidade não informada"}</dt>}
              <dd className="text-slate-700">
                {show.map((d, i) => (
                  <span key={d}>
                    {hasMine && g.city === highlight.city && d === highlight.district ? (
                      <mark className="rounded bg-amber-200 px-1 font-semibold text-slate-900">{d}</mark>
                    ) : (
                      d
                    )}
                    {i < show.length - 1 ? ", " : ""}
                  </span>
                ))}
                {show.length < g.districts.length && "…"}
              </dd>
            </div>
          );
        })}
      </dl>
      {ids.length > SHOWN && (
        <button type="button" onClick={() => setAll(!all)} className="mt-2 text-xs font-medium text-brand-700 underline-offset-2 hover:underline">
          {all ? "Mostrar menos" : `Ver todos os ${ids.length} bairros`}
        </button>
      )}
    </div>
  );
}

/* ---------- histórico ---------- */

function History({
  past,
  areas,
  place,
  monitoredSince,
  now,
}: {
  past: Event[];
  areas: Map<number, Area>;
  place?: Area;
  monitoredSince: string | null;
  now: number;
}) {
  const [more, setMore] = useState(false);
  // sem bairro escolhido: 7 dias da rede toda; com bairro: os 30 dias dele
  const windowDays = place ? 30 : 7;
  const from = now - windowDays * DAY_MS;
  const list = past.filter((e) => Date.parse(e.since) >= from && (!place || e.places.includes(place.id)));
  const since =
    monitoredSince && Date.parse(monitoredSince) > from ? `desde ${shortDate(monitoredSince)}` : `nos últimos ${windowDays} dias`;
  const shown = more ? list : list.slice(0, 10);

  const byDay: { day: string; items: Event[] }[] = [];
  for (const e of shown) {
    const day = dayLabel(e.since, now);
    if (byDay.at(-1)?.day !== day) byDay.push({ day, items: [] });
    byDay.at(-1)!.items.push(e);
  }

  return (
    <Section title={place ? "Histórico do seu bairro" : "Histórico da rede"} hint={since}>
      {list.length === 0 ? (
        <p className="text-sm text-slate-600">
          Nenhuma interrupção {place ? "no seu bairro " : ""}
          {since}.
        </p>
      ) : (
        <div className="space-y-5">
          {byDay.map((g) => (
            <div key={g.day}>
              <h3 className="mb-2 text-xs font-medium text-slate-500">{g.day}</h3>
              <ul className="divide-y divide-slate-200 rounded-xl border border-slate-200 bg-surface">
                {g.items.map((e) => (
                  <li key={e.since + e.kind} className="flex gap-3 px-4 py-3 text-sm">
                    <Dot tone="muted" className="mt-1.5" />
                    <div className="min-w-0">
                      <p className="font-medium">
                        {KIND[e.kind].title}
                        <span className="font-normal text-slate-500">
                          {" "}
                          · {hour(e.since)} às {hour(e.until!)}, {duration(e.since, e.until)}
                        </span>
                      </p>
                      {!place && <PlacesInline ids={e.places} areas={areas} />}
                    </div>
                  </li>
                ))}
              </ul>
            </div>
          ))}
          {list.length > 10 && (
            <button type="button" onClick={() => setMore(!more)} className="text-sm font-medium text-brand-700 underline-offset-2 hover:underline">
              {more ? "Mostrar menos" : `Ver as ${list.length} interrupções`}
            </button>
          )}
        </div>
      )}
    </Section>
  );
}

/** "Marília: Centro, Palmital e mais 3 · Garça: Centro" */
function PlacesInline({ ids, areas }: { ids: number[]; areas: Map<number, Area> }) {
  const groups = byCity(ids, areas);
  if (!groups.length) return <p className="text-slate-600">Algumas regiões</p>;
  const extra = groups.length - 3;
  return (
    <p className="text-slate-600">
      {groups
        .slice(0, extra > 0 ? 2 : 3)
        .map((g) => {
          const names =
            g.districts.length > 3 ? `${g.districts.slice(0, 2).join(", ")} e mais ${g.districts.length - 2}` : g.districts.join(", ");
          return g.city ? `${g.city}: ${names}` : names;
        })
        .join(" · ")}
      {extra > 0 && ` · e mais ${extra + 1} cidades (${plural(ids.length, "bairro", "bairros")} ao todo)`}
    </p>
  );
}

/* ---------- peças ---------- */

function Section({ title, hint, count, children }: { title: string; hint?: string; count?: number; children: ReactNode }) {
  return (
    <section className="space-y-3">
      <h2 className="flex flex-wrap items-baseline gap-x-2 text-sm font-semibold tracking-wider text-slate-500 uppercase">
        {title}
        {count !== undefined && count > 1 && <span className="font-medium">({count})</span>}
        {hint && <span className="text-xs font-normal tracking-normal normal-case">{hint}</span>}
      </h2>
      {children}
    </section>
  );
}

type Tone = "neutral" | "ok" | "bad" | "info";
const TONE: Record<Tone, string> = {
  neutral: "border-slate-200 bg-surface",
  ok: "border-emerald-200 bg-emerald-50",
  bad: "border-red-200 bg-red-50",
  info: "border-sky-200 bg-sky-50",
};
const HEAD: Record<Exclude<Tone, "neutral">, string> = { ok: "text-emerald-800", bad: "text-red-800", info: "text-sky-900" };
const DOT = { ok: "bg-emerald-500", bad: "bg-red-500", info: "bg-sky-500", muted: "bg-slate-300" };

function Dot({ tone, still = false, className = "" }: { tone: keyof typeof DOT; still?: boolean; className?: string }) {
  return (
    <span aria-hidden className={`relative inline-flex size-2.5 shrink-0 ${className}`}>
      {tone === "bad" && !still && <span className="absolute inset-0 animate-ping rounded-full bg-red-500 opacity-60 motion-reduce:hidden" />}
      <span className={`relative size-2.5 rounded-full ${DOT[tone]}`} />
    </span>
  );
}

function Headline({ tone, className = "", children }: { tone: Exclude<Tone, "neutral">; className?: string; children: ReactNode }) {
  return (
    <p className={`flex items-center gap-2.5 text-lg font-semibold ${HEAD[tone]} ${className}`}>
      <Dot tone={tone} />
      <span>{children}</span>
    </p>
  );
}

function Panel({ tone = "neutral", big = false, children }: { tone?: Tone; big?: boolean; children: ReactNode }) {
  return (
    <div role={big ? "status" : undefined} className={`rounded-2xl border ${big ? "p-5 sm:p-6" : "p-4 sm:p-5"} ${TONE[tone]}`}>
      {children}
    </div>
  );
}
