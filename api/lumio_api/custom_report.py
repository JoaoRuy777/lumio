"""Relatório personalizado: o usuário escolhe o que listar, as colunas, as OLTs e os filtros.

Quatro bases: ONUs e clientes, alarmes, PONs e OLTs. Cada coluna e cada filtro é
definido aqui, com o SQL dele; da tela só chegam as chaves (que são validadas), então
nenhum texto do usuário vira SQL: valores de filtro vão sempre como parâmetro.

Colunas "do período" (quedas, tempo fora, rompimentos) contam os alarmes que se
sobrepõem ao período escolhido, com o mesmo critério de queda da Gestão: sem reinício
pedido na Lumio, manutenção programada nem ONU que já estava offline no começo do
monitoramento.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Literal
from uuid import UUID

import asyncpg

from . import trend
from .reports import BRT, CAUSE_LABEL, KIND_LABEL, SEVERITY_LABEL, Period, _csv, _num
from .xlsx import Col, Kind, Sheet, workbook

PREVIEW_ROWS = 100
MAX_EXPORT_ROWS = 150_000

RX_LOW, RX_WARN = trend.RX_LIMIT_DBM, trend.RX_WARN_DBM
STATUS_LABEL = {"active": "Ativo", "acknowledged": "Reconhecido", "cleared": "Encerrado"}
SOURCE_LABEL = {"trap": "Trap", "poll": "Leitura"}

OUTAGE = ("a.kind = 'onu_offline' AND NOT a.baseline AND a.command_id IS NULL AND a.maintenance_id IS NULL")
IN_P = "a.created_at < {to} AND (a.cleared_at IS NULL OR a.cleared_at > {from})"
OVERLAP = "greatest(0, extract(epoch FROM least(coalesce(a.cleared_at, now()), {to}) - greatest(a.created_at, {from})))"


def _case(expr: str, labels: dict[str, str]) -> str:
    """CASE com os rótulos em português (constantes daqui, não do usuário)."""
    whens = " ".join(f"WHEN '{k}' THEN '{v.replace(chr(39), chr(39) * 2)}'" for k, v in labels.items())
    return f"CASE {expr} {whens} ELSE {expr} END"


def _band(rx: str, online: str) -> str:
    return (f"CASE WHEN {online} IS NOT TRUE OR {rx} IS NULL THEN NULL WHEN {rx} < {RX_LOW} THEN 'Sinal baixo' "
            f"WHEN {rx} < {RX_WARN} THEN 'Atenção' ELSE 'Bom' END")


@dataclass(frozen=True)
class Column:
    key: str
    label: str
    sql: str
    kind: Kind = "text"
    default: bool = False
    joins: tuple[str, ...] = ()          # junções extras que a coluna precisa (ver Dataset.joins)
    period: bool = False                 # depende do período escolhido
    group: str = "Geral"                 # agrupa as colunas na tela


@dataclass(frozen=True)
class Dataset:
    key: str
    label: str
    description: str
    base: str                            # FROM ... (junções fixas)
    where: str                           # condição fixa (pode usar {from} e {to})
    olt_col: str                         # coluna da OLT, para o filtro de OLTs
    columns: tuple[Column, ...]
    default_sort: str
    filters: tuple[str, ...]
    uses_period: bool = False            # a própria lista é do período (alarmes)
    joins: dict[str, str] = field(default_factory=dict)


# ------------------------------------------------------------------ ONUs e clientes

ONU_JOINS = {
    "outages": f"""LEFT JOIN (SELECT a.onu_id, count(*) AS n, sum({OVERLAP}) AS down_s FROM alarms a
                   WHERE {OUTAGE} AND {IN_P} GROUP BY a.onu_id) q ON q.onu_id = n.id""",
    "open_alarms": """LEFT JOIN (SELECT a.onu_id, string_agg(DISTINCT a.kind, ',') AS kinds FROM alarms a
                      WHERE a.status <> 'cleared' AND a.onu_id IS NOT NULL GROUP BY a.onu_id) oa ON oa.onu_id = n.id""",
}
ONUS = Dataset(
    key="onus", label="ONUs e clientes",
    description="Uma linha por ONU, com o cliente ligado a ela (pelo serial), o sinal e a CTO.",
    base="""FROM onus n JOIN olts o ON o.id = n.olt_id JOIN pon_ports p ON p.id = n.pon_id
            LEFT JOIN customers c ON c.tenant_id = n.tenant_id AND c.onu_serial = n.serial
            LEFT JOIN ctos t ON t.id = c.cto_id""",
    where="true", olt_col="n.olt_id", default_sort="olt",
    filters=("olts", "status", "signal", "customer", "city", "q"),
    joins=ONU_JOINS,
    columns=(
        Column("olt", "OLT", "o.name", default=True, group="Rede"),
        Column("pon", "PON", "p.name", default=True, group="Rede"),
        Column("onu", "ONU", "n.onu_index", "int", default=True, group="Rede"),
        Column("serial", "Serial", "n.serial", default=True, group="Rede"),
        Column("status", "Situação", "CASE WHEN n.online THEN 'Online' WHEN n.online IS FALSE THEN 'Offline' END",
               default=True, group="Rede"),
        Column("rx", "Sinal RX (dBm)", "round(n.rx_dbm::numeric, 2)", "dbm", default=True, group="Sinal"),
        Column("tx", "Sinal TX (dBm)", "round(n.tx_dbm::numeric, 2)", "dbm", group="Sinal"),
        Column("band", "Faixa do sinal", _band("n.rx_dbm", "n.online"), default=True, group="Sinal"),
        Column("margin", "Folga até o limite (dB)",
               f"CASE WHEN n.online THEN round((n.rx_dbm - ({RX_LOW}))::numeric, 2) END", "dbm", group="Sinal"),
        Column("last_change", "Última troca online/offline", "n.last_change_at", "datetime", group="Rede"),
        Column("last_seen", "Visto por último", "n.last_seen_at", "datetime", group="Rede"),
        Column("code", "Contrato", "c.code", group="Cliente"),
        Column("customer", "Cliente", "c.name", default=True, group="Cliente"),
        Column("phone", "Telefone", "c.phone", group="Cliente"),
        Column("address", "Endereço", "c.address", group="Cliente"),
        Column("district", "Bairro", "c.district", group="Cliente"),
        Column("city", "Cidade", "c.city", default=True, group="Cliente"),
        Column("plan", "Plano", "c.plan", group="Cliente"),
        Column("pppoe", "PPPoE", "c.pppoe", group="Cliente"),
        Column("cto", "CTO", "t.name", group="Cliente"),
        Column("cto_port", "Porta da CTO", "c.cto_port", "int", group="Cliente"),
        Column("lat", "Latitude", "c.lat", "dec3", group="Cliente"),
        Column("lon", "Longitude", "c.lon", "dec3", group="Cliente"),
        Column("open_alarms", "Alarmes ativos", "oa.kinds", joins=("open_alarms",), group="Alarmes"),
        Column("outages", "Quedas no período", "coalesce(q.n, 0)", "int", joins=("outages",), period=True,
               group="Alarmes"),
        Column("down_min", "Tempo fora no período (min)", "round((coalesce(q.down_s, 0) / 60)::numeric, 1)", "dec1",
               joins=("outages",), period=True, group="Alarmes"),
        Column("vendor", "Fabricante da OLT", "o.vendor", group="Rede"),
    ),
)

# ------------------------------------------------------------------ alarmes

ALARMS = Dataset(
    key="alarms", label="Alarmes",
    description="Alarmes que começaram no período (os de ONUs dentro de um rompimento contam no rompimento).",
    base="""FROM alarms a JOIN olts o ON o.id = a.olt_id
            LEFT JOIN pon_ports p ON p.id = a.pon_id LEFT JOIN onus n ON n.id = a.onu_id
            LEFT JOIN customers c ON c.tenant_id = a.tenant_id AND c.onu_serial = n.serial""",
    where="a.parent_id IS NULL AND a.event_ts >= {from} AND a.event_ts < {to}",
    olt_col="a.olt_id", default_sort="started", uses_period=True,
    filters=("olts", "kinds", "severities", "state", "city", "q"),
    joins={
        "ack": "LEFT JOIN users uk ON uk.id = a.acknowledged_by",
        "owner": "LEFT JOIN users ua ON ua.id = a.assigned_to",
        "closer": "LEFT JOIN users uc ON uc.id = a.work_closed_by",
    },
    columns=(
        Column("started", "Início", "a.event_ts", "datetime", default=True, group="Alarme"),
        Column("cleared", "Fim", "a.cleared_at", "datetime", default=True, group="Alarme"),
        Column("duration", "Duração (min)",
               "round((extract(epoch FROM a.cleared_at - a.event_ts) / 60)::numeric, 1)", "dec1", default=True,
               group="Alarme"),
        Column("kind", "Alarme", _case("a.kind", KIND_LABEL), default=True, group="Alarme"),
        Column("severity", "Severidade", _case("a.severity", SEVERITY_LABEL), default=True, group="Alarme"),
        Column("state", "Situação", _case("a.status", STATUS_LABEL), default=True, group="Alarme"),
        Column("olt", "OLT", "o.name", default=True, group="Rede"),
        Column("pon", "PON", "p.name", default=True, group="Rede"),
        Column("onu", "ONU", "n.onu_index", "int", default=True, group="Rede"),
        Column("serial", "Serial", "n.serial", default=True, group="Rede"),
        Column("affected", "ONUs afetadas", "(SELECT count(*) FROM alarms x WHERE x.parent_id = a.id)", "int",
               group="Rede"),
        Column("rx", "Sinal no alarme (dBm)", "round((a.details->>'rx_dbm')::numeric, 2)", "dbm", group="Rede"),
        Column("customer", "Cliente", "c.name", group="Cliente"),
        Column("code", "Contrato", "c.code", group="Cliente"),
        Column("district", "Bairro", "c.district", group="Cliente"),
        Column("city", "Cidade", "c.city", group="Cliente"),
        Column("occurrences", "Ocorrências", "a.occurrences", "int", group="Alarme"),
        Column("source", "Origem", _case("a.source", SOURCE_LABEL), group="Alarme"),
        Column("ack_by", "Reconhecido por", "uk.name", joins=("ack",), group="Atendimento"),
        Column("owner", "Com", "ua.name", joins=("owner",), group="Atendimento"),
        Column("assigned_at", "Assumido em", "a.first_assigned_at", "datetime", group="Atendimento"),
        Column("closed_at", "Encerrado em", "a.work_closed_at", "datetime", group="Atendimento"),
        Column("closed_by", "Encerrado por", "uc.name", joins=("closer",), group="Atendimento"),
        Column("tme", "TME (min)",
               "round((extract(epoch FROM a.first_assigned_at - a.created_at) / 60)::numeric, 1)", "dec1",
               group="Atendimento"),
        Column("tma", "TMA (min)",
               "round((extract(epoch FROM a.work_closed_at - a.first_assigned_at) / 60)::numeric, 1)", "dec1",
               group="Atendimento"),
        Column("cause", "Causa", _case("a.resolution_cause", CAUSE_LABEL), group="Atendimento"),
        Column("notes", "O que foi feito", "a.resolution_notes", group="Atendimento"),
    ),
)

# ------------------------------------------------------------------ PONs

PON_STATS = f"""LEFT JOIN (SELECT pon_id, count(*) AS onus, count(*) FILTER (WHERE online) AS online,
                              count(*) FILTER (WHERE online IS FALSE) AS offline,
                              avg(rx_dbm) FILTER (WHERE online) AS rx_avg, min(rx_dbm) FILTER (WHERE online) AS rx_min,
                              count(*) FILTER (WHERE online AND rx_dbm < {RX_LOW}) AS rx_low,
                              count(*) FILTER (WHERE online AND rx_dbm >= {RX_LOW} AND rx_dbm < {RX_WARN}) AS rx_warn
                       FROM onus GROUP BY pon_id) s ON s.pon_id = p.id"""
PONS = Dataset(
    key="pons", label="PONs",
    description="Uma linha por PON: ONUs, sinal e quedas.",
    base=f"FROM pon_ports p JOIN olts o ON o.id = p.olt_id {PON_STATS}",
    where="true", olt_col="p.olt_id", default_sort="olt", filters=("olts",),
    joins={
        "outages": f"""LEFT JOIN (SELECT a.pon_id, count(*) AS n, count(DISTINCT a.onu_id) AS onus,
                                         sum({OVERLAP}) AS down_s
                                  FROM alarms a WHERE {OUTAGE} AND {IN_P} GROUP BY a.pon_id) q ON q.pon_id = p.id""",
        "cuts": f"""LEFT JOIN (SELECT a.pon_id, count(*) AS n FROM alarms a
                               WHERE a.kind = 'pon_fiber_cut' AND NOT a.baseline AND {IN_P}
                               GROUP BY a.pon_id) fc ON fc.pon_id = p.id""",
    },
    columns=(
        Column("olt", "OLT", "o.name", default=True),
        Column("pon", "PON", "p.name", default=True),
        Column("onus", "ONUs", "coalesce(s.onus, 0)", "int", default=True),
        Column("online", "Online", "coalesce(s.online, 0)", "int", default=True),
        Column("offline", "Offline", "coalesce(s.offline, 0)", "int", default=True),
        Column("rx_avg", "Sinal médio (dBm)", "round(s.rx_avg::numeric, 2)", "dbm", default=True, group="Sinal"),
        Column("rx_min", "Pior sinal (dBm)", "round(s.rx_min::numeric, 2)", "dbm", group="Sinal"),
        Column("rx_low", f"Sinal abaixo de {RX_LOW:.0f} dBm", "coalesce(s.rx_low, 0)", "int", default=True,
               group="Sinal"),
        Column("rx_warn", f"Sinal entre {RX_LOW:.0f} e {RX_WARN:.0f} dBm", "coalesce(s.rx_warn, 0)", "int",
               group="Sinal"),
        Column("occupancy", "Ocupação (% de 128)", "round(100.0 * coalesce(s.onus, 0) / 128, 1)", "dec1"),
        Column("outages", "Quedas no período", "coalesce(q.n, 0)", "int", joins=("outages",), period=True,
               group="Período"),
        Column("affected", "ONUs que caíram no período", "coalesce(q.onus, 0)", "int", joins=("outages",),
               period=True, group="Período"),
        Column("down_min", "Tempo de ONUs fora (min)", "round((coalesce(q.down_s, 0) / 60)::numeric, 1)", "dec1",
               joins=("outages",), period=True, group="Período"),
        Column("cuts", "Rompimentos no período", "coalesce(fc.n, 0)", "int", joins=("cuts",), period=True,
               group="Período"),
    ),
)

# ------------------------------------------------------------------ OLTs

OLT_STATS = f"""LEFT JOIN (SELECT olt_id, count(*) AS onus, count(*) FILTER (WHERE online) AS online,
                              count(*) FILTER (WHERE online IS FALSE) AS offline,
                              count(DISTINCT pon_id) AS pons,
                              avg(rx_dbm) FILTER (WHERE online) AS rx_avg,
                              count(*) FILTER (WHERE online AND rx_dbm < {RX_LOW}) AS rx_low,
                              count(*) FILTER (WHERE online AND rx_dbm >= {RX_LOW} AND rx_dbm < {RX_WARN}) AS rx_warn
                       FROM onus GROUP BY olt_id) s ON s.olt_id = o.id"""
OLTS = Dataset(
    key="olts", label="OLTs",
    description="Uma linha por OLT: equipamento, ONUs, sinal e disponibilidade no período.",
    base=f"FROM olts o {OLT_STATS}",
    where="true", olt_col="o.id", default_sort="olt", filters=("olts",),
    joins={
        "outages": f"""LEFT JOIN (SELECT a.olt_id, count(*) AS n, sum({OVERLAP}) AS down_s
                                  FROM alarms a WHERE {OUTAGE} AND {IN_P} GROUP BY a.olt_id) q ON q.olt_id = o.id""",
        "cuts": f"""LEFT JOIN (SELECT a.olt_id, count(*) AS n FROM alarms a
                               WHERE a.kind = 'pon_fiber_cut' AND NOT a.baseline AND {IN_P}
                               GROUP BY a.olt_id) fc ON fc.olt_id = o.id""",
        "unreach": f"""LEFT JOIN (SELECT a.olt_id, sum({OVERLAP}) AS s FROM alarms a
                                  WHERE a.kind = 'olt_unreachable' AND {IN_P} GROUP BY a.olt_id) ur ON ur.olt_id = o.id""",
    },
    columns=(
        Column("olt", "OLT", "o.name", default=True),
        Column("host", "Endereço IP", "o.host", default=True, group="Equipamento"),
        Column("vendor", "Fabricante", "o.vendor", default=True, group="Equipamento"),
        Column("model", "Modelo", "o.model", group="Equipamento"),
        Column("enabled", "Coleta ligada", "o.enabled", "bool", group="Equipamento"),
        Column("reachable", "Respondendo", "o.reachable", "bool", default=True, group="Equipamento"),
        Column("last_poll", "Última leitura", "o.last_poll_at", "datetime", group="Equipamento"),
        Column("pons", "PONs com ONU", "coalesce(s.pons, 0)", "int"),
        Column("onus", "ONUs", "coalesce(s.onus, 0)", "int", default=True),
        Column("online", "Online", "coalesce(s.online, 0)", "int", default=True),
        Column("offline", "Offline", "coalesce(s.offline, 0)", "int", default=True),
        Column("rx_avg", "Sinal médio (dBm)", "round(s.rx_avg::numeric, 2)", "dbm", group="Sinal"),
        Column("rx_low", f"Sinal abaixo de {RX_LOW:.0f} dBm", "coalesce(s.rx_low, 0)", "int", default=True,
               group="Sinal"),
        Column("rx_warn", f"Sinal entre {RX_LOW:.0f} e {RX_WARN:.0f} dBm", "coalesce(s.rx_warn, 0)", "int",
               group="Sinal"),
        Column("availability", "Disponibilidade da rede no período (%)",
               "CASE WHEN coalesce(s.onus, 0) > 0 THEN trunc((100 * (1 - coalesce(q.down_s, 0) / (s.onus * "
               "greatest(1, extract(epoch FROM least({to}, now()) - {from})))))::numeric, 3) END",
               "pct", joins=("outages",), period=True, group="Período"),
        Column("outages", "Quedas de ONU no período", "coalesce(q.n, 0)", "int", joins=("outages",), period=True,
               group="Período"),
        Column("down_min", "Tempo de ONUs fora (min)", "round((coalesce(q.down_s, 0) / 60)::numeric, 1)", "dec1",
               joins=("outages",), period=True, group="Período"),
        Column("cuts", "Rompimentos no período", "coalesce(fc.n, 0)", "int", joins=("cuts",), period=True,
               group="Período"),
        Column("unreachable_min", "OLT sem responder (min)", "round((coalesce(ur.s, 0) / 60)::numeric, 1)", "dec1",
               joins=("unreach",), period=True, group="Período"),
    ),
)

DATASETS: dict[str, Dataset] = {d.key: d for d in (ONUS, ALARMS, PONS, OLTS)}

FILTER_HELP = {
    "olts": "OLTs (nenhuma marcada = todas)",
    "status": "Situação da ONU",
    "signal": "Faixa do sinal",
    "customer": "Cliente ligado à ONU",
    "city": "Cidade do cliente (contém)",
    "q": "Busca (cliente, contrato ou serial)",
    "kinds": "Tipos de alarme",
    "severities": "Severidades",
    "state": "Situação do alarme",
}


def catalog() -> dict:
    return {
        "datasets": [{
            "key": d.key, "label": d.label, "description": d.description, "uses_period": d.uses_period,
            "filters": list(d.filters), "default_sort": d.default_sort,
            "columns": [{"key": c.key, "label": c.label, "kind": c.kind, "default": c.default, "period": c.period,
                         "group": c.group} for c in d.columns],
        } for d in DATASETS.values()],
        "kinds": [{"key": k, "label": v} for k, v in KIND_LABEL.items()],
        "severities": [{"key": k, "label": v} for k, v in SEVERITY_LABEL.items()],
        "rx_low_dbm": RX_LOW, "rx_warn_dbm": RX_WARN,
    }


# ------------------------------------------------------------------ montagem da consulta

class _Params:
    def __init__(self) -> None:
        self.values: list[Any] = []

    def add(self, v: Any) -> str:
        self.values.append(v)
        return f"${len(self.values)}"


@dataclass
class Spec:
    dataset: str
    columns: list[str]
    olt_ids: list[UUID] = field(default_factory=list)
    status: Literal["online", "offline"] | None = None
    signal: Literal["low", "warn", "ok"] | None = None
    customer: Literal["with", "without"] | None = None
    city: str | None = None
    q: str | None = None
    kinds: list[str] = field(default_factory=list)
    severities: list[str] = field(default_factory=list)
    state: Literal["open", "cleared"] | None = None
    sort: str | None = None
    desc: bool = False


class SpecError(ValueError):
    pass


def _like(s: str) -> str:
    return "%" + re.sub(r"([\\%_])", r"\\\1", s.strip()) + "%"


def build(spec: Spec, p: Period, limit: int) -> tuple[str, list[Any], list[Column], Dataset]:
    ds = DATASETS.get(spec.dataset)
    if ds is None:
        raise SpecError("base de dados desconhecida")
    by_key = {c.key: c for c in ds.columns}
    unknown = [k for k in spec.columns if k not in by_key]
    if unknown:
        raise SpecError(f"coluna desconhecida: {', '.join(unknown)}")
    cols = [by_key[k] for k in dict.fromkeys(spec.columns)]
    if not cols:
        raise SpecError("escolha pelo menos uma coluna")
    sort_col = by_key.get(spec.sort or ds.default_sort)
    if sort_col is None:
        raise SpecError("coluna de ordenação desconhecida")

    params = _Params()
    period_ph: dict[str, str] = {}

    def period_sql(sql: str) -> str:
        if "{from}" in sql or "{to}" in sql:
            if not period_ph:
                period_ph["from"], period_ph["to"] = params.add(p.start), params.add(p.end)
            sql = sql.replace("{from}", period_ph["from"]).replace("{to}", period_ph["to"])
        return sql

    joins = list(dict.fromkeys(j for c in [*cols, sort_col] for j in c.joins))
    select = ", ".join(f"{period_sql(c.sql)} AS c{i}" for i, c in enumerate(cols))
    join_sql = " ".join(period_sql(ds.joins[j]) for j in joins)
    where = [period_sql(ds.where)]

    def need(f: str, value: Any) -> bool:
        return f in ds.filters and value not in (None, "", [])

    if need("olts", spec.olt_ids):
        where.append(f"{ds.olt_col} = ANY({params.add(list(spec.olt_ids))}::uuid[])")
    if need("status", spec.status):
        where.append("n.online" if spec.status == "online" else "n.online IS FALSE")
    if need("signal", spec.signal):
        where.append({"low": f"n.online AND n.rx_dbm < {RX_LOW}",
                      "warn": f"n.online AND n.rx_dbm >= {RX_LOW} AND n.rx_dbm < {RX_WARN}",
                      "ok": f"n.online AND n.rx_dbm >= {RX_WARN}"}[spec.signal])
    if need("customer", spec.customer):
        where.append("c.id IS NOT NULL" if spec.customer == "with" else "c.id IS NULL")
    if need("city", spec.city):
        where.append(f"c.city ILIKE {params.add(_like(spec.city))}")
    if need("q", spec.q):
        ph = params.add(_like(spec.q))
        where.append(f"(c.name ILIKE {ph} OR c.code ILIKE {ph} OR n.serial ILIKE {ph})")
    if need("kinds", spec.kinds):
        where.append(f"a.kind = ANY({params.add(list(spec.kinds))}::text[])")
    if need("severities", spec.severities):
        where.append(f"a.severity = ANY({params.add(list(spec.severities))}::text[])")
    if need("state", spec.state):
        where.append("a.status <> 'cleared'" if spec.state == "open" else "a.status = 'cleared'")

    order = f"{period_sql(sort_col.sql)} {'DESC' if spec.desc else 'ASC'} NULLS LAST"
    # desempate estável: as primeiras colunas escolhidas
    order += "".join(f", c{i}" for i in range(min(3, len(cols))))
    sql = (f"SELECT {select}, count(*) OVER () AS __total {ds.base} {join_sql} "
           f"WHERE {' AND '.join(where)} ORDER BY {order} LIMIT {params.add(limit)}")
    return sql, params.values, cols, ds


def _plain(v: Any) -> Any:
    """Decimal -> float (JSON e Excel)."""
    if v is None or isinstance(v, (int, float, str, bool, datetime)):
        return v
    try:
        return float(v)
    except (TypeError, ValueError):
        return str(v)


def _post(col: Column) -> Callable[[Any], Any]:
    if col.key == "open_alarms":
        return lambda v: ", ".join(KIND_LABEL.get(k, k) for k in sorted(v.split(","))) if v else None
    return _plain


async def run(db: asyncpg.Connection, spec: Spec, p: Period, limit: int) -> dict:
    sql, params, cols, ds = build(spec, p, limit + 1)
    rows = await db.fetch(sql, *params)
    total = rows[0]["__total"] if rows else 0
    posts = [_post(c) for c in cols]
    out = [[f(r[f"c{i}"]) for i, f in enumerate(posts)] for r in rows[:limit]]
    return {
        "dataset": ds.key, "label": ds.label,
        "columns": [{"key": c.key, "label": c.label, "kind": c.kind} for c in cols],
        "rows": out, "total": total, "truncated": total > limit,
        "period": {"from": p.start.isoformat(), "to": p.end.isoformat()},
    }


def describe(spec: Spec, p: Period, olt_names: list[str], rep: dict) -> str:
    """Linha de observação da planilha: o que foi filtrado."""
    ds = DATASETS[spec.dataset]
    parts = [ds.label]
    if ds.uses_period or any(c.period for c in ds.columns if c.key in spec.columns):
        parts.append(f"{p.label()} (horário de Brasília)")
    parts.append("OLTs: " + (", ".join(olt_names) if olt_names else "todas"))
    labels = {"online": "online", "offline": "offline", "low": f"sinal abaixo de {RX_LOW:.0f} dBm",
              "warn": f"sinal entre {RX_LOW:.0f} e {RX_WARN:.0f} dBm", "ok": f"sinal a partir de {RX_WARN:.0f} dBm",
              "with": "com cliente", "without": "sem cliente", "open": "abertos", "cleared": "encerrados"}
    for f in ("status", "signal", "customer", "state"):
        v = getattr(spec, f)
        if v and f in ds.filters:
            parts.append(labels[v])
    if spec.city and "city" in ds.filters:
        parts.append(f"cidade: {spec.city}")
    if spec.q and "q" in ds.filters:
        parts.append(f"busca: {spec.q}")
    if spec.kinds and "kinds" in ds.filters:
        parts.append("alarmes: " + ", ".join(KIND_LABEL.get(k, k) for k in spec.kinds))
    if spec.severities and "severities" in ds.filters:
        parts.append("severidade: " + ", ".join(SEVERITY_LABEL.get(s, s) for s in spec.severities))
    if rep["truncated"]:
        parts.append(f"limitado às primeiras {len(rep['rows']):,} linhas de {rep['total']:,}".replace(",", "."))
    return " · ".join(parts)


def to_xlsx(rep: dict, title: str, note: str) -> bytes:
    cols = [Col(c["label"], c["kind"]) for c in rep["columns"]]
    return workbook([Sheet(title or rep["label"], cols, rep["rows"], note=note)])


CSV_DIGITS = {"dec1": 1, "dec2": 2, "dec3": 3, "dbm": 2, "pct": 3}


def to_csv(rep: dict) -> bytes:
    kinds = [c["kind"] for c in rep["columns"]]

    def fmt(v: Any, kind: str) -> Any:
        if v is None:
            return ""
        if kind == "datetime" and isinstance(v, datetime):
            return v.astimezone(BRT).strftime("%d/%m/%Y %H:%M:%S")
        if kind == "bool" or isinstance(v, bool):
            return "Sim" if v else "Não"
        if kind in CSV_DIGITS and isinstance(v, (int, float)):
            return _num(float(v), CSV_DIGITS[kind])
        return v

    return _csv([c["label"] for c in rep["columns"]], [[fmt(v, k) for v, k in zip(r, kinds)] for r in rep["rows"]])
