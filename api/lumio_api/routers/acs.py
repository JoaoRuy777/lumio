"""Endereço do ACS TR-069 do provedor, para o botão "Abrir no ACS" na página da ONU.

- GET /acs-link   admin: endereço configurado
- PUT /acs-link   admin: define ou apaga (url vazia) o endereço

Todo usuário recebe o endereço em /auth/me (o botão aparece para admin e operador).
O login é feito no próprio ACS: a Lumio não guarda credencial nenhuma dele.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field

from ..audit import audit
from ..deps import Admin, TenantDb

router = APIRouter(prefix="/acs-link", tags=["integração ACS"])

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
