"""Relatório personalizado: colunas e filtros escolhidos na tela, prévia, Excel, CSV e modelos salvos.

Rede: OLT Centro (PON 0/1/0 com 3 ONUs) e OLT Norte (PON 0/1/0 com 1 ONU).
- Centro ONU 0: -20 dBm (bom), cliente Ana (Marília)
- Centro ONU 1: -24 dBm (atenção), cliente Bruno (Garça)
- Centro ONU 2: -26 dBm (sinal baixo), sem cliente
- Norte ONU 0: offline, cliente "=HYPERLINK(...)" (texto que o Excel leria como fórmula)
Período: 04/11/2026 10:00-12:00 (UTC). Centro ONU 0 caiu 10:30-11:00 (30 min); Norte
ficou inacessível 11:00-11:12.
"""

import csv
import io
from datetime import datetime

import pytest

from .conftest import needs_db, signup
from .test_reports import read_xlsx

pytestmark = needs_db

FROM, TO = "2026-11-04T10:00:00Z", "2026-11-04T12:00:00Z"


@pytest.fixture
async def rede(client, pool):
    h = await signup(client, company="Provedor Personalizado")
    tid = await pool.fetchval("SELECT id FROM tenants")
    ids = {}
    for name in ("Centro", "Norte"):
        olt = await pool.fetchval("INSERT INTO olts (tenant_id, name, host, vendor) VALUES ($1, $2, '10.0.0.1', 'huawei') "
                                  "RETURNING id", tid, name)
        pon = await pool.fetchval("INSERT INTO pon_ports (tenant_id, olt_id, name) VALUES ($1, $2, '0/1/0') RETURNING id",
                                  tid, olt)
        ids[name] = (olt, pon)
    onus = []
    for olt, i, online, rx in (("Centro", 0, True, -20.0), ("Centro", 1, True, -24.0), ("Centro", 2, True, -26.0),
                               ("Norte", 0, False, None)):
        onus.append(await pool.fetchval(
            "INSERT INTO onus (tenant_id, olt_id, pon_id, onu_index, serial, online, rx_dbm) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7) RETURNING id",
            tid, *ids[olt], i, f"HWTC{olt[0]}000000{i}", online, rx))
    for serial, name, city in (("HWTCC0000000", "Ana", "Marília"), ("HWTCC0000001", "Bruno", "Garça"),
                               ("HWTCN0000000", '=HYPERLINK("http://x")', "Marília")):
        await pool.execute("INSERT INTO customers (tenant_id, onu_serial, name, city) VALUES ($1, $2, $3, $4)",
                           tid, serial, name, city)

    async def alarm(kind, severity, olt, start, end, onu=None, pon=None):
        start, end = datetime.fromisoformat(start), end and datetime.fromisoformat(end)
        await pool.execute(
            "INSERT INTO alarms (tenant_id, olt_id, pon_id, onu_id, kind, severity, dedup_key, source, status, "
            "event_ts, created_at, first_seen_at, last_seen_at, cleared_at) "
            "VALUES ($1, $2, $3, $4, $5, $6, gen_random_uuid()::text, 'trap', $7, $8, $8, $8, $8, $9)",
            tid, olt, pon, onu, kind, severity, "cleared" if end else "active", start, end)

    await alarm("onu_offline", "minor", ids["Centro"][0], "2026-11-04T10:30:00Z", "2026-11-04T11:00:00Z",
                onus[0], ids["Centro"][1])
    await alarm("olt_unreachable", "critical", ids["Norte"][0], "2026-11-04T11:00:00Z", "2026-11-04T11:12:00Z")
    await alarm("onu_rx_low", "warning", ids["Centro"][0], "2026-11-04T11:30:00Z", None, onus[2], ids["Centro"][1])
    return {"h": h, "olts": {k: str(v[0]) for k, v in ids.items()}}


async def run(client, rede, **body):
    return await client.post("/api/reports/custom/run", headers=rede["h"], json={"from": FROM, "to": TO, **body})


async def test_catalogo(client, rede):
    cat = (await client.get("/api/reports/custom/catalog", headers=rede["h"])).json()
    assert [d["key"] for d in cat["datasets"]] == ["onus", "alarms", "pons", "olts"]
    assert [o["name"] for o in cat["olts"]] == ["Centro", "Norte"]
    onus = cat["datasets"][0]
    assert {"olt", "serial", "rx", "customer", "outages"} <= {c["key"] for c in onus["columns"]}
    assert cat["rx_low_dbm"] == -25.0


async def test_onus_colunas_olts_e_filtros(client, rede):
    rep = (await run(client, rede, dataset="onus", columns=["olt", "onu", "rx", "band", "customer"])).json()
    assert [c["label"] for c in rep["columns"]] == ["OLT", "ONU", "Sinal RX (dBm)", "Faixa do sinal", "Cliente"]
    assert rep["rows"] == [["Centro", 0, -20.0, "Bom", "Ana"], ["Centro", 1, -24.0, "Atenção", "Bruno"],
                           ["Centro", 2, -26.0, "Sinal baixo", None], ["Norte", 0, None, None, '=HYPERLINK("http://x")']]
    assert rep["total"] == 4 and not rep["truncated"]

    only = await run(client, rede, dataset="onus", columns=["olt", "onu"], olt_ids=[rede["olts"]["Norte"]])
    assert only.json()["rows"] == [["Norte", 0]]
    low = await run(client, rede, dataset="onus", columns=["onu"], signal="low")
    assert low.json()["rows"] == [[2]]
    city = await run(client, rede, dataset="onus", columns=["customer"], city="garç", status="online")
    assert city.json()["rows"] == [["Bruno"]]
    without = await run(client, rede, dataset="onus", columns=["serial"], customer="without")
    assert without.json()["rows"] == [["HWTCC0000002"]]
    # ordenação escolhida e colunas do período
    rep = (await run(client, rede, dataset="onus", columns=["onu", "outages", "down_min", "open_alarms"],
                     olt_ids=[rede["olts"]["Centro"]], sort="rx", desc=True)).json()
    assert rep["rows"] == [[0, 1, 30.0, None], [1, 0, 0.0, None], [2, 0, 0.0, "Sinal baixo"]]


async def test_alarmes_pons_e_olts(client, rede):
    rep = (await run(client, rede, dataset="alarms", columns=["started", "kind", "olt", "customer", "state"])).json()
    assert [r[1] for r in rep["rows"]] == ["ONU offline", "OLT inacessível", "Sinal baixo"]
    assert rep["rows"][0][3] == "Ana" and rep["rows"][2][4] == "Ativo"
    crit = (await run(client, rede, dataset="alarms", columns=["kind"], severities=["critical"])).json()
    assert crit["rows"] == [["OLT inacessível"]]
    opened = (await run(client, rede, dataset="alarms", columns=["kind"], state="open", kinds=["onu_rx_low"])).json()
    assert opened["rows"] == [["Sinal baixo"]]

    pons = (await run(client, rede, dataset="pons", columns=["olt", "onus", "online", "rx_low", "outages", "down_min"])).json()
    assert pons["rows"] == [["Centro", 3, 3, 1, 1, 30.0], ["Norte", 1, 0, 0, 0, 0.0]]

    olts = (await run(client, rede, dataset="olts",
                      columns=["olt", "onus", "rx_warn", "availability", "unreachable_min"])).json()
    # Centro: 30 min fora em 3 ONUs x 120 min = 1 - 30/360
    assert olts["rows"] == [["Centro", 3, 1, 91.666, 0.0], ["Norte", 1, 0, 100.0, 12.0]]


async def test_excel_e_csv(client, rede):
    resp = await run(client, rede, dataset="onus", columns=["olt", "onu", "rx", "customer"], format="xlsx",
                     olt_ids=[rede["olts"]["Norte"], rede["olts"]["Centro"]], title="Sinal por cliente")
    assert resp.status_code == 200
    assert 'filename="lumio-sinal-por-cliente-2026-11-04_2026-11-04.xlsx"' in resp.headers["content-disposition"]
    [(title, rows)] = read_xlsx(resp.content).items()
    assert title == "Sinal por cliente"
    assert rows[0][0] == "ONUs e clientes · OLTs: Centro, Norte"
    assert rows[1] == ["OLT", "ONU", "Sinal RX (dBm)", "Cliente"]
    assert rows[2] == ["Centro", 0, -20.0, "Ana"]
    assert rows[5][3] == '=HYPERLINK("http://x")'          # continua texto: não vira fórmula

    from openpyxl import load_workbook
    cell = load_workbook(io.BytesIO(resp.content)).active["D6"]
    assert cell.data_type == "s"

    resp = await run(client, rede, dataset="alarms", columns=["started", "duration", "kind"], format="csv")
    rows = list(csv.reader(io.StringIO(resp.content.decode("utf-8-sig")), delimiter=";"))
    assert rows[:2] == [["Início", "Duração (min)", "Alarme"], ["04/11/2026 07:30:00", "30,0", "ONU offline"]]


@pytest.mark.parametrize("body", [
    {"dataset": "onus", "columns": ["olt", "senha"]},                # coluna que não existe
    {"dataset": "onus", "columns": []},
    {"dataset": "clientes", "columns": ["olt"]},
    {"dataset": "onus", "columns": ["olt"], "sort": "o.name; DROP TABLE onus"},
    {"dataset": "alarms", "columns": ["kind"], "kinds": ["qualquer"]},
    {"dataset": "onus", "columns": ["olt"], "olt_ids": ["nao-e-uuid"]},
])
async def test_validacao(client, rede, body):
    assert (await run(client, rede, **body)).status_code == 422


async def test_busca_com_curinga_e_outro_provedor(client, rede):
    assert (await run(client, rede, dataset="onus", columns=["onu"], q="%")).json()["rows"] == []
    other = await signup(client, company="Provedor B", email="b@b.com.br")
    resp = await client.post("/api/reports/custom/run", headers=other,
                             json={"from": FROM, "to": TO, "dataset": "onus", "columns": ["olt"],
                                   "olt_ids": [rede["olts"]["Centro"]]})
    assert resp.json()["rows"] == []
    cat = (await client.get("/api/reports/custom/catalog", headers=other)).json()
    assert cat["olts"] == []


async def test_modelos_salvos(client, rede, pool):
    h = rede["h"]
    body = {"name": "Sinal baixo do Centro",
            "definition": {"dataset": "onus", "columns": ["olt", "onu", "rx"], "signal": "low",
                           "olt_ids": [rede["olts"]["Centro"]], "period_days": 30}}
    resp = await client.post("/api/reports/custom/saved", headers=h, json=body)
    assert resp.status_code == 201, resp.text
    saved = resp.json()
    assert saved["created_by"] == "Admin" and saved["definition"]["signal"] == "low"
    assert saved["definition"]["period_days"] == 30
    assert (await client.post("/api/reports/custom/saved", headers=h, json=body)).status_code == 409
    bad = {**body, "name": "Outro", "definition": {**body["definition"], "columns": ["xyz"]}}
    assert (await client.post("/api/reports/custom/saved", headers=h, json=bad)).status_code == 422

    body["definition"]["columns"] = ["olt", "onu", "rx", "customer"]
    resp = await client.put(f"/api/reports/custom/saved/{saved['id']}", headers=h, json={**body, "name": "Sinal baixo"})
    assert resp.status_code == 200 and resp.json()["definition"]["columns"][-1] == "customer"
    [item] = (await client.get("/api/reports/custom/saved", headers=h)).json()
    assert item["name"] == "Sinal baixo"

    other = await signup(client, company="Provedor B", email="b@b.com.br")
    assert (await client.get("/api/reports/custom/saved", headers=other)).json() == []
    assert (await client.delete(f"/api/reports/custom/saved/{saved['id']}", headers=other)).status_code == 404

    assert (await client.delete(f"/api/reports/custom/saved/{saved['id']}", headers=h)).status_code == 204
    assert (await client.get("/api/reports/custom/saved", headers=h)).json() == []
    actions = [r["action"] for r in await pool.fetch("SELECT action FROM audit_log WHERE action LIKE 'custom_report.%' "
                                                     "ORDER BY at")]
    assert actions == ["custom_report.create", "custom_report.update", "custom_report.delete"]
