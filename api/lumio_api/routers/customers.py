"""Clientes (importados por CSV, ligados à ONU pelo serial) e o mapa da rede."""

from __future__ import annotations

import asyncio
import csv
import io
import json
import logging
import re
import time
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from typing import Annotated, Literal
from uuid import UUID

import asyncpg
from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field

from .. import mapcity, mapdistrict, trend
from ..audit import audit
from ..db import tenant_tx
from ..alarm_queue import OPEN_MAIN
from ..deps import Admin, TenantDb, User, settings
from .ctos import CTO_GROUP, CTO_SELECT, cto_state

router = APIRouter(tags=["clientes e mapa"])
log = logging.getLogger(__name__)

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
    pppoe: str | None = None     # do ERP (username da conexão)
    erp_olt: str | None = None   # onde o ERP diz que o cliente está: OLT (ponto de acesso), slot e porta PON
    erp_slot: int | None = None
    erp_pon: int | None = None
    # cadastro do ERP diferente da posição coletada: 'olt' (outra OLT) ou 'pon' (outra PON na mesma OLT);
    # None: igual, ou não dá para comparar (sem ONU coletada, ou o nome da OLT do ERP não bate com nenhuma OLT)
    erp_diff: Literal["olt", "pon"] | None = None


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


# Uma linha por cliente. O mesmo serial pode ter mais de um registro (ONU migrada que ficou na OLT
# antiga): vale a online, depois a vista por último (a mesma regra de management.CUSTOMER_ONU).
CUSTOMER_SELECT = """
    WITH open_tickets AS (
        SELECT DISTINCT ON (a.onu_id) a.onu_id, coalesce(a.parent_id, a.id) AS ticket_id
        FROM alarms a WHERE a.status <> 'cleared' AND a.onu_id IS NOT NULL
        ORDER BY a.onu_id, a.created_at DESC
    ), risk AS ({trend}
    ), erp_olts AS (
        SELECT DISTINCT ON (lower(coalesce(erp_name, name))) lower(coalesce(erp_name, name)) AS key, id
        FROM olts ORDER BY lower(coalesce(erp_name, name)), erp_name IS NULL, name
    )
    SELECT c.*, c.onu_serial AS serial, n.id AS onu_id, n.olt_id, o.name AS olt_name, p.name AS pon, n.onu_index,
           n.rx_dbm, ot.ticket_id, t.name AS cto_name,
           CASE WHEN n.id IS NULL OR n.online IS NULL THEN 'unknown'
                WHEN NOT n.online THEN 'offline'
                WHEN n.rx_dbm < {limit} THEN 'low'
                WHEN risk.onu_id IS NOT NULL THEN 'trend'
                ELSE 'online' END AS state,
           CASE WHEN n.id IS NULL OR eo.id IS NULL THEN NULL
                WHEN eo.id <> n.olt_id THEN 'olt'
                WHEN c.erp_slot IS NOT NULL AND c.erp_pon IS NOT NULL
                     AND (regexp_match(p.name, '([0-9]+)/([0-9]+)$')) IS NOT NULL
                     AND ((regexp_match(p.name, '([0-9]+)/([0-9]+)$'))[1]::int,
                          (regexp_match(p.name, '([0-9]+)/([0-9]+)$'))[2]::int) <> (c.erp_slot, c.erp_pon)
                THEN 'pon' END AS erp_diff
    FROM customers c
    LEFT JOIN (SELECT DISTINCT ON (tenant_id, serial) * FROM onus WHERE serial IS NOT NULL
               ORDER BY tenant_id, serial, online DESC NULLS LAST, last_seen_at DESC NULLS LAST) n
           ON n.tenant_id = c.tenant_id AND n.serial = c.onu_serial
    LEFT JOIN olts o ON o.id = n.olt_id
    LEFT JOIN pon_ports p ON p.id = n.pon_id
    LEFT JOIN open_tickets ot ON ot.onu_id = n.id
    LEFT JOIN risk ON risk.onu_id = n.id
    LEFT JOIN ctos t ON t.id = c.cto_id
    LEFT JOIN erp_olts eo ON eo.key = lower(c.erp_olt)
""".format(trend=trend.TREND_SQL, limit=trend.RX_LIMIT_DBM)


def to_customer(row: asyncpg.Record) -> CustomerOut:
    return CustomerOut(**{k: row[k] for k in CustomerOut.model_fields})


@router.get("/customers", response_model=CustomerPage, summary="Clientes, com o estado da ONU de cada um")
async def list_customers(
    user: User, db: TenantDb,
    q: Annotated[str | None, Query(max_length=100, description="nome, código, serial, PPPoE, endereço ou bairro")] = None,
    state: State | None = None,
    erp_diff: Annotated[bool, Query(description="só os clientes com cadastro do ERP diferente da rede")] = False,
    olt_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> CustomerPage:
    where, args = [], []
    if q:
        args.append(f"%{q.strip().lower()}%")
        n = len(args)
        where.append(f"(lower(x.name) LIKE ${n} OR lower(coalesce(x.code, '')) LIKE ${n} OR lower(x.serial) LIKE ${n} "
                     f"OR lower(coalesce(x.pppoe, '')) LIKE ${n} "
                     f"OR lower(coalesce(x.address, '')) LIKE ${n} OR lower(coalesce(x.district, '')) LIKE ${n})")
    if olt_id:
        args.append(olt_id)
        where.append(f"x.olt_id = ${len(args)}")
    if state:
        args.append(state)
        where.append(f"x.state = ${len(args)}")
    if erp_diff:
        where.append("x.erp_diff IS NOT NULL")
    base = f"SELECT * FROM ({CUSTOMER_SELECT}) x"
    cond = (" WHERE " + " AND ".join(where)) if where else ""
    total = await db.fetchval(f"SELECT count(*) FROM ({base}{cond}) y", *args)
    rows = await db.fetch(f"{base}{cond} ORDER BY lower(x.name) LIMIT {int(limit)} OFFSET {int(offset)}", *args)
    return CustomerPage(items=[to_customer(r) for r in rows], total=total)


@router.get("/onus/{onu_id}/customer", response_model=CustomerOut | None, summary="Cliente ligado à ONU")
async def onu_customer(onu_id: UUID, user: User, db: TenantDb) -> CustomerOut | None:
    row = await db.fetchrow(f"SELECT * FROM ({CUSTOMER_SELECT}) x "
                            "WHERE x.serial = (SELECT serial FROM onus WHERE id = $1)", onu_id)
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
           x.cto_id::text AS cto_id, x.cto_name, x.city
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


async def map_cto_rows(db) -> list[dict]:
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
    return rows


@dataclass
class MapBase:
    """Tudo o que o mapa desenha, de uma vez, com a cidade de cada item (mapcity)."""
    customers: list
    ctos: list[dict]
    olts: list[dict]
    where: mapcity.Assignment
    districts: mapdistrict.Districts            # bairro de cada cliente, um nome só por bairro (mapdistrict)
    out: dict = field(default_factory=dict)     # respostas prontas: "" (tudo), "cities" ou a chave da cidade


async def district_relation(db) -> dict[str, list[mapdistrict.Group]]:
    """Relação de bairros do provedor: cidade (chave) -> bairros com o grupo de cada um."""
    out: dict[str, list[mapdistrict.Group]] = {}
    for r in await db.fetch("SELECT city_key, group_name, district FROM district_groups ORDER BY city_key, position"):
        out.setdefault(r["city_key"], []).append(mapdistrict.Group(r["group_name"], r["district"]))
    return out


def _places(rows, ctos, olts, relation) -> tuple[mapcity.Assignment, mapdistrict.Districts]:
    where = mapcity.assign(rows, ctos, olts)
    return where, mapdistrict.assign(rows, where.customers, relation)


async def _build_base(db) -> MapBase:
    rows = await db.fetch(MAP_SQL)
    # OLT sem coordenada vai para o centro dos clientes dela (uma passada só pelos clientes)
    sums: dict[str, list[float]] = {}
    for r in rows:
        if r["olt_id"]:
            acc = sums.setdefault(r["olt_id"], [0.0, 0.0, 0])
            acc[0] += r["lat"]
            acc[1] += r["lon"]
            acc[2] += 1
    olts = []
    for o in await db.fetch(
            "SELECT o.id, o.name, o.lat, o.lon, o.reachable, "
            "(SELECT count(*) FROM onus n WHERE n.olt_id = o.id) AS onus_total, "
            "(SELECT count(*) FROM onus n WHERE n.olt_id = o.id AND n.online) AS onus_online, "
            f"(SELECT count(*) FROM alarms a WHERE a.olt_id = o.id AND {OPEN_MAIN}) "
            "AS open_alarms FROM olts o ORDER BY o.name"):
        lat, lon, located = o["lat"], o["lon"], o["lat"] is not None and o["lon"] is not None
        acc = sums.get(str(o["id"]))
        if not located and acc:      # sem coordenada: centro dos clientes dela
            lat, lon = acc[0] / acc[2], acc[1] / acc[2]
        olts.append(MapOlt(id=o["id"], name=o["name"], lat=lat, lon=lon, located=located, reachable=o["reachable"],
                           onus_total=o["onus_total"], onus_online=o["onus_online"],
                           open_alarms=o["open_alarms"]).model_dump(mode="json"))
    ctos = await map_cto_rows(db)
    relation = await district_relation(db)
    # Python puro e pesado (um segundo com 77 mil clientes): fora do laço, a API segue respondendo
    where, districts = await asyncio.to_thread(_places, rows, ctos, olts, relation)
    return MapBase(rows, ctos, olts, where, districts)


def _dump(obj) -> bytes:
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode()


def _map_body(base: MapBase, key: str | None) -> bytes:
    """O mapa inteiro (key None) ou só o de uma cidade: clientes e CTOs dela e as OLTs que a atendem."""
    names = base.districts.names
    if key is None:
        customers, ctos, olts = base.customers, base.ctos, base.olts
    else:
        mine_idx = [i for i, k in enumerate(base.where.customers) if k == key]
        customers, names = [base.customers[i] for i in mine_idx], [names[i] for i in mine_idx]
        ctos = [t for t, k in zip(base.ctos, base.where.ctos) if k == key]
        mine = {r["olt_id"] for r in customers} | {t["olt_id"] for t in ctos}
        olts = [o for o in base.olts if o["id"] in mine or base.where.olts.get(o["id"]) == key]
    cols = map_columns(customers, coded=tuple(c for c in MAP_CODED if c != "district"))
    index: dict = {}
    cols["district"] = {"i": [index.setdefault(n, len(index)) for n in names], "v": list(index)}
    # grupos da relação do provedor (ex.: a OLT) de cada bairro que aparece no mapa
    prefix = "" if key is None else f"{key}|"
    groups = {name.split("|", 1)[1]: gs for name, gs in base.districts.groups.items()
              if name.startswith(prefix) and name.split("|", 1)[1] in index}
    return _dump({"olts": olts, "ctos": map_columns(ctos, CTO_PLAIN, CTO_CODED), "customers": cols,
                  "district_groups": groups})


def _cities_body(base: MapBase) -> bytes:
    stats = {k: {"customers": 0, "online": 0, "offline": 0, "low": 0, "trend": 0, "unknown": 0,
                 "ctos": 0, "ctos_alert": 0, "free_ports": 0, "tickets": set()} for k in base.where.cities}
    for r, k in zip(base.customers, base.where.customers):
        if k is None:
            continue
        s = stats[k]
        s["customers"] += 1
        s[r["state"]] += 1
        if r["ticket_id"]:
            s["tickets"].add(r["ticket_id"])
    for t, k in zip(base.ctos, base.where.ctos):
        if k is None:
            continue
        s = stats[k]
        s["ctos"] += 1
        s["free_ports"] += t["free"]
        s["ctos_alert"] += t["state"] in ("down", "partial")
    cities = []
    for k, c in base.where.cities.items():
        s = stats[k]
        s["tickets"] = len(s["tickets"])
        cities.append({"name": c.name, "lat": round(c.lat, 6), "lon": round(c.lon, 6),
                       "bounds": [[round(x, 6) for x in p] for p in c.bounds], **s})
    cities.sort(key=lambda c: (-c["customers"], c["name"]))
    return _dump({"cities": cities, "customers": len(base.customers)})


# Vencido o cache, quem pede recebe o mapa que já está pronto e ele é refeito em segundo plano
# (uma montagem por provedor de cada vez). Só espera quem não tem nada ou tem algo velho demais.
MAP_STALE_MAX_S = 900          # 15 min: quem chega depois de um tempo parado também não espera
_refreshing: dict = {}


async def _rebuild(app, tenant, ttl: float) -> None:
    try:
        async with tenant_tx(app.state.pool, tenant) as db:
            base = await _build_base(db)
        app.state.map_cache[tenant] = (time.monotonic() + ttl, base)
    except Exception:       # o próximo pedido tenta de novo; quem pediu já recebeu o mapa anterior
        log.exception("falha ao refazer o mapa do provedor %s", tenant)
    finally:
        _refreshing.pop((id(app), tenant), None)


async def _map_base(db, request: Request, tenant) -> MapBase:
    """O mapa montado, guardado por provedor (LUMIO_MAP_CACHE_S): várias telas e cidades não refazem o trabalho."""
    ttl = settings(request).map_cache_s
    app = request.app
    cache: dict = app.state.__dict__.setdefault("map_cache", {})
    hit = cache.get(tenant)
    now = time.monotonic()
    if ttl > 0 and hit:
        if hit[0] > now:
            return hit[1]
        if now - hit[0] < MAP_STALE_MAX_S:
            key = (id(app), tenant)
            if key not in _refreshing:
                _refreshing[key] = asyncio.create_task(_rebuild(app, tenant, ttl))
            return hit[1]
    base = await _build_base(db)
    if ttl > 0:
        cache[tenant] = (time.monotonic() + ttl, base)
    return base


async def _cached(base: MapBase, name: str, make) -> Response:
    if name not in base.out:
        # serializar a cidade grande leva centenas de ms: numa thread, sem travar as outras telas
        base.out[name] = await asyncio.to_thread(make)
    return Response(base.out[name], media_type="application/json")


@router.get("/map", summary="OLTs, CTOs e clientes com coordenadas, com o estado de cada um",
            description="Clientes e CTOs vêm em colunas: uma lista por campo, uma posição por item; os campos "
                        'de poucos valores (estado, OLT, PON...) como {"v": valores distintos, "i": índice de cada item}. '
                        "Clientes: id, name, phone, lat, lon + state, olt_id, olt_name, pon, district, ticket_id, "
                        "cto_id, cto_name. CTOs: id, name, lat, lon, ports, used, free, online, offline, address + state, "
                        "olt_id, olt_name, pon, splitter, ticket_id. Fichas completas: /customers/{id} e /ctos/{id}. "
                        "Com city, só a cidade (nome como em /map/cities; grafia e acento não importam).")
async def network_map(user: User, db: TenantDb, request: Request,
                      city: Annotated[str | None, Query(max_length=100)] = None) -> Response:
    base = await _map_base(db, request, user.tenant_id)
    if city is None:
        return await _cached(base, "", lambda: _map_body(base, None))
    key = mapcity.city_key(city) or "-"
    return await _cached(base, "city:" + key, lambda: _map_body(base, key))


@router.get("/map/cities", summary="Cidades da rede, com clientes, quedas e CTOs de cada uma",
            description="Entrada do mapa da rede. Sem cidades (provedor pequeno ou sem a cidade no cadastro), a "
                        "lista vem vazia e o painel abre o mapa inteiro. bounds: [[sul, oeste], [norte, leste]].")
async def map_cities(user: User, db: TenantDb, request: Request) -> Response:
    base = await _map_base(db, request, user.tenant_id)
    return await _cached(base, "cities", lambda: _cities_body(base))


class DistrictRelation(BaseModel):
    city: str = Field(min_length=1, max_length=100)
    text: str = Field(max_length=50_000, description="como na planilha: o grupo e o primeiro bairro na mesma "
                                                     "linha, os outros bairros do grupo nas linhas recuadas")


class DistrictRelationOut(BaseModel):
    city: str
    text: str
    groups: int
    districts: int


def _relation_text(groups: list[mapdistrict.Group]) -> str:
    lines, last = [], None
    for g in groups:
        lines.append(f"\t{g.name}" if g.group == last else f"{g.group}\t{g.name}")
        last = g.group
    return "\n".join(lines)


@router.get("/map/districts", response_model=list[DistrictRelationOut],
            summary="Relação de bairros do provedor por cidade (ex.: bairros de cada OLT)")
async def district_relations(user: User, db: TenantDb) -> list[DistrictRelationOut]:
    rows = await db.fetch("SELECT city_key, min(city) AS city FROM district_groups GROUP BY city_key ORDER BY 2")
    relation = await district_relation(db)
    return [DistrictRelationOut(city=r["city"], text=_relation_text(relation[r["city_key"]]),
                                groups=len({g.group for g in relation[r["city_key"]]}),
                                districts=len(relation[r["city_key"]])) for r in rows]


@router.put("/map/districts", response_model=DistrictRelationOut,
            summary="Grava a relação de bairros de uma cidade (texto vazio apaga)")
async def save_district_relation(body: DistrictRelation, user: Admin, db: TenantDb,
                                 request: Request) -> DistrictRelationOut:
    key = mapcity.city_key(body.city)
    if not key:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "cidade inválida")
    try:
        groups = mapdistrict.parse_relation(body.text)
    except ValueError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from None
    if len(groups) > 2000 or any(len(g.group) > 80 or len(g.name) > 120 for g in groups):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "relação grande demais (até 2000 bairros, "
                                                                   "grupo até 80 letras, bairro até 120)")
    await db.execute("DELETE FROM district_groups WHERE city_key = $1", key)
    if groups:
        await db.executemany(
            "INSERT INTO district_groups (tenant_id, city_key, city, position, group_name, district) "
            "VALUES ($1, $2, $3, $4, $5, $6)",
            [(user.tenant_id, key, body.city.strip(), i, g.group, g.name) for i, g in enumerate(groups)])
    await audit(db, user.tenant_id, user.user_id, "map.districts", request=request, label=body.city.strip(),
                details={"groups": len({g.group for g in groups}), "districts": len(groups)})
    request.app.state.__dict__.get("map_cache", {}).pop(user.tenant_id, None)     # o mapa remonta já
    return DistrictRelationOut(city=body.city.strip(), text=_relation_text(groups),
                               groups=len({g.group for g in groups}), districts=len(groups))


@router.get("/map/locate", summary="Em que cidade do mapa fica uma CTO ou um chamado")
async def map_locate(user: User, db: TenantDb, request: Request,
                     cto: UUID | None = None, ticket: UUID | None = None) -> dict:
    base = await _map_base(db, request, user.tenant_id)
    votes: Counter = Counter()
    if cto is not None:
        votes.update(k for t, k in zip(base.ctos, base.where.ctos) if t["id"] == str(cto))
    if ticket is not None:
        tid = str(ticket)
        votes.update(k for r, k in zip(base.customers, base.where.customers) if r["ticket_id"] == tid)
        votes.update(k for t, k in zip(base.ctos, base.where.ctos) if t["ticket_id"] == tid)
    votes.pop(None, None)
    key = votes.most_common(1)[0][0] if votes else None
    return {"city": base.where.cities[key].name if key else None}


@router.get("/customers/{customer_id}", response_model=CustomerOut, summary="Ficha de um cliente (o balão do mapa)")
async def get_customer(customer_id: UUID, user: User, db: TenantDb) -> CustomerOut:
    row = await db.fetchrow(f"SELECT * FROM ({CUSTOMER_SELECT}) x WHERE x.id = $1", customer_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "cliente não encontrado")
    return to_customer(row)


@router.get("/onus-at-risk", summary="ONUs com sinal piorando: devem passar do limite de alarme em até 7 dias")
async def onus_at_risk(user: User, db: TenantDb) -> list[dict]:
    return await trend.at_risk(db)
