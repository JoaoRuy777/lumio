"""Relatório personalizado: montar (bases, colunas, OLTs, filtros), ver a prévia, baixar e salvar modelos."""

from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

import asyncpg
from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from .. import custom_report as cr
from .. import xlsx
from ..audit import audit
from ..deps import TenantDb, User
from ..reports import KIND_LABEL, SEVERITY_LABEL
from .reports import download, period

router = APIRouter(prefix="/reports/custom", tags=["relatório personalizado"])

AlarmKind = Literal[tuple(KIND_LABEL)]          # type: ignore[valid-type]
Severity = Literal[tuple(SEVERITY_LABEL)]       # type: ignore[valid-type]


class ReportDef(BaseModel):
    """O que o relatório lista. Filtros que não valem para a base escolhida são ignorados."""

    dataset: Literal["onus", "alarms", "pons", "olts"]
    columns: list[Annotated[str, Field(max_length=40)]] = Field(min_length=1, max_length=60)
    olt_ids: list[UUID] = Field(default_factory=list, max_length=1000, description="vazio = todas as OLTs")
    status: Literal["online", "offline"] | None = None
    signal: Literal["low", "warn", "ok"] | None = None
    customer: Literal["with", "without"] | None = None
    city: str | None = Field(None, max_length=100)
    q: str | None = Field(None, max_length=100)
    kinds: list[AlarmKind] = Field(default_factory=list)              # type: ignore[valid-type]
    severities: list[Severity] = Field(default_factory=list)          # type: ignore[valid-type]
    state: Literal["open", "cleared"] | None = None
    sort: str | None = Field(None, max_length=40)
    desc: bool = False
    period_days: int | None = Field(None, ge=1, le=366, description="período padrão do modelo salvo")

    def spec(self) -> cr.Spec:
        return cr.Spec(dataset=self.dataset, columns=self.columns, olt_ids=self.olt_ids, status=self.status,
                       signal=self.signal, customer=self.customer, city=self.city, q=self.q, kinds=list(self.kinds),
                       severities=list(self.severities), state=self.state, sort=self.sort, desc=self.desc)


class RunIn(ReportDef):
    model_config = ConfigDict(populate_by_name=True)

    since: datetime | None = Field(None, alias="from")
    until: datetime | None = Field(None, alias="to")
    format: Literal["json", "csv", "xlsx"] = "json"
    title: str | None = Field(None, max_length=80, description="nome do arquivo e da aba")


class SavedIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    definition: ReportDef


class SavedOut(BaseModel):
    id: UUID
    name: str
    definition: ReportDef
    created_by: str | None
    updated_at: datetime


def _check(d: ReportDef) -> None:
    try:
        cr.build(d.spec(), period(None, None), 1)
    except cr.SpecError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e))


def _slug(text: str) -> str:
    ascii_ = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-zA-Z0-9]+", "-", ascii_).strip("-").lower()[:50] or "relatorio"


@router.get("/catalog", summary="Bases, colunas e filtros disponíveis, e as OLTs do provedor")
async def catalog(user: User, db: TenantDb) -> dict:
    olts = await db.fetch("SELECT id, name FROM olts ORDER BY name")
    return cr.catalog() | {"olts": [{"id": str(o["id"]), "name": o["name"]} for o in olts]}


@router.post("/run", summary="Gera o relatório: prévia (json, até 100 linhas) ou arquivo (csv, xlsx)")
async def run(body: RunIn, user: User, db: TenantDb):
    p = period(body.since, body.until)
    limit = cr.PREVIEW_ROWS if body.format == "json" else cr.MAX_EXPORT_ROWS
    try:
        rep = await cr.run(db, body.spec(), p, limit)
    except cr.SpecError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e))
    if body.format == "json":
        return rep
    name = f"lumio-{_slug(body.title or rep['label'])}-{p.slug()}"
    # planilha grande (77 mil ONUs) leva segundos de CPU: fora do loop, para não segurar as outras telas
    if body.format == "csv":
        return download(await run_in_threadpool(cr.to_csv, rep), "text/csv; charset=utf-8", f"{name}.csv")
    olt_names = [r["name"] for r in await db.fetch("SELECT name FROM olts WHERE id = ANY($1::uuid[]) ORDER BY name",
                                                   body.olt_ids)] if body.olt_ids else []
    content = await run_in_threadpool(cr.to_xlsx, rep, body.title or rep["label"],
                                      cr.describe(body.spec(), p, olt_names, rep))
    return download(content, xlsx.MEDIA, f"{name}.xlsx")


SAVED_SELECT = """SELECT r.id, r.name, r.definition, u.name AS created_by, r.updated_at
                  FROM custom_reports r LEFT JOIN users u ON u.id = r.created_by"""


def _saved(r: asyncpg.Record) -> SavedOut:
    d = r["definition"]
    return SavedOut(id=r["id"], name=r["name"], definition=ReportDef(**(json.loads(d) if isinstance(d, str) else d)),
                    created_by=r["created_by"], updated_at=r["updated_at"])


@router.get("/saved", response_model=list[SavedOut], summary="Modelos salvos pela equipe")
async def list_saved(user: User, db: TenantDb) -> list[SavedOut]:
    return [_saved(r) for r in await db.fetch(f"{SAVED_SELECT} ORDER BY lower(r.name)")]


@router.post("/saved", response_model=SavedOut, status_code=status.HTTP_201_CREATED, summary="Salva um modelo")
async def create_saved(body: SavedIn, user: User, db: TenantDb, request: Request) -> SavedOut:
    _check(body.definition)
    name = body.name.strip()
    try:
        rid = await db.fetchval(
            "INSERT INTO custom_reports (tenant_id, name, definition, created_by) VALUES ($1, $2, $3::jsonb, $4) "
            "RETURNING id", user.tenant_id, name, body.definition.model_dump_json(), user.user_id)
    except asyncpg.UniqueViolationError:
        raise HTTPException(status.HTTP_409_CONFLICT, "já existe um modelo com esse nome")
    await audit(db, user.tenant_id, user.user_id, "custom_report.create", request=request,
                target_type="custom_report", target_id=rid, label=name)
    return _saved(await db.fetchrow(f"{SAVED_SELECT} WHERE r.id = $1", rid))


@router.put("/saved/{report_id}", response_model=SavedOut, summary="Atualiza o modelo")
async def update_saved(report_id: UUID, body: SavedIn, user: User, db: TenantDb, request: Request) -> SavedOut:
    _check(body.definition)
    name = body.name.strip()
    try:
        found = await db.fetchval(
            "UPDATE custom_reports SET name = $2, definition = $3::jsonb, updated_at = now() WHERE id = $1 RETURNING id",
            report_id, name, body.definition.model_dump_json())
    except asyncpg.UniqueViolationError:
        raise HTTPException(status.HTTP_409_CONFLICT, "já existe um modelo com esse nome")
    if not found:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "modelo não encontrado")
    await audit(db, user.tenant_id, user.user_id, "custom_report.update", request=request,
                target_type="custom_report", target_id=report_id, label=name)
    return _saved(await db.fetchrow(f"{SAVED_SELECT} WHERE r.id = $1", report_id))


@router.delete("/saved/{report_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Apaga o modelo")
async def delete_saved(report_id: UUID, user: User, db: TenantDb, request: Request) -> Response:
    name = await db.fetchval("DELETE FROM custom_reports WHERE id = $1 RETURNING name", report_id)
    if name is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "modelo não encontrado")
    await audit(db, user.tenant_id, user.user_id, "custom_report.delete", request=request,
                target_type="custom_report", target_id=report_id, label=name)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
