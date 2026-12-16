"""Mapa da rede por cidade: grafias da cidade, quem fica sem cidade, CTOs e OLTs de cada uma."""

from lumio_api import mapcity

from .conftest import needs_db
from .test_customers import decode_map, serials
from .test_dashboard import get, net  # noqa: F401


def test_chave_da_cidade():
    assert mapcity.city_key("Marília") == mapcity.city_key("MARILIA") == "marilia"
    assert mapcity.city_key("Pedrinhas Paulista/SP") == mapcity.city_key("pedrinhas paulista.") == "pedrinhas paulista"
    assert mapcity.city_key("Garça - SP") == "garca"
    assert mapcity.city_key("Roseta (Paraguaçu Paulista)") == "roseta"
    assert mapcity.city_key("  ") is None and mapcity.city_key(None) is None


def test_atribui_cidades(monkeypatch):
    monkeypatch.setattr(mapcity, "MIN_CUSTOMERS", 2)
    mar, gar = (-22.21, -49.94), (-22.21, -49.65)
    c = lambda city, at, cto=None, olt=None: {"city": city, "lat": at[0], "lon": at[1], "cto_id": cto, "olt_id": olt}
    customers = [c("Marília", mar, "t1", "o1"), c("Marília", mar, "t1", "o1"), c("MARILIA", mar, "t2"),
                 c("Garça", gar, "t2", "o1"), c("garça", gar), c(None, gar), c("s/n", mar), c("São Paulo", gar)]
    ctos = [{"id": "t1", "lat": 0, "lon": 0}, {"id": "t2", "lat": 0, "lon": 0}, {"id": "t3", "lat": gar[0], "lon": gar[1]}]
    olts = [{"id": "o1", "lat": None, "lon": None}, {"id": "o2", "lat": None, "lon": None}]
    a = mapcity.assign(customers, ctos, olts)
    assert [(x.key, x.name) for x in a.cities.values()] == [("marilia", "Marília"), ("garca", "Garça")]
    assert a.customers == ["marilia"] * 3 + ["garca"] * 3 + ["marilia", "garca"]   # sem cidade: a mais próxima
    assert a.ctos == ["marilia", "marilia", "garca"]                    # t2 empata (1 a 1): fica a primeira; t3 pela posição
    assert a.olts == {"o1": "marilia", "o2": None}
    # provedor sem cidades com clientes suficientes: o painel mostra o mapa inteiro
    assert mapcity.assign(customers[:1], ctos, olts).cities == {}


@needs_db
async def test_mapa_por_cidade(client, net, monkeypatch):
    monkeypatch.setattr(mapcity, "MIN_CUSTOMERS", 3)
    onus = await serials(client, net)
    rows = []
    for (pon, idx), o in sorted(onus.items()):
        city, lon = ("Marília", -49.94) if pon == "0/1/0" else ("GARÇA" if idx % 2 else "Garça", -49.65)
        rows.append(f"{o['serial']};C {pon} {idx};{'' if idx == 7 else city};-22.21;{lon}")
    resp = await client.post("/api/customers/import", headers=net["headers"],
                             json={"csv": "serial;nome;cidade;latitude;longitude\n" + "\n".join(rows)})
    assert resp.status_code == 200, resp.text
    await client.post("/api/ctos/import", headers=net["headers"],
                      json={"csv": "nome;latitude;longitude\nCTO-G;-22.2101;-49.6501\n"})
    await net["fiber_cut"]()                    # derruba a PON 0/1/1 (Garça)

    cities = await get(client, net, "/map/cities")
    assert cities["customers"] == 16
    gar, mar = cities["cities"]                   # mais clientes primeiro; no empate, pelo nome
    assert (mar["name"], mar["customers"], mar["offline"], mar["tickets"]) == ("Marília", 8, 0, 0)
    assert (gar["name"], gar["customers"], gar["offline"], gar["tickets"], gar["ctos"]) == ("Garça", 8, 8, 1, 1)
    assert gar["bounds"] == [[-22.21, -49.65], [-22.21, -49.65]]

    m = await get(client, net, "/map", city="garca")             # grafia e acento não importam
    names = {c["name"] for c in decode_map(m["customers"])}
    assert names == {f"C 0/1/1 {i}" for i in range(8)} and m["ctos"]["name"] == ["CTO-G"]
    assert [o["name"] for o in m["olts"]] == ["olt-2"]
    assert len(decode_map((await get(client, net, "/map"))["customers"])) == 16      # sem cidade: tudo
    assert decode_map((await get(client, net, "/map", city="Bauru"))["customers"]) == []

    [ticket] = {c["ticket_id"] for c in decode_map(m["customers"])}
    assert (await get(client, net, "/map/locate", ticket=ticket)) == {"city": "Garça"}
    cto = m["ctos"]["id"][0]
    assert (await get(client, net, "/map/locate", cto=cto)) == {"city": "Garça"}
    assert (await get(client, net, "/map/locate")) == {"city": None}


@needs_db
async def test_mapa_vencido_sai_na_hora_e_e_refeito_em_segundo_plano(app, client, net):
    import asyncio
    import dataclasses

    from lumio_api.routers import customers

    app.state.settings = dataclasses.replace(app.state.settings, map_cache_s=0.2)
    count = lambda m: len(m["customers"]["id"])
    assert count(await get(client, net, "/map")) == 0
    await client.post("/api/customers/import", headers=net["headers"],
                      json={"csv": "serial;nome;latitude;longitude\nHWTCNOVO0001;Novo;-22.2;-49.9\n"})
    await asyncio.sleep(0.3)                                    # venceu
    assert count(await get(client, net, "/map")) == 0           # quem pede não espera: recebe o anterior
    for _ in range(50):                                         # enquanto isso, um novo é montado
        if not customers._refreshing:
            break
        await asyncio.sleep(0.05)
    assert count(await get(client, net, "/map")) == 1
