"""Alertas no Telegram: envio das mensagens e leitura do que chega ao bot.

Cada canal do tipo telegram tem o próprio bot (token cifrado em secret_enc). O
notificador lê as atualizações de cada bot (getUpdates, sem precisar de endereço
público) a cada poucos segundos e trata:

- "/start <código do canal>": liga o grupo ao canal (o link "adicionar ao grupo" da
  tela de Notificações manda isso). Sem o código certo, nada muda: quem achar o bot
  não consegue desviar os alarmes para outro grupo.
- "/start <código do usuário>": vincula o Telegram de quem mandou à conta dele na
  Lumio (Minha conta → Telegram), para o botão "Assumir" saber quem clicou.
- botão "Assumir" (callback "a:<alarme>"): assume o chamado em nome do usuário
  vinculado, como o botão do painel, e troca o botão por "Com <nome>".

O token do bot vai no caminho da URL da API do Telegram: nenhum erro guardado ou
registrado leva a URL (ou o token).
"""

from __future__ import annotations

import json
import logging
import re
import time
from datetime import timedelta, timezone
from html import escape
from uuid import UUID

import asyncpg
import httpx
from cryptography.fernet import Fernet

log = logging.getLogger("lumio_worker.telegram")

API_URL = "https://api.telegram.org"
POLL_EVERY_S = 1.5
BRT = timezone(timedelta(hours=-3))

SEVERITY_EMOJI = {"critical": "🔴", "major": "🟠", "minor": "🟡", "warning": "🔵"}
_START = re.compile(r"^/(?:start|vincular)(?:@\w+)?(?:\s+(\S+))?\s*$", re.IGNORECASE)


class TelegramError(Exception):
    def __init__(self, message: str, *, retry: bool, migrate_to: int | None = None):
        super().__init__(message)
        self.retry = retry
        self.migrate_to = migrate_to


def button_url(public_url: str, alarm_id) -> str | None:
    """O Telegram só aceita link público (https); em desenvolvimento fica sem o botão."""
    return f"{public_url}/alarms/{alarm_id}" if public_url.startswith("https://") else None


def keyboard(alarm_id, public_url: str, *, assigned_to: str | None = None, closed: bool = False) -> dict:
    row = []
    if closed:
        pass
    elif assigned_to:
        row.append({"text": f"👤 Com {assigned_to}", "callback_data": "x"})
    else:
        row.append({"text": "✋ Assumir", "callback_data": f"a:{alarm_id}"})
    url = button_url(public_url, alarm_id)
    if url:
        row.append({"text": "Abrir na Lumio", "url": url})
    return {"inline_keyboard": [row] if row else []}


def message_html(n, kind: str, where: str, text: str) -> str:
    """Texto da mensagem (HTML do Telegram) a partir do texto do e-mail."""
    if n["event"] == "test":
        return f"🧪 <b>Teste da Lumio</b>\n\n{escape(text)}"
    if n["event"] == "cleared":
        head = f"✅ <b>NORMALIZADO · {escape(kind)}</b>"
    elif n["event"] == "escalated":
        head = f"⏰ <b>ESCALONADO · {escape(kind)}</b>"
    else:
        from .notify import SEVERITY_LABEL
        head = f"{SEVERITY_EMOJI.get(n['severity'], '⚠️')} <b>{SEVERITY_LABEL[n['severity']]} · {escape(kind)}</b>"
    skip = {"Normalizado.", f"{kind} em {where}"}
    lines = []
    for line in text.split("\n"):
        if not line.strip() or line in skip or line.startswith(("Severidade:", "Painel:")):
            continue
        label, sep, value = line.partition(": ")
        lines.append(f"{escape(label)}: <b>{escape(value)}</b>" if sep and len(label) <= 24 else escape(line))
    return "\n".join([head, escape(where), "", *lines]).strip()


class Telegram:
    def __init__(self, pool: asyncpg.Pool, fernet: Fernet, http: httpx.AsyncClient, *, public_url: str = "",
                 api_url: str = API_URL, redis=None):
        self.pool = pool
        self.fernet = fernet
        self.http = http
        self.public_url = public_url.rstrip("/")
        self.api_url = api_url.rstrip("/")
        self.redis = redis
        self._next_poll = 0.0

    def token(self, secret_enc: str) -> str:
        return self.fernet.decrypt(secret_enc.encode()).decode()

    async def call(self, token: str, method: str, payload: dict) -> dict | list | bool:
        try:
            resp = await self.http.post(f"{self.api_url}/bot{token}/{method}", json=payload, timeout=15)
            data = resp.json()
        except (httpx.HTTPError, ValueError) as e:
            raise TelegramError(f"Telegram fora do ar ou sem rede ({type(e).__name__})", retry=True) from None
        if data.get("ok"):
            return data["result"]
        code, desc = data.get("error_code") or resp.status_code, str(data.get("description", "erro"))[:300]
        params = data.get("parameters") or {}
        if params.get("migrate_to_chat_id"):
            raise TelegramError(desc, retry=True, migrate_to=int(params["migrate_to_chat_id"]))
        if code == 401:
            raise TelegramError("o Telegram recusou o token do bot (apagado ou trocado no @BotFather?)", retry=False)
        if code == 403:
            raise TelegramError(f"o bot não pode mandar mensagem no grupo (foi removido?): {desc}", retry=False)
        raise TelegramError(f"Telegram: {desc}", retry=code == 429 or code >= 500)

    # ------------------------------------------------------------------ envio

    async def send(self, n, kind: str, where: str, text: str) -> str:
        """Manda a entrega e devolve o id da mensagem (vai para notifications.external_id)."""
        if not n["target"]:
            raise TelegramError("o bot ainda não foi adicionado a um grupo: use \"Adicionar ao grupo\" em Notificações",
                                retry=False)
        token = self.token(n["secret_enc"])
        payload: dict = {"chat_id": int(n["target"]), "text": message_html(n, kind, where, text), "parse_mode": "HTML",
                         "link_preview_options": {"is_disabled": True}}
        if n["event"] in ("opened", "escalated") and n["alarm_id"]:
            closed = n["status_alarm"] == "cleared" or n["work_closed_at"] is not None
            payload["reply_markup"] = keyboard(n["alarm_id"], self.public_url, assigned_to=n["assigned_to_name"],
                                               closed=closed)
        if n["event"] == "cleared" and n["opened_message_id"]:
            payload["reply_parameters"] = {"message_id": int(n["opened_message_id"]),
                                           "allow_sending_without_reply": True}
        try:
            result = await self.call(token, "sendMessage", payload)
        except TelegramError as e:
            if not e.migrate_to:
                raise
            # o grupo virou supergrupo: o Telegram dá o id novo; guarda e manda de novo
            await self.pool.execute("UPDATE notification_channels SET target = $2 WHERE id = $1",
                                    n["channel_id"], str(e.migrate_to))
            payload["chat_id"] = e.migrate_to
            result = await self.call(token, "sendMessage", payload)
        if n["event"] == "cleared" and n["opened_message_id"]:
            try:                                  # normalizou: tira o "Assumir" da mensagem do alarme
                await self.call(token, "editMessageReplyMarkup", {
                    "chat_id": payload["chat_id"], "message_id": int(n["opened_message_id"]),
                    "reply_markup": keyboard(n["alarm_id"], self.public_url, closed=True)})
            except TelegramError:
                pass
        return str(result["message_id"])

    # ------------------------------------------------------------------ o que chega ao bot

    async def poll(self) -> int:
        """Lê as atualizações de todos os bots (no máximo a cada POLL_EVERY_S). Devolve quantas tratou."""
        if time.monotonic() < self._next_poll:
            return 0
        self._next_poll = time.monotonic() + POLL_EVERY_S
        channels = await self.pool.fetch(
            "SELECT c.id, c.tenant_id, c.name, c.target, c.secret_enc, c.telegram_bot, c.telegram_connect_code, "
            "c.telegram_offset, t.name AS tenant_name FROM notification_channels c JOIN tenants t ON t.id = c.tenant_id "
            "WHERE c.type = 'telegram' AND c.enabled AND c.secret_enc IS NOT NULL")
        handled = 0
        for c in channels:
            try:
                handled += await self._poll_channel(c)
            except TelegramError as e:
                log.warning("canal %s: não li as atualizações do bot: %s", c["name"], e)
        return handled

    async def _poll_channel(self, c) -> int:
        token = self.token(c["secret_enc"])
        updates = await self.call(token, "getUpdates", {
            "offset": c["telegram_offset"], "timeout": 0, "allowed_updates": ["message", "callback_query"]})
        for u in updates:
            try:
                if "callback_query" in u:
                    await self._callback(c, token, u["callback_query"])
                elif "message" in u:
                    await self._message(c, token, u["message"])
            except TelegramError as e:
                log.warning("canal %s: falha ao responder no Telegram: %s", c["name"], e)
            except Exception:  # noqa: BLE001 (uma atualização ruim não trava as outras)
                log.exception("canal %s: atualização %s", c["name"], u.get("update_id"))
            await self.pool.execute("UPDATE notification_channels SET telegram_offset = $2 WHERE id = $1",
                                    c["id"], u["update_id"] + 1)
        return len(updates)

    async def _reply(self, token: str, chat_id: int, text: str) -> None:
        await self.call(token, "sendMessage", {"chat_id": chat_id, "text": text, "parse_mode": "HTML"})

    async def _message(self, c, token: str, msg: dict) -> None:
        m = _START.match(msg.get("text") or "")
        if not m:
            return
        code, chat, sender = m.group(1), msg["chat"], msg.get("from") or {}
        if code and c["telegram_connect_code"] and code == c["telegram_connect_code"]:
            title = chat.get("title") or " ".join(x for x in (chat.get("first_name"), chat.get("last_name")) if x)
            async with self.pool.acquire() as conn, conn.transaction():
                await conn.execute(
                    "UPDATE notification_channels SET target = $2, telegram_chat_title = $3, telegram_connect_code = NULL "
                    "WHERE id = $1", c["id"], str(chat["id"]), title or "chat privado")
                await conn.execute(
                    "INSERT INTO audit_log (tenant_id, actor_name, action, target_type, target_id, target_label, details) "
                    "VALUES ($1, $2, 'channel.telegram_chat', 'channel', $3, $4, $5::jsonb)",
                    c["tenant_id"], f"{_who(sender)} (Telegram)", c["id"], c["name"],
                    json.dumps({"chat": title, "chat_id": chat["id"]}, ensure_ascii=False))
            log.info("canal %s ligado ao chat %s", c["name"], chat["id"])
            await self._reply(token, chat["id"],
                              f"✅ Pronto! Os alarmes da Lumio ({escape(c['tenant_name'])}) vão chegar aqui.\n"
                              "Para assumir um alarme pelo botão, cada pessoa vincula o Telegram em "
                              "<b>Minha conta</b> na Lumio.")
            return
        if code and sender.get("id"):
            user = await self._link_user(c, code, sender)
            if user:
                await self._reply(token, chat["id"],
                                  f"✅ Telegram vinculado à conta de <b>{escape(user)}</b> na Lumio. "
                                  "Agora você pode assumir alarmes pelo botão das mensagens.")
                return
            await self._reply(token, chat["id"], "Código inválido ou vencido. Gere outro na Lumio e tente de novo.")
            return
        await self._reply(token, chat["id"],
                          "Olá! Sou o bot de alarmes da Lumio. Para receber os alarmes num grupo, use "
                          "<b>Adicionar ao grupo</b> em Notificações, na Lumio.")

    async def _link_user(self, c, code: str, sender: dict) -> str | None:
        async with self.pool.acquire() as conn, conn.transaction():
            user = await conn.fetchrow(
                "SELECT id, name FROM users WHERE tenant_id = $1 AND telegram_link_code = $2 "
                "AND telegram_link_expires > now() FOR UPDATE", c["tenant_id"], code)
            if user is None:
                return None
            # o mesmo Telegram estava em outra conta do provedor: passa para esta
            await conn.execute("UPDATE users SET telegram_user_id = NULL, telegram_name = NULL "
                               "WHERE tenant_id = $1 AND telegram_user_id = $2", c["tenant_id"], sender["id"])
            await conn.execute(
                "UPDATE users SET telegram_user_id = $2, telegram_name = $3, telegram_link_code = NULL, "
                "telegram_link_expires = NULL WHERE id = $1", user["id"], sender["id"], _who(sender))
            await conn.execute(
                "INSERT INTO audit_log (tenant_id, actor_id, actor_name, action, target_type, target_id, target_label, "
                "details) VALUES ($1, $2, $3, 'user.telegram_link', 'user', $2, $3, $4::jsonb)",
                c["tenant_id"], user["id"], user["name"], json.dumps({"telegram": _who(sender)}, ensure_ascii=False))
        return user["name"]

    async def _callback(self, c, token: str, q: dict) -> None:
        async def answer(text: str, alert: bool = False) -> None:
            await self.call(token, "answerCallbackQuery",
                            {"callback_query_id": q["id"], "text": text, "show_alert": alert})

        data, msg = q.get("data") or "", q.get("message") or {}
        if not data.startswith("a:"):
            await answer("Este chamado já tem responsável.")
            return
        if str((msg.get("chat") or {}).get("id")) != (c["target"] or ""):
            await answer("Este grupo não recebe os alarmes deste canal.", alert=True)
            return
        try:
            alarm_id = UUID(data[2:])
        except ValueError:
            return
        name, problem, assigned = await self._assign(c["tenant_id"], alarm_id, q["from"]["id"])
        if problem:
            await answer(problem, alert=True)
        else:
            await answer("Chamado assumido. Bom atendimento!")
        if assigned or problem in ("Chamado já encerrado.",):
            try:
                await self.call(token, "editMessageReplyMarkup", {
                    "chat_id": msg["chat"]["id"], "message_id": msg["message_id"],
                    "reply_markup": keyboard(alarm_id, self.public_url, assigned_to=assigned,
                                             closed=assigned is None)})
            except TelegramError:
                pass
        if name and not problem and self.redis is not None:
            try:
                await self.redis.publish(f"lumio:events:{c['tenant_id']}",
                                         json.dumps({"type": "alarm.updated", "alarm_id": str(alarm_id)}))
            except Exception as e:  # noqa: BLE001 (tempo real é melhor-esforço)
                log.warning("não consegui avisar o painel (%s)", e)

    async def _assign(self, tenant_id: UUID, alarm_id: UUID, telegram_id: int) -> tuple[str | None, str | None, str | None]:
        """Assume o chamado. Devolve (quem assumiu, problema para mostrar, nome de quem está com ele)."""
        async with self.pool.acquire() as conn, conn.transaction():
            user = await conn.fetchrow("SELECT id, name FROM users WHERE tenant_id = $1 AND telegram_user_id = $2",
                                       tenant_id, telegram_id)
            if user is None:
                return None, ("Vincule o seu Telegram à Lumio primeiro: Minha conta → Telegram. "
                              "Depois é só clicar em Assumir de novo."), None
            alarm = await conn.fetchrow(
                "SELECT a.id, a.parent_id, a.assigned_to, a.work_closed_at, u.name AS assigned_name FROM alarms a "
                "LEFT JOIN users u ON u.id = a.assigned_to WHERE a.id = $1 AND a.tenant_id = $2 FOR UPDATE OF a",
                alarm_id, tenant_id)
            if alarm is None or alarm["parent_id"] is not None:
                return None, "Alarme não encontrado.", None
            if alarm["work_closed_at"] is not None:
                return None, "Chamado já encerrado.", None
            if alarm["assigned_to"] == user["id"]:
                return None, "Você já está com este chamado.", user["name"]
            if alarm["assigned_to"] is not None:
                return None, f"Este chamado já está com {alarm['assigned_name']}.", alarm["assigned_name"]
            await conn.execute(
                "UPDATE alarms SET assigned_to = $2, assigned_at = now(), "
                "first_assigned_at = coalesce(first_assigned_at, now()) WHERE id = $1", alarm_id, user["id"])
            await conn.execute(
                "UPDATE alarms SET status = 'acknowledged', acknowledged_at = now(), acknowledged_by = $2 "
                "WHERE (id = $1 OR parent_id = $1) AND status = 'active'", alarm_id, user["id"])
            await conn.execute(
                "INSERT INTO alarm_events (tenant_id, alarm_id, kind, actor_id, target_id, body) "
                "VALUES ($1, $2, 'assigned', $3, $3, 'pelo Telegram')", tenant_id, alarm_id, user["id"])
        log.info("chamado %s assumido pelo Telegram", alarm_id)
        return user["name"], None, user["name"]


def _who(sender: dict) -> str:
    name = " ".join(x for x in (sender.get("first_name"), sender.get("last_name")) if x)
    if sender.get("username"):
        return f"{name} (@{sender['username']})".strip() if name else f"@{sender['username']}"
    return name or str(sender.get("id", "?"))
