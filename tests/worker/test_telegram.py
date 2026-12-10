"""Alertas no Telegram: ligar o grupo, enviar o alarme, vincular o usuário, assumir
pelo botão e avisar quando normaliza. O Telegram é falso (httpx.MockTransport)."""

import json
import time

import httpx
import pytest
from cryptography.fernet import Fernet

from lumio_worker import telegram as tg
from lumio_worker.notify import Notifier, SmtpConfig

from .conftest import needs_db, rec

pytestmark = needs_db

KEY = Fernet.generate_key().decode()
TOKEN = "123456789:AAH-token-de-teste_abcdefghijklmnopqrstu"
GROUP = -1001234567890
ANA_TG = 555


class FakeTelegram:
    """Guarda cada chamada; `updates` é a fila que o getUpdates devolve."""

    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self.updates: list[dict] = []
        self.next_id = 100
        self.fail: dict | None = None            # resposta de erro para o próximo sendMessage

    def handler(self, request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[1]
        assert request.url.path.startswith(f"/bot{TOKEN}/")
        body = json.loads(request.content or b"{}")
        self.calls.append((method, body))
        if method == "getUpdates":
            ready = [u for u in self.updates if u["update_id"] >= body["offset"]]
            return httpx.Response(200, json={"ok": True, "result": ready})
        if method == "sendMessage":
            if self.fail:
                fail, self.fail = self.fail, None
                return httpx.Response(fail["error_code"], json={"ok": False, **fail})
            self.next_id += 1
            return httpx.Response(200, json={"ok": True, "result": {"message_id": self.next_id}})
        return httpx.Response(200, json={"ok": True, "result": True})

    def push(self, **update) -> None:
        self.updates.append({"update_id": len(self.updates) + 1, **update})

    def sent(self, method: str = "sendMessage") -> list[dict]:
        return [b for m, b in self.calls if m == method]


@pytest.fixture
def fake():
    return FakeTelegram()


@pytest.fixture
def notifier(pool, fake, monkeypatch):
    monkeypatch.setattr(tg, "POLL_EVERY_S", 0.0)
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake.handler))
    return Notifier(pool, KEY, SmtpConfig(host=None), public_url="https://painel.lumio.test", http=http)


async def setup(pool, processor) -> tuple:
    await processor.handle(rec("event", kind="olt_reachable", source="poll"))      # cria o tenant
    tid = processor.tenant_id
    channel = await pool.fetchval(
        "INSERT INTO notification_channels (tenant_id, name, type, target, secret_enc, min_severity, telegram_bot, "
        "telegram_connect_code) VALUES ($1, 'NOC', 'telegram', '', $2, 'major', 'lumio_noc_bot', 'gCODIGOGRUPO1') "
        "RETURNING id", tid, Fernet(KEY.encode()).encrypt(TOKEN.encode()).decode())
    ana = await pool.fetchval(
        "INSERT INTO users (tenant_id, email, name, password_hash, telegram_link_code, telegram_link_expires) "
        "VALUES ($1, 'ana@a.com.br', 'Ana', 'x', 'uCODIGOANA123', now() + interval '15 minutes') RETURNING id", tid)
    return tid, channel, ana


def group_msg(text: str, sender_id: int = 777) -> dict:
    return {"message": {"message_id": 1, "text": text, "chat": {"id": GROUP, "type": "supergroup", "title": "NOC Provedor"},
                        "from": {"id": sender_id, "first_name": "Zé"}}}


async def test_fluxo_completo(processor, pool, notifier, fake):
    tid, channel, ana = await setup(pool, processor)

    # 1. alguém sem o código manda /start: nada muda
    fake.push(**group_msg("/start@lumio_noc_bot codigo-errado"))
    await notifier.run_once()
    assert await pool.fetchval("SELECT target FROM notification_channels") == ""
    assert "inválido" in fake.sent()[-1]["text"]

    # 2. link "adicionar ao grupo": /start com o código liga o grupo (e o código deixa de valer)
    fake.push(**group_msg("/start@lumio_noc_bot gCODIGOGRUPO1"))
    await notifier.run_once()
    row = await pool.fetchrow("SELECT target, telegram_chat_title, telegram_connect_code, telegram_offset "
                              "FROM notification_channels")
    assert (row["target"], row["telegram_chat_title"], row["telegram_connect_code"]) == (str(GROUP), "NOC Provedor", None)
    assert row["telegram_offset"] == 3                               # não relê as mesmas mensagens
    assert "vão chegar aqui" in fake.sent()[-1]["text"]
    assert await pool.fetchval("SELECT count(*) FROM audit_log WHERE action = 'channel.telegram_chat'") == 1

    # 3. alarme crítico: mensagem no grupo com "Assumir" e "Abrir na Lumio"
    await processor.handle(rec("event", kind="olt_unreachable", source="poll", error="timeout"))
    await notifier.run_once()
    msg = fake.sent()[-1]
    assert msg["chat_id"] == GROUP and msg["parse_mode"] == "HTML"
    assert msg["text"].startswith("🔴 <b>CRÍTICO · OLT inacessível</b>\nolt-1")
    alarm = await pool.fetchval("SELECT id FROM alarms WHERE kind = 'olt_unreachable'")
    [buttons] = msg["reply_markup"]["inline_keyboard"]
    assert buttons == [{"text": "✋ Assumir", "callback_data": f"a:{alarm}"},
                       {"text": "Abrir na Lumio", "url": f"https://painel.lumio.test/alarms/{alarm}"}]
    sent = await pool.fetchrow("SELECT status, external_id FROM notifications WHERE event = 'opened'")
    assert (sent["status"], sent["external_id"]) == ("sent", str(fake.next_id))
    opened_message = fake.next_id

    # 4. Ana clica em Assumir sem ter vinculado o Telegram: aviso, nada muda
    click = {"id": "cb1", "data": f"a:{alarm}", "from": {"id": ANA_TG, "first_name": "Ana"},
             "message": {"message_id": opened_message, "chat": {"id": GROUP}}}
    fake.push(callback_query=click)
    await notifier.run_once()
    [answer] = fake.sent("answerCallbackQuery")
    assert answer["show_alert"] and "Vincule o seu Telegram" in answer["text"]
    assert await pool.fetchval("SELECT assigned_to FROM alarms WHERE id = $1", alarm) is None

    # 5. Ana vincula (link de Minha conta → /start com o código dela, no privado)
    fake.push(message={"message_id": 2, "text": "/start uCODIGOANA123", "chat": {"id": ANA_TG, "type": "private"},
                       "from": {"id": ANA_TG, "first_name": "Ana", "username": "ana_noc"}})
    await notifier.run_once()
    user = await pool.fetchrow("SELECT telegram_user_id, telegram_name, telegram_link_code FROM users WHERE id = $1", ana)
    assert (user["telegram_user_id"], user["telegram_name"], user["telegram_link_code"]) == (ANA_TG, "Ana (@ana_noc)", None)
    assert fake.sent()[-1]["chat_id"] == ANA_TG and "conta de <b>Ana</b>" in fake.sent()[-1]["text"]

    # 6. agora o botão assume o chamado em nome dela e vira "Com Ana"
    fake.push(callback_query={**click, "id": "cb2"})
    await notifier.run_once()
    assert fake.sent("answerCallbackQuery")[-1]["text"].startswith("Chamado assumido")
    a = await pool.fetchrow("SELECT assigned_to, status, acknowledged_by FROM alarms WHERE id = $1", alarm)
    assert (a["assigned_to"], a["status"], a["acknowledged_by"]) == (ana, "acknowledged", ana)
    event = await pool.fetchrow("SELECT kind, actor_id, target_id, body FROM alarm_events WHERE alarm_id = $1", alarm)
    assert (event["kind"], event["actor_id"], event["target_id"], event["body"]) == ("assigned", ana, ana, "pelo Telegram")
    edit = fake.sent("editMessageReplyMarkup")[-1]
    assert edit["message_id"] == opened_message
    assert edit["reply_markup"]["inline_keyboard"][0][0] == {"text": "👤 Com Ana", "callback_data": "x"}

    # 7. outra pessoa clica depois: o chamado continua com a Ana
    await pool.execute("INSERT INTO users (tenant_id, email, name, password_hash, telegram_user_id) "
                       "VALUES ($1, 'bia@a.com.br', 'Bia', 'x', 888)", tid)
    fake.push(callback_query={**click, "id": "cb3", "from": {"id": 888, "first_name": "Bia"}})
    await notifier.run_once()
    assert "já está com Ana" in fake.sent("answerCallbackQuery")[-1]["text"]
    assert await pool.fetchval("SELECT assigned_to FROM alarms WHERE id = $1", alarm) == ana

    # 8. normalizou: responde à mensagem do alarme e tira o botão dela
    await processor.handle(rec("event", kind="olt_reachable", source="poll"))
    await notifier.run_once()
    reply = fake.sent()[-1]
    assert reply["text"].startswith("✅ <b>NORMALIZADO · OLT inacessível</b>")
    assert reply["reply_parameters"] == {"message_id": opened_message, "allow_sending_without_reply": True}
    last_edit = fake.sent("editMessageReplyMarkup")[-1]
    assert last_edit["message_id"] == opened_message
    assert last_edit["reply_markup"]["inline_keyboard"] == [
        [{"text": "Abrir na Lumio", "url": f"https://painel.lumio.test/alarms/{alarm}"}]]


async def test_botao_de_outro_grupo_nao_assume(processor, pool, notifier, fake):
    tid, channel, ana = await setup(pool, processor)
    await pool.execute("UPDATE notification_channels SET target = $1", str(GROUP))
    await pool.execute("UPDATE users SET telegram_user_id = $1 WHERE id = $2", ANA_TG, ana)
    await processor.handle(rec("event", kind="olt_unreachable", source="poll"))
    alarm = await pool.fetchval("SELECT id FROM alarms")
    fake.push(callback_query={"id": "cb", "data": f"a:{alarm}", "from": {"id": ANA_TG},
                              "message": {"message_id": 9, "chat": {"id": -42}}})
    await notifier.run_once()
    assert await pool.fetchval("SELECT assigned_to FROM alarms") is None
    assert "não recebe os alarmes" in fake.sent("answerCallbackQuery")[-1]["text"]


async def test_sem_grupo_ligado_falha_com_instrucao(processor, pool, notifier, fake):
    await setup(pool, processor)
    await processor.handle(rec("event", kind="olt_unreachable", source="poll"))
    await notifier.run_once()
    row = await pool.fetchrow("SELECT status, last_error FROM notifications")
    assert row["status"] == "failed" and "Adicionar ao grupo" in row["last_error"]
    assert not fake.sent()


async def test_bot_removido_do_grupo_nao_vaza_o_token(processor, pool, notifier, fake, caplog):
    await setup(pool, processor)
    await pool.execute("UPDATE notification_channels SET target = $1", str(GROUP))
    await processor.handle(rec("event", kind="olt_unreachable", source="poll"))
    fake.fail = {"error_code": 403, "description": "Forbidden: bot was kicked from the supergroup chat"}
    await notifier.run_once()
    row = await pool.fetchrow("SELECT status, last_error FROM notifications")
    assert row["status"] == "failed" and "foi removido" in row["last_error"]
    assert TOKEN not in row["last_error"] and TOKEN not in caplog.text


async def test_grupo_virou_supergrupo(processor, pool, notifier, fake):
    await setup(pool, processor)
    await pool.execute("UPDATE notification_channels SET target = '-4242'")
    await processor.handle(rec("event", kind="olt_unreachable", source="poll"))
    fake.fail = {"error_code": 400, "description": "Bad Request: group chat was upgraded to a supergroup chat",
                 "parameters": {"migrate_to_chat_id": GROUP}}
    await notifier.run_once()
    assert await pool.fetchval("SELECT status FROM notifications") == "sent"
    assert await pool.fetchval("SELECT target FROM notification_channels") == str(GROUP)
    assert fake.sent()[-1]["chat_id"] == GROUP


async def test_codigo_vencido_nao_vincula(processor, pool, notifier, fake):
    _, _, ana = await setup(pool, processor)
    await pool.execute("UPDATE users SET telegram_link_expires = now() - interval '1 minute'")
    fake.push(message={"message_id": 2, "text": "/start uCODIGOANA123", "chat": {"id": ANA_TG, "type": "private"},
                       "from": {"id": ANA_TG, "first_name": "Ana"}})
    await notifier.run_once()
    assert await pool.fetchval("SELECT telegram_user_id FROM users WHERE id = $1", ana) is None
    assert "vencido" in fake.sent()[-1]["text"]


def test_le_no_maximo_a_cada_intervalo():
    t = tg.Telegram(None, None, None)
    t._next_poll = time.monotonic() + 60
    import asyncio
    assert asyncio.run(t.poll()) == 0
