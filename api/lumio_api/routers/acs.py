"""ACS TR-069 do provedor.

- GET/PUT /acs-link          admin: endereço do painel (botão "Abrir no ACS" na página da ONU).
  Todo usuário recebe o endereço em /auth/me; o técnico entra no ACS com o login dele.
- GET/PUT /acs-integration   admin: usuário da API do ACS para o coletor ler as CPEs (PPPoE em uso,
  WAN, aparelhos conectados, telefone) e o estado da última leitura. A senha fica cifrada e
  nunca volta para o painel.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from datetime import datetime

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field

from ..audit import audit
from ..deps import Admin, TenantDb, cipher

router = APIRouter(prefix="/acs-link", tags=["integração ACS"])
integration_router = APIRouter(prefix="/acs-integration", tags=["integração ACS"])

# host (nome ou IP) + porta opcional + caminho opcional; sem usuário/senha, query ou fragmento
URL_RE = re.compile(r"^https?://[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?(:\d{1,5})?(/[^?#\s]*)?$")


class AcsLink(BaseModel):
    url: str | None


class AcsLinkUpdate(BaseModel):
    url: str = Field(default="", max_length=200)


def normalize_acs_url(raw: str) -> str | None:
    """'' -> None; 'acs.provedor.com.br' -> 'https://acs.provedor.com.br'; tira a barra do fim."""
    url = raw.strip()
    if not url:
        return None
    if "://" not in url:
        url = "https://" + url
    url = url.rstrip("/")
    parts = urlsplit(url)
    if not URL_RE.match(url) or parts.scheme not in ("http", "https") or not parts.hostname:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            "endereço inválido: use algo como https://acs.seuprovedor.com.br")
    return url


@router.get("", response_model=AcsLink, summary="Endereço do ACS TR-069")
async def get_acs_link(user: Admin, db: TenantDb) -> AcsLink:
    return AcsLink(url=await db.fetchval("SELECT acs_url FROM tenants"))


@router.put("", response_model=AcsLink, summary="Define (ou apaga, com url vazia) o endereço do ACS TR-069")
async def update_acs_link(body: AcsLinkUpdate, user: Admin, db: TenantDb, request: Request) -> AcsLink:
    url = normalize_acs_url(body.url)
    before = await db.fetchval("SELECT acs_url FROM tenants")
    await db.execute("UPDATE tenants SET acs_url = $1 WHERE id = $2", url, user.tenant_id)
    if url != before:
        await audit(db, user.tenant_id, user.user_id, "acs.update", request=request, target_type="acs",
                    label=url or "(removido)", details={"url": url, "before": before})
    return AcsLink(url=url)


class AcsIntegration(BaseModel):
    panel_url: str | None            # endereço do painel (/acs-link)
    api_url: str | None              # endereço que o coletor usa; None = o mesmo do painel
    username: str | None
    has_password: bool
    enabled: bool                    # endereço + usuário + senha: o coletor está lendo
    sync_at: datetime | None         # última leitura com sucesso
    sync_error: str | None
    acs_cpes: int | None             # CPEs no ACS na última leitura completa
    cpes: int                        # CPEs guardadas na Lumio
    matched: int                     # dessas, quantas são de ONUs da Lumio (mesmo serial)


class AcsIntegrationUpdate(BaseModel):
    api_url: str = Field(default="", max_length=200)
    username: str = Field(default="", max_length=200)
    password: str | None = Field(default=None, max_length=200)   # None = mantém a atual


async def _integration(db) -> AcsIntegration:
    t = await db.fetchrow("SELECT acs_url, acs_api_url, acs_api_user, acs_api_password_enc IS NOT NULL AS has_pw, "
                          "acs_sync_at, acs_sync_error, acs_sync_count FROM tenants")
    counts = await db.fetchrow(
        "SELECT count(*) AS cpes, count(*) FILTER (WHERE EXISTS (SELECT 1 FROM onus n WHERE n.tenant_id = c.tenant_id "
        "AND lumio_serial_key(n.serial) = c.serial_key)) AS matched FROM onu_cpe c")
    return AcsIntegration(
        panel_url=t["acs_url"], api_url=t["acs_api_url"], username=t["acs_api_user"], has_password=t["has_pw"],
        enabled=bool((t["acs_api_url"] or t["acs_url"]) and t["acs_api_user"] and t["has_pw"]),
        sync_at=t["acs_sync_at"], sync_error=t["acs_sync_error"], acs_cpes=t["acs_sync_count"],
        cpes=counts["cpes"], matched=counts["matched"])


@integration_router.get("", response_model=AcsIntegration, summary="Leitura das CPEs pela API do ACS: acesso e estado")
async def get_integration(user: Admin, db: TenantDb) -> AcsIntegration:
    return await _integration(db)


@integration_router.put("", response_model=AcsIntegration,
                        summary="Define o usuário da API do ACS (usuário vazio desliga a leitura)")
async def update_integration(body: AcsIntegrationUpdate, user: Admin, db: TenantDb, request: Request) -> AcsIntegration:
    api_url = normalize_acs_url(body.api_url)
    username = body.username.strip() or None
    if username is None:
        enc = None
    elif body.password:
        enc = cipher(request).encrypt(body.password)
    else:
        enc = await db.fetchval("SELECT acs_api_password_enc FROM tenants")
        if enc is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "informe a senha do usuário da API do ACS")
    before = await db.fetchrow("SELECT acs_api_url, acs_api_user FROM tenants")
    await db.execute(
        "UPDATE tenants SET acs_api_url = $2, acs_api_user = $3, acs_api_password_enc = $4, "
        "acs_sync_error = NULL, acs_sync_at = CASE WHEN $3::text IS NULL THEN NULL ELSE acs_sync_at END WHERE id = $1",
        user.tenant_id, api_url, username, enc)
    await audit(db, user.tenant_id, user.user_id, "acs.integration", request=request, target_type="acs",
                label=username or "(desligada)",
                details={"api_url": api_url, "username": username, "password_changed": bool(body.password),
                         "before": dict(before)})
    return await _integration(db)
