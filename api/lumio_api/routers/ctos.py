"""CTOs (caixas de terminação óptica): ocupação das portas, estado, caminho de rede e
viabilidade (onde dá para ligar um cliente novo)."""

from __future__ import annotations

import csv
import io
import logging
import re
import time
import unicodedata
from collections import OrderedDict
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
    precise: bool = False        # achou o número da casa (senão o ponto é a rua/bairro)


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


def cto_state(used: int, online: int, offline: int, ticket_id) -> str:
    if used == 0 or online + offline == 0:
        return "down" if ticket_id else "empty"
    if online == 0 or ticket_id:
        return "down"
    return "partial" if offline else "ok"


def to_cto(row: asyncpg.Record, cls: type[CtoOut] = CtoOut, **extra) -> CtoOut:
    used = row["used"]
    state = cto_state(used, row["online"], row["offline"], row["ticket_id"])
    fields = {k: row[k] for k in CtoOut.model_fields if k in row.keys()}
    return cls(**{**fields, "free": max(row["ports"] - used, 0), "state": state, **extra})


async def fetch_ctos(db: asyncpg.Connection) -> list[CtoOut]:
    return [to_cto(r) for r in await db.fetch(CTO_SELECT + CTO_GROUP + " ORDER BY lower(t.name)")]


class CtoTotals(BaseModel):
    ctos: int
    ports: int
    used: int
    full: int                    # sem porta livre
    down: int                    # todos sem serviço ou com rompimento aberto


class CtoPage(BaseModel):
    items: list[CtoOut]
    total: int
    totals: CtoTotals            # de todas as CTOs da busca, não só da página


@router.get("/ctos", response_model=list[CtoOut] | CtoPage, summary="CTOs com ocupação das portas e estado",
            description="Sem limit, todas (lista). Com limit, uma página: {items, total, totals}; a Way tem "
                        "27 mil CTOs, e a lista inteira passava de 9 MB.")
async def list_ctos(
    user: User, db: TenantDb,
    q: Annotated[str | None, Query(max_length=100, description="nome ou endereço")] = None,
    olt_id: UUID | None = None,
    limit: Annotated[int | None, Query(ge=1, le=500)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[CtoOut] | CtoPage:
    where, args = [], []
    if q:
        args.append(f"%{q.strip().lower()}%")
        where.append(f"(lower(t.name) LIKE ${len(args)} OR lower(coalesce(t.address, '')) LIKE ${len(args)})")
    if olt_id:
        args.append(olt_id)
        where.append(f"t.olt_id = ${len(args)}")
    cond = (" WHERE " + " AND ".join(where)) if where else ""
    if limit is None:
        return [to_cto(r) for r in await db.fetch(CTO_SELECT + cond + CTO_GROUP + " ORDER BY lower(t.name)", *args)]
    # a página: primeiro os ids (rápido, sem juntar clientes), depois a ocupação só deles
    n = len(args)
    ids = [r["id"] for r in await db.fetch(
        f"SELECT t.id FROM ctos t{cond} ORDER BY lower(t.name), t.id LIMIT ${n + 1} OFFSET ${n + 2}", *args, limit, offset)]
    rows = await db.fetch(CTO_SELECT + " WHERE t.id = ANY($1::uuid[])" + CTO_GROUP + " ORDER BY lower(t.name), t.id", ids)
    totals = await db.fetchrow(f"""
        SELECT count(*) AS ctos, coalesce(sum(ports), 0) AS ports, coalesce(sum(used), 0) AS used,
               count(*) FILTER (WHERE used >= ports) AS full,
               count(*) FILTER (WHERE ticket_id IS NOT NULL OR (online = 0 AND offline > 0)) AS down
        FROM ({CTO_SELECT}{cond}{CTO_GROUP}) x""", *args)
    return CtoPage(items=[to_cto(r) for r in rows], total=totals["ctos"], totals=CtoTotals(**dict(totals)))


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
VIACEP = "https://viacep.com.br/ws/{cep}/json/"
UA = {"User-Agent": "Lumio/0.3 (monitoramento de redes GPON)"}
REGION_MARGIN = 0.05            # ~5 km em volta da rede do provedor
FAR_DEG = 0.9                   # ~100 km: além disso, não é endereço de cliente deste provedor

# abreviações comuns em endereço (o OpenStreetMap só conhece o nome por extenso)
ABBREV = [(re.compile(rf"(?<![\w]){a}\.?(?=\s)", re.I), full) for a, full in [
    (r"av", "Avenida"), (r"r", "Rua"), (r"al", "Alameda"), (r"tv|trav", "Travessa"), (r"p[cç]a?", "Praça"),
    (r"rod", "Rodovia"), (r"est", "Estrada"), (r"dr", "Doutor"), (r"prof", "Professor"), (r"cel", "Coronel"),
    (r"pres", "Presidente"), (r"gal|gen", "General"), (r"sta", "Santa"), (r"sto", "Santo"), (r"jd", "Jardim"),
    (r"vl", "Vila"), (r"pq", "Parque")]]
NUMBER_MARK = re.compile(r"\b(n[º°o]\.?|n[uú]mero)\s*", re.I)
CEP = re.compile(r"\b(\d{5})-?(\d{3})\b")
HOUSE = re.compile(r"(?<![\d-])(\d{1,5})(?![\d-])")
_cache: OrderedDict[tuple, tuple[float, list[GeoResult]]] = OrderedDict()   # o Nominatim pede cache
CACHE_TTL_S, CACHE_MAX = 86_400, 500


def normalize_address(q: str) -> str:
    q = NUMBER_MARK.sub("", " ".join(q.split()))
    for rx, full in ABBREV:
        q = rx.sub(full, q)
    return q


def _label(r: dict) -> tuple[str, bool]:
    a = r.get("address") or {}
    road = a.get("road") or a.get("pedestrian") or a.get("square")
    if not road:
        return r.get("display_name", ""), False
    street = f"{road}, {a['house_number']}" if a.get("house_number") else road
    district = a.get("suburb") or a.get("neighbourhood") or a.get("city_district") or a.get("quarter")
    city = a.get("city") or a.get("town") or a.get("village") or a.get("municipality")
    uf = (a.get("ISO3166-2-lvl4") or "").removeprefix("BR-")
    place = f"{city}/{uf}" if city and uf else city or uf
    return " · ".join(x for x in (street, district, place) if x), bool(a.get("house_number"))


async def _region(db: asyncpg.Connection) -> tuple[tuple[float, float, float, float] | None, str | None]:
    """Onde fica a rede do provedor (CTOs e clientes) e a cidade mais comum dos clientes."""
    box = await db.fetchrow(
        "SELECT min(lat) a, max(lat) b, min(lon) c, max(lon) d FROM "
        "(SELECT lat, lon FROM ctos UNION ALL SELECT lat, lon FROM customers WHERE lat IS NOT NULL) x")
    city = await db.fetchval("SELECT city FROM customers WHERE city IS NOT NULL AND city <> '' "
                             "GROUP BY city ORDER BY count(*) DESC LIMIT 1")
    if box["a"] is None:
        return None, city
    m = REGION_MARGIN
    return (box["c"] - m, box["b"] + m, box["d"] + m, box["a"] - m), city    # viewbox: oeste, norte, leste, sul


@router.get("/geocode", response_model=list[GeoResult], summary="Procura um endereço (OpenStreetMap) para a viabilidade")
async def geocode(
    user: User, db: TenantDb, request: Request,
    q: Annotated[str, Query(min_length=3, max_length=200, description="endereço ou CEP")],
) -> list[GeoResult]:
    """Procura primeiro perto da rede do provedor (e na cidade dos clientes), depois no Brasil.
    Aceita abreviações (Av., R., Pça.) e CEP (pelo ViaCEP, mantendo o número digitado)."""
    transport = getattr(request.app.state, "geo_transport", None)      # testes: serviço falso
    region, city = await _region(db)
    text = normalize_address(q)
    key = (region, city, text.lower())
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_TTL_S:
        return hit[1]
    try:
        async with httpx.AsyncClient(timeout=8, transport=transport, headers=UA) as http:
            if m := CEP.search(text):
                number = HOUSE.search(CEP.sub(" ", text))
                resp = await http.get(VIACEP.format(cep=m.group(1) + m.group(2)))
                cep = resp.json() if resp.status_code == 200 else {}
                if not cep or cep.get("erro"):
                    return []
                parts = [cep.get("logradouro"), number and number.group(1), cep.get("localidade"), cep.get("uf")]
                text = ", ".join(x for x in parts if x)

            async def search(query: str, bounded: bool) -> list[dict]:
                params = {"q": query, "format": "jsonv2", "countrycodes": "br", "limit": 8, "addressdetails": 1,
                          "accept-language": "pt-BR"}
                if region:
                    params["viewbox"] = ",".join(f"{v:.5f}" for v in region)
                    if bounded:
                        params["bounded"] = 1
                r = await http.get(NOMINATIM, params=params)
                if r.status_code != 200:
                    raise httpx.HTTPStatusError(str(r.status_code), request=r.request, response=r)
                return r.json()

            rows = await search(text, bounded=True) if region else []
            if not rows and city and city.lower() not in text.lower():
                rows = await search(f"{text}, {city}", bounded=False)
            if not rows:
                rows = await search(text, bounded=False)
                if region:                      # no Brasil todo: só o que fica a até ~100 km da rede
                    w, n, e, so = region
                    clat, clon = (n + so) / 2, (w + e) / 2
                    rows = [r for r in rows if abs(float(r["lat"]) - clat) < FAR_DEG and abs(float(r["lon"]) - clon) < FAR_DEG]
    except (httpx.HTTPError, ValueError) as e:
        log.warning("geocodificação falhou: %s", type(e).__name__)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "busca de endereço fora do ar; clique no mapa")

    out: list[GeoResult] = []
    seen: set[str] = set()
    for r in rows:
        label, precise = _label(r)
        if label in seen:                       # trechos da mesma rua vêm repetidos
            continue
        seen.add(label)
        out.append(GeoResult(label=label, lat=float(r["lat"]), lon=float(r["lon"]), precise=precise))
    out.sort(key=lambda g: not g.precise)       # com o número primeiro (sort estável mantém a ordem do resto)
    out = out[:5]
    _cache[key] = (time.monotonic(), out)
    while len(_cache) > CACHE_MAX:
        _cache.popitem(last=False)
    return out
