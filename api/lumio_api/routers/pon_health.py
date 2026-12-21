"""Saúde da PON, para o N2: quantas vezes as ONUs caíram, por quê (causa que a OLT
informa), quem mais cai, sinal e o veredito (rompida, instável, atenção, estável).

As quedas contadas são as "de verdade": sem reinício pedido na Lumio, sem manutenção
e fora de rompimento (essas aparecem à parte). O veredito segue os alertas que o
worker abre (PON instável, ONU instável), para o painel e os avisos dizerem o mesmo.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel

from .. import trend
from ..deps import TenantDb, User

router = APIRouter(tags=["rede"])

Verdict = Literal["down", "unstable", "attention", "stable"]
VERDICT_ORDER = {"down": 0, "unstable": 1, "attention": 2, "stable": 3}
RX_WEAK_DBM = trend.RX_WARN_DBM     # -23 dBm: atenção
RX_LOW_DBM = trend.RX_LIMIT_DBM     # -25 dBm: alarme de sinal baixo

Hours = Annotated[int, Query(ge=1, le=168, description="janela, em horas, até agora")]

# quedas "de verdade" de uma PON na janela ($1 = PON, $2 = início)
REAL_DROPS = """
    a.kind = 'onu_offline' AND a.parent_id IS NULL AND a.command_id IS NULL AND a.maintenance_id IS NULL
"""


class CauseCount(BaseModel):
    cause: str                       # los, losi, dying_gasp, reset... ou "desconhecida"
    count: int


class Bucket(BaseModel):
    at: datetime
    drops: int


class OnuDrops(BaseModel):
    onu_id: UUID
    onu_index: int
    serial: str | None
    customer_name: str | None
    online: bool | None
    rx_dbm: float | None
    drops: int
    last_cause: str | None
    last_drop_at: datetime
    flapping: bool                   # tem alerta "ONU instável" aberto


class PonHealth(BaseModel):
    pon_id: UUID
    pon: str
    olt_id: UUID
    olt_name: str
    hours: int
    verdict: Verdict
    diagnosis: str | None            # do alerta "PON instável", quando houver
    ticket_id: UUID | None           # alerta aberto que define o veredito (rompimento ou instável)
    onus_total: int
    onus_online: int
    drops: int
    onus_with_drops: int
    fiber_cuts: int
    planned: int                     # quedas por reinício pedido ou manutenção (não contam)
    causes: list[CauseCount]
    timeline: list[Bucket]           # por hora (até 48 h) ou por dia
    onus: list[OnuDrops]             # as que mais caíram (até 15)
    rx_avg: float | None
    rx_weak: int                     # online com sinal abaixo de -23 dBm (atenção)
    rx_low: int                      # abaixo de -25 dBm (alarme de sinal baixo)


class PonHealthItem(BaseModel):
    pon_id: UUID
    pon: str
    olt_id: UUID
    olt_name: str
    verdict: Verdict
    drops: int
    onus_with_drops: int
    top_cause: str | None
    onus_offline: int = 0            # agora (rompida: quem está sem sinal)


async def _verdicts(db, pon_ids: list[UUID]) -> dict[UUID, tuple[Verdict, UUID | None, str | None]]:
    """Veredito de cada PON pelos alertas abertos agora."""
    rows = await db.fetch(
        """
        SELECT pon_id, kind, id, details->>'diagnosis' AS diagnosis FROM alarms
        WHERE pon_id = ANY($1::uuid[]) AND status <> 'cleared'
          AND kind IN ('pon_fiber_cut', 'pon_unstable', 'onu_flapping')
        """, pon_ids)
    out: dict[UUID, tuple[Verdict, UUID | None, str | None]] = {}
    for r in rows:
        v: Verdict = {"pon_fiber_cut": "down", "pon_unstable": "unstable", "onu_flapping": "attention"}[r["kind"]]
        cur = out.get(r["pon_id"])
        if cur is None or VERDICT_ORDER[v] < VERDICT_ORDER[cur[0]]:
            out[r["pon_id"]] = (v, r["id"] if v != "attention" else None, r["diagnosis"] if v == "unstable" else None)
    return out


@router.get("/pons/{pon_id}/health", response_model=PonHealth, summary="Saúde da PON: quedas, causas e quem mais cai")
async def pon_health(pon_id: UUID, user: User, db: TenantDb, hours: Hours = 24) -> PonHealth:
    pon = await db.fetchrow(
        """
        SELECT p.id, p.name, o.id AS olt_id, o.name AS olt_name,
               count(n.id) AS total, count(n.id) FILTER (WHERE n.online) AS online,
               avg(n.rx_dbm) FILTER (WHERE n.online) AS rx_avg,
               count(n.id) FILTER (WHERE n.online AND n.rx_dbm < $2) AS rx_weak,
               count(n.id) FILTER (WHERE n.online AND n.rx_dbm < $3) AS rx_low
        FROM pon_ports p JOIN olts o ON o.id = p.olt_id LEFT JOIN onus n ON n.pon_id = p.id
        WHERE p.id = $1 GROUP BY p.id, o.id
        """, pon_id, RX_WEAK_DBM, RX_LOW_DBM)
    if pon is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "PON não encontrada")
    since = await db.fetchval("SELECT now() - make_interval(hours => $1)", hours)

    counts = await db.fetchrow(
        f"""
        SELECT count(*) FILTER (WHERE {REAL_DROPS}) AS drops,
               count(DISTINCT a.onu_id) FILTER (WHERE {REAL_DROPS}) AS onus,
               count(*) FILTER (WHERE a.kind = 'pon_fiber_cut') AS fiber_cuts,
               count(*) FILTER (WHERE a.kind = 'onu_offline' AND (a.command_id IS NOT NULL
                                OR a.maintenance_id IS NOT NULL)) AS planned
        FROM alarms a WHERE a.pon_id = $1 AND a.first_seen_at >= $2
        """, pon_id, since)
    causes = await db.fetch(
        f"""
        SELECT coalesce(a.details->>'cause', 'desconhecida') AS cause, count(*) AS count
        FROM alarms a WHERE a.pon_id = $1 AND a.first_seen_at >= $2 AND {REAL_DROPS}
        GROUP BY 1 ORDER BY 2 DESC, 1
        """, pon_id, since)
    step = "hour" if hours <= 48 else "day"
    timeline = await db.fetch(
        f"""
        SELECT b.at, count(a.id) AS drops
        FROM generate_series(date_trunc('{step}', $2::timestamptz), now(), interval '1 {step}') AS b(at)
        LEFT JOIN alarms a ON a.pon_id = $1 AND a.first_seen_at >= greatest(b.at, $2)
             AND a.first_seen_at < b.at + interval '1 {step}' AND {REAL_DROPS}
        GROUP BY b.at ORDER BY b.at
        """, pon_id, since)
    onus = await db.fetch(
        f"""
        SELECT n.id AS onu_id, n.onu_index, n.serial, n.online, n.rx_dbm,
               (SELECT c.name FROM customers c WHERE c.tenant_id = n.tenant_id AND c.onu_serial = n.serial
                LIMIT 1) AS customer_name,
               count(a.id) AS drops, max(a.first_seen_at) AS last_drop_at,
               (array_agg(a.details->>'cause' ORDER BY a.first_seen_at DESC))[1] AS last_cause,
               EXISTS (SELECT 1 FROM alarms f WHERE f.onu_id = n.id AND f.kind = 'onu_flapping'
                       AND f.status <> 'cleared') AS flapping
        FROM alarms a JOIN onus n ON n.id = a.onu_id
        WHERE a.pon_id = $1 AND a.first_seen_at >= $2 AND {REAL_DROPS}
        GROUP BY n.id ORDER BY count(a.id) DESC, max(a.first_seen_at) DESC LIMIT 15
        """, pon_id, since)
    verdict, ticket, diagnosis = (await _verdicts(db, [pon_id])).get(pon_id, (None, None, None))
    if verdict is None:
        verdict = "attention" if counts["drops"] else "stable"
    return PonHealth(
        pon_id=pon["id"], pon=pon["name"], olt_id=pon["olt_id"], olt_name=pon["olt_name"], hours=hours,
        verdict=verdict, diagnosis=diagnosis, ticket_id=ticket,
        onus_total=pon["total"], onus_online=pon["online"],
        drops=counts["drops"], onus_with_drops=counts["onus"], fiber_cuts=counts["fiber_cuts"], planned=counts["planned"],
        causes=[CauseCount(**dict(r)) for r in causes],
        timeline=[Bucket(**dict(r)) for r in timeline],
        onus=[OnuDrops(**dict(r)) for r in onus],
        rx_avg=round(pon["rx_avg"], 2) if pon["rx_avg"] is not None else None,
        rx_weak=pon["rx_weak"], rx_low=pon["rx_low"],
    )


@router.get("/pon-health", response_model=list[PonHealthItem],
            summary="PONs com problema (rompidas, instáveis ou com quedas), da pior para a melhor")
async def pon_health_list(
    user: User, db: TenantDb, hours: Hours = 24,
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
) -> list[PonHealthItem]:
    rows = await db.fetch(
        f"""
        WITH drops AS (
            SELECT a.pon_id, count(*) AS drops, count(DISTINCT a.onu_id) AS onus,
                   mode() WITHIN GROUP (ORDER BY a.details->>'cause') AS top_cause
            FROM alarms a WHERE a.first_seen_at >= now() - make_interval(hours => $1) AND {REAL_DROPS}
            GROUP BY a.pon_id
        ), flagged AS (
            SELECT DISTINCT pon_id FROM alarms WHERE status <> 'cleared'
              AND kind IN ('pon_fiber_cut', 'pon_unstable', 'onu_flapping')
        )
        SELECT p.id AS pon_id, p.name AS pon, o.id AS olt_id, o.name AS olt_name,
               coalesce(d.drops, 0) AS drops, coalesce(d.onus, 0) AS onus_with_drops, d.top_cause,
               (SELECT count(*) FROM onus n WHERE n.pon_id = p.id AND n.online IS FALSE) AS onus_offline
        FROM pon_ports p JOIN olts o ON o.id = p.olt_id
        LEFT JOIN drops d ON d.pon_id = p.id
        WHERE d.pon_id IS NOT NULL OR p.id IN (SELECT pon_id FROM flagged)
        """, hours)
    verdicts = await _verdicts(db, [r["pon_id"] for r in rows])
    items = [PonHealthItem(**dict(r), verdict=verdicts.get(r["pon_id"], ("attention",))[0]) for r in rows]
    items.sort(key=lambda i: (VERDICT_ORDER[i.verdict], -i.drops, i.olt_name, i.pon))
    return items[:limit]
