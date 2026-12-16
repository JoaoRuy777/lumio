"""Clientes vindos do ERP do provedor (API de conexões, ex.: connections_maps.php da Way).

- GET/PUT /erp-integration        dono: endereço e acesso (headers Usuario, Senha e Token) e o
  estado da última sincronização. Senha e token ficam cifrados e nunca voltam para o painel.
- POST /erp-integration/sync      dono: pede uma sincronização agora (o notificador faz em até 30 s).

Quem lê o ERP é o notificador (lumio_worker.erp_sync), a cada hora. A Lumio só lê: nunca
escreve no ERP.
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field

from ..audit import audit
from ..deps import Owner, TenantDb, cipher
from .acs import normalize_acs_url

router = APIRouter(prefix="/erp-integration", tags=["integração ERP"])


class ErpStats(BaseModel):
    fetched: int = 0             # conexões na lista do ERP
    customers: int = 0           # clientes depois de tirar cancelados, sem serial e repetidos
    created: int = 0
    updated: int = 0
    moved: int = 0               # ONU trocada no contrato: o cliente seguiu para o serial novo
    removed: int = 0             # sumiram da lista (contrato cancelado)
    cancelled: int = 0
    no_serial: int = 0
    duplicates: int = 0
    no_coords: int = 0
    unmatched: int = 0           # clientes do ERP sem ONU coletada com o mesmo serial
    cto_linked: int = 0          # ligados à CTO pelo nome (splitter_name)
    cto_missing: int = 0         # com CTO no ERP que não está cadastrada na Lumio
    port_linked: int | None = None   # com porta da CTO (splitter_port); None: sincronização antiga, sem porta
    ports_freed: int = 0         # perderam a porta porque o ERP a deu a outro cliente


class ErpIntegration(BaseModel):
    url: str | None
    username: str | None
    has_password: bool
    has_token: bool
    enabled: bool
    sync_at: datetime | None     # última sincronização com sucesso
    tried_at: datetime | None
    requested: bool              # "Sincronizar agora" ainda não atendido
    sync_error: str | None
    stats: ErpStats | None
    customers: int               # clientes vindos do ERP na Lumio


class ErpIntegrationUpdate(BaseModel):
    url: str = Field(default="", max_length=300)
    username: str = Field(default="", max_length=200)
    password: str | None = Field(default=None, max_length=500)   # None ou vazio = mantém a atual
    token: str | None = Field(default=None, max_length=2000)


async def _integration(db) -> ErpIntegration:
    t = await db.fetchrow(
        "SELECT erp_api_url, erp_api_user, erp_api_password_enc IS NOT NULL AS has_pw, "
        "erp_api_token_enc IS NOT NULL AS has_token, erp_sync_at, erp_sync_tried_at, erp_sync_error, erp_sync_stats, "
        "erp_sync_requested_at IS NOT NULL AND (erp_sync_tried_at IS NULL OR erp_sync_requested_at > erp_sync_tried_at) "
        "AS requested FROM tenants")
    customers = await db.fetchval("SELECT count(*) FROM customers WHERE source = 'erp'")
    stats = t["erp_sync_stats"]
    return ErpIntegration(
        url=t["erp_api_url"], username=t["erp_api_user"], has_password=t["has_pw"], has_token=t["has_token"],
        enabled=bool(t["erp_api_url"] and t["erp_api_user"] and t["has_pw"] and t["has_token"]),
        sync_at=t["erp_sync_at"], tried_at=t["erp_sync_tried_at"], requested=t["requested"],
        sync_error=t["erp_sync_error"],
        stats=ErpStats.model_validate_json(stats) if isinstance(stats, str) else (ErpStats(**stats) if stats else None),
        customers=customers)


@router.get("", response_model=ErpIntegration, summary="Clientes do ERP: acesso e estado da sincronização")
async def get_integration(user: Owner, db: TenantDb) -> ErpIntegration:
    return await _integration(db)


@router.put("", response_model=ErpIntegration,
            summary="Define o acesso à API de conexões do ERP (endereço vazio desliga a sincronização)")
async def update_integration(body: ErpIntegrationUpdate, user: Owner, db: TenantDb,
                             request: Request) -> ErpIntegration:
    url = normalize_acs_url(body.url)
    username = body.username.strip() or None
    current = await db.fetchrow("SELECT erp_api_url, erp_api_user, erp_api_password_enc, erp_api_token_enc FROM tenants")
    if url is None:
        username = pw_enc = token_enc = None
    else:
        if username is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "informe o usuário da API do ERP")
        pw_enc = cipher(request).encrypt(body.password) if body.password else current["erp_api_password_enc"]
        token_enc = cipher(request).encrypt(body.token.strip()) if body.token and body.token.strip() \
            else current["erp_api_token_enc"]
        if pw_enc is None or token_enc is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "informe a senha e o token da API do ERP")
    await db.execute(
        "UPDATE tenants SET erp_api_url = $2, erp_api_user = $3, erp_api_password_enc = $4, erp_api_token_enc = $5, "
        "erp_sync_error = NULL, erp_sync_requested_at = CASE WHEN $2::text IS NULL THEN NULL ELSE now() END "
        "WHERE id = $1",
        user.tenant_id, url, username, pw_enc, token_enc)
    await audit(db, user.tenant_id, user.user_id, "erp.integration", request=request, target_type="erp",
                label=url or "(desligada)",
                details={"url": url, "username": username, "password_changed": bool(body.password),
                         "token_changed": bool(body.token and body.token.strip()),
                         "before": {"url": current["erp_api_url"], "username": current["erp_api_user"]}})
    return await _integration(db)


@router.post("/sync", response_model=ErpIntegration, summary="Pede uma sincronização agora")
async def request_sync(user: Owner, db: TenantDb, request: Request) -> ErpIntegration:
    if not await db.fetchval("SELECT erp_api_url IS NOT NULL AND erp_api_token_enc IS NOT NULL FROM tenants"):
        raise HTTPException(status.HTTP_409_CONFLICT, "configure o acesso ao ERP antes")
    await db.execute("UPDATE tenants SET erp_sync_requested_at = now() WHERE id = $1", user.tenant_id)
    await audit(db, user.tenant_id, user.user_id, "erp.sync", request=request, target_type="erp", label="sincronizar agora")
    return await _integration(db)
