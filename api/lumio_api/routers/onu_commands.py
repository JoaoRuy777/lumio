"""Comandos na ONU (reinício e sinal ao vivo). A API só registra o pedido: quem executa na OLT é o
coletor, que está na rede do provedor (veja db/migrations/0016_onu_commands.sql e 0033_onu_signal.sql)."""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field

from ..audit import audit
from ..db import system_tx
from ..deps import TenantDb, User, cipher, pool, service_auth

log = logging.getLogger("lumio_api.onu_commands")
router = APIRouter(tags=["comandos na ONU"])
internal = APIRouter(prefix="/internal/collector/commands", tags=["interno"], dependencies=[Depends(service_auth)])

WAKE_KEY = "lumio:commands:wake"     # Redis: o coletor espera aqui (BLPOP) para executar na hora
COOLDOWN_MIN = 3                     # um reinício por ONU a cada 3 min

CommandStatus = Literal["pending", "sent", "done", "failed"]


class RebootIn(BaseModel):
    reason: str | None = Field(None, max_length=200)


class CommandOut(BaseModel):
    id: UUID
    action: Literal["reboot"]
    status: CommandStatus
    reason: str | None
    error: str | None
    requested_by_name: str | None
    created_at: datetime
    sent_at: datetime | None
    finished_at: datetime | None


class SignalResult(BaseModel):
    serial: str = Field("", max_length=64)
    online: bool
    rx_dbm: float | None = Field(None, ge=-100, le=100)
    tx_dbm: float | None = Field(None, ge=-100, le=100)
    cause: str | None = Field(None, max_length=50)


class SignalOut(BaseModel):
    id: UUID
    status: CommandStatus
    error: str | None
    result: SignalResult | None
    created_at: datetime
    finished_at: datetime | None


class CollectorCommand(BaseModel):
    id: UUID
    action: Literal["reboot", "signal"]
    olt_id: UUID
    olt_name: str
    host: str
    snmp_port: int
    vendor: str | None
    community: str               # reinício: a de escrita, se houver; o resto: a de leitura
    pon: str
    onu_index: int
    serial: str | None


class CommandResult(BaseModel):
    ok: bool
    error: str | None = Field(None, max_length=1000)
    result: SignalResult | None = None       # só na consulta de sinal


COMMAND_SELECT = ("SELECT c.*, u.name AS requested_by_name FROM onu_commands c "
                  "LEFT JOIN users u ON u.id = c.requested_by")


async def wake_collector(request: Request) -> None:
    """Acorda o coletor pelo Redis; sem Redis (ou com ele fora), a varredura dele pega em até 15 s."""
    redis = getattr(request.app.state, "redis", None)
    if redis is None:
        return
    try:
        await redis.lpush(WAKE_KEY, "1")
        await redis.ltrim(WAKE_KEY, 0, 9)
    except Exception as e:  # noqa: BLE001 - o pedido já está salvo; o aviso é só para ser mais rápido
        log.warning("não consegui avisar o coletor pelo Redis: %s", e)


@router.post("/onus/{onu_id}/reboot", response_model=CommandOut, status_code=status.HTTP_202_ACCEPTED,
             summary="Reinicia a ONU (o coletor manda o comando à OLT; acompanhe em /onus/{id}/commands)")
async def reboot_onu(onu_id: UUID, body: RebootIn, user: User, db: TenantDb, request: Request,
                     background: BackgroundTasks) -> CommandOut:
    onu = await db.fetchrow(
        "SELECT n.id, n.serial, n.onu_index, n.olt_id, o.name AS olt_name, o.host, p.name AS pon "
        "FROM onus n JOIN olts o ON o.id = n.olt_id JOIN pon_ports p ON p.id = n.pon_id WHERE n.id = $1", onu_id)
    if onu is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "ONU não encontrada")
    if not onu["host"]:
        raise HTTPException(status.HTTP_409_CONFLICT, "a OLT desta ONU não tem endereço cadastrado")
    busy = await db.fetchval(
        "SELECT 1 FROM onu_commands WHERE onu_id = $1 AND action = 'reboot' AND "
        "(status IN ('pending', 'sent') OR (status = 'done' AND finished_at > now() - make_interval(mins => $2)))",
        onu_id, COOLDOWN_MIN)
    if busy:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"esta ONU já foi mandada reiniciar; aguarde {COOLDOWN_MIN} minutos para pedir de novo")
    reason = (body.reason or "").strip() or None
    command_id = await db.fetchval(
        "INSERT INTO onu_commands (tenant_id, onu_id, olt_id, action, requested_by, reason) "
        "VALUES ($1, $2, $3, 'reboot', $4, $5) RETURNING id",
        user.tenant_id, onu_id, onu["olt_id"], user.user_id, reason)
    await audit(db, user.tenant_id, user.user_id, "onu.reboot", request=request, target_type="onu", target_id=onu_id,
                label=onu["serial"] or f"{onu['olt_name']} {onu['pon']} #{onu['onu_index']}",
                details={"olt": onu["olt_name"], "pon": onu["pon"], "onu": onu["onu_index"], "reason": reason})
    row = await db.fetchrow(COMMAND_SELECT + " WHERE c.id = $1", command_id)
    background.add_task(wake_collector, request)     # depois do COMMIT: antes, o coletor acorda e não acha o pedido
    return CommandOut(**dict(row))


def to_signal(row) -> SignalOut:
    result = row["result"]
    return SignalOut(**{k: row[k] for k in ("id", "status", "error", "created_at", "finished_at")},
                     result=json.loads(result) if isinstance(result, str) else result)


@router.post("/onus/{onu_id}/signal", response_model=SignalOut, status_code=status.HTTP_202_ACCEPTED,
             summary="Lê o sinal da ONU na OLT agora (só leitura; acompanhe em /onus/{id}/signal/{pedido})")
async def read_signal(onu_id: UUID, user: User, db: TenantDb, request: Request,
                      background: BackgroundTasks) -> SignalOut:
    onu = await db.fetchrow("SELECT n.olt_id, o.host FROM onus n JOIN olts o ON o.id = n.olt_id WHERE n.id = $1", onu_id)
    if onu is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "ONU não encontrada")
    if not onu["host"]:
        raise HTTPException(status.HTTP_409_CONFLICT, "a OLT desta ONU não tem endereço cadastrado")
    # clique repetido (ou dois operadores no mesmo cliente): uma leitura só na OLT
    row = await db.fetchrow(
        "SELECT * FROM onu_commands WHERE onu_id = $1 AND action = 'signal' AND status IN ('pending', 'sent') "
        "AND created_at > now() - interval '30 seconds' ORDER BY created_at DESC LIMIT 1", onu_id)
    if row is None:
        row = await db.fetchrow(
            "INSERT INTO onu_commands (tenant_id, onu_id, olt_id, action, requested_by) "
            "VALUES ($1, $2, $3, 'signal', $4) RETURNING *", user.tenant_id, onu_id, onu["olt_id"], user.user_id)
    background.add_task(wake_collector, request)     # depois do COMMIT: antes, o coletor acorda e não acha o pedido
    return to_signal(row)


@router.get("/onus/{onu_id}/signal/{command_id}", response_model=SignalOut, summary="Resultado da consulta de sinal")
async def signal_result(onu_id: UUID, command_id: UUID, user: User, db: TenantDb) -> SignalOut:
    row = await db.fetchrow("SELECT * FROM onu_commands WHERE id = $1 AND onu_id = $2 AND action = 'signal'", command_id, onu_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "consulta não encontrada")
    return to_signal(row)


@router.get("/onus/{onu_id}/commands", response_model=list[CommandOut],
            summary="Últimos reinícios pedidos para a ONU (consulta de sinal não entra)")
async def onu_commands(onu_id: UUID, user: User, db: TenantDb,
                       limit: Annotated[int, Query(ge=1, le=50)] = 10) -> list[CommandOut]:
    rows = await db.fetch(COMMAND_SELECT + " WHERE c.onu_id = $1 AND c.action = 'reboot' ORDER BY c.created_at DESC LIMIT $2", onu_id, limit)
    return [CommandOut(**dict(r)) for r in rows]


# ------------------------------------------------------------------ coletor

@internal.post("/claim", response_model=list[CollectorCommand],
               summary="Pega os comandos pendentes de todos os provedores (com a community decifrada)")
async def claim_commands(request: Request) -> list[CollectorCommand]:
    async with system_tx(pool(request)) as conn:
        rows = await conn.fetch("SELECT * FROM lumio_claim_onu_commands()")
    c = cipher(request)
    out = []
    for r in rows:
        enc = (r["community_write_enc"] if r["action"] == "reboot" else None) or r["community_enc"]
        out.append(CollectorCommand(**{k: r[k] for k in CollectorCommand.model_fields if k in r.keys()},
                                    community=c.decrypt(enc) if enc else ""))
    return out


@internal.post("/{command_id}/result", status_code=status.HTTP_204_NO_CONTENT,
               summary="O coletor informa se a OLT aceitou o comando")
async def command_result(command_id: UUID, body: CommandResult, request: Request) -> None:
    async with system_tx(pool(request)) as conn:
        ok = await conn.fetchval("SELECT lumio_finish_onu_command($1, $2, $3, $4::jsonb)", command_id, body.ok, body.error,
                                 body.result.model_dump_json() if body.result else None)
    if not ok:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "comando não encontrado ou já finalizado")
