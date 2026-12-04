"""Saúde da PON de ponta a ponta: o simulador derruba e volta ONUs com a causa, a trap
leva a causa ao coletor, o worker abre "PON instável" e a API mostra a saúde da PON."""

from lumio_collector.vendors.huawei import HuaweiDriver

from .conftest import needs_db, signup
from .test_dashboard import get, net, wait  # noqa: F401

pytestmark = needs_db


async def flap(lab, onu, cause="losi", pon="0/1/0"):
    await lab.scenario("onu_down", olt="olt-2", pon=pon, onu=onu, cause=cause)
    await lab.scenario("onu_up", olt="olt-2", pon=pon, onu=onu)


async def test_pon_instavel_com_causa_ate_o_painel(client, net, lab, pool):
    for onu in (1, 2, 3, 2):
        await flap(lab, onu)
    await wait(lambda: pool.fetchval("SELECT count(*) FROM alarms WHERE kind = 'pon_unstable'"), 1)
    assert await pool.fetchval(
        "SELECT array_agg(DISTINCT details->>'cause') FROM alarms WHERE kind = 'onu_offline'") == ["losi"]

    pons = {p["name"]: p["id"] for p in await get(client, net, f"/olts/{net['olt_id']}/pons")}
    h = await get(client, net, f"/pons/{pons['0/1/0']}/health", hours=24)
    assert (h["verdict"], h["drops"], h["onus_with_drops"], h["fiber_cuts"]) == ("unstable", 4, 3, 0)
    assert h["ticket_id"] and "rogue" in h["diagnosis"]
    assert h["causes"] == [{"cause": "losi", "count": 4}]
    assert sum(b["drops"] for b in h["timeline"]) == 4 and len(h["timeline"]) in (24, 25)
    top = h["onus"][0]
    assert (top["onu_index"], top["drops"], top["last_cause"], top["online"]) == (2, 2, "losi", True)
    assert h["onus_total"] == 8 and h["rx_avg"] is not None

    # a outra PON está estável; no ranking só aparece a instável
    other = await get(client, net, f"/pons/{pons['0/1/1']}/health")
    assert (other["verdict"], other["drops"], other["onus"]) == ("stable", 0, [])
    ranking = await get(client, net, "/pon-health")
    assert [(r["pon"], r["verdict"], r["drops"], r["top_cause"]) for r in ranking] == [("0/1/0", "unstable", 4, "losi")]

    # rompimento manda a PON para o topo como "rompida"
    await net["fiber_cut"]()
    ranking = await get(client, net, "/pon-health")
    assert [(r["pon"], r["verdict"]) for r in ranking] == [("0/1/1", "down"), ("0/1/0", "unstable")]

    # outro provedor não vê nada
    b = await signup(client, company="Provedor B", email="admin@b.com.br")
    assert (await client.get(f"/api/pons/{pons['0/1/0']}/health", headers=b)).status_code == 404
    assert (await client.get("/api/pon-health", headers=b)).json() == []


async def test_coletor_le_a_causa_na_varredura(net, lab):
    await lab.scenario("onu_down", olt="olt-2", pon="0/1/1", onu=5, cause="dying_gasp")
    status = await HuaweiDriver().onu_status(lab.client, net["worker"].cfg.target)
    by = {(s.pon, s.onu): s for s in status}
    assert (by[("0/1/1", 5)].online, by[("0/1/1", 5)].cause) == (False, "dying_gasp")
    assert by[("0/1/1", 4)].cause is None                         # online: sem causa
    await lab.scenario("onu_up", olt="olt-2", pon="0/1/1", onu=5)
    status = await HuaweiDriver().onu_status(lab.client, net["worker"].cfg.target)
    assert all(s.cause is None for s in status)                    # ninguém offline: nem consulta a causa
