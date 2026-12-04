"""Mapa de calor da rede: onde mais cai, onde o sinal está fraco e onde as CTOs
estão cheias. Cada camada devolve pontos com peso (0 a 1, para a mancha) e os
pontos críticos (CTO ou PON) para agir."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel

from ..deps import TenantDb, User
from .ctos import fetch_ctos

router = APIRouter(tags=["clientes e mapa"])

Layer = Literal["outages", "signal", "occupancy"]

# sinal: -22 dBm ou melhor não esquenta; -28 dBm (já abaixo do alarme de -27) é o máximo
SIGNAL_GOOD_DBM = -22.0
SIGNAL_BAD_DBM = -28.0


class HeatPoint(BaseModel):
    lat: float
    lon: float
    weight: float                # 0 a 1


class Hotspot(BaseModel):
    label: str                   # "CTO CTO-ZS-004" ou "HW - PARATI · PON 0/1/1"
    lat: float
    lon: float
    value: float                 # quedas, dBm médio ou % de ocupação (conforme a camada)
    detail: str
    cto_id: str | None = None


class HeatOut(BaseModel):
    layer: Layer
    days: int
    points: list[HeatPoint]
    hotspots: list[Hotspot]
    total: int                   # quedas no período / clientes com sinal fraco / CTOs cheias


def _group_key(r) -> tuple[str, str | None]:
    """Agrupa pela CTO; sem CTO, pela PON."""
    if r["cto_name"]:
        return f"CTO {r['cto_name']}", str(r["cto_id"])
    if r["olt_name"]:
        return f"{r['olt_name']} · PON {r['pon']}", None
    return "sem OLT identificada", None


def _centroid(items: list) -> tuple[float, float]:
    return sum(i["lat"] for i in items) / len(items), sum(i["lon"] for i in items) / len(items)


OUTAGES_SQL = """
    SELECT coalesce(c.lat, t.lat) AS lat, coalesce(c.lon, t.lon) AS lon, c.cto_id, t.name AS cto_name,
           o.name AS olt_name, p.name AS pon, count(a.id) AS drops,
           coalesce(sum(extract(epoch FROM coalesce(a.cleared_at, now()) - a.created_at)) / 60, 0) AS minutes
    FROM customers c
    JOIN onus n ON n.tenant_id = c.tenant_id AND n.serial = c.onu_serial
    JOIN olts o ON o.id = n.olt_id
    JOIN pon_ports p ON p.id = n.pon_id
    LEFT JOIN ctos t ON t.id = c.cto_id
    JOIN alarms a ON a.onu_id = n.id AND a.kind = 'onu_offline'
                 AND a.created_at > now() - make_interval(days => $1)
                 AND a.command_id IS NULL AND a.maintenance_id IS NULL      -- quedas planejadas não contam
    WHERE coalesce(c.lat, t.lat) IS NOT NULL      -- sem coordenada do cliente, usa a da CTO dele
    GROUP BY c.id, t.name, t.lat, t.lon, o.name, p.name
"""

SIGNAL_SQL = """
    SELECT coalesce(c.lat, t.lat) AS lat, coalesce(c.lon, t.lon) AS lon, c.cto_id, t.name AS cto_name,
           o.name AS olt_name, p.name AS pon, n.rx_dbm
    FROM customers c
    JOIN onus n ON n.tenant_id = c.tenant_id AND n.serial = c.onu_serial
    JOIN olts o ON o.id = n.olt_id
    JOIN pon_ports p ON p.id = n.pon_id
    LEFT JOIN ctos t ON t.id = c.cto_id
    WHERE coalesce(c.lat, t.lat) IS NOT NULL      -- sem coordenada do cliente, usa a da CTO dele
      AND n.online AND n.rx_dbm IS NOT NULL
"""


@router.get("/map/heat", response_model=HeatOut, summary="Mapa de calor: quedas, sinal fraco ou ocupação das CTOs")
async def heatmap(
    user: User, db: TenantDb,
    layer: Layer = "outages",
    days: Annotated[int, Query(ge=1, le=90, description="período das quedas")] = 7,
) -> HeatOut:
    if layer == "outages":
        rows = await db.fetch(OUTAGES_SQL, days)
        top = max((r["drops"] for r in rows), default=1)
        points = [HeatPoint(lat=r["lat"], lon=r["lon"], weight=r["drops"] / top) for r in rows]
        groups: dict[tuple[str, str | None], list] = defaultdict(list)
        for r in rows:
            groups[_group_key(r)].append(r)
        hotspots = []
        for (label, cto_id), items in groups.items():
            drops = sum(i["drops"] for i in items)
            hours = sum(i["minutes"] for i in items) / 60
            lat, lon = _centroid(items)
            hotspots.append(Hotspot(label=label, lat=lat, lon=lon, value=drops, cto_id=cto_id,
                                    detail=f"{drops} quedas · {len(items)} clientes · "
                                           f"{hours:.1f} h sem serviço".replace(".", ",")))
        hotspots.sort(key=lambda h: -h.value)
        return HeatOut(layer=layer, days=days, points=points, hotspots=hotspots[:8],
                       total=sum(r["drops"] for r in rows))

    if layer == "signal":
        rows = await db.fetch(SIGNAL_SQL)
        span = SIGNAL_GOOD_DBM - SIGNAL_BAD_DBM
        weak = [(r, min(1.0, (SIGNAL_GOOD_DBM - r["rx_dbm"]) / span)) for r in rows if r["rx_dbm"] < SIGNAL_GOOD_DBM]
        points = [HeatPoint(lat=r["lat"], lon=r["lon"], weight=w) for r, w in weak]
        groups = defaultdict(list)
        for r in rows:
            groups[_group_key(r)].append(r)
        hotspots = []
        for (label, cto_id), items in groups.items():
            avg = sum(i["rx_dbm"] for i in items) / len(items)
            n_weak = sum(1 for i in items if i["rx_dbm"] < SIGNAL_GOOD_DBM)
            if not n_weak:
                continue
            lat, lon = _centroid(items)
            hotspots.append(Hotspot(label=label, lat=lat, lon=lon, value=round(avg, 2), cto_id=cto_id,
                                    detail=f"média {avg:.1f} dBm · {n_weak} de {len(items)} clientes abaixo de "
                                           f"{SIGNAL_GOOD_DBM:.0f} dBm".replace(".", ",")))
        hotspots.sort(key=lambda h: h.value)
        return HeatOut(layer=layer, days=days, points=points, hotspots=hotspots[:8], total=len(weak))

    ctos = await fetch_ctos(db)
    points = [HeatPoint(lat=t.lat, lon=t.lon, weight=min(1.0, t.used / t.ports)) for t in ctos if t.used]
    ranked = sorted(ctos, key=lambda t: (-(t.used / t.ports), t.free))
    hotspots = [Hotspot(label=f"CTO {t.name}", lat=t.lat, lon=t.lon, value=round(100 * t.used / t.ports),
                        cto_id=str(t.id), detail=f"{t.used}/{t.ports} portas · {t.free} livres")
                for t in ranked if t.used][:8]
    return HeatOut(layer=layer, days=days, points=points, hotspots=hotspots, total=sum(1 for t in ctos if t.free == 0))


# ------------------------------------------------------------------ linha do tempo
TIMELINE_LIMIT = 5000


class Outage(BaseModel):
    customer_id: str
    start: datetime
    end: datetime | None         # ainda sem serviço
    planned: bool                # reinício pedido na Lumio ou manutenção


class TimelineOut(BaseModel):
    start: datetime
    end: datetime
    outages: list[Outage]
    truncated: bool              # mais quedas do que o limite: só as primeiras vieram


@router.get("/map/timeline", response_model=TimelineOut,
            summary="Linha do tempo: quando cada cliente ficou sem serviço na janela")
async def timeline(
    user: User, db: TenantDb,
    hours: Annotated[int, Query(ge=1, le=168, description="tamanho da janela, até agora")] = 24,
) -> TimelineOut:
    end = await db.fetchval("SELECT now()")
    start = end - timedelta(hours=hours)
    rows = await db.fetch(
        """
        SELECT c.id AS customer_id, a.created_at AS start, a.cleared_at AS "end",
               (a.command_id IS NOT NULL OR a.maintenance_id IS NOT NULL) AS planned
        FROM alarms a
        JOIN onus n ON n.id = a.onu_id
        JOIN customers c ON c.tenant_id = n.tenant_id AND c.onu_serial = n.serial
        WHERE a.kind = 'onu_offline' AND a.created_at <= $2 AND coalesce(a.cleared_at, $2) > $1
        ORDER BY a.created_at
        LIMIT $3
        """, start, end, TIMELINE_LIMIT + 1)
    return TimelineOut(start=start, end=end, truncated=len(rows) > TIMELINE_LIMIT,
                       outages=[Outage(customer_id=str(r["customer_id"]), start=r["start"], end=r["end"],
                                       planned=r["planned"]) for r in rows[:TIMELINE_LIMIT]])
