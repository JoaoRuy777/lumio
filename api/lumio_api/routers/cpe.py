"""O que o ACS TR-069 sabe da ONU (lido pelo coletor e guardado pelo worker em onu_cpe).

- GET /onus/{id}/cpe   PPPoE em uso x cadastrado, WAN, telefone, aparelhos conectados e
                       alertas do ACS; null se o ACS não conhece a ONU (ou não está integrado)

Rotas do coletor (token de serviço):
- GET  /internal/collector/acs                   provedores com a API do ACS configurada
- POST /internal/collector/acs/{tenant}/status   resultado da leitura (aparece em Minha conta)
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from ..db import system_tx
from ..deps import TenantDb, User, cipher, pool, service_auth

router = APIRouter(tags=["integração ACS"])
internal = APIRouter(prefix="/internal/collector/acs", tags=["interno"], dependencies=[Depends(service_auth)])

STALE_S = 30 * 60        # sem Inform há mais que isso: a CPE não está falando com o ACS


def normalize_mac(value: str | None) -> str | None:
    """'aa-bb-cc-dd-ee-ff', 'aabb.ccdd.eeff', 'aabbccddeeff' -> 'AA:BB:CC:DD:EE:FF' (None se não for MAC)."""
    hexes = re.sub(r"[^0-9A-Fa-f]", "", value or "")
    if len(hexes) != 12 or len(re.sub(r"[0-9A-Fa-f:.\-\s]", "", value or "")) > 0:
        return None
    return ":".join(hexes[i:i + 2] for i in range(0, 12, 2)).upper()


def _json(value):
    return json.loads(value) if isinstance(value, str) else (value or [])


class CpeHost(BaseModel):
    mac: str
    ip: str | None = None
    name: str | None = None
    active: bool | None = None
    interface: str | None = None       # Wi-Fi, cabo...


class CpeVoipLine(BaseModel):
    line: int
    enabled: bool | None = None
    status: str | None = None          # registrada, registrando, erro de rede...
    registered: bool = False
    username: str | None = None
    number: str | None = None
    server: str | None = None


class CpeAlert(BaseModel):
    rule: str
    title: str
    opened: float | None = None


class OnuCpe(BaseModel):
    serial: str
    acs_id: str
    model: str | None
    sw_version: str | None
    online: bool                       # falando com o ACS agora
    last_inform: datetime | None
    uptime_s: int | None               # tempo ligado agora (estimado desde a leitura)
    pppoe: str | None                  # login em uso
    pppoe_expected: str | None         # login cadastrado no ACS para este serial
    pppoe_swapped: bool                # o ACS acusou PPPoE trocado
    client: str | None
    wan_status: str | None
    wan_ip: str | None
    ssid: str | None
    voip: list[CpeVoipLine]
    hosts: list[CpeHost]
    acs_alerts: list[CpeAlert]
    tree_read_at: datetime | None      # última leitura completa da ONU pelo ACS
    updated_at: datetime


@router.get("/onus/{onu_id}/cpe", response_model=OnuCpe | None,
            summary="Dados do ACS TR-069 da ONU (PPPoE, WAN, telefone, aparelhos conectados)")
async def onu_cpe(onu_id: UUID, user: User, db: TenantDb) -> OnuCpe | None:
    serial = await db.fetchrow("SELECT serial FROM onus WHERE id = $1", onu_id)
    if serial is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "ONU não encontrada")
    r = await db.fetchrow(
        """
        SELECT c.*, extract(epoch FROM now() - c.updated_at)::int AS age_s,
               extract(epoch FROM now() - c.last_inform)::int AS inform_age_s
        FROM onu_cpe c WHERE c.serial_key = lumio_serial_key($1)
        """, serial["serial"])
    if r is None or not serial["serial"]:
        return None
    online = bool(r["online"]) and r["inform_age_s"] is not None and r["inform_age_s"] < STALE_S
    uptime = r["uptime_s"] + r["age_s"] if online and r["uptime_s"] is not None else None
    alerts = [CpeAlert(**a) for a in _json(r["acs_alerts"])]
    return OnuCpe(
        serial=r["serial"], acs_id=r["acs_id"], model=r["model"], sw_version=r["sw_version"], online=online,
        last_inform=r["last_inform"], uptime_s=uptime, pppoe=r["pppoe"], pppoe_expected=r["pppoe_expected"],
        pppoe_swapped=any(a.rule == "pppoe_trocado" for a in alerts), client=r["client"],
        wan_status=r["wan_status"], wan_ip=r["wan_ip"], ssid=r["ssid"],
        voip=[CpeVoipLine(**v) for v in _json(r["voip"])], hosts=[CpeHost(**h) for h in _json(r["hosts"])],
        acs_alerts=alerts, tree_read_at=r["tree_read_at"], updated_at=r["updated_at"],
    )


# ------------------------------------------------------------------ coletor

class CollectorAcs(BaseModel):
    tenant_id: UUID
    url: str
    username: str
    password: str


class AcsSyncStatus(BaseModel):
    ok: bool
    error: Annotated[str | None, Field(max_length=500)] = None
    count: int | None = None           # total de CPEs no ACS (só na leitura completa)


@internal.get("", response_model=list[CollectorAcs],
              summary="Provedores com a API do ACS configurada (senha decifrada), para o coletor")
async def collector_acs(request: Request) -> list[CollectorAcs]:
    async with system_tx(pool(request)) as conn:
        rows = await conn.fetch("SELECT * FROM lumio_collector_acs() ORDER BY tenant_id")
    c = cipher(request)
    return [CollectorAcs(tenant_id=r["tenant_id"], url=r["url"], username=r["username"],
                         password=c.decrypt(r["password_enc"])) for r in rows]


@internal.post("/{tenant_id}/status", status_code=status.HTTP_204_NO_CONTENT,
               summary="O coletor informa se conseguiu ler o ACS do provedor")
async def collector_acs_status(tenant_id: UUID, body: AcsSyncStatus, request: Request) -> None:
    async with system_tx(pool(request)) as conn:
        await conn.execute("SELECT lumio_acs_sync_result($1, $2, $3, $4)", tenant_id, body.ok, body.error, body.count)
