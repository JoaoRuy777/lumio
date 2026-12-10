"""Cadastro dos scripts que a Lumio manda à OLT (provisionar e desprovisionar ONUs), por fabricante.

Os modelos da Lumio (cli_scripts.BUILTINS) servem de ponto de partida: o provedor
copia, ajusta ao padrão da rede dele (VLAN, service-port, perfis) e marca como padrão
do fabricante, ou escolhe o script no cadastro de cada OLT.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Literal
from uuid import UUID

import asyncpg
from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, Field, model_validator

from .. import cli_scripts as cs
from ..audit import audit
from ..deps import Admin, TenantDb, User

router = APIRouter(prefix="/cli-scripts", tags=["scripts de OLT"])

Vendor = Literal["huawei", "fiberhome"]
Action = Literal["provision", "remove"]
VENDORS = {"huawei": "Huawei", "fiberhome": "Fiberhome"}
ACTIONS = {"provision": "Provisionar", "remove": "Desprovisionar"}


class ScriptBody(BaseModel):
    session_start: str = Field("", max_length=2000, description="uma vez por conexão (enable, config)")
    commands: str = Field(min_length=1, max_length=8000, description="para cada ONU, com campos {serial}, {vlan}...")
    recover: str = Field("", max_length=2000, description="depois de um erro, para voltar ao modo de configuração")
    error_patterns: str = Field("", max_length=2000, description="texto que indica erro na resposta, um por linha")
    ignore_patterns: str = Field("", max_length=2000, description="ao desprovisionar: o que não é erro")

    @model_validator(mode="after")
    def check_fields(self) -> "ScriptBody":
        if not cs.lines(self.commands):
            raise ValueError("escreva pelo menos um comando (linhas com # são comentários)")
        problems = []
        if bad := cs.unknown_fields(self.commands):
            problems.append("nos comandos: " + ", ".join("{" + b + "}" for b in bad))
        if bad := cs.unknown_fields(self.session_start, session=True):
            problems.append("no início da conexão: " + ", ".join("{" + b + "}" for b in bad))
        if bad := sorted(cs.used_fields(self.recover)):
            problems.append("na recuperação (não aceita campos): " + ", ".join("{" + b + "}" for b in bad))
        if problems:
            raise ValueError("campo desconhecido " + "; ".join(problems))
        for text in (self.error_patterns, self.ignore_patterns):
            if any(len(p) < 2 for p in cs.lines(text)):
                raise ValueError("cada texto de erro precisa ter pelo menos 2 caracteres")
        return self


class ScriptIn(ScriptBody):
    name: str = Field(min_length=1, max_length=80, examples=["Huawei MA5800 — internet VLAN 300"])
    vendor: Vendor
    action: Action
    models: str | None = Field(None, max_length=120, examples=["MA5800-X7, MA5608T"])
    is_default: bool = False


class ScriptOut(ScriptIn):
    id: UUID | None = None          # None: modelo da Lumio
    key: str | None = None          # modelo da Lumio: huawei-provision...
    builtin: bool = False
    olts: list[str] = []            # OLTs que escolheram este script
    updated_at: datetime | None = None


class FieldOut(BaseModel):
    name: str
    help: str
    example: str


class ScriptsOut(BaseModel):
    vendors: dict[str, str]
    actions: dict[str, str]
    fields: list[FieldOut]
    session_fields: list[FieldOut]
    builtins: list[ScriptOut]
    items: list[ScriptOut]


def _builtin_out(s: cs.Script) -> ScriptOut:
    return ScriptOut(key=s.key, builtin=True, name=s.name, vendor=s.vendor, action=s.action, models=s.models,
                     session_start=s.session_start, commands=s.commands, recover=s.recover,
                     error_patterns=s.error_patterns, ignore_patterns=s.ignore_patterns)


def _out(r: asyncpg.Record) -> ScriptOut:
    return ScriptOut(id=r["id"], name=r["name"], vendor=r["vendor"], action=r["action"], models=r["models"],
                     session_start=r["session_start"], commands=r["commands"], recover=r["recover"],
                     error_patterns=r["error_patterns"], ignore_patterns=r["ignore_patterns"],
                     is_default=r["is_default"], olts=list(r["olts"] or []), updated_at=r["updated_at"])


SELECT = """
    SELECT c.*, (SELECT array_agg(o.name ORDER BY o.name) FROM olts o
                  WHERE o.provision_script_id = c.id OR o.remove_script_id = c.id) AS olts
      FROM cli_scripts c
"""


@router.get("", response_model=ScriptsOut, summary="Scripts personalizados e os modelos da Lumio")
async def list_scripts(user: User, db: TenantDb) -> ScriptsOut:
    rows = await db.fetch(SELECT + " ORDER BY c.vendor, c.action, c.name")
    return ScriptsOut(
        vendors=VENDORS, actions=ACTIONS,
        fields=[FieldOut(name=k, help=h, example=e) for k, (h, e) in cs.FIELDS.items()],
        session_fields=[FieldOut(name=k, help=h, example=e) for k, (h, e) in cs.SESSION_FIELDS.items()],
        builtins=[_builtin_out(s) for s in cs.BUILTINS], items=[_out(r) for r in rows])


async def _get(db: asyncpg.Connection, script_id: UUID) -> asyncpg.Record:
    row = await db.fetchrow(SELECT + " WHERE c.id = $1", script_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "script não encontrado")
    return row


async def _save(db: asyncpg.Connection, tenant_id: UUID, body: ScriptIn, script_id: UUID | None) -> UUID:
    if body.is_default:      # um padrão por fabricante e ação
        await db.execute("UPDATE cli_scripts SET is_default = false WHERE vendor = $1 AND action = $2 AND is_default "
                         "AND id IS DISTINCT FROM $3", body.vendor, body.action, script_id)
    args = (body.name.strip(), body.vendor, body.action, (body.models or "").strip() or None, body.session_start.strip(),
            body.commands.strip(), body.recover.strip(), body.error_patterns.strip(), body.ignore_patterns.strip(),
            body.is_default)
    try:
        if script_id is None:
            return await db.fetchval(
                "INSERT INTO cli_scripts (tenant_id, name, vendor, action, models, session_start, commands, recover, "
                "error_patterns, ignore_patterns, is_default) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11) "
                "RETURNING id", tenant_id, *args)
        # OLT que escolheu este script e é de outro fabricante volta ao automático
        await db.execute("UPDATE olts SET provision_script_id = NULL WHERE provision_script_id = $1 "
                         "AND (vendor IS DISTINCT FROM $2 OR $3 <> 'provision')", script_id, body.vendor, body.action)
        await db.execute("UPDATE olts SET remove_script_id = NULL WHERE remove_script_id = $1 "
                         "AND (vendor IS DISTINCT FROM $2 OR $3 <> 'remove')", script_id, body.vendor, body.action)
        done = await db.fetchval(
            "UPDATE cli_scripts SET name = $2, vendor = $3, action = $4, models = $5, session_start = $6, "
            "commands = $7, recover = $8, error_patterns = $9, ignore_patterns = $10, is_default = $11, "
            "updated_at = now() WHERE id = $1 RETURNING id", script_id, *args)
    except asyncpg.UniqueViolationError:
        raise HTTPException(status.HTTP_409_CONFLICT, f"já existe um script chamado {body.name.strip()!r}")
    if done is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "script não encontrado")
    return done


@router.post("", response_model=ScriptOut, status_code=status.HTTP_201_CREATED, summary="Cria um script")
async def create_script(body: ScriptIn, user: Admin, db: TenantDb, request: Request) -> ScriptOut:
    script_id = await _save(db, user.tenant_id, body, None)
    await audit(db, user.tenant_id, user.user_id, "cli_script.create", request=request, target_type="cli_script",
                target_id=script_id, label=body.name.strip(), details={"vendor": body.vendor, "action": body.action})
    return _out(await _get(db, script_id))


@router.put("/{script_id}", response_model=ScriptOut, summary="Edita o script")
async def update_script(script_id: UUID, body: ScriptIn, user: Admin, db: TenantDb, request: Request) -> ScriptOut:
    await _save(db, user.tenant_id, body, script_id)
    await audit(db, user.tenant_id, user.user_id, "cli_script.update", request=request, target_type="cli_script",
                target_id=script_id, label=body.name.strip(), details={"commands": body.commands})
    return _out(await _get(db, script_id))


@router.delete("/{script_id}", status_code=status.HTTP_204_NO_CONTENT,
               summary="Apaga o script (as OLTs que o usavam voltam ao automático)")
async def delete_script(script_id: UUID, user: Admin, db: TenantDb, request: Request) -> Response:
    name = await db.fetchval("DELETE FROM cli_scripts WHERE id = $1 RETURNING name", script_id)
    if name is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "script não encontrado")
    await audit(db, user.tenant_id, user.user_id, "cli_script.delete", request=request, target_type="cli_script",
                target_id=script_id, label=name)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class PreviewIn(ScriptBody):
    vendor: Vendor
    action: Action


class PreviewOut(BaseModel):
    session_start: list[str]
    commands: list[str]
    recover: list[str]


@router.post("/preview", response_model=PreviewOut,
             summary="Os comandos como vão para a OLT, com valores de exemplo")
async def preview(body: PreviewIn, user: User) -> PreviewOut:
    example = {k: e for k, (_, e) in cs.FIELDS.items()}
    if body.vendor == "fiberhome":
        example.update(serial="FHTT1A2B3C4D", porta_pon="1/3", frame="0")
    return PreviewOut(session_start=[re.sub(r"\{senha\}", "••••", ln) for ln in cs.lines(body.session_start)],
                      commands=cs.fill(body.commands, example), recover=cs.lines(body.recover))
