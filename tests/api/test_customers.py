"""Clientes (CSV), mapa da rede e ONUs com sinal piorando."""

from datetime import datetime, timedelta, timezone

from .conftest import needs_db, signup
from .test_dashboard import get, net  # noqa: F401

pytestmark = needs_db


def decode_map(cols: dict) -> list[dict]:
    """Colunas do /map -> um dicionário por cliente (o mesmo que o painel faz em api.ts)."""
    out = []
    for n in range(len(cols["id"])):
        out.append({k: (v[n] if isinstance(v, list) else v["v"][v["i"][n]]) for k, v in cols.items()})
    return out


async def serials(client, net):
    onus = (await get(client, net, "/onus", limit=200))["items"]
    return {(o["pon"], o["onu_index"]): o for o in onus}


async def test_importa_csv_com_ponto_e_virgula_e_atualiza(client, net):
    onus = await serials(client, net)
    a, b = onus[("0/1/0", 0)], onus[("0/1/1", 3)]
    csv = ("﻿Serial;Nome;Telefone;Endereço;Bairro;Cidade;Plano;Latitude;Longitude\n"
           f"{a['serial'].lower()};Maria Souza;(14) 99999-0000;Rua A, 10;Centro;Marília;500 Mega;-22,2140;-49,9460\n"
           f"{b['serial']};João Lima;;Rua B, 20;Fragata;Marília;;-22.215;-49.947\n"
           ";Sem serial;;;;;;;\n"
           "HWTCNAOEXISTE;Fantasma;;;;;;-22.2;-49.9\n"
           "HWTCX;Coordenada ruim;;;;;;-122;0\n")
    resp = await client.post("/api/customers/import", headers=net["headers"], json={"csv": csv})
    assert resp.status_code == 200, resp.text
    r = resp.json()
    assert (r["created"], r["updated"], r["unmatched"]) == (3, 0, 1)
    assert [e["line"] for e in r["errors"]] == [4, 6]

    again = await client.post("/api/customers/import", headers=net["headers"],
                              json={"csv": f"serial,nome\n{a['serial']},Maria Souza Lima\n"})
    assert (again.json()["created"], again.json()["updated"]) == (0, 1)

    page = await get(client, net, "/customers", q="maria")
    [maria] = page["items"]
    assert (maria["name"], maria["onu_id"], maria["pon"], maria["state"]) == ("Maria Souza Lima", a["id"], "0/1/0", "online")
    assert (await get(client, net, "/customers", state="unknown"))["total"] == 1     # o fantasma
    customer = (await client.get(f"/api/onus/{a['id']}/customer", headers=net["headers"])).json()
    assert customer["name"] == "Maria Souza Lima"


async def test_csv_sem_colunas_obrigatorias(client, net):
    resp = await client.post("/api/customers/import", headers=net["headers"], json={"csv": "nome;telefone\nX;1\n"})
    assert resp.status_code == 422 and "coluna serial" in resp.json()["detail"]


async def test_rompimento_mostra_clientes_e_mapa(client, net, pool):
    onus = await serials(client, net)
    lines = [f"{o['serial']};Cliente {pon} {idx};-22.21{idx};-49.94{idx}" for (pon, idx), o in onus.items()]
    await client.post("/api/customers/import", headers=net["headers"],
                      json={"csv": "serial;nome;latitude;longitude\n" + "\n".join(lines)})
    await net["fiber_cut"]()
    [cut] = (await get(client, net, "/alarms"))["items"]
    assert cut["affected_customers"] == 8
    assert (await get(client, net, "/overview"))["customers_offline"] == 8
    # registro antigo offline e o mesmo serial online em outro lugar: o cliente tem serviço
    moved = await pool.fetchval("INSERT INTO onus (tenant_id, olt_id, pon_id, onu_index, serial, online) "
                                "SELECT tenant_id, olt_id, pon_id, 99, serial, true FROM onus WHERE online IS FALSE "
                                "LIMIT 1 RETURNING id")
    assert (await get(client, net, "/overview"))["customers_offline"] == 7
    # a lista bate com o número da tela inicial, sem repetir o cliente; a ONU antiga ainda acha o dono
    assert (await get(client, net, "/customers", state="offline"))["total"] == 7
    assert (await get(client, net, "/customers"))["total"] == len(onus)
    old = await pool.fetchval("SELECT id FROM onus WHERE serial = (SELECT serial FROM onus WHERE id = $1) AND id <> $1", moved)
    owner = (await client.get(f"/api/onus/{old}/customer", headers=net["headers"])).json()
    assert owner["onu_id"] == str(moved) and owner["state"] == "online"
    await pool.execute("DELETE FROM onus WHERE id = $1", moved)
    [child] = (await get(client, net, "/alarms", parent_id=cut["id"], limit=1))["items"]
    assert child["customer_name"].startswith("Cliente 0/1/1")

    m = await get(client, net, "/map")
    m["customers"] = decode_map(m["customers"])
    [olt] = m["olts"]
    assert olt["located"] is False and olt["lat"] is not None          # centro dos clientes
    states = {c["pon"]: set() for c in m["customers"]}
    for c in m["customers"]:
        states[c["pon"]].add(c["state"])
    assert states == {"0/1/0": {"online"}, "0/1/1": {"offline"}}
    assert {c["ticket_id"] for c in m["customers"] if c["pon"] == "0/1/1"} == {cut["id"]}

    # localização da OLT pelo cadastro
    await client.patch(f"/api/olts/{net['olt_id']}", headers=net["headers"], json={"lat": -22.2, "lon": -49.9})
    [olt] = (await get(client, net, "/map"))["olts"]
    assert (olt["lat"], olt["lon"], olt["located"]) == (-22.2, -49.9, True)


async def test_outro_provedor_nao_ve_clientes(client, net):
    onus = await serials(client, net)
    a = next(iter(onus.values()))
    await client.post("/api/customers/import", headers=net["headers"], json={"csv": f"serial;nome\n{a['serial']};Maria\n"})
    other = await signup(client, company="Provedor B", email="admin@b.com.br")
    assert (await client.get("/api/customers", headers=other)).json()["total"] == 0
    assert decode_map((await client.get("/api/map", headers=other)).json()["customers"]) == []


async def test_sinal_piorando(client, net, pool):
    onus = await serials(client, net)
    falling, steady = onus[("0/1/0", 1)], onus[("0/1/0", 2)]
    now = datetime.now(timezone.utc)
    tenant = await pool.fetchval("SELECT tenant_id FROM onus WHERE id = $1", falling["id"])
    await pool.execute("DELETE FROM optical_readings")
    for k in range(12):                         # 1 h de leituras, a cada 5 min
        ts = now - timedelta(minutes=5 * (11 - k))
        await pool.execute("INSERT INTO optical_readings (ts, tenant_id, onu_id, rx_dbm) VALUES ($1, $2, $3, $4)",
                           ts, tenant, falling["id"], -20.0 - 0.05 * k)        # -0,6 dB/h = -14,4 dB/dia
        await pool.execute("INSERT INTO optical_readings (ts, tenant_id, onu_id, rx_dbm) VALUES ($1, $2, $3, $4)",
                           ts, tenant, steady["id"], -20.0 + (0.01 if k % 2 else -0.01))
    await pool.execute("UPDATE onus SET rx_dbm = -20.55 WHERE id = $1", falling["id"])
    await pool.execute("UPDATE onus SET rx_dbm = -20.0 WHERE id = $1", steady["id"])

    [risk] = await get(client, net, "/onus-at-risk")
    assert risk["onu_id"] == falling["id"]
    assert risk["slope_db_day"] == -14.4 and "customer_name" in risk
    assert 0.3 < risk["days_to_limit"] < 0.32               # (-20,55 + 25) / 14,4 ≈ 0,31 dia
    assert (await get(client, net, "/overview"))["rx_trend"] == 1


async def test_mapa_em_colunas_ficha_e_cache(app, client, net):
    import dataclasses

    onus = await serials(client, net)
    a, b = onus[("0/1/0", 0)], onus[("0/1/0", 1)]
    csv = ("serial;nome;telefone;bairro;latitude;longitude\n"
           f"{a['serial']};Maria;(14) 99999-0000;Centro;-22.21401234;-49.9460\n"
           f"{b['serial']};João;;Centro;-22.215;-49.947\n"
           "HWTCSEMCOORD;Sem coordenada;;;;\n")
    await client.post("/api/customers/import", headers=net["headers"], json={"csv": csv})
    cols = (await get(client, net, "/map"))["customers"]
    assert set(cols) == {"id", "name", "phone", "lat", "lon", "state", "olt_id", "olt_name", "pon", "district",
                         "ticket_id", "cto_id", "cto_name"}
    assert cols["district"] == {"v": ["Centro"], "i": [0, 0]}                # repetido vai uma vez só
    assert cols["olt_name"]["v"] == ["olt-2"] and cols["ticket_id"]["v"] == [None]
    maria = next(c for c in decode_map(cols) if c["name"] == "Maria")
    assert (maria["lat"], maria["phone"], maria["state"], maria["pon"]) == (-22.214012, "(14) 99999-0000", "online", "0/1/0")

    # ficha completa para o balão do mapa
    ficha = (await client.get(f"/api/customers/{maria['id']}", headers=net["headers"])).json()
    assert (ficha["serial"], ficha["onu_id"], ficha["olt_name"]) == (a["serial"], a["id"], "olt-2")
    other = await signup(client, company="Provedor B", email="admin@b.com.br")
    assert (await client.get(f"/api/customers/{maria['id']}", headers=other)).status_code == 404

    # com cache: várias telas abertas recebem a mesma resposta pronta; cada provedor a sua
    app.state.settings = dataclasses.replace(app.state.settings, map_cache_s=60)
    first = (await client.get("/api/map", headers=net["headers"])).json()
    await client.post("/api/customers/import", headers=net["headers"], json={"csv": "serial;nome;latitude;longitude\nHWTCNOVO0001;Novo;-22.2;-49.9\n"})
    assert (await client.get("/api/map", headers=net["headers"])).json() == first
    assert (await client.get("/api/map", headers=other)).json()["customers"]["id"] == []
