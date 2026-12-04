"""CTOs: importação, caminho de rede do cliente, ocupação, estado no rompimento e viabilidade."""

import httpx

from .conftest import needs_db, signup
from .test_customers import serials
from .test_dashboard import get, net  # noqa: F401

pytestmark = needs_db

# duas CTOs na PON 0/1/0 e uma na 0/1/1 (olt-2 do simulador: 2 PONs x 8 ONUs)
CTOS = ("nome;olt;pon;splitter;portas;latitude;longitude;endereco\n"
        "CTO-A1;olt-2;0/1/0;1:8;;-22.2100;-49.9400;Rua A, 1\n"
        "CTO-A2;olt-2;0/1/0;1:4;4;-22.2200;-49.9400;Rua A, 900\n"
        "CTO-B1;olt-2;0/1/1;1:8;8;-22.2300;-49.9400;Rua B, 1\n"
        "CTO-X;olt-que-nao-existe;0/1/0;;;-22.3;-49.9;\n"
        "sem-coordenada;olt-2;0/1/0;;;;;\n")


async def setup_ctos(client, net) -> dict:
    resp = await client.post("/api/ctos/import", headers=net["headers"], json={"csv": CTOS})
    assert resp.status_code == 200, resp.text
    r = resp.json()
    assert (r["created"], r["updated"], r["unmatched_olts"]) == (4, 0, 1)
    assert [e["line"] for e in r["errors"]] == [6]
    onus = await serials(client, net)
    lines = []
    for idx in range(8):
        cto, port = ("CTO-A1", idx + 1) if idx < 5 else ("CTO-A2", idx - 4)      # A1: 5 de 8; A2: 3 de 4
        lines.append(f"{onus[('0/1/0', idx)]['serial']};Cliente A{idx};{cto};{port}")
    lines += [f"{onus[('0/1/1', idx)]['serial']};Cliente B{idx};CTO-B1;{idx + 1}" for idx in range(8)]   # B1 cheia
    resp = await client.post("/api/customers/import", headers=net["headers"],
                             json={"csv": "serial;nome;cto;porta\n" + "\n".join(lines)})
    assert resp.status_code == 200 and resp.json()["errors"] == [], resp.text
    return {c["name"]: c for c in await get(client, net, "/ctos")}


async def test_importa_ctos_e_mostra_ocupacao_e_caminho(client, net):
    ctos = await setup_ctos(client, net)
    a1, a2, b1 = ctos["CTO-A1"], ctos["CTO-A2"], ctos["CTO-B1"]
    assert (a1["ports"], a1["used"], a1["free"], a1["state"]) == (8, 5, 3, "ok")
    assert (a2["ports"], a2["used"], a2["free"]) == (4, 3, 1)
    assert (b1["used"], b1["free"], b1["pon"], b1["olt_name"]) == (8, 0, "0/1/1", "olt-2")
    assert b1["pon_id"] is not None and ctos["CTO-X"]["olt_id"] is None and ctos["CTO-X"]["state"] == "empty"

    detail = await get(client, net, f"/ctos/{a1['id']}")
    assert [p["port"] for p in detail["port_map"]] == list(range(1, 9))
    assert [p["customer_name"] for p in detail["port_map"][:6]] == [f"Cliente A{i}" for i in range(5)] + [None]
    # clientes da CTO com sinal e estado da ONU, por porta
    assert [(x["port"], x["name"]) for x in detail["clients"]] == [(i + 1, f"Cliente A{i}") for i in range(5)]
    first = detail["clients"][0]
    assert first["onu_id"] and first["state"] in ("online", "trend", "low", "offline", "unknown")
    assert {"rx_dbm", "tx_dbm", "last_seen_at", "last_change_at", "last_cause"} <= set(first)
    assert first["drops_7d"] == 0

    # caminho do cliente: OLT -> PON -> CTO (porta) -> ONU
    [c] = (await get(client, net, "/customers", q="Cliente A6"))["items"]
    assert (c["olt_name"], c["pon"], c["cto_name"], c["cto_port"]) == ("olt-2", "0/1/0", "CTO-A2", 2)
    onu = (await client.get(f"/api/onus/{c['onu_id']}/customer", headers=net["headers"])).json()
    assert onu["cto_name"] == "CTO-A2"
    assert {x["name"] for x in (await get(client, net, "/map"))["ctos"]} == set(ctos)


async def test_portas_conferidas_na_importacao(client, net):
    await setup_ctos(client, net)
    onus = await serials(client, net)
    a0, a1, b0 = onus[("0/1/0", 0)]["serial"], onus[("0/1/0", 1)]["serial"], onus[("0/1/1", 0)]["serial"]
    csv = ("serial;nome;cto;porta\n"
           f"{a0};Cliente A0;CTO-A2;9\n"           # a A2 tem 4 portas
           f"{a1};Cliente A1;CTO-NOVA;1\n"         # CTO não cadastrada
           f"{b0};Cliente B0;CTO-A2;1\n")          # porta 1 da A2 já é do Cliente A5
    r = (await client.post("/api/customers/import", headers=net["headers"], json={"csv": csv})).json()
    assert [(e["line"], e["error"].split(" ")[0]) for e in r["errors"]] == [(2, "a"), (3, "CTO"), (4, "porta")]

    # trocar dois clientes de porta no mesmo arquivo funciona
    a5, a6 = onus[("0/1/0", 5)]["serial"], onus[("0/1/0", 6)]["serial"]
    r = (await client.post("/api/customers/import", headers=net["headers"],
                           json={"csv": f"serial;nome;cto;porta\n{a5};Cliente A5;CTO-A2;2\n{a6};Cliente A6;CTO-A2;1\n"})).json()
    assert r["errors"] == [] and r["updated"] == 2

    # CSV sem a coluna de CTO não mexe na CTO de quem já existe
    await client.post("/api/customers/import", headers=net["headers"], json={"csv": f"serial;nome\n{a6};Cliente A6 Lima\n"})
    [c] = (await get(client, net, "/customers", q="A6 Lima"))["items"]
    assert (c["cto_name"], c["cto_port"]) == ("CTO-A2", 1)


async def test_rompimento_derruba_a_cto_da_pon(client, net):
    await setup_ctos(client, net)
    await net["fiber_cut"]()
    [cut] = (await get(client, net, "/alarms"))["items"]
    ctos = {c["name"]: c for c in await get(client, net, "/ctos")}
    assert (ctos["CTO-B1"]["state"], ctos["CTO-B1"]["offline"], ctos["CTO-B1"]["ticket_id"]) == ("down", 8, cut["id"])
    assert ctos["CTO-A1"]["state"] == "ok" and ctos["CTO-A1"]["ticket_id"] is None


async def test_viabilidade(client, net):
    await setup_ctos(client, net)
    # ao lado da A1 (3 portas livres)
    v = await get(client, net, "/viability", lat=-22.2101, lon=-49.9401)
    assert v["viable"] and v["best"]["name"] == "CTO-A1" and v["best"]["distance_m"] < 20
    # ao lado da B1 (cheia): a mais próxima com porta livre está longe demais
    v = await get(client, net, "/viability", lat=-22.2300, lon=-49.9400)
    assert not v["viable"] and v["best"] is None
    assert v["nearby"][0]["name"] == "CTO-B1" and v["nearby"][0]["free"] == 0
    # com alcance maior, a A2 (1,1 km) entra
    v = await get(client, net, "/viability", lat=-22.2300, lon=-49.9400, radius_m=2000)
    assert v["viable"] and v["best"]["name"] == "CTO-A2"
    # longe de tudo
    v = await get(client, net, "/viability", lat=-22.5, lon=-49.5)
    assert (v["viable"], v["nearby"]) == (False, [])


async def test_busca_endereco(app, client, net):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["countrycodes"] == "br" and "Lumio" in request.headers["user-agent"]
        return httpx.Response(200, json=[{"display_name": "Rua Paraná, Marília", "lat": "-22.21", "lon": "-49.94"}])

    app.state.geo_transport = httpx.MockTransport(handler)
    assert await get(client, net, "/geocode", q="rua paraná marília") == [
        {"label": "Rua Paraná, Marília", "lat": -22.21, "lon": -49.94}]
    app.state.geo_transport = httpx.MockTransport(lambda r: httpx.Response(503))
    assert (await client.get("/api/geocode", headers=net["headers"], params={"q": "rua x"})).status_code == 503


async def test_outro_provedor_nao_ve_ctos_e_operador_nao_importa(client, net):
    ctos = await setup_ctos(client, net)
    other = await signup(client, company="Provedor B", email="admin@b.com.br")
    assert (await client.get("/api/ctos", headers=other)).json() == []
    assert (await client.get(f"/api/ctos/{ctos['CTO-A1']['id']}", headers=other)).status_code == 404
    assert (await client.delete(f"/api/ctos/{ctos['CTO-A1']['id']}", headers=other)).status_code == 404

    # remover a CTO solta os clientes dela
    assert (await client.delete(f"/api/ctos/{ctos['CTO-A2']['id']}", headers=net["headers"])).status_code == 204
    [c] = (await get(client, net, "/customers", q="Cliente A6"))["items"]
    assert (c["cto_id"], c["cto_port"], c["cto_name"]) == (None, None, None)
