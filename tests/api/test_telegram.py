"""Canal do Telegram e vínculo do Telegram do usuário, pela API.

O Telegram é simulado (httpx.MockTransport em app.state.telegram_transport).
"""

import httpx
import pytest

from .conftest import needs_db, signup

pytestmark = needs_db

TOKEN = "123456789:AAH-token-de-teste_abcdefghijklmnopqrstu"
BOT = {"name": "NOC no Telegram", "type": "telegram", "bot_token": TOKEN, "min_severity": "major"}


@pytest.fixture
def telegram(app):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if TOKEN in str(request.url) and request.url.path.endswith("/getMe"):
            return httpx.Response(200, json={"ok": True, "result": {"id": 1, "is_bot": True, "username": "lumio_noc_bot"}})
        return httpx.Response(401, json={"ok": False, "error_code": 401, "description": "Unauthorized"})

    app.state.telegram_transport = httpx.MockTransport(handler)
    return calls


async def test_cria_canal_do_telegram(client, pool, telegram):
    h = await signup(client)
    resp = await client.post("/api/notification-channels", headers=h, json=BOT)
    assert resp.status_code == 201, resp.text
    ch = resp.json()["channel"]
    assert (ch["type"], ch["target"], ch["telegram_bot"]) == ("telegram", "", "lumio_noc_bot")
    assert ch["telegram_connect_code"].startswith("g") and len(ch["telegram_connect_code"]) >= 10
    assert telegram == [f"https://api.telegram.org/bot{TOKEN}/getMe"]

    stored = await pool.fetchrow("SELECT secret_enc FROM notification_channels")
    assert TOKEN not in stored["secret_enc"]                         # token cifrado
    assert TOKEN not in resp.text                                    # e nunca volta pela API
    audit = await pool.fetchval("SELECT details::text FROM audit_log WHERE action = 'channel.create'")
    assert TOKEN not in audit and "@lumio_noc_bot" in audit

    # trocar de grupo: desliga o atual e gera outro código
    await pool.execute("UPDATE notification_channels SET target = '-100123', telegram_chat_title = 'NOC', "
                       "telegram_connect_code = NULL")
    reset = (await client.patch(f"/api/notification-channels/{ch['id']}", headers=h, json={"reset_chat": True})).json()
    assert reset["target"] == "" and reset["telegram_chat_title"] is None
    assert reset["telegram_connect_code"] and reset["telegram_connect_code"] != ch["telegram_connect_code"]
    # o grupo não muda pela API (só pelo /start com o código, no Telegram)
    kept = (await client.patch(f"/api/notification-channels/{ch['id']}", headers=h, json={"target": "-999"})).json()
    assert kept["target"] == ""


async def test_operador_nao_ve_o_codigo_do_grupo(client, telegram):
    h = await signup(client)
    await client.post("/api/notification-channels", headers=h, json=BOT)
    await client.post("/api/users", headers=h, json={"name": "Op", "email": "op@a.com.br", "password": "senha-forte-123",
                                                     "role": "operator"})
    op = await client.post("/api/auth/login", json={"email": "op@a.com.br", "password": "senha-forte-123"})
    listed = (await client.get("/api/notification-channels",
                               headers={"Authorization": f"Bearer {op.json()['access_token']}"})).json()
    assert listed[0]["telegram_bot"] == "lumio_noc_bot" and listed[0]["telegram_connect_code"] is None


@pytest.mark.parametrize("token, status", [
    ("nao-e-token", 422),                                            # formato errado: nem chama o Telegram
    ("987654321:AAH-token-que-o-telegram-nao-conhece_xyz", 422),     # o Telegram recusa
])
async def test_token_invalido(client, telegram, token, status):
    h = await signup(client)
    resp = await client.post("/api/notification-channels", headers=h, json={**BOT, "bot_token": token})
    assert resp.status_code == status
    assert token not in resp.text


async def test_mesmo_bot_em_dois_canais(client, telegram):
    h = await signup(client)
    assert (await client.post("/api/notification-channels", headers=h, json=BOT)).status_code == 201
    again = await client.post("/api/notification-channels", headers=h, json={**BOT, "name": "Outro"})
    assert again.status_code == 409 and "um bot para cada canal" in again.json()["detail"]


async def test_vincular_o_telegram_do_usuario(client, pool, telegram):
    h = await signup(client)
    sem_bot = await client.post("/api/auth/telegram-link", headers=h)
    assert sem_bot.status_code == 409 and "Notificações" in sem_bot.json()["detail"]

    await client.post("/api/notification-channels", headers=h, json=BOT)
    me = (await client.get("/api/auth/me", headers=h)).json()
    assert (me["telegram_bot"], me["telegram_name"]) == ("lumio_noc_bot", None)

    link = (await client.post("/api/auth/telegram-link", headers=h)).json()
    assert link["code"].startswith("u") and link["bot"] == "lumio_noc_bot"
    assert link["url"] == f"https://t.me/lumio_noc_bot?start={link['code']}"
    assert await pool.fetchval("SELECT telegram_link_code FROM users") == link["code"]

    # (o notificador vincula quando o bot recebe o código; aqui simula o resultado)
    await pool.execute("UPDATE users SET telegram_user_id = 42, telegram_name = 'Admin (@admin)', "
                       "telegram_link_code = NULL")
    assert (await client.get("/api/auth/me", headers=h)).json()["telegram_name"] == "Admin (@admin)"
    assert (await client.delete("/api/auth/telegram-link", headers=h)).status_code == 204
    assert await pool.fetchval("SELECT telegram_user_id FROM users") is None
    assert await pool.fetchval("SELECT count(*) FROM audit_log WHERE action = 'user.telegram_unlink'") == 1
