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
    m = (await get(client, net, "/map"))["ctos"]            # em colunas
    assert set(m["name"]) == set(ctos)
    a2 = m["name"].index("CTO-A2")
    assert (m["used"][a2], m["ports"][a2], m["state"]["v"][m["state"]["i"][a2]], m["olt_name"]["v"][m["olt_name"]["i"][a2]]) \
        == (3, 4, "ok", "olt-2")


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

    # em páginas (a tela de CTOs): os totais são de todas, não só da página
    page = await get(client, net, "/ctos", limit=2, offset=1)
    assert [c["name"] for c in page["items"]] == ["CTO-A2", "CTO-B1"] and page["total"] == 4
    assert page["items"][1]["state"] == "down"
    assert page["totals"] == {"ctos": 4, "ports": 8 + 4 + 8 + 8, "used": 16, "full": 1, "down": 1}
    assert (await get(client, net, "/ctos", limit=50, q="a2"))["total"] == 1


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


def osm(road, lat, lon, number=None, suburb="Fragata", city="Marília", uf="SP"):
    address = {"road": road, "suburb": suburb, "city": city, "ISO3166-2-lvl4": f"BR-{uf}"}
    if number:
        address["house_number"] = number
    return {"display_name": f"{road}, {city}", "lat": str(lat), "lon": str(lon), "address": address}


async def test_busca_endereco(app, client, net):
    from lumio_api.routers import ctos as ctos_router
    ctos_router._cache.clear()
    await setup_ctos(client, net)
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "photon.komoot.io":                    # reserva: aqui não acha nada
            return httpx.Response(200, json={"features": []})
        p = dict(request.url.params)
        calls.append(p)
        assert p["countrycodes"] == "br" and "Lumio" in request.headers["user-agent"]
        if p["q"] == "Avenida Sampaio Vidal, 500":                    # "Av." por extenso
            assert p["bounded"] == "1" and len(p["viewbox"].split(",")) == 4   # primeiro perto da rede
            return httpx.Response(200, json=[osm("Avenida Sampaio Vidal", -22.21, -49.94),
                                             osm("Avenida Sampaio Vidal", -22.211, -49.941),    # outro trecho: repetido
                                             osm("Avenida Sampaio Vidal", -22.2105, -49.9405, number="500")])
        return httpx.Response(200, json=[])

    app.state.geo_transport = httpx.MockTransport(handler)
    found = await get(client, net, "/geocode", q="Av. Sampaio Vidal, nº 500")
    assert found == [
        {"label": "Avenida Sampaio Vidal, 500 · Fragata · Marília/SP", "lat": -22.2105, "lon": -49.9405, "precise": True},
        {"label": "Avenida Sampaio Vidal · Fragata · Marília/SP", "lat": -22.21, "lon": -49.94, "precise": False}]
    n = len(calls)
    await get(client, net, "/geocode", q="Av. Sampaio Vidal, nº 500")
    assert len(calls) == n                                            # repetido: vem do cache

    # nada perto da rede: tenta no Brasil todo, mas descarta o que fica longe (outro estado)
    calls.clear()
    assert await get(client, net, "/geocode", q="rua inexistente 1") == []
    assert [c.get("bounded") for c in calls] == ["1", None]

    def far(request: httpx.Request) -> httpx.Response:
        if request.url.host == "photon.komoot.io":
            return httpx.Response(200, json={"features": []})
        if request.url.params.get("bounded"):
            return httpx.Response(200, json=[])
        return httpx.Response(200, json=[osm("Rua Nove de Julho", -3.47, -39.56, city="Itapipoca", uf="CE"),
                                         osm("Rua Nove de Julho", -22.3, -49.7, city="Garça")])

    app.state.geo_transport = httpx.MockTransport(far)
    assert [g["label"] for g in await get(client, net, "/geocode", q="rua nove de julho")] == [
        "Rua Nove de Julho · Fragata · Garça/SP"]
    app.state.geo_transport = httpx.MockTransport(handler)

    # CEP: ViaCEP dá a rua e a cidade, o número digitado é mantido
    def cep_handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "viacep.com.br":
            assert request.url.path == "/ws/17500022/json/"
            return httpx.Response(200, json={"logradouro": "Rua Paraná", "localidade": "Marília", "uf": "SP"})
        assert request.url.params["q"] == "Rua Paraná, 120, Marília, SP"
        return httpx.Response(200, json=[osm("Rua Paraná", -22.2, -49.9)])

    app.state.geo_transport = httpx.MockTransport(cep_handler)
    [r] = await get(client, net, "/geocode", q="17500-022, 120")
    assert (r["label"], r["precise"]) == ("Rua Paraná · Fragata · Marília/SP", False)

    app.state.geo_transport = httpx.MockTransport(lambda r: httpx.Response(503))
    assert (await client.get("/api/geocode", headers=net["headers"], params={"q": "rua x"})).status_code == 503


def photon(name, lat, lon, city, street=None, number=None, osm_key="highway"):
    props = {"name": name, "osm_key": osm_key, "city": city, "state": "São Paulo", "district": "Centro"}
    if street:
        props |= {"street": street, "housenumber": number}
    return {"geometry": {"coordinates": [lon, lat]}, "properties": props}


async def test_busca_endereco_na_regiao_das_cidades(app, client, pool):
    """A região é o centro das cidades dos clientes (um cliente "no Japão" não a estica); o Photon
    acha o que o Nominatim não acha; resultados de outra cidade ou sem as palavras digitadas saem."""
    from lumio_api.routers import ctos as ctos_router
    ctos_router._cache.clear()
    h = await signup(client, company="Provedor Mapa")
    tid = await pool.fetchval("SELECT id FROM tenants WHERE name = 'Provedor Mapa'")
    pts = [("Marília", -22.216, -49.956)] * 25 + [("Garça", -22.212, -49.658)] * 25
    pts += [("Marília", 52.3, 138.6), ("Tóquio", 35.6, 139.7)]      # coordenadas erradas no cadastro
    for i, (city, lat, lon) in enumerate(pts):
        await pool.execute("INSERT INTO customers (tenant_id, onu_serial, name, city, lat, lon) "
                           "VALUES ($1, $2, 'x', $3, $4, $5)", tid, f"HWTC{i:08d}", city, lat, lon)
    nominatim, photons = [], []

    def handler(request: httpx.Request) -> httpx.Response:
        p = dict(request.url.params)
        if request.url.host == "photon.komoot.io":
            photons.append(p)
            w, s, e, n = map(float, p["bbox"].split(","))
            assert -50.1 < w < -49.9 and -49.6 < e < -49.5 and -22.4 < s < -22.2 and -22.2 < n < -22.0
            assert (p["lat"], p["lon"]) == ("-22.21200", "-49.65800")          # puxa para Garça, citada
            return httpx.Response(200, json={"features": [
                photon("Rua Barão do Rio Branco", -22.21, -49.66, "Garça"),
                photon("Câmara Municipal de Garça", -22.21, -49.66, "Garça", osm_key="amenity"),
                photon("Rua Barão do Rio Branco", -22.22, -49.95, "Marília")]})
        nominatim.append(p)
        w, n, e, s = map(float, p["viewbox"].split(","))
        assert -50.1 < w < -49.9 and -49.6 < e < -49.5 and -22.2 < n < -22.0 and -22.4 < s < -22.2
        if p.get("bounded"):                    # só acha a rua em Marília: Garça foi citada, então não serve
            return httpx.Response(200, json=[osm("Rua Barão do Rio Branco", -22.22, -49.95)])
        return httpx.Response(200, json=[osm("Rua Barão do Rio Branco", -21.67, -49.75, city="Lins")])

    app.state.geo_transport = httpx.MockTransport(handler)
    found = await client.get("/api/geocode", headers=h, params={"q": "R. Barão de Rio Branco 300 Garça"})
    assert found.status_code == 200, found.text
    assert [g["label"] for g in found.json()] == ["Rua Barão do Rio Branco · Centro · Garça/SP"]
    assert len(photons) == 1 and [c.get("bounded") for c in nominatim] == ["1"]   # o Photon achou: para aí

    # Nominatim fora (limite de uso): o Photon responde sozinho, e a resposta não fica no cache
    def limited(request: httpx.Request) -> httpx.Response:
        return handler(request) if request.url.host == "photon.komoot.io" else httpx.Response(429)

    app.state.geo_transport = httpx.MockTransport(limited)
    found = await client.get("/api/geocode", headers=h, params={"q": "rua barao rio branco garca"})
    assert [g["label"] for g in found.json()] == ["Rua Barão do Rio Branco · Centro · Garça/SP"]
    assert not any("barao rio branco" in k[2] for k in ctos_router._cache)


def test_endereco_por_extenso():
    from lumio_api.routers.ctos import normalize_address
    assert normalize_address("R. 9 de julho, nº 50") == "Rua Nove de Julho, 50"
    assert normalize_address("av 1º de maio 10") == "Avenida Primeiro de Maio 10"
    assert normalize_address("rua 25 de março") == "rua Vinte e Cinco de Março"
    assert normalize_address("rua 32 de julho") == "rua 32 de julho"           # não é data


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
