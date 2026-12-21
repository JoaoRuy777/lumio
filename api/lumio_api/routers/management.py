"""Gestão: indicadores para a diretoria e qualidade do cadastro (tela, PDF, Excel e CSV)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel

from .. import management, report_xlsx, xlsx
from ..deps import TenantDb, User
from .reports import download, period, tenant_name

router = APIRouter(prefix="/management", tags=["gestão"])

IssueKind = Literal["no_serial", "duplicate_serial", "onu_not_found", "inactive", "onu_duplicated", "no_cto", "cto_unknown",
                    "no_port", "port_conflict", "position_diff", "no_coords", "all"]


class IssueRow(BaseModel):
    kind: str
    code: str | None
    name: str | None
    serial: str | None
    city: str | None
    district: str | None
    cto: str | None
    cto_port: int | None
    detail: str | None


class IssuePage(BaseModel):
    items: list[IssueRow]
    total: int
    # o tipo da lista, para a tela própria da pendência não depender do resumo (que é lento)
    label: str
    description: str
    fix_in: Literal["erp", "olt", "lumio"]


@router.get("/summary", summary="Indicadores de gestão do período: rede, base e capacidade, prevenção e cadastro "
                                "(padrão: últimos 7 dias; format=pdf para o relatório executivo, xlsx para a planilha)")
async def summary(user: User, db: TenantDb,
                  since: Annotated[datetime | None, Query(alias="from")] = None,
                  until: Annotated[datetime | None, Query(alias="to")] = None,
                  format: Literal["json", "pdf", "xlsx"] = "json"):
    p = period(since, until)
    rep = await management.summary(db, p)
    if format == "pdf":
        return download(management.summary_pdf(rep, await tenant_name(db), p), "application/pdf",
                        f"lumio-gestao-{p.slug()}.pdf")
    if format == "xlsx":
        return download(report_xlsx.management_xlsx(rep, p), xlsx.MEDIA, f"lumio-gestao-{p.slug()}.xlsx")
    return rep


@router.get("/data-issues", summary="Clientes com pendência no cadastro, por tipo (format=csv ou xlsx para a planilha)")
async def data_issues(user: User, db: TenantDb, kind: IssueKind,
                      q: Annotated[str | None, Query(max_length=100)] = None,
                      city: Annotated[str | None, Query(max_length=100)] = None,
                      limit: Annotated[int, Query(ge=1, le=500)] = 50,
                      offset: Annotated[int, Query(ge=0)] = 0,
                      format: Literal["json", "csv", "xlsx"] = "json"):
    if format in ("csv", "xlsx"):
        rows, _ = await management.issue_rows(db, kind, q, city, limit=None)
        if format == "xlsx":
            return download(report_xlsx.issues_xlsx(rows), xlsx.MEDIA, f"lumio-cadastro-{kind}.xlsx")
        return download(management.issues_csv(rows), "text/csv; charset=utf-8", f"lumio-cadastro-{kind}.csv")
    if kind == "all":
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "escolha um tipo (all só no CSV)")
    rows, total = await management.issue_rows(db, kind, q, city, limit=limit, offset=offset)
    label, description, fix_in = management.ISSUE_KINDS[kind]
    return IssuePage(items=[IssueRow(**r) for r in rows], total=total,
                     label=label, description=description, fix_in=fix_in)
