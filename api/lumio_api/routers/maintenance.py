"""Janelas de manutenção programada: durante a janela, os alarmes da OLT (ou de
uma PON) aparecem no painel marcados "em manutenção" e não disparam e-mail."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, status
from lumio_worker import messages
from pydantic import BaseModel, Field, field_validator, model_validator

from ..audit import audit
from ..deps import TenantDb, User

router = APIRouter(prefix="/maintenance", tags=["manutenção"])

MAX_DURATION = timedelta(days=7)
State = Literal["active", "scheduled", "finished", "cancelled"]
Kind = Literal["preventiva", "corretiva", "emergencial", "troca_equipamento", "migracao"]


class MaintenanceIn(BaseModel):
    olt_id: UUID
    pon_id: UUID | None = None           # sem PON: a OLT inteira
    reason: str = Field(min_length=3, max_length=300, examples=["Troca da placa GPON 0/1"])
    starts_at: datetime
    ends_at: datetime
    kind: Kind = "preventiva"
    # aviso aos clientes afetados por WhatsApp (antes e ao finalizar)
    notify_customers: bool = False
    whatsapp_account_id: UUID | None = None      # sem conta: a padrão
    notify_before_h: int = Field(24, ge=0, le=168, description="horas antes do início para o aviso")
    msg_before: str | None = Field(None, max_length=900, description="vazio: o texto do tipo de manutenção")
    msg_after: str | None = Field(None, max_length=900)

    @field_validator("msg_before", "msg_after")
    @classmethod
    def check_text(cls, v: str | None) -> str | None:
        if v is None or not v.strip():
            return None
        if len(v.strip()) < 10:
            raise ValueError("texto muito curto")
        if bad := messages.unknown_placeholders(v):
            raise ValueError("campo desconhecido: " + ", ".join("{" + b + "}" for b in bad))
        return v.strip()

    @model_validator(mode="after")
    def check_period(self) -> "MaintenanceIn":
        if self.starts_at.tzinfo is None or self.ends_at.tzinfo is None:
            raise ValueError("informe data e hora com fuso (ex.: 2026-11-08T02:00:00-03:00)")
        if self.ends_at <= self.starts_at:
            raise ValueError("o fim precisa ser depois do início")
        if self.ends_at - self.starts_at > MAX_DURATION:
            raise ValueError("a janela pode durar no máximo 7 dias")
        if self.ends_at <= datetime.now(timezone.utc):
            raise ValueError("o fim da janela já passou")
        return self


class MaintenanceOut(BaseModel):
    id: UUID
    olt_id: UUID
    olt_name: str
    pon_id: UUID | None
    pon: str | None
    reason: str
    starts_at: datetime
    ends_at: datetime
    created_by: str | None
    created_at: datetime
    cancelled_at: datetime | None
    state: State
    alarms_silenced: int                 # alarmes abertos durante a janela (sem aviso)
    kind: Kind
    notify_customers: bool
    whatsapp_account_id: UUID | None
    notify_before_h: int
    msg_before: str | None
    msg_after: str | None
    before_queued_at: datetime | None
    after_queued_at: datetime | None
    messages: dict[str, int]             # mensagens aos clientes por status (sent, failed, skipped...)
    migration_id: UUID | None = None     # janela criada por uma migração de OLT/PON


class Audience(BaseModel):
    customers: int                       # clientes com ONU na OLT/PON
    with_phone: int                      # com celular válido (recebem)
    opted_out: int                       # pediram para não receber
    without_phone: int


SELECT = """
    SELECT m.*, o.name AS olt_name, p.name AS pon, u.name AS created_by_name,
           CASE WHEN m.cancelled_at IS NOT NULL THEN 'cancelled'
                WHEN now() < m.starts_at THEN 'scheduled'
                WHEN now() < m.ends_at THEN 'active'
                ELSE 'finished' END AS state,
           (SELECT count(*) FROM alarms a WHERE a.maintenance_id = m.id AND a.parent_id IS NULL) AS alarms_silenced,
           (SELECT coalesce(jsonb_object_agg(status, n), '{}') FROM
              (SELECT cm.status, count(*) AS n FROM customer_messages cm
                WHERE cm.source_type = 'maintenance' AND cm.source_id = m.id GROUP BY 1) x) AS messages
    FROM maintenance_windows m
    JOIN olts o ON o.id = m.olt_id
    LEFT JOIN pon_ports p ON p.id = m.pon_id
    LEFT JOIN users u ON u.id = m.created_by
"""


def to_out(row) -> MaintenanceOut:
    data = dict(row)
    data["created_by"] = data.pop("created_by_name")
    if isinstance(data["messages"], str):
        data["messages"] = json.loads(data["messages"])
    return MaintenanceOut(**{k: v for k, v in data.items() if k in MaintenanceOut.model_fields})


async def fetch_one(db, window_id: UUID) -> MaintenanceOut:
    row = await db.fetchrow(SELECT + " WHERE m.id = $1", window_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "janela de manutenção não encontrada")
    return to_out(row)


@router.get("", response_model=list[MaintenanceOut], summary="Janelas em andamento, agendadas e as recentes")
async def list_windows(user: User, db: TenantDb, current: bool = False) -> list[MaintenanceOut]:
    """`current=true`: só as em andamento (faixa de aviso do painel). Sem filtro: em andamento e
    agendadas primeiro, depois as encerradas/canceladas dos últimos 30 dias."""
    if current:
        where = "WHERE m.cancelled_at IS NULL AND m.starts_at <= now() AND m.ends_at > now()"
    else:
        where = "WHERE m.ends_at > now() - interval '30 days'"
    rows = await db.fetch(
        SELECT + where + " ORDER BY (m.cancelled_at IS NULL AND m.ends_at > now()) DESC, m.starts_at DESC LIMIT 200")
    return [to_out(r) for r in rows]


@router.post("", response_model=MaintenanceOut, status_code=status.HTTP_201_CREATED,
             summary="Agenda uma janela de manutenção (OLT inteira ou uma PON)")
async def create_window(body: MaintenanceIn, user: User, db: TenantDb, request: Request) -> MaintenanceOut:
    if not await db.fetchval("SELECT 1 FROM olts WHERE id = $1", body.olt_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "OLT não encontrada")
    if body.pon_id and not await db.fetchval("SELECT 1 FROM pon_ports WHERE id = $1 AND olt_id = $2",
                                             body.pon_id, body.olt_id):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "a PON não é desta OLT")
    if body.whatsapp_account_id and not await db.fetchval("SELECT 1 FROM whatsapp_accounts WHERE id = $1",
                                                          body.whatsapp_account_id):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "conta de WhatsApp não encontrada")
    if body.notify_customers and not await db.fetchval("SELECT 1 FROM whatsapp_accounts WHERE enabled LIMIT 1"):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            "cadastre uma conta de WhatsApp (Mensagens aos clientes) para avisar os clientes")
    window_id = await db.fetchval(
        "INSERT INTO maintenance_windows (tenant_id, olt_id, pon_id, reason, starts_at, ends_at, created_by, kind, "
        "notify_customers, whatsapp_account_id, notify_before_h, msg_before, msg_after) "
        "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13) RETURNING id",
        user.tenant_id, body.olt_id, body.pon_id, body.reason.strip(), body.starts_at, body.ends_at, user.user_id,
        body.kind, body.notify_customers, body.whatsapp_account_id, body.notify_before_h, body.msg_before,
        body.msg_after,
    )
    w = await fetch_one(db, window_id)
    await audit(db, user.tenant_id, user.user_id, "maintenance.create", request=request, target_type="maintenance",
                target_id=window_id, label=where(w),
                details={"reason": w.reason, "starts_at": w.starts_at, "ends_at": w.ends_at, "kind": w.kind,
                         "notify_customers": w.notify_customers})
    return w


@router.get("/audience", response_model=Audience, summary="Quantos clientes a janela afeta e quantos recebem o aviso")
async def audience(olt_id: UUID, user: User, db: TenantDb, pon_id: UUID | None = None) -> Audience:
    rows = await db.fetch(
        "SELECT DISTINCT ON (c.id) c.phone, c.whatsapp_opt_out FROM customers c "
        "JOIN onus n ON n.tenant_id = c.tenant_id AND n.serial = c.onu_serial "
        "WHERE n.olt_id = $1 AND ($2::uuid IS NULL OR n.pon_id = $2) ORDER BY c.id", olt_id, pon_id)
    opted = sum(1 for r in rows if r["whatsapp_opt_out"])
    ok = sum(1 for r in rows if not r["whatsapp_opt_out"] and messages.normalize_phone(r["phone"]))
    return Audience(customers=len(rows), with_phone=ok, opted_out=opted, without_phone=len(rows) - ok - opted)


def where(w: MaintenanceOut) -> str:
    return f"{w.olt_name} · PON {w.pon}" if w.pon else w.olt_name


@router.post("/{window_id}/end", response_model=MaintenanceOut,
             summary="Encerra agora (em andamento) ou cancela (agendada)")
async def end_window(window_id: UUID, user: User, db: TenantDb, request: Request) -> MaintenanceOut:
    w = await fetch_one(db, window_id)
    if w.state == "scheduled":
        await db.execute("UPDATE maintenance_windows SET cancelled_at = now() WHERE id = $1", window_id)
        await db.execute("UPDATE customer_messages SET status = 'cancelled', last_error = 'manutenção cancelada' "
                         "WHERE source_type = 'maintenance' AND source_id = $1 AND status = 'pending'", window_id)
    elif w.state == "active":
        await db.execute("UPDATE maintenance_windows SET ends_at = now() WHERE id = $1", window_id)
    else:
        raise HTTPException(status.HTTP_409_CONFLICT, "a janela já terminou")
    await audit(db, user.tenant_id, user.user_id, "maintenance.cancel" if w.state == "scheduled" else "maintenance.end",
                request=request, target_type="maintenance", target_id=window_id, label=where(w),
                details={"reason": w.reason})
    return await fetch_one(db, window_id)
