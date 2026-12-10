"""Migração de clientes entre OLTs/PONs (ex.: Centro 01 -> Rural 01).

O plano liga cada PON de origem a uma PON de destino e dá a cada ONU a posição nova
(mesmo índice, ou o próximo livre). Para cada PON de origem nasce uma janela de
manutenção do tipo "migracao": as quedas da troca não viram chamado nem e-mail, e os
clientes recebem o aviso antes e ao finalizar (mesma fila do WhatsApp).

O acompanhamento é ao vivo: a ONU "chegou" quando o serial dela aparece online na OLT
de destino (o worker leva o histórico dela da posição antiga para a nova).
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Request, status
from lumio_worker import messages
from pydantic import BaseModel, Field, field_validator, model_validator

from .. import cli_scripts as cs
from ..audit import audit
from ..db import system_tx
from ..deps import Admin, TenantDb, User, cipher, pool, service_auth
from .onu_commands import wake_collector

router = APIRouter(prefix="/migrations", tags=["migrações"])
internal = APIRouter(prefix="/internal/collector/migrations", tags=["interno"], dependencies=[Depends(service_auth)])

MAX_DURATION = timedelta(days=7)
ONUS_PER_PON = 128
Status = Literal["planned", "running", "done", "cancelled"]
ItemState = Literal["waiting", "online", "offline_target", "failed"]


class PonPair(BaseModel):
    source_pon_id: UUID
    target_pon_id: UUID
    vlan: int | None = Field(None, ge=1, le=4094, description="VLAN desta PON (vazio: a da migração)")


class PlanIn(BaseModel):
    source_olt_id: UUID
    target_olt_id: UUID
    pairs: list[PonPair] = Field(min_length=1, max_length=64)
    keep_onu_index: bool = True

    @model_validator(mode="after")
    def check_pairs(self) -> "PlanIn":
        if self.source_olt_id == self.target_olt_id:
            raise ValueError("a OLT de destino precisa ser diferente da de origem")
        sources = [p.source_pon_id for p in self.pairs]
        if len(set(sources)) != len(sources):
            raise ValueError("cada PON de origem só pode aparecer uma vez")
        return self


def _text(v: str | None) -> str | None:
    if v is None or not v.strip():
        return None
    if len(v.strip()) < 10:
        raise ValueError("texto muito curto")
    if bad := messages.unknown_placeholders(v):
        raise ValueError("campo desconhecido: " + ", ".join("{" + b + "}" for b in bad))
    return v.strip()


class MigrationIn(PlanIn):
    name: str = Field(min_length=3, max_length=120, examples=["Centro 01 -> Rural 01"])
    starts_at: datetime
    ends_at: datetime
    # provisionamento na OLT de destino
    line_profile_id: int | None = Field(None, ge=0, le=65535, description="ont-lineprofile-id")
    srv_profile_id: int | None = Field(None, ge=0, le=65535, description="ont-srvprofile-id")
    vlan: int | None = Field(None, ge=1, le=4094, description="VLAN de serviço (service-port)")
    user_vlan: int | None = Field(None, ge=1, le=4094, description="VLAN do cliente (user-vlan)")
    gemport: int = Field(1, ge=0, le=1023)
    description: str = Field("{cliente}", max_length=64, description="descrição da ONU; {cliente} e {serial}")
    onu_type: str | None = Field(None, max_length=40, pattern=r"^[\w.\-]+$",
                                 description="tipo da ONU (Fiberhome: HG6145D, 5506-04-F1...)")
    execute_on_olt: bool = False             # a Lumio manda os comandos à OLT de destino
    remove_from_source: bool = False         # e tira as ONUs da origem depois que chegarem
    notes: str | None = Field(None, max_length=2000)
    # aviso aos clientes
    notify_customers: bool = False
    whatsapp_account_id: UUID | None = None
    notify_before_h: int = Field(24, ge=0, le=168)
    msg_before: str | None = Field(None, max_length=900)
    msg_after: str | None = Field(None, max_length=900)

    @field_validator("msg_before", "msg_after")
    @classmethod
    def check_text(cls, v: str | None) -> str | None:
        return _text(v)

    @model_validator(mode="after")
    def check_rest(self) -> "MigrationIn":
        if self.starts_at.tzinfo is None or self.ends_at.tzinfo is None:
            raise ValueError("informe data e hora com fuso (ex.: 2026-11-08T02:00:00-03:00)")
        if self.ends_at <= self.starts_at:
            raise ValueError("o fim precisa ser depois do início")
        if self.ends_at - self.starts_at > MAX_DURATION:
            raise ValueError("a janela pode durar no máximo 7 dias")
        if self.ends_at <= datetime.now(timezone.utc):
            raise ValueError("o fim da janela já passou")
        if self.remove_from_source and not self.execute_on_olt:
            raise ValueError("desprovisionar da origem só vale quando a Lumio executa na OLT")
        return self


class PlanItem(BaseModel):
    serial: str
    customer_id: UUID | None
    customer_name: str | None
    source_pon_id: UUID
    source_pon: str
    source_onu_index: int
    target_pon_id: UUID
    target_pon: str
    target_onu_index: int
    online: bool | None                      # na origem, agora


class PlanPair(BaseModel):
    source_pon_id: UUID
    source_pon: str
    target_pon_id: UUID
    target_pon: str
    onus: int
    customers: int
    target_used: int                         # ONUs que já estão na PON de destino
    vlan: int | None


class PlanOut(BaseModel):
    source_olt: str
    target_olt: str
    pairs: list[PlanPair]
    items: list[PlanItem]
    errors: list[str]
    warnings: list[str]
    customers: int
    with_phone: int                          # recebem o aviso (celular válido, sem opt-out)


async def _plan(db: asyncpg.Connection, body: PlanIn) -> PlanOut:
    rows = await db.fetch("SELECT id, name, vendor FROM olts WHERE id = ANY($1::uuid[])",
                          [body.source_olt_id, body.target_olt_id])
    olts = {r["id"]: r["name"] for r in rows}
    # ID da ONU na PON: Huawei 0-127, Fiberhome 1-128
    first = 1 if any(r["id"] == body.target_olt_id and r["vendor"] == "fiberhome" for r in rows) else 0
    valid = range(first, first + ONUS_PER_PON)
    if len(olts) < 2:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "OLT não encontrada")
    pon_ids = [p.source_pon_id for p in body.pairs] + [p.target_pon_id for p in body.pairs]
    pons = {r["id"]: r for r in await db.fetch("SELECT id, olt_id, name FROM pon_ports WHERE id = ANY($1::uuid[])", pon_ids)}
    for p in body.pairs:
        if pons.get(p.source_pon_id, {}).get("olt_id") != body.source_olt_id:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "PON de origem não é da OLT de origem")
        if pons.get(p.target_pon_id, {}).get("olt_id") != body.target_olt_id:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "PON de destino não é da OLT de destino")

    errors: list[str] = []
    warnings: list[str] = []
    busy = await db.fetch(
        "SELECT DISTINCT m.name, p.name AS pon FROM olt_migration_pons mp JOIN olt_migrations m ON m.id = mp.migration_id "
        "JOIN pon_ports p ON p.id = mp.source_pon_id WHERE m.status IN ('planned', 'running') "
        "AND mp.source_pon_id = ANY($1::uuid[])", [p.source_pon_id for p in body.pairs])
    for b in busy:
        errors.append(f"a PON {b['pon']} já está na migração \"{b['name']}\"")

    # índices ocupados em cada PON de destino (inclui os que este plano já usou)
    taken: dict[UUID, set[int]] = {}
    for r in await db.fetch("SELECT pon_id, onu_index FROM onus WHERE pon_id = ANY($1::uuid[])",
                            [p.target_pon_id for p in body.pairs]):
        taken.setdefault(r["pon_id"], set()).add(r["onu_index"])
    used_before = {k: len(v) for k, v in taken.items()}

    rows = await db.fetch(
        """
        SELECT n.pon_id, n.onu_index, n.serial, n.online, c.id AS customer_id, c.name AS customer_name,
               c.phone, c.whatsapp_opt_out
        FROM onus n
        LEFT JOIN LATERAL (SELECT * FROM customers c WHERE c.onu_serial = n.serial ORDER BY c.created_at LIMIT 1) c ON true
        WHERE n.pon_id = ANY($1::uuid[]) AND n.serial IS NOT NULL
        ORDER BY n.onu_index
        """, [p.source_pon_id for p in body.pairs])
    by_pon: dict[UUID, list] = {}
    for r in rows:
        by_pon.setdefault(r["pon_id"], []).append(r)

    items, pairs, seen = [], [], set()
    customers = with_phone = 0
    for p in body.pairs:
        src, dst = pons[p.source_pon_id], pons[p.target_pon_id]
        mine = by_pon.get(p.source_pon_id, [])
        used = taken.setdefault(p.target_pon_id, set())
        pairs.append(PlanPair(source_pon_id=src["id"], source_pon=src["name"], target_pon_id=dst["id"],
                              target_pon=dst["name"], onus=len(mine), customers=sum(1 for r in mine if r["customer_id"]),
                              target_used=used_before.get(p.target_pon_id, 0), vlan=p.vlan))
        if not mine:
            warnings.append(f"a PON {src['name']} não tem ONUs com serial conhecido")
        for r in mine:
            if r["serial"] in seen:
                continue
            seen.add(r["serial"])
            index = r["onu_index"] if body.keep_onu_index and r["onu_index"] in valid and r["onu_index"] not in used \
                else next((i for i in valid if i not in used), None)
            if index is None:
                errors.append(f"a PON {dst['name']} da {olts[body.target_olt_id]} não tem posição livre "
                              f"para todas as ONUs (máximo {ONUS_PER_PON})")
                break
            used.add(index)
            items.append(PlanItem(serial=r["serial"], customer_id=r["customer_id"], customer_name=r["customer_name"],
                                  source_pon_id=src["id"], source_pon=src["name"], source_onu_index=r["onu_index"],
                                  target_pon_id=dst["id"], target_pon=dst["name"], target_onu_index=index,
                                  online=r["online"]))
            if r["customer_id"]:
                customers += 1
                if not r["whatsapp_opt_out"] and messages.normalize_phone(r["phone"]):
                    with_phone += 1
    offline = sum(1 for i in items if i.online is False)
    if offline:
        warnings.append(f"{offline} ONUs estão offline na origem agora (entram no plano mesmo assim)")
    moved = sum(1 for i in items if i.target_onu_index != i.source_onu_index)
    if moved and body.keep_onu_index:
        warnings.append(f"{moved} ONUs vão para outro índice (o mesmo já está ocupado no destino)")
    without = sum(1 for i in items if i.customer_id is None)
    if without:
        warnings.append(f"{without} ONUs sem cliente cadastrado (não recebem aviso)")
    return PlanOut(source_olt=olts[body.source_olt_id], target_olt=olts[body.target_olt_id], pairs=pairs, items=items,
                   errors=errors, warnings=warnings, customers=customers, with_phone=with_phone)


@router.post("/preview", response_model=PlanOut, summary="Monta o plano (ONUs, posições novas, avisos) sem salvar")
async def preview(body: PlanIn, user: User, db: TenantDb) -> PlanOut:
    return await _plan(db, body)


# ------------------------------------------------------------------ leitura

class MigrationSummary(BaseModel):
    id: UUID
    name: str
    source_olt_id: UUID
    source_olt: str
    target_olt_id: UUID
    target_olt: str
    status: Status
    starts_at: datetime
    ends_at: datetime
    created_by: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    execute_on_olt: bool
    notify_customers: bool
    total: int
    arrived: int                             # online na OLT de destino
    failed: int


SUMMARY_SELECT = """
    SELECT m.*, so.name AS source_olt, tg.name AS target_olt, u.name AS created_by_name,
           (SELECT count(*) FROM olt_migration_items i WHERE i.migration_id = m.id) AS total,
           (SELECT count(*) FROM olt_migration_items i WHERE i.migration_id = m.id AND EXISTS (
               SELECT 1 FROM onus n WHERE n.tenant_id = i.tenant_id AND n.serial = i.serial
                 AND n.olt_id = m.target_olt_id AND n.online)) AS arrived,
           (SELECT count(*) FROM olt_migration_items i WHERE i.migration_id = m.id AND i.status = 'failed') AS failed,
           coalesce((SELECT bool_or(w.notify_customers) FROM maintenance_windows w WHERE w.migration_id = m.id), false)
             AS notify_customers
    FROM olt_migrations m
    JOIN olts so ON so.id = m.source_olt_id
    JOIN olts tg ON tg.id = m.target_olt_id
    LEFT JOIN users u ON u.id = m.created_by
"""


def _summary(r: asyncpg.Record) -> MigrationSummary:
    data = dict(r)
    data["created_by"] = data.pop("created_by_name")
    return MigrationSummary(**{k: v for k, v in data.items() if k in MigrationSummary.model_fields})


@router.get("", response_model=list[MigrationSummary], summary="Migrações (as abertas primeiro)")
async def list_migrations(user: User, db: TenantDb) -> list[MigrationSummary]:
    rows = await db.fetch(SUMMARY_SELECT + " ORDER BY (m.status IN ('planned', 'running')) DESC, m.starts_at DESC LIMIT 200")
    return [_summary(r) for r in rows]


class MigrationItem(BaseModel):
    id: UUID
    serial: str
    customer_id: UUID | None
    customer_name: str | None
    source_pon: str
    source_onu_index: int
    target_pon: str
    target_onu_index: int
    state: ItemState
    status: str                              # execução na OLT: pending, sent, provisioned, failed, skipped
    last_error: str | None
    removal: str | None                      # tirar da origem: sent, done, failed
    removal_error: str | None
    output: str | None                       # o que a OLT respondeu
    found_at: str | None                     # onde a ONU está na OLT de destino (PON/índice)
    wrong_position: bool                     # chegou, mas não na posição do plano
    rx_dbm: float | None
    onu_id: UUID | None                      # ONU na OLT de destino
    arrived_at: datetime | None


class MigrationWindow(BaseModel):
    id: UUID
    pon: str | None
    starts_at: datetime
    ends_at: datetime
    cancelled_at: datetime | None
    messages: dict[str, int]


class MigrationDetail(MigrationSummary):
    line_profile_id: int | None
    srv_profile_id: int | None
    vlan: int | None
    user_vlan: int | None
    gemport: int
    keep_onu_index: bool
    description: str
    onu_type: str | None = None
    remove_from_source: bool
    notes: str | None
    whatsapp_account_id: UUID | None
    notify_before_h: int
    msg_before: str | None
    msg_after: str | None
    pairs: list[PlanPair]
    items: list[MigrationItem]
    windows: list[MigrationWindow]


async def _detail(db: asyncpg.Connection, migration_id: UUID) -> MigrationDetail:
    m = await db.fetchrow(SUMMARY_SELECT + " WHERE m.id = $1", migration_id)
    if m is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "migração não encontrada")
    w0 = await db.fetchrow("SELECT * FROM maintenance_windows WHERE migration_id = $1 ORDER BY created_at LIMIT 1", migration_id)
    pairs = [PlanPair(**dict(r)) for r in await db.fetch(
        """
        SELECT mp.source_pon_id, sp.name AS source_pon, mp.target_pon_id, tp.name AS target_pon, mp.vlan,
               (SELECT count(*) FROM olt_migration_items i WHERE i.migration_id = mp.migration_id
                  AND i.source_pon_id = mp.source_pon_id) AS onus,
               (SELECT count(*) FROM olt_migration_items i WHERE i.migration_id = mp.migration_id
                  AND i.source_pon_id = mp.source_pon_id AND i.customer_id IS NOT NULL) AS customers,
               (SELECT count(*) FROM onus n WHERE n.pon_id = mp.target_pon_id) AS target_used
        FROM olt_migration_pons mp JOIN pon_ports sp ON sp.id = mp.source_pon_id JOIN pon_ports tp ON tp.id = mp.target_pon_id
        WHERE mp.migration_id = $1 ORDER BY sp.name
        """, migration_id)]
    items = []
    for r in await db.fetch(
            """
            SELECT i.*, sp.name AS source_pon, tp.name AS target_pon,
                   t.id AS t_id, t.online AS t_online, t.pon_id AS t_pon_id, t.onu_index AS t_index, t.rx_dbm,
                   t.last_change_at, fp.name AS found_pon
            FROM olt_migration_items i
            JOIN pon_ports sp ON sp.id = i.source_pon_id
            JOIN pon_ports tp ON tp.id = i.target_pon_id
            LEFT JOIN LATERAL (SELECT n.* FROM onus n WHERE n.tenant_id = i.tenant_id AND n.serial = i.serial
                                 AND n.olt_id = $2 ORDER BY n.online DESC NULLS LAST LIMIT 1) t ON true
            LEFT JOIN pon_ports fp ON fp.id = t.pon_id
            WHERE i.migration_id = $1
            ORDER BY sp.name, i.source_onu_index
            """, migration_id, m["target_olt_id"]):
        state: ItemState = ("online" if r["t_online"] else "offline_target" if r["t_id"] else
                            "failed" if r["status"] == "failed" else "waiting")
        items.append(MigrationItem(
            id=r["id"], serial=r["serial"], customer_id=r["customer_id"], customer_name=r["customer_name"],
            source_pon=r["source_pon"], source_onu_index=r["source_onu_index"], target_pon=r["target_pon"],
            target_onu_index=r["target_onu_index"], state=state, status=r["status"], last_error=r["last_error"],
            removal=r["removal"], removal_error=r["removal_error"], output=r["output"],
            found_at=f"{r['found_pon']} · ONU {r['t_index']}" if r["t_id"] else None,
            wrong_position=bool(r["t_id"]) and (r["t_pon_id"] != r["target_pon_id"] or r["t_index"] != r["target_onu_index"]),
            rx_dbm=r["rx_dbm"], onu_id=r["t_id"], arrived_at=r["last_change_at"] if r["t_online"] else None))
    windows = []
    for w in await db.fetch(
            """
            SELECT w.id, p.name AS pon, w.starts_at, w.ends_at, w.cancelled_at,
                   (SELECT coalesce(jsonb_object_agg(status, n), '{}') FROM
                      (SELECT cm.status, count(*) AS n FROM customer_messages cm
                        WHERE cm.source_type = 'maintenance' AND cm.source_id = w.id GROUP BY 1) x) AS messages
            FROM maintenance_windows w LEFT JOIN pon_ports p ON p.id = w.pon_id
            WHERE w.migration_id = $1 ORDER BY p.name
            """, migration_id):
        data = dict(w)
        if isinstance(data["messages"], str):
            data["messages"] = json.loads(data["messages"])
        windows.append(MigrationWindow(**data))
    summary = _summary(m).model_dump()
    extra = {k: m[k] for k in ("line_profile_id", "srv_profile_id", "vlan", "user_vlan", "gemport", "keep_onu_index",
                               "description", "remove_from_source", "notes", "onu_type")}
    notify = {k: (w0[k] if w0 else None) for k in ("whatsapp_account_id", "msg_before", "msg_after")}
    return MigrationDetail(**summary, **extra, **notify, notify_before_h=w0["notify_before_h"] if w0 else 24,
                           pairs=pairs, items=items, windows=windows)


@router.get("/{migration_id}", response_model=MigrationDetail, summary="Plano e acompanhamento ao vivo")
async def get_migration(migration_id: UUID, user: User, db: TenantDb) -> MigrationDetail:
    return await _detail(db, migration_id)


# ------------------------------------------------------------------ ações

async def script_for(db, olt_id: UUID, action: str) -> dict | cs.Script | None:
    """O script que a OLT usa: o escolhido nela, o padrão do provedor, ou o modelo da Lumio."""
    col = "provision_script_id" if action == "provision" else "remove_script_id"
    row = await db.fetchrow(
        f"SELECT c.* FROM olts o JOIN cli_scripts c ON c.vendor = o.vendor AND c.action = $2 "
        f"AND (c.id = o.{col} OR (o.{col} IS NULL AND c.is_default)) WHERE o.id = $1 LIMIT 1", olt_id, action)
    if row is not None:
        return dict(row)
    olt = await db.fetchrow("SELECT vendor, model FROM olts WHERE id = $1", olt_id)
    return cs.builtin_for(olt and olt["vendor"], olt and olt["model"], action)


def script_name(script) -> str:
    return script["name"] if isinstance(script, dict) else script.name


@router.post("", response_model=MigrationDetail, status_code=status.HTTP_201_CREATED,
             summary="Cria a migração (plano + janelas de manutenção + avisos aos clientes)")
async def create_migration(body: MigrationIn, user: Admin, db: TenantDb, request: Request) -> MigrationDetail:
    plan = await _plan(db, body)
    if plan.errors:
        raise HTTPException(status.HTTP_409_CONFLICT, "; ".join(plan.errors))
    if not plan.items:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "nenhuma ONU para migrar nas PONs escolhidas")
    if body.execute_on_olt:
        olts = await db.fetch("SELECT name, cli_user IS NOT NULL AND cli_password_enc IS NOT NULL AS has_cli "
                              "FROM olts WHERE id = ANY($1::uuid[])",
                              [body.target_olt_id] + ([body.source_olt_id] if body.remove_from_source else []))
        if missing := [o["name"] for o in olts if not o["has_cli"]]:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                                "cadastre o acesso SSH/Telnet da OLT " + " e da ".join(missing) + " (OLTs > editar)")
        script = await script_for(db, body.target_olt_id, "provision")
        has_vlan = True if body.vlan is not None or all(p.vlan for p in body.pairs) else None
        given = {"perfil_linha": body.line_profile_id, "perfil_servico": body.srv_profile_id, "vlan": has_vlan,
                 "vlan_cliente": has_vlan, "gemport": body.gemport, "tipo_onu": body.onu_type}
        remove = await script_for(db, body.source_olt_id, "remove") if body.remove_from_source else None
        if script is None or (body.remove_from_source and remove is None):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                                "não há script para o fabricante desta OLT (cadastre em Scripts de OLT)")
        needed = cs.requirements(script)
        if remove is not None:
            needed += [f for f in cs.requirements(remove) if f not in needed]
        if missing := [cs.FIELD_LABEL[f] for f in needed if given.get(f) is None]:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                                "para executar na OLT, informe: " + ", ".join(missing)
                                + f" (o script {script_name(script)!r} usa)")
    if body.whatsapp_account_id and not await db.fetchval("SELECT 1 FROM whatsapp_accounts WHERE id = $1",
                                                          body.whatsapp_account_id):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "conta de WhatsApp não encontrada")
    if body.notify_customers and not await db.fetchval("SELECT 1 FROM whatsapp_accounts WHERE enabled LIMIT 1"):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            "cadastre uma conta de WhatsApp (Mensagens aos clientes) para avisar os clientes")
    migration_id = await db.fetchval(
        """
        INSERT INTO olt_migrations (tenant_id, name, source_olt_id, target_olt_id, starts_at, ends_at, line_profile_id,
            srv_profile_id, vlan, user_vlan, gemport, keep_onu_index, description, execute_on_olt, remove_from_source,
            notes, created_by, onu_type)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16, $17, $18) RETURNING id
        """, user.tenant_id, body.name.strip(), body.source_olt_id, body.target_olt_id, body.starts_at, body.ends_at,
        body.line_profile_id, body.srv_profile_id, body.vlan, body.user_vlan, body.gemport, body.keep_onu_index,
        body.description.strip() or "{cliente}", body.execute_on_olt, body.remove_from_source,
        (body.notes or "").strip() or None, user.user_id, body.onu_type)
    await db.executemany(
        "INSERT INTO olt_migration_pons (migration_id, tenant_id, source_pon_id, target_pon_id, vlan) "
        "VALUES ($1, $2, $3, $4, $5)",
        [(migration_id, user.tenant_id, p.source_pon_id, p.target_pon_id, p.vlan) for p in body.pairs])
    await db.executemany(
        "INSERT INTO olt_migration_items (tenant_id, migration_id, serial, customer_id, customer_name, source_pon_id, "
        "source_onu_index, target_pon_id, target_onu_index) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)",
        [(user.tenant_id, migration_id, i.serial, i.customer_id, i.customer_name, i.source_pon_id, i.source_onu_index,
          i.target_pon_id, i.target_onu_index) for i in plan.items])
    for p in plan.pairs:
        await db.execute(
            "INSERT INTO maintenance_windows (tenant_id, olt_id, pon_id, reason, starts_at, ends_at, created_by, kind, "
            "notify_customers, whatsapp_account_id, notify_before_h, msg_before, msg_after, migration_id) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7, 'migracao', $8, $9, $10, $11, $12, $13)",
            user.tenant_id, body.source_olt_id, p.source_pon_id,
            f"Migração \"{body.name.strip()}\": PON {p.source_pon} -> {plan.target_olt} PON {p.target_pon}"[:300],
            body.starts_at, body.ends_at, user.user_id, body.notify_customers, body.whatsapp_account_id,
            body.notify_before_h, body.msg_before, body.msg_after, migration_id)
    await audit(db, user.tenant_id, user.user_id, "migration.create", request=request, target_type="migration",
                target_id=migration_id, label=body.name,
                details={"source": plan.source_olt, "target": plan.target_olt, "onus": len(plan.items),
                         "pons": [f"{p.source_pon} -> {p.target_pon}" for p in plan.pairs],
                         "execute_on_olt": body.execute_on_olt, "notify_customers": body.notify_customers})
    return await _detail(db, migration_id)


async def _current(db: asyncpg.Connection, migration_id: UUID) -> asyncpg.Record:
    m = await db.fetchrow("SELECT * FROM olt_migrations WHERE id = $1", migration_id)
    if m is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "migração não encontrada")
    return m


@router.post("/{migration_id}/start", response_model=MigrationDetail,
             summary="Começa agora (antecipa a janela, se ainda não começou)")
async def start_migration(migration_id: UUID, user: Admin, db: TenantDb, request: Request) -> MigrationDetail:
    m = await _current(db, migration_id)
    if m["status"] != "planned":
        raise HTTPException(status.HTTP_409_CONFLICT, "a migração já começou ou terminou")
    await db.execute("UPDATE olt_migrations SET status = 'running', started_at = now(), "
                     "starts_at = least(starts_at, now()) WHERE id = $1", migration_id)
    await db.execute("UPDATE maintenance_windows SET starts_at = least(starts_at, now()) "
                     "WHERE migration_id = $1 AND cancelled_at IS NULL", migration_id)
    await audit(db, user.tenant_id, user.user_id, "migration.start", request=request, target_type="migration",
                target_id=migration_id, label=m["name"])
    if m["execute_on_olt"]:
        await wake_collector(request)
    return await _detail(db, migration_id)


@router.post("/{migration_id}/retry", response_model=MigrationDetail,
             summary="Manda de novo à OLT as ONUs que falharam")
async def retry_migration(migration_id: UUID, user: Admin, db: TenantDb, request: Request) -> MigrationDetail:
    m = await _current(db, migration_id)
    if m["status"] != "running" or not m["execute_on_olt"]:
        raise HTTPException(status.HTTP_409_CONFLICT, "só dá para tentar de novo com a migração em andamento e "
                                                      "executada pela Lumio")
    n = await db.fetchval(
        "WITH a AS (UPDATE olt_migration_items SET status = 'pending', last_error = NULL "
        "           WHERE migration_id = $1 AND status = 'failed' RETURNING 1), "
        "     b AS (UPDATE olt_migration_items SET removal = NULL, removal_error = NULL "
        "           WHERE migration_id = $1 AND removal = 'failed' RETURNING 1) "
        "SELECT (SELECT count(*) FROM a) + (SELECT count(*) FROM b)", migration_id)
    await audit(db, user.tenant_id, user.user_id, "migration.retry", request=request, target_type="migration",
                target_id=migration_id, label=m["name"], details={"items": n})
    await wake_collector(request)
    return await _detail(db, migration_id)


@router.post("/{migration_id}/finish", response_model=MigrationDetail,
             summary="Conclui: encerra as janelas (sai o aviso \"ao finalizar\")")
async def finish_migration(migration_id: UUID, user: Admin, db: TenantDb, request: Request) -> MigrationDetail:
    m = await _current(db, migration_id)
    if m["status"] not in ("planned", "running"):
        raise HTTPException(status.HTTP_409_CONFLICT, "a migração já terminou")
    await db.execute("UPDATE olt_migrations SET status = 'done', finished_at = now(), "
                     "started_at = coalesce(started_at, now()), ends_at = now() WHERE id = $1", migration_id)
    # janela que já começou termina agora (o aviso "ao finalizar" sai); a que nem começou é cancelada
    await db.execute("UPDATE maintenance_windows SET ends_at = now() "
                     "WHERE migration_id = $1 AND cancelled_at IS NULL AND starts_at <= now() AND ends_at > now()",
                     migration_id)
    await _cancel_windows(db, migration_id, "migração concluída antes do início")
    detail = await _detail(db, migration_id)
    await audit(db, user.tenant_id, user.user_id, "migration.finish", request=request, target_type="migration",
                target_id=migration_id, label=m["name"], details={"arrived": detail.arrived, "total": detail.total})
    return detail


async def _cancel_windows(db: asyncpg.Connection, migration_id: UUID, reason: str) -> None:
    ids = [r["id"] for r in await db.fetch(
        "UPDATE maintenance_windows SET cancelled_at = now() "
        "WHERE migration_id = $1 AND cancelled_at IS NULL AND starts_at > now() RETURNING id", migration_id)]
    if ids:
        await db.execute("UPDATE customer_messages SET status = 'cancelled', last_error = $2 "
                         "WHERE source_type = 'maintenance' AND source_id = ANY($1::uuid[]) AND status = 'pending'",
                         ids, reason)


@router.post("/{migration_id}/cancel", response_model=MigrationDetail, summary="Cancela a migração")
async def cancel_migration(migration_id: UUID, user: Admin, db: TenantDb, request: Request) -> MigrationDetail:
    m = await _current(db, migration_id)
    if m["status"] not in ("planned", "running"):
        raise HTTPException(status.HTTP_409_CONFLICT, "a migração já terminou")
    await db.execute("UPDATE olt_migrations SET status = 'cancelled', finished_at = now() WHERE id = $1", migration_id)
    await db.execute("UPDATE olt_migration_items SET status = 'skipped' WHERE migration_id = $1 AND status = 'pending'",
                     migration_id)
    # em andamento: a janela termina já, sem aviso "ao finalizar" (marca como enviado)
    await db.execute("UPDATE maintenance_windows SET ends_at = now(), after_queued_at = now() "
                     "WHERE migration_id = $1 AND cancelled_at IS NULL AND starts_at <= now() AND ends_at > now()",
                     migration_id)
    await _cancel_windows(db, migration_id, "migração cancelada")
    await audit(db, user.tenant_id, user.user_id, "migration.cancel", request=request, target_type="migration",
                target_id=migration_id, label=m["name"])
    return await _detail(db, migration_id)


# ------------------------------------------------------------------ coletor

class CollectorItem(BaseModel):
    """Uma ONU para o coletor: onde conectar e os comandos já preenchidos."""
    id: UUID
    action: Literal["provision", "remove"]
    migration_id: UUID
    migration_name: str
    serial: str
    olt_id: UUID
    olt_name: str
    host: str | None
    cli_protocol: str
    cli_port: int | None
    cli_user: str
    cli_password: str
    pon: str
    onu_index: int
    script_name: str
    session_start: list[str]
    commands: list[str]
    recover: list[str]
    error_patterns: list[str]
    ignore_patterns: list[str]


class ItemResult(BaseModel):
    action: Literal["provision", "remove"]
    ok: bool
    error: str | None = Field(None, max_length=1000)
    output: str = Field("", max_length=8000)


@internal.post("/claim", response_model=list[CollectorItem],
               summary="Pega as ONUs a provisionar (ou tirar da origem), com o acesso CLI decifrado")
async def claim_items(request: Request) -> list[CollectorItem]:
    out, failed = [], []
    async with system_tx(pool(request)) as conn:
        rows = await conn.fetch("SELECT * FROM lumio_claim_migration_items()")
    c = cipher(request)
    for r in rows:
        script = ({**dict(r), "name": r["script_name"]} if r["script_name"]
                  else cs.builtin_for(r["vendor"], r["model"], r["action"]))
        try:
            if not r["cli_user"] or not r["cli_password_enc"]:
                raise ValueError(f"cadastre o acesso SSH/Telnet da OLT {r['olt_name']} (OLTs > editar)")
            if not r["host"]:
                raise ValueError(f"a OLT {r['olt_name']} está sem endereço")
            if script is None:
                raise ValueError(f"não há script para {r['vendor']} (cadastre em Scripts de OLT)")
            password = c.decrypt(r["cli_password_enc"])
            ready = cs.render(script, dict(r), password)
        except ValueError as e:
            failed.append((r["id"], r["action"], str(e)))
            continue
        out.append(CollectorItem(**{k: r[k] for k in CollectorItem.model_fields if k in r.keys() and k not in ready},
                                 cli_password=password, **ready))
    if failed:       # não dá para mandar à OLT: já volta como falha, com o motivo
        async with system_tx(pool(request)) as conn:
            for item_id, action, error in failed:
                await conn.execute("SELECT lumio_finish_migration_item($1, $2, false, $3, '')", item_id, action, error)
    return out


@internal.post("/items/{item_id}/result", status_code=status.HTTP_204_NO_CONTENT,
               summary="O coletor informa o que a OLT respondeu")
async def item_result(item_id: UUID, body: ItemResult, request: Request) -> None:
    async with system_tx(pool(request)) as conn:
        ok = await conn.fetchval("SELECT lumio_finish_migration_item($1, $2, $3, $4, $5)",
                                 item_id, body.action, body.ok, body.error, body.output)
    if not ok:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "item não encontrado ou já finalizado")
