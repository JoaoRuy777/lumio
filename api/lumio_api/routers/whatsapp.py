"""Mensagens de WhatsApp aos clientes: contas (API oficial da Meta), textos por tipo
de manutenção e o histórico do que foi enviado.

Quem envia é o notificador (lumio_worker.whatsapp); aqui só se cadastra e se consulta.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal
from uuid import UUID

import asyncpg
from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from lumio_worker import messages
from pydantic import BaseModel, Field, field_validator

from ..audit import audit
from ..deps import Admin, TenantDb, User, cipher

router = APIRouter(tags=["mensagens aos clientes"])

Kind = Literal["preventiva", "corretiva", "emergencial", "troca_equipamento", "migracao"]
Moment = Literal["before", "after"]
MessageStatus = Literal["pending", "sending", "sent", "failed", "skipped", "cancelled"]


def _test_phone(v: str | None) -> str | None:
    if v is None or not v.strip():
        return None
    phone = messages.normalize_phone(v)
    if phone is None:
        raise ValueError("número de teste inválido: use um celular com DDD, ex.: (14) 99999-0000")
    return phone


def _check_body(body: str) -> str:
    body = body.strip()
    if bad := messages.unknown_placeholders(body):
        raise ValueError("campo desconhecido: " + ", ".join("{" + b + "}" for b in bad)
                         + ". Use: " + ", ".join("{" + p + "}" for p in messages.PLACEHOLDERS))
    return body


# ------------------------------------------------------------------ contas

class AccountIn(BaseModel):
    name: str = Field(min_length=1, max_length=80, examples=["Atendimento RNET"])
    display_phone: str | None = Field(None, max_length=30, examples=["(14) 3333-4444"])
    phone_number_id: str = Field(pattern=r"^[0-9]{5,30}$", description="ID do número de telefone na Meta")
    token: str = Field(min_length=20, max_length=1000, description="token de acesso (permanente, de usuário do sistema)")
    template_name: str = Field("aviso_rede", pattern=r"^[a-z0-9_]{1,200}$")
    template_lang: str = Field("pt_BR", pattern=r"^[a-z]{2,3}(_[A-Z]{2})?$")
    test_phone: str | None = Field(None, max_length=30, description="modo teste: tudo vai para este celular")
    is_default: bool = True
    enabled: bool = True

    @field_validator("test_phone")
    @classmethod
    def _phone(cls, v: str | None) -> str | None:
        return _test_phone(v)


class AccountUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=80)
    display_phone: str | None = Field(None, max_length=30)
    phone_number_id: str | None = Field(None, pattern=r"^[0-9]{5,30}$")
    token: str | None = Field(None, min_length=20, max_length=1000)   # vazio: mantém
    template_name: str | None = Field(None, pattern=r"^[a-z0-9_]{1,200}$")
    template_lang: str | None = Field(None, pattern=r"^[a-z]{2,3}(_[A-Z]{2})?$")
    test_phone: str | None = Field(None, max_length=30)               # "" desliga o modo teste
    is_default: bool | None = None
    enabled: bool | None = None


class AccountOut(BaseModel):
    id: UUID
    name: str
    display_phone: str | None
    phone_number_id: str
    template_name: str
    template_lang: str
    test_phone: str | None
    is_default: bool
    enabled: bool
    created_at: datetime
    sent_30d: int
    failed_30d: int
    last_error: str | None           # último erro de envio (para o admin ver o que acertar)


ACCOUNT_SELECT = """
    SELECT a.*,
           (SELECT count(*) FROM customer_messages m WHERE m.account_id = a.id AND m.status = 'sent'
              AND m.created_at > now() - interval '30 days') AS sent_30d,
           (SELECT count(*) FROM customer_messages m WHERE m.account_id = a.id AND m.status = 'failed'
              AND m.created_at > now() - interval '30 days') AS failed_30d,
           (SELECT m.last_error FROM customer_messages m WHERE m.account_id = a.id AND m.status = 'failed'
             ORDER BY m.created_at DESC LIMIT 1) AS last_error
    FROM whatsapp_accounts a
"""


def to_account(r: asyncpg.Record) -> AccountOut:
    return AccountOut(**{k: r[k] for k in AccountOut.model_fields})


async def _account(db: asyncpg.Connection, account_id: UUID) -> AccountOut:
    row = await db.fetchrow(ACCOUNT_SELECT + " WHERE a.id = $1", account_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "conta de WhatsApp não encontrada")
    return to_account(row)


class TemplateHelp(BaseModel):
    body: str                        # o modelo a aprovar na Meta (categoria Utilidade)
    example: str                     # exemplo de {{1}} para a Meta


@router.get("/whatsapp/accounts", response_model=list[AccountOut], summary="Contas de WhatsApp do provedor")
async def list_accounts(user: User, db: TenantDb) -> list[AccountOut]:
    return [to_account(r) for r in await db.fetch(ACCOUNT_SELECT + " ORDER BY a.is_default DESC, a.name")]


@router.get("/whatsapp/meta-template", response_model=TemplateHelp,
            summary="O modelo que cada conta precisa ter aprovado na Meta")
async def meta_template(user: User) -> TemplateHelp:
    sample = messages.render(messages.DEFAULTS[("preventiva", "before")], {
        "nome": "Maria", "provedor": "Provedor", "data": "12/12", "inicio": "02:00", "fim": "05:00", "bairro": "Centro"})
    return TemplateHelp(body=messages.META_TEMPLATE_BODY, example=sample)


async def _set_default(db: asyncpg.Connection, account_id: UUID) -> None:
    await db.execute("UPDATE whatsapp_accounts SET is_default = false WHERE is_default AND id <> $1", account_id)
    await db.execute("UPDATE whatsapp_accounts SET is_default = true WHERE id = $1", account_id)


@router.post("/whatsapp/accounts", response_model=AccountOut, status_code=status.HTTP_201_CREATED,
             summary="Cadastra uma conta (número) de WhatsApp")
async def create_account(body: AccountIn, user: Admin, db: TenantDb, request: Request) -> AccountOut:
    first = not await db.fetchval("SELECT 1 FROM whatsapp_accounts LIMIT 1")
    account_id = await db.fetchval(
        "INSERT INTO whatsapp_accounts (tenant_id, name, display_phone, phone_number_id, token_enc, template_name, "
        "template_lang, test_phone, enabled) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9) RETURNING id",
        user.tenant_id, body.name.strip(), (body.display_phone or "").strip() or None, body.phone_number_id,
        cipher(request).encrypt(body.token.strip()), body.template_name, body.template_lang, body.test_phone,
        body.enabled)
    if body.is_default or first:
        await _set_default(db, account_id)
    await audit(db, user.tenant_id, user.user_id, "whatsapp.create", request=request, target_type="whatsapp_account",
                target_id=account_id, label=body.name, details={"test_mode": bool(body.test_phone)})
    return await _account(db, account_id)


@router.patch("/whatsapp/accounts/{account_id}", response_model=AccountOut, summary="Altera uma conta")
async def update_account(account_id: UUID, body: AccountUpdate, user: Admin, db: TenantDb,
                         request: Request) -> AccountOut:
    current = await _account(db, account_id)
    sets, args = [], []

    def put(col: str, value) -> None:
        args.append(value)
        sets.append(f"{col} = ${len(args)}")

    for col in ("name", "phone_number_id", "template_name", "template_lang", "enabled"):
        if (v := getattr(body, col)) is not None:
            put(col, v.strip() if isinstance(v, str) else v)
    if body.display_phone is not None:
        put("display_phone", body.display_phone.strip() or None)
    if body.token:
        put("token_enc", cipher(request).encrypt(body.token.strip()))
    if body.test_phone is not None:
        try:
            put("test_phone", _test_phone(body.test_phone))
        except ValueError as e:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e))
    if sets:
        args.append(account_id)
        await db.execute(f"UPDATE whatsapp_accounts SET {', '.join(sets)}, updated_at = now() WHERE id = ${len(args)}",
                         *args)
    if body.is_default:
        await _set_default(db, account_id)
    changed = [k for k, v in body.model_dump(exclude_none=True).items() if k != "token"] + (["token"] if body.token else [])
    await audit(db, user.tenant_id, user.user_id, "whatsapp.update", request=request, target_type="whatsapp_account",
                target_id=account_id, label=current.name, details={"changed": changed})
    return await _account(db, account_id)


@router.delete("/whatsapp/accounts/{account_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Remove a conta")
async def delete_account(account_id: UUID, user: Admin, db: TenantDb, request: Request) -> Response:
    current = await _account(db, account_id)
    await db.execute("UPDATE customer_messages SET status = 'cancelled', last_error = 'conta removida' "
                     "WHERE account_id = $1 AND status = 'pending'", account_id)
    await db.execute("DELETE FROM whatsapp_accounts WHERE id = $1", account_id)
    if current.is_default:                 # outra conta ativa vira a padrão
        other = await db.fetchval("SELECT id FROM whatsapp_accounts WHERE enabled ORDER BY created_at LIMIT 1")
        if other:
            await _set_default(db, other)
    await audit(db, user.tenant_id, user.user_id, "whatsapp.delete", request=request, target_type="whatsapp_account",
                target_id=account_id, label=current.name)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class TestIn(BaseModel):
    phone: str | None = Field(None, max_length=30, description="vazio: o número de teste da conta")


class Queued(BaseModel):
    id: UUID
    phone: str


@router.post("/whatsapp/accounts/{account_id}/test", response_model=Queued, status_code=status.HTTP_202_ACCEPTED,
             summary="Manda uma mensagem de teste (sai em alguns segundos, pelo notificador)")
async def test_account(account_id: UUID, body: TestIn, user: Admin, db: TenantDb, request: Request) -> Queued:
    account = await _account(db, account_id)
    try:
        phone = _test_phone(body.phone) or account.test_phone
    except ValueError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e))
    if not phone:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "informe o celular para o teste")
    provider = await db.fetchval("SELECT name FROM tenants")
    text = (f"Mensagem de teste da Lumio ({provider}), pela conta \"{account.name}\". "
            "Se chegou, os avisos de manutenção aos clientes vão sair por este número.")
    msg_id = await db.fetchval(
        "INSERT INTO customer_messages (tenant_id, account_id, customer_name, phone, body, source_type, moment) "
        "VALUES ($1, $2, $3, $4, $5, 'test', 'test') RETURNING id",
        user.tenant_id, account_id, await db.fetchval("SELECT name FROM users WHERE id = $1", user.user_id), phone, text)
    await audit(db, user.tenant_id, user.user_id, "whatsapp.test", request=request, target_type="whatsapp_account",
                target_id=account_id, label=account.name)
    return Queued(id=msg_id, phone=phone)


# ------------------------------------------------------------------ textos

class TemplateOut(BaseModel):
    kind: Kind
    kind_label: str
    moment: Moment
    moment_label: str
    body: str
    is_default: bool
    default_body: str
    updated_at: datetime | None


class TemplatesOut(BaseModel):
    placeholders: dict[str, str]
    items: list[TemplateOut]


class TemplateIn(BaseModel):
    body: str = Field(min_length=10, max_length=900)

    @field_validator("body")
    @classmethod
    def _body(cls, v: str) -> str:
        return _check_body(v)


@router.get("/message-templates", response_model=TemplatesOut,
            summary="Textos das mensagens por tipo de manutenção (antes e ao finalizar)")
async def list_templates(user: User, db: TenantDb) -> TemplatesOut:
    custom = {(r["kind"], r["moment"]): r for r in await db.fetch("SELECT * FROM message_templates")}
    items = []
    for kind, kind_label in messages.KINDS.items():
        for moment, moment_label in messages.MOMENTS.items():
            r = custom.get((kind, moment))
            default = messages.DEFAULTS[(kind, moment)]
            items.append(TemplateOut(kind=kind, kind_label=kind_label, moment=moment, moment_label=moment_label,
                                     body=r["body"] if r else default, is_default=r is None, default_body=default,
                                     updated_at=r and r["updated_at"]))
    return TemplatesOut(placeholders=messages.PLACEHOLDERS, items=items)


@router.put("/message-templates/{kind}/{moment}", response_model=TemplateOut, summary="Edita o texto")
async def save_template(kind: Kind, moment: Moment, body: TemplateIn, user: Admin, db: TenantDb,
                        request: Request) -> TemplateOut:
    await db.execute(
        "INSERT INTO message_templates (tenant_id, kind, moment, body, updated_by) VALUES ($1, $2, $3, $4, $5) "
        "ON CONFLICT (tenant_id, kind, moment) DO UPDATE SET body = EXCLUDED.body, updated_by = EXCLUDED.updated_by, "
        "updated_at = now()", user.tenant_id, kind, moment, body.body, user.user_id)
    await audit(db, user.tenant_id, user.user_id, "message_template.update", request=request,
                label=f"{messages.KINDS[kind]} · {messages.MOMENTS[moment]}", details={"body": body.body})
    return next(t for t in (await list_templates(user, db)).items if t.kind == kind and t.moment == moment)


@router.delete("/message-templates/{kind}/{moment}", response_model=TemplateOut, summary="Volta ao texto padrão")
async def reset_template(kind: Kind, moment: Moment, user: Admin, db: TenantDb, request: Request) -> TemplateOut:
    await db.execute("DELETE FROM message_templates WHERE kind = $1 AND moment = $2", kind, moment)
    await audit(db, user.tenant_id, user.user_id, "message_template.reset", request=request,
                label=f"{messages.KINDS[kind]} · {messages.MOMENTS[moment]}")
    return next(t for t in (await list_templates(user, db)).items if t.kind == kind and t.moment == moment)


class PreviewIn(BaseModel):
    body: str = Field(min_length=1, max_length=900)
    starts_at: datetime | None = None
    ends_at: datetime | None = None


class PreviewOut(BaseModel):
    text: str
    length: int
    errors: list[str]


@router.post("/message-templates/preview", response_model=PreviewOut, summary="Como a mensagem chega ao cliente")
async def preview(body: PreviewIn, user: User, db: TenantDb) -> PreviewOut:
    provider = await db.fetchval("SELECT name FROM tenants")
    now = datetime.now(timezone.utc)
    ctx = messages.context(customer_name="Maria Souza", provider=provider, starts_at=body.starts_at or now + timedelta(days=1),
                           ends_at=body.ends_at or now + timedelta(days=1, hours=3), district="Centro")
    text = messages.render(body.body, ctx)
    errors = [f"campo desconhecido: {{{b}}}" for b in messages.unknown_placeholders(body.body)]
    return PreviewOut(text=text, length=len(text), errors=errors)


# ------------------------------------------------------------------ histórico

class MessageOut(BaseModel):
    id: UUID
    customer_id: UUID | None
    customer_name: str | None
    phone: str | None
    body: str
    source_type: str
    source_id: UUID | None
    moment: str
    status: MessageStatus
    attempts: int
    last_error: str | None
    created_at: datetime
    sent_at: datetime | None
    account_name: str | None


class MessagePage(BaseModel):
    items: list[MessageOut]
    total: int
    counts: dict[str, int]           # por status, no mesmo filtro


@router.get("/customer-messages", response_model=MessagePage, summary="Mensagens enviadas (ou na fila) aos clientes")
async def list_messages(
    user: User, db: TenantDb,
    source_id: UUID | None = None,
    moment: Literal["before", "after", "test"] | None = None,
    status_: Annotated[MessageStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> MessagePage:
    where, args = [], []
    for col, value in (("m.source_id", source_id), ("m.moment", moment)):
        if value is not None:
            args.append(value)
            where.append(f"{col} = ${len(args)}")
    cond = (" WHERE " + " AND ".join(where)) if where else ""
    counts = {r["status"]: r["n"] for r in await db.fetch(
        f"SELECT m.status, count(*) AS n FROM customer_messages m{cond} GROUP BY 1", *args)}
    if status_:
        args.append(status_)
        cond += (" AND " if cond else " WHERE ") + f"m.status = ${len(args)}"
    total = await db.fetchval(f"SELECT count(*) FROM customer_messages m{cond}", *args)
    rows = await db.fetch(
        f"SELECT m.*, a.name AS account_name FROM customer_messages m LEFT JOIN whatsapp_accounts a ON a.id = m.account_id"
        f"{cond} ORDER BY m.created_at DESC, m.customer_name LIMIT {int(limit)} OFFSET {int(offset)}", *args)
    return MessagePage(items=[MessageOut(**{k: r[k] for k in MessageOut.model_fields}) for r in rows],
                       total=total, counts=counts)
