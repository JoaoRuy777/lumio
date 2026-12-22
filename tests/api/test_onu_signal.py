"""Sinal ao vivo: painel -> API (pedido) -> coletor (GET de uma ONU na OLT) -> leitura na tela."""

from .conftest import needs_db, signup
from .test_customers import serials
from .test_dashboard import get, net  # noqa: F401
from .test_onu_reboot import SERVICE, runner

pytestmark = needs_db


async def ask(client, net, onu_id) -> dict:
    resp = await client.post(f"/api/onus/{onu_id}/signal", headers=net["headers"])
    assert resp.status_code == 202, resp.text
    return resp.json()


async def test_le_o_sinal_sem_reiniciar(app, client, net, lab, pool):
    onu = (await serials(client, net))[("0/1/0", 3)]
    asked = await ask(client, net, onu["id"])
    assert asked["status"] == "pending"
    assert (await ask(client, net, onu["id"]))["id"] == asked["id"]      # clique repetido: o mesmo pedido

    await pool.execute("UPDATE onus SET rx_dbm = -5 WHERE id = $1::uuid", onu["id"])
    r = runner(app, lab)
    assert await r.run_once() == 1
    done = await get(client, net, f"/onus/{onu['id']}/signal/{asked['id']}")
    assert done["status"] == "done" and done["result"]["online"] is True and done["result"]["serial"] == onu["serial"]
    rx = done["result"]["rx_dbm"]
    assert -30 < rx < -10
    assert abs(await pool.fetchval("SELECT rx_dbm FROM onus WHERE id = $1::uuid", onu["id"]) - rx) < 0.01

    assert lab.agents["olt-2"].reboots == []                             # ler nunca reinicia
    assert await get(client, net, f"/onus/{onu['id']}/commands") == []   # nem aparece como reinício
    await r.close()


async def test_posicao_com_outra_onu_e_acao_desconhecida(app, client, net, lab, pool):
    onu = (await serials(client, net))[("0/1/0", 3)]
    await pool.execute("UPDATE onus SET serial = 'HWTC00000000' WHERE id = $1::uuid", onu["id"])
    asked = await ask(client, net, onu["id"])
    r = runner(app, lab)
    await r.run_once()
    got = await get(client, net, f"/onus/{onu['id']}/signal/{asked['id']}")
    assert got["status"] == "failed" and "outra ONU" in got["error"] and got["result"] is None

    [cmd] = [{"action": "novidade", "vendor": "huawei", "host": "127.0.0.1", "snmp_port": 1, "community": "x",
              "pon": "0/1/0", "onu_index": 3}]
    ok, error, _ = await r.execute(cmd)
    assert not ok and "não conhece" in error and lab.agents["olt-2"].reboots == []
    await r.close()


async def test_isolamento_e_community_de_leitura(client, net):
    onu = next(iter((await serials(client, net)).values()))
    other = await signup(client, company="Provedor B", email="admin@b.com.br")
    assert (await client.post(f"/api/onus/{onu['id']}/signal", headers=other)).status_code == 404
    asked = await ask(client, net, onu["id"])
    assert (await client.get(f"/api/onus/{onu['id']}/signal/{asked['id']}", headers=other)).status_code == 404

    await client.patch(f"/api/olts/{net['olt_id']}", headers=net["headers"], json={"community_write": "escrita"})
    [cmd] = (await client.post("/api/internal/collector/commands/claim", headers=SERVICE)).json()
    assert cmd["action"] == "signal" and cmd["community"] == "public"
