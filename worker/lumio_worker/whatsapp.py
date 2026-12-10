"""WhatsApp para os clientes, pelo notificador.

1. Enfileira: manutenção com aviso ligado entra na janela do "aviso antes"
   (início - N horas) ou termina -> uma mensagem por cliente afetado em
   customer_messages (cliente sem celular válido ou que pediu para não receber fica
   registrado como "skipped", para o provedor ver quem ficou de fora).
2. Envia: pega as vencidas (FOR UPDATE SKIP LOCKED), manda pela API oficial da Meta
   (modelo aprovado, texto no campo {{1}}) e tenta de novo com espera crescente.

Conta em modo teste (test_phone): tudo vai para o número de teste, com o nome do
cliente na frente, para conferir antes de ligar de verdade.
"""

from __future__ import annotations

import logging
from datetime import timedelta

import asyncpg
import httpx
from cryptography.fernet import Fernet, InvalidToken

from . import messages

log = logging.getLogger("lumio_worker.whatsapp")

GRAPH_URL = "https://graph.facebook.com/v21.0"
MAX_ATTEMPTS = 5
BATCH = 20

# Janelas que chegaram no momento de avisar (antes) ou terminaram (depois).
# Marcar e enfileirar acontecem na mesma transação.
CLAIM_BEFORE_SQL = """
    UPDATE maintenance_windows w SET before_queued_at = now()
    WHERE w.id IN (
        SELECT id FROM maintenance_windows
        WHERE notify_customers AND cancelled_at IS NULL AND before_queued_at IS NULL
          AND now() >= starts_at - make_interval(hours => notify_before_h) AND now() < ends_at
        LIMIT 20 FOR UPDATE SKIP LOCKED)
    RETURNING w.*
"""
CLAIM_AFTER_SQL = """
    UPDATE maintenance_windows w SET after_queued_at = now()
    WHERE w.id IN (
        SELECT id FROM maintenance_windows
        WHERE notify_customers AND cancelled_at IS NULL AND after_queued_at IS NULL
          AND ends_at <= now() AND ends_at > now() - interval '1 day' AND starts_at <= now()
        LIMIT 20 FOR UPDATE SKIP LOCKED)
    RETURNING w.*
"""
# Clientes com ONU na OLT (ou na PON) da janela
AUDIENCE_SQL = """
    SELECT DISTINCT ON (c.id) c.id, c.name, c.phone, c.district, c.whatsapp_opt_out
    FROM customers c
    JOIN onus n ON n.tenant_id = c.tenant_id AND n.serial = c.onu_serial
    WHERE c.tenant_id = $1 AND n.olt_id = $2 AND ($3::uuid IS NULL OR n.pon_id = $3)
    ORDER BY c.id
"""
# Migração: as ONUs saem da PON de origem; o público é o do plano
MIGRATION_AUDIENCE_SQL = """
    SELECT DISTINCT ON (c.id) c.id, c.name, c.phone, c.district, c.whatsapp_opt_out
    FROM olt_migration_items i
    JOIN customers c ON c.tenant_id = i.tenant_id AND c.onu_serial = i.serial
    WHERE i.migration_id = $1 AND i.source_pon_id = $2
    ORDER BY c.id
"""
ACCOUNT_SQL = """
    SELECT * FROM whatsapp_accounts
    WHERE tenant_id = $1 AND enabled AND (id = $2 OR ($2::uuid IS NULL AND is_default))
    ORDER BY (id = $2) DESC NULLS LAST LIMIT 1
"""
DUE_SQL = """
    UPDATE customer_messages SET status = 'sending', attempts = attempts + 1
    WHERE id IN (SELECT id FROM customer_messages WHERE status = 'pending' AND next_attempt_at <= now()
                 ORDER BY next_attempt_at LIMIT $1 FOR UPDATE SKIP LOCKED)
    RETURNING id
"""
DETAIL_SQL = """
    SELECT m.*, a.phone_number_id, a.token_enc, a.template_name, a.template_lang, a.test_phone, a.enabled AS account_enabled
    FROM customer_messages m LEFT JOIN whatsapp_accounts a ON a.id = m.account_id
    WHERE m.id = $1
"""

# Erros da Meta que valem tentar de novo (limite de envio, instabilidade)
RETRY_CODES = {4, 80007, 130429, 131000, 131016, 131048, 131056, 133004}
ERROR_TEXT = {
    190: "a Meta recusou o token de acesso (expirado ou sem permissão); gere outro e atualize a conta",
    100: "a Meta recusou o pedido (confira o ID do número)",
    131026: "o número não tem WhatsApp ou não pode receber mensagens",
    131030: "o número não está na lista de teste da conta da Meta (conta em modo de desenvolvimento)",
    132000: "o modelo aprovado não tem exatamente um campo {{1}}",
    132001: "o modelo não existe ou não foi aprovado neste idioma; confira o nome e o idioma na conta",
    132015: "o modelo foi pausado pela Meta (qualidade baixa)",
    132016: "o modelo foi desativado pela Meta",
    131049: "a Meta segurou a mensagem para proteger a experiência do usuário; tente mais tarde",
    368: "a conta da Meta está bloqueada temporariamente",
}


class SendError(Exception):
    def __init__(self, message: str, retry: bool):
        super().__init__(message)
        self.retry = retry


def backoff(attempts: int) -> timedelta:
    return timedelta(seconds=60 * 2 ** max(0, attempts - 1))


class WhatsAppSender:
    def __init__(self, pool: asyncpg.Pool, fernet: Fernet, http: httpx.AsyncClient, *, api_url: str = GRAPH_URL):
        self.pool = pool
        self.fernet = fernet
        self.http = http
        self.api_url = api_url.rstrip("/")
        self.sent = 0
        self.failed = 0

    # ------------------------------------------------------------ fila

    async def queue_due(self) -> int:
        """Enfileira os avisos das janelas que chegaram na hora. Devolve quantas mensagens criou."""
        total = 0
        for moment, sql in (("before", CLAIM_BEFORE_SQL), ("after", CLAIM_AFTER_SQL)):
            async with self.pool.acquire() as conn, conn.transaction():
                for w in await conn.fetch(sql):
                    total += await self._queue_window(conn, w, moment)
        return total

    async def _queue_window(self, conn: asyncpg.Connection, w: asyncpg.Record, moment: str) -> int:
        account = await conn.fetchrow(ACCOUNT_SQL, w["tenant_id"], w["whatsapp_account_id"])
        provider = await conn.fetchval("SELECT name FROM tenants WHERE id = $1", w["tenant_id"])
        body = w["msg_before" if moment == "before" else "msg_after"] or await conn.fetchval(
            "SELECT body FROM message_templates WHERE tenant_id = $1 AND kind = $2 AND moment = $3",
            w["tenant_id"], w["kind"], moment) or messages.DEFAULTS[(w["kind"], moment)]
        rows = []
        audience = (await conn.fetch(MIGRATION_AUDIENCE_SQL, w["migration_id"], w["pon_id"]) if w["migration_id"]
                    else await conn.fetch(AUDIENCE_SQL, w["tenant_id"], w["olt_id"], w["pon_id"]))
        for c in audience:
            phone = messages.normalize_phone(c["phone"])
            text = messages.render(body, messages.context(customer_name=c["name"], provider=provider,
                                                          starts_at=w["starts_at"], ends_at=w["ends_at"],
                                                          district=c["district"]))
            status, error = "pending", None
            if account is None:
                status, error = "skipped", "nenhuma conta de WhatsApp ativa (cadastre em Mensagens aos clientes)"
            elif c["whatsapp_opt_out"]:
                status, error = "skipped", "o cliente pediu para não receber mensagens"
            elif phone is None:
                status, error = "skipped", "sem celular válido no cadastro"
            rows.append((w["tenant_id"], account and account["id"], c["id"], c["name"], phone, text, w["id"],
                         moment, status, error))
        if rows:
            await conn.executemany(
                "INSERT INTO customer_messages (tenant_id, account_id, customer_id, customer_name, phone, body, "
                "source_type, source_id, moment, status, last_error) "
                "VALUES ($1, $2, $3, $4, $5, $6, 'maintenance', $7, $8, $9, $10) ON CONFLICT DO NOTHING", rows)
        log.info("manutenção %s: %d mensagens (%s) na fila", w["id"], len(rows), moment)
        return len(rows)

    # ------------------------------------------------------------ envio

    async def send_due(self) -> int:
        ids = [r["id"] for r in await self.pool.fetch(DUE_SQL, BATCH)]
        for i in ids:                       # um por vez: a Meta limita a vazão por número
            await self._deliver(i)
        return len(ids)

    async def _deliver(self, message_id) -> None:
        m = await self.pool.fetchrow(DETAIL_SQL, message_id)
        try:
            if m["phone_number_id"] is None or not m["account_enabled"]:
                raise SendError("a conta de WhatsApp foi removida ou desligada", retry=False)
            to, text = m["phone"], m["body"]
            if m["test_phone"]:
                if m["moment"] != "test":
                    text = f"[TESTE · para {m['customer_name'] or '?'} ({m['phone'] or 'sem celular'})] {text}"
                to = m["test_phone"]
            if not to:
                raise SendError("sem celular válido", retry=False)
            try:
                token = self.fernet.decrypt(m["token_enc"].encode()).decode()
            except InvalidToken:
                raise SendError("token cifrado com outra chave (LUMIO_SECRET_KEY mudou?)", retry=False)
            wa_id = await self._post(m["phone_number_id"], token, to, m["template_name"], m["template_lang"], text)
        except SendError as e:
            if e.retry and m["attempts"] < MAX_ATTEMPTS:
                await self.pool.execute(
                    "UPDATE customer_messages SET status = 'pending', last_error = $2, "
                    "next_attempt_at = now() + $3::interval WHERE id = $1", m["id"], str(e)[:500], backoff(m["attempts"]))
                log.warning("WhatsApp %s falhou (tentativa %d): %s", m["id"], m["attempts"], e)
            else:
                self.failed += 1
                await self.pool.execute("UPDATE customer_messages SET status = 'failed', last_error = $2 WHERE id = $1",
                                        m["id"], str(e)[:500])
                log.warning("WhatsApp %s: %s", m["id"], e)
        else:
            self.sent += 1
            await self.pool.execute(
                "UPDATE customer_messages SET status = 'sent', sent_at = now(), last_error = NULL, wa_message_id = $2 "
                "WHERE id = $1", m["id"], wa_id)

    async def _post(self, phone_number_id: str, token: str, to: str, template: str, lang: str, text: str) -> str:
        payload = {
            "messaging_product": "whatsapp", "to": to, "type": "template",
            "template": {"name": template, "language": {"code": lang},
                         "components": [{"type": "body", "parameters": [{"type": "text", "text": text}]}]},
        }
        try:
            resp = await self.http.post(f"{self.api_url}/{phone_number_id}/messages", json=payload,
                                        headers={"Authorization": f"Bearer {token}"})
        except httpx.HTTPError as e:
            raise SendError(f"sem resposta da Meta ({type(e).__name__})", retry=True) from e
        if resp.status_code == 200:
            try:
                return resp.json()["messages"][0]["id"]
            except (ValueError, KeyError, IndexError):
                return ""
        try:
            err = resp.json().get("error", {})
        except ValueError:
            err = {}
        code = err.get("code")
        sub = (err.get("error_data") or {}).get("details") or err.get("message") or f"HTTP {resp.status_code}"
        text = ERROR_TEXT.get(code) or f"a Meta recusou: {sub}"
        retry = code in RETRY_CODES or resp.status_code >= 500 or resp.status_code == 429
        raise SendError(f"{text} (código {code})" if code else text, retry=retry)
