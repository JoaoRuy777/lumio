"""Integração com a API do ACS: o admin configura o acesso, o coletor lê as CPEs no ACS
(fake, com o mesmo formato do /api/integration/cpes do ACS), o worker guarda e abre o
chamado "PPPoE trocado", e a API mostra os dados na ONU e acha a ONU por PPPoE e MAC."""

import time

import httpx

from lumio_collector.acs import AcsSync
from lumio_worker.processor import Processor

from .conftest import SERVICE_TOKEN, needs_db, signup
from .test_customers import serials
from .test_dashboard import ProcessorSink, get, net  # noqa: F401

pytestmark = needs_db


def hexserial(serial: str) -> str:
    """HWTC1A2B3C4D -> 485754431A2B3C4D (formato que algumas ONUs mandam no Inform)."""
    return serial[:4].encode().hex().upper() + serial[4:]


class FakeAcs:
    def __init__(self):
        self.items: dict[str, dict] = {}
        self.calls: list[dict] = []
        self.status = 200

    def put(self, serial, **kw):
        base = {"id": f"00259E-HG8245-{serial}", "serial": serial, "serial_key": serial, "manufacturer": "Huawei",
                "product_class": "HG8245Q2", "sw_version": "V5R020", "online": True, "last_inform": time.time(),
                "last_boot": time.time() - 3600, "tree_updated": time.time(), "uptime": 3600, "pppoe": None,
                "pppoe_expected": None, "client": None, "wan_status": "Connected", "wan_ip": "100.64.1.2",
                "ssid": "CASA", "rx": -19.5, "hosts": [], "voip": [], "alerts": [], "changed": time.time()}
        self.items[serial] = {**base, **self.items.get(serial, {}), **kw, "changed": time.time()}

    def handler(self, request: httpx.Request) -> httpx.Response:
        q = dict(request.url.params)
        self.calls.append(q)
        if self.status != 200:
            return httpx.Response(self.status, json={"error": "x"})
        assert request.url.path == "/api/integration/cpes"
        assert request.headers["authorization"].startswith("Basic ")
        rows = sorted(self.items.values(), key=lambda i: i["id"])
        if "since" in q:
            rows = [r for r in rows if r["changed"] >= float(q["since"])]
        off, lim = int(q.get("offset", 0)), int(q["limit"])
        return httpx.Response(200, json={"now": time.time(), "total": len(rows),
                                         "items": [{k: v for k, v in r.items() if k != "changed"}
                                                   for r in rows[off:off + lim]]})


def sync(app, pool, acs: FakeAcs) -> AcsSync:
    http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://lumio.test")
    return AcsSync("http://lumio.test", SERVICE_TOKEN, ProcessorSink(Processor(pool)), http=http,
                   acs_http=httpx.AsyncClient(transport=httpx.MockTransport(acs.handler)))


async def configure(client, h, **body):
    return await client.put("/api/acs-integration", headers=h, json={"api_url": "http://acs.local:8090",
                                                                      "username": "lumio@isp", **body})


async def test_configura_acesso_sem_devolver_a_senha(client):
    h = await signup(client)
    assert (await configure(client, h)).status_code == 422                  # primeira vez: senha obrigatória
    r = await configure(client, h, password="s3gr3do")
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["api_url"], body["username"], body["has_password"], body["enabled"]) == (
        "http://acs.local:8090", "lumio@isp", True, True)
    assert "s3gr3do" not in r.text
    assert (await configure(client, h)).json()["has_password"] is True     # sem senha: mantém a atual

    # o coletor recebe a senha decifrada (só com o token de serviço)
    assert (await client.get("/api/internal/collector/acs")).status_code in (401, 403)
    [cfg] = (await client.get("/api/internal/collector/acs", headers={"X-Service-Token": SERVICE_TOKEN})).json()
    assert (cfg["url"], cfg["username"], cfg["password"]) == ("http://acs.local:8090", "lumio@isp", "s3gr3do")

    # usuário vazio desliga; o coletor para de ler
    off = (await client.put("/api/acs-integration", headers=h, json={"username": ""})).json()
    assert (off["enabled"], off["has_password"]) == (False, False)
    assert (await client.get("/api/internal/collector/acs", headers={"X-Service-Token": SERVICE_TOKEN})).json() == []
    log = (await get(client, {"headers": h}, "/audit-log", category="acs"))["items"]
    assert [e["action"] for e in log] == ["acs.integration"] * 3


async def test_cpes_do_acs_na_onu_busca_e_pppoe_trocado(app, client, net, pool):
    await configure(client, net["headers"], password="s3gr3do")
    onus = await serials(client, net)
    a, b = onus[("0/1/0", 1)], onus[("0/1/0", 2)]
    acs = FakeAcs()
    acs.put(hexserial(a["serial"]), pppoe="ana@isp", pppoe_expected="ana@isp", client="Ana",
            hosts=[{"mac": "02:AA:BB:CC:DD:01", "ip": "192.168.1.10", "name": "notebook-ana", "active": True,
                    "interface": "Wi-Fi"}],
            voip=[{"line": 1, "enabled": True, "status": "registrada", "registered": True, "username": "1133334444",
                   "number": "1133334444", "server": "sip.isp"}])
    acs.put(b["serial"], pppoe="ana@isp", pppoe_expected="bruno@isp", client="Bruno",
            alerts=[{"rule": "pppoe_trocado", "opened": time.time(),
                     "title": "PPPoE trocado: ONU com o login ana@isp, que é de Ana (ONU X); o cadastrado é bruno@isp"}])
    acs.put("ROUTERAVULSO1")                                                # não é ONU da Lumio
    s = sync(app, pool, acs)
    await s.run_once()
    assert "since" not in acs.calls[0]                                      # primeira leitura: completa

    cpe = await get(client, net, f"/onus/{a['id']}/cpe")
    assert (cpe["pppoe"], cpe["pppoe_swapped"], cpe["client"], cpe["wan_status"]) == ("ana@isp", False, "Ana", "Connected")
    assert cpe["online"] is True and cpe["uptime_s"] >= 3600
    assert [h["name"] for h in cpe["hosts"]] == ["notebook-ana"]
    assert cpe["voip"][0]["registered"] is True
    assert await get(client, net, f"/onus/{onus[('0/1/1', 0)]['id']}/cpe") is None   # ACS não conhece

    # busca por MAC (em outro formato) e por PPPoE, dizendo por que achou
    found = (await get(client, net, "/onus", q="02-aa-bb-cc-dd-01"))["items"]
    assert [(o["id"], o["match"]) for o in found] == [(a["id"], "aparelho 02:AA:BB:CC:DD:01 (notebook-ana)")]
    found = (await get(client, net, "/onus", q="bruno"))["items"]
    assert found == []                                                       # o "esperado" não é o login em uso
    found = (await get(client, net, "/onus", q="ana@isp"))["items"]
    assert sorted((o["id"], o["match"]) for o in found) == sorted([(a["id"], "PPPoE ana@isp"), (b["id"], "PPPoE ana@isp")])

    # chamado de PPPoE trocado na ONU do Bruno, com aviso; repetir a leitura não abre outro
    [alarm] = await pool.fetch("SELECT * FROM alarms WHERE kind = 'pppoe_swapped'")
    assert (str(alarm["onu_id"]), alarm["severity"], alarm["status"]) == (b["id"], "minor", "active")
    listed = (await get(client, net, "/alarms", onu_id=b["id"]))["items"]
    assert [x["kind"] for x in listed] == ["pppoe_swapped"]
    assert listed[0]["details"]["pppoe"] == "ana@isp" and listed[0]["details"]["pppoe_expected"] == "bruno@isp"
    acs.put(b["serial"])                                                     # mudou algo: vem na leitura incremental
    await s.run_once()
    assert "since" in acs.calls[-1]
    assert await pool.fetchval("SELECT occurrences FROM alarms WHERE kind = 'pppoe_swapped'") == 1

    # técnico reaplicou o cadastro: o ACS fecha o alerta e a Lumio fecha o chamado
    acs.put(b["serial"], pppoe="bruno@isp", alerts=[])
    await s.run_once()
    assert await pool.fetchval("SELECT status FROM alarms WHERE kind = 'pppoe_swapped'") == "cleared"

    st = await get(client, net, "/acs-integration")
    assert (st["acs_cpes"], st["cpes"], st["matched"], st["sync_error"]) == (3, 3, 2, None) and st["sync_at"]

    # ACS recusa a senha: aparece em Minha conta
    acs.status = 401
    await s.run_once()
    assert (await get(client, net, "/acs-integration"))["sync_error"] == "o ACS recusou o usuário ou a senha da API"
    await s.close()

    # outro provedor não vê
    other = await signup(client, company="Provedor B", email="admin@b.com.br")
    assert (await client.get(f"/api/onus/{a['id']}/cpe", headers=other)).status_code == 404
