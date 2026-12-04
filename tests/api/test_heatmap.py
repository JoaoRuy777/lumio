"""Mapa de calor: quedas (sem contar reinício e manutenção), sinal fraco e ocupação das CTOs."""

from .conftest import needs_db, signup
from .test_ctos import setup_ctos
from .test_dashboard import get, net  # noqa: F401

pytestmark = needs_db


async def test_quedas_agrupadas_pela_cto(client, net, pool):
    await setup_ctos(client, net)
    await net["fiber_cut"]()                       # as 8 ONUs da PON 0/1/1 (CTO-B1) caem
    heat = await get(client, net, "/map/heat", layer="outages", days=7)
    assert heat["total"] == 8 and len(heat["points"]) == 8
    assert {p["weight"] for p in heat["points"]} == {1.0}
    [b1] = heat["hotspots"]
    assert b1["label"] == "CTO CTO-B1" and b1["value"] == 8 and b1["cto_id"]
    assert "8 quedas · 8 clientes" in b1["detail"]

    # queda causada por reinício pedido na Lumio ou durante manutenção não conta
    await pool.execute("UPDATE alarms SET command_id = NULL, maintenance_id = NULL")
    cmd = await pool.fetchval(
        "INSERT INTO onu_commands (tenant_id, onu_id, olt_id, action, status) "
        "SELECT tenant_id, onu_id, olt_id, 'reboot', 'done' FROM alarms WHERE kind = 'onu_offline' LIMIT 1 RETURNING id")
    await pool.execute("UPDATE alarms SET command_id = $1 WHERE id = (SELECT id FROM alarms WHERE kind = 'onu_offline' "
                       "ORDER BY id LIMIT 1)", cmd)
    assert (await get(client, net, "/map/heat", layer="outages"))["total"] == 7

    # fora do período, some
    await pool.execute("UPDATE alarms SET created_at = now() - interval '10 days'")
    assert (await get(client, net, "/map/heat", layer="outages", days=7))["points"] == []
    assert (await get(client, net, "/map/heat", layer="outages", days=30))["total"] == 7


async def test_sinal_fraco_e_ocupacao(client, net, pool):
    await setup_ctos(client, net)
    await pool.execute("UPDATE onus SET rx_dbm = -19")
    serials = [r["onu_serial"] for r in await pool.fetch(
        "SELECT c.onu_serial FROM customers c JOIN ctos t ON t.id = c.cto_id WHERE t.name = 'CTO-A2' ORDER BY c.cto_port")]
    await pool.execute("UPDATE onus SET rx_dbm = -25 WHERE serial = $1", serials[0])
    await pool.execute("UPDATE onus SET rx_dbm = -29 WHERE serial = $1", serials[1])
    # ONU fora do ar não entra (o último sinal dela é velho)
    await pool.execute("UPDATE onus SET rx_dbm = -30, online = false WHERE serial = $1", serials[2])
    heat = await get(client, net, "/map/heat", layer="signal")
    assert heat["total"] == 2 and sorted(p["weight"] for p in heat["points"]) == [0.5, 1.0]
    [a2] = heat["hotspots"]
    assert a2["label"] == "CTO CTO-A2" and "2 de 2 clientes" in a2["detail"]

    occ = await get(client, net, "/map/heat", layer="occupancy")
    assert occ["total"] == 1                                   # a B1 está cheia
    assert [h["label"] for h in occ["hotspots"][:2]] == ["CTO CTO-B1", "CTO CTO-A2"]
    assert occ["hotspots"][0]["value"] == 100 and occ["hotspots"][1]["value"] == 75


async def test_outro_provedor_nao_ve(client, net):
    await setup_ctos(client, net)
    await net["fiber_cut"]()
    other = await signup(client, company="Provedor B", email="admin@b.com.br")
    for layer in ("outages", "signal", "occupancy"):
        r = (await client.get("/api/map/heat", headers=other, params={"layer": layer})).json()
        assert (r["points"], r["hotspots"], r["total"]) == ([], [], 0)


async def test_linha_do_tempo(client, net, pool):
    await setup_ctos(client, net)
    await net["fiber_cut"]()
    tl = await get(client, net, "/map/timeline", hours=6)
    assert len(tl["outages"]) == 8 and not tl["truncated"]
    assert all(o["end"] is None and not o["planned"] for o in tl["outages"])
    assert tl["start"] < tl["outages"][0]["start"] <= tl["end"]

    # queda que já tinha acabado antes da janela não vem; a que acabou dentro vem com o fim
    await pool.execute("UPDATE alarms SET created_at = now() - interval '9 hours', cleared_at = now() - interval '8 hours' "
                       "WHERE id IN (SELECT id FROM alarms WHERE kind = 'onu_offline' ORDER BY id LIMIT 3)")
    await pool.execute("UPDATE alarms SET created_at = now() - interval '2 hours', cleared_at = now() - interval '1 hour' "
                       "WHERE id IN (SELECT id FROM alarms WHERE kind = 'onu_offline' AND cleared_at IS NULL ORDER BY id LIMIT 2)")
    tl = await get(client, net, "/map/timeline", hours=6)
    assert len(tl["outages"]) == 5 and sum(o["end"] is not None for o in tl["outages"]) == 2
    assert len((await get(client, net, "/map/timeline", hours=12))["outages"]) == 8

    other = await signup(client, company="Provedor B", email="admin@b.com.br")
    assert (await client.get("/api/map/timeline", headers=other)).json()["outages"] == []
    assert (await client.get("/api/map/timeline", headers=net["headers"], params={"hours": 500})).status_code == 422
