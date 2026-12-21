"""Gestão: indicadores da diretoria e pendências do cadastro, pelo caminho real
(simulador -> coletor -> worker -> API), com clientes do ERP falso."""

from datetime import datetime, timedelta, timezone

import pytest

from lumio_api import management

from .conftest import needs_db, signup
from .test_customers import serials
from .test_dashboard import get, net  # noqa: F401
from .test_erp_integration import CREDS, conexao, erp, syncer  # noqa: F401

pytestmark = needs_db

def since(days=1):
    now = datetime.now(timezone.utc)
    return {"from": (now - timedelta(days=days)).isoformat(), "to": (now + timedelta(minutes=1)).isoformat()}

@pytest.fixture(autouse=True)
def small_cities(monkeypatch):
    """No teste as cidades têm 8 clientes: sem isso iriam para "Outras cidades"."""
    monkeypatch.setattr(management, "MIN_CITY", 1)


async def load_customers(client, net, pool, erp, syncer):
    """Os 16 clientes da OLT pelo ERP, mais um sem serial e um serial repetido."""
    onus = await serials(client, net)
    erp.conexoes = [conexao(o["serial"], f"Cliente {pon} {i}", f"{pon[-1]}{i:02d}", city="Marília" if pon.endswith("0") else "Garça")
                    for (pon, i), o in sorted(onus.items())]
    erp.conexoes += [conexao(None, "Sem Serial", "900"),
                     conexao(onus[("0/1/0", 0)]["serial"], "Repetido", "901", modified="2020-01-01 00:00:00")]
    await client.put("/api/erp-integration", headers=net["headers"], json=CREDS)
    assert await syncer.run_once() == 1
    return onus

async def test_indicadores_quedas_e_baseline(client, net, pool, erp, syncer):
    onus = await load_customers(client, net, pool, erp, syncer)
    await net["fiber_cut"]()                         # PON 0/1/1: 8 clientes (Garça) sem serviço
    s = await get(client, net, "/management/summary", **since())

    t = s["network"]["total"]
    assert (t["customers"], t["monitored"], t["affected"], t["online"]) == (16, 16, 8, 8)
    assert 0 < t["availability_pct"] < 100
    garca = next(c for c in s["network"]["by_city"] if c["city"] == "Garça")
    assert (garca["customers"], garca["affected"], garca["affected_pct"]) == (8, 8, 100.0)
    assert s["network"]["fiber_cuts"] == {"count": 1, "open": 1, "mttr_min": None}
    assert s["network"]["daily"][-1]["affected"] == 8
    assert s["capacity"]["customers"] == 16 and s["capacity"]["growth"]["end"] == 16

    # ONU que já estava offline no começo do monitoramento: não conta como queda,
    # sai da conta da disponibilidade e aparece no cadastro como provável inativo
    await pool.execute("UPDATE alarms SET baseline = true")
    s = await get(client, net, "/management/summary", **since())
    t = s["network"]["total"]
    assert (t["affected"], t["monitored"], t["inactive"], t["availability_pct"]) == (0, 8, 8, 100.0)
    assert s["network"]["fiber_cuts"]["count"] == 0
    kinds = {k["kind"]: k["count"] for k in s["data"]["kinds"]}
    assert kinds["inactive"] == 8
    rows = await get(client, net, "/management/data-issues", kind="inactive")
    assert rows["total"] == 8 and rows["items"][0]["detail"].startswith("offline desde")
    assert onus  # (usado para montar o ERP)

async def test_pendencias_do_cadastro_lista_busca_e_csv(client, net, pool, erp, syncer):
    await load_customers(client, net, pool, erp, syncer)
    s = await get(client, net, "/management/summary", **since())
    d = s["data"]
    kinds = {k["kind"]: k["count"] for k in d["kinds"]}
    assert d["erp_issues_ready"] is True
    assert (kinds["no_serial"], kinds["duplicate_serial"], kinds["no_cto"]) == (1, 1, 16)   # CTO C001 não existe
    assert kinds["cto_unknown"] == 16 and kinds["onu_not_found"] == 0
    assert d["erp_contracts"] == 18 and d["customers"] == 16 and d["complete"] == 0

    page = await get(client, net, "/management/data-issues", kind="duplicate_serial")
    [dup] = page["items"]
    assert (dup["code"], dup["name"]) == ("901", "Repetido") and "ficou com o contrato" in dup["detail"]
    # a lista diz o que ela é: a tela própria da pendência não precisa do resumo
    assert (page["label"], page["fix_in"]) == ("Serial repetido", "erp") and "mais de um contrato" in page["description"]
    page = await get(client, net, "/management/data-issues", kind="no_cto", q="0/1/1", limit=3)
    assert (page["total"], len(page["items"])) == (8, 3)          # busca pelo nome
    page = await get(client, net, "/management/data-issues", kind="no_cto", q="cliente", limit=3, offset=3)
    assert (page["total"], len(page["items"])) == (16, 3)
    page = await get(client, net, "/management/data-issues", kind="no_cto", city="GARCA")
    assert page["total"] == 8

    resp = await client.get("/api/management/data-issues", headers=net["headers"], params={"kind": "all", "format": "csv"})
    assert resp.status_code == 200 and resp.headers["content-type"].startswith("text/csv")
    text = resp.content.decode("utf-8-sig")
    assert text.splitlines()[0].startswith("Problema;Contrato;Cliente")
    assert "Sem serial da ONU;900;Sem Serial" in text
    resp = await client.get("/api/management/data-issues", headers=net["headers"], params={"kind": "all"})
    assert resp.status_code == 422

    # a sincronização seguinte troca a lista (não acumula)
    erp.conexoes = [c for c in erp.conexoes if c["contract_id"] != "900"]
    await pool.execute("UPDATE tenants SET erp_sync_tried_at = now() - interval '61 minutes'")
    await syncer.run_once()
    assert (await get(client, net, "/management/data-issues", kind="no_serial"))["total"] == 0
    assert await pool.fetchval("SELECT count(*) FROM erp_sync_log") == 2

async def test_pdf_e_isolamento(client, net, pool, erp, syncer):
    await load_customers(client, net, pool, erp, syncer)
    resp = await client.get("/api/management/summary", headers=net["headers"], params={**since(30), "format": "pdf"})
    assert resp.status_code == 200 and resp.content.startswith(b"%PDF")
    assert "lumio-gestao-" in resp.headers["content-disposition"]

    from .test_reports import read_xlsx
    resp = await client.get("/api/management/summary", headers=net["headers"], params={**since(30), "format": "xlsx"})
    assert resp.status_code == 200 and ".xlsx" in resp.headers["content-disposition"]
    book = read_xlsx(resp.content)
    assert {"Rede por cidade", "Capacidade das CTOs", "Prevenção", "Cadastro"} <= set(book)
    assert book["Rede por cidade"][-1][:2] == ["Total", 16]
    resp = await client.get("/api/management/data-issues", headers=net["headers"], params={"kind": "all", "format": "xlsx"})
    rows = read_xlsx(resp.content)["Pendências"]
    assert rows[0][:3] == ["Problema", "Contrato", "Cliente"] and ["Sem serial da ONU", "900", "Sem Serial"] in [r[:3] for r in rows]

    other = await signup(client, "Provedor B", "b@b.com.br")
    s = (await client.get("/api/management/summary", headers=other, params=since())).json()
    assert s["network"]["total"] is None and s["capacity"]["customers"] == 0
    assert all(k["count"] == 0 for k in s["data"]["kinds"])
    page = (await client.get("/api/management/data-issues", headers=other, params={"kind": "no_serial"})).json()
    assert page["total"] == 0
    assert (await client.get("/api/management/summary")).status_code == 401
