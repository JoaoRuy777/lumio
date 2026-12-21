"""Gestão: indicadores para a diretoria e qualidade do cadastro do ERP.

Quatro blocos, todos do período P = [de, até):

- Rede: clientes online agora, disponibilidade (dos clientes), clientes afetados, quedas,
  rompimentos, por cidade e por dia, e as CTOs com mais clientes afetados.
- Base e capacidade: tamanho da base (pelas sincronizações do ERP), ocupação das CTOs e
  das PONs.
- Prevenção: sinal fraco, sinal piorando, clientes com quedas repetidas, ONUs e PONs instáveis.
- Cadastro: clientes que ficaram de fora ou entraram incompletos (sem serial, serial
  repetido, sem CTO, sem porta...). Cada tipo tem lista e CSV para a equipe corrigir no ERP.

O que conta como queda (o mesmo critério do mapa de calor): alarme "ONU offline" que não
seja reinício pedido na Lumio, manutenção programada nem baseline (a ONU já estava offline
quando a Lumio a leu pela primeira vez: cliente provavelmente inativo, não é queda).
Clientes com ONU em baseline no período ficam fora da conta da disponibilidade e aparecem
no cadastro como "offline desde o início do monitoramento".

Disponibilidade dos clientes = 1 - soma do tempo fora / (clientes monitorados x P), com P
cortado em agora (período que ainda não acabou conta só até agora).
"""

from __future__ import annotations

import io
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone

import asyncpg

from . import trend
from .mapcity import city_key
from .reports import BRT, Period, _csv, _num, pct

RX_LOW = trend.RX_LIMIT_DBM        # -25 dBm: alarme de sinal baixo
RX_WARN = trend.RX_WARN_DBM        # -23 dBm: atenção, ainda funciona, mas perto do limite
RECURRENT = 3                      # quedas no período para "cliente com quedas repetidas"
PON_LIMIT = 128                    # ONUs por PON GPON (Huawei e FiberHome)
PON_NEAR = 112                     # PON "perto do limite"
CTO_HIGH = 0.8                     # CTO "quase cheia"
MIN_CITY = 20                      # cidades com menos clientes vão para "Outras cidades"

OUTAGE = ("a.kind = 'onu_offline' AND NOT a.baseline AND a.command_id IS NULL "
          "AND a.maintenance_id IS NULL")
IN_P = "a.created_at < $2 AND (a.cleared_at IS NULL OR a.cleared_at > $1)"
OVERLAP = "greatest(0, extract(epoch FROM least(coalesce(a.cleared_at, now()), $2) - greatest(a.created_at, $1)))"

# Cliente e a ONU dele. O mesmo serial pode aparecer em mais de uma OLT (ONU migrada que ficou
# configurada na OLT antiga): vale a online, depois a vista por último; copies conta quantas são.
CUSTOMER_ONU = """
    SELECT c.id, c.tenant_id, c.code, c.name, c.onu_serial, c.city, c.district, c.cto_id, c.cto_port, c.lat,
           c.pppoe, c.erp_olt, c.erp_slot, c.erp_pon, c.source,
           n.id AS onu_id, n.online, n.rx_dbm, n.olt_id, n.pon_id, n.last_change_at, n.copies
    FROM customers c
    LEFT JOIN LATERAL (SELECT n.id, n.online, n.rx_dbm, n.olt_id, n.pon_id, n.last_change_at,
                              count(*) OVER () AS copies
                       FROM onus n WHERE n.tenant_id = c.tenant_id AND n.serial = c.onu_serial
                       ORDER BY n.online DESC NULLS LAST, n.last_seen_at DESC NULLS LAST LIMIT 1) n ON true
"""


def effective(p: Period, since: datetime | None = None) -> Period:
    """O período cortado em agora (o mês corrente só conta até agora) e no começo do
    monitoramento (sem isso, dias sem dado nenhum diluem as quedas: 100 % para todo mundo)."""
    now = datetime.now(timezone.utc)
    start = max(p.start, since) if since else p.start
    end = min(p.end, now)
    return Period(start, end) if start < end else Period(p.start, p.start)


async def monitoring_since(db: asyncpg.Connection) -> datetime | None:
    return await db.fetchval("SELECT min(created_at) FROM olts")


# ------------------------------------------------------------------ rede e prevenção

NETWORK_SQL = f"""
    WITH cust AS ({CUSTOMER_ONU}),
    base AS MATERIALIZED (SELECT DISTINCT a.onu_id FROM alarms a WHERE a.kind = 'onu_offline' AND a.baseline AND {IN_P}),
    outs AS MATERIALIZED (SELECT a.onu_id, count(*) AS n, sum({OVERLAP}) AS s FROM alarms a
             WHERE {OUTAGE} AND {IN_P} GROUP BY a.onu_id)
    SELECT c.city,
           count(*) AS customers,
           count(c.onu_id) AS with_onu,
           count(*) FILTER (WHERE c.online) AS online,
           count(*) FILTER (WHERE c.online IS FALSE AND b.onu_id IS NULL) AS offline,
           count(*) FILTER (WHERE b.onu_id IS NOT NULL) AS inactive,
           count(c.onu_id) FILTER (WHERE b.onu_id IS NULL) AS monitored,
           count(o.onu_id) FILTER (WHERE b.onu_id IS NULL) AS affected,
           coalesce(sum(o.n) FILTER (WHERE b.onu_id IS NULL), 0) AS outages,
           coalesce(sum(o.s) FILTER (WHERE b.onu_id IS NULL), 0) AS down_s,
           count(*) FILTER (WHERE o.n >= {RECURRENT} AND b.onu_id IS NULL) AS recurrent,
           count(*) FILTER (WHERE c.online AND c.rx_dbm < {RX_LOW}) AS rx_low,
           count(*) FILTER (WHERE c.online AND c.rx_dbm >= {RX_LOW} AND c.rx_dbm < {RX_WARN}) AS rx_warn
    FROM cust c LEFT JOIN base b ON b.onu_id = c.onu_id LEFT JOIN outs o ON o.onu_id = c.onu_id
    GROUP BY c.city
"""

# Por dia (horário de Brasília): clientes afetados, quedas e rompimentos que começaram no dia.
DAILY_SQL = f"""
    WITH d AS (
        SELECT day, (day AT TIME ZONE 'America/Sao_Paulo') AS s,
               ((day + interval '1 day') AT TIME ZONE 'America/Sao_Paulo') AS e
        FROM generate_series(date_trunc('day', $1 AT TIME ZONE 'America/Sao_Paulo'),
                             $2 AT TIME ZONE 'America/Sao_Paulo' - interval '1 microsecond',
                             interval '1 day') AS day
    ), o AS MATERIALIZED (
        SELECT a.created_at, a.cleared_at, c.id AS customer_id
        FROM alarms a JOIN onus n ON n.id = a.onu_id
        JOIN customers c ON c.tenant_id = n.tenant_id AND c.onu_serial = n.serial
        WHERE {OUTAGE} AND {IN_P}
    )
    SELECT d.day::date AS day,
           (SELECT count(DISTINCT o.customer_id) FROM o
             WHERE o.created_at < least(d.e, $2) AND (o.cleared_at IS NULL OR o.cleared_at > greatest(d.s, $1)))
               AS affected,
           (SELECT count(*) FROM o WHERE o.created_at >= greatest(d.s, $1) AND o.created_at < least(d.e, $2))
               AS outages,
           (SELECT count(*) FROM alarms a WHERE a.kind = 'pon_fiber_cut' AND NOT a.baseline
             AND a.maintenance_id IS NULL AND a.created_at >= greatest(d.s, $1) AND a.created_at < least(d.e, $2))
               AS fiber_cuts
    FROM d ORDER BY d.day
"""

WORST_CTOS_SQL = f"""
    WITH outs AS MATERIALIZED (SELECT a.onu_id, count(*) AS n, sum({OVERLAP}) AS s FROM alarms a
                  WHERE {OUTAGE} AND {IN_P} GROUP BY a.onu_id)
    SELECT t.id, t.name, mode() WITHIN GROUP (ORDER BY c.city) AS city,
           count(DISTINCT c.id) AS affected, sum(o.n) AS outages, sum(o.s) AS down_s,
           (SELECT count(*) FROM customers x WHERE x.cto_id = t.id) AS customers
    FROM outs o JOIN onus n ON n.id = o.onu_id
    JOIN customers c ON c.tenant_id = n.tenant_id AND c.onu_serial = n.serial
    JOIN ctos t ON t.id = c.cto_id
    GROUP BY t.id, t.name
    ORDER BY affected DESC, down_s DESC, t.name
    LIMIT 10
"""

FIBER_CUTS_SQL = """
    SELECT count(*) AS n,
           avg(extract(epoch FROM a.cleared_at - a.created_at)) FILTER (WHERE a.cleared_at IS NOT NULL) AS mttr_s,
           count(*) FILTER (WHERE a.cleared_at IS NULL) AS open
    FROM alarms a
    WHERE a.kind = 'pon_fiber_cut' AND NOT a.baseline AND a.maintenance_id IS NULL
      AND a.created_at >= $1 AND a.created_at < $2
"""

UNSTABLE_PONS_SQL = """
    SELECT p.id, o.name AS olt, p.name AS pon, count(*) AS alerts,
           bool_or(a.status <> 'cleared') AS open
    FROM alarms a JOIN pon_ports p ON p.id = a.pon_id JOIN olts o ON o.id = p.olt_id
    WHERE a.kind = 'pon_unstable' AND a.created_at < $2 AND (a.cleared_at IS NULL OR a.cleared_at > $1)
    GROUP BY p.id, o.name, p.name
    ORDER BY alerts DESC, o.name, p.name
    LIMIT 5
"""


def _merge_cities(rows) -> tuple[list[dict], dict]:
    """Soma as grafias da mesma cidade; as pequenas e as sem cidade viram "Outras cidades"."""
    if not rows:
        return [], {}
    keys = [k for k in rows[0].keys() if k != "city"]
    groups: dict[str | None, dict] = {}
    names: dict[str | None, Counter] = defaultdict(Counter)
    for r in rows:
        k = city_key(r["city"])
        g = groups.setdefault(k, dict.fromkeys(keys, 0))
        for f in keys:
            g[f] += float(r[f]) if f == "down_s" else r[f]
        if r["city"]:
            names[k][" ".join(r["city"].split())] += r["customers"]
    cities, other = [], dict.fromkeys(keys, 0)
    for k, g in groups.items():
        if k is None or g["customers"] < MIN_CITY:
            for f in keys:
                other[f] += g[f]
        else:
            cities.append({"city": names[k].most_common(1)[0][0], **g})
    if other["customers"]:
        cities.append({"city": "Outras cidades", **other, "other": True})
    total = {f: sum(c[f] for c in cities) for f in keys}
    return cities, total


def _network_row(c: dict, seconds: float) -> dict:
    mon = c["monitored"]
    return {
        "city": c["city"], "other": c.get("other", False),
        "customers": c["customers"], "with_onu": c["with_onu"],
        "online": c["online"], "offline": c["offline"], "inactive": c["inactive"],
        "monitored": mon,
        "availability_pct": pct(c["down_s"], mon * seconds) if mon and seconds > 0 else None,
        "affected": c["affected"],
        "affected_pct": round(100 * c["affected"] / mon, 1) if mon else None,
        "outages": int(c["outages"]),
        "down_min": round(c["down_s"] / 60, 1),
        "recurrent": c["recurrent"],
        "rx_low": c["rx_low"], "rx_warn": c["rx_warn"],
    }


async def network(db: asyncpg.Connection, p: Period) -> dict:
    e = effective(p, await monitoring_since(db))
    rows = await db.fetch(NETWORK_SQL, e.start, e.end)
    cities, total = _merge_cities(rows)
    secs = max(0.0, e.seconds)
    by_city = sorted((_network_row(c, secs) for c in cities),
                     key=lambda r: (r["other"], -r["customers"]))
    daily = await db.fetch(DAILY_SQL, e.start, e.end) if secs > 0 else []
    cuts = await db.fetchrow(FIBER_CUTS_SQL, e.start, e.end)
    worst = await db.fetch(WORST_CTOS_SQL, e.start, e.end)
    return {
        "total": _network_row({"city": "Total", **total}, secs) if total else None,
        "by_city": by_city,
        "daily": [{"day": d["day"].isoformat(), "affected": d["affected"], "outages": d["outages"],
                   "fiber_cuts": d["fiber_cuts"]} for d in daily],
        "fiber_cuts": {"count": cuts["n"], "open": cuts["open"],
                       "mttr_min": round(float(cuts["mttr_s"]) / 60, 1) if cuts["mttr_s"] is not None else None},
        "worst_ctos": [{"id": str(w["id"]), "name": w["name"], "city": w["city"], "customers": w["customers"],
                        "affected": w["affected"], "outages": int(w["outages"]),
                        "down_min": round(float(w["down_s"]) / 60, 1)} for w in worst],
    }


async def prevention(db: asyncpg.Connection, p: Period, net: dict) -> dict:
    e = effective(p, await monitoring_since(db))
    t = net["total"] or {}
    open_counts = dict(await db.fetch(
        "SELECT kind, count(*) FROM alarms WHERE status <> 'cleared' AND kind IN ('onu_flapping', 'pon_unstable') "
        "GROUP BY kind"))
    pons = await db.fetch(UNSTABLE_PONS_SQL, e.start, e.end)
    return {
        "rx_low": t.get("rx_low", 0), "rx_warn": t.get("rx_warn", 0),
        "rx_low_dbm": RX_LOW, "rx_warn_dbm": RX_WARN,
        "trend": await db.fetchval(f"SELECT count(*) FROM ({trend.TREND_SQL}) t"),
        "trend_days": trend.HORIZON_DAYS,
        "recurrent": t.get("recurrent", 0), "recurrent_min": RECURRENT,
        "onus_flapping_open": open_counts.get("onu_flapping", 0),
        "pons_unstable_open": open_counts.get("pon_unstable", 0),
        "unstable_pons": [{"id": str(r["id"]), "olt": r["olt"], "pon": r["pon"], "alerts": r["alerts"],
                           "open": r["open"]} for r in pons],
        "by_city": [{"city": c["city"], "online": c["online"], "rx_low": c["rx_low"], "rx_warn": c["rx_warn"],
                     "recurrent": c["recurrent"]} for c in net["by_city"]],
    }


# ------------------------------------------------------------------ base e capacidade

CTO_SQL = """
    SELECT t.ports, count(c.id) AS used, mode() WITHIN GROUP (ORDER BY c.city) AS city
    FROM ctos t LEFT JOIN customers c ON c.cto_id = t.id
    GROUP BY t.id
"""

PON_SQL = """
    SELECT p.id, o.name AS olt, p.name AS pon, count(n.id) AS onus
    FROM pon_ports p JOIN olts o ON o.id = p.olt_id LEFT JOIN onus n ON n.pon_id = p.id
    GROUP BY p.id, o.name, p.name
"""

GROWTH_SQL = """
    SELECT DISTINCT ON (d) (synced_at AT TIME ZONE 'America/Sao_Paulo')::date AS d,
           (stats->>'customers')::int AS customers
    FROM erp_sync_log WHERE synced_at < $1
    ORDER BY d DESC, synced_at DESC
"""


async def capacity(db: asyncpg.Connection, p: Period) -> dict:
    ctos = await db.fetch(CTO_SQL)
    buckets = {"over": 0, "full": 0, "high": 0, "ok": 0, "empty": 0}
    per_city: dict[str | None, dict] = {}
    names: dict[str | None, Counter] = defaultdict(Counter)
    for t in ctos:
        used, ports = t["used"], t["ports"]
        b = ("empty" if used == 0 else "over" if used > ports else "full" if used == ports
             else "high" if used >= CTO_HIGH * ports else "ok")
        buckets[b] += 1
        k = city_key(t["city"])
        g = per_city.setdefault(k, {"ctos": 0, "ports": 0, "used": 0, "full": 0})
        g["ctos"] += 1
        g["ports"] += ports
        g["used"] += min(used, ports)
        g["full"] += used >= ports
        if t["city"]:
            names[k][" ".join(t["city"].split())] += 1
    cities = []
    other = {"ctos": 0, "ports": 0, "used": 0, "full": 0}
    for k, g in per_city.items():
        if k is None or g["ctos"] < 10:
            for f in other:
                other[f] += g[f]
        else:
            cities.append({"city": names[k].most_common(1)[0][0], **g})
    if other["ctos"]:
        cities.append({"city": "Outras cidades / sem clientes", **other, "other": True})
    for c in cities:
        c["free"] = c["ports"] - c["used"]
        c["occupancy_pct"] = round(100 * c["used"] / c["ports"], 1) if c["ports"] else None
        c.setdefault("other", False)
    cities.sort(key=lambda c: (c["other"], -(c["occupancy_pct"] or 0)))
    ports = sum(t["ports"] for t in ctos)
    used = sum(min(t["used"], t["ports"]) for t in ctos)

    pons = await db.fetch(PON_SQL)
    near = sorted((r for r in pons if r["onus"] >= PON_NEAR), key=lambda r: -r["onus"])
    pon_buckets = {"near": len(near), "mid": sum(1 for r in pons if 64 <= r["onus"] < PON_NEAR),
                   "low": sum(1 for r in pons if 0 < r["onus"] < 64), "empty": sum(1 for r in pons if r["onus"] == 0)}

    e = effective(p)
    growth = list(reversed(await db.fetch(GROWTH_SQL, e.end)))
    in_p = [g for g in growth if g["d"] >= e.start.astimezone(BRT).date()]
    before = [g for g in growth if g["d"] < e.start.astimezone(BRT).date()]
    moves = await db.fetchrow(
        "SELECT coalesce(sum((stats->>'created')::int), 0) AS created, "
        "coalesce(sum((stats->>'removed')::int), 0) AS removed, count(*) AS syncs, min(synced_at) AS first "
        "FROM erp_sync_log WHERE synced_at >= $1 AND synced_at < $2", e.start, e.end)
    first_sync = await db.fetchval("SELECT min(synced_at) FROM erp_sync_log")
    return {
        "customers": await db.fetchval("SELECT count(*) FROM customers"),
        "growth": {
            "start": before[-1]["customers"] if before else (in_p[0]["customers"] if in_p else None),
            "end": in_p[-1]["customers"] if in_p else None,
            "created": moves["created"], "removed": moves["removed"], "syncs": moves["syncs"],
            "since": first_sync.isoformat() if first_sync else None,
            "daily": [{"day": g["d"].isoformat(), "customers": g["customers"]} for g in in_p],
        },
        "ctos": {"total": len(ctos), "ports": ports, "used": used, "free": ports - used,
                 "occupancy_pct": round(100 * used / ports, 1) if ports else None,
                 "buckets": buckets, "high_pct": int(CTO_HIGH * 100), "by_city": cities},
        "pons": {"total": len(pons), "limit": PON_LIMIT, "near_limit": PON_NEAR, "buckets": pon_buckets,
                 "fullest": [{"id": str(r["id"]), "olt": r["olt"], "pon": r["pon"], "onus": r["onus"]}
                             for r in near[:10]]},
    }


# ------------------------------------------------------------------ cadastro (qualidade da base)

# label, explicação, onde corrigir
ISSUE_KINDS: dict[str, tuple[str, str, str]] = {
    "no_serial": ("Sem serial da ONU",
                  "Contrato ativo no ERP sem serial (ou com serial inválido): não entra na Lumio.", "erp"),
    "duplicate_serial": ("Serial repetido",
                         "O mesmo serial em mais de um contrato: só um deles entra na Lumio.", "erp"),
    "onu_not_found": ("Serial sem ONU na rede",
                      "O serial do ERP não aparece em nenhuma OLT monitorada (ONU trocada, serial digitado "
                      "errado ou OLT fora da Lumio).", "erp"),
    "inactive": ("ONU offline desde o início",
                 "A ONU já estava offline quando a Lumio começou a monitorar e não voltou: provável "
                 "cliente inativo, equipamento retirado ou contrato que deveria estar cancelado.", "erp"),
    "onu_duplicated": ("ONU em mais de uma OLT",
                       "O serial aparece em duas OLTs ou mais: ONU migrada que ficou configurada na OLT antiga. "
                       "Corrigir na OLT (remover a configuração que sobrou).", "olt"),
    "no_cto": ("Sem CTO vinculada", "O contrato não tem CTO (splitter) no ERP: não aparece na ocupação nem "
               "na lista de afetados por CTO.", "erp"),
    "cto_unknown": ("CTO não cadastrada na Lumio",
                    "O ERP aponta uma CTO que não existe no cadastro de CTOs da Lumio.", "lumio"),
    "no_port": ("Sem porta da CTO", "Tem CTO, mas não tem a porta (splitter_port) no ERP.", "erp"),
    "port_conflict": ("Porta da CTO repetida",
                      "Duas conexões do ERP na mesma porta da mesma CTO: nenhuma das duas fica com a porta.", "erp"),
    "position_diff": ("OLT/PON diferente da rede",
                      "O ERP diz uma OLT ou PON, mas a ONU está ligada em outra.", "erp"),
    "no_coords": ("Sem localização", "Sem latitude e longitude no ERP: o cliente não aparece no mapa.", "erp"),
}
ERP_KINDS = ("no_serial", "duplicate_serial", "cto_unknown", "port_conflict")
LIVE_KINDS = ("onu_not_found", "inactive", "onu_duplicated", "no_cto", "no_port", "position_diff", "no_coords")

POSITION_DIFF = """
    CASE WHEN x.onu_id IS NULL OR eo.id IS NULL THEN NULL
         WHEN eo.id <> x.olt_id THEN 'olt'
         WHEN x.erp_slot IS NOT NULL AND x.erp_pon IS NOT NULL AND pp.slot IS NOT NULL
              AND (pp.slot, pp.port) <> (x.erp_slot, x.erp_pon) THEN 'pon' END
"""

# Um cliente por linha, com uma coluna por problema (os do cadastro de clientes).
LIVE_SQL = f"""
    WITH x AS ({CUSTOMER_ONU}),
    erp_olts AS (
        SELECT DISTINCT ON (lower(coalesce(erp_name, name))) lower(coalesce(erp_name, name)) AS key, id
        FROM olts ORDER BY lower(coalesce(erp_name, name)), erp_name IS NULL, name
    ),
    pons AS (   -- "0/1/2" -> slot 1, porta 2 (uma vez por PON, não por cliente)
        SELECT id, name, (m)[1]::int AS slot, (m)[2]::int AS port
        FROM (SELECT id, name, regexp_match(name, '([0-9]+)/([0-9]+)$') AS m FROM pon_ports) r
    ),
    base AS MATERIALIZED (SELECT a.onu_id, min(a.created_at) AS since FROM alarms a
             WHERE a.kind = 'onu_offline' AND a.baseline AND a.status <> 'cleared' GROUP BY a.onu_id)
    SELECT x.code, x.name, x.onu_serial AS serial, x.city, x.district, t.name AS cto, x.cto_port,
           x.erp_olt, x.erp_slot, x.erp_pon, o.name AS olt, pp.name AS pon, b.since AS inactive_since,
           x.onu_id IS NULL AS onu_not_found,
           b.onu_id IS NOT NULL AS inactive,
           x.cto_id IS NULL AS no_cto,
           x.cto_id IS NOT NULL AND x.cto_port IS NULL AS no_port,
           ({POSITION_DIFF}) IS NOT NULL AS position_diff,
           x.lat IS NULL AS no_coords,
           coalesce(x.copies, 0) > 1 AS onu_duplicated, x.copies
    FROM x
    LEFT JOIN ctos t ON t.id = x.cto_id
    LEFT JOIN olts o ON o.id = x.olt_id
    LEFT JOIN pons pp ON pp.id = x.pon_id
    LEFT JOIN erp_olts eo ON eo.key = lower(x.erp_olt)
    LEFT JOIN base b ON b.onu_id = x.onu_id
"""


def _live_detail(kind: str, r) -> str | None:
    if kind == "onu_not_found":
        return f"ERP: {r['erp_olt']}" if r["erp_olt"] else None
    if kind == "inactive" and r["inactive_since"]:
        return f"offline desde {r['inactive_since'].astimezone(BRT):%d/%m/%Y %H:%M} · {r['olt']} PON {r['pon']}"
    if kind == "onu_duplicated":
        return f"{r['copies']} OLTs com o serial; ativa em {r['olt']} PON {r['pon']}"
    if kind == "position_diff":
        erp = " ".join(x for x in (r["erp_olt"] or "?", r["erp_slot"] is not None and r["erp_pon"] is not None
                                   and f"{r['erp_slot']}/{r['erp_pon']}" or "") if x)
        return f"ERP: {erp} · rede: {r['olt']} PON {r['pon']}"
    return None


async def data_quality(db: asyncpg.Connection) -> dict:
    flags = ", ".join(f"count(*) FILTER (WHERE {k}) AS {k}" for k in LIVE_KINDS)
    live = await db.fetchrow(
        f"SELECT count(*) AS customers, count(*) FILTER (WHERE NOT ({' OR '.join(LIVE_KINDS)})) AS complete, "
        f"{flags} FROM ({LIVE_SQL}) y")
    erp = dict(await db.fetch("SELECT kind, count(*) FROM erp_issues GROUP BY kind"))
    t = await db.fetchrow("SELECT erp_sync_at, erp_sync_stats AS stats FROM tenants")
    stats = (json.loads(t["stats"]) if isinstance(t["stats"], str) else t["stats"]) if t and t["stats"] else {}
    issues_logged = await db.fetchval("SELECT count(*) > 0 OR (SELECT count(*) FROM erp_sync_log) > 0 FROM erp_issues")
    counts = {k: live[k] for k in LIVE_KINDS} | {k: erp.get(k, 0) for k in ERP_KINDS}
    if not issues_logged:       # ainda sem a lista: a contagem da última sincronização
        counts |= {"no_serial": stats.get("no_serial", 0), "duplicate_serial": stats.get("duplicates", 0),
                   "cto_unknown": stats.get("cto_missing", 0)}
    return {
        "customers": live["customers"],
        "complete": live["complete"],
        "complete_pct": round(100 * live["complete"] / live["customers"], 1) if live["customers"] else None,
        "erp_contracts": stats["fetched"] - stats.get("cancelled", 0) if "fetched" in stats else None,
        "erp_sync_at": t["erp_sync_at"].isoformat() if t and t["erp_sync_at"] else None,
        # problemas que só a sincronização vê: aparecem a partir da primeira depois da atualização
        "erp_issues_ready": bool(issues_logged),
        "kinds": [{"kind": k, "label": ISSUE_KINDS[k][0], "description": ISSUE_KINDS[k][1],
                   "fix_in": ISSUE_KINDS[k][2], "count": counts[k], "source": "erp" if k in ERP_KINDS else "lumio"}
                  for k in ISSUE_KINDS],
    }


async def issue_rows(db: asyncpg.Connection, kind: str, q: str | None = None, city: str | None = None,
                     limit: int | None = 50, offset: int = 0) -> tuple[list[dict], int]:
    """Linhas de um tipo de problema (ou de todos, kind="all", para o CSV)."""
    kinds = list(ISSUE_KINDS) if kind == "all" else [kind]
    out: list[dict] = []
    total = 0
    for k in kinds:
        args: list = []
        where = []
        if k in ERP_KINDS:
            args.append(k)
            where.append("kind = $1")
            src = "SELECT kind, code, name, serial, city, district, cto, cto_port, detail FROM erp_issues"
        else:
            where.append(k)
            src = f"SELECT * FROM ({LIVE_SQL}) y"
        if q:
            args.append(f"%{q.strip().lower()}%")
            n = len(args)
            where.append(f"(lower(coalesce(name, '')) LIKE ${n} OR lower(coalesce(code, '')) LIKE ${n} "
                         f"OR lower(coalesce(serial, '')) LIKE ${n} OR lower(coalesce(cto, '')) LIKE ${n})")
        sql = f"SELECT * FROM ({src}) s WHERE {' AND '.join(where)}"
        rows = await db.fetch(f"{sql} ORDER BY city NULLS LAST, name NULLS LAST, code", *args)
        if city:
            key = city_key(city)
            rows = [r for r in rows if city_key(r["city"]) == key]
        total += len(rows)
        for r in rows:
            out.append({
                "kind": k, "code": r["code"], "name": r["name"], "serial": r["serial"], "city": r["city"],
                "district": r["district"], "cto": r["cto"], "cto_port": r["cto_port"],
                "detail": r["detail"] if k in ERP_KINDS else _live_detail(k, r),
            })
    if limit is not None:
        out = out[offset:offset + limit]
    return out, total


def issues_csv(rows: list[dict]) -> bytes:
    return _csv(["Problema", "Contrato", "Cliente", "Serial", "Cidade", "Bairro", "CTO", "Porta", "Detalhe"],
                [[ISSUE_KINDS[r["kind"]][0], r["code"] or "", r["name"] or "", r["serial"] or "", r["city"] or "",
                  r["district"] or "", r["cto"] or "", r["cto_port"] or "", r["detail"] or ""] for r in rows])


# ------------------------------------------------------------------ tudo junto

async def summary(db: asyncpg.Connection, p: Period) -> dict:
    net = await network(db, p)
    since = await monitoring_since(db)
    e = effective(p, since)
    return {
        "period": {"from": p.start.isoformat(), "to": p.end.isoformat(),
                   "effective_from": e.start.isoformat(), "effective_to": e.end.isoformat()},
        "monitoring_since": since.isoformat() if since else None,
        "network": net,
        "prevention": await prevention(db, p, net),
        "capacity": await capacity(db, p),
        "data": await data_quality(db),
    }


# ------------------------------------------------------------------ PDF executivo

def _int(v) -> str:
    return f"{v:,}".replace(",", ".") if v is not None else "-"


def summary_pdf(rep: dict, tenant: str, p: Period) -> bytes:
    from reportlab.graphics.charts.barcharts import VerticalBarChart
    from reportlab.graphics.shapes import Drawing, String
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    ink, muted, line, brand = (colors.HexColor(x) for x in ("#0f172a", "#64748b", "#e2e8f0", "#0d9488"))
    styles = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=styles["Title"], alignment=0, fontSize=18, spaceAfter=2, textColor=ink)
    h2 = ParagraphStyle("h2", parent=styles["Heading2"], fontSize=12, spaceBefore=10, spaceAfter=4, textColor=ink)
    body = ParagraphStyle("b", parent=styles["Normal"], fontSize=9, leading=12, textColor=ink)
    small = ParagraphStyle("s", parent=body, fontSize=7.5, leading=10, textColor=muted)
    kpi_label = ParagraphStyle("kl", parent=small, fontSize=7, leading=9)
    kpi_value = ParagraphStyle("kv", parent=body, fontSize=16, leading=20, spaceBefore=1, spaceAfter=1)
    buf = io.BytesIO()
    generated = datetime.now(BRT).strftime("%d/%m/%Y %H:%M")

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(muted)
        canvas.drawString(1.5 * cm, 1 * cm, f"Lumio · {tenant} · gerado em {generated}")
        canvas.drawRightString(doc.pagesize[0] - 1.5 * cm, 1 * cm, f"página {doc.page}")
        canvas.restoreState()

    def table(header, rows, widths=None, align_right_from=1, align_right_to=-1):
        t = Table([header] + rows, colWidths=widths, repeatRows=1, hAlign="LEFT")
        t.setStyle(TableStyle([
            ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 7.5),
            ("FONT", (0, 1), (-1, -1), "Helvetica", 8),
            ("TEXTCOLOR", (0, 0), (-1, 0), muted),
            ("LINEBELOW", (0, 0), (-1, 0), 0.6, colors.HexColor("#94a3b8")),
            ("LINEBELOW", (0, 1), (-1, -1), 0.25, line),
            ("ALIGN", (align_right_from, 0), (align_right_to, -1), "RIGHT"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ]))
        return t

    def kpis(items):
        """Linha de números grandes: [(rótulo, valor, detalhe)]."""
        cells = [[[Paragraph(label, kpi_label), Paragraph(f"<b>{value}</b>", kpi_value), Paragraph(detail, kpi_label)]
                  for label, value, detail in items]]
        t = Table(cells, colWidths=[(A4[0] - 3 * cm) / len(items)] * len(items), hAlign="LEFT")
        t.setStyle(TableStyle([
            ("BOX", (0, 0), (-1, -1), 0.5, line), ("INNERGRID", (0, 0), (-1, -1), 0.5, line),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ("LEFTPADDING", (0, 0), (-1, -1), 7),
        ]))
        return t

    def bars(days, key, title):
        # poucos dias: barras com largura fixa (senão 2 dias viram 2 blocos enormes)
        width, height = min(A4[0] - 3 * cm, 60 + len(days) * 0.9 * cm), 3.6 * cm
        d = Drawing(width, height + 14)
        d.add(String(0, height + 4, title, fontName="Helvetica", fontSize=8, fillColor=muted))
        chart = VerticalBarChart()
        chart.x, chart.y, chart.width, chart.height = 22, 14, width - 30, height - 18
        chart.data = [[x[key] for x in days]]
        chart.bars[0].fillColor = brand
        chart.bars[0].strokeColor = None
        chart.barSpacing = 1
        chart.groupSpacing = 2
        chart.valueAxis.valueMin = 0
        chart.valueAxis.labels.fontSize = 6.5
        chart.valueAxis.labels.fillColor = muted
        chart.valueAxis.strokeColor = line
        chart.valueAxis.gridStrokeColor = line
        chart.valueAxis.visibleGrid = True
        step = max(1, len(days) // 10)
        chart.categoryAxis.categoryNames = [
            datetime.fromisoformat(x["day"]).strftime("%d/%m") if i % step == 0 else "" for i, x in enumerate(days)]
        chart.categoryAxis.labels.fontSize = 6.5
        chart.categoryAxis.labels.fillColor = muted
        chart.categoryAxis.strokeColor = line
        d.add(chart)
        return d

    net, prev, cap, data = rep["network"], rep["prevention"], rep["capacity"], rep["data"]
    t = net["total"] or {}
    avail = t.get("availability_pct")
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=1.5 * cm, rightMargin=1.5 * cm,
                            topMargin=1.3 * cm, bottomMargin=1.6 * cm, title="Relatório de gestão", author="Lumio")
    story = [
        Paragraph("Relatório de gestão", h1),
        Paragraph(f"{tenant} · {p.label()} (horário de Brasília)", small),
        Spacer(1, 0.35 * cm),
        kpis([
            ("Clientes na base", _int(cap["customers"]), f"{_int(t.get('online'))} online agora"),
            ("Disponibilidade", f"{_num(avail, 2)} %" if avail is not None else "-", "dos clientes monitorados"),
            ("Clientes afetados", _int(t.get("affected")),
             f"{_num(t.get('affected_pct'))} % da base monitorada" if t.get("affected_pct") is not None else ""),
            ("Rompimentos", _int(net["fiber_cuts"]["count"]),
             f"tempo médio {_num(net['fiber_cuts']['mttr_min'])} min" if net["fiber_cuts"]["mttr_min"] else ""),
            ("Cadastro completo", f"{_num(data['complete_pct'])} %" if data["complete_pct"] is not None else "-",
             f"{_int(data['customers'] - data['complete'])} com pendência"),
        ]),
    ]
    if rep.get("monitoring_since") and datetime.fromisoformat(rep["monitoring_since"]) > p.start:
        story += [Spacer(1, 0.15 * cm), Paragraph(
            f"Monitoramento desde {datetime.fromisoformat(rep['monitoring_since']).astimezone(BRT):%d/%m/%Y %H:%M}: "
            "o período antes disso não tem dados.", small)]

    story += [Paragraph("1. Saúde da rede", h2)]
    if net["daily"] and len(net["daily"]) > 1:
        story += [bars(net["daily"], "affected", "Clientes afetados por dia")]
    story += [table(
        ["Cidade", "Clientes", "Online agora", "Disponib. (%)", "Afetados", "Quedas", "Sem serviço (h)",
         "Quedas repet."],
        [[c["city"], _int(c["customers"]), _int(c["online"]), _num(c["availability_pct"], 2),
          _int(c["affected"]), _int(c["outages"]), _num(c["down_min"] / 60), _int(c["recurrent"])]
         for c in net["by_city"]]
        + ([[Paragraph("<b>Total</b>", body), _int(t.get("customers")), _int(t.get("online")),
             _num(avail, 2), _int(t.get("affected")), _int(t.get("outages")),
             _num((t.get("down_min") or 0) / 60), _int(t.get("recurrent"))]] if t else []),
        widths=[4.2 * cm, 1.8 * cm, 2.1 * cm, 2.1 * cm, 1.7 * cm, 1.5 * cm, 2.4 * cm, 2.2 * cm])]
    if net["worst_ctos"]:
        story += [Spacer(1, 0.25 * cm), KeepTogether([
            Paragraph("CTOs com mais clientes afetados", ParagraphStyle("h3", parent=body, fontName="Helvetica-Bold")),
            table(["CTO", "Cidade", "Clientes", "Afetados", "Quedas", "Sem serviço (h)"],
                  [[w["name"], w["city"] or "", _int(w["customers"]), _int(w["affected"]), _int(w["outages"]),
                    _num(w["down_min"] / 60)] for w in net["worst_ctos"]], align_right_from=2)])]

    story += [Paragraph("2. Base e capacidade", h2)]
    g, ct, pn = cap["growth"], cap["ctos"], cap["pons"]
    growth_txt = (f"Base no início do período: <b>{_int(g['start'])}</b>, no fim: <b>{_int(g['end'])}</b> "
                  f"({_int(g['created'])} entradas e {_int(g['removed'])} saídas nas sincronizações do ERP)."
                  if g["end"] is not None else "A evolução da base começa a ser registrada na próxima sincronização do ERP.")
    b = ct["buckets"]
    story += [
        Paragraph(growth_txt, body), Spacer(1, 0.15 * cm),
        Paragraph(f"<b>CTOs:</b> {_int(ct['total'])} caixas, {_int(ct['ports'])} portas, ocupação de "
                  f"<b>{_num(ct['occupancy_pct'])} %</b> ({_int(ct['free'])} portas livres). "
                  f"{_int(b['full'] + b['over'])} lotadas ({_int(b['over'])} com mais clientes que portas), "
                  f"{_int(b['high'])} acima de {ct['high_pct']} %, {_int(b['empty'])} sem clientes.", body),
        Paragraph(f"<b>PONs:</b> {_int(pn['total'])}; {_int(pn['buckets']['near'])} com {pn['near_limit']} ONUs ou "
                  f"mais (limite {pn['limit']}).", body),
        Spacer(1, 0.15 * cm),
        table(["Cidade", "CTOs", "Portas", "Ocupadas", "Livres", "Ocupação (%)", "CTOs lotadas"],
              [[c["city"], _int(c["ctos"]), _int(c["ports"]), _int(c["used"]), _int(c["free"]),
                _num(c["occupancy_pct"]), _int(c["full"])] for c in ct["by_city"]]),
    ]

    story += [Paragraph("3. Qualidade do sinal e prevenção", h2), table(
        ["Indicador", "Agora / no período"],
        [[f"Clientes com sinal abaixo de {_num(prev['rx_low_dbm'], 0)} dBm (sinal baixo)", _int(prev["rx_low"])],
         [f"Clientes entre {_num(prev['rx_low_dbm'], 0)} e {_num(prev['rx_warn_dbm'], 0)} dBm (atenção)",
          _int(prev["rx_warn"])],
         [f"Sinal piorando: vai passar do limite em até {prev['trend_days']} dias", _int(prev["trend"])],
         [f"Clientes com {prev['recurrent_min']} quedas ou mais no período", _int(prev["recurrent"])],
         ["ONUs instáveis (abertas agora)", _int(prev["onus_flapping_open"])],
         ["PONs instáveis (abertas agora)", _int(prev["pons_unstable_open"])]],
        widths=[12 * cm, 4 * cm])]

    story += [Paragraph("4. Qualidade do cadastro (ERP)", h2),
              Paragraph(f"{_int(data['complete'])} de {_int(data['customers'])} clientes "
                        f"(<b>{_num(data['complete_pct'])} %</b>) estão com o cadastro completo. A lista de cada "
                        "pendência, para a equipe corrigir no ERP, sai em CSV na página Gestão da Lumio.", body),
              Spacer(1, 0.15 * cm),
              table(["Pendência", "Clientes", "O que é"],
                    [[k["label"], _int(k["count"]), Paragraph(k["description"], small)] for k in data["kinds"]],
                    widths=[4.6 * cm, 1.8 * cm, 11.6 * cm], align_right_from=1, align_right_to=1)]
    story += [Spacer(1, 0.3 * cm), Paragraph(
        "Método: queda é o alarme \"ONU offline\", sem contar reinício pedido na Lumio, manutenção programada nem "
        "ONU que já estava offline quando o monitoramento começou (cliente provavelmente inativo: aparece no "
        "cadastro). Disponibilidade = 1 - tempo sem serviço / (clientes monitorados × período). Cliente é ligado "
        "à ONU pelo serial; cidades com menos de 20 clientes entram em \"Outras cidades\".", small)]
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()
