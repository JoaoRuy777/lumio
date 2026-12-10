"""WhatsApp aos clientes: contas, textos por tipo de manutenção, aviso antes e ao
finalizar (fila montada pelo notificador) e o envio pela API oficial da Meta (falsa)."""

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from lumio_worker import messages
from lumio_worker.notify import Notifier, SmtpConfig

from .conftest import needs_db, signup
from .test_customers import serials
from .test_dashboard import get, net  # noqa: F401
from .test_maintenance import pon_id

pytestmark = needs_db

TOKEN = "EAAG-token-de-teste-da-meta-1234567890"


def iso(minutes: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()


class FakeMeta:
    """API de mensagens da Meta: guarda o que recebeu; dá para forçar erros."""

    def __init__(self):
        self.sent: list[dict] = []
        self.error: tuple[int, int] | None = None     # (status HTTP, código da Meta)

    def handler(self, request: httpx.Request) -> httpx.Response:
        if self.error:
            status, code = self.error
            return httpx.Response(status, json={"error": {"code": code, "message": "erro"}})
        body = json.loads(request.content)
        self.sent.append({"path": request.url.path, "auth": request.headers["authorization"], **body})
        return httpx.Response(200, json={"messages": [{"id": f"wamid.{len(self.sent)}"}]})


def notifier(settings, pool, meta: FakeMeta) -> Notifier:
    return Notifier(pool, settings.secret_key, SmtpConfig(host=None), whatsapp_api_url="https://graph.test/v21.0",
                    http=httpx.AsyncClient(transport=httpx.MockTransport(meta.handler)))


async def account(client, h, **over):
    resp = await client.post("/api/whatsapp/accounts", headers=h, json={
        "name": "Atendimento", "display_phone": "(14) 3333-4444", "phone_number_id": "1234567890",
        "token": TOKEN, **over})
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_telefone_e_texto():
    n = messages.normalize_phone
    assert n("(14) 99999-0000") == "5514999990000"
    assert n("+55 14 9 9999-0000") == "5514999990000"
    assert n("014999990000 / 14 3333-4444") == "5514999990000"
    assert n("(14) 3333-4444") is None                     # fixo
    assert n("99999-0000") is None and n("") is None and n(None) is None
    ctx = messages.context(customer_name="maria souza", provider="RNET",
                           starts_at=datetime(2026, 12, 12, 5, 0, tzinfo=timezone.utc),
                           ends_at=datetime(2026, 12, 12, 8, 0, tzinfo=timezone.utc))
    text = messages.render("Olá, {nome}!\nDia {data}, das {inicio} às {fim}.   {outro}", ctx)
    assert text == "Olá, Maria! Dia 12/12, das 02:00 às 05:00. {outro}"   # um parágrafo, horário de Brasília
    assert messages.unknown_placeholders("{nome} {xpto}") == ["xpto"]
    assert set(messages.DEFAULTS) == {(k, m) for k in messages.KINDS for m in messages.MOMENTS}


async def test_contas_textos_permissao_e_isolamento(client, net):
    h = net["headers"]
    a = await account(client, h, test_phone="(14) 98888-7777")
    assert (a["is_default"], a["test_phone"], a["template_name"], a["template_lang"]) == (True, "5514988887777", "aviso_rede", "pt_BR")
    assert TOKEN not in json.dumps(a)
    bad = await client.post("/api/whatsapp/accounts", headers=h, json={
        "name": "X", "phone_number_id": "123456", "token": TOKEN, "test_phone": "(14) 3333-4444"})
    assert bad.status_code == 422 and "celular" in bad.text
    b = await account(client, h, name="Cobrança", phone_number_id="999999", is_default=True)
    listed = await get(client, net, "/whatsapp/accounts")
    assert [(x["name"], x["is_default"]) for x in listed] == [("Cobrança", True), ("Atendimento", False)]
    upd = (await client.patch(f"/api/whatsapp/accounts/{a['id']}", headers=h, json={"test_phone": "", "is_default": True})).json()
    assert (upd["test_phone"], upd["is_default"]) == (None, True)
    assert (await client.delete(f"/api/whatsapp/accounts/{b['id']}", headers=h)).status_code == 204

    # textos: padrão, editar, campo desconhecido, prévia e voltar ao padrão
    t = await get(client, net, "/message-templates")
    assert len(t["items"]) == 10 and "nome" in t["placeholders"] and all(i["is_default"] for i in t["items"])
    resp = await client.put("/api/message-templates/preventiva/before", headers=h, json={"body": "Oi {nome}, {xpto}"})
    assert resp.status_code == 422 and "{xpto}" in resp.text
    edited = (await client.put("/api/message-templates/preventiva/before", headers=h,
                               json={"body": "Oi {nome}! Manutenção dia {data} às {inicio}. {provedor}"})).json()
    assert edited["is_default"] is False
    prev = (await client.post("/api/message-templates/preview", headers=h, json={"body": edited["body"]})).json()
    assert prev["text"].startswith("Oi Maria! Manutenção dia ") and prev["errors"] == []
    reset = (await client.delete("/api/message-templates/preventiva/before", headers=h)).json()
    assert reset["is_default"] and reset["body"] == messages.DEFAULTS[("preventiva", "before")]

    # operador vê, mas não altera; outro provedor não vê
    await client.post("/api/users", headers=h, json={"name": "Op", "email": "op@a.com.br",
                                                     "password": "senha-forte-123", "role": "operator"})
    login = await client.post("/api/auth/login", json={"email": "op@a.com.br", "password": "senha-forte-123"})
    oh = {"Authorization": f"Bearer {login.json()['access_token']}"}
    assert (await client.get("/api/whatsapp/accounts", headers=oh)).status_code == 200
    assert (await client.put("/api/message-templates/preventiva/before", headers=oh,
                             json={"body": "Oi {nome}, tudo bem?"})).status_code == 403
    other = await signup(client, company="Provedor B", email="admin@b.com.br")
    assert (await client.get("/api/whatsapp/accounts", headers=other)).json() == []
    assert (await client.patch(f"/api/whatsapp/accounts/{a['id']}", headers=other, json={"name": "x"})).status_code == 404


async def test_manutencao_avisa_antes_e_ao_finalizar(client, net, pool, settings):
    h = net["headers"]
    onus = await serials(client, net)
    csv = ("serial;nome;telefone;bairro;nao_enviar_whatsapp\n"
           f"{onus[('0/1/0', 0)]['serial']};Maria Souza;(14) 99999-0000;Centro;\n"
           f"{onus[('0/1/0', 1)]['serial']};João Lima;(14) 3333-4444;Centro;\n"         # fixo
           f"{onus[('0/1/0', 2)]['serial']};Ana Reis;(14) 98888-1111;Fragata;sim\n"     # pediu para não receber
           f"{onus[('0/1/1', 0)]['serial']};Bruno Dias;(14) 97777-2222;Centro;\n")      # outra PON
    assert (await client.post("/api/customers/import", headers=h, json={"csv": csv})).json()["errors"] == []

    # sem conta de WhatsApp não dá para ligar o aviso
    pon = await pon_id(client, net, "0/1/0")
    body = {"olt_id": net["olt_id"], "pon_id": pon, "reason": "Troca do splitter", "kind": "corretiva",
            "starts_at": iso(-1), "ends_at": iso(120), "notify_customers": True}
    assert (await client.post("/api/maintenance", headers=h, json=body)).status_code == 422
    acc = await account(client, h)

    aud = await get(client, net, "/maintenance/audience", olt_id=net["olt_id"], pon_id=pon)
    assert aud == {"customers": 3, "with_phone": 1, "opted_out": 1, "without_phone": 1}
    bad = await client.post("/api/maintenance", headers=h, json={**body, "msg_after": "Pronto, {nomee}!"})
    assert bad.status_code == 422 and "nomee" in bad.text
    w = (await client.post("/api/maintenance", headers=h, json={**body, "msg_after": "Pronto, {nome}! Voltou."})).json()
    assert (w["kind"], w["notify_customers"], w["messages"]) == ("corretiva", True, {})

    meta = FakeMeta()
    n = notifier(settings, pool, meta)
    assert await n.whatsapp.queue_due() == 3
    assert await n.whatsapp.queue_due() == 0                                       # uma vez só
    await n.run_once()
    [sent] = meta.sent
    assert sent["path"] == "/v21.0/1234567890/messages" and sent["auth"] == f"Bearer {TOKEN}"
    assert (sent["to"], sent["template"]["name"], sent["template"]["language"]["code"]) == ("5514999990000", "aviso_rede", "pt_BR")
    text = sent["template"]["components"][0]["parameters"][0]["text"]
    assert text.startswith("Olá, Maria! A Admin fará uma manutenção corretiva") or "manutenção corretiva" in text
    msgs = await get(client, net, "/customer-messages", source_id=w["id"])
    assert msgs["counts"] == {"sent": 1, "skipped": 2}
    skipped = {m["customer_name"]: m["last_error"] for m in msgs["items"] if m["status"] == "skipped"}
    assert skipped == {"João Lima": "sem celular válido no cadastro", "Ana Reis": "o cliente pediu para não receber mensagens"}

    # encerrou: vai o "ao finalizar", com o texto editado na janela
    await client.post(f"/api/maintenance/{w['id']}/end", headers=h)
    await n.whatsapp.queue_due()
    await n.whatsapp.send_due()
    assert meta.sent[-1]["template"]["components"][0]["parameters"][0]["text"] == "Pronto, Maria! Voltou."
    [listed] = [x for x in await get(client, net, "/maintenance") if x["id"] == w["id"]]
    assert listed["messages"] == {"sent": 2, "skipped": 4} and listed["after_queued_at"]
    assert (await get(client, net, "/whatsapp/accounts"))[0]["sent_30d"] == 2
    assert acc["id"]


async def test_agendada_avisa_so_na_hora_e_cancelar_cancela_a_fila(client, net, pool, settings):
    h = net["headers"]
    onus = await serials(client, net)
    await client.post("/api/customers/import", headers=h, json={
        "csv": f"serial;nome;telefone\n{onus[('0/1/0', 0)]['serial']};Maria Souza;14999990000\n"})
    await account(client, h)
    meta = FakeMeta()
    n = notifier(settings, pool, meta)
    base = {"olt_id": net["olt_id"], "reason": "Firmware", "notify_customers": True, "notify_before_h": 2}
    far = (await client.post("/api/maintenance", headers=h, json={**base, "starts_at": iso(60 * 5), "ends_at": iso(60 * 6)})).json()
    near = (await client.post("/api/maintenance", headers=h, json={**base, "starts_at": iso(60), "ends_at": iso(90)})).json()
    assert await n.whatsapp.queue_due() == 1                                       # só a que começa em 1 h
    await pool.execute("UPDATE maintenance_windows SET notify_before_h = 6 WHERE id = $1", far["id"])
    assert await n.whatsapp.queue_due() == 1
    await client.post(f"/api/maintenance/{far['id']}/end", headers=h)               # cancelou antes de sair
    assert (await get(client, net, "/customer-messages", source_id=far["id"]))["counts"] == {"cancelled": 1}
    await n.whatsapp.send_due()
    assert len(meta.sent) == 1 and near["id"]


@pytest.mark.parametrize(("error", "status", "fragment"), [
    ((400, 132001), "failed", "não foi aprovado"),
    ((401, 190), "failed", "token"),
    ((429, 130429), "pending", "código 130429"),
])
async def test_erros_da_meta(client, net, pool, settings, error, status, fragment):
    h = net["headers"]
    acc = await account(client, h, test_phone="14988887777")
    meta = FakeMeta()
    meta.error = error
    n = notifier(settings, pool, meta)
    queued = (await client.post(f"/api/whatsapp/accounts/{acc['id']}/test", headers=h, json={})).json()
    assert queued["phone"] == "5514988887777"
    await n.whatsapp.send_due()
    [m] = (await get(client, net, "/customer-messages", moment="test"))["items"]
    assert m["status"] == status and fragment in m["last_error"]
    assert (await get(client, net, "/whatsapp/accounts"))[0]["failed_30d"] == (1 if status == "failed" else 0)


async def test_modo_teste_manda_tudo_para_o_numero_de_teste(client, net, pool, settings):
    h = net["headers"]
    onus = await serials(client, net)
    await client.post("/api/customers/import", headers=h, json={
        "csv": f"serial;nome;telefone\n{onus[('0/1/0', 0)]['serial']};Maria Souza;14999990000\n"})
    await account(client, h, test_phone="14988887777")
    await client.post("/api/maintenance", headers=h, json={
        "olt_id": net["olt_id"], "reason": "Emergência", "kind": "emergencial", "notify_customers": True,
        "starts_at": iso(-1), "ends_at": iso(60)})
    meta = FakeMeta()
    n = notifier(settings, pool, meta)
    await n.whatsapp.queue_due()
    await n.whatsapp.send_due()
    [sent] = meta.sent
    text = sent["template"]["components"][0]["parameters"][0]["text"]
    assert sent["to"] == "5514988887777"
    assert text.startswith("[TESTE · para Maria Souza (5514999990000)] Olá, Maria! Identificamos um problema")
