"""Clientes do ERP: o admin configura o acesso à API de conexões (formato do connections_maps.php
da Way), o notificador lê a lista (ERP falso, httpx.MockTransport) e mantém os clientes em dia,
sem apagar o que foi completado por CSV. Também a importação CSV parcial."""

import httpx
import pytest

from lumio_worker.erp_sync import ErpSync, build_customers, normalize_serial, parse_coord

from .conftest import needs_db, signup
from .test_customers import serials
from .test_dashboard import get, net  # noqa: F401

URL = "https://erp.provedor.test/connections_maps.php"
CREDS = {"url": URL, "username": "lumio", "password": "senha-do-erp", "token": "token-do-erp"}


def conexao(serial, nome, contrato, status="Normal", modified="2026-12-01 10:00:00", **kw):
    base = {"id": contrato, "nome": nome, "contract_id": contrato, "username": f"pppoe{contrato}",
            "equipment_serial_number": serial, "street": "Rua das Palmeiras", "street_number": "120",
            "address_complement": None, "neighborhood": "Centro", "city": "Marília", "state": "SP",
            "lat": "-22.2140", "lng": "-49.9460", "v_status": status, "created": "2020-01-01 00:00:00",
            "modified": modified, "splitter_name": "C001"}
    return {**base, **kw}


class FakeErp:
    def __init__(self):
        self.conexoes: list[dict] = []
        self.status = 200
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.status != 200:
            return httpx.Response(self.status, json={"success": "Acesso negado"})
        return httpx.Response(200, json={"success": "Dados encontrados", "resultados": len(self.conexoes or []),
                                         "conexoes": self.conexoes})


@pytest.fixture
def erp():
    return FakeErp()


@pytest.fixture
def syncer(pool, settings, erp):
    http = httpx.AsyncClient(transport=httpx.MockTransport(erp.handler))
    return ErpSync(pool, settings.secret_key, allow_private=True, http=http)


# ------------------------------------------------------------------ regras puras

def test_normaliza_serial_como_o_coletor():
    assert normalize_serial("hwtc-1a2b3c4d") == "HWTC1A2B3C4D"
    assert normalize_serial("485754431A2B3C4D") == "HWTC1A2B3C4D"     # Huawei em hexadecimal
    assert normalize_serial("4857544C1A2B3C4D") == "HWTL1A2B3C4D"
    assert normalize_serial("0011223344556677") == "0011223344556677"  # hex que não é fabricante: fica
    assert normalize_serial(" FHTT 0a1b2c3d ") == "FHTT0A1B2C3D"
    assert normalize_serial("") is None and normalize_serial(None) is None and normalize_serial("abc") is None


def test_coordenadas():
    assert parse_coord("-22,2140", -90, 90) == -22.214
    assert parse_coord("-22.2140", -90, 90) == -22.214
    assert parse_coord("0", -90, 90) is None
    assert parse_coord("-122", -90, 90) is None
    assert parse_coord("abc", -90, 90) is None
    assert parse_coord(None, -90, 90) is None


def test_monta_clientes_sem_cancelados_e_sem_serial_repetido():
    b = build_customers([
        conexao("HWTC00000001", "Ana", 1),
        conexao("HWTC00000002", "Bruno", 2, status="Cancelado"),
        conexao(None, "Sem serial", 3),
        conexao("HWTC00000004", "Carla antiga", 4, status="Bloqueio Financeiro", modified="2026-12-10 00:00:00"),
        conexao("hwtc00000004", "Carla", 5, modified="2026-11-01 00:00:00"),        # Normal ganha de bloqueado
        conexao("HWTC00000006", "Davi velho", 6, modified="2026-01-01 00:00:00"),
        conexao("HWTC00000006", "Davi", 7, modified="2026-06-01 00:00:00"),         # o mais recente ganha
        conexao("HWTC00000008", "Eva", 8, lat="-22,3", lng=""),                     # coordenada incompleta
        conexao("HWTC00000009", "Fábio", 9, street=None),
    ])
    c = b.customers
    assert sorted(c) == ["HWTC00000001", "HWTC00000004", "HWTC00000006", "HWTC00000008", "HWTC00000009"]
    assert (b.fetched, b.cancelled, b.no_serial, b.duplicates, b.no_coords) == (9, 1, 1, 2, 1)
    assert c["HWTC00000004"]["name"] == "Carla" and c["HWTC00000004"]["code"] == "5"
    assert c["HWTC00000006"]["name"] == "Davi"
    assert c["HWTC00000001"]["address"] == "Rua das Palmeiras, 120"
    assert (c["HWTC00000008"]["lat"], c["HWTC00000008"]["lon"]) == (None, None)
    assert c["HWTC00000009"]["address"] is None
    # o que ficou de fora vira lista (para o relatório de cadastro)
    issues = sorted((i["kind"], i["code"], i["detail"]) for i in b.issues)
    assert issues == [
        ("duplicate_serial", "4", "o serial HWTC00000004 ficou com o contrato 5 (2 contratos com ele)"),
        ("duplicate_serial", "6", "o serial HWTC00000006 ficou com o contrato 7 (2 contratos com ele)"),
        ("no_serial", "3", "sem serial da ONU"),
    ]


# ------------------------------------------------------------------ painel + sincronização

@needs_db
async def test_configura_sincroniza_e_mantem_em_dia(client, net, pool, erp, syncer):
    h = net["headers"]
    onus = await serials(client, net)
    a, b = onus[("0/1/0", 0)], onus[("0/1/1", 3)]

    off = (await client.get("/api/erp-integration", headers=h)).json()
    assert (off["enabled"], off["customers"], off["stats"]) == (False, 0, None)
    assert (await client.post("/api/erp-integration/sync", headers=h)).status_code == 409
    resp = await client.put("/api/erp-integration", headers=h, json={"url": URL, "username": "lumio"})
    assert resp.status_code == 422                                  # sem senha e token

    resp = await client.put("/api/erp-integration", headers=h, json=CREDS)
    assert resp.status_code == 200, resp.text
    cfg = resp.json()
    assert (cfg["enabled"], cfg["has_password"], cfg["has_token"], cfg["requested"]) == (True, True, True, True)
    assert "senha-do-erp" not in resp.text and "token-do-erp" not in resp.text
    stored = await pool.fetchrow("SELECT erp_api_password_enc, erp_api_token_enc FROM tenants")
    assert "senha-do-erp" not in stored["erp_api_password_enc"] and "token-do-erp" not in stored["erp_api_token_enc"]

    erp.conexoes = [
        conexao(a["serial"], "Maria Souza", 101),
        conexao(a["serial"][:4].encode().hex().upper() + a["serial"][4:], "Maria (repetida)", 100,
                modified="2025-01-01 00:00:00"),
        conexao(b["serial"], "João Lima", 102, lat="-22,215", lng="-49,947"),
        conexao("HWTCAAAA0001", "Cliente sem ONU", 103),
        conexao("HWTCAAAA0002", "Cancelado", 104, status="Cancelado"),
    ]
    assert await syncer.run_once() == 1
    req = erp.requests[-1]
    assert (req.method, str(req.url)) == ("GET", URL)
    assert (req.headers["Usuario"], req.headers["Senha"], req.headers["Token"]) == ("lumio", "senha-do-erp", "token-do-erp")
    assert await syncer.run_once() == 0                             # só de novo depois de 1 hora

    cfg = (await client.get("/api/erp-integration", headers=h)).json()
    assert (cfg["sync_error"], cfg["requested"], cfg["customers"]) == (None, False, 3)
    s = cfg["stats"]
    assert (s["fetched"], s["customers"], s["created"], s["updated"], s["cancelled"], s["duplicates"], s["unmatched"]) \
        == (5, 3, 3, 0, 1, 1, 1)
    [maria] = (await get(client, net, "/customers", q="maria"))["items"]
    assert (maria["name"], maria["code"], maria["onu_id"], maria["state"]) == ("Maria Souza", "101", a["id"], "online")
    assert maria["address"] == "Rua das Palmeiras, 120" and maria["lat"] == -22.214
    [joao] = (await get(client, net, "/customers", q="joão"))["items"]
    assert (joao["lat"], joao["lon"]) == (-22.215, -49.947)
    joao_id = joao["id"]

    # telefone e plano completados por CSV parcial (só as colunas do arquivo mudam)
    csv = f"serial;telefone;plano\n{a['serial']};(14) 99999-0000;500 Mega\nHWTCNOVO0001;(14) 98888-0000;\n"
    r = (await client.post("/api/customers/import", headers=h, json={"csv": csv})).json()
    assert (r["created"], r["updated"]) == (0, 1)
    assert [e["line"] for e in r["errors"]] == [3]                  # cliente novo sem nome
    [maria] = (await get(client, net, "/customers", q="maria"))["items"]
    assert (maria["name"], maria["phone"], maria["plan"], maria["address"]) == \
        ("Maria Souza", "(14) 99999-0000", "500 Mega", "Rua das Palmeiras, 120")

    # 1 hora depois: Maria mudou de endereço, João trocou de ONU, o sem ONU cancelou
    erp.conexoes = [
        conexao(a["serial"], "Maria Souza", 101, street="Av. Sampaio Vidal", street_number="900", lat="", lng=""),
        conexao("HWTCBBBB0003", "João Lima", 102),
    ]
    await pool.execute("UPDATE tenants SET erp_sync_tried_at = now() - interval '61 minutes'")
    assert await syncer.run_once() == 1
    s = (await client.get("/api/erp-integration", headers=h)).json()["stats"]
    assert (s["created"], s["updated"], s["moved"], s["removed"]) == (0, 2, 1, 1)
    [maria] = (await get(client, net, "/customers", q="maria"))["items"]
    assert (maria["address"], maria["phone"], maria["lat"]) == ("Av. Sampaio Vidal, 900", "(14) 99999-0000", -22.214)
    [joao] = (await get(client, net, "/customers", q="joão"))["items"]
    assert (joao["serial"], joao["id"], joao["onu_id"]) == ("HWTCBBBB0003", joao_id, None)   # o mesmo cliente
    assert (await get(client, net, "/customers", q="sem onu"))["total"] == 0

    # cliente de CSV não é removido pela sincronização
    await client.post("/api/customers/import", headers=h, json={"csv": "serial;nome\nHWTCCSV00001;Cliente do CSV\n"})
    await client.post("/api/erp-integration/sync", headers=h)
    assert await syncer.run_once() == 1
    assert (await get(client, net, "/customers", q="do csv"))["total"] == 1


@needs_db
async def test_falhas_ficam_registradas_sem_segredos(client, net, pool, erp, syncer):
    h = net["headers"]
    await client.put("/api/erp-integration", headers=h, json=CREDS)
    erp.status = 401
    await syncer.run_once()
    cfg = (await client.get("/api/erp-integration", headers=h)).json()
    assert "recusou o acesso" in cfg["sync_error"]
    assert "senha-do-erp" not in cfg["sync_error"] and "token-do-erp" not in cfg["sync_error"]
    assert await syncer.run_once() == 0                             # nova tentativa só em 15 minutos
    await pool.execute("UPDATE tenants SET erp_sync_tried_at = now() - interval '16 minutes'")
    erp.status = 200
    erp.conexoes = [conexao(f"HWTC{i:08X}", f"Cliente {i}", i) for i in range(200)]
    assert await syncer.run_once() == 1
    cfg = (await client.get("/api/erp-integration", headers=h)).json()
    assert (cfg["sync_error"], cfg["customers"]) == (None, 200)

    # lista que encolheu demais (ERP com problema): não aplica nada
    erp.conexoes = erp.conexoes[:50]
    await client.post("/api/erp-integration/sync", headers=h)
    await syncer.run_once()
    cfg = (await client.get("/api/erp-integration", headers=h)).json()
    assert "menos da metade" in cfg["sync_error"] and cfg["customers"] == 200

    # resposta fora do formato
    erp.conexoes = None
    await client.post("/api/erp-integration/sync", headers=h)
    await syncer.run_once()
    assert "conexoes" in (await client.get("/api/erp-integration", headers=h)).json()["sync_error"]

    # desligar apaga o acesso e para de sincronizar (os clientes ficam)
    cfg = (await client.put("/api/erp-integration", headers=h, json={"url": ""})).json()
    assert (cfg["enabled"], cfg["has_password"], cfg["has_token"], cfg["customers"]) == (False, False, False, 200)
    assert await syncer.run_once() == 0


@needs_db
async def test_so_admin_e_so_o_proprio_provedor(client, net, pool, erp, syncer):
    await client.put("/api/erp-integration", headers=net["headers"], json=CREDS)
    other = await signup(client, company="Provedor B", email="admin@b.com.br")
    cfg = (await client.get("/api/erp-integration", headers=other)).json()
    assert (cfg["enabled"], cfg["url"]) == (False, None)
    erp.conexoes = [conexao("HWTC00000001", "Ana", 1)]
    await syncer.run_once()
    assert (await client.get("/api/customers", headers=other)).json()["total"] == 0
    assert (await client.get("/api/customers", headers=net["headers"])).json()["total"] == 1
    audit = await pool.fetchval("SELECT count(*) FROM audit_log WHERE action = 'erp.integration'")
    assert audit == 1


@needs_db
async def test_liga_cliente_a_cto_pelo_splitter_name(client, net, pool, erp, syncer):
    h = net["headers"]
    csv = ("nome;latitude;longitude;portas\n"
           "C001;-22.21;-49.94;8\nC002;-22.22;-49.95;8\n")
    assert (await client.post("/api/ctos/import", headers=h, json={"csv": csv})).status_code == 200
    await client.put("/api/erp-integration", headers=h, json=CREDS)
    erp.conexoes = [
        conexao("HWTC00000001", "Ana", 1, splitter_name="C001"),
        conexao("HWTC00000002", "Bia", 2, splitter_name="NAO-EXISTE"),
        conexao("HWTC00000003", "Caio", 3, splitter_name=None),
    ]
    await syncer.run_once()
    s = (await client.get("/api/erp-integration", headers=h)).json()["stats"]
    assert (s["cto_linked"], s["cto_missing"], s["port_linked"], s["ports_freed"]) == (1, 1, 0, 0)
    [ana] = (await get(client, net, "/customers", q="ana"))["items"]
    assert ana["cto_name"] == "C001"

    # porta marcada à mão (CSV) fica enquanto a CTO não muda; mudou de CTO, a porta sai
    await client.post("/api/customers/import", headers=h, json={"csv": "serial;cto;porta\nHWTC00000001;C001;3\n"})
    await pool.execute("UPDATE tenants SET erp_sync_tried_at = now() - interval '61 minutes'")
    await syncer.run_once()
    [ana] = (await get(client, net, "/customers", q="ana"))["items"]
    assert (ana["cto_name"], ana["cto_port"]) == ("C001", 3)
    erp.conexoes[0]["splitter_name"] = "C002"
    await pool.execute("UPDATE tenants SET erp_sync_tried_at = now() - interval '61 minutes'")
    await syncer.run_once()
    [ana] = (await get(client, net, "/customers", q="ana"))["items"]
    assert (ana["cto_name"], ana["cto_port"]) == ("C002", None)

    # sem splitter_name no ERP, a CTO que o cliente tinha fica
    erp.conexoes[0]["splitter_name"] = None
    await pool.execute("UPDATE tenants SET erp_sync_tried_at = now() - interval '61 minutes'")
    await syncer.run_once()
    [ana] = (await get(client, net, "/customers", q="ana"))["items"]
    assert ana["cto_name"] == "C002"


def test_porta_do_erp():
    from lumio_worker.erp_sync import parse_port
    assert [parse_port(v) for v in (7, "7", " 16 ", None, "", 0, "x", 129, -1)] == [7, 7, 16, None, None, None, None, None, None]
    b = build_customers([conexao("HWTC00000001", "Ana", 1, splitter_port=4)])
    assert b.customers["HWTC00000001"]["cto_port"] == 4


@needs_db
async def test_grava_a_porta_da_cto_que_vem_do_erp(client, net, pool, erp, syncer):
    h = net["headers"]
    csv = "nome;latitude;longitude;portas\nC001;-22.21;-49.94;8\nC002;-22.22;-49.95;8\n"
    assert (await client.post("/api/ctos/import", headers=h, json={"csv": csv})).status_code == 200
    await client.put("/api/erp-integration", headers=h, json=CREDS)

    async def sync():
        await pool.execute("UPDATE tenants SET erp_sync_tried_at = now() - interval '61 minutes'")
        await syncer.run_once()
        rows = await pool.fetch("SELECT c.name, t.name AS cto, c.cto_port FROM customers c "
                                "LEFT JOIN ctos t ON t.id = c.cto_id ORDER BY c.name")
        return {r["name"]: (r["cto"], r["cto_port"]) for r in rows}

    erp.conexoes = [
        conexao("HWTC00000001", "Ana", 1, splitter_port=1),
        conexao("HWTC00000002", "Bia", 2, splitter_port=2),
        conexao("HWTC00000003", "Caio", 3, splitter_name="NAO-EXISTE", splitter_port=5),
        conexao("HWTC00000004", "Duda", 4, splitter_port=None),
    ]
    assert await sync() == {"Ana": ("C001", 1), "Bia": ("C001", 2), "Caio": (None, None), "Duda": ("C001", None)}
    async def stats():
        return (await client.get("/api/erp-integration", headers=h)).json()["stats"]

    s = await stats()
    assert (s["port_linked"], s["ports_freed"]) == (2, 0)

    # Ana e Bia trocam de porta no mesmo sincronismo (o índice único não pode estourar)
    erp.conexoes[0]["splitter_port"], erp.conexoes[1]["splitter_port"] = 2, 1
    assert (await sync())["Ana"] == ("C001", 2)

    # porta marcada por CSV para quem o ERP não dá porta fica; a que o ERP dá a outro sai
    await client.post("/api/customers/import", headers=h, json={"csv": "serial;cto;porta\nHWTC00000004;C001;3\n"})
    assert (await sync())["Duda"] == ("C001", 3)
    erp.conexoes[2].update(splitter_name="C001", splitter_port=3)
    got = await sync()
    assert (got["Caio"], got["Duda"]) == (("C001", 3), ("C001", None))
    assert (await stats())["ports_freed"] == 1

    # mudou de CTO com porta: vai para a porta nova
    erp.conexoes[0].update(splitter_name="C002", splitter_port=2)
    assert (await sync())["Ana"] == ("C002", 2)

    # ERP com a mesma CTO e porta em dois contratos: o ERP não muda a porta de nenhum dos dois
    erp.conexoes[1].update(splitter_name="C002", splitter_port=2)
    got = await sync()
    assert (got["Ana"], got["Bia"]) == (("C002", 2), ("C002", None))


# ------------------------------------------------------------------ PPPoE, posição no ERP e consulta

def test_pppoe_e_posicao_do_erp():
    from lumio_worker.erp_sync import parse_index
    assert [parse_index(v) for v in (0, "0", 15, " 7 ", None, "", "x", 128, -1)] == [0, 0, 15, 7, None, None, None, None, None]
    b = build_customers([
        conexao("HWTC00000001", "Ana", 1, authentication_access_point_name="OLT - HW - CENTRO - 01", slot_olt=2, port_olt=0),
        conexao("HWTC00000002", "Bia", 2, username=" ", slot_olt=None, port_olt=None),
    ])
    ana, bia = b.customers["HWTC00000001"], b.customers["HWTC00000002"]
    assert (ana["pppoe"], ana["erp_olt"], ana["erp_slot"], ana["erp_pon"]) == ("pppoe1", "OLT - HW - CENTRO - 01", 2, 0)
    assert (bia["pppoe"], bia["erp_olt"], bia["erp_slot"], bia["erp_pon"]) == (None, None, None, None)
    assert b.with_pppoe == 1


@needs_db
async def test_pppoe_e_cadastro_diferente_da_rede(client, net, pool, erp, syncer):
    h = net["headers"]
    onus = await serials(client, net)
    a, b, c = onus[("0/1/0", 0)], onus[("0/1/1", 3)], onus[("0/1/1", 4)]
    await pool.execute("INSERT INTO olts (tenant_id, name) SELECT id, 'olt-outra' FROM tenants")
    await client.put("/api/erp-integration", headers=h, json=CREDS)
    erp.conexoes = [
        conexao(a["serial"], "Ana", 201, authentication_access_point_name="olt-2", slot_olt=1, port_olt=3),   # outra PON
        conexao(b["serial"], "Bia", 202, authentication_access_point_name="OLT - CENTRO - 01", slot_olt=1, port_olt=1),
        conexao(c["serial"], "Caio", 203, authentication_access_point_name="OLT-OUTRA", slot_olt=1, port_olt=1),  # outra OLT
        conexao("HWTCAAAA0009", "Duda", 204, authentication_access_point_name="olt-2", slot_olt=9, port_olt=9),  # sem ONU
    ]
    assert await syncer.run_once() == 1
    assert (await client.get("/api/erp-integration", headers=h)).json()["stats"]["with_pppoe"] == 4

    async def diffs():
        items = (await get(client, net, "/customers", limit=50))["items"]
        return {x["name"]: x["erp_diff"] for x in items}

    # Bia: o nome da OLT no ERP não bate com nenhuma OLT da Lumio, então não dá para comparar
    assert await diffs() == {"Ana": "pon", "Bia": None, "Caio": "olt", "Duda": None}
    [ana] = (await get(client, net, "/customers", q="pppoe201"))["items"]           # busca pelo PPPoE
    assert (ana["pppoe"], ana["erp_olt"], ana["erp_slot"], ana["erp_pon"]) == ("pppoe201", "olt-2", 1, 3)
    only = await get(client, net, "/customers", erp_diff="true")
    assert sorted(x["name"] for x in only["items"]) == ["Ana", "Caio"] and only["total"] == 2

    names = {n["name"]: n for n in (await client.get("/api/erp-integration/olt-names", headers=h)).json()}
    assert names["olt-2"]["olt_id"] == net["olt_id"] and names["olt-2"]["customers"] == 2
    assert names["OLT - CENTRO - 01"]["olt_id"] is None

    # olt-2 ganha o nome do ERP: Bia passa a ser comparada (e está certa); "olt-2" não vale mais para Ana
    resp = await client.patch(f"/api/olts/{net['olt_id']}", headers=h, json={"erp_name": " OLT - CENTRO - 01 "})
    assert resp.status_code == 200 and resp.json()["olt"]["erp_name"] == "OLT - CENTRO - 01"
    assert await diffs() == {"Ana": None, "Bia": None, "Caio": "olt", "Duda": None}
    erp.conexoes[0]["authentication_access_point_name"] = "OLT - centro - 01"   # maiúsculas não importam
    await pool.execute("UPDATE tenants SET erp_sync_tried_at = now() - interval '61 minutes'")
    await syncer.run_once()
    assert (await diffs())["Ana"] == "pon"
    resp = await client.patch(f"/api/olts/{net['olt_id']}", headers=h, json={"erp_name": ""})
    assert resp.json()["olt"]["erp_name"] is None

    # CSV não mexe nos campos do ERP
    await client.post("/api/customers/import", headers=h, json={"csv": f"serial;telefone\n{a['serial']};(14) 9999-0000\n"})
    assert (await pool.fetchval("SELECT pppoe FROM customers WHERE onu_serial = $1", a["serial"])) == "pppoe201"


class FakeLookup:
    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.status = 200
        self.found = [{"id": 53924, "user": "pppoe301", "password": "SENHA-PPPOE", "mac": "48:8f:5a:55:51:31",
                       "wifi_name": "CASA", "wifi_password": "SENHA-WIFI", "authentication_access_point_id": 532,
                       "ponto_acesso_code": "OLT_MCY", "slot_olt": 2, "port_olt": 7, "authentication_ip": None,
                       "equipment_user": "admin", "equipment_password": "SENHA-ONU", "equipment_port": "80",
                       "equipment_serial_number": "FHTT09625974"}]

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.status != 200:
            return httpx.Response(self.status, json={"success": "Acesso negado"})
        return httpx.Response(200, json={"success": "Dados processados com sucesso", "conexoes": self.found})


@needs_db
async def test_consulta_a_conexao_no_erp_sem_senhas(app, client, net, pool, erp, syncer):
    h = net["headers"]
    fake = FakeLookup()
    app.state.erp_transport = httpx.MockTransport(fake.handler)
    await client.put("/api/erp-integration", headers=h, json=CREDS)
    erp.conexoes = [conexao("HWTC00000001", "Ana", 301)]
    await syncer.run_once()
    await client.post("/api/customers/import", headers=h, json={"csv": "serial;nome\nHWTCCSV00001;Do CSV\n"})
    ids = {x["name"]: x["id"] for x in (await get(client, net, "/customers"))["items"]}

    resp = await client.get(f"/api/erp-integration/lookup/{ids['Ana']}", headers=h)
    assert resp.status_code == 409 and "não está configurada" in resp.json()["detail"]

    lookup_url = "https://erp.provedor.test/conexoes.php"
    cfg = (await client.put("/api/erp-integration", headers=h, json={**CREDS, "lookup_url": lookup_url})).json()
    assert cfg["lookup_url"] == lookup_url
    cfg = (await client.put("/api/erp-integration", headers=h, json={"url": URL, "username": "lumio"})).json()
    assert cfg["lookup_url"] == lookup_url                                       # sem lookup_url: mantém

    resp = await client.get(f"/api/erp-integration/lookup/{ids['Ana']}", headers=h)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["pppoe"] == "pppoe301"
    assert body["connections"] == [{"id": 53924, "pppoe": "pppoe301", "mac": "48:8f:5a:55:51:31",
                                    "serial": "FHTT09625974", "olt_code": "OLT_MCY", "slot": 2, "pon": 7, "ip": None}]
    for secret in ("SENHA-PPPOE", "SENHA-WIFI", "SENHA-ONU", "CASA", "admin"):
        assert secret not in resp.text
    req = fake.requests[-1]
    assert (req.method, str(req.url)) == ("POST", lookup_url)
    assert (req.headers["Usuario"], req.headers["Senha"], req.headers["Token"]) == ("lumio", "senha-do-erp", "token-do-erp")
    import json as _json
    assert _json.loads(req.content) == {"base": "PROD", "pppoe": "pppoe301"}
    logged = await pool.fetchrow("SELECT action, details::text AS d FROM audit_log WHERE action = 'erp.lookup'")
    assert logged and "SENHA" not in logged["d"]

    fake.found = []
    assert (await client.get(f"/api/erp-integration/lookup/{ids['Ana']}", headers=h)).json()["connections"] == []
    fake.status = 401
    resp = await client.get(f"/api/erp-integration/lookup/{ids['Ana']}", headers=h)
    assert resp.status_code == 502 and "recusou" in resp.json()["detail"]
    resp = await client.get(f"/api/erp-integration/lookup/{ids['Do CSV']}", headers=h)
    assert resp.status_code == 409 and "PPPoE" in resp.json()["detail"]

    # desligar a sincronização desliga a consulta
    cfg = (await client.put("/api/erp-integration", headers=h, json={"url": ""})).json()
    assert cfg["lookup_url"] is None
