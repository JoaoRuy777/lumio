"""CTOs (caixas de terminação óptica): ocupação das portas, estado, caminho de rede e
viabilidade (onde dá para ligar um cliente novo)."""

from __future__ import annotations

import csv
import io
import logging
import unicodedata
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

import asyncpg
import httpx
from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field

from ..audit import audit
from ..deps import Admin, TenantDb, User

log = logging.getLogger("lumio_api.ctos")
router = APIRouter(tags=["CTOs e viabilidade"])

CtoState = Literal["ok", "partial", "down", "empty"]
DROP_MAX_M = 300            # alcance usual de um drop (cabo da CTO até a casa do cliente)
NEARBY_MAX_M = 2000         # CTOs listadas na viabilidade (as mais próximas, até essa distância)


class CtoOut(BaseModel):
    id: UUID
    name: str
    olt_id: UUID | None
    olt_name: str | None
    pon: str | None
    pon_id: UUID | None          # None: a PON ainda não foi descoberta na OLT
    splitter: str | None
    ports: int
    used: int                    # clientes ligados
    free: int
    online: int
    offline: int
    state: CtoState              # ok | partial (parte sem serviço) | down (todos sem serviço) | empty
    lat: float
    lon: float
    address: str | None
    notes: str | None
    ticket_id: UUID | None       # rompimento aberto na PON da CTO


class CtoPort(BaseModel):
    port: int
    customer_id: UUID | None
    customer_name: str | None
    serial: str | None
    onu_id: UUID | None
    state: str | None            # o mesmo estado do cliente (online, offline, low...)


class CtoClient(BaseModel):
    """Cliente ligado na CTO, com o sinal e o estado atuais da ONU."""
    id: UUID
    name: str
    code: str | None
    phone: str | None
    address: str | None
    plan: str | None
    lat: float | None
    lon: float | None
    port: int | None
    serial: str
    onu_id: UUID | None
    onu_index: int | None
    state: str                   # online, trend, low, offline, unknown
    rx_dbm: float | None
    tx_dbm: float | None
    last_seen_at: datetime | None    # última leitura da ONU
    last_change_at: datetime | None  # desde quando está online/offline
    drops_7d: int                    # quedas reais (sem reinício pedido nem manutenção) em 7 dias
    last_cause: str | None           # causa da última queda, informada pela OLT
    ticket_id: UUID | None


class CtoDetail(CtoOut):
    port_map: list[CtoPort]
    without_port: list[CtoPort]  # clientes da CTO sem porta informada
    clients: list[CtoClient]     # todos os clientes da CTO, por porta


class CtoNear(CtoOut):
    distance_m: int
    in_range: bool               # dentro do alcance do drop


class Viability(BaseModel):
    lat: float
    lon: float
    radius_m: int
    viable: bool                 # há CTO com porta livre dentro do alcance
    best: CtoNear | None         # a mais próxima com porta livre no alcance
    nearby: list[CtoNear]


class GeoResult(BaseModel):
    label: str
    lat: float
    lon: float


class CtoImportIn(BaseModel):
    csv: str = Field(min_length=1, max_length=2_000_000)


class CtoImportResult(BaseModel):
    created: int
    updated: int
    unmatched_olts: int          # CTOs com OLT que não está cadastrada (ficam sem OLT)
    errors: list[dict]


CTO_SELECT = """
    SELECT t.*, o.name AS olt_name, p.id AS pon_id,
           count(c.id) AS used,
           count(c.id) FILTER (WHERE n.online) AS online,
           count(c.id) FILTER (WHERE n.online IS FALSE) AS offline,
           (SELECT coalesce(a.parent_id, a.id) FROM alarms a
             WHERE a.pon_id = p.id AND a.kind = 'pon_fiber_cut' AND a.status <> 'cleared'
             ORDER BY a.created_at DESC LIMIT 1) AS ticket_id
    FROM ctos t
    LEFT JOIN olts o ON o.id = t.olt_id
    LEFT JOIN pon_ports p ON p.olt_id = t.olt_id AND p.name = t.pon
    LEFT JOIN customers c ON c.cto_id = t.id
    LEFT JOIN onus n ON n.tenant_id = c.tenant_id AND n.serial = c.onu_serial
"""
CTO_GROUP = " GROUP BY t.id, o.name, p.id"


def to_cto(row: asyncpg.Record, cls: type[CtoOut] = CtoOut, **extra) -> CtoOut:
    used, online, offline = row["used"], row["online"], row["offline"]
    if used == 0 or online + offline == 0:
        state = "down" if row["ticket_id"] else "empty"
    elif online == 0 or row["ticket_id"]:
        state = "down"
    elif offline:
        state = "partial"
    else:
        state = "ok"
    fields = {k: row[k] for k in CtoOut.model_fields if k in row.keys()}
    return cls(**{**fields, "free": max(row["ports"] - used, 0), "state": state, **extra})


async def fetch_ctos(db: asyncpg.Connection) -> list[CtoOut]:
    return [to_cto(r) for r in await db.fetch(CTO_SELECT + CTO_GROUP + " ORDER BY lower(t.name)")]


@router.get("/ctos", response_model=list[CtoOut], summary="CTOs com ocupação das portas e estado")
async def list_ctos(
    user: User, db: TenantDb,
    q: Annotated[str | None, Query(max_length=100, description="nome ou endereço")] = None,
    olt_id: UUID | None = None,
) -> list[CtoOut]:
    where, args = [], []
    if q:
        args.append(f"%{q.strip().lower()}%")
        where.append(f"(lower(t.name) LIKE ${len(args)} OR lower(coalesce(t.address, '')) LIKE ${len(args)})")
    if olt_id:
        args.append(olt_id)
        where.append(f"t.olt_id = ${len(args)}")
    cond = (" WHERE " + " AND ".join(where)) if where else ""
    return [to_cto(r) for r in await db.fetch(CTO_SELECT + cond + CTO_GROUP + " ORDER BY lower(t.name)", *args)]


@router.get("/ctos/{cto_id}", response_model=CtoDetail, summary="Uma CTO, porta a porta")
async def get_cto(cto_id: UUID, user: User, db: TenantDb) -> CtoDetail:
    from .customers import CUSTOMER_SELECT
    from .pon_health import REAL_DROPS
    row = await db.fetchrow(CTO_SELECT + " WHERE t.id = $1" + CTO_GROUP, cto_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "CTO não encontrada")
    clients = await db.fetch(
        f"""
        SELECT x.*, n.tx_dbm, n.last_seen_at, n.last_change_at,
               coalesce(d.drops, 0) AS drops_7d, d.last_cause
        FROM ({CUSTOMER_SELECT}) x
        LEFT JOIN onus n ON n.id = x.onu_id
        LEFT JOIN LATERAL (
            SELECT count(*) AS drops,
                   (array_agg(a.details->>'cause' ORDER BY a.first_seen_at DESC))[1] AS last_cause
            FROM alarms a
            WHERE a.onu_id = x.onu_id AND a.first_seen_at >= now() - interval '7 days' AND {REAL_DROPS}
        ) d ON true
        WHERE x.cto_id = $1 ORDER BY x.cto_port NULLS LAST, x.name
        """, cto_id)

    def port(n: int | None, c) -> CtoPort:
        return CtoPort(port=n or 0, customer_id=c and c["id"], customer_name=c and c["name"],
                       serial=c and c["serial"], onu_id=c and c["onu_id"], state=c and c["state"])

    by_port = {c["cto_port"]: c for c in clients if c["cto_port"] and c["cto_port"] <= row["ports"]}
    return to_cto(row, CtoDetail,
                  port_map=[port(n, by_port.get(n)) for n in range(1, row["ports"] + 1)],
                  without_port=[port(c["cto_port"], c) for c in clients
                                if not c["cto_port"] or c["cto_port"] > row["ports"]],
                  clients=[CtoClient(**{**{k: c[k] for k in CtoClient.model_fields if k in c.keys()},
                                        "port": c["cto_port"]}) for c in clients])


@router.delete("/ctos/{cto_id}", status_code=status.HTTP_204_NO_CONTENT,
               summary="Remove a CTO (os clientes dela ficam sem CTO)")
async def delete_cto(cto_id: UUID, user: Admin, db: TenantDb, request: Request) -> Response:
    await db.execute("UPDATE customers SET cto_port = NULL WHERE cto_id = $1", cto_id)
    gone = await db.fetchval("DELETE FROM ctos WHERE id = $1 RETURNING name", cto_id)
    if gone is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "CTO não encontrada")
    await audit(db, user.tenant_id, user.user_id, "cto.delete", request=request, target_type="cto",
                target_id=cto_id, label=gone)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------------ importação

COLUMNS = {
    "name": ("nome", "name", "cto", "identificacao"),
    "olt": ("olt",),
    "pon": ("pon", "porta_pon"),
    "splitter": ("splitter", "divisor"),
    "ports": ("portas", "ports", "capacidade"),
    "lat": ("latitude", "lat"),
    "lon": ("longitude", "lon", "lng"),
    "address": ("endereco", "address", "local"),
    "notes": ("observacoes", "observacao", "notes", "obs"),
}


def _norm(header: str) -> str:
    ascii_ = unicodedata.normalize("NFKD", header).encode("ascii", "ignore").decode()
    return ascii_.strip().lower().replace(" ", "_")


def _float(value: str, lo: float, hi: float, what: str) -> float:
    try:
        v = float(value.strip().replace(",", "."))
    except ValueError:
        raise ValueError(f"{what} inválida: {value or '(vazia)'}")
    if not lo <= v <= hi:
        raise ValueError(f"{what} fora do intervalo: {value}")
    return v


def _ports(value: str, splitter: str | None) -> int:
    """Portas: a coluna "portas" ou, sem ela, o splitter (1:8 -> 8)."""
    raw = value.strip() or (splitter.split(":")[-1].strip() if splitter and ":" in splitter else "8")
    try:
        n = int(raw)
    except ValueError:
        raise ValueError(f"número de portas inválido: {raw}")
    if not 1 <= n <= 128:
        raise ValueError(f"número de portas fora do intervalo (1 a 128): {n}")
    return n


def parse_cto_csv(text: str) -> tuple[list[tuple[int, dict]], list[dict]]:
    text = text.lstrip("﻿")
    first = text.split("\n", 1)[0]
    reader = csv.reader(io.StringIO(text), delimiter=";" if first.count(";") > first.count(",") else ",")
    header = next(reader, None)
    if not header:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "arquivo vazio")
    index: dict[str, int] = {}
    for i, h in enumerate(header):
        for field, aliases in COLUMNS.items():
            if _norm(h) in aliases and field not in index:
                index[field] = i
    if not {"name", "lat", "lon"} <= index.keys():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            "o CSV precisa das colunas nome, latitude e longitude (veja o modelo na tela de CTOs)")
    rows, errors = [], []
    for line, cells in enumerate(reader, start=2):
        if not any(c.strip() for c in cells):
            continue
        get = lambda f: cells[index[f]].strip() if f in index and index[f] < len(cells) else ""  # noqa: E731
        try:
            name = get("name")
            if not name:
                raise ValueError("o nome da CTO é obrigatório")
            splitter = get("splitter")[:20] or None
            rows.append((line, {
                "name": name[:60], "olt": get("olt") or None, "pon": get("pon")[:30] or None, "splitter": splitter,
                "ports": _ports(get("ports"), splitter), "lat": _float(get("lat"), -90, 90, "latitude"),
                "lon": _float(get("lon"), -180, 180, "longitude"), "address": get("address")[:200] or None,
                "notes": get("notes")[:500] or None,
            }))
        except ValueError as e:
            errors.append({"line": line, "error": str(e)})
    if len(rows) > 20_000:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "máximo de 20 mil CTOs por arquivo")
    return rows, errors


@router.post("/ctos/import", response_model=CtoImportResult,
             summary="Importa CTOs de um CSV (nome;olt;pon;splitter;portas;latitude;longitude;endereco)")
async def import_ctos(body: CtoImportIn, user: Admin, db: TenantDb, request: Request) -> CtoImportResult:
    rows, errors = parse_cto_csv(body.csv)
    olts = {r["name"].lower(): r["id"] for r in await db.fetch("SELECT id, name FROM olts")}
    created = updated = unmatched = 0
    for _, r in rows:
        olt_id = olts.get(r["olt"].lower()) if r["olt"] else None
        unmatched += bool(r["olt"]) and olt_id is None
        inserted = await db.fetchval(
            """
            INSERT INTO ctos (tenant_id, name, olt_id, pon, splitter, ports, lat, lon, address, notes)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
            ON CONFLICT (tenant_id, name) DO UPDATE SET
                olt_id = EXCLUDED.olt_id, pon = EXCLUDED.pon, splitter = EXCLUDED.splitter, ports = EXCLUDED.ports,
                lat = EXCLUDED.lat, lon = EXCLUDED.lon, address = EXCLUDED.address, notes = EXCLUDED.notes,
                updated_at = now()
            RETURNING (xmax = 0)
            """, user.tenant_id, r["name"], olt_id, r["pon"], r["splitter"], r["ports"], r["lat"], r["lon"],
            r["address"], r["notes"])
        created += inserted
        updated += not inserted
    await audit(db, user.tenant_id, user.user_id, "cto.import", request=request, target_type="cto",
                label="importação CSV", details={"created": created, "updated": updated, "errors": len(errors)})
    return CtoImportResult(created=created, updated=updated, unmatched_olts=unmatched, errors=errors[:100])


# ------------------------------------------------------------------ viabilidade

# distância em metros (haversine) da CTO até ($1, $2)
DISTANCE_SQL = ("6371000 * 2 * asin(sqrt(power(sin(radians(x.lat - $1::float8) / 2), 2) + "
                "cos(radians($1::float8)) * cos(radians(x.lat)) * power(sin(radians(x.lon - $2::float8) / 2), 2)))")


@router.get("/viability", response_model=Viability,
            summary="Dá para ligar um cliente neste ponto? CTOs mais próximas com porta livre")
async def viability(
    user: User, db: TenantDb,
    lat: Annotated[float, Query(ge=-90, le=90)],
    lon: Annotated[float, Query(ge=-180, le=180)],
    radius_m: Annotated[int, Query(ge=50, le=2000, description="alcance do drop")] = DROP_MAX_M,
) -> Viability:
    # caixa de busca em graus antes da conta exata (usa só as CTOs da região)
    dlat = NEARBY_MAX_M / 111_000
    rows = await db.fetch(
        f"SELECT * FROM (SELECT x.*, {DISTANCE_SQL} AS distance_m "
        f"FROM ({CTO_SELECT} WHERE t.lat BETWEEN $1::float8 - $3::float8 AND $1::float8 + $3::float8 "
        f"AND t.lon BETWEEN $2::float8 - $4::float8 AND $2::float8 + $4::float8{CTO_GROUP}) x) y "
        f"WHERE distance_m <= $5::float8 ORDER BY distance_m LIMIT 8",
        lat, lon, dlat, dlat * 1.2, NEARBY_MAX_M)
    nearby = [to_cto(r, CtoNear, distance_m=round(r["distance_m"]), in_range=r["distance_m"] <= radius_m)
              for r in rows]
    best = next((c for c in nearby if c.in_range and c.free > 0), None)
    return Viability(lat=lat, lon=lon, radius_m=radius_m, viable=best is not None, best=best, nearby=nearby)


NOMINATIM = "https://nominatim.openstreetmap.org/search"


@router.get("/geocode", response_model=list[GeoResult], summary="Procura um endereço (OpenStreetMap) para a viabilidade")
async def geocode(
    user: User, request: Request,
    q: Annotated[str, Query(min_length=3, max_length=200)],
) -> list[GeoResult]:
    transport = getattr(request.app.state, "geo_transport", None)      # testes: serviço falso
    try:
        async with httpx.AsyncClient(timeout=8, transport=transport,
                                     headers={"User-Agent": "Lumio/0.3 (monitoramento de redes GPON)"}) as http:
            resp = await http.get(NOMINATIM, params={"q": q, "format": "jsonv2", "countrycodes": "br", "limit": 5,
                                                     "accept-language": "pt-BR"})
    except httpx.HTTPError as e:
        log.warning("geocodificação falhou: %s", type(e).__name__)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "busca de endereço fora do ar; clique no mapa")
    if resp.status_code != 200:
        log.warning("geocodificação: %s", resp.status_code)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "busca de endereço fora do ar; clique no mapa")
    return [GeoResult(label=r.get("display_name", ""), lat=float(r["lat"]), lon=float(r["lon"])) for r in resp.json()]
