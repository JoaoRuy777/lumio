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
    await pool.execute("UPDATE onus SET rx_dbm = -24 WHERE serial = $1", serials[0])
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


async def test_calor_e_bairros_so_do_pedaco_filtrado(client, net, pool, monkeypatch):
    """Filtrando por bairro, o mapa de calor é só daquele bairro (antes vinha a cidade toda). Os
    bairros saem da relação do provedor (por OLT) e as grafias do cadastro caem no mesmo nome."""
    from lumio_api import mapcity

    from .test_attendance import second_user
    monkeypatch.setattr(mapcity, "MIN_CUSTOMERS", 3)
    await setup_ctos(client, net)
    # PON 0/1/1: B0-B3 no Palmital (perto da CTO-B1), B4-B7 no Cristo Rei (B7 sem coordenada: vai pela CTO)
    spell = ["Palmital", "PALMITAL", "Jd. Palmital", "Palmital", "Jardim Cristo Rei", "jardim cristo rey",
             "Jardim Cristo Rei", "Jd Cristo Rei"]
    for i, d in enumerate(spell):
        lat = -22.2300 if i < 4 else -22.2450
        await pool.execute("UPDATE customers SET district = $1, city = 'Marília', lat = $2, lon = -49.94 "
                           "WHERE name = $3", d, None if i == 7 else lat, f"Cliente B{i}")
    await pool.execute("UPDATE customers SET district = 'Centro', city = 'Marília', lat = -22.21, lon = -49.94 "
                       "WHERE name LIKE 'Cliente A%'")

    relation = "CENTRO 2     PALMITAL\n    JARDIM CRISTO REI\nCENTRO 1     CENTRO\n    FRAGATA\n"
    _, operator = await second_user(client, net)
    body = {"city": "Marília", "text": relation}
    assert (await client.put("/api/map/districts", headers=operator, json=body)).status_code == 403
    saved = await client.put("/api/map/districts", headers=net["headers"], json=body)
    assert saved.status_code == 200, saved.text
    assert (saved.json()["groups"], saved.json()["districts"]) == (2, 4)
    [listed] = await get(client, net, "/map/districts")
    assert listed["city"] == "Marília" and listed["text"].splitlines()[:2] == ["CENTRO 2\tPALMITAL", "\tJARDIM CRISTO REI"]

    m = await get(client, net, "/map", city="Marília")
    from .test_customers import decode_map
    names = {c["name"]: c["district"] for c in decode_map(m["customers"])}
    assert {names[f"Cliente B{i}"] for i in range(4)} == {"Palmital"}
    assert {names[f"Cliente B{i}"] for i in range(4, 7)} == {"Jardim Cristo Rei"}
    assert m["district_groups"] == {"Palmital": ["CENTRO 2"], "Jardim Cristo Rei": ["CENTRO 2"], "Centro": ["CENTRO 1"]}

    await net["fiber_cut"]()                        # as 8 ONUs da PON 0/1/1 caem
    whole = await get(client, net, "/map/heat", layer="outages")
    assert whole["total"] == 8
    pal = await get(client, net, "/map/heat", layer="outages", city="Marília", district="Palmital")
    assert pal["total"] == 4 and {p["lat"] for p in pal["points"]} == {-22.23}
    cristo = await get(client, net, "/map/heat", layer="outages", city="Marília", district="Jardim Cristo Rei")
    assert cristo["total"] == 4 and len(cristo["points"]) == 4        # B7, sem coordenada, pela CTO e pela grafia
    assert (await get(client, net, "/map/heat", layer="outages", city="Marília", district="Centro"))["total"] == 0
    occ = await get(client, net, "/map/heat", layer="occupancy", city="Marília", district="Centro")
    assert {h["label"] for h in occ["hotspots"]} == {"CTO CTO-A1", "CTO CTO-A2"}

    # apagar a relação: os bairros continuam com um nome só, sem os grupos
    gone = await client.put("/api/map/districts", headers=net["headers"], json={"city": "Marília", "text": ""})
    assert gone.status_code == 200 and await get(client, net, "/map/districts") == []
    assert (await get(client, net, "/map", city="Marília"))["district_groups"] == {}
