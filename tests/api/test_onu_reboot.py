"""Reiniciar ONU: painel -> API (pedido) -> coletor (SNMP SET na OLT) -> simulador
(a ONU cai e volta) -> worker (a queda não vira chamado nem aviso)."""

import httpx

from lumio_collector.commands import CommandRunner

from .conftest import SERVICE_TOKEN, needs_db, signup
from .test_customers import serials
from .test_dashboard import get, net, wait  # noqa: F401

pytestmark = needs_db

SERVICE = {"X-Service-Token": SERVICE_TOKEN}


def runner(app, lab, **kw) -> CommandRunner:
    http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://lumio.test")
    return CommandRunner("http://lumio.test", SERVICE_TOKEN, lab.client, http=http, timeout=0.3, **kw)


async def test_reinicia_a_onu_pela_olt_sem_abrir_chamado(app, client, net, lab, pool):
    await client.post("/api/channels", headers=net["headers"],
                      json={"name": "NOC", "type": "email", "target": "noc@a.com.br", "min_severity": "warning"})
    onu = (await serials(client, net))[("0/1/0", 3)]
    resp = await client.post(f"/api/onus/{onu['id']}/reboot", headers=net["headers"], json={"reason": "cliente sem navegação"})
    assert resp.status_code == 202, resp.text
    cmd = resp.json()
    assert (cmd["status"], cmd["reason"], cmd["requested_by_name"]) == ("pending", "cliente sem navegação", "Admin")

    # pedir de novo enquanto está em andamento: recusa
    again = await client.post(f"/api/onus/{onu['id']}/reboot", headers=net["headers"], json={})
    assert again.status_code == 409

    r = runner(app, lab)
    assert await r.run_once() == 1
    assert lab.agents["olt-2"].reboots == [("0/1/0", 3)]
    [done] = await get(client, net, f"/onus/{onu['id']}/commands")
    assert (done["status"], done["error"]) == ("done", None) and done["sent_at"] and done["finished_at"]

    # o simulador derruba a ONU (trap) e o worker liga a queda ao reinício: sem chamado nem aviso
    await wait(lambda: pool.fetchval("SELECT count(*) FROM alarms WHERE kind = 'onu_offline'"), 1)
    alarm = await pool.fetchrow("SELECT id, command_id FROM alarms WHERE kind = 'onu_offline'")
    assert str(alarm["command_id"]) == cmd["id"]
    assert await pool.fetchval("SELECT count(*) FROM notifications WHERE alarm_id = $1", alarm["id"]) == 0
    [listed] = (await get(client, net, "/alarms", onu_id=onu["id"]))["items"]
    assert listed["command_id"] == cmd["id"]

    # e volta sozinha
    await wait(lambda: pool.fetchval("SELECT count(*) FROM alarms WHERE kind = 'onu_offline' AND status = 'cleared'"), 1)
    assert await r.run_once() == 0
    await r.close()

    log = (await get(client, net, "/audit-log", category="onu"))["items"]
    assert [x["action"] for x in log] == ["onu.reboot"]


async def test_olt_recusa_e_coletor_ausente(app, client, net, lab, pool):
    onus = await serials(client, net)
    a, b = onus[("0/1/0", 1)], onus[("0/1/1", 2)]

    # community de escrita errada: a OLT ignora o pedido (sem resposta) e o comando falha
    resp = await client.patch(f"/api/olts/{net['olt_id']}", headers=net["headers"], json={"community_write": "errada"})
    assert resp.status_code == 200 and resp.json()["olt"]["has_community_write"] is True
    await client.post(f"/api/onus/{a['id']}/reboot", headers=net["headers"], json={})
    r = runner(app, lab)
    await r.run_once()
    [failed] = await get(client, net, f"/onus/{a['id']}/commands")
    assert failed["status"] == "failed" and "não respondeu" in failed["error"]
    assert lab.agents["olt-2"].reboots == []
    # falhou: pode pedir de novo
    assert (await client.post(f"/api/onus/{a['id']}/reboot", headers=net["headers"], json={})).status_code == 202

    # sem a community de escrita volta a usar a de leitura
    resp = await client.patch(f"/api/olts/{net['olt_id']}", headers=net["headers"], json={"community_write": ""})
    assert resp.json()["olt"]["has_community_write"] is False

    # pedido que ninguém pegou em 2 min: dá como perdido
    await client.post(f"/api/onus/{b['id']}/reboot", headers=net["headers"], json={})
    await pool.execute("UPDATE onu_commands SET created_at = now() - interval '3 minutes' WHERE status = 'pending'")
    assert (await client.post("/api/internal/collector/commands/claim", headers=SERVICE)).json() == []
    [lost] = await get(client, net, f"/onus/{b['id']}/commands")
    assert lost["status"] == "failed" and "coletor não respondeu" in lost["error"]
    await r.close()


async def test_seguranca(app, client, net):
    onu = next(iter((await serials(client, net)).values()))
    other = await signup(client, company="Provedor B", email="admin@b.com.br")
    assert (await client.post(f"/api/onus/{onu['id']}/reboot", headers=other, json={})).status_code == 404
    assert (await client.get(f"/api/onus/{onu['id']}/commands", headers=other)).json() == []
    # rotas do coletor só com o token de serviço
    assert (await client.post("/api/internal/collector/commands/claim", headers=net["headers"])).status_code == 401
    assert (await client.post("/api/internal/collector/commands/claim")).status_code == 401

    await client.post(f"/api/onus/{onu['id']}/reboot", headers=net["headers"], json={})
    [cmd] = (await client.post("/api/internal/collector/commands/claim", headers=SERVICE)).json()
    assert cmd["community"] == "public" and cmd["pon"] and cmd["host"] == "127.0.0.1"
    ok = await client.post(f"/api/internal/collector/commands/{cmd['id']}/result", headers=SERVICE, json={"ok": True})
    assert ok.status_code == 204
    # resultado repetido (ou de comando que não existe) é recusado
    again = await client.post(f"/api/internal/collector/commands/{cmd['id']}/result", headers=SERVICE, json={"ok": False})
    assert again.status_code == 404
