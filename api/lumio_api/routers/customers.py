"""Clientes (importados por CSV, ligados à ONU pelo serial) e o mapa da rede."""

from __future__ import annotations

import csv
import io
import json
import re
import time
import unicodedata
from typing import Annotated, Literal
from uuid import UUID

import asyncpg
from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field

from .. import trend
from ..audit import audit
from ..deps import Admin, TenantDb, User, settings
from .ctos import CTO_GROUP, CTO_SELECT, cto_state

router = APIRouter(tags=["clientes e mapa"])

State = Literal["online", "offline", "low", "trend", "unknown"]


class CustomerOut(BaseModel):
    id: UUID
    code: str | None
    name: str
    phone: str | None
    address: str | None
    district: str | None
    city: str | None
    plan: str | None
    lat: float | None
    lon: float | None
    serial: str
    onu_id: UUID | None          # None: nenhuma ONU com esse serial (ainda)
    olt_id: UUID | None
    olt_name: str | None
    pon: str | None
    onu_index: int | None
    rx_dbm: float | None
    state: State
    ticket_id: UUID | None       # chamado aberto que afeta o cliente (o rompimento, se houver)
    cto_id: UUID | None = None   # caixa (CTO) e porta onde o drop do cliente está ligado
    cto_name: str | None = None
    cto_port: int | None = None


class CustomerPage(BaseModel):
    items: list[CustomerOut]
    total: int


class ImportIn(BaseModel):
    csv: str = Field(min_length=1, max_length=5_000_000)


class ImportError_(BaseModel):
    line: int
    error: str


class ImportResult(BaseModel):
    created: int
    updated: int
    unmatched: int               # clientes cujo serial não bate com nenhuma ONU coletada
    errors: list[ImportError_]


class MapOlt(BaseModel):
    id: UUID
    name: str
    lat: float | None
    lon: float | None
    located: bool                # False: posição estimada pelo centro dos clientes
    reachable: bool | None
    onus_total: int
    onus_online: int
    open_alarms: int


CUSTOMER_SELECT = """
    WITH open_tickets AS (
        SELECT DISTINCT ON (a.onu_id) a.onu_id, coalesce(a.parent_id, a.id) AS ticket_id
        FROM alarms a WHERE a.status <> 'cleared' AND a.onu_id IS NOT NULL
        ORDER BY a.onu_id, a.created_at DESC
    ), risk AS ({trend})
    SELECT c.*, c.onu_serial AS serial, n.id AS onu_id, n.olt_id, o.name AS olt_name, p.name AS pon, n.onu_index,
           n.rx_dbm, ot.ticket_id, t.name AS cto_name,
           CASE WHEN n.id IS NULL OR n.online IS NULL THEN 'unknown'
                WHEN NOT n.online THEN 'offline'
                WHEN n.rx_dbm < {limit} THEN 'low'
                WHEN risk.onu_id IS NOT NULL THEN 'trend'
                ELSE 'online' END AS state
    FROM customers c
    LEFT JOIN onus n ON n.tenant_id = c.tenant_id AND n.serial = c.onu_serial
    LEFT JOIN olts o ON o.id = n.olt_id
    LEFT JOIN pon_ports p ON p.id = n.pon_id
    LEFT JOIN open_tickets ot ON ot.onu_id = n.id
    LEFT JOIN risk ON risk.onu_id = n.id
    LEFT JOIN ctos t ON t.id = c.cto_id
""".format(trend=trend.TREND_SQL, limit=trend.RX_LIMIT_DBM)


def to_customer(row: asyncpg.Record) -> CustomerOut:
    return CustomerOut(**{k: row[k] for k in CustomerOut.model_fields})


@router.get("/customers", response_model=CustomerPage, summary="Clientes, com o estado da ONU de cada um")
async def list_customers(
    user: User, db: TenantDb,
    q: Annotated[str | None, Query(max_length=100, description="nome, código, serial, endereço ou bairro")] = None,
    state: State | None = None,
    olt_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> CustomerPage:
    where, args = [], []
    if q:
        args.append(f"%{q.strip().lower()}%")
        n = len(args)
        where.append(f"(lower(x.name) LIKE ${n} OR lower(coalesce(x.code, '')) LIKE ${n} OR lower(x.serial) LIKE ${n} "
                     f"OR lower(coalesce(x.address, '')) LIKE ${n} OR lower(coalesce(x.district, '')) LIKE ${n})")
    if olt_id:
        args.append(olt_id)
        where.append(f"x.olt_id = ${len(args)}")
    if state:
        args.append(state)
        where.append(f"x.state = ${len(args)}")
    base = f"SELECT * FROM ({CUSTOMER_SELECT}) x"
    cond = (" WHERE " + " AND ".join(where)) if where else ""
    total = await db.fetchval(f"SELECT count(*) FROM ({base}{cond}) y", *args)
    rows = await db.fetch(f"{base}{cond} ORDER BY lower(x.name) LIMIT {int(limit)} OFFSET {int(offset)}", *args)
    return CustomerPage(items=[to_customer(r) for r in rows], total=total)


@router.get("/onus/{onu_id}/customer", response_model=CustomerOut | None, summary="Cliente ligado à ONU")
async def onu_customer(onu_id: UUID, user: User, db: TenantDb) -> CustomerOut | None:
    row = await db.fetchrow(f"SELECT * FROM ({CUSTOMER_SELECT}) x WHERE x.onu_id = $1", onu_id)
    return to_customer(row) if row else None


# ------------------------------------------------------------------ importação

COLUMNS = {
    "serial": ("serial", "onu", "serial_onu", "onu_serial", "sn"),
    "name": ("nome", "name", "cliente", "nome_cliente"),
    "code": ("codigo", "code", "id_cliente", "contrato"),
    "phone": ("telefone", "phone", "celular", "fone"),
    "address": ("endereco", "address", "logradouro"),
    "district": ("bairro", "district"),
    "city": ("cidade", "city", "municipio"),
    "plan": ("plano", "plan"),
    "lat": ("latitude", "lat"),
    "lon": ("longitude", "lon", "lng"),
    "cto": ("cto", "caixa", "cto_nome", "nome_cto"),
    "cto_port": ("porta", "porta_cto", "cto_porta"),
    "opt_out": ("nao_enviar_whatsapp", "sem_whatsapp", "opt_out", "whatsapp_opt_out"),
}
YES = {"sim", "s", "1", "true", "x", "yes"}


def _norm(header: str) -> str:
    ascii_ = unicodedata.normalize("NFKD", header).encode("ascii", "ignore").decode()
    return ascii_.strip().lower().replace(" ", "_")


def _coord(value: str, lo: float, hi: float) -> float | None:
    if not value.strip():
        return None
    v = float(value.strip().replace(",", "."))
    if not lo <= v <= hi:
        raise ValueError(f"coordenada fora do intervalo: {value}")
    return v


def normalize_serial(raw: str) -> str:
    """'hwtc-1a2b3c4d' e '485754431A2B3C4D' -> 'HWTC1A2B3C4D' (como o coletor grava)."""
    s = re.sub(r"[^0-9A-Za-z]", "", raw).upper()
    if re.fullmatch(r"[0-9A-F]{16}", s):
        try:
            vendor = bytes.fromhex(s[:8]).decode("ascii")
        except UnicodeDecodeError:
            vendor = ""
        if re.fullmatch(r"[A-Z]{4}", vendor):
            s = vendor + s[8:]
    return s


def parse_csv(text: str) -> tuple[list[tuple[int, dict]], list[ImportError_], set[str]]:
    """Linhas válidas, erros e as colunas que o arquivo traz: de quem já existe, só essas
    mudam (as outras ficam como estão no cadastro). Nome só é obrigatório para cliente novo."""
    text = text.lstrip("﻿")
    first = text.split("\n", 1)[0]
    delimiter = ";" if first.count(";") > first.count(",") else ","
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    header = next(reader, None)
    if not header:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "arquivo vazio")
    index = {}
    for i, h in enumerate(header):
        for field, aliases in COLUMNS.items():
            if _norm(h) in aliases and field not in index:
                index[field] = i
    if "serial" not in index:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            "o CSV precisa da coluna serial (veja o modelo na tela de Clientes)")
    rows, errors = [], []
    for line_no, cells in enumerate(reader, start=2):
        if not any(c.strip() for c in cells):
            continue
        get = lambda f: cells[index[f]].strip() if f in index and index[f] < len(cells) else ""  # noqa: E731
        try:
            serial, name = normalize_serial(get("serial")), get("name")
            if not serial:
                raise ValueError("serial é obrigatório")
            rows.append((line_no, {
                "serial": serial, "name": name[:200] or None, "code": get("code") or None, "phone": get("phone") or None,
                "address": get("address") or None, "district": get("district") or None, "city": get("city") or None,
                "plan": get("plan") or None, "lat": _coord(get("lat"), -90, 90), "lon": _coord(get("lon"), -180, 180),
                "cto": get("cto") or None, "cto_port": _port(get("cto_port")),
                "opt_out": get("opt_out").lower() in YES,
            }))
        except ValueError as e:
            errors.append(ImportError_(line=line_no, error=str(e)))
    if len(rows) > 50_000:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "máximo de 50 mil clientes por arquivo")
    return rows, errors, set(index)


def _port(value: str) -> int | None:
    if not value.strip():
        return None
    try:
        port = int(value.strip())
    except ValueError:
        raise ValueError(f"porta da CTO inválida: {value}")
    if not 1 <= port <= 128:
        raise ValueError(f"porta da CTO fora do intervalo (1 a 128): {value}")
    return port


async def _link_ctos(db, rows: list[tuple[int, dict]], errors: list[ImportError_]) -> list[tuple[int, dict]]:
    """Troca o nome da CTO pelo id e confere a porta (existe na CTO e está livre). Linha com
    problema vai para os erros. Quem está no arquivo solta a porta antiga antes (assim dá para
    trocar dois clientes de porta no mesmo arquivo)."""
    ctos = {r["name"].lower(): r for r in await db.fetch("SELECT id, name, ports FROM ctos")}
    serials = [r["serial"] for _, r in rows]
    await db.execute("UPDATE customers SET cto_id = NULL, cto_port = NULL WHERE onu_serial = ANY($1::text[])", serials)
    taken = {(r["cto_id"], r["cto_port"]) for r in await db.fetch(
        "SELECT cto_id, cto_port FROM customers WHERE cto_id IS NOT NULL AND cto_port IS NOT NULL")}
    ok = []
    for line, r in rows:
        r["cto_id"] = None
        if r["cto"]:
            cto = ctos.get(r["cto"].lower())
            port = r["cto_port"]
            if cto is None:
                errors.append(ImportError_(line=line, error=f"CTO {r['cto']} não cadastrada (importe as CTOs antes)"))
                continue
            if port is not None and port > cto["ports"]:
                errors.append(ImportError_(line=line, error=f"a CTO {cto['name']} tem {cto['ports']} portas (porta {port})"))
                continue
            if port is not None and (cto["id"], port) in taken:
                errors.append(ImportError_(line=line, error=f"porta {port} da CTO {cto['name']} já está ocupada"))
                continue
            r["cto_id"] = cto["id"]
            if port is not None:
                taken.add((cto["id"], port))
        else:
            r["cto_port"] = None
        ok.append((line, r))
    return ok


@router.post("/customers/import", response_model=ImportResult,
             summary="Importa clientes de um CSV (serial;nome;telefone;endereco;bairro;cidade;plano;latitude;longitude)")
async def import_customers(body: ImportIn, user: Admin, db: TenantDb, request: Request) -> ImportResult:
    rows, errors, present = parse_csv(body.csv)
    existing = {r["onu_serial"] for r in await db.fetch(
        "SELECT onu_serial FROM customers WHERE onu_serial = ANY($1::text[])", [r["serial"] for _, r in rows])}
    ok = []
    for line, r in rows:
        if r["name"] is None and r["serial"] not in existing:
            errors.append(ImportError_(line=line, error=f"cliente novo ({r['serial']}): o nome é obrigatório"))
        else:
            ok.append((line, r))
    rows = ok
    if "cto" in present:
        rows = await _link_ctos(db, rows, errors)
    errors.sort(key=lambda e: e.line)
    # de quem já existe, muda só o que veio no arquivo (o resto pode ter vindo do ERP ou de outro CSV)
    sets = ["name = coalesce(nullif(EXCLUDED.name, ''), customers.name)"]
    sets += [f"{f} = EXCLUDED.{f}" for f in ("code", "phone", "address", "district", "city", "plan") if f in present]
    if "lat" in present or "lon" in present:
        sets += ["lat = EXCLUDED.lat", "lon = EXCLUDED.lon"]
    if "cto" in present:
        sets += ["cto_id = EXCLUDED.cto_id", "cto_port = EXCLUDED.cto_port"]
    if "opt_out" in present:
        sets.append("whatsapp_opt_out = EXCLUDED.whatsapp_opt_out")
    created = updated = 0
    for _, r in rows:
        inserted = await db.fetchval(
            f"""
            INSERT INTO customers (tenant_id, onu_serial, code, name, phone, address, district, city, plan, lat, lon,
                                   cto_id, cto_port, whatsapp_opt_out)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14)
            ON CONFLICT (tenant_id, onu_serial) DO UPDATE SET {", ".join(sets)}, updated_at = now()
            RETURNING (xmax = 0)
            """, user.tenant_id, r["serial"], r["code"], r["name"] or "", r["phone"], r["address"], r["district"],
            r["city"], r["plan"], r["lat"], r["lon"], r.get("cto_id"), r.get("cto_port"), r["opt_out"])
        created += inserted
        updated += not inserted
    unmatched = await db.fetchval(
        "SELECT count(*) FROM customers c WHERE c.onu_serial = ANY($1::text[]) "
        "AND NOT EXISTS (SELECT 1 FROM onus n WHERE n.serial = c.onu_serial)", [r["serial"] for _, r in rows])
    await audit(db, user.tenant_id, user.user_id, "customer.import", request=request, target_type="customer",
                label="importação CSV", details={"created": created, "updated": updated, "unmatched": unmatched,
                                                 "errors": len(errors)})
    return ImportResult(created=created, updated=updated, unmatched=unmatched, errors=errors[:100])


@router.delete("/customers/{customer_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_customer(customer_id: UUID, user: Admin, db: TenantDb, request: Request) -> Response:
    gone = await db.fetchrow("DELETE FROM customers WHERE id = $1 RETURNING name, onu_serial", customer_id)
    if gone is not None:
        await audit(db, user.tenant_id, user.user_id, "customer.delete", request=request, target_type="customer",
                    target_id=customer_id, label=gone["name"], details={"serial": gone["onu_serial"]})
    if gone is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "cliente não encontrado")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------------ mapa

# Colunas do /map. Cada cliente vira uma posição nas listas; as colunas com poucos valores
# diferentes (estado, OLT, PON, bairro, CTO, chamado) vão como {"v": valores, "i": índices}.
# Com 77 mil clientes, objetos com a ficha inteira davam 32 MB; assim, cerca de 7 MB.
MAP_PLAIN = ("id", "name", "phone")
MAP_CODED = ("state", "olt_id", "olt_name", "pon", "district", "ticket_id", "cto_id", "cto_name")
MAP_SQL = f"""
    SELECT x.id::text AS id, x.name, x.phone, round(x.lat::numeric, 6)::float8 AS lat, round(x.lon::numeric, 6)::float8 AS lon,
           x.state, x.olt_id::text AS olt_id, x.olt_name, x.pon, x.district, x.ticket_id::text AS ticket_id,
           x.cto_id::text AS cto_id, x.cto_name
    FROM ({CUSTOMER_SELECT}) x WHERE x.lat IS NOT NULL AND x.lon IS NOT NULL
"""


def map_columns(rows, plain=(*MAP_PLAIN, "lat", "lon"), coded=MAP_CODED) -> dict:
    """Linhas do mapa em colunas (o painel remonta os objetos: api.ts, decodeMap)."""
    out: dict = {k: [r[k] for r in rows] for k in plain}
    for k in coded:
        index: dict = {}
        out[k] = {"i": [index.setdefault(r[k], len(index)) for r in rows], "v": list(index)}
    return out


# CTOs do mapa, também em colunas (27 mil na Way): sem observações, o resto do balão vem junto
CTO_PLAIN = ("id", "name", "lat", "lon", "ports", "used", "free", "online", "offline", "address")
CTO_CODED = ("state", "olt_id", "olt_name", "pon", "splitter", "ticket_id")


async def map_ctos(db) -> dict:
    rows = []
    for r in await db.fetch(CTO_SELECT + CTO_GROUP + " ORDER BY lower(t.name)"):
        rows.append({
            "id": str(r["id"]), "name": r["name"], "lat": round(r["lat"], 6), "lon": round(r["lon"], 6),
            "ports": r["ports"], "used": r["used"], "free": max(r["ports"] - r["used"], 0), "online": r["online"],
            "offline": r["offline"], "address": r["address"],
            "state": cto_state(r["used"], r["online"], r["offline"], r["ticket_id"]),
            "olt_id": r["olt_id"] and str(r["olt_id"]), "olt_name": r["olt_name"], "pon": r["pon"],
            "splitter": r["splitter"], "ticket_id": r["ticket_id"] and str(r["ticket_id"]),
        })
    return map_columns(rows, CTO_PLAIN, CTO_CODED)


async def _build_map(db) -> bytes:
    rows = await db.fetch(MAP_SQL)
    olts = []
    for o in await db.fetch(
            "SELECT o.id, o.name, o.lat, o.lon, o.reachable, "
            "(SELECT count(*) FROM onus n WHERE n.olt_id = o.id) AS onus_total, "
            "(SELECT count(*) FROM onus n WHERE n.olt_id = o.id AND n.online) AS onus_online, "
            "(SELECT count(*) FROM alarms a WHERE a.olt_id = o.id AND a.status <> 'cleared' AND a.parent_id IS NULL) "
            "AS open_alarms FROM olts o ORDER BY o.name"):
        lat, lon, located = o["lat"], o["lon"], o["lat"] is not None and o["lon"] is not None
        if not located:      # sem coordenada: centro dos clientes dela
            oid = str(o["id"])
            mine = [r for r in rows if r["olt_id"] == oid]
            if mine:
                lat = sum(r["lat"] for r in mine) / len(mine)
                lon = sum(r["lon"] for r in mine) / len(mine)
        olts.append(MapOlt(id=o["id"], name=o["name"], lat=lat, lon=lon, located=located, reachable=o["reachable"],
                           onus_total=o["onus_total"], onus_online=o["onus_online"], open_alarms=o["open_alarms"]))
    return json.dumps({
        "olts": [o.model_dump(mode="json") for o in olts],
        "ctos": await map_ctos(db),
        "customers": map_columns(rows),
    }, separators=(",", ":"), ensure_ascii=False).encode()


@router.get("/map", summary="OLTs, CTOs e clientes com coordenadas, com o estado de cada um",
            description="Clientes e CTOs vêm em colunas: uma lista por campo, uma posição por item; os campos "
                        'de poucos valores (estado, OLT, PON...) como {"v": valores distintos, "i": índice de cada item}. '
                        "Clientes: id, name, phone, lat, lon + state, olt_id, olt_name, pon, district, ticket_id, "
                        "cto_id, cto_name. CTOs: id, name, lat, lon, ports, used, free, online, offline, address + state, "
                        "olt_id, olt_name, pon, splitter, ticket_id. Fichas completas: /customers/{id} e /ctos/{id}.")
async def network_map(user: User, db: TenantDb, request: Request) -> Response:
    ttl = settings(request).map_cache_s
    cache: dict = request.app.state.__dict__.setdefault("map_cache", {})
    hit = cache.get(user.tenant_id)
    now = time.monotonic()
    if ttl > 0 and hit and hit[0] > now:
        body = hit[1]
    else:
        body = await _build_map(db)
        if ttl > 0:
            cache[user.tenant_id] = (now + ttl, body)
    return Response(body, media_type="application/json")


@router.get("/customers/{customer_id}", response_model=CustomerOut, summary="Ficha de um cliente (o balão do mapa)")
async def get_customer(customer_id: UUID, user: User, db: TenantDb) -> CustomerOut:
    row = await db.fetchrow(f"SELECT * FROM ({CUSTOMER_SELECT}) x WHERE x.id = $1", customer_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "cliente não encontrado")
    return to_customer(row)


@router.get("/onus-at-risk", summary="ONUs com sinal piorando: devem passar do limite de alarme em até 7 dias")
async def onus_at_risk(user: User, db: TenantDb) -> list[dict]:
    return await trend.at_risk(db)
