"""Clientes vindos do ERP do provedor (API de conexões, ex.: connections_maps.php da Way).

- GET/PUT /erp-integration        dono: endereço e acesso (headers Usuario, Senha e Token) e o
  estado da última sincronização. Senha e token ficam cifrados e nunca voltam para o painel.
- POST /erp-integration/sync      dono: pede uma sincronização agora (o notificador faz em até 30 s).
- GET /erp-integration/olt-names  admin: nomes de OLT (pontos de acesso) que o ERP usa, para ligar
  cada OLT da Lumio ao nome do ERP (comparação do cadastro com a posição coletada).
- GET /erp-integration/lookup/{customer_id}  qualquer usuário: consulta a conexão do cliente no ERP
  pelo PPPoE, na hora (ex.: conexoes.php da Way). Devolve só o que não é segredo: as senhas
  (PPPoE, Wi-Fi, equipamento) que o ERP manda não são gravadas, nem mostradas, nem vão para o log.

Quem lê o ERP é o notificador (lumio_worker.erp_sync), a cada hora. A Lumio só lê: nunca
escreve no ERP.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from datetime import datetime
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field

from ..audit import audit
from ..deps import Admin, Owner, TenantDb, User, cipher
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
    with_pppoe: int | None = None    # com PPPoE (username); None: sincronização antiga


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
    lookup_url: str | None = None    # consulta de uma conexão pelo PPPoE ("Consultar no ERP")


class ErpIntegrationUpdate(BaseModel):
    url: str = Field(default="", max_length=300)
    lookup_url: str | None = Field(default=None, max_length=300)   # None = mantém; "" = desliga a consulta
    username: str = Field(default="", max_length=200)
    password: str | None = Field(default=None, max_length=500)   # None ou vazio = mantém a atual
    token: str | None = Field(default=None, max_length=2000)


async def _integration(db) -> ErpIntegration:
    t = await db.fetchrow(
        "SELECT erp_api_url, erp_api_user, erp_api_password_enc IS NOT NULL AS has_pw, "
        "erp_api_token_enc IS NOT NULL AS has_token, erp_lookup_url, erp_sync_at, erp_sync_tried_at, erp_sync_error, erp_sync_stats, "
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
        customers=customers, lookup_url=t["erp_lookup_url"])


@router.get("", response_model=ErpIntegration, summary="Clientes do ERP: acesso e estado da sincronização")
async def get_integration(user: Owner, db: TenantDb) -> ErpIntegration:
    return await _integration(db)


@router.put("", response_model=ErpIntegration,
            summary="Define o acesso à API de conexões do ERP (endereço vazio desliga a sincronização)")
async def update_integration(body: ErpIntegrationUpdate, user: Owner, db: TenantDb,
                             request: Request) -> ErpIntegration:
    url = normalize_acs_url(body.url)
    username = body.username.strip() or None
    current = await db.fetchrow(
        "SELECT erp_api_url, erp_api_user, erp_api_password_enc, erp_api_token_enc, erp_lookup_url FROM tenants")
    lookup_url = current["erp_lookup_url"] if body.lookup_url is None else normalize_acs_url(body.lookup_url)
    if url is None:
        username = pw_enc = token_enc = lookup_url = None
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
        "erp_lookup_url = $6, erp_sync_error = NULL, "
        "erp_sync_requested_at = CASE WHEN $2::text IS NULL THEN NULL ELSE now() END "
        "WHERE id = $1",
        user.tenant_id, url, username, pw_enc, token_enc, lookup_url)
    await audit(db, user.tenant_id, user.user_id, "erp.integration", request=request, target_type="erp",
                label=url or "(desligada)",
                details={"url": url, "username": username, "lookup_url": lookup_url,
                         "password_changed": bool(body.password),
                         "token_changed": bool(body.token and body.token.strip()),
                         "before": {"url": current["erp_api_url"], "username": current["erp_api_user"],
                                    "lookup_url": current["erp_lookup_url"]}})
    return await _integration(db)


@router.post("/sync", response_model=ErpIntegration, summary="Pede uma sincronização agora")
async def request_sync(user: Owner, db: TenantDb, request: Request) -> ErpIntegration:
    if not await db.fetchval("SELECT erp_api_url IS NOT NULL AND erp_api_token_enc IS NOT NULL FROM tenants"):
        raise HTTPException(status.HTTP_409_CONFLICT, "configure o acesso ao ERP antes")
    await db.execute("UPDATE tenants SET erp_sync_requested_at = now() WHERE id = $1", user.tenant_id)
    await audit(db, user.tenant_id, user.user_id, "erp.sync", request=request, target_type="erp", label="sincronizar agora")
    return await _integration(db)


class ErpOltName(BaseModel):
    name: str                    # nome do ponto de acesso no ERP (authentication_access_point_name)
    customers: int
    olt_id: UUID | None          # OLT da Lumio ligada a esse nome (pelo nome igual ou pelo "Nome no ERP")


@router.get("/olt-names", response_model=list[ErpOltName], summary="Nomes de OLT que o ERP usa nos clientes")
async def olt_names(user: Admin, db: TenantDb) -> list[ErpOltName]:
    rows = await db.fetch(
        "SELECT c.erp_olt AS name, count(*) AS customers, "
        "(SELECT o.id FROM olts o WHERE lower(coalesce(o.erp_name, o.name)) = lower(c.erp_olt) "
        " ORDER BY o.erp_name IS NULL, o.name LIMIT 1) AS olt_id "
        "FROM customers c WHERE c.erp_olt IS NOT NULL GROUP BY c.erp_olt ORDER BY count(*) DESC, c.erp_olt")
    return [ErpOltName(**dict(r)) for r in rows]


# ------------------------------------------------------------------ consulta pontual

LOOKUP_TIMEOUT_S = 20


class ErpConnection(BaseModel):
    """Uma conexão do ERP, sem nenhuma senha."""
    id: int | str | None = None
    pppoe: str | None = None
    mac: str | None = None
    serial: str | None = None
    olt_code: str | None = None      # ponto_acesso_code
    slot: int | None = None
    pon: int | None = None
    ip: str | None = None            # authentication_ip (IP fixo, quando há)


class ErpLookup(BaseModel):
    pppoe: str
    connections: list[ErpConnection]
    checked_at: datetime


def _clean(value, limit: int = 200) -> str | None:
    s = " ".join(str(value).split()) if value is not None else ""
    return s[:limit] or None


def _int(value) -> int | None:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def connection_out(c: dict) -> ErpConnection:
    """Só os campos da lista abaixo saem: password, wifi_*, equipment_user/password nunca."""
    cid = c.get("id")
    return ErpConnection(
        id=cid if isinstance(cid, int) else _clean(cid, 60), pppoe=_clean(c.get("user"), 100),
        mac=_clean(c.get("mac"), 40), serial=_clean(c.get("equipment_serial_number"), 60),
        olt_code=_clean(c.get("ponto_acesso_code")), slot=_int(c.get("slot_olt")), pon=_int(c.get("port_olt")),
        ip=_clean(c.get("authentication_ip"), 60))


async def _public_only(url: str) -> None:
    """A consulta sai da API: só para endereço público (o endereço é do dono, mas não vira porta para a rede interna)."""
    host = urlsplit(url).hostname or ""
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except socket.gaierror:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"não encontrei o endereço {host}")
    if any(not ipaddress.ip_address(i[4][0]).is_global for i in infos):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "a consulta ao ERP só vai para endereço público")


@router.get("/lookup/{customer_id}", response_model=ErpLookup,
            summary="Consulta, na hora, a conexão do cliente no ERP pelo PPPoE (sem senhas)")
async def lookup(customer_id: UUID, user: User, db: TenantDb, request: Request) -> ErpLookup:
    customer = await db.fetchrow("SELECT name, pppoe FROM customers WHERE id = $1", customer_id)
    if customer is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "cliente não encontrado")
    if not customer["pppoe"]:
        raise HTTPException(status.HTTP_409_CONFLICT, "esse cliente não tem PPPoE (só os clientes vindos do ERP têm)")
    t = await db.fetchrow("SELECT erp_lookup_url, erp_api_user, erp_api_password_enc, erp_api_token_enc FROM tenants")
    if not (t["erp_lookup_url"] and t["erp_api_user"] and t["erp_api_password_enc"] and t["erp_api_token_enc"]):
        raise HTTPException(status.HTTP_409_CONFLICT, "a consulta ao ERP não está configurada (Minha conta → Clientes do ERP)")
    transport = getattr(request.app.state, "erp_transport", None)       # testes: ERP falso
    if transport is None:
        await _public_only(t["erp_lookup_url"])
    headers = {"Usuario": t["erp_api_user"], "Senha": cipher(request).decrypt(t["erp_api_password_enc"]),
               "Token": cipher(request).decrypt(t["erp_api_token_enc"]), "Accept": "application/json"}
    try:
        async with httpx.AsyncClient(timeout=LOOKUP_TIMEOUT_S, transport=transport, follow_redirects=False) as http:
            resp = await http.post(t["erp_lookup_url"], headers=headers, json={"base": "PROD", "pppoe": customer["pppoe"]})
    except httpx.HTTPError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"falha ao falar com o ERP ({type(e).__name__})")
    if resp.status_code in (401, 403):
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "o ERP recusou o acesso: confira usuário, senha e token")
    if resp.status_code != 200:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"o ERP respondeu HTTP {resp.status_code}")
    try:
        data = resp.json()
    except ValueError:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "o ERP não respondeu JSON (confira o endereço da consulta)")
    found = data.get("conexoes") if isinstance(data, dict) else None
    if not isinstance(found, list):
        found = []
    connections = [connection_out(c) for c in found[:20] if isinstance(c, dict)]
    await audit(db, user.tenant_id, user.user_id, "erp.lookup", request=request, target_type="customer",
                target_id=customer_id, label=customer["name"],
                details={"pppoe": customer["pppoe"], "found": len(connections)})
    return ErpLookup(pppoe=customer["pppoe"], connections=connections, checked_at=datetime.now().astimezone())
